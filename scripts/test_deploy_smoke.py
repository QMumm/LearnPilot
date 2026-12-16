"""Deployment smoke transport preserves sessions and verifies real responses."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from email.message import Message
import json
import threading
import unittest
from unittest.mock import patch

from deploy_smoke import Client, SmokeFailure


class SmokeTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.received = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                self.respond()

            def do_POST(self):
                self.respond()

            def respond(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                cls.received.append((self.command, self.path, self.headers, body))
                status = 401 if self.path == "/api/denied" else (302 if self.path == "/api/redirect" else 200)
                payload = json.dumps({"ok": True}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                if self.path == "/api/redirect":
                    self.send_header("Location", "/api/private")
                if self.path == "/api/login":
                    self.send_header("Set-Cookie", "session=private-cookie; HttpOnly; Path=/; SameSite=Strict")
                elif self.path == "/api/logout":
                    self.send_header("Set-Cookie", "session=; Max-Age=0; Path=/")
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()
        cls.origin = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.worker.join(5)
        cls.server.server_close()

    def test_cookies_origins_identity_and_json_survive_transport(self):
        client = Client(self.origin)
        self.assertEqual(client.json("/api/login", method="POST", payload={"sample": "value"}), {"ok": True})
        client.user_id = "confirmed-account"
        client.json("/api/private?mode=check")
        _method, path, headers, _body = self.received[-1]
        self.assertEqual(path, "/api/private?mode=check")
        self.assertEqual(headers["Cookie"], "session=private-cookie")
        self.assertEqual(headers["X-LearnPilot-User"], "confirmed-account")
        self.assertNotEqual(headers.get("Connection", "").lower(), "close")
        client.json("/api/logout", method="POST")
        self.assertEqual(self.received[-1][2]["Origin"], self.origin)
        client.json("/api/private")
        self.assertIsNone(self.received[-1][2].get("Cookie"))

    def test_http_error_is_read_and_checked_instead_of_being_accepted_blindly(self):
        client = Client(self.origin)
        self.assertEqual(client.json("/api/denied", expected=401), {"ok": True})
        with self.assertRaisesRegex(SmokeFailure, "expected HTTP 200, received 401"):
            client.request("/api/denied")

    def test_response_read_failures_remain_transport_failures(self):
        with patch("deploy_smoke.HTTPConnection") as constructor:
            response = constructor.return_value.getresponse.return_value.__enter__.return_value
            response.read.side_effect = ConnectionResetError("private diagnostic")
            with self.assertRaisesRegex(SmokeFailure, r"Transport failed.*ConnectionResetError"):
                Client(self.origin).request("/api/private")
            constructor.return_value.close.assert_called_once()

    def test_https_can_use_the_local_gateway_transport(self):
        with patch("http.client.HTTPSConnection") as constructor:
            response = constructor.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.headers = {"Cache-Control": "no-store"}
            response.read.return_value = b""
            Client("https://localhost:8443", https_connection=constructor).request("/api/health/ready")
        constructor.assert_called_once_with("localhost", 8443, timeout=20)

    def test_https_requires_secure_on_the_session_cookie_itself(self):
        client = Client("https://localhost:8443")
        headers = Message()
        headers.add_header("Set-Cookie", "learnpilot_session=my-secure-token; HttpOnly; SameSite=Strict")
        headers.add_header("Set-Cookie", "other=a; Secure")
        with patch.object(client, "request", return_value=({"id": "test"}, headers)):
            with self.assertRaisesRegex(SmokeFailure, "cookie must be Secure"):
                client.login("demo", "synthetic")

    def test_redirects_are_rejected_and_encoded_paths_are_preserved(self):
        client = Client(self.origin)
        with self.assertRaisesRegex(SmokeFailure, "received 302"):
            client.request("/api/redirect")
        self.assertEqual(self.received[-1][1], "/api/redirect")
        Client(self.origin + "/prefix%20path").request("/encoded%2Fpath?value=%2B%20%26")
        self.assertEqual(self.received[-1][1], "/prefix%20path/encoded%2Fpath?value=%2B%20%26")


if __name__ == "__main__":
    unittest.main()
