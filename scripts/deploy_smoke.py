"""Exercise a running, isolated authenticated deployment using the standard library.

Creates two disposable accounts and one small study material. Run only against a
test installation: the caller is responsible for deleting the test data volume.
Passwords are read from a file or generated in memory and are never printed.
"""

import argparse
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from http.cookies import SimpleCookie
import json
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit
from urllib.request import Request


class SmokeFailure(RuntimeError):
    pass


def require(condition: bool, description: str) -> None:
    if not condition:
        raise SmokeFailure(description)


class Client:
    def __init__(self, base_url: str, *, https_connection=None):
        self.base_url = base_url.rstrip("/")
        self.https_connection = https_connection or HTTPSConnection
        self.cookies = CookieJar()
        self.user_id: str | None = None

    def request(self, path: str, *, method: str = "GET", payload=None, expected: int = 200, origin: str | None = None, confirmed_user: str | None = None, chunked: bool = False):
        headers = {"Accept": "application/json"}
        identity = confirmed_user if confirmed_user is not None else self.user_id
        if identity and path not in {"/api/auth/status", "/api/auth/login"}:
            headers["X-LearnPilot-User"] = identity
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
            if chunked:
                # Preserve real chunked framing for the request-body checks.
                data = iter([data[index:index + 1024] for index in range(0, len(data), 1024)])
        if method not in {"GET", "HEAD"}:
            headers["Origin"] = self.base_url if origin is None else origin
        request = Request(self.base_url + path, data=data, headers=headers, method=method)
        self.cookies.add_cookie_header(request)
        destination = urlsplit(request.full_url)
        target = destination.path or "/"
        if destination.query:
            target += "?" + destination.query
        connection_type = self.https_connection if destination.scheme == "https" else HTTPConnection
        connection = connection_type(destination.hostname, destination.port, timeout=20)
        try:
            # urllib's HTTPHandler forces Connection: close. A server that
            # rejects a streaming body early can then reset the socket while
            # urllib is still sending its tail, losing a valid 413 response.
            # Keep this one exchange alive until its response is fully read;
            # then close it explicitly. No server-side draining is required.
            connection.request(request.get_method(), target, body=request.data,
                               headers=dict(request.header_items()), encode_chunked=chunked)
            with connection.getresponse() as response:
                self.cookies.extract_cookies(response, request)
                status = response.status
                body = response.read()
                result_headers = response.headers
        except (HTTPException, OSError) as error:
            raise SmokeFailure(f"Transport failed for {method} {path} ({type(error).__name__})") from None
        finally:
            connection.close()
        require(status == expected, f"{method} {path}: expected HTTP {expected}, received {status}")
        if path.startswith("/api/"):
            require("no-store" in result_headers.get("Cache-Control", "").lower(), f"{path}: API response must not be cached")
        if body and "application/json" in result_headers.get("Content-Type", ""):
            try:
                body = json.loads(body)
            except (ValueError, UnicodeDecodeError):
                raise SmokeFailure(f"{path}: invalid JSON response") from None
        return body, result_headers

    def json(self, path: str, **kwargs):
        body, _headers = self.request(path, **kwargs)
        require(isinstance(body, (dict, list)), f"{path}: expected a JSON object or list")
        return body

    def login(self, username: str, password: str):
        user, headers = self.request("/api/auth/login", method="POST", payload={"username": username, "password": password})
        require(isinstance(user, dict) and user.get("id"), "Login did not return a user")
        self.user_id = user["id"]
        cookies = SimpleCookie()
        for header in headers.get_all("Set-Cookie", []):
            cookies.load(header)
        cookie = cookies.get("learnpilot_session")
        require(cookie and cookie["httponly"] and cookie["samesite"].lower() == "strict",
                "Login cookie is missing browser security attributes")
        if self.base_url.startswith("https://"):
            require(cookie["secure"] is True, "HTTPS login cookie must be Secure")
        require(self.json("/api/auth/me").get("id") == user["id"], "Session cookie was not accepted")
        return user


class AssetParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        source = attributes.get("src", "")
        if tag == "script" and source.startswith("/assets/"):
            self.scripts.append(source)


def run(base_url: str, username: str, password: str, *, https_connection=None) -> None:
    anonymous = Client(base_url, https_connection=https_connection)
    require(anonymous.json("/api/auth/status").get("enabled") is True, "Deployment authentication must be enabled")
    require(anonymous.json("/api/health/ready").get("status") == "ok", "Deployment is not ready")
    anonymous.request("/api/subjects", expected=401)
    anonymous.request("/api/auth/login", method="POST", expected=413,
                      payload={"username": "budget-check", "password": "x" * (17 * 1024)})
    anonymous.request("/api/auth/login", method="POST", expected=413, chunked=True,
                      payload={"username": "budget-check", "password": "x" * (17 * 1024)})
    print("PASS anonymous access, request budget and readiness")

    html, headers = anonymous.request("/materials/unknown")
    require("text/html" in headers.get("Content-Type", ""), "Nested frontend route did not return HTML")
    require(isinstance(html, bytes) and b'id="root"' in html, "Nested frontend route lost the SPA entry point")
    require("no-store" in headers.get("Cache-Control", ""), "SPA entry point must not be cached")
    require("script-src 'self'" in headers.get("Content-Security-Policy", ""), "SPA security policy is missing")
    assets = AssetParser()
    assets.feed(html.decode("utf-8"))
    require(bool(assets.scripts), "Production HTML has no built JavaScript asset")
    _asset, asset_headers = anonymous.request(assets.scripts[0])
    require("immutable" in asset_headers.get("Cache-Control", ""), "Hashed production assets must be immutable")
    _missing, missing_headers = anonymous.request("/assets/deploy-smoke-missing.js", expected=404)
    require("no-store" in missing_headers.get("Cache-Control", ""), "Missing assets must not have an immutable cache entry")
    print("PASS SPA fallback, static assets and security headers")

    admin = Client(base_url, https_connection=https_connection)
    user = admin.login(username, password)
    require(user.get("is_admin") is True, "Smoke account must be an administrator")
    admin.request("/api/auth/logout", method="POST", origin="https://untrusted-origin.invalid", expected=403)
    admin.json("/api/auth/me")
    unknown = admin.json("/api/deploy-smoke-missing", expected=404)
    require("detail" in unknown, "Unknown API route returned a frontend page")
    print("PASS cookie authentication, Origin checks and API routing")

    suffix = secrets.token_hex(5)
    accounts = []
    for label in ("a", "b"):
        name = f"smoke-{suffix}-{label}"
        secret = secrets.token_urlsafe(24)
        created = admin.json("/api/auth/users", method="POST", payload={"username": name, "password": secret}, expected=201)
        client = Client(base_url, https_connection=https_connection)
        require(client.login(name, secret)["id"] == created["id"], "Created account could not establish a session")
        client.request("/api/auth/users", expected=403)
        accounts.append(client)
    learner, other = accounts
    original_schedule = learner.json("/api/settings/review")
    learner.request("/api/settings/review", method="PUT", payload={"intervals_days": [5, 10, 20], "failure_days": 2},
                    confirmed_user=other.user_id, expected=401)
    require(learner.json("/api/settings/review") == original_schedule, "A stale account identity changed current settings")
    subjects = learner.json("/api/subjects")
    require(isinstance(subjects, list) and bool(subjects), "New account has no learning space")
    subject_id = subjects[0]["id"]
    other_subjects = other.json("/api/subjects")
    require(all(item["id"] != subject_id for item in other_subjects), "Two accounts share a learning-space ID")
    material = learner.json("/api/materials/paste", method="POST", expected=201, payload={
        "subject_id": subject_id,
        "title": "Deployment smoke material",
        "text": "# Binary search\nBinary search finds an item in a sorted sequence by comparing the middle element and halving the remaining search range. Its time complexity is O(log n). The sequence must be ordered before binary search can be used.",
    })
    material_id = material["id"]
    deadline = time.monotonic() + 90
    while True:
        detail = learner.json(f"/api/materials/{material_id}")
        status = detail.get("status")
        if status == "ready" and (detail.get("job") or {}).get("status") == "succeeded":
            break
        require(status != "failed", "Background material ingestion failed")
        require(time.monotonic() < deadline, "Background material ingestion timed out")
        time.sleep(0.5)
    require(bool(detail.get("chunks")) and bool(detail.get("knowledge_points")), "Ingestion did not persist parsed content and knowledge points")
    events, event_headers = learner.request(f"/api/jobs/{detail['job']['id']}/events")
    require("text/event-stream" in event_headers.get("Content-Type", "") and b"event: job" in events and b"event: done" in events, "Job events did not pass through the production proxy")
    require(learner.json("/api/materials")[0]["id"] == material_id, "Owner cannot list the ingested material")
    require(other.json("/api/materials") == [], "Material list exposed another account's data")
    other.request(f"/api/materials/{material_id}", expected=404)
    other.request(f"/api/materials/{material_id}", method="DELETE", expected=404)
    other.request("/api/materials/paste", method="POST", expected=404, payload={
        "subject_id": subject_id, "title": "Cross-account write", "text": "This write must be rejected without modifying the other learning space.",
    })
    require(learner.json(f"/api/materials/{material_id}").get("status") == "ready", "Cross-account request changed owner data")
    print("PASS account permissions, independent databases and real background ingestion")

    learner.request("/api/auth/logout", method="POST", expected=204)
    learner.request("/api/auth/me", expected=401)
    learner.request("/api/materials", expected=401)
    admin.request("/api/auth/logout", method="POST", expected=204)
    admin.request("/api/auth/me", expected=401)
    print("PASS logout revokes authenticated access")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Origin of the isolated test deployment")
    parser.add_argument("--password-file", type=Path, required=True, help="Administrator password file; contents are not logged")
    parser.add_argument("--username", default="admin")
    args = parser.parse_args()
    parsed = urlsplit(args.base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        parser.error("--base-url must be an HTTP(S) origin without credentials")
    try:
        password = args.password_file.read_text(encoding="utf-8").strip()
        require(12 <= len(password) <= 128, "Administrator password file must contain 12–128 characters")
        run(args.base_url.rstrip("/"), args.username, password)
    except (OSError, SmokeFailure, KeyError, TypeError, ValueError) as error:
        # Include no HTTP response bodies, request payloads or credentials.
        message = str(error) if isinstance(error, SmokeFailure) else type(error).__name__
        parser.exit(1, f"FAIL deployment smoke: {message}\n")


if __name__ == "__main__":
    main()
