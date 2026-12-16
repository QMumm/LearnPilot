"""Job inspection and progress streaming."""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from .. import auth
from ..config import get_settings
from ..constants import JOB_FAILED, JOB_SUCCEEDED
from ..schemas import JobOut
from ..services import jobs

router = APIRouter()

TERMINAL = {JOB_SUCCEEDED, JOB_FAILED}


@router.get("/jobs/latest", response_model=JobOut | None)
def latest_job(kind: str, ref_id: str) -> dict | None:
    job = jobs.runner.latest_for(kind, ref_id)
    if job is None:
        return None
    return jobs.job_snapshot(job.id)


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str) -> dict:
    snapshot = jobs.job_snapshot(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return snapshot


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
def retry_job(job_id: str) -> dict:
    try:
        job = jobs.runner.retry(job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    snapshot = jobs.job_snapshot(job.id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return snapshot


@router.get("/jobs/{job_id}/events")
async def stream_job(job_id: str, request: Request) -> StreamingResponse:
    # A cookie was checked when opening the request; a stream can outlive that
    # session by minutes. Revalidate before each private snapshot, keeping the
    # original account/tenant fixed throughout the ASGI response lifetime.
    user = getattr(request.state, "user", None)
    token = request.cookies.get(auth.COOKIE_NAME)

    async def session_current():
        if not get_settings().auth_enabled:
            return True
        current = await asyncio.to_thread(auth.authenticate, token)
        return bool(current and user and current["id"] == user["id"])

    async def event_source():
        last = ""
        start = last_event = time.monotonic()
        interval = 0.4
        while True:
            if await request.is_disconnected():
                return
            if time.monotonic() - start >= 720:
                yield "event: timeout\ndata: {}\n\n"
                return
            if not await session_current():
                yield 'event: error\ndata: {"detail":"登录已失效，请重新登录"}\n\n'
                return
            snapshot = await asyncio.to_thread(jobs.job_snapshot, job_id)
            if not await session_current():
                yield 'event: error\ndata: {"detail":"登录已失效，请重新登录"}\n\n'
                return
            if snapshot is None:
                yield 'event: error\ndata: {"detail":"任务不存在"}\n\n'
                return
            body = json.dumps(snapshot, ensure_ascii=False)
            if body != last:
                yield f"event: job\ndata: {body}\n\n"
                last = body
                last_event = time.monotonic()
                interval = 0.4
            else:
                # Long model calls often leave the snapshot unchanged for minutes.
                interval = min(2.0, interval * 2)
                if time.monotonic() - last_event >= 15:
                    yield ": keepalive\n\n"
                    last_event = time.monotonic()
            if snapshot["status"] in TERMINAL:
                yield "event: done\ndata: {}\n\n"
                return
            await asyncio.sleep(interval)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
