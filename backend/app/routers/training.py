"""Targeted training endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select

from ..capacity import limit_history_reads
from ..constants import JOB_KIND_TRAINING_PLAN
from ..db import db_session
from ..mastery_safety import lock_learning_subject
from ..models import Job, TrainingSession
from ..public_errors import public_error_message
from ..schemas import RetestTopic, TrainingAnswerIn, TrainingCreate, TrainingSessionOut
from ..serializers import training_session_out, training_sessions_list_out
from ..services import jobs, training
from ..services.learning_evidence import retest_topics

router = APIRouter()


def _job_payload(session_id: str) -> dict | None:
    job = jobs.runner.latest_for(JOB_KIND_TRAINING_PLAN, session_id)
    if job is None:
        return None
    return {
        "id": job.id,
        "kind": job.kind,
        "ref_id": job.ref_id,
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "message": job.message,
        "error": public_error_message(job.error),
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


@router.get("/training/retests", response_model=list[RetestTopic], dependencies=[Depends(limit_history_reads, scope="function")])
def list_retests(subject_id: str) -> list[RetestTopic]:
    with db_session() as db:
        return retest_topics(db, subject_id)


@router.post("/training/sessions", response_model=TrainingSessionOut, status_code=201)
def create_session(payload: TrainingCreate) -> dict:
    try:
        session_id = training.create_training(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    jobs.runner.dispatch_staged(JOB_KIND_TRAINING_PLAN, session_id)
    job = _job_payload(session_id)
    with db_session() as db:
        train = db.get(TrainingSession, session_id)
        if train is None:
            raise HTTPException(status_code=404, detail="训练会话不存在")
        return training_session_out(db, train, job=job)


@router.get("/training/sessions", response_model=list[TrainingSessionOut])
def list_sessions(subject_id: str | None = None) -> list[dict]:
    with db_session() as db:
        query = select(TrainingSession).order_by(TrainingSession.created_at.desc()).limit(30)
        if subject_id:
            query = query.where(TrainingSession.subject_id == subject_id)
        sessions = list(db.scalars(query))
        return training_sessions_list_out(db, sessions)


@router.get("/training/sessions/{session_id}", response_model=TrainingSessionOut)
def get_session(session_id: str) -> dict:
    job = _job_payload(session_id)
    with db_session() as db:
        train = db.get(TrainingSession, session_id)
        if train is None:
            raise HTTPException(status_code=404, detail="训练会话不存在")
        return training_session_out(db, train, job=job)


@router.delete("/training/sessions/{session_id}", status_code=204)
def delete_session(session_id: str) -> None:
    job_ids: list[str] = []
    with db_session() as db:
        train = db.get(TrainingSession, session_id)
        if train is None:
            raise HTTPException(status_code=404, detail="训练会话不存在")
        try:
            lock_learning_subject(db, train.subject_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="训练会话不存在") from exc
        train = db.get(TrainingSession, session_id)
        if train is None:
            raise HTTPException(status_code=404, detail="训练会话不存在")
        job_ids = list(
            db.scalars(
                select(Job.id).where(Job.kind == JOB_KIND_TRAINING_PLAN, Job.ref_id == session_id)
            )
        )
        db.delete(train)
    with db_session() as db:
        for start in range(0, len(job_ids), 500):
            db.execute(delete(Job).where(Job.id.in_(job_ids[start : start + 500])))


@router.post(
    "/training/sessions/{session_id}/items/{item_id}/answer",
    response_model=TrainingSessionOut,
)
def answer_item(session_id: str, item_id: str, payload: TrainingAnswerIn) -> dict:
    try:
        training.answer_item(session_id, item_id, payload.response or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with db_session() as db:
        train = db.get(TrainingSession, session_id)
        if train is None:
            raise HTTPException(status_code=404, detail="训练会话不存在")
        return training_session_out(db, train)
