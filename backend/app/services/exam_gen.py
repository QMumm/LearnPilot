"""Exam generation: retrieval → LLM → validation → persistence."""

from __future__ import annotations

from collections.abc import Callable
import re
from typing import Any

from sqlalchemy import delete, select

from ..config import get_settings
from ..constants import EXAM_FAILED, EXAM_GENERATING, EXAM_READY, SUBJECTIVE_TYPES
from ..db import db_session
from ..models import Exam, KnowledgePoint, Question, Subject, utcnow
from ..schemas import ExamCreate, QuestionSpec
from .llm import LLMError, llm_service
from .llm.contracts import GeneratedExam, GeneratedQuestion
from .retrieval import build_context, mock_chunk_payload, search_chunks
from .settings_service import load_runtime_llm
from .textutil import stable_seed, truncate

Progress = Callable[[int, str, str], None]

_OPTION_KEYS = ["A", "B", "C", "D", "E", "F"]


def _noop(_percent: int, _stage: str, _message: str) -> None:
    return None


# ── creation ────────────────────────────────────────────────
def create_exam(payload: ExamCreate) -> str:
    """Persist the exam shell and return its id (caller enqueues the job)."""
    settings = get_settings()
    specs = [spec for spec in payload.specs if spec.count > 0]
    total = sum(spec.count for spec in specs)
    if total <= 0:
        raise ValueError("至少需要生成一道题")
    total = min(total, settings.max_questions_per_exam)

    with db_session() as session:
        subject = session.get(Subject, payload.subject_id)
        if subject is None:
            raise ValueError("学习空间不存在")
        title = (payload.title or "").strip() or f"{subject.name} · AI 自测卷"
        exam = Exam(
            subject_id=payload.subject_id,
            title=truncate(title, 120),
            status=EXAM_GENERATING,
            time_limit_sec=max(0, payload.time_limit_min) * 60,
            config_json={
                "specs": [spec.model_dump() for spec in specs],
                "material_ids": payload.material_ids,
                "kp_ids": payload.kp_ids,
                "difficulty": payload.difficulty,
                "instructions": payload.instructions,
                "requested_total": total,
            },
        )
        session.add(exam)
        session.flush()
        return exam.id


# ── generation ──────────────────────────────────────────────
def run_generation(exam_id: str, progress: Progress | None = None) -> None:
    report = progress or _noop
    settings = get_settings()

    try:
        _generate(exam_id, report, settings)
    except Exception as exc:
        with db_session() as session:
            exam = session.get(Exam, exam_id)
            if exam is not None:
                exam.status = EXAM_FAILED
                exam.error = (str(exc) or exc.__class__.__name__)[:800]
                session.add(exam)
        raise


def _generate(exam_id: str, report: Progress, settings) -> None:  # noqa: ANN001
    report(4, "准备", "正在读取试卷配置…")
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise ValueError("试卷不存在")
        config = dict(exam.config_json or {})
        subject_id = exam.subject_id
        exam.status = EXAM_GENERATING
        exam.error = ""
        session.add(exam)
        kp_rows = list(
            session.scalars(select(KnowledgePoint).where(KnowledgePoint.subject_id == subject_id))
        )
        material_ids = list(config.get("material_ids") or [])

    kp_by_name = {kp.name: kp for kp in kp_rows}
    kp_by_id = {kp.id: kp for kp in kp_rows}

    target_kp_ids = [kid for kid in (config.get("kp_ids") or []) if kid in kp_by_id]
    if not target_kp_ids and material_ids:
        target_kp_ids = _kp_ids_for_materials(material_ids, kp_by_id)
    if not target_kp_ids:
        target_kp_ids = list(kp_by_id)[:20]

    kp_names = [kp_by_id[kid].name for kid in target_kp_ids if kid in kp_by_id]
    if not kp_names:
        raise ValueError("该学习空间还没有知识点，请先导入资料并等待解析完成")

    specs = [QuestionSpec(**spec) for spec in (config.get("specs") or [])]
    requested = sum(spec.count for spec in specs)

    report(14, "检索", "正在从资料中检索与考点相关的原文…")
    query = " ".join(kp_names) + " " + " ".join(
        kp_by_id[kid].summary for kid in target_kp_ids[:8] if kid in kp_by_id
    )
    chunks = search_chunks(
        subject_id,
        query,
        top_k=max(8, min(20, settings.retrieval_top_k + requested // 2)),
        kp_ids=target_kp_ids,
    )
    if not chunks:
        raise ValueError("没有检索到可用的资料片段，请检查资料是否解析完成")
    context = build_context(chunks)
    mock_chunks = mock_chunk_payload(chunks)

    service = llm_service()
    collected: list[dict[str, Any]] = []
    batch_total = max(1, len(specs))

    for batch_index, spec in enumerate(specs):
        if spec.count <= 0:
            continue
        base = 18 + int(60 * batch_index / batch_total)
        report(base, "命题", f"正在生成{_type_label(spec.type)}（{spec.count} 题）…")
        questions = _generate_batch(
            service=service,
            spec=spec,
            kp_names=kp_names,
            kp_by_name=kp_by_name,
            fallback_kp_ids=target_kp_ids,
            context=context,
            mock_chunks=mock_chunks,
            difficulty=config.get("difficulty", "balanced"),
            instructions=config.get("instructions", ""),
            seed=stable_seed(exam_id, spec.type),
            source_chunk_ids=[chunk.chunk_id for chunk in chunks[:6]],
        )
        collected.extend(questions)
        report(base + 8, "命题", f"{_type_label(spec.type)}完成，已生成 {len(questions)} 题")

    if not collected:
        raise LLMError("模型没有产出可用的题目，请重试或调整题型配置")

    collected = collected[: settings.max_questions_per_exam]
    report(88, "整理", "正在校验题面并写入试卷…")

    with db_session() as session:
        session.execute(delete(Question).where(Question.exam_id == exam_id))
        total_points = 0.0
        for ordinal, item in enumerate(collected, start=1):
            question = Question(
                exam_id=exam_id,
                ordinal=ordinal,
                type=item["type"],
                stem=item["stem"],
                options_json=item["options"],
                answer_json=item["answer"],
                explanation=item["explanation"],
                rubric_json=item["rubric"],
                difficulty=item["difficulty"],
                points=item["points"],
                kp_ids_json=item["kp_ids"],
                source_chunk_ids_json=item["source_chunk_ids"],
            )
            session.add(question)
            total_points += item["points"]
        exam = session.get(Exam, exam_id)
        assert exam is not None
        exam.question_count = len(collected)
        exam.total_points = round(total_points, 1)
        exam.status = EXAM_READY
        exam.error = ""
        session.add(exam)

    report(100, "完成", f"试卷已生成：{len(collected)} 题，共 {round(total_points, 1)} 分")


def _generate_batch(
    *,
    service,  # noqa: ANN001
    spec: QuestionSpec,
    kp_names: list[str],
    kp_by_name: dict[str, KnowledgePoint],
    fallback_kp_ids: list[str],
    context: str,
    mock_chunks: list[dict],
    difficulty: str,
    instructions: str,
    seed: int,
    source_chunk_ids: list[str],
) -> list[dict]:
    specs_text = f"- {spec.type}（{_type_label(spec.type)}）：{spec.count} 题，每题 {spec.points} 分"
    kp_text = "、".join(kp_names[:24])
    context_note = {
        "easy": "整体偏基础，识记与理解为主（难度 1–2）。",
        "balanced": "由易到难分布，理解与应用为主（难度 2–4）。",
        "hard": "整体偏难，分析与综合为主（难度 3–5）。",
    }.get(difficulty, "由易到难分布。")

    mock_context = {
        "specs": [
            {
                "type": spec.type,
                "count": spec.count,
                "points": spec.points,
                "difficulty": spec.difficulty or 3,
            }
        ],
        "chunks": mock_chunks,
        "kp_names": kp_names,
        "difficulty": difficulty,
        "seed": seed,
    }

    try:
        result = service.generate(
            prompt_key="generate_exam",
            schema=GeneratedExam,
            purpose=f"generate_exam:{spec.type}",
            temperature=0.7,
            max_tokens=4096,
            mock_context=mock_context,
            kp_names=kp_text,
            specs=specs_text,
            difficulty=context_note,
            instructions=instructions or "无",
            context=context,
            retries=1,
        )
    except LLMError:
        if service.offline:
            raise
        return []

    normalized: list[dict] = []
    kp_lookup = {name: kp.id for name, kp in kp_by_name.items()}
    for question in result.questions:
        item = _normalise_question(
            question,
            points=spec.points,
            difficulty=spec.difficulty or question.difficulty,
            kp_lookup=kp_lookup,
            fallback_kp_ids=fallback_kp_ids,
            expected_type=spec.type,
            chunk_ids=source_chunk_ids,
        )
        if item is not None:
            normalized.append(item)
        if len(normalized) >= spec.count:
            break

    if not normalized:
        raise LLMError(f"{_type_label(spec.type)}未能生成合格题目")
    return normalized[: spec.count]


def _normalise_question(
    question: GeneratedQuestion,
    *,
    points: float,
    difficulty: int,
    kp_lookup: dict[str, str],
    fallback_kp_ids: list[str],
    expected_type: str,
    chunk_ids: list[str],
) -> dict[str, Any] | None:
    qtype = question.type if question.type == expected_type else expected_type
    stem = (question.stem or "").strip()
    if len(stem) < 6:
        return None

    options: list[dict] = []
    answer = dict(question.answer or {})

    if qtype in {"single", "multiple"}:
        raw_options = [opt for opt in question.options if (opt.text or "").strip()]
        if len(raw_options) < 2:
            return None
        raw_options = raw_options[:5]
        for index, opt in enumerate(raw_options):
            options.append({"key": _OPTION_KEYS[index], "text": truncate(opt.text.strip(), 200)})
        keys = [opt["key"] for opt in options]

        original_keys = {opt.key.strip().upper(): index for index, opt in enumerate(raw_options)}
        if qtype == "single":
            value = str(answer.get("value") or "").strip().upper()
            target_index = original_keys.get(value)
            if target_index is None or target_index >= len(keys):
                return None
            answer = {"value": keys[target_index]}
        else:
            raw_values = answer.get("values") or answer.get("value") or []
            if isinstance(raw_values, str):
                raw_values = [raw_values]
            mapped = []
            for value in raw_values:
                index = original_keys.get(str(value).strip().upper())
                if index is not None and index < len(keys) and keys[index] not in mapped:
                    mapped.append(keys[index])
            if len(mapped) < 2 or len(mapped) == len(keys):
                return None
            answer = {"values": sorted(mapped)}

    elif qtype == "truefalse":
        value = answer.get("value", answer.get("answer"))
        if isinstance(value, str):
            lowered = value.strip().lower()
            value = lowered in {"true", "t", "正确", "对", "是", "1"}
        if not isinstance(value, bool):
            return None
        options = [{"key": "T", "text": "正确"}, {"key": "F", "text": "错误"}]
        answer = {"value": value}

    elif qtype == "fill":
        blanks_raw = answer.get("blanks") or answer.get("values") or []
        if isinstance(blanks_raw, str):
            blanks_raw = [[blanks_raw]]
        blanks: list[list[str]] = []
        for blank in blanks_raw:
            if isinstance(blank, str):
                candidates = [blank]
            else:
                candidates = [str(item) for item in (blank or []) if str(item).strip()]
            candidates = [candidate.strip() for candidate in candidates if candidate.strip()]
            if not candidates:
                return None
            blanks.append(candidates[:4])
        # Use the same visible underscore groups as the answer editor. A hint
        # such as “1 空” does not create an actual place for the learner to fill.
        if not blanks or len(re.findall(r"[＿_]{2,}", truncate(stem, 1200))) != len(blanks):
            return None
        answer = {"blanks": blanks}
        options = []

    else:  # short / calc
        model_answer = str(answer.get("model_answer") or answer.get("value") or "").strip()
        key_points_raw = answer.get("key_points") or []
        key_points = [
            truncate(str(point), 80) for point in key_points_raw if str(point).strip()
        ][:5]
        if not model_answer and not key_points:
            return None
        if not key_points:
            key_points = [truncate(model_answer, 40)]
        answer = {"model_answer": model_answer or "；".join(key_points), "key_points": key_points}
        options = []

    rubric = [
        {
            "point": truncate(str(item.point), 80),
            "weight": max(0.05, float(item.weight or 1.0)),
            "keywords": [str(keyword) for keyword in (item.keywords or [])][:5],
        }
        for item in question.rubric
        if str(item.point).strip()
    ]
    if qtype in SUBJECTIVE_TYPES and not rubric:
        key_points = answer["key_points"]
        rubric = [
            {"point": point, "weight": round(1.0 / len(key_points), 2), "keywords": []}
            for point in key_points
        ]
    if rubric:
        total_weight = sum(item["weight"] for item in rubric) or 1.0
        for item in rubric:
            item["weight"] = round(item["weight"] / total_weight, 3)

    kp_ids: list[str] = []
    for name in question.kp_names or []:
        kp_id = kp_lookup.get(str(name).strip())
        if kp_id and kp_id not in kp_ids:
            kp_ids.append(kp_id)
    if not kp_ids:
        kp_ids = fallback_kp_ids[:2]

    explanation = (question.explanation or "").strip()
    if not explanation:
        explanation = "见参考答案。"

    return {
        "type": qtype,
        "stem": truncate(stem, 1200),
        "options": options,
        "answer": answer,
        "explanation": truncate(explanation, 900),
        "rubric": rubric,
        "difficulty": max(1, min(5, int(difficulty or 3))),
        "points": float(points),
        "kp_ids": kp_ids,
        "source_chunk_ids": chunk_ids,
    }


def _kp_ids_for_materials(material_ids: list[str], kp_by_id: dict[str, KnowledgePoint]) -> list[str]:
    from ..models import ChunkKP, MaterialChunk

    with db_session() as session:
        rows = session.execute(
            select(ChunkKP.kp_id)
            .join(MaterialChunk, MaterialChunk.id == ChunkKP.chunk_id)
            .where(MaterialChunk.material_id.in_(material_ids))
            .distinct()
        ).scalars()
        return [kp_id for kp_id in rows if kp_id in kp_by_id]


def _type_label(qtype: str) -> str:
    from ..constants import QUESTION_TYPE_LABELS

    return QUESTION_TYPE_LABELS.get(qtype, qtype)


def regenerate(exam_id: str) -> str:
    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise ValueError("试卷不存在")
        exam.status = EXAM_GENERATING
        exam.error = ""
        exam.updated_at = utcnow()
        session.add(exam)
    return exam_id
