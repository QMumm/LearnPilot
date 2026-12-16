"""Regression tests for the isolated timed workload. Only loopback traffic is used."""

import asyncio
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import capacity_baseline as baseline


class CapacityWorkloadTests(unittest.TestCase):
    def test_single_use_login_releases_its_socket_before_the_next_burst(self):
        async def simulate():
            disconnected = asyncio.Event()

            async def respond(reader, writer):
                try:
                    await reader.readuntil(b"\r\n\r\n")
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
                    await writer.drain()
                    if await reader.read(1) == b"":
                        disconnected.set()
                finally:
                    writer.close()
                    await writer.wait_closed()

            async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
                origin = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                async with baseline.login_probe_client(origin) as client:
                    response = await client.post("/api/auth/login")
                    self.assertEqual(response.json(), {})
                    # The benchmark keeps the probe client alive until the end of the exam.
                    await asyncio.wait_for(disconnected.wait(), 2)

        asyncio.run(simulate())

    def test_alternating_revisions_match_last_rotation_including_partial_lap(self):
        ids = ["first", "second", "third"]
        self.assertEqual(baseline.expected_answers(ids, 5, None), {
            "first": {"value": "B", "seq": 3}, "second": {"value": "A", "seq": 4},
            "third": {"value": "A", "seq": 2},
        })
        self.assertEqual(baseline.expected_answers(ids, 1, None), {"first": {"value": "A", "seq": 0}})
        self.assertEqual(baseline.expected_answers(ids, 5, 5), {
            "first": {"value": "A", "seq": 3}, "second": {"value": "A", "seq": 4},
            "third": {"value": "A", "seq": 2},
        })
        self.assertEqual(baseline.answer(1, 3, 5), {"value": "B", "seq": 1})

    def test_windows_are_disjoint_and_count_errors_without_skewing_percentiles(self):
        report = baseline.Measurements(baseline.Schedule(6, 1000, 2), None)
        report.start = 100
        report.record("save", 200, 4, 101.95)
        report.record("save", 503, 3000, 102)
        report.record("save", 200, 12, 102.01)
        report.record("submit", "transport_error", 4000, 106.25)
        data = report.report(4, 6.5)["sustained"]
        self.assertFalse(data["schedule_met"])
        self.assertEqual(data["missed_rounds"], 2)
        first, second, empty, last = data["windows"]
        self.assertEqual(first["phases"]["save"]["p95_ms"], 4)
        self.assertEqual(second["phases"]["save"]["status"], {"503": 1, "200": 1})
        self.assertEqual(second["phases"]["save"]["p99_ms"], 12)
        self.assertEqual(empty["phases"], {})
        self.assertEqual(last["end_seconds"], 6.5)
        self.assertIsNone(last["phases"]["submit"]["p95_ms"])
        self.assertEqual(baseline.summary(report.samples["save"])["requests"], 3)

    def test_slow_bursts_skip_elapsed_slots_and_stop_at_deadline(self):
        async def simulate():
            now = 0.0
            starts = []

            async def advance(delay):
                nonlocal now
                now += delay

            with patch.object(baseline.time, "perf_counter", lambda: now), patch.object(baseline.asyncio, "sleep", advance):
                async for slot in baseline.Schedule(5, 1000, 2).ticks(0):
                    starts.append((slot, now))
                    now += 2.5 if slot == 0 else .1
            return starts, now

        self.assertEqual(asyncio.run(simulate()), ([(0, 0), (2, 2.5), (3, 3), (4, 4)], 5))
        self.assertEqual(baseline.Schedule(1800, 10000, 15).slots, 180)

    def test_observer_finishes_pending_request_and_keeps_unavailable_sample(self):
        async def simulate():
            report = baseline.Measurements(baseline.Schedule(4, 2000, .01), None)
            started, release = asyncio.Event(), asyncio.Event()

            async def snapshot():
                started.set()
                await release.wait()
                raise ValueError("private payload")

            async with asyncio.timeout(2):
                async with report.observing(snapshot):
                    await started.wait()
                    asyncio.get_running_loop().call_soon(release.set)
            return report.resources

        samples = asyncio.run(simulate())
        self.assertEqual(len(samples), 1)
        self.assertTrue(samples[0]["unavailable"])
        self.assertNotIn("private", str(samples))

    def test_rejects_unbounded_or_incompatible_modes_before_server_setup(self):
        for flags in ("--duration-seconds 7201", "--duration-seconds 0", "--duration-seconds 1 --interval-ms 0",
                      "--duration-seconds 5 --questions 2", "--duration-seconds 7200 --interval-ms 100",
                      "--duration-seconds 20 --window-seconds 1", "--duration-seconds 20 --rounds 10",
                      "--duration-seconds 10 --pause-ms 10", "--duration-seconds 10 --ocr", "--with-files",
                      "--rounds 101", "--window-seconds 2", "--interval-ms 1000",
                      "--restart-batch-size 2", "--verify-restore --restart-batch-size 1",
                      "--verify-restart --restart-batch-size 0", "--verify-restart --restart-batch-size 9",
                      "--users 20 --verify-restart --restart-batch-size 17"):
            with self.subTest(flags=flags), patch.object(sys, "argv", ["baseline", *flags.split()]):
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
                    baseline.main()
                self.assertEqual(exc.exception.code, 2)

    def test_wal_samples_include_only_managed_databases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            user = root / "users" / "private"
            user.mkdir(parents=True)
            self.assertEqual(baseline.wal_bytes(root), 0)
            (root / "accounts.db-wal").write_bytes(b"a")
            (root / "learnpilot.db-wal").write_bytes(b"bb")
            (user / "learnpilot.db-wal").write_bytes(b"ccc")
            (user / "other.db-wal").write_bytes(b"dddd")
            self.assertEqual(baseline.wal_bytes(root), 6)
            with patch.object(Path, "stat", side_effect=PermissionError("private")):
                self.assertIsNone(baseline.wal_bytes(root))

    def test_progress_requires_matching_job_reference_and_terminal_success(self):
        event = 'event: job\ndata: {"kind":"ingest","id":"j","ref_id":"r","status":"succeeded"}\n\n'
        done = "event: done\ndata: {}\n\n"
        response = SimpleNamespace(headers={"content-type": "text/event-stream; charset=utf-8"},
                                   text=": keepalive\n\n" + event + done)
        self.assertTrue(baseline.valid_progress(response, "j", "r"))
        self.assertFalse(baseline.valid_progress(response, "other", "r"))
        self.assertFalse(baseline.valid_progress(response, "j", "other"))
        response.text = (event.replace("succeeded", "queued") + event.replace("succeeded", "running")
                         + event + done).replace("\n", "\r\n")
        self.assertTrue(baseline.valid_progress(response, "j", "r"))
        failed = event.replace("succeeded", "failed")
        for text in [event, done, failed + done, failed + event + done, event + done + failed,
                     event + done + done, event + event + done, event + done + "event: error\ndata: {}"]:
            response.text = text
            self.assertFalse(baseline.valid_progress(response, "j", "r"))


if __name__ == "__main__":
    unittest.main()
