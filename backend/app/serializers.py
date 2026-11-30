"""ORM → API payload mapping."""

from __future__ import annotations

from sqlalchemy import func, select

from .models import (
    Answer,
    ChunkKP,
    Exam,
    ExamAttempt,
    KnowledgePoint,
    Material,
    MaterialChunk,
    Mastery,
    Question,
    Subject,
    TrainingItem,
    TrainingSession,
)


def subject_out(session, subject: Subject) -> dict:  # noqa: ANN001
    return {
        "id": subject.id,
        "name": subject.name,
        "description": subject.description or "",
        "color": subject.color or "#2F6C5B",
        "created_at": subject.created_at,
        "material_count": int(
            session.scalar(
                select(func.count(Material.id)).where(Material.subject_id == subject.id)
            )
            or 0
        ),
        "kp_count": int(
            session.scalar(
                select(func.count(KnowledgePoint.id)).where(
                    KnowledgePoint.subject_id == subject.id
                )
            )
            or 0
        ),
        "exam_count": int(
            session.scalar(select(func.count(Exam.id)).where(Exam.subject_id == subject.id)) or 0
        ),
    }


def material_out(material: Material) -> dict:
    return {
        "id": material.id,
        "subject_id": material.subject_id,
        "title": material.title,
        "source_type": material.source_type,
        "filename": material.filename or "",
        "mime": material.mime or "",
        "size_bytes": int(material.size_bytes or 0),
        "char_count": int(material.char_count or 0),
        "chunk_count": int(material.chunk_count or 0),
        "kp_count": int(material.kp_count or 0),
        "status": material.status,
        "error": material.error or "",
        "created_at": material.created_at,
        "updated_at": material.updated_at,
    }


def chunk_out(chunk: MaterialChunk, kp_ids: list[str] | None = None) -> dict:
    return {
        "id": chunk.id,
        "ordinal": chunk.ordinal,
        "heading": chunk.heading or "",
        "text": chunk.text or "",
        "char_count": int(chunk.char_count or 0),
        "kp_ids": kp_ids or [],
    }


def kp_out(
    kp: KnowledgePoint,
    *,
    mastery_score: float | None = None,
    chunk_count: int = 0,
    material_count: int = 0,
) -> dict:
    return {
        "id": kp.id,
        "subject_id": kp.subject_id,
        "name": kp.name,
        "summary": kp.summary or "",
        "importance": float(kp.importance or 0.5),
        "mastery_score": mastery_score,
        "chunk_count": chunk_count,
        "material_count": material_count,
    }


def material_detail(session, material: Material, job: dict | None = None) -> dict:  # noqa: ANN001
    payload = material_out(material)
    chunks = list(
        session.scalars(
            select(MaterialChunk)
            .where(MaterialChunk.material_id == material.id)
            .order_by(MaterialChunk.ordinal)
            .limit(120)
        )
    )
    links = session.execute(
        select(ChunkKP.chunk_id, ChunkKP.kp_id).where(
            ChunkKP.chunk_id.in_([chunk.id for chunk in chunks] or [""])
        )
    ).all()
    kp_by_chunk: dict[str, list[str]] = {}
    for chunk_id, kp_id in links:
        kp_by_chunk.setdefault(chunk_id, []).append(kp_id)

    kp_rows = list(
        session.scalars(
            select(KnowledgePoint)
            .join(ChunkKP, ChunkKP.kp_id == KnowledgePoint.id)
            .join(MaterialChunk, MaterialChunk.id == ChunkKP.chunk_id)
            .where(MaterialChunk.material_id == material.id)
            .distinct()
        )
    )
    mastery = {
        row.kp_id: float(row.score)
        for row in session.scalars(
            select(Mastery).where(Mastery.subject_id == material.subject_id)
        )
    }
    payload.update(
        {
            "chunks": [chunk_out(chunk, kp_by_chunk.get(chunk.id)) for chunk in chunks],
            "knowledge_points": [
                kp_out(kp, mastery_score=mastery.get(kp.id)) for kp in kp_rows
            ],
            "job": job,
        }
    )
    return payload


def question_out(question: Question) -> dict:
    return {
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


def question_detail(question: Question) -> dict:
    payload = question_out(question)
    payload.update(
        {
            "answer": question.answer_json or {},
            "explanation": question.explanation or "",
            "rubric": question.rubric_json or [],
            "source_chunk_ids": question.source_chunk_ids_json or [],
        }
    )
    return payload


def exam_out(exam: Exam) -> dict:
    return {
        "id": exam.id,
        "subject_id": exam.subject_id,
        "title": exam.title,
        "status": exam.status,
        "error": exam.error or "",
        "question_count": int(exam.question_count or 0),
        "total_points": float(exam.total_points or 0),
        "time_limit_sec": int(exam.time_limit_sec or 0),
        "config": exam.config_json or {},
        "created_at": exam.created_at,
        "updated_at": exam.updated_at,
    }


def attempt_out(attempt: ExamAttempt) -> dict:
    return {
        "id": attempt.id,
        "exam_id": attempt.exam_id,
        "status": attempt.status,
        "grading_status": attempt.grading_status,
        "score": float(attempt.score or 0),
        "max_score": float(attempt.max_score or 0),
        "accuracy": float(attempt.accuracy or 0),
        "duration_sec": int(attempt.duration_sec or 0),
        "grading_error": attempt.grading_error or "",
        "started_at": attempt.started_at,
        "submitted_at": attempt.submitted_at,
        "graded_at": attempt.graded_at,
    }


def answer_out(answer: Answer) -> dict:
    return {
        "question_id": answer.question_id,
        "response": answer.response_json or {},
        "is_correct": answer.is_correct,
        "score": answer.score,
        "grading_source": answer.grading_source or "",
        "needs_review": bool(answer.needs_review),
        "feedback": answer.ai_feedback_json or {},
    }


def exam_detail(session, exam: Exam) -> dict:  # noqa: ANN001
    payload = exam_out(exam)
    questions = list(
        session.scalars(
            select(Question).where(Question.exam_id == exam.id).order_by(Question.ordinal)
        )
    )
    recent_attempt = session.scalar(
        select(ExamAttempt)
        .where(ExamAttempt.exam_id == exam.id)
        .order_by(ExamAttempt.started_at.desc())
        .limit(1)
    )
    kp_ids = {kp_id for question in questions for kp_id in (question.kp_ids_json or [])}
    kp_names = list(
        session.scalars(select(KnowledgePoint.name).where(KnowledgePoint.id.in_(kp_ids or [""])))
    )
    payload.update(
        {
            "questions": [question_out(question) for question in questions],
            "kp_names": kp_names,
            "latest_attempt": attempt_out(recent_attempt) if recent_attempt else None,
        }
    )
    return payload


def training_item_out(item: TrainingItem, *, reveal: bool) -> dict:
    payload = dict(item.payload_json or {})
    if not reveal:
        payload.pop("answer", None)
        payload.pop("rubric", None)
        payload.pop("explanation", None)
    return {
        "id": item.id,
        "ordinal": item.ordinal,
        "stage": item.stage,
        "type": item.type,
        "kp_id": item.kp_id or "",
        "payload": payload,
        "answered": bool(item.answered),
        "correct": item.correct,
        "score": item.score,
        "response": item.response_json or {},
        "feedback": item.feedback_json or {},
    }


def training_session_out(session, train: TrainingSession) -> dict:  # noqa: ANN001
    items = list(
        session.scalars(
            select(TrainingItem)
            .where(TrainingItem.session_id == train.id)
            .order_by(TrainingItem.ordinal)
        )
    )
    kp_ids = list(train.target_kp_ids_json or [])
    kp_names = list(
        session.scalars(
            select(KnowledgePoint.name).where(KnowledgePoint.id.in_(kp_ids or [""]))
        )
    )
    return {
        "id": train.id,
        "subject_id": train.subject_id,
        "source_attempt_id": train.source_attempt_id or "",
        "mode": train.mode,
        "status": train.status,
        "error": train.error or "",
        "target_kp_ids": kp_ids,
        "target_kp_names": kp_names,
        "reason": train.reason_json or {},
        "progress": train.progress_json or {},
        "summary": train.summary_json or {},
        "created_at": train.created_at,
        "updated_at": train.updated_at,
        "items": [training_item_out(item, reveal=item.answered) for item in items],
    }
