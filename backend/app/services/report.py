"""Read models for attempts: full report assembly."""

from __future__ import annotations

from hashlib import sha256

from sqlalchemy import func, select

from ..constants import ATTEMPT_IN_PROGRESS, QUESTION_TYPE_LABELS
from ..public_errors import public_error_message, public_feedback
from ..db import db_session
from ..models import (
    Answer,
    ErrorTag,
    Exam,
    ExamAttempt,
    GradeRevision,
    KnowledgePoint,
    Mastery,
    Material,
    MaterialChunk,
    Question,
    QuestionIssue,
)


class ReportNotReadyError(ValueError):
    """An active attempt cannot reveal reference answers."""


def question_sources(session, exam: Exam, question: Question) -> dict:
    ids = list(dict.fromkeys(question.source_chunk_ids_json or []))
    query = select(MaterialChunk, Material.title).join(Material).where(
        Material.subject_id == exam.subject_id, MaterialChunk.id.in_(ids),
    )
    selected = (exam.config_json or {}).get("material_ids")
    if selected:
        query = query.where(Material.id.in_(selected))
    rows = {chunk.id: (chunk, title) for chunk, title in session.execute(query)}
    chunks = []
    span = question.source_span_json or {}
    for chunk_id in ids:
        if chunk_id not in rows:
            continue
        chunk, title = rows[chunk_id]
        quote = None
        if span.get("chunk_id") == chunk_id:
            start = span["start"]
            candidate = chunk.text.strip()[start:start + span["length"]]
            if sha256(candidate.encode()).hexdigest() == span["digest"]:
                quote = candidate
        chunks.append({"id": chunk_id, "material_id": chunk.material_id, "material_title": title,
                       "ordinal": chunk.ordinal, "heading": chunk.heading, "text": chunk.text, "quote": quote})
    return {"chunks": chunks, "missing": len(ids) - len(chunks)}


def build_attempt_report(attempt_id: str) -> dict:
    with db_session() as session:
        attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            raise ValueError("作答记录不存在")
        if attempt.status == ATTEMPT_IN_PROGRESS:
            raise ReportNotReadyError("交卷后才能查看答案与解析")
        exam = session.get(Exam, attempt.exam_id)
        if exam is None:
            raise ValueError("试卷不存在")
        # Read scores and their edit versions in the same statement. No per-question
        # queries, revision text or material body in the report polling path.
        latest = (select(func.max(GradeRevision.revision))
                  .where(GradeRevision.attempt_id == attempt_id, GradeRevision.question_id == Question.id)
                  .scalar_subquery())
        questions = session.execute(
            select(Question, Answer, QuestionIssue, latest)
            .outerjoin(Answer, (Answer.question_id == Question.id) & (Answer.attempt_id == attempt_id))
            .outerjoin(QuestionIssue, (QuestionIssue.question_id == Question.id) & (QuestionIssue.attempt_id == attempt_id))
            .where(Question.exam_id == exam.id).order_by(Question.ordinal)
        ).all()
        kp_rows = list(
            session.scalars(
                select(KnowledgePoint).where(KnowledgePoint.subject_id == exam.subject_id)
            )
        )
        kp_names = {kp.id: kp.name for kp in kp_rows}
        mastery = {
            row.kp_id: row.score
            for row in session.scalars(
                select(Mastery).where(Mastery.subject_id == exam.subject_id)
            )
        }
        tags = session.execute(
            select(ErrorTag.tag, func.count(ErrorTag.id))
            .join(Answer, Answer.id == ErrorTag.answer_id)
            .where(Answer.attempt_id == attempt_id)
            .group_by(ErrorTag.tag)
        ).all()

        report_items: list[dict] = []
        kp_stats: dict[str, dict] = {}
        for question, answer, issue, revision in questions:
            answer_dict = _answer_dict(answer, question.id)
            report_items.append(
                {
                    "question": {
                        "id": question.id,
                        "exam_id": question.exam_id,
                        "ordinal": question.ordinal,
                        "type": question.type,
                        "stem": question.stem,
                        "options": question.options_json or [],
                        "difficulty": question.difficulty,
                        "points": question.points,
                        "kp_ids": question.kp_ids_json or [],
                        "answer": question.answer_json or {},
                        "explanation": question.explanation,
                        "rubric": question.rubric_json or [],
                        "source_chunk_ids": question.source_chunk_ids_json or [],
                    },
                    "answer": answer_dict,
                    "issue": issue,
                    "revision": revision or 0,
                }
            )
            points = float(question.points or 0) or 1.0
            score = float(answer.score or 0) if answer else 0.0
            for kp_id in dict.fromkeys(question.kp_ids_json or []):
                bucket = kp_stats.setdefault(
                    kp_id, {"kp_id": kp_id, "kp_name": kp_names.get(kp_id, "未命名"), "total": 0, "correct": 0, "score": 0.0, "points": 0.0}
                )
                bucket["total"] += 1
                bucket["points"] += points
                bucket["score"] += score
                if answer is not None and answer.is_correct:
                    bucket["correct"] += 1

        breakdown = []
        for bucket in kp_stats.values():
            rate = bucket["score"] / bucket["points"] if bucket["points"] else 0.0
            breakdown.append(
                {
                    "kp_id": bucket["kp_id"],
                    "kp_name": bucket["kp_name"],
                    "total": bucket["total"],
                    "correct": bucket["correct"],
                    "score_rate": round(rate, 3),
                    "mastery_score": mastery.get(bucket["kp_id"]),
                }
            )
        breakdown.sort(key=lambda item: item["score_rate"])

        stored = dict(attempt.report_json or {})
        weakest = [item["kp_id"] for item in breakdown if item["score_rate"] < 0.7][:5]
        advice = list(stored.get("advice") or [])
        if not advice:
            advice = _default_advice(attempt.accuracy)

        return {
            "attempt": _attempt_dict(attempt),
            "exam": {
                "id": exam.id,
                "subject_id": exam.subject_id,
                "title": exam.title,
                "status": exam.status,
                "error": public_error_message(exam.error),
                "question_count": exam.question_count,
                "total_points": exam.total_points,
                "time_limit_sec": exam.time_limit_sec,
                "config": exam.config_json or {},
                "created_at": exam.created_at,
                "updated_at": exam.updated_at,
            },
            "questions": report_items,
            "kp_breakdown": breakdown,
            "tag_distribution": {tag: count for tag, count in tags if tag},
            "weakest_kp_ids": weakest,
            "headline": str(stored.get("headline") or ""),
            "advice": advice,
        }


def _attempt_dict(attempt: ExamAttempt) -> dict:
    return {
        "id": attempt.id,
        "exam_id": attempt.exam_id,
        "status": attempt.status,
        "grading_status": attempt.grading_status,
        "score": attempt.score,
        "max_score": attempt.max_score,
        "accuracy": attempt.accuracy,
        "duration_sec": attempt.duration_sec,
        "grading_error": public_error_message(attempt.grading_error),
        "started_at": attempt.started_at,
        "submitted_at": attempt.submitted_at,
        "graded_at": attempt.graded_at,
    }


def _answer_dict(answer: Answer | None, question_id: str = "") -> dict:
    if answer is None:
        return {
            "question_id": question_id,
            "response": {},
            "is_correct": None,
            "score": None,
            "grading_source": "",
            "needs_review": True,
            "feedback": {"verdict": "未作答", "detail": "该题没有作答记录。"},
        }
    return {
        "question_id": answer.question_id,
        "response": answer.response_json or {},
        "is_correct": answer.is_correct,
        "score": answer.score,
        "grading_source": answer.grading_source,
        "needs_review": answer.needs_review,
        "feedback": public_feedback(answer.ai_feedback_json),
    }


def _default_advice(accuracy: float) -> list[str]:
    if accuracy >= 0.85:
        return ["整体掌握良好，建议提高难度或换题型检验迁移能力。"]
    if accuracy >= 0.6:
        return ["针对本轮失分最多的知识点做一轮专项训练，再复测一次。"]
    return ["先回到资料原文重建基础概念，从专项训练开始，暂不要直接刷新难题。"]


def question_type_label(qtype: str) -> str:
    return QUESTION_TYPE_LABELS.get(qtype, qtype)
