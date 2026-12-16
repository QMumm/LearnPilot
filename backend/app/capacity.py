"""Per-process admission and aggregate counters for the authenticated deployment."""

import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from hashlib import blake2s
from math import ceil
import re
import secrets
import shutil
from threading import Lock
from time import perf_counter as monotonic

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse

from .config import DATA_DIR, get_settings
from .runtime_metrics import STALE_SECONDS, memory_high
from .tenancy import current_namespace
from .constants import JOB_KIND_CREATE_EXAM, JOB_KIND_GRADE_ATTEMPT, JOB_KIND_INGEST, JOB_KIND_TRAINING_PLAN


def operational_health(workers: dict, *, history: dict | None = None, resources: dict | None = None) -> dict:
    """Only probe the managed data volume. Never expose its path or scan tenant databases."""
    settings = get_settings()
    warnings = []
    if workers["stopping"] or workers["alive"] < workers["configured"]:
        warnings.append("workers_unavailable")
    if workers["oldest_notification_sec"] >= settings.queue_warn_seconds:
        warnings.append("queue_delayed")
    if history:
        if history["recent_timeout"]:
            warnings.append("history_timeout")
        if history["waiting"] and history["oldest_wait_ms"] >= history["wait_ms"] / 2:
            warnings.append("history_delayed")
    if resources:
        if resources.get("age_seconds", 0) >= STALE_SECONDS:
            warnings.append("metrics_stale")
        if resources.get("window", {}).get("sustained_memory_high"):
            warnings.append("memory_sustained")
        elif memory_high(resources):
            warnings.append("memory_high")
    try:
        free_mb = shutil.disk_usage(DATA_DIR).free // (1024 * 1024)
    except OSError:
        free_mb = None
        warnings.append("disk_unknown")
    else:
        if free_mb < settings.disk_warn_free_mb:
            warnings.append("disk_low")
    return {"warnings": warnings, "disk_free_mb": free_mb,
            "disk_warn_free_mb": settings.disk_warn_free_mb, "queue_warn_seconds": settings.queue_warn_seconds}


_LABEL_KEY = secrets.token_bytes(32)
_PURPOSES = {"grade_attempt", "create_exam", "ingest", "training_plan", "generate_exam", "extract_kps",
             "grade_subjective", "diagnose", "review_rubric_scope", "review_exam", "training_summary", "connectivity_test"}


def _alias(kind: str, value: str) -> str:
    return blake2s(f"{kind}/{value}".encode("utf-8", "replace"), key=_LABEL_KEY, digest_size=6).hexdigest()


def _p95(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return round(ordered[ceil(len(ordered) * 0.95) - 1] * 1000)


# Starlette copies the request context into the worker thread. Only collect
# timestamps and only publish complete, newly staged submissions.
_submission: ContextVar[dict[str, float] | None] = ContextVar("submission", default=None)
_STEPS = ("start", "admission", "auth", "routing", "freeze", "stage", "commit", "response")


def submission_mark(step: str) -> None:
    if (trace := _submission.get()) is not None:
        trace[step] = monotonic()


def _submission_stats(rows: list) -> dict:
    return {"samples": len(rows), "p95_ms": {
        step: _p95(row[step] - row[previous] for row in rows)
        for previous, step in zip(_STEPS, _STEPS[1:])
    }, "total_p95_ms": _p95(row["response"] - row["start"] for row in rows)}


class ActivityWindow:
    """Bound cardinality by events. Keep only per-process aliases and fixed purpose labels."""

    def __init__(self):
        self._samples = deque(maxlen=512)
        self._lock = Lock()

    def record(self, purpose: str, elapsed: float, failed: bool, *, wait: float | None = None,
               model: str | None = None, tokens: int | None = None) -> None:
        kind = purpose.partition(":")[0]
        key = (_alias("account", current_namespace()), kind if kind in _PURPOSES else "other",
               _alias("model", model) if model is not None else None)
        with self._lock:
            self._samples.append((key, (wait, elapsed, failed, tokens)))

    def snapshot(self) -> list[dict]:
        with self._lock:
            samples = list(self._samples)
        grouped = defaultdict(list)
        for key, sample in samples:
            grouped[key].append(sample)
        rows = []
        for (account, purpose, model), group in grouped.items():
            waits, durations, failures, usage = zip(*group)
            tokens = [t for t in usage if t is not None]
            rows.append({"account": account, "purpose": purpose, "model": model,
                         "samples": len(group), "failed": sum(failures),
                         "wait_p95_ms": _p95(v for v in waits if v is not None), "run_p95_ms": _p95(durations),
                         "reported_tokens": sum(tokens) if tokens else None,
                         "unknown_usage": len(group) - len(tokens) if model else None})
        return sorted(rows, key=lambda row: (-row["failed"], -row["run_p95_ms"], row["account"]))


class JobTimings:
    """Only finalized claims contribute. Never retain references to tenant data."""

    def __init__(self):
        self._lock = Lock()
        kinds = (JOB_KIND_GRADE_ATTEMPT, JOB_KIND_CREATE_EXAM, JOB_KIND_INGEST, JOB_KIND_TRAINING_PLAN)
        self._samples = {kind: deque(maxlen=256) for kind in kinds}
        self._completed = dict.fromkeys(kinds, 0)
        self._failed = dict.fromkeys(kinds, 0)
        self.activity = ActivityWindow()

    def record(self, kind: str, wait: float, elapsed: float, *, failed: bool) -> None:
        if kind not in self._samples:
            return
        self.activity.record(kind, max(0.0, elapsed), failed, wait=max(0.0, wait))
        with self._lock:
            self._completed[kind] += 1
            self._failed[kind] += int(failed)
            self._samples[kind].append((max(0.0, wait), max(0.0, elapsed)))

    def snapshot(self) -> dict:
        with self._lock:
            rows = [(kind, self._completed[kind], self._failed[kind], list(samples))
                    for kind, samples in self._samples.items()]
        return {kind: {"completed": completed, "failed": failed, "samples": len(samples),
                       "wait_p95_ms": _p95(wait for wait, _ in samples),
                       "run_p95_ms": _p95(run for _, run in samples)}
                for kind, completed, failed, samples in rows}


@dataclass
class Traffic:
    active: int = 0
    peak: int = 0
    waiting: int = 0
    delayed: int = 0
    completed: int = 0
    rejected: int = 0
    errors_5xx: int = 0
    slow: int = 0
    yielded: int = 0


def _lane(method: str, path: str) -> str:
    path = path.rstrip("/")
    if method == "POST" and path == "/api/auth/login":
        return "login"
    if (method == "PATCH" and re.fullmatch(r"/api/attempts/[^/]+/answers/[^/]+", path)) or (
        method == "POST" and re.fullmatch(r"/api/attempts/[^/]+/submit", path)
    ):
        return "exam_write"
    if method == "GET" and re.fullmatch(r"/api/jobs/[^/]+/events", path):
        return "stream"
    if method == "POST" and path in {"/api/materials", "/api/materials/paste"}:
        return "upload"
    if re.fullmatch(r"/api/materials/[^/]+/ocr(?:/.*)?", path):
        return "expensive"
    if (method == "GET" and (path in {"/api/training/retests", "/api/stats/weekly"}
                             or re.fullmatch(r"/api/exams/[^/]+/pdf", path))) or (
        method in {"PUT", "POST"} and (
            path in {"/api/settings", "/api/settings/test", "/api/auth/password", "/api/auth/users"}
            or re.fullmatch(r"/api/(?:reviews/[^/]+|training/sessions/[^/]+/items/[^/]+)/answer", path)
            or re.fullmatch(r"/api/attempts/[^/]+/answers/[^/]+/grade", path)
        )
    ):
        return "expensive"
    return "general"


class Capacity:
    """Exam writes may queue before admission. History reads share the admitted expensive slots."""

    def __init__(self):
        self._lock = Lock()
        self._started = monotonic()
        self._waiting: deque[asyncio.Event] = deque()
        self._history_limit = min(get_settings().history_read_slots, get_settings().max_inflight_expensive)
        self._history_slots = asyncio.BoundedSemaphore(self._history_limit)
        self._history = Traffic()
        self._history_waiters: dict[object, float] = {}
        self._history_timeout_at: float | None = None
        self._submissions = deque(maxlen=256)
        self._traffic = {name: Traffic() for name in ("general", "exam_write", "upload", "expensive", "login", "stream")}

    @asynccontextmanager
    async def history_read(self):
        # Already authenticated and admitted. Wait before entering a sync handler so no
        # DB session or worker thread is held while other accounts replay their histories.
        await self.prioritize_exam_writes("expensive", get_settings().history_yield_ms)
        row = self._history
        delayed = self._history_slots.locked()
        if delayed:
            ticket = object()
            with self._lock:
                self._history_waiters[ticket] = monotonic()
                row.waiting += 1
                row.delayed += 1
        try:
            async with asyncio.timeout(get_settings().history_read_wait_ms / 1000):
                await self._history_slots.acquire()
        except TimeoutError:
            with self._lock:
                row.rejected += 1
                self._history_timeout_at = monotonic()
            raise HTTPException(503, "学习记录读取繁忙，请稍后重试",
                                headers={"Retry-After": "3", "Cache-Control": "no-store"}) from None
        finally:
            if delayed:
                with self._lock:
                    del self._history_waiters[ticket]
                    row.waiting -= 1
        with self._lock:
            row.active += 1
            row.peak = max(row.peak, row.active)
        try:
            yield
        finally:
            with self._lock:
                row.active -= 1
                row.completed += 1
            self._history_slots.release()

    async def enter(self, lane: str) -> bool:
        settings = get_settings()
        limit = getattr(settings, f"max_inflight_{lane}")
        with self._lock:
            row = self._traffic[lane]
            if row.active < limit and not row.waiting:
                row.active += 1
                row.peak = max(row.peak, row.active)
                return True
            if lane != "exam_write" or row.waiting >= settings.exam_write_backlog:
                row.rejected += 1
                return False
            ticket = asyncio.Event()
            self._waiting.append(ticket)
            row.waiting += 1
            row.delayed += 1
        # No database connection or worker thread held while waiting. Keep a
        # fixed deadline even if all outstanding requests stop making progress.
        deadline = monotonic() + settings.exam_write_wait_ms / 1000
        try:
            try:
                async with asyncio.timeout(max(0, deadline - monotonic())):
                    await ticket.wait()
            except TimeoutError:
                with self._lock:
                    row.rejected += 1
                return False
            with self._lock:
                if monotonic() >= deadline:
                    row.rejected += 1
                    return False
                row.active += 1
                row.peak = max(row.peak, row.active)
                return True
        finally:
            with self._lock:
                self._waiting.remove(ticket)
                row.waiting -= 1
                self._wake_next(row)

    def _wake_next(self, row: Traffic) -> None:
        # Only the head can claim a slot. If a burst frees several slots, or
        # the notified request is cancelled, the departing head passes it on.
        if self._waiting and row.active < get_settings().max_inflight_exam_write:
            self._waiting[0].set()

    async def prioritize_exam_writes(self, lane: str, max_delay_ms: int) -> None:
        # Already admitted in the original lane, so waiting does not add an
        # unbounded queue. Hold no body, DB connection or thread while yielding.
        settings = get_settings()
        if not max_delay_ms:
            return
        with self._lock:
            writes = self._traffic["exam_write"]
            if not writes.waiting and writes.active < settings.max_inflight_exam_write:
                return
            self._traffic[lane].yielded += 1
        end = monotonic() + max_delay_ms / 1000
        while (left := end - monotonic()) > 0:
            await asyncio.sleep(min(.02, left))
            with self._lock:
                if not writes.waiting and writes.active <= settings.max_inflight_exam_write // 4:
                    return

    def leave(self, lane: str, status: int, elapsed: float, trace: dict | None = None) -> None:
        with self._lock:
            if trace and status == 200 and all(key in trace for key in _STEPS):
                self._submissions.append(trace)
            row = self._traffic[lane]
            row.active -= 1
            if lane == "exam_write":
                self._wake_next(row)
            row.completed += 1
            row.errors_5xx += int(status >= 500)
            row.slow += int(lane != "stream" and elapsed >= 1)

    def snapshot(self) -> dict:
        with self._lock:
            submissions = list(self._submissions)
        timings = _submission_stats(submissions)
        with self._lock:
            now = monotonic()
            oldest = min(self._history_waiters.values(), default=now)
            return {
                "submission": timings,
                "uptime_seconds": int(now - self._started),
                "exam_write_backlog": get_settings().exam_write_backlog,
                "exam_write_wait_ms": get_settings().exam_write_wait_ms,
                "creation_yield_ms": get_settings().creation_yield_ms,
                "history_yield_ms": get_settings().history_yield_ms,
                "history_reads": {"limit": self._history_limit, "wait_ms": get_settings().history_read_wait_ms,
                                  "oldest_wait_ms": int((now - oldest) * 1000),
                                  "recent_timeout": self._history_timeout_at is not None and now - self._history_timeout_at < 300,
                                  "active": self._history.active, "peak": self._history.peak,
                                  "waiting": self._history.waiting, "delayed": self._history.delayed,
                                  "completed": self._history.completed, "timed_out": self._history.rejected},
                "lanes": {name: {**asdict(row), "limit": getattr(get_settings(), f"max_inflight_{name}")}
                          for name, row in self._traffic.items()},
            }


async def limit_history_reads(request: Request):
    if not get_settings().auth_enabled:
        yield
        return
    async with request.app.state.capacity.history_read():
        yield


class CapacityMiddleware:
    def __init__(self, app, capacity: Capacity):
        self.app = app
        self.capacity = capacity

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not get_settings().auth_enabled or (
            scope["method"] == "GET" and scope["path"] in {"/api/health/live", "/api/health/ready"}
        ):
            await self.app(scope, receive, send)
            return
        lane = _lane(scope["method"], scope["path"])
        started = monotonic()
        if not await self.capacity.enter(lane):
            await JSONResponse({"detail": "服务繁忙，请稍后重试"}, status_code=503,
                               headers={"Retry-After": "3", "Cache-Control": "no-store"})(scope, receive, send)
            return
        status = 500
        trace = token = None
        if lane == "exam_write" and scope["method"] == "POST":
            trace = {"start": started, "admission": monotonic()}
            token = _submission.set(trace)

        async def track(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            if scope["method"] == "POST" and scope["path"].rstrip("/") in {
                "/api/materials", "/api/materials/paste", "/api/training/sessions", "/api/exams",
            }:
                await self.capacity.prioritize_exam_writes(lane, get_settings().creation_yield_ms)
            await self.app(scope, receive, track)
        finally:
            # Hold stream and upload capacity until the ASGI response actually ends.
            if token is not None:
                submission_mark("response")
                _submission.reset(token)
            self.capacity.leave(lane, status, monotonic() - started, trace)
