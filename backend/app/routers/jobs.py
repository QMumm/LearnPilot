"""Job inspection and progress streaming."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..constants import JOB_FAILED, JOB_SUCCEEDED
from ..schemas import JobOut
from ..services import jobs

router = APIRouter()

TERMINAL = {JOB_SUCCEEDED, JOB_FAILED}


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str) -> dict:
    snapshot = jobs.job_snapshot(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return snapshot


@router.get("/jobs/latest", response_model=JobOut | None)
def latest_job(kind: str, ref_id: str) -> dict | None:
    job = jobs.runner.latest_for(kind, ref_id)
    if job is None:
        return None
    return jobs.job_snapshot(job.id)


@router.get("/jobs/{job_id}/events")
async def stream_job(job_id: str, request: Request) -> StreamingResponse:
    async def event_source():
        last = ""
        ticks = 0
        while True:
            if await request.is_disconnected():
                return
            snapshot = await asyncio.to_thread(jobs.job_snapshot, job_id)
            if snapshot is None:
                yield 'event: error\ndata: {"detail":"任务不存在"}\n\n'
                return
            body = json.dumps(snapshot, ensure_ascii=False)
            if body != last:
                yield f"event: job\ndata: {body}\n\n"
                last = body
            if snapshot["status"] in TERMINAL:
                yield "event: done\ndata: {}\n\n"
                return
            ticks += 1
            if ticks > 1800:  # ~12 minutes
                yield "event: timeout\ndata: {}\n\n"
                return
            await asyncio.sleep(0.4)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
