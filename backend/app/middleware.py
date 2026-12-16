"""Authentication and tenant context covering the full ASGI response lifetime."""

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import auth
from .capacity import submission_mark
from .config import get_settings
from .tenancy import tenant_scope

PUBLIC_PATHS = {"/api/auth/status", "/api/auth/login", "/api/health/live", "/api/health/ready"}


class SecurityHeadersMiddleware:
    """Forward ASGI messages directly, including streaming bodies and admission errors."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "same-origin")
                if scope["path"].startswith("/api"):
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, with_headers)


class RequestBodyLimitMiddleware:
    """Count wire bytes before JSON decoding or multipart spooling.

    Declared lengths allow early rejection, but are never trusted as the only
    budget: chunked/absent/understated lengths must stop at the same boundary.
    Keep this inside AccountMiddleware so unauthenticated writes are rejected
    without consuming their body. Local developer workflows keep their limits.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        settings = get_settings()
        if scope["type"] != "http" or not settings.auth_enabled:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "").rstrip("/")
        if path.startswith("/api/auth/"):
            limit = 16 * 1024
        elif path == "/api/materials":
            limit = settings.request_upload_max_mb * 1024 * 1024
        elif path == "/api/materials/paste":
            # Include JSON framing/escaping overhead above the text file quota.
            limit = min(settings.request_upload_max_mb * 1024 * 1024,
                        settings.upload_max_bytes + 64 * 1024)
        else:
            limit = settings.request_json_max_mb * 1024 * 1024

        detail = "请求体超过此接口大小上限，请减少提交内容"
        headers = Request(scope).headers
        try:
            declared = int(headers.get("content-length", "0"))
        except ValueError:
            declared = 0  # The HTTP server validates framing; still count bytes.
        if declared > limit:
            await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
            return

        consumed = 0

        async def limited_receive():
            nonlocal consumed
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > limit:
                    # FastAPI preserves HTTPException from request reads and
                    # Starlette closes partially spooled multipart files.
                    raise HTTPException(status_code=413, detail=detail)
            return message

        await self.app(scope, limited_receive, send)


class AccountMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not get_settings().auth_enabled:
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        settings = get_settings()
        # Check browser origins before login as well, preventing login CSRF.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("origin", "").rstrip("/") != settings.public_origin.rstrip("/"):
                await JSONResponse({"detail": "请求来源校验失败"}, status_code=403)(scope, receive, send)
                return
        if request.url.path in PUBLIC_PATHS and request.method in {"GET", "HEAD", "POST"}:
            await self.app(scope, receive, send)
            return
        user = await run_in_threadpool(auth.authenticate, request.cookies.get(auth.COOKIE_NAME))
        if user is None:
            await JSONResponse({"detail": "登录已失效，请重新登录"}, status_code=401,
                               headers={"Cache-Control": "no-store"})(scope, receive, send)
            return
        confirmed_user = request.headers.get("x-learnpilot-user")
        if confirmed_user is not None and confirmed_user != user["id"]:
            await JSONResponse({"detail": "登录账号已变化，请刷新后重试"}, status_code=401,
                               headers={"Cache-Control": "no-store"})(scope, receive, send)
            return
        scope.setdefault("state", {})["user"] = user
        submission_mark("auth")
        with tenant_scope(user["namespace"]):
            await self.app(scope, receive, send)
