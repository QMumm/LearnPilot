"""LearnPilot AI backend entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select

from .config import CORS_ORIGIN_REGEX, ensure_dirs
from .db import db_session, init_db
from .models import Subject
from .routers import api_router
from .services.jobs import runner
from .services.llm import LLMError
from .services.review import backfill_review_cards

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
    runner.start()
    logger.info("LearnPilot AI backend ready")
    try:
        yield
    finally:
        runner.stop()


app = FastAPI(
    title="LearnPilot AI",
    description="AI 辅助学习平台：资料导入 → 自测卷 → 判分 → 薄弱点 → 专项训练",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled_handler(_request: Request, exc: Exception) -> JSONResponse:  # pragma: no cover
    logger.exception("unhandled error: %s", exc)
    return JSONResponse(
        status_code=500, content={"detail": f"服务器内部错误：{exc.__class__.__name__}"}
    )
