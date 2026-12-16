"""Public accounts may contact only operator-approved HTTPS model gateways."""

from urllib.parse import urlsplit

from ...config import get_settings
from .base import LLMError


def check_model_endpoint(url: str) -> None:
    settings = get_settings()
    if not settings.auth_enabled:
        return
    try:
        parsed = urlsplit(url)
        allowed = {host.strip().lower().rstrip(".") for host in settings.llm_allowed_hosts.split(",") if host.strip()}
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in {None, 443} or host not in allowed:
            raise ValueError("Disallowed endpoint")
    except ValueError as exc:
        raise LLMError("多人部署仅支持运营方 LLM_ALLOWED_HOSTS 白名单中的 HTTPS 模型接口（443 端口）") from exc
