"""Wrong-answer collection and spaced retries, independent of exam records."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import String, case, cast, func, literal, or_, select, update
from sqlalchemy.orm import Session

from ..constants import ATTEMPT_GRADED, OBJECTIVE_TYPES
from ..db import db_session
from ..models import (
    Answer, Exam, ExamAttempt, KnowledgePoint, Question, ReviewCard, ReviewEvent, utcnow,
)
from ..serializers import question_detail, question_out
from .llm import LLMError, llm_service
from .review_settings import load_review_schedule

class ReviewConflict(ValueError):
    """The schedule or client version no longer permits this retry."""


def sync_attempt_reviews(session: Session, attempt: ExamAttempt, questions, answers) -> None:
    """Reconcile confirmed lost points; repeated grading must not reset a schedule.

    Recompute counts from persisted attempts so manual score corrections and job
    retries cannot inflate them. Pending/manual-review scores are never mistakes.
    """
    if attempt.status != ATTEMPT_GRADED:
        return
    exam = session.get(Exam, attempt.exam_id)
    if exam is None:
        return
    question_map = questions if isinstance(questions, dict) else {q.id: q for q in questions}
    if not question_map:
        return
    session.flush()
    rows = session.execute(
        select(Answer, ExamAttempt)
        .join(ExamAttempt, ExamAttempt.id == Answer.attempt_id)
        .where(
            Answer.question_id.in_(question_map),
            ExamAttempt.status == ATTEMPT_GRADED,
            Answer.needs_review.is_(False),
            Answer.score.is_not(None),
            Answer.grading_source != "fallback",
        )
    ).all()
    wrong_by_question: dict[str, list] = {}
    for answer, source in rows:
        question = question_map[answer.question_id]
        if float(answer.score) + 1e-6 < float(question.points):
            wrong_by_question.setdefault(question.id, []).append((answer, source))
    cards = {
        card.question_id: card
        for card in session.scalars(
            select(ReviewCard).where(ReviewCard.question_id.in_(question_map))
        )
    }
    now = utcnow()
    for question_id in question_map:
        wrong = wrong_by_question.get(question_id, [])
        card = cards.get(question_id)
        if not wrong:
            if card is not None:
                session.delete(card)
            continue
        answer, source = max(
            wrong,
            key=lambda row: (row[1].submitted_at or row[1].started_at, row[1].id),
        )
        wrong_at = source.submitted_at or source.started_at
        if card is None:
            session.add(ReviewCard(
                subject_id=exam.subject_id,
                question_id=question_id,
                source_attempt_id=source.id,
                source_answer_id=answer.id,
                wrong_count=len(wrong),
                last_wrong_at=wrong_at,
                due_at=now,
            ))
            continue
        # New failed exam attempts reactivate mastered cards. A correction to an
        # older attempt or a startup backfill leaves completed retries intact.
        if answer.id != card.source_answer_id and wrong_at >= card.last_wrong_at:
            card.status = "active"
            card.streak = 0
            card.interval_days = 0
            card.due_at = now
            card.last_wrong_at = wrong_at
        card.source_attempt_id = source.id
        card.source_answer_id = answer.id
        card.wrong_count = len(wrong)


def backfill_review_cards() -> None:
    """Upgrade existing databases using the same idempotent collection rules."""
    with db_session() as session:
        exams = list(session.scalars(
            select(Exam).where(
                select(ExamAttempt.id).where(
                    ExamAttempt.exam_id == Exam.id,
                    ExamAttempt.status == ATTEMPT_GRADED,
                ).exists()
            )
        ))
        for exam in exams:
            attempt = session.scalar(select(ExamAttempt).where(
                ExamAttempt.exam_id == exam.id, ExamAttempt.status == ATTEMPT_GRADED,
            ))
            questions = {q.id: q for q in session.scalars(
                select(Question).where(Question.exam_id == exam.id)
            )}
            sync_attempt_reviews(session, attempt, questions, [])


def _card_payload(session: Session, card: ReviewCard, *, detail: bool = False,
                  kp_names: dict[str, str] | None = None,
                  question: Question | None = None, exam: Exam | None = None,
                  source: Answer | None = None) -> dict:
    from ..public_errors import public_feedback

    question = question or session.get(Question, card.question_id)
    exam = exam or session.get(Exam, question.exam_id)
    source = source or session.get(Answer, card.source_answer_id)
    if kp_names is None:
        kp_names = dict(session.execute(select(KnowledgePoint.id, KnowledgePoint.name).where(
            KnowledgePoint.id.in_(question.kp_ids_json or [])
        )).all())
    payload = {
        "id": card.id,
        "subject_id": card.subject_id,
        "source_attempt_id": card.source_attempt_id,
        "exam_title": exam.title,
        "question": question_detail(question) if detail else question_out(question),
        "previous_response": (source.response_json or {}) if source is not None else {},
        "wrong_count": card.wrong_count,
        "review_count": card.review_count,
        "streak": card.streak,
        "interval_days": card.interval_days,
        "status": card.status,
        "due_at": card.due_at,
        "last_reviewed_at": card.last_reviewed_at,
        "kp_names": [kp_names[k] for k in question.kp_ids_json or [] if k in kp_names],
    }
    if detail:
        history = list(session.scalars(select(ReviewEvent).where(
            ReviewEvent.card_id == card.id,
        ).order_by(ReviewEvent.created_at.desc(), ReviewEvent.id.desc()).limit(20)))
        payload.update({
            "previous_feedback": public_feedback(source.ai_feedback_json) if source is not None else {},
            "history": [{
                "id": event.id,
                "response": event.response_json,
                "score": event.score,
                "is_correct": event.is_correct,
                "feedback": event.feedback_json,
                "created_at": event.created_at,
            } for event in history],
        })
    return payload


def list_reviews(*, subject_id: str | None = None, status: str = "due", query: str = "",
                 page: int = 1, page_size: int = 20) -> dict:
    with db_session() as session:
        base = select(ReviewCard, Question, Exam).join(Question, Question.id == ReviewCard.question_id).join(
            Exam, Exam.id == Question.exam_id,
        )
        scope = [ReviewCard.subject_id == subject_id] if subject_id else []
        now = utcnow()
        total, active, due, mastered = session.execute(select(
            func.count(ReviewCard.id),
            func.sum(case((ReviewCard.status == "active", 1), else_=0)),
            func.sum(case(((ReviewCard.status == "active") & (ReviewCard.due_at <= now), 1), else_=0)),
            func.sum(case((ReviewCard.status == "mastered", 1), else_=0)),
        ).where(*scope)).one()
        base = base.where(*scope)
        if status == "due":
            base = base.where(ReviewCard.status == "active", ReviewCard.due_at <= now)
        elif status in {"active", "mastered"}:
            base = base.where(ReviewCard.status == status)
        text = query.strip()
        if text:
            # Match every linked knowledge point without truncating the ID
            # list or expanding it into an unbounded chain of OR conditions.
            # IDs are generated hex strings, so quoted JSON membership can
            # use the same portable text comparison on SQLite/PostgreSQL.
            kp_match = select(KnowledgePoint.id).where(
                KnowledgePoint.subject_id == ReviewCard.subject_id,
                KnowledgePoint.name.contains(text, autoescape=True),
                cast(Question.kp_ids_json, String).contains(
                    literal('"') + KnowledgePoint.id + literal('"')
                ),
            ).exists()
            base = base.where(or_(
                Question.stem.contains(text, autoescape=True),
                Exam.title.contains(text, autoescape=True),
                kp_match,
            ))
        count_query = base.with_only_columns(ReviewCard.id).order_by(None)
        count = session.scalar(select(func.count()).select_from(count_query.subquery())) or 0
        cards = list(session.execute(base.order_by(
            ReviewCard.due_at, ReviewCard.created_at, ReviewCard.id,
        ).offset((page - 1) * page_size).limit(page_size)))
        source_ids = {card.source_answer_id for card, _question, _exam in cards}
        source_answers = {
            answer.id: answer
            for answer in session.scalars(select(Answer).where(Answer.id.in_(source_ids)))
        } if source_ids else {}
        kp_ids = {
            kp_id
            for _card, question, _exam in cards
            for kp_id in question.kp_ids_json or []
        }
        kp_query = select(KnowledgePoint.id, KnowledgePoint.name)
        if kp_ids:
            kp_query = kp_query.where(KnowledgePoint.id.in_(kp_ids))
            if subject_id:
                kp_query = kp_query.where(KnowledgePoint.subject_id == subject_id)
            kp_names = dict(session.execute(kp_query).all())
        else:
            kp_names = {}
        return {
            "items": [
                _card_payload(
                    session, card, kp_names=kp_names, question=question, exam=exam,
                    source=source_answers.get(card.source_answer_id),
                )
                for card, question, exam in cards
            ],
            "total": int(count), "page": page, "page_size": page_size,
            "stats": {"total": int(total), "active": int(active or 0),
                      "due": int(due or 0), "mastered": int(mastered or 0)},
        }


def get_review(card_id: str) -> dict:
    with db_session() as session:
        card = session.get(ReviewCard, card_id)
        if card is None:
            raise LookupError("错题记录不存在")
        return _card_payload(session, card, detail=True)


def _check_retry(card: ReviewCard, expected_review_count: int, now) -> None:
    if card.review_count != expected_review_count:
        raise ReviewConflict("该题复习记录已更新，请刷新后继续")
    if card.status != "active":
        raise ReviewConflict("该题已完成复习计划")
    if card.due_at > now:
        raise ReviewConflict("该题尚未到复习时间，请按计划稍后再来")


def _grade_response(question: Question, response: dict) -> tuple[bool, float, dict, str]:
    from .grading import _has_response, _response_text, grade_objective, grade_subjective_payload

    if question.type in OBJECTIVE_TYPES:
        correct, score, feedback = grade_objective(question, response)
        return correct, score, feedback, "auto"
    if not _has_response(response):
        return False, 0.0, {"verdict": "未作答", "detail": "该题未作答，计 0 分。"}, "auto"
    feedback, score, source = grade_subjective_payload(
        stem=question.stem, points=question.points,
        answer_json=question.answer_json or {}, rubric_json=question.rubric_json or [],
        response=_response_text(response), service=llm_service(), allow_manual=False,
    )
    if source == "fallback":
        raise LLMError("本次主观题判分未完成，请稍后重试；复习进度未变更")
    return score + 1e-6 >= question.points, score, feedback, source


def answer_review(card_id: str, response: dict, expected_review_count: int) -> dict:
    from .grading import bump_mastery
    from ..mastery_safety import lock_learning_subject

    # Release the read session while an AI call may run and write its audit log.
    with db_session() as session:
        card = session.get(ReviewCard, card_id)
        if card is None:
            raise LookupError("错题记录不存在")
        _check_retry(card, expected_review_count, utcnow())
        source_answer_id = card.source_answer_id
        subject_id = card.subject_id
        question = session.get(Question, card.question_id)
    correct, score, feedback, source = _grade_response(question, response)
    if source == "fallback":
        raise LLMError("本次主观题判分未完成，请稍后重试；复习进度未变更")
    # Full marks are required, including for partially-correct fill/essay items.
    correct = bool(correct) and score + 1e-6 >= question.points
    now = utcnow()
    with db_session() as session:
        try:
            lock_learning_subject(session, subject_id)
        except ValueError as exc:
            raise LookupError("错题记录不存在") from exc
        card = session.get(ReviewCard, card_id)
        if card is None:
            raise LookupError("错题记录不存在")
        _check_retry(card, expected_review_count, now)
        if card.source_answer_id != source_answer_id:
            raise ReviewConflict("该题有新的考试错答，请刷新后重新复习")
        streak = card.streak + 1 if correct else 0
        schedule = load_review_schedule(session)
        intervals = schedule.intervals_days
        interval = intervals[min(streak - 1, len(intervals) - 1)] if correct else schedule.failure_days
        result = session.execute(update(ReviewCard).where(
            ReviewCard.id == card_id,
            ReviewCard.review_count == expected_review_count,
            ReviewCard.source_answer_id == source_answer_id,
            ReviewCard.status == "active", ReviewCard.due_at <= now,
        ).values(
            review_count=expected_review_count + 1, streak=streak,
            interval_days=interval, status="mastered" if streak >= len(intervals) else "active",
            due_at=now + timedelta(days=interval), last_reviewed_at=now,
        ))
        if result.rowcount != 1:
            raise ReviewConflict("该题复习记录已更新，请刷新后继续")
        session.add(ReviewEvent(
            card_id=card_id, response_json=response, score=score,
            is_correct=correct, feedback_json=feedback, grading_source=source, created_at=now,
        ))
        kp_ids = set(question.kp_ids_json or [])
        valid_kps = list(session.scalars(select(KnowledgePoint.id).where(
            KnowledgePoint.subject_id == card.subject_id, KnowledgePoint.id.in_(kp_ids),
        )))
        for kp_id in valid_kps:
            bump_mastery(session, card.subject_id, kp_id, score / max(question.points, 1e-6))
        session.flush()
        session.refresh(card)
        return {
            "card": _card_payload(session, card, detail=True),
            "answer": {
                "question_id": question.id, "response": response, "score": score,
                "is_correct": correct, "needs_review": False,
                "grading_source": source, "feedback": feedback,
            },
        }
