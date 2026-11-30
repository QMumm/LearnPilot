"""Attempt lifecycle: autosave, submit, report, manual grading."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from ..constants import ATTEMPT_IN_PROGRESS, JOB_KIND_GRADE_ATTEMPT
from ..db import db_session
from ..models import Answer, Exam, ExamAttempt, Question
from ..schemas import (
    AnswerSaveIn,
    AttemptDetail,
    AttemptReport,
    AttemptOut,
    ManualGradeIn,
)
from ..serializers import answer_out, attempt_out, exam_out, question_out
from ..services import grading, jobs
from ..services.report import ReportNotReadyError, build_attempt_report

router = APIRouter()


def _load_attempt(session, attempt_id: str) -> ExamAttempt:  # noqa: ANN001
    attempt = session.get(ExamAttempt, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=404, detail="作答记录不存在")
    return attempt


@router.get("/attempts/{attempt_id}", response_model=AttemptDetail)
def get_attempt(attempt_id: str) -> dict:
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        exam = session.get(Exam, attempt.exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        questions = list(
            session.scalars(
                select(Question).where(Question.exam_id == exam.id).order_by(Question.ordinal)
            )
        )
        answers = list(
            session.scalars(select(Answer).where(Answer.attempt_id == attempt_id))
        )
        return {
            "attempt": attempt_out(attempt),
            "exam": exam_out(exam),
            "questions": [question_out(question) for question in questions],
            "answers": [answer_out(answer) for answer in answers],
        }


@router.patch("/attempts/{attempt_id}/answers/{question_id}", response_model=AttemptOut)
def save_answer(attempt_id: str, question_id: str, payload: AnswerSaveIn) -> dict:
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        if attempt.status != ATTEMPT_IN_PROGRESS:
            raise HTTPException(status_code=409, detail="试卷已交卷，不能再修改答案")
        question = session.get(Question, question_id)
        if question is None or question.exam_id != attempt.exam_id:
            raise HTTPException(status_code=404, detail="题目不属于该试卷")
        answer = session.scalar(
            select(Answer).where(
                Answer.attempt_id == attempt_id, Answer.question_id == question_id
            )
        )
        if answer is None:
            answer = Answer(attempt_id=attempt_id, question_id=question_id)
            session.add(answer)
        answer.response_json = payload.response or {}
        session.add(answer)
        session.flush()
        return attempt_out(attempt)


@router.post("/attempts/{attempt_id}/submit", response_model=AttemptOut)
def submit_attempt(attempt_id: str) -> dict:
    try:
        result = grading.submit_attempt(attempt_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result.get("needs_ai"):
        jobs.runner.enqueue(JOB_KIND_GRADE_ATTEMPT, attempt_id)
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        return attempt_out(attempt)


@router.get("/attempts/{attempt_id}/report", response_model=AttemptReport)
def get_report(attempt_id: str) -> dict:
    try:
        return build_attempt_report(attempt_id)
    except ReportNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/attempts/{attempt_id}/answers/{question_id}/grade", response_model=AttemptOut)
def manual_grade(attempt_id: str, question_id: str, payload: ManualGradeIn) -> dict:
    try:
        grading.apply_manual_grade(attempt_id, question_id, payload.score, payload.feedback)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        return attempt_out(attempt)
