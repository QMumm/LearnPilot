"""Exam creation, listing and review."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from ..config import get_settings
from ..constants import (
    ATTEMPT_GRADED,
    EXAM_GENERATING,
    EXAM_READY,
    JOB_KIND_CREATE_EXAM,
)
from ..db import db_session
from ..models import Exam, ExamAttempt, Question, Subject
from ..schemas import ExamCreate, ExamDetail, ExamOut, ExamReview
from ..serializers import (
    attempt_out,
    exam_detail,
    exam_out,
    question_detail,
)
from ..services import exam_gen, jobs

router = APIRouter()


@router.get("/exams", response_model=list[ExamOut])
def list_exams(subject_id: str | None = None) -> list[dict]:
    with db_session() as session:
        query = select(Exam).order_by(Exam.created_at.desc())
        if subject_id:
            query = query.where(Exam.subject_id == subject_id)
        return [exam_out(exam) for exam in session.scalars(query.limit(60))]


@router.post("/exams", response_model=ExamOut, status_code=201)
def create_exam(payload: ExamCreate) -> dict:
    settings = get_settings()
    requested = sum(spec.count for spec in payload.specs)
    if requested > settings.max_questions_per_exam:
        raise HTTPException(
            status_code=400,
            detail=f"单份试卷最多 {settings.max_questions_per_exam} 题，当前配置为 {requested} 题",
        )
    try:
        exam_id = exam_gen.create_exam(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    jobs.runner.enqueue(JOB_KIND_CREATE_EXAM, exam_id)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        assert exam is not None
        return exam_out(exam)


@router.get("/exams/{exam_id}", response_model=ExamDetail)
def get_exam(exam_id: str) -> dict:
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        return exam_detail(session, exam)


@router.delete("/exams/{exam_id}", status_code=204)
def delete_exam(exam_id: str) -> None:
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        session.delete(exam)


@router.post("/exams/{exam_id}/regenerate", response_model=ExamOut)
def regenerate_exam(exam_id: str) -> dict:
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        attempt_id = session.scalar(
            select(ExamAttempt.id).where(ExamAttempt.exam_id == exam_id).limit(1)
        )
        if attempt_id is not None:
            raise HTTPException(
                status_code=409,
                detail="该试卷已有作答记录，请新建试卷以保留学习记录",
            )
        exam.status = EXAM_GENERATING
        exam.error = ""
        session.add(exam)
    jobs.runner.enqueue(JOB_KIND_CREATE_EXAM, exam_id)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        assert exam is not None
        return exam_out(exam)


@router.get("/exams/{exam_id}/review", response_model=ExamReview)
def review_exam(exam_id: str) -> dict:
    """Full paper with answers — only after a graded attempt exists."""
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        graded = session.scalar(
            select(ExamAttempt)
            .where(ExamAttempt.exam_id == exam_id, ExamAttempt.status == ATTEMPT_GRADED)
            .limit(1)
        )
        if graded is None:
            raise HTTPException(
                status_code=409, detail="完成一次作答并判分后才能查看答案与解析"
            )
        questions = list(
            session.scalars(
                select(Question).where(Question.exam_id == exam_id).order_by(Question.ordinal)
            )
        )
        payload = exam_out(exam)
        payload["questions"] = [question_detail(question) for question in questions]
        return payload


@router.post("/exams/{exam_id}/attempts")
def create_attempt(exam_id: str) -> dict:
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        if exam.status != EXAM_READY:
            raise HTTPException(status_code=409, detail="试卷尚未生成完成")
        existing = session.scalar(
            select(ExamAttempt)
            .where(ExamAttempt.exam_id == exam_id, ExamAttempt.status == "in_progress")
            .order_by(ExamAttempt.started_at.desc())
            .limit(1)
        )
        if existing is None:
            attempt = ExamAttempt(
                exam_id=exam_id,
                status="in_progress",
                max_score=float(exam.total_points or 0),
            )
            session.add(attempt)
            session.flush()
            existing = attempt
        questions = list(
            session.scalars(
                select(Question).where(Question.exam_id == exam_id).order_by(Question.ordinal)
            )
        )
        return {
            "attempt": attempt_out(existing),
            "exam": exam_out(exam),
            "questions": [
                {
                    "id": question.id,
                    "exam_id": question.exam_id,
                    "ordinal": question.ordinal,
                    "type": question.type,
                    "stem": question.stem,
                    "options": question.options_json or [],
                    "difficulty": question.difficulty,
                    "points": float(question.points or 0),
                    "kp_ids": question.kp_ids_json or [],
                }
                for question in questions
            ],
            "answers": [],
        }


_ = Subject
