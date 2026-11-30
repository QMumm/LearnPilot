"""Aggregated views: subject diagnostics and dashboard overview."""

from __future__ import annotations

from sqlalchemy import func, select

from ..constants import ATTEMPT_GRADED
from ..db import db_session
from ..models import (
    Answer,
    ErrorTag,
    Exam,
    ExamAttempt,
    KnowledgePoint,
    Mastery,
    Material,
    Subject,
)
from .settings_service import load_runtime_llm


def mastery_level(score: float | None) -> str:
    if score is None:
        return "未测"
    if score >= 85:
        return "稳固"
    if score >= 70:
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

    weakest = [item for item in measured if item["score"] < 70][:5]
    if len(weakest) < 3:
        extras = [item for item in measured if item not in weakest][: 3 - len(weakest)]
        weakest = weakest + extras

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
    if overall >= 80:
        return "整体掌握度处于高位，把剩余薄弱点清掉就能进入巩固期。"
    if overall >= 60:
        return "基础已经建立，优先处理排在后面的红色知识点。"
    return "掌握度偏低，建议从薄弱知识点的专项训练开始逐个击破。"


def overview() -> dict:
    runtime = load_runtime_llm()
    with db_session() as session:
        subject_count = session.scalar(select(func.count(Subject.id))) or 0
        material_count = session.scalar(select(func.count(Material.id))) or 0
        ready_materials = (
            session.scalar(select(func.count(Material.id)).where(Material.status == "ready")) or 0
        )
        kp_count = session.scalar(select(func.count(KnowledgePoint.id))) or 0
        exam_count = session.scalar(select(func.count(Exam.id))) or 0
        attempt_count = (
            session.scalar(
                select(func.count(ExamAttempt.id)).where(ExamAttempt.status == ATTEMPT_GRADED)
            )
            or 0
        )
        average = (
            session.scalar(
                select(func.avg(ExamAttempt.accuracy)).where(ExamAttempt.status == ATTEMPT_GRADED)
            )
            or 0.0
        )
        recent_exams = list(
            session.scalars(select(Exam).order_by(Exam.created_at.desc()).limit(5))
        )
        tag_rows = session.execute(
            select(ErrorTag.tag, func.count(ErrorTag.id)).group_by(ErrorTag.tag)
        ).all()
        weakest_rows = session.execute(
            select(Mastery, KnowledgePoint)
            .join(KnowledgePoint, KnowledgePoint.id == Mastery.kp_id)
            .order_by((Mastery.score * KnowledgePoint.importance).asc())
            .limit(4)
        ).all()

        return {
            "subject_count": int(subject_count),
            "material_count": int(material_count),
            "ready_material_count": int(ready_materials),
            "kp_count": int(kp_count),
            "exam_count": int(exam_count),
            "attempt_count": int(attempt_count),
            "average_accuracy": round(float(average), 4),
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
                    "error": exam.error,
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
