"""Targeted training: plan generation, item-by-item practice, wrap-up."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import delete, select, update

from ..constants import (
    ATTEMPT_GRADED,
    OBJECTIVE_TYPES,
    STAGE_EXPLAIN,
    TRAINING_ACTIVE,
    TRAINING_COMPLETED,
    TRAINING_FAILED,
    TRAINING_GENERATING,
)
from ..db import db_session
from ..job_context import stage_job
from ..models import (
    Exam,
    ExamAttempt,
    KnowledgePoint,
    Mastery,
    TrainingItem,
    TrainingSession,
    utcnow,
)
from ..schemas import TrainingCreate
from .grading import _response_text, bump_mastery, grade_objective_parts, grade_subjective_payload
from .generation_request import reserve_generation
from .learning_evidence import evidence, stem_key, unavailable_stems
from .llm import LLMError, llm_service
from .llm.contracts import TrainingPlan, TrainingSummary
from .retrieval import build_context, context_chunks, mock_chunk_payload, search_chunks
from .textutil import truncate

Progress = Callable[[int, str, str], None]


def _noop(_percent: int, _stage: str, _message: str) -> None:
    return None


# ── creation ────────────────────────────────────────────────
def create_training(payload: TrainingCreate) -> str:
    from ..mastery_safety import lock_learning_subject

    with db_session() as session:
        lock_learning_subject(session, payload.subject_id)
        request, previous = reserve_generation(session, payload, "training_plan")
        if previous:
            return previous
        source_attempt = None
        if payload.source_attempt_id:
            source_attempt = session.get(ExamAttempt, payload.source_attempt_id)
            source_exam = (
                session.get(Exam, source_attempt.exam_id)
                if source_attempt is not None
                else None
            )
            if (
                source_attempt is None
                or source_exam is None
                or source_exam.subject_id != payload.subject_id
                or source_attempt.status != ATTEMPT_GRADED
            ):
                raise ValueError("来源作答记录不存在、不属于当前学习空间或尚未完成判分")

        kp_rows = list(
            session.scalars(
                select(KnowledgePoint).where(KnowledgePoint.subject_id == payload.subject_id)
            )
        )
        kp_by_id = {kp.id: kp for kp in kp_rows}
        if any(kp_id not in kp_by_id for kp_id in payload.kp_ids):
            raise ValueError("选择的知识点不存在或不属于当前学习空间，请刷新后重试")
        if not kp_rows:
            raise ValueError("该学习空间还没有知识点，请先导入资料")

        target_ids = list(payload.kp_ids)
        reasons: list[dict] = []

        if not target_ids and source_attempt is not None:
            from ..models import Question

            exam_questions = list(
                session.scalars(
                    select(Question)
                    .where(Question.exam_id == source_attempt.exam_id)
                    .order_by(Question.ordinal)
                )
            )
            report = dict(source_attempt.report_json or {})
            for item in report.get("per_question") or []:
                try:
                    q_index = int(item.get("question_index", -1))
                except (TypeError, ValueError):
                    continue
                kp_ids = (
                    list(exam_questions[q_index].kp_ids_json or [])
                    if 0 <= q_index < len(exam_questions)
                    else []
                )
                for kp_id in kp_ids:
                    if kp_id in kp_by_id and kp_id not in target_ids:
                        target_ids.append(kp_id)
                        reasons.append(
                            {
                                "kp_id": kp_id,
                                "reason": item.get("reason", ""),
                                "tag": item.get("primary_tag", ""),
                            }
                        )

        if not target_ids:
            mastery_rows = list(
                session.scalars(
                    select(Mastery)
                    .where(Mastery.subject_id == payload.subject_id)
                    .order_by(Mastery.score.asc())
                )
            )
            target_ids = [row.kp_id for row in mastery_rows if row.kp_id in kp_by_id][:3]

        if not target_ids:
            target_ids = [kp.id for kp in sorted(kp_rows, key=lambda kp: -kp.importance)[:3]]

        if not payload.kp_ids:
            target_ids = target_ids[:3]
        mode = payload.mode
        config = {"item_count": payload.item_count, "mode": mode}
        decisions = []
        if payload.retest_answer_id:
            if (len(payload.kp_ids) != 1 or payload.adaptive or source_attempt or payload.difficulty):
                raise ValueError("复测仅支持单个知识点，难度与首次作答一致")
            kp_id = target_ids[0]
            row = evidence(session, payload.subject_id)[kp_id].report(kp_id)
            if row.baseline_id != payload.retest_answer_id or not row.due:
                raise ValueError("复测尚未到期或首次作答已变化，请刷新后重试")
            if row.session_id:
                if request:
                    request.ref_id = row.session_id
                    session.add(request)
                return row.session_id
            config.update(item_count=1, retest_answer_id=row.baseline_id)
            decisions.append({"kp_id": kp_id, "level": row.difficulty, "reason": "七天复测，保持原题难度"})
        elif payload.difficulty or payload.adaptive:
            topics = evidence(session, payload.subject_id) if payload.adaptive else {}
            for kp_id in target_ids:
                selected = payload.difficulty or 3
                level, reason = topics[kp_id].difficulty(selected) if payload.adaptive else (selected, "手动指定难度")
                decisions.append({"kp_id": kp_id, "level": level, "reason": reason})
        train = TrainingSession(
            subject_id=payload.subject_id,
            source_attempt_id=payload.source_attempt_id or "",
            mode=mode,
            target_kp_ids_json=target_ids,
            reason_json={
                "items": reasons,
                "difficulty": decisions,
                "retest": bool(payload.retest_answer_id),
                "from_attempt": payload.source_attempt_id or "",
                "kp_names": [kp_by_id[kp_id].name for kp_id in target_ids if kp_id in kp_by_id],
            },
            status=TRAINING_GENERATING,
            config_json=config,
            progress_json={"index": 0, "total": 0, "answered": 0, "correct": 0},
        )
        session.add(train)
        session.flush()
        stage_job(session, "training_plan", train.id)
        if request:
            request.ref_id = train.id
            session.add(request)
        return train.id


def _question_kp_ids(session, exam_id: str, index: int) -> list[str]:  # noqa: ANN001
    from ..models import Question

    questions = list(
        session.scalars(
            select(Question).where(Question.exam_id == exam_id).order_by(Question.ordinal)
        )
    )
    if 0 <= index < len(questions):
        return list(questions[index].kp_ids_json or [])
    return []


# ── plan generation ─────────────────────────────────────────
def run_plan(session_id: str, progress: Progress | None = None) -> None:
    report = progress or _noop
    try:
        _run_plan(session_id, report)
    except Exception as exc:
        with db_session() as session:
            row = session.get(TrainingSession, session_id)
            if row is not None:
                row.status = TRAINING_FAILED
                row.error = (str(exc) or exc.__class__.__name__)[:800]
                session.add(row)
        raise


def _run_plan(session_id: str, report: Progress) -> None:
    report(6, "准备", "正在读取薄弱点信息…")
    with db_session() as session:
        train = session.get(TrainingSession, session_id)
        if train is None:
            raise ValueError("训练会话不存在")
        if train.status in {TRAINING_ACTIVE, TRAINING_COMPLETED}:
            return
        config = dict(train.config_json or {})
        target_ids = list(train.target_kp_ids_json or [])
        reason = dict(train.reason_json or {})
        subject_id = train.subject_id
        mode = train.mode
        item_count = int(config.get("item_count") or 4)
        retest = bool(config.get("retest_answer_id"))
        levels = {entry["kp_id"]: entry["level"] for entry in reason.get("difficulty", [])}
        blocked = set(unavailable_stems(session, subject_id)) if retest else set()
        kp_rows = {
            kp.id: kp
            for kp in session.scalars(
                select(KnowledgePoint).where(KnowledgePoint.id.in_(target_ids))
            )
        }
        mastery = {
            row.kp_id: row
            for row in session.scalars(
                select(Mastery).where(Mastery.subject_id == subject_id, Mastery.kp_id.in_(target_ids))
            )
        }

    if not kp_rows or (levels and set(kp_rows) != set(levels)):
        raise ValueError("目标知识点已不存在")

    report(18, "检索", "正在检索相关原文…")
    query = " ".join(
        f"{kp.name} {kp.summary}" for kp in kp_rows.values()
    )
    chunks = search_chunks(subject_id, query, top_k=8, kp_ids=list(kp_rows), strict_kp=True)
    chunks = context_chunks(chunks, budget=7000)
    if not chunks:
        raise ValueError("没有检索到相关资料，请先导入并成功解析资料")

    targets_payload = []
    reasons_by_kp = {
        item.get("kp_id"): item for item in (reason.get("items") or []) if item.get("kp_id")
    }
    for kp_id in target_ids:
        if kp_id not in kp_rows:
            continue
        kp = kp_rows[kp_id]
        row = mastery.get(kp_id)
        targets_payload.append(
            {
                "kp_id": kp_id,
                "kp_name": kp.name,
                "difficulty": levels.get(kp_id),
                "summary": kp.summary,
                "importance": kp.importance,
                "mastery": float(row.score) if row else None,
                "reason": (reasons_by_kp.get(kp_id) or {}).get("reason", ""),
                "tag": (reasons_by_kp.get(kp_id) or {}).get("tag", ""),
            }
        )

    targets_text = "\n".join(
        f"- {item['kp_name']}（掌握度 {item['mastery'] if item['mastery'] is not None else '未测'}）"
        + (f"：{item['reason']}" if item.get("reason") else "")
        + (f"，练习难度必须为 {item['difficulty']} 级" if item.get("difficulty") else "")
        + f"\n  资料要点：{truncate(item.get('summary') or '', 80)}"
        for item in targets_payload
    )

    report(34, "生成", "AI 正在设计专项训练内容…")
    service = llm_service()
    plan = service.generate(
        prompt_key="retest" if retest else "training_plan",
        schema=TrainingPlan,
        purpose="training_plan",
        max_tokens=4096,
        mock_context={
            "targets": targets_payload,
            "chunks": mock_chunk_payload(chunks),
            "mode": mode,
            "item_count": item_count,
            "seed": session_id,
            "retest": retest,
            "blocked": sorted(blocked),
        },
        targets=targets_text,
        mode=mode,
        context=build_context(chunks, budget=7000),
        item_count=item_count,
        retries=1,
    )

    items = [item for item in plan.items if item.stage != "summary"]
    if not items:
        raise LLMError("AI 没有返回可用的训练内容")
    if retest and (len(items) != 1 or items[0].stage == STAGE_EXPLAIN or items[0].content is not None
                   or items[0].type not in OBJECTIVE_TYPES):
        raise LLMError("复测需要一道不带提示的新题，请重试生成")
    if levels and not retest and items[0].stage != STAGE_EXPLAIN:
        raise LLMError("本轮训练需要先讲解再练习，请重试生成")
    if len(items) > item_count + 1:
        items = items[: item_count + 1]
    if not any(item.stage != STAGE_EXPLAIN for item in items):
        raise LLMError("AI 返回的训练内容只有讲解，没有练习题，请重试生成")

    report(78, "整理", "正在整理训练单元…")
    with db_session() as session:
        from ..mastery_safety import lock_learning_subject

        lock_learning_subject(session, subject_id)
        train = session.get(TrainingSession, session_id)
        if train is None or train.status in {TRAINING_ACTIVE, TRAINING_COMPLETED}:
            return
        if retest:
            # A second worker may have published a matching question during the model call.
            key = stem_key(items[0].stem)
            if not key or key in blocked or key in unavailable_stems(session, subject_id):
                raise LLMError("复测题干与已有题目重复或无效，请重试或补充更多资料")
            current = evidence(session, subject_id).get(target_ids[0])
            if not current or not current.baseline or current.baseline.id != config["retest_answer_id"]:
                raise LLMError("首次作答已变化，请返回专项训练重新选择复测")
        session.execute(delete(TrainingItem).where(TrainingItem.session_id == session_id))
        name_to_id = {kp.name: kp.id for kp in kp_rows.values()}
        persisted = 0
        for ordinal, spec in enumerate(items, start=1):
            if levels and spec.stage != STAGE_EXPLAIN and (
                "difficulty" not in spec.model_fields_set or spec.kp_name not in name_to_id
                or spec.difficulty != levels.get(name_to_id[spec.kp_name])
            ):
                raise LLMError("练习的知识点或难度与要求不符，请重试生成")
            kp_id = name_to_id.get(spec.kp_name) or next(iter(kp_rows))
            payload = {
                "stem": spec.stem,
                "options": [option.model_dump() for option in spec.options],
                "answer": spec.answer,
                "explanation": spec.explanation,
                "rubric": [point.model_dump() for point in spec.rubric],
                "difficulty": spec.difficulty,
                "points": 5.0,
                "kp_name": spec.kp_name
                or (kp_rows[kp_id].name if kp_id in kp_rows else ""),
                "content": spec.content.model_dump() if spec.content else None,
            }
            session.add(
                TrainingItem(
                    session_id=session_id,
                    ordinal=ordinal,
                    stage=spec.stage,
                    type=spec.type,
                    kp_id=kp_id,
                    payload_json=payload,
                )
            )
            persisted += 1

        train = session.get(TrainingSession, session_id)
        assert train is not None
        train.status = TRAINING_ACTIVE
        train.error = ""
        train.progress_json = {
            "index": 0,
            "total": persisted,
            "answered": 0,
            "correct": 0,
            "focus": "七天复测" if retest else plan.focus,
        }
        session.add(train)

    report(100, "完成", f"专项训练已就绪：{persisted} 个环节")


# ── answering ───────────────────────────────────────────────
def answer_item(session_id: str, item_id: str, response: dict) -> dict:
    from ..mastery_safety import lock_learning_subject

    # The LLM may wait on a network request and writes its own audit log. Keep
    # that work outside the transaction that records an answer or mastery.
    with db_session() as session:
        train = session.get(TrainingSession, session_id)
        if train is None:
            raise ValueError("训练会话不存在")
        item = session.get(TrainingItem, item_id)
        if item is None or item.session_id != session_id:
            raise ValueError("训练单元不存在")
        already_answered = item.answered
        previous_status = train.status
        subject_id = train.subject_id
        payload = dict(item.payload_json or {})
        stage = item.stage
        item_type = item.type
        kp_id = item.kp_id
        retest = bool((train.config_json or {}).get("retest_answer_id"))

    if already_answered:
        if previous_status == TRAINING_COMPLETED:
            _summarise(session_id)
        return {"already_answered": True, "status": previous_status}
    if previous_status != TRAINING_ACTIVE:
        raise ValueError("训练尚未就绪，请刷新后重试")

    if retest:
        from .grading import _has_response

        if not _has_response(response):
            raise ValueError("请先作答再提交复测")

    answer_json = payload.get("answer") or {}
    points = float(payload.get("points") or 5.0)
    if stage == STAGE_EXPLAIN:
        is_correct, score, feedback = None, None, {"verdict": "已阅读"}
    elif item_type in OBJECTIVE_TYPES:
        is_correct, score, feedback = grade_objective_parts(
            qtype=item_type, points=points, answer=answer_json, response=response or {},
        )
    else:
        from .grading import _has_response

        if not _has_response(response):
            is_correct, score, feedback = (
                False,
                0.0,
                {"verdict": "未作答", "detail": "该题未作答，计 0 分。", "source": "auto"},
            )
        else:
            feedback, score, source = grade_subjective_payload(
                stem=str(payload.get("stem") or ""), points=points,
                answer_json=answer_json, rubric_json=payload.get("rubric") or [],
                response=_response_text(response), service=llm_service(), allow_manual=False,
            )
            if source == "fallback":
                raise LLMError(str(feedback.get("detail") or "AI 评分失败，请稍后重试"))
            is_correct = score >= points * 0.6
            feedback = {**feedback, "source": source}

    stored_feedback = feedback if stage == STAGE_EXPLAIN else {
        **feedback,
        "answer": answer_json,
        "explanation": payload.get("explanation", ""),
    }
    with db_session() as session:
        lock_learning_subject(session, subject_id)
        # Serialize final writes for a session, including different items that
        # update the same progress counters. This also works on SQLite, where
        # SELECT FOR UPDATE does not lock rows.
        locked = session.execute(update(TrainingSession).where(TrainingSession.id == session_id)
                                 .values(updated_at=TrainingSession.updated_at))
        if locked.rowcount != 1:
            raise ValueError("训练会话不存在")
        train = session.get(TrainingSession, session_id)
        item = session.get(TrainingItem, item_id)
        if item is None or item.session_id != session_id:
            raise ValueError("训练单元不存在")
        if item.answered:
            result = {"already_answered": True, "status": train.status}
        else:
            if train.status != TRAINING_ACTIVE:
                raise ValueError("训练状态已变化，请刷新后重试")
            claimed = session.execute(update(TrainingItem).where(
                TrainingItem.id == item_id, TrainingItem.session_id == session_id,
                TrainingItem.answered.is_(False),
            ).values(answered=True, answered_at=utcnow(), correct=is_correct, score=score,
                     response_json=response or {}, feedback_json=stored_feedback))
            if claimed.rowcount != 1:
                raise ValueError("该训练题已提交，请刷新后重试")
            if kp_id and stage != STAGE_EXPLAIN:
                ratio = float(score) / max(points, 1e-6)
                bump_mastery(session, train.subject_id, kp_id, ratio)
            _refresh_progress(session, train)
            session.flush()
            result = {
                "already_answered": False,
                "status": train.status,
                "correct": is_correct,
                "score": score,
            }
    if result["status"] == TRAINING_COMPLETED:
        _summarise(session_id)
    return result


def _refresh_progress(session, train: TrainingSession) -> None:  # noqa: ANN001
    items = list(
        session.scalars(
            select(TrainingItem)
            .where(TrainingItem.session_id == train.id)
            .order_by(TrainingItem.ordinal)
        )
    )
    answered = [item for item in items if item.answered]
    quiz_items = [item for item in items if item.stage != STAGE_EXPLAIN]
    correct = sum(1 for item in quiz_items if item.correct)
    progress = dict(train.progress_json or {})
    progress.update(
        {
            "total": len(items),
            "answered": len(answered),
            "correct": correct,
            "quiz_total": len(quiz_items),
            "index": len(answered),
        }
    )
    if quiz_items and len(answered) >= len(items):
        train.status = TRAINING_COMPLETED
        if (train.config_json or {}).get("retest_answer_id"):
            # One question cannot support a general mastery verdict or justify another model call.
            full = (quiz_items[0].score or 0) + 1e-6 >= 5
            train.summary_json = {
                "verdict": "新题满分" if full else "新题有失分", "total": 1,
                "correct": int(full), "accuracy": float(full), "source": "rule",
                "next_steps": ["回到专项训练查看同难度对比。单题表现仅供参考。"],
            }
    train.progress_json = progress
    session.add(train)


def _summarise(session_id: str) -> None:
    """Finish a committed session; replays can recover a missing/failed summary."""
    with db_session() as session:
        train = session.get(TrainingSession, session_id)
        if train is None or train.status != TRAINING_COMPLETED:
            return
        previous = dict(train.summary_json or {})
        if previous.get("verdict") and not previous.get("retryable"):
            return
        progress = dict(train.progress_json or {})
        items = list(session.scalars(select(TrainingItem).where(
            TrainingItem.session_id == session_id,
        ).order_by(TrainingItem.ordinal)))
        kp_names = {kp.id: kp.name for kp in session.scalars(select(KnowledgePoint).where(
            KnowledgePoint.subject_id == train.subject_id,
        ))}
    quiz_total = int(progress.get("quiz_total") or 0)
    correct = int(progress.get("correct") or 0)
    accuracy = round(correct / quiz_total, 4) if quiz_total else 0.0
    detail_lines = [
        f"[{item.ordinal}] {kp_names.get(item.kp_id, '')} · {item.stage} · "
        + ("正确" if item.correct else "错误" if item.correct is False else "已阅读")
        for item in items
    ]
    service = llm_service()
    try:
        summary = service.generate(
            prompt_key="training_summary",
            schema=TrainingSummary,
            purpose="training_summary",
            max_tokens=900,
            mock_context={
                "total": quiz_total,
                "correct": correct,
                "kp_names": [kp_names.get(item.kp_id, "") for item in items if item.kp_id],
            },
            kp_names="、".join(
                dict.fromkeys(kp_names.get(item.kp_id, "") for item in items if item.kp_id)
            )
            or "专项训练",
            total=quiz_total,
            correct=correct,
            accuracy=int(round(accuracy * 100)),
            items="\n".join(detail_lines) or "（无）",
            retries=1,
        )
        summary_payload = {
            "verdict": summary.verdict,
            "mastered": summary.mastered,
            "next_steps": summary.next_steps,
            "encouragement": summary.encouragement,
            "accuracy": accuracy,
            "correct": correct,
            "total": quiz_total,
            "source": "ai",
        }
    except LLMError:
        summary_payload = {
            "verdict": "达标" if accuracy >= 0.8 else ("接近达标" if accuracy >= 0.5 else "仍需巩固"),
            "mastered": [],
            "next_steps": ["再完成一轮同类训练，或回到薄弱点页面重新测一次。"],
            "encouragement": "继续把漏洞补完。",
            "accuracy": accuracy,
            "correct": correct,
            "total": quiz_total,
            "source": "rule",
            "retryable": True,
        }
    with db_session() as session:
        session.execute(update(TrainingSession).where(TrainingSession.id == session_id)
                        .values(updated_at=TrainingSession.updated_at))
        train = session.get(TrainingSession, session_id)
        if train is None or train.status != TRAINING_COMPLETED:
            return
        current = dict(train.summary_json or {})
        if current.get("verdict") and not current.get("retryable"):
            return
        train.summary_json = summary_payload
        train.updated_at = utcnow()
        session.add(train)
