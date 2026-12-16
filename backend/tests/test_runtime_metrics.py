from pathlib import Path
import threading

import pytest

from app import runtime_metrics as metrics


def test_cpu_uses_sample_window_and_allows_multiple_cores(monkeypatch):
    now, cpu = 10, 2
    monkeypatch.setattr(metrics, "monotonic", lambda: now)
    monkeypatch.setattr(metrics, "process_time", lambda: cpu)
    sampler = metrics.RuntimeMetrics()
    assert sampler.snapshot()["cpu_percent"] is None
    now, cpu = 10.25, 2.2
    assert sampler.snapshot()["cpu_percent"] is None
    now, cpu = 12, 5
    row = sampler.snapshot()
    assert row["cpu_percent"] == 150 and row["sample_seconds"] == 2
    assert sampler.snapshot()["cpu_percent"] == 150


@pytest.mark.parametrize("group,limit,expected", [
    ("0::/", "max", (500, None)), ("0::/app", "1000", (500, 1000)),
    ("0::/../hidden", "1000", (None, None)), ("1:memory:/", "1000", (None, None)),
    ("0::/app", "bad", (None, None)),
])
def test_linux_memory_readings_are_optional(monkeypatch, group, limit, expected):
    monkeypatch.setattr(metrics.sys, "platform", "linux")
    monkeypatch.setattr(metrics.os, "sysconf", lambda _: 4096, raising=False)
    values = {"cgroup": group, "memory.current": "500", "memory.max": limit, "statm": "42 23 10"}

    def read(path, **kwargs):
        if path.name not in values:
            raise PermissionError("private location")
        return values[path.name]

    monkeypatch.setattr(Path, "read_text", read)
    sampler = metrics.RuntimeMetrics()
    row = sampler.snapshot()
    assert (row["group_bytes"], row["group_limit_bytes"]) == expected
    assert row["rss_bytes"] == 23 * 4096
    values.clear()
    row = sampler.snapshot()
    assert row["rss_bytes"] is row["group_bytes"] is row["group_limit_bytes"] is None
    assert "private" not in str(row)


def test_peaks_expire_and_sustained_warning_survives_recovery_without_duplicates(monkeypatch):
    from app.capacity import operational_health

    now = 0
    monkeypatch.setattr(metrics, "monotonic", lambda: now)
    monkeypatch.setattr(metrics, "process_time", lambda: now / 2)
    monkeypatch.setattr(metrics, "_rss", lambda: 1000 if now == 0 else 30)
    monkeypatch.setattr(metrics, "_temp_free", lambda: 7 if now == 0 else 80)
    monkeypatch.setattr(metrics, "_group_memory", lambda: (850 if now <= 30 else 400, 1000))
    sampler = metrics.RuntimeMetrics()
    workers = dict(alive=2, configured=2, stopping=False, oldest_notification_sec=0)

    def warnings():
        return [w for w in operational_health(workers, resources=sampler.snapshot())["warnings"] if w.startswith("memory")]

    for now in range(0, 30, 2):
        assert warnings() == ["memory_high"]
    now = 30
    assert warnings() == ["memory_sustained"]
    now = 32
    assert warnings() == ["memory_sustained"]
    row = sampler.snapshot()
    assert row["group_bytes"] == 400 and row["temp_free_bytes"] == 80
    assert row["window"] == dict(seconds=300, samples=17, cpu_peak_percent=50, rss_peak_bytes=1000,
                                  group_peak_bytes=850, temp_min_free_bytes=7, sustained_memory_high=True)
    now = 300
    assert warnings() == []
    assert sampler.snapshot()["window"]["rss_peak_bytes"] == 30
    assert sampler.snapshot()["window"]["temp_min_free_bytes"] == 80
    for now in range(302, 1000, 2):
        row = sampler.snapshot()
    assert row["window"]["samples"] == 150 and row["window"]["group_peak_bytes"] == 400


@pytest.mark.parametrize("interruption", ["gap", "permission", "unlimited", "low"])
def test_sustained_pressure_requires_uninterrupted_readings(monkeypatch, interruption):
    def group():
        if now == 16:
            return {"permission": (None, None), "unlimited": (900, None), "low": (849, 1000)}[interruption]
        return 900, 1000

    def unavailable():
        raise PermissionError("private path")

    sampler = metrics.RuntimeMetrics()
    monkeypatch.setattr(metrics, "monotonic", lambda: now)
    monkeypatch.setattr(metrics, "_group_memory", group)
    monkeypatch.setattr(metrics.tempfile, "gettempdir", unavailable)
    for now in range(0, 34, 2):
        if interruption == "gap" and now in (16, 18):
            continue
        result = sampler.snapshot()
    assert not result["window"]["sustained_memory_high"]
    assert result["window"]["temp_min_free_bytes"] is None and "private" not in str(result)


def test_monitor_samples_independently_and_stops_with_lifespan(monkeypatch):
    sampled = threading.Event()
    calls = []

    def rss():
        calls.append(threading.current_thread())
        if len(calls) >= 2:
            sampled.set()
        return 120

    monkeypatch.setattr(metrics, "_rss", rss)
    sampler = metrics.RuntimeMetrics()
    monkeypatch.setattr(metrics, "SAMPLE_SECONDS", .05)
    with sampler.monitoring():
        assert sampled.wait(2)
        assert calls[0] is threading.current_thread() and calls[1] is not calls[0]
        assert sampler.snapshot()["rss_bytes"] == 120
        assert calls.count(calls[0]) == 1
    assert not calls[1].is_alive()
    with sampler.monitoring():
        assert sampler.snapshot()["window"]["samples"] == 1


def test_stale_readings_become_unknown_without_discarding_recent_peaks(monkeypatch):
    from app.capacity import operational_health

    now = 0
    monkeypatch.setattr(metrics, "monotonic", lambda: now)
    monkeypatch.setattr(metrics, "_rss", lambda: 123)
    sampler = metrics.RuntimeMetrics()
    with sampler.monitoring():
        now = 6
        row = sampler.snapshot()
        assert row["rss_bytes"] is None and row["window"]["rss_peak_bytes"] == 123
        workers = dict(alive=1, configured=1, stopping=False, oldest_notification_sec=0)
        assert "metrics_stale" in operational_health(workers, resources=row)["warnings"]
        now = 300
        assert sampler.snapshot()["window"]["samples"] == 0
