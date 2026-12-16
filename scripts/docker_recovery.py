"""Test prebuilt LearnPilot images with disposable Linux volumes on local Docker."""

import argparse
from functools import partial
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import subprocess
import tempfile
import time

import deploy_smoke
from deploy_smoke import require
from readiness_monitor import ReadinessMonitor
from recovery_drill import Account, HANDOUT, Material, Paper, prepare_deployment, verify_accounts

ROOT = Path(__file__).resolve().parents[1]
HTTP_ORIGIN = "http://127.0.0.1:8080"
HTTPS_HOST = "localhost"
HTTPS_PORT = 8443
HTTPS_ORIGIN = f"https://{HTTPS_HOST}:{HTTPS_PORT}"
DATA_VOLUMES = ("learnpilot_data", "recovery")
TLS_VOLUMES = ("caddy_data", "caddy_config")

# Run inside the backup container, before any application process opens the restored DBs.
CHECK_RESTORE = """
from pathlib import Path
import hashlib, json, os, sqlite3, stat
root = Path('/backups/restored')
original = Path('/app/data')
assert os.geteuid() == os.getegid() == 10001
for path, mode in [(root.parent, 0o700), (root, 0o700), (root.parent / 'server.zip', 0o600)]:
    info = path.stat()
    assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (10001, 10001, mode)
users = 'SELECT id, username, namespace FROM users ORDER BY id'
with sqlite3.connect('file:/backups/restored/accounts.db?mode=ro', uri=True) as db:
    accounts = db.execute(users).fetchall()
    assert len(accounts) == 4
    assert db.execute('SELECT count(*) FROM sessions').fetchone()[0] == 0
with sqlite3.connect('file:/app/data/accounts.db?mode=ro', uri=True) as db:
    assert db.execute(users).fetchall() == accounts
    sessions = db.execute('SELECT count(*) FROM sessions').fetchone()[0]
    assert sessions > 0

def materials(directory, mount):
    files = {}
    for _, _, namespace in accounts:
        tenant = directory if namespace == 'local' else directory / 'users' / namespace
        with sqlite3.connect((tenant / 'learnpilot.db').as_uri() + '?mode=ro', uri=True) as db:
            for ref, stored in db.execute('SELECT id, stored_path FROM materials'):
                relative = Path(stored).relative_to(mount)
                path = (directory / relative).resolve(strict=True)
                assert path.is_relative_to(tenant / 'uploads')
                with path.open('rb') as handle:
                    files[namespace, ref] = relative, hashlib.file_digest(handle, 'sha256').digest()
    return files

uploads = materials(original, original)
assert len(uploads) == 2 and uploads == materials(root, original / 'restored')
print(json.dumps(dict(accounts=len(accounts), verified_uploads=len(uploads), revoked_sessions=sessions,
                      archive_bytes=(root.parent / 'server.zip').stat().st_size)))
"""


def cleanup_volumes(docker, project, *, https=False):
    # Compose drops unused volumes from the merged config when switching mounts.
    require(re.fullmatch(r"lp-recovery-[0-9a-f]{16}", project), "Unexpected project name")
    expected = {f"{project}_{key}" for key in DATA_VOLUMES + (TLS_VOLUMES if https else ())}
    present = expected.intersection(docker("volume", "ls", "-q", capture=True).splitlines())
    for name in sorted(present):
        labels = json.loads(docker("volume", "inspect", "--format", "{{json .Labels}}", name, capture=True))
        require(labels and labels.get("com.docker.compose.project") == project
                and labels.get("com.docker.compose.volume") == name.removeprefix(project + "_"),
                "Refusing to remove a volume without matching test labels")
    if present:
        docker("volume", "rm", *sorted(present))
    require(expected.isdisjoint(docker("volume", "ls", "-q", capture=True).splitlines()),
            "Test volumes still present")


def gateway_connection(docker, stack):
    deadline = time.monotonic() + 30
    while True:
        try:
            ca = docker(*stack, "exec", "-T", "gateway", "cat", "/data/caddy/pki/authorities/local/root.crt",
                        capture=True, quiet=True)
            break
        except subprocess.CalledProcessError:
            require(time.monotonic() < deadline, "Temporary gateway CA was not created")
            time.sleep(0.5)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=ca)
    # Send localhost in SNI and verify its certificate. The published port
    # is IPv4 only, so avoid a failed ::1 connection before every request.
    return partial(HTTPSConnection, context=context, source_address=("127.0.0.1", 0))


def require_gateway_outage(connect):
    # A verified TLS response with a bad gateway status proves the gateway
    # stayed up and the monitor was seeing an outage behind it.
    connection = connect(HTTPS_HOST, HTTPS_PORT, timeout=6)
    try:
        connection.request("GET", "/api/health/ready")
        with connection.getresponse() as response:
            require(response.status == 502, "Expected the running HTTPS gateway to report HTTP 502")
    finally:
        connection.close()


def wait_for_readiness(monitor):
    deadline = time.monotonic() + 20
    while not monitor.ready():
        require(time.monotonic() < deadline, "Proxy readiness timed out")
        time.sleep(0.5)


def sample_events(monitor, samples):
    events = []
    for index in range(samples):
        if index:
            time.sleep(1)
        event = monitor.sample()
        if event:
            events.append(event["event"])
    return events


def drill(directory, tag, *, https=False):
    project = "lp-recovery-" + secrets.token_hex(8)
    print(f"Isolated Docker project {project}", flush=True)
    origin = HTTPS_ORIGIN if https else HTTP_ORIGIN
    profile = "deploy/compose.drill-https.yaml" if https else "deploy/compose.ci.yaml"
    services = ("backend", "frontend", "gateway") if https else ("backend", "frontend")
    env = dict(os.environ, DOMAIN=HTTPS_HOST if https else "learnpilot-ci.invalid", ACME_EMAIL="ci@example.invalid",
               RELEASE_TAG=tag, AUTH_ADMIN_USERNAME="admin", COMPOSE_PROFILES="", LLM_PROVIDER="mock",
               COMPOSE_DISABLE_ENV_FILE="1")
    admin, learner = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    password = directory / "admin.txt"
    password.write_text(admin, encoding="utf-8")
    password.chmod(0o644)  # The private parent is 0700. Container UID 10001 reads the bind mount.
    override = directory / "test.json"
    override.write_text(json.dumps({"secrets": {"admin_password": {"file": password.as_posix()}},
                                    "volumes": {"recovery": {}}}), encoding="utf-8")
    restored = directory / "restore.json"
    restored.write_text(json.dumps({"services": {"backend": {
        "volumes": ["recovery:/app/data"],
        "environment": {"LEARNPILOT_DATA_DIR": "/app/data/restored"}
    }}}), encoding="utf-8")
    base = ["compose", "--env-file", str(directory / "empty.env"), "-p", project,
            "-f", "compose.yaml", "-f", profile, "-f", str(override)]
    (directory / "empty.env").touch()
    recovered = [*base, "-f", str(restored)]

    def docker(*args, capture=False, source=None, quiet=False):
        result = subprocess.run(["docker", *args], cwd=ROOT, env=env, input=source, text=True, encoding="utf-8",
                                stdout=subprocess.PIPE if capture else None, stderr=subprocess.DEVNULL if quiet else None,
                                check=True, timeout=240)
        return result.stdout.strip() if capture else None

    def start(stack, volume):
        docker(*stack, "up", "--no-build", "--pull", "never", "-d", "--wait", "--wait-timeout", "180",
               *services)
        container = docker(*stack, "ps", "-q", "backend", capture=True)
        mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", container, capture=True))
        data = [m for m in mounts if m["Destination"] == "/app/data"]
        require(len(data) == 1 and data[0].get("Name") == volume and data[0]["RW"], "Wrong application volume")
        require(docker(*stack, "exec", "-T", "backend", "id", "-u", capture=True) == "10001", "Wrong backend user")

    original, target = project + "_learnpilot_data", project + "_recovery"
    require(not docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={project}", capture=True),
            "Test project already in use")
    existing = docker("volume", "ls", "-q", capture=True).splitlines()
    require(all(f"{project}_{key}" not in existing for key in DATA_VOLUMES + (TLS_VOLUMES if https else ())),
            "Test volumes already exist")
    try:
        start(base, original)
        connect = gateway_connection(docker, base) if https else None
        monitor = ReadinessMonitor(origin, https_connection=connect)
        wait_for_readiness(monitor)
        gateway = {}
        if https:
            _, headers = deploy_smoke.Client(origin, https_connection=connect).request("/api/health/ready")
            require(headers.get("Strict-Transport-Security") == "max-age=31536000", "Missing gateway HSTS policy")
            gateway = {"gateway_version": docker(*base, "exec", "-T", "gateway", "caddy", "version", capture=True).split()[0],
                       "verified_server_certificate": True, "verified_hsts": True, "verified_secure_cookie": True}
        docker(*base, "exec", "-T", "frontend", "nginx", "-t")
        deploy_smoke.run(origin, "admin", admin, https_connection=connect)
        fixture = prepare_deployment(origin, "admin", admin, learner, https_connection=connect)
        require(monitor.ready(), "Proxy was not ready before shutdown")
        docker(*base, "stop", "frontend", "backend")
        if https:
            require_gateway_outage(connect)
            gateway["verified_gateway_outage_status"] = 502
        events = sample_events(monitor, 4)
        require(events == ["readiness_failed"], "Expected one outage alert while stopped")

        # Initialize the empty second volume at the image's UID-owned data directory.
        run = ["run", "--rm", "--no-deps", "-T", "--entrypoint", "python"]
        docker(*recovered, *run, "backend", "-c", "from pathlib import Path; Path('/app/data').chmod(0o700)")
        maintenance = [*base, *run, "-v", target + ":/backups", "backend"]
        started = time.monotonic()
        docker(*maintenance, "/app/scripts/server_backup.py", "backup", "--data-dir", "/app/data",
               "--output", "/backups/server.zip", capture=True)
        docker(*maintenance, "/app/scripts/server_backup.py", "restore", "/backups/server.zip",
               "--destination", "/backups/restored", "--material-root", "/app/data/restored", capture=True)
        offline = json.loads(docker(*maintenance, "-", source=CHECK_RESTORE, capture=True))
        restart = time.monotonic()
        start(recovered, target)
        wait_for_readiness(monitor)
        ready = time.monotonic()
        events.extend(sample_events(monitor, 3))
        require(events == ["readiness_failed", "readiness_recovered"], "Missing recovery alert")
        paper = Paper(**fixture["paper"])
        account = Account(fixture["username"], learner, fixture["user_id"], paper,
                          Material(paper.subject, fixture["material_id"], HANDOUT))
        checks = verify_accounts(origin, [account], https_connection=connect)
        deploy_smoke.run(origin, "admin", admin, https_connection=connect)
        return {"mode": "docker-linux-named-volumes-mock", "transport": "https" if https else "http",
                "image_tag": tag, **offline, **gateway,
                "backup_restore_check_seconds": round(restart - started, 3),
                "compose_start_check_seconds": round(ready - restart, 3),
                "proxy_smoke_passes": 2, "readiness_events": events, "recovery": checks}
    finally:
        docker(*base, "down")
        cleanup_volumes(docker, project, https=https)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="local", help="Local tag of both prebuilt images")
    parser.add_argument("--https", action="store_true", help="Use a local Caddy gateway with an isolated CA on port 8443")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Choose a new output filename")
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=logs, prefix="docker-drill-") as directory:
        report = drill(Path(directory), args.tag, https=args.https)
    report["test_volumes_removed"] = True
    print(json.dumps(report, indent=2))
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            print(json.dumps(report, indent=2), file=stream)


if __name__ == "__main__":
    main()
