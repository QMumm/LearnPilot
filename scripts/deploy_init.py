"""Create first-deployment configuration without overwriting existing secrets."""

import argparse
from pathlib import Path
import re
import secrets


def initialize(root: Path, domain: str, email: str) -> None:
    domain = domain.strip().lower()
    if len(domain) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain):
        raise ValueError("Use a public DNS hostname without scheme, port or path")
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", email):
        raise ValueError("Use a valid ACME contact email")
    config = root / ".env"
    runtime = root / "runtime"
    secret = runtime / "admin_password.txt"
    if config.exists() or runtime.exists():
        raise ValueError("Existing .env or runtime directory preserved; configure it manually")
    template = (root / "deploy" / ".env.example").read_text(encoding="utf-8")
    # Compose interpolates dollars in unquoted/double-quoted dotenv values.
    # A quoted literal preserves valid email characters, including apostrophes.
    quoted_email = "'" + email.replace("'", "\\'") + "'"
    contents = template.replace("DOMAIN=learn.example.com", f"DOMAIN={domain}").replace("ACME_EMAIL=admin@example.com", f"ACME_EMAIL={quoted_email}")
    runtime.mkdir(mode=0o700)
    # Compose file-backed secrets preserve file permissions. A private parent
    # directory protects the host copy while UID 10001 can read its bind mount.
    runtime.chmod(0o700)
    try:
        with secret.open("x", encoding="utf-8") as stream:
            stream.write(secrets.token_urlsafe(32) + "\n")
        secret.chmod(0o644)
        with config.open("x", encoding="utf-8") as stream:
            stream.write(contents)
        config.chmod(0o600)
    except BaseException:
        # Preserve a secret if configuration creation failed; reruns refuse it.
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        initialize(args.root, args.domain, args.email)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print("Created .env and runtime/admin_password.txt. Read the password file privately; it is not printed here.")


if __name__ == "__main__":
    main()
