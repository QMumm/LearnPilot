"""Exam creation, listing and review."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from sqlalchemy import delete, or_, select, update

from ..config import get_settings
from ..constants import (
    ATTEMPT_GRADED,
    EXAM_GENERATING,
    EXAM_READY,
    JOB_KIND_CREATE_EXAM,
    JOB_KIND_GRADE_ATTEMPT,
)
from ..db import db_session
from ..job_context import stage_job
from ..mastery_safety import lock_learning_subject
from ..models import Answer, Exam, ExamAttempt, Job, Question, Subject
from ..public_errors import public_error_message
from ..schemas import AttemptDetail, ExamCreate, ExamDetail, ExamOut, ExamReview
from ..serializers import (
    attempt_out,
    answer_out,
    exam_detail,
    exam_out,
    question_detail,
    question_out,
)
from ..services import exam_gen, jobs
from ..services.pdf_export import build_exam_pdf, content_disposition

router = APIRouter()


def _job_payload(exam_id: str) -> dict | None:
    job = jobs.runner.latest_for(JOB_KIND_CREATE_EXAM, exam_id)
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


@router.get("/exams/{exam_id}/pdf")
def download_exam_pdf(exam_id: str) -> Response:
    try:
        content, filename = build_exam_pdf(exam_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(filename), "Cache-Control": "no-store"},
    )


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
    requested = 20 if payload.exam_preset == "gaokao_math_new" else sum(
        spec.count for spec in payload.specs
    )
    if requested > settings.max_questions_per_exam:
        raise HTTPException(
            status_code=400,
            detail=f"单份试卷最多 {settings.max_questions_per_exam} 题，当前配置为 {requested} 题",
        )
    try:
        exam_id = exam_gen.create_exam(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    jobs.runner.dispatch_staged(JOB_KIND_CREATE_EXAM, exam_id)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        return exam_out(exam)


@router.get("/exams/{exam_id}", response_model=ExamDetail)
def get_exam(exam_id: str) -> dict:
    job = _job_payload(exam_id)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        return exam_detail(session, exam, job=job)


@router.delete("/exams/{exam_id}", status_code=204)
def delete_exam(exam_id: str) -> None:
    job_ids: list[str] = []
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        try:
            lock_learning_subject(session, exam.subject_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="试卷不存在") from exc
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        attempt_ids = select(ExamAttempt.id).where(ExamAttempt.exam_id == exam_id)
        job_ids = list(
            session.scalars(
                select(Job.id).where(
                    or_(
                        (Job.kind == JOB_KIND_CREATE_EXAM) & (Job.ref_id == exam_id),
                        (Job.kind == JOB_KIND_GRADE_ATTEMPT) & Job.ref_id.in_(attempt_ids),
                    )
                )
            )
        )
        session.delete(exam)
    with db_session() as session:
        for start in range(0, len(job_ids), 500):
            session.execute(delete(Job).where(Job.id.in_(job_ids[start : start + 500])))


@router.post("/exams/{exam_id}/regenerate", response_model=ExamOut)
def regenerate_exam(exam_id: str) -> dict:
    with db_session() as session:
        session.execute(update(Exam).where(Exam.id == exam_id).values(status=Exam.status))
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        active = session.scalar(select(Job.id).where(
            Job.kind == JOB_KIND_CREATE_EXAM, Job.ref_id == exam_id,
            Job.status.in_(("queued", "running")),
        ).limit(1))
        if active is not None:
            raise HTTPException(status_code=409, detail="试卷仍在生成，请等待本次任务结束")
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
        stage_job(session, JOB_KIND_CREATE_EXAM, exam_id)
    jobs.runner.dispatch_staged(JOB_KIND_CREATE_EXAM, exam_id)
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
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


@router.post("/exams/{exam_id}/attempts", response_model=AttemptDetail)
def create_attempt(exam_id: str) -> dict:
    with db_session() as session:
        session.execute(update(Exam).where(Exam.id == exam_id).values(status=Exam.status))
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
        answers = list(
            session.scalars(select(Answer).where(Answer.attempt_id == existing.id))
        )
        return {
            "attempt": attempt_out(existing),
            "exam": exam_out(exam),
            "questions": [question_out(question) for question in questions],
            "answers": [answer_out(answer) for answer in answers],
        }


_ = Subject
