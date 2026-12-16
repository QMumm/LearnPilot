"""Account registry and revocable, opaque browser sessions.

Learning data lives in each account's own database. This control database only
stores password hashes, session hashes and short-lived login throttles.
"""

from contextlib import closing, contextmanager
import hashlib
import hmac
import logging
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import time
from uuid import uuid4

from fastapi import HTTPException

from .config import DATA_DIR, ensure_dirs, get_data_dir, get_settings
from .tenancy import tenant_scope

COOKIE_NAME = "learnpilot_session"
CONTROL_SCHEMA_VERSION = 1
logger = logging.getLogger("learnpilot.auth")


def _now() -> int:
    return int(time.time())


@contextmanager
def control_db():
    connection = sqlite3.connect(DATA_DIR / "accounts.db", timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def password_hash(password: str) -> str:
    if not 12 <= len(password) <= 128:
        raise HTTPException(422, "密码长度须为 12–128 个字符")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1).hex()
    return f"scrypt${salt.hex()}${digest}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt, expected = encoded.split("$")
        if algorithm != "scrypt" or len(password) > 128:
            return False
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def user_out(row) -> dict:
    return {"id": row["id"], "username": row["username"],
            "is_admin": bool(row["is_admin"]), "is_active": bool(row["is_active"])}


def initialize_auth() -> None:
    settings = get_settings()
    if not settings.auth_enabled:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with control_db() as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > CONTROL_SCHEMA_VERSION:
            raise RuntimeError("Account database version is newer than this application")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, namespace TEXT NOT NULL UNIQUE,
                is_admin INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id);
            CREATE INDEX IF NOT EXISTS ix_sessions_expiry ON sessions(expires_at);
            CREATE TABLE IF NOT EXISTS login_limits (
                bucket TEXT PRIMARY KEY, failures INTEGER NOT NULL, reset_at INTEGER NOT NULL
            );
        """)
        connection.execute(f"PRAGMA user_version={CONTROL_SCHEMA_VERSION}")
        existing = connection.execute("SELECT id FROM users LIMIT 1").fetchone()
    if existing is None:
        password = settings.auth_admin_password
        if settings.auth_admin_password_file:
            password = Path(settings.auth_admin_password_file).read_text(encoding="utf-8").strip()
        if not password:
            raise RuntimeError("Initial AUTH_ADMIN_PASSWORD or AUTH_ADMIN_PASSWORD_FILE is required")
        create_user(settings.auth_admin_username, password, is_admin=True, namespace="local")


def _discard_unregistered_namespace(namespace: str, directory: Path) -> None:
    """Reclaim only a directory this account-creation attempt just made.

    A failed registry commit can have an uncertain outcome. Confirm rollback
    under the registry write lock before touching files; if that cannot be
    established, retain the files for recovery instead of risking user data.
    """
    try:
        registry_uri = (DATA_DIR / "accounts.db").as_uri() + "?mode=rw"
        with closing(sqlite3.connect(registry_uri, uri=True, timeout=30)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if connection.execute("SELECT 1 FROM users WHERE namespace=?", (namespace,)).fetchone():
                    return
                expected = DATA_DIR.resolve() / "users" / namespace
                if namespace == "local" or directory.resolve() != expected or directory.is_symlink():
                    raise ValueError("Account cleanup path is not the newly allocated tenant directory")
                from .db import release_tenant_engine

                release_tenant_engine(namespace)
                shutil.rmtree(directory)
            finally:
                connection.rollback()
    except Exception:
        # Preserve the original migration/seed/commit exception. A failed
        # cleanup remains visible to the operator and can be retried manually.
        logger.exception("Failed to reclaim unregistered account namespace %s", namespace)


def create_user(username: str, password: str, *, is_admin: bool = False, namespace: str | None = None) -> dict:
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,63}", username):
        raise HTTPException(422, "用户名须为 3–64 位英文字母、数字或 _ . -，首位为字母或数字")
    hashed = password_hash(password)
    user_id = uuid4().hex
    namespace = namespace or user_id
    allocated: Path | None = None
    try:
        with control_db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT count(*) FROM users").fetchone()[0] >= get_settings().max_accounts:
                raise HTTPException(409, "账号数量已达配置上限")
            try:
                connection.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?, 1, ?)",
                                   (user_id, username, hashed, namespace, int(is_admin), _now()))
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, "用户名已存在") from exc
            with tenant_scope(namespace):
                if namespace != "local":
                    directory = get_data_dir()
                    directory.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        directory.mkdir()
                    except FileExistsError:
                        pass  # Existing data is never owned by this attempt.
                    else:
                        allocated = directory
                ensure_dirs()
                from .db import init_db
                from .main import seed_default_subject

                init_db()
                seed_default_subject()
            return user_out(connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())
    except BaseException:
        if allocated is not None:
            _discard_unregistered_namespace(namespace, allocated)
        raise


def login(username: str, password: str, address: str) -> tuple[dict, str]:
    username = username.strip().lower()
    now = _now()
    # Throttle by account AND source. Hash keys to avoid storing raw IPs/names.
    buckets = [("user:" + username, 8), ("ip:" + address, 60)]
    buckets = [(hashlib.sha256(key.encode()).hexdigest(), limit) for key, limit in buckets]
    with control_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM login_limits WHERE reset_at<=?", (now,))
        connection.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        for bucket, limit in buckets:
            row = connection.execute("SELECT * FROM login_limits WHERE bucket=?", (bucket,)).fetchone()
            if row and row["failures"] >= limit:
                raise HTTPException(429, "登录尝试过多，请 15 分钟后重试", headers={"Retry-After": "900"})
        row = connection.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        # Reserve each attempt before expensive hashing, then release the
        # write lock. Concurrent attempts count toward the same durable limit.
        for bucket, _limit in buckets:
            connection.execute("INSERT INTO login_limits VALUES (?, 1, ?) ON CONFLICT(bucket) DO UPDATE SET failures=failures+1",
                               (bucket, now + 900))
    # Unknown accounts pay the same scrypt cost as an incorrect password.
    dummy = "scrypt$" + "00" * 16 + "$" + "00" * 64
    valid = verify_password(password, row["password_hash"] if row else dummy)
    if row is None or not valid or not row["is_active"]:
        raise HTTPException(401, "用户名或密码错误")
    with control_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        current = connection.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
        # A disable/reset concurrent with verification must never create a new
        # session from credentials that have just been revoked.
        if not current or not current["is_active"] or current["password_hash"] != row["password_hash"]:
            raise HTTPException(401, "用户名或密码错误")
        connection.execute("DELETE FROM login_limits WHERE bucket=?", (buckets[0][0],))
        connection.execute("UPDATE login_limits SET failures=MAX(0, failures-1) WHERE bucket=?", (buckets[1][0],))
        token = secrets.token_urlsafe(32)
        connection.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                           (hashlib.sha256(token.encode()).hexdigest(), row["id"], _now() + get_settings().auth_session_hours * 3600))
        # Keep a bounded number of active sessions for each account.
        connection.execute("DELETE FROM sessions WHERE user_id=? AND token_hash NOT IN (SELECT token_hash FROM sessions WHERE user_id=? ORDER BY expires_at DESC, rowid DESC LIMIT 10)", (row["id"], row["id"]))
        return user_out(row), token


def authenticate(token: str | None) -> dict | None:
    if not token or len(token) > 128:
        return None
    with control_db() as connection:
        row = connection.execute("SELECT users.* FROM sessions JOIN users ON users.id=sessions.user_id WHERE token_hash=? AND expires_at>? AND is_active=1",
                                 (hashlib.sha256(token.encode()).hexdigest(), _now())).fetchone()
        return dict(row) if row else None


def logout(token: str | None) -> None:
    if token:
        with control_db() as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))


def account_namespaces() -> list[str]:
    if not get_settings().auth_enabled:
        return ["local"]
    # Stopped accounts' already accepted work must finish/recover too.
    with control_db() as connection:
        return [row[0] for row in connection.execute("SELECT namespace FROM users")]


def change_password(user_id: str, current: str, replacement: str) -> None:
    bucket = hashlib.sha256(("password:" + user_id).encode()).hexdigest()
    now = _now()
    with control_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM login_limits WHERE reset_at<=?", (now,))
        limit = connection.execute("SELECT * FROM login_limits WHERE bucket=?", (bucket,)).fetchone()
        if limit and limit["failures"] >= 5:
            raise HTTPException(429, "密码验证尝试过多，请 15 分钟后重试", headers={"Retry-After": "900"})
        row = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        connection.execute("INSERT INTO login_limits VALUES (?, 1, ?) ON CONFLICT(bucket) DO UPDATE SET failures=failures+1", (bucket, now + 900))
    if not row or not row["is_active"] or not verify_password(current, row["password_hash"]):
        raise HTTPException(400, "当前密码错误")
    hashed = password_hash(replacement)
    with control_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        latest = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not latest or not latest["is_active"] or latest["password_hash"] != row["password_hash"]:
            raise HTTPException(409, "账号安全设置已变化，请重新登录")
        connection.execute("UPDATE users SET password_hash=? WHERE id=?", (hashed, user_id))
        connection.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        connection.execute("DELETE FROM login_limits WHERE bucket=?", (bucket,))


def disable_user(user_id: str, actor_id: str) -> dict:
    if user_id == actor_id:
        raise HTTPException(400, "不能停用当前管理员")
    with control_db() as connection:
        row = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "账号不存在")
        if row["is_admin"]:
            raise HTTPException(400, "不能停用管理员账号")
        connection.execute("UPDATE users SET is_active=0 WHERE id=?", (user_id,))
        connection.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        return {**user_out(row), "is_active": False}
