"""Bounded process, cgroup and temporary volume measurements for administrators."""

from collections import deque
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import sys
import tempfile
from threading import Event, Lock, Thread
from time import monotonic, process_time

SAMPLE_SECONDS = 2
WINDOW_SECONDS = 300
STALE_SECONDS = 3 * SAMPLE_SECONDS


def _windows_rss() -> int | None:
    import ctypes as c
    from ctypes import wintypes

    class Counters(c.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                    ("peak", c.c_size_t), ("working_set", c.c_size_t), ("remaining", c.c_size_t * 6)]

    kernel = c.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    read = kernel.K32GetProcessMemoryInfo
    read.argtypes = (wintypes.HANDLE, c.POINTER(Counters), wintypes.DWORD)
    result = Counters(cb=c.sizeof(Counters))
    if read(kernel.GetCurrentProcess(), c.byref(result), result.cb):
        return result.working_set
    return None


def _rss() -> int | None:
    try:
        if sys.platform == "win32":
            return _windows_rss()
        if sys.platform.startswith("linux"):
            pages = Path("/proc/self/statm").read_text(encoding="ascii").split()[1]
            return int(pages) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError, IndexError):
        pass
    return None


def _group_memory() -> tuple[int | None, int | None]:
    if not sys.platform.startswith("linux"):
        return None, None
    try:
        # Only read our own cgroup v2 accounting. A private container namespace maps to '/'.
        lines = Path("/proc/self/cgroup").read_text(encoding="utf-8").splitlines()
        path = next((line[3:] for line in lines if line.startswith("0::/")), None)
        if not path or ".." in Path(path).parts:
            return None, None
        base = Path("/sys/fs/cgroup") / path.lstrip("/")
        current = int((base / "memory.current").read_text(encoding="ascii"))
        limit = (base / "memory.max").read_text(encoding="ascii").strip()
        return current, None if limit == "max" else int(limit)
    except (OSError, ValueError):
        return None, None


def _temp_free() -> int | None:
    try:
        return shutil.disk_usage(tempfile.gettempdir()).free
    except OSError:
        return None


class RuntimeMetrics:
    def __init__(self):
        self._lock = Lock()
        self._last = None
        self._rows = deque(maxlen=WINDOW_SECONDS // SAMPLE_SECONDS + 1)
        self._running = False

    def _sample(self) -> None:
        # No filesystem access under the lock shared with the HTTP reader.
        current, limit = _group_memory()
        rss, free = _rss(), _temp_free()
        with self._lock:
            now, cpu = monotonic(), process_time()
            percent = seconds = None
            if self._last is not None:
                elapsed = now - self._last[0]
                if elapsed >= 1:
                    percent = round(100 * (cpu - self._last[1]) / elapsed, 1)
                    seconds = round(elapsed, 1)
                else:
                    # Only used by one-off reads outside an authenticated lifespan.
                    self._rows[-1].update(rss_bytes=rss, group_bytes=current,
                                          group_limit_bytes=limit, temp_free_bytes=free)
                    return
            self._last = now, cpu
            self._rows.append(dict(at=now, cpu_percent=percent, sample_seconds=seconds, rss_bytes=rss,
                                   group_bytes=current, group_limit_bytes=limit, temp_free_bytes=free))

    @contextmanager
    def monitoring(self):
        stop = Event()

        def poll():
            while not stop.wait(SAMPLE_SECONDS):
                self._sample()

        with self._lock:
            self._rows.clear()
            self._last = None
        self._sample()
        thread = Thread(target=poll, name="learnpilot-metrics", daemon=True)
        thread.start()
        self._running = True
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=1)
            self._running = False

    def snapshot(self) -> dict:
        if not self._running:
            self._sample()
        with self._lock:
            now = monotonic()
            rows = [row.copy() for row in self._rows if now - row["at"] < WINDOW_SECONDS]
            age = now - self._rows[-1]["at"]
        fields = ("cpu_percent", "sample_seconds", "rss_bytes", "group_bytes", "group_limit_bytes", "temp_free_bytes")
        latest = {key: rows[-1][key] if rows and age < STALE_SECONDS else None for key in fields}

        def values(key):
            return (row[key] for row in rows if row[key] is not None)

        since = previous = None
        sustained = False
        for row in rows:
            if not memory_high(row):
                since = None
                continue
            if since is None or row["at"] - previous > 2 * SAMPLE_SECONDS:
                since = row["at"]
            previous = row["at"]
            sustained |= previous - since >= 30
        return {**latest, "age_seconds": int(age * 10) / 10, "window": {
            "seconds": WINDOW_SECONDS, "samples": len(rows), "cpu_peak_percent": max(values("cpu_percent"), default=None),
            "rss_peak_bytes": max(values("rss_bytes"), default=None),
            "group_peak_bytes": max(values("group_bytes"), default=None),
            "temp_min_free_bytes": min(values("temp_free_bytes"), default=None),
            "sustained_memory_high": sustained,
        }}


def memory_high(row: dict) -> bool:
    limit, used = row["group_limit_bytes"], row["group_bytes"]
    return bool(limit and used is not None and used * 100 >= limit * 85)
