"""Targeted training endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from ..constants import JOB_KIND_TRAINING_PLAN
from ..db import db_session
from ..models import TrainingSession
from ..schemas import TrainingAnswerIn, TrainingCreate, TrainingSessionOut
from ..serializers import training_session_out
from ..services import jobs, training

router = APIRouter()


@router.post("/training/sessions", response_model=TrainingSessionOut, status_code=201)
def create_session(payload: TrainingCreate) -> dict:
    try:
        session_id = training.create_training(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    jobs.runner.enqueue(JOB_KIND_TRAINING_PLAN, session_id)
    with db_session() as db:
        train = db.get(TrainingSession, session_id)
        assert train is not None
        return training_session_out(db, train)


@router.get("/training/sessions", response_model=list[TrainingSessionOut])
def list_sessions(subject_id: str | None = None) -> list[dict]:
    with db_session() as db:
        query = select(TrainingSession).order_by(TrainingSession.created_at.desc()).limit(30)
        if subject_id:
            query = query.where(TrainingSession.subject_id == subject_id)
        sessions = list(db.scalars(query))
        _ = db
        return [
            {
                **training_session_out(db, session),
                "items": [],
            }
            for session in sessions
        ]


@router.get("/training/sessions/{session_id}", response_model=TrainingSessionOut)
def get_session(session_id: str) -> dict:
    with db_session() as db:
        train = db.get(TrainingSession, session_id)
        if train is None:
            raise HTTPException(status_code=404, detail="训练会话不存在")
        return training_session_out(db, train)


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
