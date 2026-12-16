"""Grading: objective auto-scoring, AI rubric grading, mastery and diagnosis."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

from sqlalchemy import delete, select

from ..capacity import submission_mark
from ..constants import (
    ATTEMPT_GRADED,
    ATTEMPT_GRADING,
    ATTEMPT_GRADING_FAILED,
    ATTEMPT_IN_PROGRESS,
    ATTEMPT_SUBMITTED,
    ERROR_TAGS,
    GRADING_SOURCE_AI,
    GRADING_SOURCE_AUTO,
    GRADING_SOURCE_FALLBACK,
    GRADING_SOURCE_MANUAL,
    OBJECTIVE_TYPES,
    QUESTION_TYPE_LABELS,
    SUBJECTIVE_TYPES,
    TAG_SEVERITY,
)
from ..db import db_session
from ..job_context import stage_job
from ..models import (
    Answer,
    ErrorTag,
    Exam,
    ExamAttempt,
    GradeRevision,
    KnowledgePoint,
    Mastery,
    Question,
    utcnow,
)
from ..public_errors import public_error_message
from .llm import LLMError, llm_service
from .llm.contracts import DiagnosisReport, SubjectiveGrade
from .textutil import truncate

Progress = Callable[[int, str, str], None]


def _noop(_percent: int, _stage: str, _message: str) -> None:
    return None


_FILL_WIDTH_TRANSLATION = str.maketrans({
    chr(code): chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)
} | {"−": "-"})
_FILL_TEXT_TERM = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]{3,}")


def _normalize_fill_answer(text: str) -> str:
    """Fold typography while retaining operators, decimals and grouping.

    NFKC is deliberately avoided: it also turns x² into x2 and a₁ into a1.
    """
    return re.sub(r"\s+", "", str(text).translate(_FILL_WIDTH_TRANSLATION).casefold())


# ── objective grading ───────────────────────────────────────
def grade_objective(question: Question, response: dict) -> tuple[bool, float, dict]:
    """Returns (is_correct, score, feedback) for an objectively gradable item."""
    return grade_objective_parts(
        qtype=question.type,
        points=float(question.points or 0.0),
        answer=question.answer_json or {},
        response=response or {},
    )


def grade_objective_parts(
    *, qtype: str, points: float, answer: dict, response: dict
) -> tuple[bool, float, dict]:
    """Type-driven objective grading, usable without a persisted Question."""
    qtype = qtype or "single"

    if qtype == "single":
        expected = str(answer.get("value") or "").strip().upper()
        actual = str((response or {}).get("value") or "").strip().upper()
        correct = bool(expected) and actual == expected
        feedback = {
            "verdict": "正确" if correct else "错误",
            "expected": expected,
            "actual": actual,
            "detail": "" if correct else f"正确答案是 {expected or '（缺失）'}。",
        }
        return correct, points if correct else 0.0, feedback

    if qtype == "multiple":
        expected = {str(value).strip().upper() for value in (answer.get("values") or [])}
        raw = (response or {}).get("values")
        if isinstance(raw, str):
            raw = [raw]
        elif not isinstance(raw, (list, tuple)):
            raw = []
        actual = {str(value).strip().upper() for value in raw}
        correct = bool(expected) and actual == expected
        if correct:
            detail = ""
        elif actual and actual < expected:
            detail = "选项不全，多选题需完全正确才计分。"
        elif actual & expected:
            detail = "包含错误选项，多选题需完全正确才计分。"
        else:
            detail = "未选中任何正确选项。"
        return (
            correct,
            points if correct else 0.0,
            {
                "verdict": "正确" if correct else "错误",
                "expected": sorted(expected),
                "actual": sorted(actual),
                "detail": detail,
            },
        )

    if qtype == "truefalse":
        expected = bool(answer.get("value"))
        raw = (response or {}).get("value")
        actual = None
        if isinstance(raw, str):
            normalized = raw.strip().lower()
            if normalized in {"true", "t", "1", "正确", "对", "是"}:
                actual = True
            elif normalized in {"false", "f", "0", "错误", "错", "否"}:
                actual = False
        elif isinstance(raw, (bool, int, float)) and raw in (0, 1):
            actual = bool(raw)
        correct = actual is not None and actual == expected
        return (
            correct,
            points if correct else 0.0,
            {
                "verdict": "正确" if correct else "错误",
                "expected": expected,
                "actual": actual,
                "detail": "" if correct else f"正确判断是「{'正确' if expected else '错误'}」。",
            },
        )

    if qtype == "fill":
        expected_blanks: list[list[str]] = answer.get("blanks") or []
        raw = (response or {}).get("blanks")
        if isinstance(raw, str):
            raw = [raw]
        elif not isinstance(raw, (list, tuple)):
            raw = []
        actual_blanks = [str(item or "") for item in raw]
        hits = 0
        details: list[dict] = []
        for index, candidates in enumerate(expected_blanks):
            actual = actual_blanks[index] if index < len(actual_blanks) else ""
            matched = False
            norm_actual = _normalize_fill_answer(actual)
            if norm_actual:
                for candidate in candidates:
                    norm_candidate = _normalize_fill_answer(candidate)
                    if not norm_candidate:
                        continue
                    if norm_actual == norm_candidate or (
                        # Preserve explanations around Chinese knowledge terms;
                        # numeric and symbolic answers must match a whole alias.
                        _FILL_TEXT_TERM.fullmatch(norm_candidate)
                        and norm_candidate in norm_actual
                    ):
                        matched = True
                        break
            hits += 1 if matched else 0
            details.append(
                {
                    "blank": index + 1,
                    "expected": candidates,
                    "actual": actual,
                    "correct": matched,
                }
            )
        total = max(1, len(expected_blanks))
        correct = hits == total
        # Partial credit on an incorrect answer must stay strictly below full marks
        # so the item still enters the mistake notebook and never misreports 100%.
        score = points if correct else math.floor(points * hits / total * 2) / 2
        return (
            correct,
            min(points, score),
            {
                "verdict": "正确" if correct else ("部分正确" if hits else "错误"),
                "blanks": details,
                "detail": f"{hits}/{total} 个空正确。",
            },
        )

    return False, 0.0, {"verdict": "未识别题型", "detail": "该题无法自动判分。"}


def auto_grade_objective(session, attempt: ExamAttempt, questions: dict[str, Question],
                         answers: dict[str, Answer] | None = None) -> list[Answer]:  # noqa: ANN001
    if answers is None:
        answers = {answer.question_id: answer for answer in attempt.answers}
    for question_id, question in questions.items():
        if question.type not in OBJECTIVE_TYPES:
            continue
        answer = answers.get(question_id)
        if answer is not None and answer.score is not None:
            continue  # Recovery after a partial run must preserve existing grades and mastery markers.
        if answer is None:
            answer = Answer(attempt_id=attempt.id, question_id=question_id, response_json={})
            answers[question_id] = answer
        is_correct, score, feedback = grade_objective(question, answer.response_json or {})
        answer.is_correct = is_correct
        answer.score = score
        answer.auto_graded = True
        answer.grading_source = GRADING_SOURCE_AUTO
        answer.needs_review = False
        answer.ai_feedback_json = feedback
        answer.graded_at = utcnow()
        session.add(answer)
    return list(answers.values())


# ── submission ──────────────────────────────────────────────
def submit_attempt(attempt_id: str, *, defer_objective: bool = False) -> tuple[ExamAttempt, str | None]:
    """Return the committed attempt and the exact job to notify, if any."""
    with db_session() as session:
        from sqlalchemy import update

        dialect = session.get_bind().dialect
        lock = (update(ExamAttempt).where(ExamAttempt.id == attempt_id)
                .values(status=ExamAttempt.status).execution_options(synchronize_session=False))
        if dialect.name == "sqlite" and dialect.update_returning:
            # Read the frozen row under the same write lock in one statement.
            attempt = session.scalars(lock.returning(ExamAttempt)).one_or_none()
        else:
            session.execute(lock)
            attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            raise ValueError("作答记录不存在")
        if attempt.status in {ATTEMPT_GRADED, ATTEMPT_GRADING, ATTEMPT_SUBMITTED}:
            return attempt, None
        if attempt.status == ATTEMPT_GRADING_FAILED:
            attempt.status = ATTEMPT_GRADING
            attempt.grading_status = "grading"
            attempt.grading_error = ""
            session.add(attempt)
            job = stage_job(session, "grade_attempt", attempt_id, resource_locked=True)
            session.flush()
            return attempt, job.id
        if attempt.status != ATTEMPT_IN_PROGRESS:
            raise ValueError("当前作答状态不能交卷")
        attempt.submitted_at = attempt.submitted_at or utcnow()
        started = attempt.started_at
        if started:
            attempt.duration_sec = max(0, int((utcnow() - started).total_seconds()))
        if defer_objective:
            # The submission lock freezes the saved responses and the durable
            # job commits with it. Keep all per-question work off the HTTP path.
            attempt.grading_status = "grading"
        else:
            exam = session.get(Exam, attempt.exam_id)
            if exam is None:
                raise ValueError("试卷不存在")
            questions = {q.id: q for q in session.scalars(
                select(Question).where(Question.exam_id == exam.id).order_by(Question.ordinal)
            )}
            answers = auto_grade_objective(session, attempt, questions)
            recalc_totals(session, attempt, questions, answers)
        # Every paper needs the final mastery/diagnosis pass, including papers
        # that contain only objective questions.
        attempt.status = ATTEMPT_GRADING
        session.add(attempt)
        submission_mark("freeze")
        job = stage_job(session, "grade_attempt", attempt_id, resource_locked=True)
        session.flush()
        submission_mark("stage")
        return attempt, job.id


def recalc_totals(session, attempt: ExamAttempt, questions: dict[str, Question], answers: list[Answer]) -> None:  # noqa: ANN001
    score = 0.0
    max_score = sum(float(question.points or 0) for question in questions.values())
    graded = 0
    for answer in answers:
        question = questions.get(answer.question_id)
        if question is None:
            continue
        if answer.score is not None:
            score += float(answer.score)
            graded += 1
    attempt.score = round(score, 1)
    attempt.max_score = round(max_score, 1)
    attempt.accuracy = round(score / max_score, 4) if max_score else 0.0
    attempt.grading_status = "done" if graded == len(questions) else "partial"
    session.add(attempt)


# ── AI grading + diagnosis pipeline ─────────────────────────
def run_grade_attempt(attempt_id: str, progress: Progress | None = None) -> None:
    report = progress or _noop
    try:
        _run_grade_attempt(attempt_id, report)
    except Exception as exc:
        with db_session() as session:
            attempt = session.get(ExamAttempt, attempt_id)
            if attempt is not None:
                attempt.status = ATTEMPT_GRADING_FAILED
                attempt.grading_status = "failed"
                attempt.grading_error = (str(exc) or exc.__class__.__name__)[:800]
                session.add(attempt)
        raise


def _run_grade_attempt(attempt_id: str, report: Progress) -> None:
    with db_session() as session:
        attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            raise ValueError("作答记录不存在")
        if attempt.status == ATTEMPT_GRADED:
            return
        exam = session.get(Exam, attempt.exam_id)
        if exam is None:
            raise ValueError("试卷不存在")
        questions = {
            question.id: question
            for question in session.scalars(select(Question).where(Question.exam_id == exam.id).order_by(Question.ordinal))
        }
        answers = {
            answer.question_id: answer
            for answer in session.scalars(select(Answer).where(Answer.attempt_id == attempt.id))
        }
        subject_id = exam.subject_id
        if any(q.type in OBJECTIVE_TYPES and (qid not in answers or answers[qid].score is None)
               for qid, q in questions.items()):
            graded = auto_grade_objective(session, attempt, questions, answers)
            recalc_totals(session, attempt, questions, graded)
        attempt.status = ATTEMPT_GRADING
        attempt.grading_status = "grading"
        session.add(attempt)

    service = llm_service()
    subjective = [qid for qid, question in questions.items() if question.type in SUBJECTIVE_TYPES]
    graded_count = 0
    for index, question_id in enumerate(subjective):
        question = questions[question_id]
        answer = answers.get(question_id)
        if answer is not None and answer.score is not None and not answer.needs_review:
            continue
        report(10 + int(60 * index / max(1, len(subjective))), "评分", f"AI 正在评分：{truncate(question.stem, 18)}")
        if answer is None or not _has_response(answer.response_json):
            with db_session() as session:
                if session.get(ExamAttempt, attempt_id) is None:
                    return
                row = session.get(Answer, answer.id) if answer else None
                if row is None:
                    row = Answer(attempt_id=attempt_id, question_id=question_id, response_json={})
                    session.add(row)
                row.score = 0.0
                row.is_correct = False
                row.auto_graded = True
                row.grading_source = GRADING_SOURCE_AUTO
                row.needs_review = False
                row.ai_feedback_json = {"verdict": "未作答", "detail": "该题未作答，计 0 分。"}
                row.graded_at = utcnow()
                session.add(row)
            graded_count += 1
            continue

        feedback, score, source = _grade_subjective(service, question, answer)
        with db_session() as session:
            if session.get(ExamAttempt, attempt_id) is None:
                return
            row = session.get(Answer, answer.id)
            if row is None:
                row = Answer(attempt_id=attempt_id, question_id=question_id)
                session.add(row)
            row.score = score
            row.is_correct = score >= float(question.points or 0) * 0.6
            row.auto_graded = source == GRADING_SOURCE_AI
            row.grading_source = source
            row.needs_review = source != GRADING_SOURCE_AI
            row.ai_feedback_json = feedback
            row.graded_at = utcnow()
            session.add(row)
        graded_count += 1

    report(74, "汇总", "正在汇总成绩并更新掌握度…")

    with db_session() as session:
        from ..mastery_safety import lock_learning_subject

        try:
            lock_learning_subject(session, subject_id)
        except ValueError:
            return
        attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            return
        answers = list(session.scalars(select(Answer).where(Answer.attempt_id == attempt.id)))
        _recompute_attempt_and_mastery(
            session, attempt, questions, answers, sync_reviews=False,
        )
        # Diagnosis still belongs to this task; retain a resumable state until
        # it is persisted. Mastery samples already carry replay markers.
        attempt.status = ATTEMPT_GRADING

    report(84, "诊断", "AI 正在分析错题原因…")

    with db_session() as session:
        attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            return
        answers = {
            answer.question_id: answer
            for answer in session.scalars(select(Answer).where(Answer.attempt_id == attempt_id))
        }
        kp_names = {kp.id: kp.name for kp in session.scalars(
            select(KnowledgePoint).where(KnowledgePoint.subject_id == subject_id)
        )}
    # Keep the LLM diagnosis call outside the DB transaction so SQLite does not
    # hold an open read snapshot across a potentially slow network request.
    diagnosis = _diagnose(service, attempt, questions, answers, kp_names)
    with db_session() as session:
        from ..mastery_safety import lock_learning_subject
        from .review import sync_attempt_reviews

        try:
            lock_learning_subject(session, subject_id)
        except ValueError:
            return
        attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            return
        current_answers = {
            answer.question_id: answer
            for answer in session.scalars(select(Answer).where(Answer.attempt_id == attempt_id))
        }
        attempt.report_json = diagnosis
        session.add(attempt)
        _write_error_tags(session, current_answers, questions, diagnosis, kp_names)
        attempt.status = ATTEMPT_GRADED
        sync_attempt_reviews(session, attempt, questions, list(current_answers.values()))
        final_score = attempt.score
        final_max = attempt.max_score

    report(100, "完成", f"评分完成：{final_score}/{final_max} 分")


def _has_response(response: dict | None) -> bool:
    if not response:
        return False
    for value in response.values():
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, list) and any(str(item).strip() for item in value):
            return True
        if isinstance(value, bool):
            return True
    return False


def _grade_subjective(service, question: Question, answer: Answer) -> tuple[dict, float, str]:  # noqa: ANN001
    return grade_subjective_payload(
        stem=question.stem,
        points=float(question.points or 0.0),
        answer_json=question.answer_json or {},
        rubric_json=question.rubric_json or [],
        response=_response_text(answer.response_json),
        service=service,
    )


def grade_subjective_payload(
    *,
    stem: str,
    points: float,
    answer_json: dict,
    rubric_json: list,
    response: str,
    service=None,  # noqa: ANN001
    allow_manual: bool = True,
) -> tuple[dict, float, str]:
    service = service or llm_service()
    rubric = rubric_json or []
    response_text = response or ""
    model_answer = str(answer_json.get("model_answer") or "")
    key_points = [str(point) for point in (answer_json.get("key_points") or [])]

    rubric_text = "\n".join(
        f"- {item.get('point')}（权重 {item.get('weight')}）" for item in rubric
    ) or "\n".join(f"- {point}" for point in key_points)

    try:
        grade = service.generate(
            prompt_key="grade_subjective",
            schema=SubjectiveGrade,
            purpose="grade_subjective",
            max_tokens=1200,
            mock_context={
                "response": response_text,
                "points": points,
                "model_answer": model_answer,
                "key_points": key_points,
                "rubric": rubric,
            },
            stem=truncate(stem, 600),
            points=points,
            model_answer=model_answer or "（见评分要点）",
            rubric=rubric_text or "（无）",
            response=response_text or "（未作答）",
            retries=1,
        )
        score = max(0.0, min(points, float(grade.score)))
        # Full marks may be fractional (e.g. the preset's 77/6-point items).
        # Keep that maximum exact and bound partial-score rounding as well.
        score = points if score == points else min(points, round(score * 2) / 2)
        feedback = {
            "verdict": "得分",
            "score": score,
            "max": points,
            "rubric_hits": [hit.model_dump() for hit in grade.rubric_hits],
            "strengths": grade.strengths,
            "gaps": grade.gaps,
            "comment": grade.comment,
            "error_tag": grade.error_tag,
            "confidence": grade.confidence,
        }
        return feedback, score, GRADING_SOURCE_AI
    except LLMError as exc:
        safe_reason = public_error_message(str(exc))[:160]
        suffix = "，请手动给分。" if allow_manual else "，请稍后重试。"
        return (
            {
                "verdict": "待人工评分" if allow_manual else "评分失败",
                "score": None,
                "max": points,
                "detail": f"AI 评分失败：{safe_reason}{suffix}",
                "rubric_hits": [],
            },
            0.0,
            GRADING_SOURCE_FALLBACK,
        )


def _response_text(response: dict | None) -> str:
    if not response:
        return ""
    for key in ("text", "value", "answer", "content"):
        value = response.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    parts = [str(value) for value in response.values() if str(value).strip()]
    return "\n".join(parts).strip()


def bump_mastery(session, subject_id: str, kp_id: str, ratio: float, *, alpha: float = 0.3) -> None:  # noqa: ANN001
    """EMA mastery update for one knowledge point."""
    if not kp_id:
        return
    from ..mastery_safety import lock_learning_subject

    lock_learning_subject(session, subject_id)
    row = session.scalar(
        select(Mastery).where(Mastery.subject_id == subject_id, Mastery.kp_id == kp_id)
    )
    session.add(_mastery_sample(row, subject_id, kp_id, ratio, alpha=alpha))
    session.flush()


def _mastery_sample(row: Mastery | None, subject_id: str, kp_id: str, ratio: float, *, alpha: float = 0.3) -> Mastery:
    now = utcnow()
    sample = round(max(0.0, min(1.0, ratio)) * 100, 1)
    if row is None:
        row = Mastery(
            subject_id=subject_id,
            kp_id=kp_id,
            attempts=1,
            correct=1 if ratio >= 0.6 else 0,
            score=sample,
            trend_json=[],
            last_practiced_at=now,
        )
    else:
        row.score = round((1 - alpha) * float(row.score or 0) + alpha * sample, 1)
        row.attempts = int(row.attempts or 0) + 1
        row.correct = int(row.correct or 0) + (1 if ratio >= 0.6 else 0)
        row.last_practiced_at = now
    trend = list(row.trend_json or [])
    trend.append({"t": now.isoformat() + "Z", "s": row.score})
    row.trend_json = trend[-24:]
    return row


def _update_mastery(session, subject_id: str, questions: dict[str, Question], answers: list[Answer]) -> None:  # noqa: ANN001
    from ..mastery_safety import lock_learning_subject

    lock_learning_subject(session, subject_id)
    by_question = {answer.question_id: answer for answer in answers}
    # One read per paper under the same subject lock. Reuse new rows in memory
    # so repeated topics keep their exact sample positions before the flush.
    kp_ids = {kid for question in questions.values() for kid in question.kp_ids_json or [] if kid}
    mastery = {row.kp_id: row for row in session.scalars(select(Mastery).where(
        Mastery.subject_id == subject_id, Mastery.kp_id.in_(kp_ids),
    ))} if kp_ids else {}
    for question_id, question in questions.items():
        answer = by_question.get(question_id)
        if answer is None or answer.score is None or answer.needs_review:
            continue
        feedback = dict(answer.ai_feedback_json or {})
        if feedback.get("_mastery_legacy_preserved"):
            continue
        points = float(question.points or 0) or 1.0
        ratio = max(0.0, min(1.0, float(answer.score) / points))
        applied = dict(feedback.get("_mastery_applied") or {})
        for kp_id in dict.fromkeys(question.kp_ids_json or []):
            if not kp_id:
                continue
            prior = applied.get(kp_id)
            row = mastery.get(kp_id)
            if prior is None:
                row = _mastery_sample(row, subject_id, kp_id, ratio)
                mastery[kp_id] = row
                session.add(row)
                applied[kp_id] = {"ratio": ratio, "sample": row.attempts}
            elif float(prior["ratio"]) != ratio:
                # Correct the existing EMA sample without counting a second
                # attempt or discarding later training/review observations.
                if row is None:
                    continue
                sample = int(prior["sample"])
                old_ratio = float(prior["ratio"])
                delta = (ratio - old_ratio) * 100 * (1.0 if sample == 1 else 0.3)
                elapsed = max(0, int(row.attempts) - sample)
                row.score = round(max(0.0, min(100.0, float(row.score) + delta * 0.7 ** elapsed)), 1)
                row.correct = max(0, int(row.correct) + int(ratio >= 0.6) - int(old_ratio >= 0.6))
                trend = [dict(item) for item in (row.trend_json or [])]
                first_sample = int(row.attempts) - len(trend) + 1
                for index, item in enumerate(trend):
                    sequence = first_sample + index
                    if sequence >= sample:
                        item["s"] = round(max(0.0, min(100.0, float(item["s"]) + delta * 0.7 ** (sequence - sample))), 1)
                row.trend_json = trend
                session.add(row)
                applied[kp_id] = {"ratio": ratio, "sample": sample}
        feedback["_mastery_applied"] = applied
        answer.ai_feedback_json = feedback
        session.add(answer)


def _recompute_attempt_and_mastery(
    session,
    attempt: ExamAttempt,
    questions: dict[str, Question],
    answers: list[Answer],
    *,
    sync_reviews: bool = True,
    keep_failed_if_ungraded: bool = False,
) -> None:  # noqa: ANN001
    """Finalize scores once and keep corrections consistent with learning data."""
    from .review import sync_attempt_reviews

    recalc_totals(session, attempt, questions, answers)
    by_question = {answer.question_id: answer for answer in answers}
    all_touched = len(by_question) >= len(questions) and all(
        (answer.score is not None) or answer.needs_review for answer in by_question.values()
    )
    complete = len(by_question) >= len(questions) and all(
        answer.score is not None and not answer.needs_review for answer in by_question.values()
    )
    if keep_failed_if_ungraded and not all_touched:
        attempt.status = ATTEMPT_GRADING_FAILED
        attempt.grading_status = "failed"
    else:
        attempt.status = ATTEMPT_GRADED
        attempt.grading_status = "done" if complete else "partial"
        attempt.graded_at = utcnow()
        attempt.grading_error = ""
    session.add(attempt)
    _update_mastery(session, _subject_id(session, attempt), questions, answers)
    if sync_reviews and attempt.status == ATTEMPT_GRADED:
        sync_attempt_reviews(session, attempt, questions, answers)


def _subject_id(session, attempt: ExamAttempt) -> str:  # noqa: ANN001
    exam = session.get(Exam, attempt.exam_id)
    if exam is None:
        raise ValueError("试卷不存在")
    return exam.subject_id


def _diagnose(
    service,  # noqa: ANN001
    attempt: ExamAttempt,
    questions: dict[str, Question],
    answers: dict[str, Answer],
    kp_names: dict[str, str],
) -> dict:
    items_text: list[str] = []
    mock_items: list[dict] = []
    wrong = 0
    for index, (question_id, question) in enumerate(questions.items()):
        answer = answers.get(question_id)
        if answer is None or answer.is_correct or answer.needs_review:
            continue
        wrong += 1
        response_text = _response_text(answer.response_json)
        reference = _reference_text(question)
        kp_name = _first_kp_name(question, kp_names)
        items_text.append(
            f"[{index}] 题型：{QUESTION_TYPE_LABELS.get(question.type, question.type)}\n"
            f"题干：{truncate(question.stem, 200)}\n"
            f"知识点：{kp_name}\n"
            f"学生作答：{truncate(response_text or '（未作答）', 200)}\n"
            f"参考答案：{truncate(reference, 200)}"
        )
        mock_items.append(
            {
                "index": index,
                "type": question.type,
                "correct": False,
                "response": response_text,
                "reference": reference,
                "kp_name": kp_name,
            }
        )

    if wrong == 0:
        if any(answer.needs_review for answer in answers.values()):
            return {
                "headline": "已完成可自动评分的题目，其余题目待人工补分。",
                "overall": f"当前 {attempt.score}/{attempt.max_score} 分。",
                "per_question": [],
                "advice": ["请为待复核题目补分，完成后再查看完整诊断。"],
                "source": "rule",
            }
        return {
            "headline": "全部答对，这部分的掌握已经比较稳固。",
            "overall": f"本卷 {attempt.score}/{attempt.max_score} 分，没有失分题。",
            "per_question": [],
            "advice": ["适当提高难度或换用新颖题型，检验迁移能力。"],
            "source": "rule",
        }

    accuracy_pct = int(round(float(attempt.accuracy or 0) * 100))
    try:
        result = service.generate(
            prompt_key="diagnose",
            schema=DiagnosisReport,
            purpose="diagnose",
            max_tokens=1800,
            mock_context={
                "items": mock_items,
                "accuracy": accuracy_pct,
                "total": len(questions),
            },
            accuracy=accuracy_pct,
            total=len(questions),
            wrong=wrong,
            items="\n\n".join(items_text) or "（无错题）",
            retries=1,
        )
        return {
            "headline": result.headline,
            "overall": result.overall,
            "per_question": [item.model_dump() for item in result.per_question],
            "advice": result.advice,
            "source": service.provider.name,
        }
    except LLMError:
        advice = ["先回到资料原文重建错题涉及的概念，再做一组同类题确认。"]
        return {
            "headline": "已定位失分题，建议按知识点逐个补齐。",
            "overall": f"本卷 {attempt.score}/{attempt.max_score} 分，答错 {wrong} 题。",
            "per_question": [
                {
                    "question_index": item["index"],
                    "primary_tag": "知识缺口",
                    "reason": "该题未答对。",
                    "suggestion": f"复习「{item['kp_name']}」并做 2 道同类题。",
                }
                for item in mock_items
            ],
            "advice": advice,
            "source": "rule",
        }


def _reference_text(question: Question) -> str:
    answer = question.answer_json or {}
    qtype = question.type
    if qtype == "single":
        value = str(answer.get("value") or "")
        for option in question.options_json or []:
            if option.get("key") == value:
                return f"{value}. {option.get('text')}"
        return value
    if qtype == "multiple":
        values = answer.get("values") or []
        lookup = {opt.get("key"): opt.get("text") for opt in (question.options_json or [])}
        return "；".join(f"{value}. {lookup.get(value, '')}" for value in values)
    if qtype == "truefalse":
        return "正确" if answer.get("value") else "错误"
    if qtype == "fill":
        return "；".join(" / ".join(candidates) for candidates in (answer.get("blanks") or []))
    return str(answer.get("model_answer") or "")


def _first_kp_name(question: Question, kp_names: dict[str, str]) -> str:
    for kp_id in question.kp_ids_json or []:
        if kp_id in kp_names:
            return kp_names[kp_id]
    return "相关知识点"


def _write_error_tags(
    session,  # noqa: ANN001
    answers: dict[str, Answer],
    questions: dict[str, Question],
    diagnosis: dict,
    kp_names: dict[str, str],
) -> None:
    answer_ids = [answer.id for answer in answers.values() if answer.id]
    if answer_ids:
        session.execute(delete(ErrorTag).where(ErrorTag.answer_id.in_(answer_ids)))

    ordered = list(questions.items())
    for item in diagnosis.get("per_question") or []:
        try:
            index = int(item.get("question_index", -1))
        except (TypeError, ValueError):
            continue
        if not (0 <= index < len(ordered)):
            continue
        question_id, question = ordered[index]
        answer = answers.get(question_id)
        if answer is None or answer.is_correct is not False or answer.needs_review:
            continue
        tag = str(item.get("primary_tag") or "")
        if tag not in ERROR_TAGS:
            tag = "知识缺口"
        session.add(
            ErrorTag(
                answer_id=answer.id,
                kp_id=(question.kp_ids_json or [""])[0],
                tag=tag,
                severity=TAG_SEVERITY.get(tag, 0.5),
            )
        )


def _scoring_snapshot(answers: list[Answer]) -> str:
    """Compare diagnosis inputs across the unlocked model request."""
    import json

    return json.dumps([
        {
            "id": answer.id,
            "question_id": answer.question_id,
            "response": answer.response_json,
            "score": answer.score,
            "is_correct": answer.is_correct,
            "needs_review": answer.needs_review,
            "source": answer.grading_source,
            "graded_at": answer.graded_at.isoformat() if answer.graded_at else None,
            "mastery": (answer.ai_feedback_json or {}).get("_mastery_applied"),
            "legacy": (answer.ai_feedback_json or {}).get("_mastery_legacy_preserved"),
        }
        for answer in sorted(answers, key=lambda item: item.id)
    ], sort_keys=True, ensure_ascii=False)


class StaleGradeError(ValueError):
    """A newer manual grade exists for this answer."""


def apply_manual_grade(attempt_id: str, question_id: str, score: float, feedback: str = "",
                       expected_revision: int | None = None) -> None:
    with db_session() as session:
        from ..mastery_safety import lock_learning_subject

        subject_id = session.scalar(select(Exam.subject_id).join(
            ExamAttempt, ExamAttempt.exam_id == Exam.id,
        ).where(ExamAttempt.id == attempt_id))
        if subject_id is not None:
            lock_learning_subject(session, subject_id)
        attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            raise ValueError("作答记录不存在")
        if attempt.status not in {ATTEMPT_GRADED, ATTEMPT_GRADING_FAILED}:
            raise ValueError("请等待交卷评分完成后再手动补分")
        was_graded = attempt.status == ATTEMPT_GRADED
        was_failed = attempt.status == ATTEMPT_GRADING_FAILED
        question = session.get(Question, question_id)
        if question is None or question.exam_id != attempt.exam_id:
            raise ValueError("题目不属于该试卷")
        points = float(question.points or 0)
        # Match the DB float representation in the before/after diagnosis snapshot.
        score = float(score)
        if not math.isfinite(score) or not 0 <= score <= points:
            raise ValueError("得分必须在零分和本题满分之间")
        feedback = feedback.strip()
        if expected_revision is not None and not feedback:
            raise ValueError("请填写更正原因")
        latest = session.scalar(select(GradeRevision).where(
            GradeRevision.attempt_id == attempt_id, GradeRevision.question_id == question_id,
        ).order_by(GradeRevision.revision.desc()).limit(1))
        revision = latest.revision if latest else 0
        # Lock acquired before checking this version. A lost response can be
        # retried without replaying mastery, review scheduling or model calls.
        if latest and latest.score == score and latest.reason == feedback and (
            expected_revision is None or expected_revision in {revision, revision - 1}
        ):
            return
        if expected_revision is not None and expected_revision != revision:
            raise StaleGradeError("本题评分已有更新，请刷新报告并核对后再更正")
        # Pre-upgrade graded attempts lack their original EMA sample positions.
        # Keep their aggregate mastery unchanged rather than replaying the paper.
        # Never mark answers on ATTEMPT_GRADING_FAILED: objective answers there
        # have not yet been recorded into Mastery at all.
        if was_graded:
            for historical in session.scalars(select(Answer).where(Answer.attempt_id == attempt_id)):
                previous = dict(historical.ai_feedback_json or {})
                if historical.score is not None and not historical.needs_review and not previous.get("_mastery_applied"):
                    previous["_mastery_legacy_preserved"] = True
                    historical.ai_feedback_json = previous
                    session.add(historical)
        answer = session.scalar(
            select(Answer).where(Answer.attempt_id == attempt_id, Answer.question_id == question_id)
        )
        if answer is None:
            answer = Answer(attempt_id=attempt_id, question_id=question_id, response_json={})
            session.add(answer)
        session.add(GradeRevision(
            attempt_id=attempt_id, question_id=question_id, revision=revision + 1,
            previous_score=answer.score, previous_source=answer.grading_source or "",
            previous_pending=bool(answer.needs_review or answer.score is None),
            score=score, reason=feedback,
        ))
        payload = {
            key: value
            for key, value in (answer.ai_feedback_json or {}).items()
            if str(key).startswith("_")
        }
        payload.update({"verdict": "人工评分", "score": score, "max": points, "comment": feedback})
        answer.score = score
        answer.is_correct = score >= points * 0.6
        answer.auto_graded = False
        answer.needs_review = False
        answer.grading_source = GRADING_SOURCE_MANUAL
        answer.ai_feedback_json = payload
        answer.graded_at = utcnow()
        session.add(answer)
        session.flush()

        questions = {
            question.id: question
            for question in session.scalars(select(Question).where(Question.exam_id == attempt.exam_id).order_by(Question.ordinal))
        }
        answers = list(session.scalars(select(Answer).where(Answer.attempt_id == attempt_id)))
        _recompute_attempt_and_mastery(
            session,
            attempt,
            questions,
            answers,
            keep_failed_if_ungraded=was_failed,
        )
        if attempt.status != ATTEMPT_GRADED:
            return
        # A slow or interrupted model must not leave advice from the old grade.
        attempt.report_json = {}
        session.execute(delete(ErrorTag).where(ErrorTag.answer_id.in_([row.id for row in answers])))
        by_question = {answer.question_id: answer for answer in answers}
        kp_names = {kp.id: kp.name for kp in session.scalars(
            select(KnowledgePoint).where(KnowledgePoint.subject_id == _subject_id(session, attempt))
        )}
        scoring_snapshot = _scoring_snapshot(answers)
    # AI audit logging uses its own write session; release the score transaction
    # first so SQLite does not wait for its own still-held write lock.
    from .settings_service import ModelSettingsUnavailable

    try:
        diagnosis = _diagnose(llm_service(), attempt, questions, by_question, kp_names)
    except (LLMError, ModelSettingsUnavailable):
        # The grade has committed. The report supplies rule-based advice until
        # a later successful diagnosis, without prompting a resubmission.
        return
    with db_session() as session:
        lock_learning_subject(session, subject_id)
        attempt = session.get(ExamAttempt, attempt_id)
        if attempt is None:
            raise ValueError("作答记录不存在")
        current_answers = list(session.scalars(select(Answer).where(Answer.attempt_id == attempt_id)))
        if _scoring_snapshot(current_answers) != scoring_snapshot:
            # A newer correction owns the report. Do not let a slower model
            # response restore its obsolete diagnosis or error-tag snapshot.
            return
        attempt.report_json = diagnosis
        _write_error_tags(session, {answer.question_id: answer for answer in current_answers}, questions, diagnosis, kp_names)
        session.add(attempt)


def unused(_value: Any) -> None:  # pragma: no cover
    return None
