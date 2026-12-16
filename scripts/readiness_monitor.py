"""Poll the public readiness endpoint and emit one JSON line per state change."""

import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import time
from urllib.parse import urlsplit


class ReadinessMonitor:
    def __init__(self, origin, *, https_connection=None):
        url = urlsplit(origin)
        local = url.hostname in {"127.0.0.1", "::1", "localhost"}
        if (not url.hostname or url.username is not None or url.path not in {"", "/"} or url.query or url.fragment
                or not (url.scheme == "https" or (local and url.scheme == "http")) or url.port == 0):
            raise ValueError("Expected a loopback HTTP or HTTPS origin")
        self.connection = (https_connection or HTTPSConnection) if url.scheme == "https" else HTTPConnection
        self.host, self.port = url.hostname, url.port
        self.alerting = False
        self.streak = 0

    def ready(self):
        conn = self.connection(self.host, self.port, timeout=4)
        try:
            conn.request("GET", "/api/health/ready", headers={"Cache-Control": "no-cache"})
            with conn.getresponse() as response:
                if response.status != 200 or response.headers.get_content_type() != "application/json":
                    return False
                body = response.read(4097)
                if len(body) > 4096:
                    return False
                result = json.loads(body)
                return isinstance(result, dict) and result.get("status") == "ok"
        except (OSError, HTTPException, ValueError, RecursionError):
            return False
        finally:
            conn.close()

    def sample(self):
        ready = self.ready()
        # A sample consistent with the current state cancels a pending transition.
        if ready == (not self.alerting):
            self.streak = 0
            return None
        self.streak += 1
        if self.streak < (2 if ready else 3):
            return None
        self.alerting = not ready
        self.streak = 0
        return {"event": "readiness_recovered" if ready else "readiness_failed",
                "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--interval", default=15, type=int, help="Seconds between probes (1-300)")
    parser.add_argument("--once", action="store_true", help="Check once and return nonzero if unavailable")
    args = parser.parse_args()
    if not 1 <= args.interval <= 300:
        parser.error("Use an interval of 1-300 seconds")
    try:
        monitor = ReadinessMonitor(args.base_url)
    except ValueError:
        parser.error("Expected a loopback HTTP or HTTPS origin")
    if args.once:
        ok = monitor.ready()
        print(json.dumps({"ready": ok}))
        return 0 if ok else 1
    while True:
        event = monitor.sample()
        if event:
            print(json.dumps(event), flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
