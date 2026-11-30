"""Targeted training: plan generation, item-by-item practice, wrap-up."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import select

from ..constants import (
    OBJECTIVE_TYPES,
    STAGE_EXPLAIN,
    TRAINING_ACTIVE,
    TRAINING_COMPLETED,
    TRAINING_FAILED,
    TRAINING_GENERATING,
)
from ..db import db_session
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
from .grading import bump_mastery, grade_objective_parts, grade_subjective_payload
from .llm import LLMError, llm_service
from .llm.contracts import TrainingPlan, TrainingSummary
from .retrieval import build_context, mock_chunk_payload, search_chunks
from .textutil import truncate

Progress = Callable[[int, str, str], None]


def _noop(_percent: int, _stage: str, _message: str) -> None:
    return None


# ── creation ────────────────────────────────────────────────
def create_training(payload: TrainingCreate) -> str:
    with db_session() as session:
        kp_rows = list(
            session.scalars(
                select(KnowledgePoint).where(KnowledgePoint.subject_id == payload.subject_id)
            )
        )
        kp_by_id = {kp.id: kp for kp in kp_rows}
        if not kp_rows:
            raise ValueError("该学习空间还没有知识点，请先导入资料")

        target_ids = [kp_id for kp_id in payload.kp_ids if kp_id in kp_by_id][:4]
        reasons: list[dict] = []

        if not target_ids and payload.source_attempt_id:
            attempt = session.get(ExamAttempt, payload.source_attempt_id)
            if attempt is not None:
                exam = session.get(Exam, attempt.exam_id)
                report = dict(attempt.report_json or {})
                for item in report.get("per_question") or []:
                    kp_ids = _question_kp_ids(session, attempt.exam_id, int(item.get("question_index", -1)))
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
                _ = exam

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

        target_ids = target_ids[:3]
        mode = payload.mode
        train = TrainingSession(
            subject_id=payload.subject_id,
            source_attempt_id=payload.source_attempt_id or "",
            mode=mode,
            target_kp_ids_json=target_ids,
            reason_json={
                "items": reasons,
                "from_attempt": payload.source_attempt_id or "",
                "kp_names": [kp_by_id[kp_id].name for kp_id in target_ids if kp_id in kp_by_id],
            },
            status=TRAINING_GENERATING,
            config_json={"item_count": payload.item_count, "mode": mode},
            progress_json={"index": 0, "total": 0, "answered": 0, "correct": 0},
        )
        session.add(train)
        session.flush()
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
        config = dict(train.config_json or {})
        target_ids = list(train.target_kp_ids_json or [])
        reason = dict(train.reason_json or {})
        subject_id = train.subject_id
        mode = train.mode
        item_count = int(config.get("item_count") or 4)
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

    if not kp_rows:
        raise ValueError("目标知识点已不存在")

    report(18, "检索", "正在检索相关原文…")
    query = " ".join(
        f"{kp.name} {kp.summary}" for kp in kp_rows.values()
    )
    chunks = search_chunks(subject_id, query, top_k=8, kp_ids=list(kp_rows))
    if not chunks:
        raise ValueError("没有检索到相关资料，请先导入并成功解析资料")

    targets_payload = []
    reasons_by_kp = {
        item.get("kp_id"): item for item in (reason.get("items") or []) if item.get("kp_id")
    }
    for kp_id, kp in kp_rows.items():
        row = mastery.get(kp_id)
        targets_payload.append(
            {
                "kp_id": kp_id,
                "kp_name": kp.name,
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
        + f"\n  资料要点：{truncate(item.get('summary') or '', 80)}"
        for item in targets_payload
    )

    report(34, "生成", "AI 正在设计专项训练内容…")
    service = llm_service()
    plan = service.generate(
        prompt_key="training_plan",
        schema=TrainingPlan,
        purpose="training_plan",
        temperature=0.6,
        max_tokens=4096,
        mock_context={
            "targets": targets_payload,
            "chunks": mock_chunk_payload(chunks),
            "mode": mode,
            "item_count": item_count,
            "seed": session_id,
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
    if len(items) > item_count + 1:
        items = items[: item_count + 1]

    report(78, "整理", "正在整理训练单元…")
    with db_session() as session:
        session.query(TrainingItem).filter(TrainingItem.session_id == session_id).delete()
        name_to_id = {kp.name: kp.id for kp in kp_rows.values()}
        persisted = 0
        for ordinal, spec in enumerate(items, start=1):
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
            "focus": plan.focus,
        }
        session.add(train)

    report(100, "完成", f"专项训练已就绪：{persisted} 个环节")


# ── answering ───────────────────────────────────────────────
def answer_item(session_id: str, item_id: str, response: dict) -> dict:
    with db_session() as session:
        train = session.get(TrainingSession, session_id)
        if train is None:
            raise ValueError("训练会话不存在")
        item = session.get(TrainingItem, item_id)
        if item is None or item.session_id != session_id:
            raise ValueError("训练单元不存在")
        if item.answered:
            return {"already_answered": True, "status": train.status}

        payload = dict(item.payload_json or {})
        stage = item.stage

        if stage == STAGE_EXPLAIN:
            item.answered = True
            item.correct = None
            item.score = None
            item.response_json = response or {}
            item.feedback_json = {"verdict": "已阅读"}
            session.add(item)
            _refresh_progress(session, train)
            return {"already_answered": False, "status": train.status, "correct": None}

        answer_json = payload.get("answer") or {}
        points = float(payload.get("points") or 5.0)
        if item.type in OBJECTIVE_TYPES:
            is_correct, score, feedback = grade_objective_parts(
                qtype=item.type,
                points=points,
                answer=answer_json,
                response=response or {},
            )
        else:
            feedback, score, source = grade_subjective_payload(
                stem=str(payload.get("stem") or ""),
                points=points,
                answer_json=answer_json,
                rubric_json=payload.get("rubric") or [],
                response=str((response or {}).get("text") or ""),
                service=llm_service(),
            )
            is_correct = source != "fallback" and score >= 3.0
            feedback = {**feedback, "source": source}

        item.answered = True
        item.correct = bool(is_correct)
        item.score = float(score)
        item.response_json = response or {}
        item.feedback_json = {
            **feedback,
            "answer": answer_json,
            "explanation": payload.get("explanation", ""),
        }
        session.add(item)

        if item.kp_id:
            ratio = float(score) / max(points, 1e-6)
            bump_mastery(session, train.subject_id, item.kp_id, ratio)

        _refresh_progress(session, train)
        session.flush()
        if train.status == TRAINING_COMPLETED:
            _summarise(session, train)
        return {
            "already_answered": False,
            "status": train.status,
            "correct": bool(is_correct),
            "score": float(score),
        }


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
    train.progress_json = progress
    session.add(train)


def _summarise(session, train: TrainingSession) -> None:  # noqa: ANN001
    progress = dict(train.progress_json or {})
    quiz_total = int(progress.get("quiz_total") or 0)
    correct = int(progress.get("correct") or 0)
    accuracy = round(correct / quiz_total, 4) if quiz_total else 0.0
    items = list(
        session.scalars(
            select(TrainingItem)
            .where(TrainingItem.session_id == train.id)
            .order_by(TrainingItem.ordinal)
        )
    )
    kp_names = {kp.id: kp.name for kp in session.scalars(select(KnowledgePoint))}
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
            temperature=0.3,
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
        train.summary_json = {
            "verdict": summary.verdict,
            "mastered": summary.mastered,
            "next_steps": summary.next_steps,
            "encouragement": summary.encouragement,
            "accuracy": accuracy,
            "correct": correct,
            "total": quiz_total,
        }
    except LLMError:
        train.summary_json = {
            "verdict": "达标" if accuracy >= 0.8 else ("接近达标" if accuracy >= 0.5 else "仍需巩固"),
            "mastered": [],
            "next_steps": ["再完成一轮同类训练，或回到薄弱点页面重新测一次。"],
            "encouragement": "继续把漏洞补完。",
            "accuracy": accuracy,
            "correct": correct,
            "total": quiz_total,
        }
    train.status = TRAINING_COMPLETED
    train.updated_at = utcnow()
    session.add(train)
