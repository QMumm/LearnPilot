"""LearnPilot AI backend entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager, nullcontext

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from sqlalchemy import select

from .config import CORS_ORIGIN_REGEX, ensure_dirs, get_settings
from .db import db_session, init_db
from .models import Subject
from .public_errors import public_error_message
from .routers import api_router
from .services.jobs import runner
from .services.ocr import ocr_queue, recover_interrupted
from .services.llm import LLMError
from .services.settings_service import ModelSettingsUnavailable
from .services.review import backfill_review_cards
from .middleware import AccountMiddleware, RequestBodyLimitMiddleware, SecurityHeadersMiddleware
from .capacity import Capacity, CapacityMiddleware
from .runtime_metrics import RuntimeMetrics

logger = logging.getLogger("learnpilot")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DEFAULT_SUBJECT = "我的学习"


def seed_default_subject() -> None:
    with db_session() as session:
        existing = session.scalar(select(Subject).limit(1))
        if existing is None:
            session.add(Subject(name=DEFAULT_SUBJECT, description="默认学习空间"))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
    init_db()
    seed_default_subject()
    backfill_review_cards()
    from .auth import account_namespaces, initialize_auth
    from .tenancy import tenant_scope

    initialize_auth()
    for namespace in account_namespaces():
        with tenant_scope(namespace):
            if namespace != "local":
                ensure_dirs()
                init_db()
                backfill_review_cards()
            from .services.upload_cleanup import reconcile_orphan_uploads

            reconcile_orphan_uploads()
            if get_settings().ocr_enabled:
                recover_interrupted()
    runner.start()
    ocr_queue.start()
    logger.info("LearnPilot AI backend ready")
    try:
        metrics = _app.state.runtime_metrics = RuntimeMetrics()
        with metrics.monitoring() if get_settings().auth_enabled else nullcontext():
            yield
    finally:
        ocr_queue.stop()
        runner.stop()


app = FastAPI(
    title="LearnPilot AI",
    description="AI 辅助学习平台：资料导入 → 自测卷 → 判分 → 薄弱点 → 专项训练",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=None if get_settings().auth_enabled else CORS_ORIGIN_REGEX,
    allow_origins=[get_settings().public_origin.rstrip("/")] if get_settings().auth_enabled else [],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RequestBodyLimitMiddleware)
app.add_middleware(AccountMiddleware)
app.state.capacity = Capacity()
app.add_middleware(CapacityMiddleware, capacity=app.state.capacity)
app.add_middleware(SecurityHeadersMiddleware)

app.include_router(api_router, prefix="/api")


@app.get("/")
def index() -> dict:
    return {
        "name": "LearnPilot AI",
        "version": "0.1.0",
        "docs": "/docs",
        "api": "/api/health",
    }


@app.exception_handler(LLMError)
async def llm_error_handler(_request: Request, exc: LLMError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": public_error_message(str(exc))})


@app.exception_handler(ModelSettingsUnavailable)
async def model_settings_error_handler(_request: Request, exc: ModelSettingsUnavailable) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)},
                        headers={"Cache-Control": "no-store", "Retry-After": "5"})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic's default "input" and "ctx" can contain plaintext passwords,
    # API keys or entire uploaded text. Clients only need field + message.
    return JSONResponse(status_code=422, content={"detail": [
        {"type": error["type"], "loc": list(error["loc"]), "msg": error["msg"]}
        for error in exc.errors()
    ]})


@app.exception_handler(ValueError)
async def value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled_handler(_request: Request, exc: Exception) -> JSONResponse:  # pragma: no cover
    logger.exception("unhandled error: %s", exc)
    return JSONResponse(
        status_code=500, content={"detail": f"服务器内部错误：{exc.__class__.__name__}"}
    )
