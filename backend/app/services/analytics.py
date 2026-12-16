"""Aggregated views: subject diagnostics and dashboard overview."""

from __future__ import annotations

from sqlalchemy import and_, case, func, select

from ..constants import ATTEMPT_GRADED, ATTEMPT_IN_PROGRESS, EXAM_READY, TRAINING_ACTIVE
from ..db import db_session
from ..public_errors import public_error_message
from ..models import (
    Answer,
    ErrorTag,
    Exam,
    ExamAttempt,
    KnowledgePoint,
    Mastery,
    Material,
    ReviewCard,
    Subject,
    TrainingSession,
    utcnow,
)
from .settings_service import load_runtime_llm
from .study_plan import read_plan

WEAK_THRESHOLD = 70


def mastery_level(score: float | None) -> str:
    if score is None:
        return "未测"
    if score >= 85:
        return "稳固"
    if score >= WEAK_THRESHOLD:
        return "较好"
    if score >= 55:
        return "待巩固"
    return "薄弱"


def subject_diagnostics(subject_id: str) -> dict:
    with db_session() as session:
        subject = session.get(Subject, subject_id)
        if subject is None:
            raise ValueError("学习空间不存在")
        kp_rows = list(
            session.scalars(
                select(KnowledgePoint)
                .where(KnowledgePoint.subject_id == subject_id)
                .order_by(KnowledgePoint.importance.desc())
            )
        )
        mastery_rows = {
            row.kp_id: row
            for row in session.scalars(select(Mastery).where(Mastery.subject_id == subject_id))
        }
        tag_rows = session.execute(
            select(ErrorTag.tag, func.count(ErrorTag.id))
            .join(Answer, Answer.id == ErrorTag.answer_id)
            .join(ExamAttempt, ExamAttempt.id == Answer.attempt_id)
            .join(Exam, Exam.id == ExamAttempt.exam_id)
            .where(Exam.subject_id == subject_id)
            .group_by(ErrorTag.tag)
        ).all()
        recent = session.execute(
            select(ExamAttempt, Exam.title)
            .join(Exam, Exam.id == ExamAttempt.exam_id)
            .where(Exam.subject_id == subject_id, ExamAttempt.status == ATTEMPT_GRADED)
            .order_by(ExamAttempt.submitted_at.desc().nullslast())
            .limit(6)
        ).all()

        measured: list[dict] = []
        unmeasured: list[dict] = []
        for kp in kp_rows:
            row = mastery_rows.get(kp.id)
            if row and not row.attempts:
                row = None
            item = {
                "kp_id": kp.id,
                "kp_name": kp.name,
                "importance": kp.importance,
                "attempts": int(row.attempts) if row else 0,
                "correct": int(row.correct) if row else 0,
                "score": float(row.score) if row else 0.0,
                "trend": list(row.trend_json or []) if row else [],
                "last_practiced_at": _iso(row.last_practiced_at) if row else None,
                "level": mastery_level(float(row.score) if row else None),
            }
            if row is None:
                item["score"] = 0.0
                item["level"] = "未测"
                unmeasured.append(item)
            else:
                measured.append(item)

    measured.sort(key=lambda item: item["score"])
    total_kp = len(kp_rows)
    overall = (
        round(
            sum(item["score"] * max(0.2, item["importance"]) for item in measured)
            / sum(max(0.2, item["importance"]) for item in measured),
            1,
        )
        if measured
        else 0.0
    )

    weakest = sorted(
        (item for item in measured if item["score"] < WEAK_THRESHOLD),
        key=lambda item: (-(100 - item["score"]) * max(0.2, item["importance"]), item["score"], item["kp_id"]),
    )[:5]

    return {
        "subject_id": subject.id,
        "subject_name": subject.name,
        "overall_mastery": overall,
        "measured_kp_count": len(measured),
        "total_kp_count": total_kp,
        "mastery": measured + unmeasured[: max(0, 40 - len(measured))],
        "weakest": weakest,
        "tag_distribution": {tag: count for tag, count in tag_rows if tag},
        "recent_attempts": [
            {
                "attempt_id": attempt.id,
                "exam_id": attempt.exam_id,
                "exam_title": title,
                "score": attempt.score,
                "max_score": attempt.max_score,
                "accuracy": attempt.accuracy,
                "submitted_at": _iso(attempt.submitted_at),
            }
            for attempt, title in recent
        ],
        "headline": _headline(measured, total_kp, overall),
    }


def _headline(measured: list[dict], total_kp: int, overall: float) -> str:
    if not measured:
        return "还没有作答数据，先生成一份自测卷即可开始建立掌握度画像。"
    if len(measured) < max(1, total_kp // 2):
        return f"已覆盖 {len(measured)}/{total_kp} 个知识点，继续测下去画像会更准。"
    if all(item["score"] >= WEAK_THRESHOLD for item in measured):
        return "已测知识点暂无薄弱项，可以用新题验证掌握情况。"
    if overall >= 80:
        return "整体掌握度处于高位，把剩余薄弱点清掉就能进入巩固期。"
    if overall >= 60:
        return "基础已经建立，优先处理排在后面的红色知识点。"
    return "掌握度偏低，建议从薄弱知识点的专项训练开始逐个击破。"


_measured = and_(KnowledgePoint.id == Mastery.kp_id, KnowledgePoint.subject_id == Mastery.subject_id,
                 Mastery.attempts > 0)
_weight = case((KnowledgePoint.importance < 0.2, 0.2), else_=KnowledgePoint.importance)


def weakest_topics():
    return (select(Mastery, KnowledgePoint).join(KnowledgePoint, _measured)
            .where(Mastery.score < WEAK_THRESHOLD)
            .order_by(((100.0 - Mastery.score) * _weight).desc(), Mastery.score, Mastery.kp_id))


def overview(subject_id: str | None = None) -> dict:
    runtime = load_runtime_llm()
    now = utcnow()
    with db_session() as session:
        subject_count = session.scalar(select(func.count(Subject.id))) or 0

        material_q = select(
            func.count(Material.id), func.count().filter(Material.status == "ready"),
            func.count().filter(Material.status.in_(("pending", "parsing", "extracting"))),
        )
        # Keep the aggregate independent of the five rows shown on the dashboard.
        kp_q = select(
            func.count(KnowledgePoint.id), func.count(Mastery.id),
            func.count().filter(Mastery.score < WEAK_THRESHOLD),
            func.sum(Mastery.score * _weight) / func.nullif(func.sum(_weight).filter(Mastery.id.is_not(None)), 0),
        ).select_from(KnowledgePoint).outerjoin(Mastery, _measured)
        exam_q = select(func.count(Exam.id))
        attempt_q = (
            select(func.count(ExamAttempt.id), func.avg(ExamAttempt.accuracy))
            .join(Exam, Exam.id == ExamAttempt.exam_id)
            .where(ExamAttempt.status == ATTEMPT_GRADED)
        )
        resume_q = (
            select(ExamAttempt.id)
            .join(Exam, Exam.id == ExamAttempt.exam_id)
            .where(ExamAttempt.status == ATTEMPT_IN_PROGRESS, Exam.status == EXAM_READY)
            .order_by(ExamAttempt.started_at.desc(), ExamAttempt.id).limit(1)
        )
        training_q = (
            select(TrainingSession.id).where(TrainingSession.status == TRAINING_ACTIVE)
            .order_by(TrainingSession.updated_at.desc(), TrainingSession.id).limit(1)
        )
        unstarted_q = (
            select(Exam.id).where(Exam.status == EXAM_READY,
                                  ~select(ExamAttempt.id).where(ExamAttempt.exam_id == Exam.id).exists())
            .order_by(Exam.created_at.desc(), Exam.id).limit(1)
        )
        recent_q = select(Exam).order_by(Exam.created_at.desc(), Exam.id)
        tag_q = (
            select(ErrorTag.tag, func.count(ErrorTag.id))
            .join(Answer, Answer.id == ErrorTag.answer_id)
            .join(ExamAttempt, ExamAttempt.id == Answer.attempt_id)
            .join(Exam, Exam.id == ExamAttempt.exam_id)
            .group_by(ErrorTag.tag)
        )
        weakest_q = weakest_topics()
        due_q = select(func.count(ReviewCard.id)).where(
            ReviewCard.status == "active", ReviewCard.due_at <= now
        )

        if subject_id:
            material_q = material_q.where(Material.subject_id == subject_id)
            kp_q = kp_q.where(KnowledgePoint.subject_id == subject_id)
            exam_q = exam_q.where(Exam.subject_id == subject_id)
            attempt_q = attempt_q.where(Exam.subject_id == subject_id)
            resume_q = resume_q.where(Exam.subject_id == subject_id)
            training_q = training_q.where(TrainingSession.subject_id == subject_id)
            unstarted_q = unstarted_q.where(Exam.subject_id == subject_id)
            recent_q = recent_q.where(Exam.subject_id == subject_id)
            tag_q = tag_q.where(Exam.subject_id == subject_id)
            weakest_q = weakest_q.where(Mastery.subject_id == subject_id)
            due_q = due_q.where(ReviewCard.subject_id == subject_id)

        material_count, ready_materials, processing = session.execute(material_q).one()
        kp_count, measured, weak_count, mastery = session.execute(kp_q).one()
        exam_count = session.scalar(exam_q) or 0
        attempt_count, average = session.execute(attempt_q).one()
        due_review_count = session.scalar(due_q) or 0
        recent_exams = list(session.scalars(recent_q.limit(5)))
        tag_rows = session.execute(tag_q).all()
        weakest_rows = session.execute(weakest_q.limit(5)).all()

        return {
            "study_plan": read_plan(session, subject_id, now) if subject_id else None,
            "subject_count": int(subject_count),
            "material_count": int(material_count),
            "ready_material_count": int(ready_materials),
            "processing_material_count": processing,
            "kp_count": int(kp_count),
            "measured_kp_count": measured,
            "weak_kp_count": weak_count,
            "overall_mastery": round(float(mastery or 0), 1),
            "resume_attempt_id": session.scalar(resume_q) if subject_id else None,
            "resume_training_id": session.scalar(training_q) if subject_id else None,
            "unstarted_exam_id": session.scalar(unstarted_q) if subject_id else None,
            "exam_count": int(exam_count),
            "attempt_count": int(attempt_count),
            "average_accuracy": round(float(average or 0), 4),
            "due_review_count": int(due_review_count),
            "weakest": [
                {
                    "kp_id": kp.id,
                    "kp_name": kp.name,
                    "importance": kp.importance,
                    "attempts": int(mastery.attempts or 0),
                    "correct": int(mastery.correct or 0),
                    "score": float(mastery.score or 0),
                    "trend": list(mastery.trend_json or []),
                    "last_practiced_at": _iso(mastery.last_practiced_at),
                    "level": mastery_level(float(mastery.score or 0)),
                }
                for mastery, kp in weakest_rows
            ],
            "recent_exams": [
                {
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
                }
                for exam in recent_exams
            ],
            "tag_distribution": {tag: count for tag, count in tag_rows if tag},
            "provider_label": runtime.provider_label,
            "offline": runtime.offline,
        }


def _iso(value) -> str | None:  # noqa: ANN001
    if value is None:
        return None
    return value.isoformat() + "Z"
