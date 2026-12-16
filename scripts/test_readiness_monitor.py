"""Check availability transitions without external network access."""

from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
import json
from threading import Thread
from unittest import TestCase
from unittest.mock import MagicMock, patch

import readiness_monitor as monitor


class ReadinessTests(TestCase):
    def setUp(self):
        self.probe = monitor.ReadinessMonitor("http://127.0.0.1:8080")

    def test_transient_outages_and_unstable_recovery(self):
        samples = [False, False, True, False, False, False, False, True, False, True, True, True]
        with patch.object(self.probe, "ready", side_effect=samples):
            alerts = [(i, event["event"]) for i in range(len(samples)) if (event := self.probe.sample())]
        self.assertEqual(alerts, [(5, "readiness_failed"), (10, "readiness_recovered")])

    def test_only_valid_json_from_ready_counts(self):
        self.probe.connection = MagicMock()
        conn = self.probe.connection.return_value
        reply = conn.getresponse.return_value.__enter__.return_value
        valid = b'{"status":"ok"}'
        cases = [(200, "application/json", valid, True), (200, "text/html", valid, False),
                 (302, "application/json", valid, False), (503, "application/json", valid, False),
                 (200, "application/json", b'{"status":"unavailable"}', False),
                 (200, "application/json", b'invalid', False), (200, "application/json", b'[]', False),
                 (200, "application/json", valid + b' ' * 4096, False)]
        for status, mime, body, expected in cases:
            reply.status = status
            reply.headers.get_content_type.return_value = mime
            reply.read.return_value = body
            with self.subTest(status=status, mime=mime, size=len(body)):
                self.assertIs(self.probe.ready(), expected)
        self.assertEqual(conn.close.call_count, len(cases))
        self.assertEqual(conn.request.call_args.args, ("GET", "/api/health/ready"))

    def test_timeout_closes_connection_without_logging_response(self):
        self.probe.connection = MagicMock()
        conn = self.probe.connection.return_value
        conn.request.side_effect = TimeoutError("private details")
        self.assertFalse(self.probe.ready())
        conn.close.assert_called_once()

    def test_rejects_unsupported_origins(self):
        for origin in ("https://name:password@example.org", "http://example.org", "https://example.org/path",
                       "http://localhost:0", "https://example.org?token=x", "ftp://localhost"):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                monitor.ReadinessMonitor(origin)

    def test_once_returns_immediate_failure(self):
        with patch("sys.argv", ["probe", "--base-url", "https://example.org", "--once"]), \
                patch.object(monitor.ReadinessMonitor, "ready", return_value=False), redirect_stdout(StringIO()) as out:
            self.assertEqual(monitor.main(), 1)
            self.assertEqual(out.getvalue().strip(), '{"ready": false}')

    def test_monitor_cli_emits_only_transitions_over_loopback_http(self):
        statuses = [200, 503, 503, 503, 503, 200, 200, 200]
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status = statuses[len(requests)]
                requests.append(self.path)
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}' if status == 200 else b'private diagnostic')

            def log_message(self, *_args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            worker.start()
            try:
                origin = f"http://127.0.0.1:{server.server_port}"
                sleeps = [None] * (len(statuses) - 1) + [KeyboardInterrupt]
                with patch("sys.argv", ["probe", "--base-url", origin]), redirect_stdout(StringIO()) as out, \
                        patch.object(monitor.time, "sleep", side_effect=sleeps), self.assertRaises(KeyboardInterrupt):
                    monitor.main()
            finally:
                server.shutdown()
                worker.join(5)
        self.assertEqual(requests, ["/api/health/ready"] * len(statuses))
        events = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([item["event"] for item in events], ["readiness_failed", "readiness_recovered"])
        self.assertTrue(all(set(item) == {"time", "event"} for item in events))
