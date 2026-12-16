import os
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from deploy_init import initialize


class DeploymentInitTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        (self.root / "deploy").mkdir()
        (self.root / "deploy" / ".env.example").write_text("DOMAIN=learn.example.com\nACME_EMAIL=admin@example.com\n", encoding="utf-8")

    def test_generates_random_secret_and_preserves_existing_configuration(self):
        initialize(self.root, "learn.example.net", "ops@example.net")
        secret = (self.root / "runtime" / "admin_password.txt").read_text()
        self.assertGreaterEqual(len(secret.strip()), 32)
        self.assertIn("DOMAIN=learn.example.net", (self.root / ".env").read_text())
        if os.name != "nt":
            self.assertEqual((self.root / "runtime").stat().st_mode & 0o777, 0o700)
            self.assertEqual((self.root / "runtime" / "admin_password.txt").stat().st_mode & 0o777, 0o644)
        with self.assertRaisesRegex(ValueError, "preserved"):
            initialize(self.root, "learn.example.net", "ops@example.net")
        self.assertEqual((self.root / "runtime" / "admin_password.txt").read_text(), secret)

    def test_rejects_config_injection_before_writing_files(self):
        for domain, email in (("example.net\nAUTH_ENABLED=false", "ops@example.net"), ("http://example.net", "ops@example.net"), ("example.net", "ops@example.net\nDOMAIN=evil.example")):
            with self.assertRaises(ValueError):
                initialize(self.root, domain, email)
        self.assertFalse((self.root / ".env").exists())
        self.assertFalse((self.root / "runtime").exists())

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose CLI is required to verify dotenv interpolation")
    def test_compose_keeps_literal_dollars_and_apostrophes_in_email(self):
        version = subprocess.run(["docker", "compose", "version"], capture_output=True, timeout=20)
        if version.returncode != 0:
            self.skipTest("Docker Compose plugin is unavailable")
        compose = self.root / "compose.json"
        compose.write_text(json.dumps({"services": {"gateway": {"image": "caddy:2", "environment": {"ACME_EMAIL": "${ACME_EMAIL}"}}}}), encoding="utf-8")
        email = "o'hara+$DOMAIN@example.net"
        initialize(self.root, "learn.example.net", email)
        environment = {key: value for key, value in os.environ.items() if key.upper() not in {"ACME_EMAIL", "DOMAIN"}}
        environment["DOMAIN"] = "unexpected-interpolation"
        result = subprocess.run(["docker", "compose", "--env-file", str(self.root / ".env"), "-f", str(compose), "config", "--environment"], env=environment, cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        resolved = next(line.partition("=")[2] for line in result.stdout.splitlines() if line.startswith("ACME_EMAIL="))
        self.assertEqual(resolved, email)


if __name__ == "__main__":
    unittest.main()
