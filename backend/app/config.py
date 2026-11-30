"""Application configuration.

Resolution order for runtime values: database ``app_settings`` (handled in
``services/settings_service.py``) > environment / ``.env`` > defaults here.
"""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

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
    )

    # ── LLM ────────────────────────────────────────────────
    llm_provider: str = "auto"  # auto | deepseek | mock
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    llm_timeout_sec: float = 120.0
    llm_max_retries: int = 3

    # ── runtime ────────────────────────────────────────────
    worker_threads: int = 2
    database_url: str = ""
    upload_max_mb: int = 25

    # ── generation limits ──────────────────────────────────
    max_questions_per_exam: int = 30
    max_materials_per_exam: int = 20
    chunk_target_chars: int = 700
    retrieval_top_k: int = 12
    retrieval_neighbour_window: int = 1

    def resolved_database_url(self) -> str:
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
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
