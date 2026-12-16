"""Application configuration.

Resolution order for runtime values: database ``app_settings`` (handled in
``services/settings_service.py``) > environment / ``.env`` > defaults here.
"""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from sqlalchemy.engine import make_url

from .tenancy import current_namespace

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
DATA_DIR = Path(os.environ.get("LEARNPILOT_DATA_DIR", str(BACKEND_DIR / "data"))).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"

CORS_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    # ── LLM ────────────────────────────────────────────────
    llm_provider: str = "auto"  # auto | deepseek | mock
    deepseek_api_key: str = Field(default="", repr=False)
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    llm_timeout_sec: float = 120.0
    llm_max_retries: int = 3
    llm_max_inflight: int = Field(default=4, ge=1, le=128)
    llm_daily_calls: int = Field(default=0, ge=0, le=1_000_000)
    llm_daily_output_tokens: int = Field(default=0, ge=0, le=10_000_000_000)
    llm_retry_budget_sec: float = Field(default=180, ge=1, le=1800)

    # ── runtime ────────────────────────────────────────────
    worker_threads: int = 2
    tenant_pool_limit: int = Field(default=32, ge=0, le=128)
    job_lease_seconds: int = 90
    queue_warn_seconds: int = Field(default=60, ge=1, le=86400)
    disk_warn_free_mb: int = Field(default=2048, ge=1, le=10_000_000)
    database_url: str = ""
    upload_max_mb: int = 25

    # Public deployment remains opt-in; local developer workflows are unchanged.
    app_env: str = "development"
    auth_enabled: bool = False
    public_origin: str = ""
    auth_cookie_secure: bool = True
    auth_session_hours: int = Field(default=8, ge=1, le=168)
    auth_admin_username: str = "admin"
    auth_admin_password: str = Field(default="", repr=False)
    auth_admin_password_file: str = ""
    llm_allowed_hosts: str = "api.deepseek.com"
    max_accounts: int = Field(default=100, ge=1, le=1000)
    upload_total_mb: int = Field(default=256, ge=1)
    max_active_jobs_per_account: int = Field(default=4, ge=1)
    grading_reserve_per_account: int = Field(default=1, ge=0, le=10)
    max_inflight_general: int = Field(default=24, ge=1, le=1024)
    max_inflight_exam_write: int = Field(default=12, ge=1, le=512)
    exam_write_backlog: int = Field(default=24, ge=0, le=256)
    exam_write_wait_ms: int = Field(default=2000, ge=50, le=10000)
    creation_yield_ms: int = Field(default=800, ge=0, le=2000)
    max_inflight_upload: int = Field(default=2, ge=1, le=32)
    max_inflight_expensive: int = Field(default=4, ge=1, le=64)
    max_inflight_login: int = Field(default=2, ge=1, le=16)
    history_read_slots: int = Field(default=1, ge=1, le=64)
    history_read_wait_ms: int = Field(default=5000, ge=50, le=30000)
    history_yield_ms: int = Field(default=500, ge=0, le=2000)
    history_cache_mb: int = Field(default=8, ge=0, le=128)
    max_inflight_stream: int = Field(default=48, ge=1, le=1024)
    max_upload_files: int = Field(default=10, ge=1, le=100)
    request_json_max_mb: int = Field(default=2, ge=1, le=32)
    request_upload_max_mb: int = Field(default=128, ge=1, le=128)
    document_max_expanded_mb: int = Field(default=100, ge=1)
    document_max_chars: int = Field(default=2_000_000, ge=1000)
    document_max_pages: int = Field(default=300, ge=1)
    spreadsheet_max_cells: int = Field(default=500_000, ge=1)
    ocr_enabled: bool = False
    ocr_accounts: str = ""
    ocr_max_pages: int = Field(default=8, ge=1, le=20)
    ocr_queue_limit: int = Field(default=4, ge=1, le=16)
    ocr_page_timeout_sec: int = Field(default=20, ge=2, le=60)
    ocr_storage_mb: int = Field(default=32, ge=1, le=256)

    @model_validator(mode="after")
    def validate_deployment(self):
        if self.app_env not in {"development", "production"}:
            raise ValueError("APP_ENV must be development or production")
        if self.app_env == "production":
            if not self.auth_enabled or not self.auth_cookie_secure:
                raise ValueError("Production requires authentication and Secure cookies")
            origin = urlsplit(self.public_origin)
            if origin.scheme != "https" or not origin.hostname or origin.path not in {"", "/"} or origin.query or origin.fragment or origin.username:
                raise ValueError("Production PUBLIC_ORIGIN must be an HTTPS origin")
            if self.database_url:
                try:
                    database = make_url(self.database_url.strip())
                    managed = (DATA_DIR / "learnpilot.db").resolve()
                    if database.drivername != "sqlite" or not database.database or database.query or Path(database.database).resolve() != managed:
                        raise ValueError("Unmanaged database path")
                except Exception as exc:
                    raise ValueError("Production DATABASE_URL must point to LEARNPILOT_DATA_DIR/learnpilot.db; leave it unset to use managed storage") from exc
            if self.worker_threads < 1:
                raise ValueError("Production requires at least one background worker")
        if self.auth_enabled and not self.public_origin:
            raise ValueError("PUBLIC_ORIGIN is required when authentication is enabled")
        return self

    # ── generation limits ──────────────────────────────────
    max_questions_per_exam: int = 30
    max_materials_per_exam: int = 20
    chunk_target_chars: int = 700
    retrieval_top_k: int = 12
    retrieval_neighbour_window: int = 1

    def resolved_database_url(self) -> str:
        if current_namespace() != "local":
            return f"sqlite:///{(get_data_dir() / 'learnpilot.db').as_posix()}"
        if self.database_url.strip():
            return self.database_url.strip()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(DATA_DIR / 'learnpilot.db').as_posix()}"

    @property
    def upload_max_bytes(self) -> int:
        return self.upload_max_mb * 1024 * 1024

    def effective_provider(self) -> str:
        """Resolve ``auto`` into a concrete provider name."""
        provider = (self.llm_provider or "auto").strip().lower()
        if provider in {"deepseek", "mock"}:
            return provider
        return "deepseek" if self.deepseek_api_key.strip() else "mock"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def ensure_dirs() -> None:
    get_upload_dir().mkdir(parents=True, exist_ok=True)


def get_data_dir() -> Path:
    namespace = current_namespace()
    return DATA_DIR if namespace == "local" else DATA_DIR / "users" / namespace


def get_upload_dir() -> Path:
    return get_data_dir() / "uploads"
