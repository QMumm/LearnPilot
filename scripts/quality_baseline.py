"""Repeatable generation baseline. Mock is default; remote calls require --provider deepseek.

Run from the project root with backend/.venv/Scripts/python.exe scripts/quality_baseline.py.
Uses an isolated temporary database, fixture sources and the real generation pipeline.
The JSON report and Markdown review sheet include source text and answers.
Automated checks do not certify semantic quality; human review is still required.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
QUESTION_TYPES = {"single", "multiple", "truefalse", "fill", "short", "calc"}


def load_cases(path: Path) -> tuple[list[dict], str]:
    """Load a validated snapshot and its SHA-256 before initializing a provider."""
    snapshot = path.read_bytes()
    cases = json.loads(snapshot.decode("utf-8-sig"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("fixtures must be a non-empty JSON array")
    ids: set[str] = set()
    for index, case in enumerate(cases, start=1):
        label = f"fixture #{index}"
        if not isinstance(case, dict):
            raise ValueError(f"{label} must be an object")
        for field in ("id", "title", "text"):
            if not isinstance(case.get(field), str) or (field != "text" and not case[field].strip()):
                raise ValueError(f"{label}: {field} must be a string" + ("" if field == "text" else " and non-empty"))
        if case["id"] in ids:
            raise ValueError(f"{label}: duplicate id")
        ids.add(case["id"])
        if not isinstance(case.get("expected"), str) or case["expected"] not in {"ready", "failed"}:
            raise ValueError(f"{label}: expected must be ready or failed")
        if case["expected"] == "ready" and not case["text"].strip():
            raise ValueError(f"{label}: a ready case requires source text")
        names = case.get("kp_names")
        if not isinstance(names, list) or not names or any(not isinstance(name, str) or not name.strip() for name in names):
            raise ValueError(f"{label}: kp_names must contain non-empty strings")
        if len({name.strip() for name in names}) != len(names):
            raise ValueError(f"{label}: kp_names must be unique")
        specs = case.get("specs")
        if not isinstance(specs, list) or not specs:
            raise ValueError(f"{label}: specs must be non-empty")
        total = 0
        for spec in specs:
            if not isinstance(spec, dict) or not isinstance(spec.get("type"), str) or spec["type"] not in QUESTION_TYPES:
                raise ValueError(f"{label}: invalid question type")
            count, points = spec.get("count"), spec.get("points", 5)
            if type(count) is not int or not 0 <= count <= 40:
                raise ValueError(f"{label}: count must be an integer from 0 to 40")
            if type(points) not in {int, float} or not 0 < points <= 100 or not math.isfinite(points):
                raise ValueError(f"{label}: points must be finite and greater than 0, at most 100")
            difficulty = spec.get("difficulty")
            if difficulty is not None and (type(difficulty) is not int or not 1 <= difficulty <= 5):
                raise ValueError(f"{label}: difficulty must be an integer from 1 to 5")
            total += count
        if total == 0:
            raise ValueError(f"{label}: at least one question is required")
    return cases, hashlib.sha256(snapshot).hexdigest()


def _redact(value, secret: str):
    if isinstance(value, str):
        if not secret:
            return value
        # Some safe-listed render values already contain JSON. Redact its
        # escaped spelling too, including keys containing quotes/backslashes.
        for spelling in {secret, json.dumps(secret, ensure_ascii=False)[1:-1], json.dumps(secret, ensure_ascii=True)[1:-1]}:
            value = value.replace(spelling, "[redacted]")
        return value
    if isinstance(value, list):
        return [_redact(item, secret) for item in value]
    if isinstance(value, dict):
        return {_redact(key, secret): _redact(item, secret) for key, item in value.items()}
    return value


def _fenced(text: str, language: str = "") -> str:
    # Model output and fixture text may themselves contain Markdown fences.
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    return f"{fence}{language}\n{text}\n{fence}"


def _prompt_sha256(prompt) -> str:
    snapshot = {"key": prompt.key, "version": prompt.version, "system": prompt.system, "user": prompt.user}
    return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _review_trace(calls: list, *, offline: bool, operations: list[dict]) -> dict:
    """Record transport/schema outcomes, never infer the reviewer's issue list.

    AiCall rows count provider attempts, including JSON repair. An accepted
    response can contain semantic issues, so this count is not a pass count.
    Stage completion comes from this stage's captured operations; a later
    rubric or persistence failure must not relabel an earlier review as failed.
    """
    return {
        "enabled": not offline,
        "status": ("skipped_offline" if offline else "not_reached" if not operations
                   else "failed" if any(item["status"] == "error" for item in operations) else "completed"),
        "attempts": len(calls),
        "valid_responses": sum(bool(call.ok) for call in calls),
        "failed_attempts": sum(not call.ok for call in calls),
        "models": sorted({call.model for call in calls if call.model}),
    }


@contextmanager
def _capture_review_rounds(exam_gen, *, secret: str):
    """Capture this serial baseline case only, restoring the production seam.

    Keep complete pre-review snapshots even when a paper is rejected. These
    diagnostics contain answers and belong only in local baseline reports.
    """
    rounds: list[dict] = []
    original_review = exam_gen.review_exam_quality

    def capture(service, questions, context):
        entry = {
            "round": len(rounds) + 1,
            "questions": _redact(deepcopy(questions), secret),
            "context": _redact(context, secret),
            "status": "error",
            "issues": None,
            "error": None,
        }
        rounds.append(entry)
        try:
            issues = original_review(service, questions, context)
        except Exception as exc:
            entry["error"] = {"type": exc.__class__.__name__, "message": _redact(str(exc), secret)[:600]}
            raise
        entry["issues"] = _redact(deepcopy(issues), secret)
        entry["status"] = "issues_reported" if issues else "no_issues"
        return issues

    exam_gen.review_exam_quality = capture
    try:
        yield rounds
    finally:
        exam_gen.review_exam_quality = original_review


@contextmanager
def _capture_generation_batches(exam_gen, *, secret: str, rubric_batches: list[dict]):
    """Keep service results before quota/citation normalization rejects them.

    Capture only parsed generation results or a safe exception. Service
    settings, keys, endpoints and complete request prompts are not recorded.
    Batch indices count calls in order and do not infer semantic review rounds.
    """
    batches: list[dict] = []
    original_service_factory = exam_gen.llm_service
    original_generate_batch = exam_gen._generate_batch

    class CapturingService:
        def __init__(self, service):
            self._service = service

        def __getattr__(self, name):
            return getattr(self._service, name)

        @property
        def offline(self):
            return self._service.offline

        def generate(self, **kwargs):
            purpose = kwargs.get("purpose") or ""
            is_rubric = purpose == "review_rubric_scope"
            if not purpose.startswith("generate_exam:") and not is_rubric:
                return self._service.generate(**kwargs)
            destination = rubric_batches if is_rubric else batches
            batch = {
                "batch_index": len(destination) + 1,
                "purpose": purpose,
                "status": "error",
                "result": None,
                "error": None,
            }
            if is_rubric:
                # Only the bounded question/criterion data used by this
                # evidence check belongs in a report. Never copy all kwargs.
                batch["input"] = _redact(deepcopy({
                    key: kwargs[key] for key in ("questions", "criteria") if key in kwargs
                }), secret)
            else:
                batch["question_type"] = purpose.split(":", 1)[1]
                batch["input"] = _redact(deepcopy({
                    key: kwargs[key] for key in ("paper_specs", "previous_questions") if key in kwargs
                }), secret)
            destination.append(batch)
            try:
                result = self._service.generate(**kwargs)
            except Exception as exc:
                batch["error"] = {"type": exc.__class__.__name__, "message": _redact(str(exc), secret)[:600]}
                raise
            batch["result"] = _redact(result.model_dump(), secret)
            batch["status"] = "returned"
            return result

    def capture_service(*args, **kwargs):
        return CapturingService(original_service_factory(*args, **kwargs))

    def capture_batch(*args, **kwargs):
        diagnostics: dict = {}
        first_batch_index = len(batches)
        try:
            return original_generate_batch(*args, **kwargs, diagnostics=diagnostics)
        finally:
            # A batch call can fail before reaching a provider. Attach only
            # to the generation attempt created by this exact call, never
            # to a prior batch or a later rubric operation.
            for batch in batches[first_batch_index:]:
                batch["normalization"] = _redact(deepcopy(diagnostics), secret)

    exam_gen.llm_service = capture_service
    exam_gen._generate_batch = capture_batch
    try:
        yield batches
    finally:
        exam_gen.llm_service = original_service_factory
        exam_gen._generate_batch = original_generate_batch


def render_review(report: dict) -> str:
    lines = [
        "# 命题质量人工复核", "",
        f"生成时间：{report['generated_at']}；Provider：{report['provider']}；模型：{report['model']}。", "",
        f"自动结构检查：{report['passed']}/{report['total']}。此结果不代表事实、推理或评分质量已验收。", "",
        f"样例 SHA-256：`{report['fixtures_sha256']}`", "",
        f"整卷模型复核提示：版本 {report['review_prompt_version']}，SHA-256：`{report['review_prompt_sha256']}`。", "",
        f"评分范围复核提示：版本 {report['rubric_prompt_version']}，SHA-256：`{report['rubric_prompt_sha256']}`。", "",
        "复核调用次数包含 JSON 修复请求；有效响应仅表示通信及格式校验成功，不代表题目语义通过或人工验收。", "",
        "请逐题填写结论和问题记录。未勾选的检查项保持待复核；修改本表不会改变 JSON 的自动检查结果。", "",
    ]
    for number, result in enumerate(report["results"], start=1):
        lines.extend([
            f"## 样例 {number}", "", _fenced(f"{result['id']} · {result['title']}"), "",
            f"预期：{result['expected']}；实际：{result['status']}；自动检查：{'通过' if result['passed'] else '未通过'}。", "",
            "整卷模型复核：", "", _fenced(json.dumps(result["quality_review"], ensure_ascii=False, indent=2), "json"), "",
            "评分范围复核：", "", _fenced(json.dumps(result["rubric_review"], ensure_ascii=False, indent=2), "json"), "",
            "### 资料原文", "", _fenced(result["source_text"] or "（无原文）"), "",
        ])
        if result["error"]:
            lines.extend(["运行错误：", "", _fenced(result["error"]), ""])
        for batch in result["generation_batches"]:
            lines.extend([
                f"### 第 {batch['batch_index']} 批模型命题结果", "",
                "以下保留归一化前的模型结果、实际跨批输入与结构校验统计；returned 仅表示返回了有效结构。结构拒绝按首个原因计数，unchecked 项未校验，均不代表语义已验收。", "",
                _fenced(json.dumps(batch, ensure_ascii=False, indent=2), "json"), "",
            ])
        for review_round in result["review_rounds"]:
            lines.extend([
                f"### 第 {review_round['round']} 轮整卷复核", "",
                "以下为模型审查诊断，包含该轮完整试卷、来源与审查意见；不代表人工验收。", "",
                _fenced(json.dumps(review_round, ensure_ascii=False, indent=2), "json"), "",
            ])
        for batch in result["rubric_batches"]:
            lines.extend([
                f"### 第 {batch['batch_index']} 批评分范围证据复核", "",
                "以下保留题干与评分要点、模型逐项证据或异常。有效结构与引用校验均不能代替人工语义验收。", "",
                _fenced(json.dumps(batch, ensure_ascii=False, indent=2), "json"), "",
            ])
        if not result["questions"]:
            lines.extend(["- [ ] 拒绝原因符合样例预期，没有将模型或服务故障误判为正确拒答", "", "结论：待复核", "", "问题记录：", ""])
        for question in result["questions"]:
            lines.extend([
                f"### 第 {question['ordinal']} 题（{question['type']}，{question['points']:g} 分）", "",
                _fenced(json.dumps(question, ensure_ascii=False, indent=2), "json"), "",
                "- [ ] 题目依据原文，知识点范围明确", "- [ ] 题干清晰，参考答案准确且没有歧义",
                "- [ ] 解析与数学推理正确", "- [ ] 评分要点、权重与分值一致，可用于人工评分",
                "", "结论：待复核", "", "问题记录：", "",
            ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("mock", "deepseek"), default="mock")
    parser.add_argument("--temperature", type=float, help="Generation temperature from 0 to 2; defaults to the application runtime value")
    parser.add_argument("--fixtures", type=Path, default=ROOT / "scripts/fixtures/generation_quality.json")
    parser.add_argument("--output", type=Path, default=ROOT / "logs/quality-baseline.json")
    parser.add_argument("--review-output", type=Path, help="Markdown review sheet; defaults to <output>.review.md")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing reports, including any completed manual review")
    args = parser.parse_args()
    if args.temperature is not None and (not math.isfinite(args.temperature) or not 0 <= args.temperature <= 2):
        parser.error("--temperature must be a finite number between 0 and 2")
    review_output = args.review_output or args.output.with_suffix(".review.md")
    if len({path.resolve() for path in (args.fixtures, args.output, review_output)}) != 3:
        parser.error("fixtures, JSON output and review output must be different paths")
    if any(path.is_dir() for path in (args.output, review_output)):
        parser.error("report output must be a file path")
    if not args.overwrite and any(path.exists() for path in (args.output, review_output)):
        parser.error("report output already exists; choose new paths or pass --overwrite (discards manual review)")
    try:
        cases, fixtures_sha256 = load_cases(args.fixtures)
    except (OSError, ValueError) as exc:
        parser.error(f"invalid fixtures: {exc}")

    with tempfile.TemporaryDirectory(prefix="learnpilot-quality-") as data_dir:
        os.environ["LEARNPILOT_DATA_DIR"] = data_dir
        os.environ["DATABASE_URL"] = f"sqlite:///{Path(data_dir).as_posix()}/quality.db"
        os.environ["LLM_PROVIDER"] = args.provider
        os.environ["WORKER_THREADS"] = "0"
        sys.path.insert(0, str(ROOT / "backend"))

        from sqlalchemy import select
        from app.config import ensure_dirs
        from app.db import db_session, get_engine, init_db
        from app.models import AiCall, ChunkKP, Exam, KnowledgePoint, Material, MaterialChunk, Question, Subject
        from app.prompting import load_prompt
        from app.schemas import ExamCreate
        from app.services import exam_gen
        from app.services.settings_service import load_runtime_llm, save_llm_settings

        # Validate every request before any case can trigger a remote call.
        from app.config import get_settings

        try:
            for case in cases:
                ExamCreate(subject_id="preflight", title=case["title"], specs=case["specs"])
                if sum(spec["count"] for spec in case["specs"]) > get_settings().max_questions_per_exam:
                    raise ValueError("fixture exceeds max_questions_per_exam")
        except ValueError:
            parser.error("invalid fixtures: question specification exceeds application limits")

        ensure_dirs()
        init_db()
        # The process already points at this run's temporary database. Persist
        # here so every generation request resolves the same effective value.
        if args.temperature is not None:
            save_llm_settings({"temperature": args.temperature})
        runtime = load_runtime_llm()
        if args.provider == "deepseek" and runtime.offline:
            print("DeepSeek is not configured; set DEEPSEEK_API_KEY before running a remote baseline.", file=sys.stderr)
            get_engine().dispose()
            return 2

        # Prime the same cached prompt used by LLMService. Hash its effective
        # content, so editing the file during a slow remote run cannot relabel it.
        prompt = load_prompt("generate_exam")
        prompt_sha256 = _prompt_sha256(prompt)
        review_prompt = load_prompt("review_exam")
        review_prompt_sha256 = _prompt_sha256(review_prompt)
        rubric_prompt = load_prompt("review_rubric_scope")
        rubric_prompt_sha256 = _prompt_sha256(rubric_prompt)

        results = []
        for case in cases:
            with db_session() as session:
                subject = Subject(name=f"quality:{case['id']}")
                session.add(subject)
                session.flush()
                material = Material(subject_id=subject.id, title=case["title"], source_type="paste", status="ready")
                session.add(material)
                session.flush()
                chunk = None
                if case["text"]:
                    chunk = MaterialChunk(material_id=material.id, ordinal=0, heading=case["title"], text=case["text"])
                    session.add(chunk)
                    session.flush()
                kp_ids = []
                for name in case["kp_names"]:
                    kp = KnowledgePoint(subject_id=subject.id, name=name, summary=case["text"][:100])
                    session.add(kp)
                    session.flush()
                    kp_ids.append(kp.id)
                    if chunk:
                        session.add(ChunkKP(chunk_id=chunk.id, kp_id=kp.id))
                subject_id, material_id = subject.id, material.id
                allowed_chunks = {chunk.id} if chunk else set()
                previous_review_ids = set(session.scalars(select(AiCall.id).where(AiCall.purpose.in_(["review_exam", "review_rubric_scope"]))))

            started = time.perf_counter()
            exam_id = exam_gen.create_exam(ExamCreate(subject_id=subject_id, title=case["title"],
                                  material_ids=[material_id], kp_ids=kp_ids, specs=case["specs"]))
            error = ""
            rubric_batches: list[dict] = []
            with (
                _capture_review_rounds(exam_gen, secret=runtime.api_key) as review_rounds,
                _capture_generation_batches(exam_gen, secret=runtime.api_key, rubric_batches=rubric_batches) as generation_batches,
            ):
                try:
                    exam_gen.run_generation(exam_id)
                except Exception as exc:
                    error = _redact(str(exc), runtime.api_key)[:600]
            with db_session() as session:
                exam = session.get(Exam, exam_id)
                questions = list(session.scalars(select(Question).where(Question.exam_id == exam_id).order_by(Question.ordinal)))
                review_calls = [call for call in session.scalars(select(AiCall).where(AiCall.purpose == "review_exam"))
                                if call.id not in previous_review_ids]
                rubric_calls = [call for call in session.scalars(select(AiCall).where(AiCall.purpose == "review_rubric_scope"))
                                if call.id not in previous_review_ids]
                expected_quota = Counter()
                for spec in case["specs"]:
                    expected_quota[spec["type"]] += spec["count"]
                quota = Counter(question.type for question in questions)
                checks = {
                    "expected_state": exam.status == case["expected"],
                    "exact_quota": quota == expected_quota if case["expected"] == "ready" else not questions,
                    "source_scope": all(q.source_chunk_ids_json and set(q.source_chunk_ids_json) <= allowed_chunks for q in questions),
                    "subjective_rubric": all(q.rubric_json for q in questions if q.type in {"short", "calc"}),
                }
                results.append({
                    "id": case["id"], "title": case["title"], "expected": case["expected"],
                    "source_text": case["text"], "knowledge_points": case["kp_names"], "specs": case["specs"],
                    "status": exam.status, "passed": all(checks.values()), "checks": checks,
                    "latency_ms": round((time.perf_counter() - started) * 1000), "error": error,
                    "quality_review": _review_trace(review_calls, offline=runtime.offline, operations=review_rounds),
                    "review_rounds": review_rounds,
                    "generation_batches": generation_batches,
                    "rubric_review": _review_trace(rubric_calls, offline=runtime.offline, operations=rubric_batches),
                    "rubric_batches": rubric_batches,
                    "questions": [{"ordinal": q.ordinal, "points": q.points, "type": q.type,
                                   "stem": q.stem, "options": q.options_json, "answer": q.answer_json,
                                   "explanation": q.explanation, "rubric": q.rubric_json} for q in questions],
                })

        report = {
            "report_version": 6,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "provider": runtime.provider, "model": runtime.model if not runtime.offline else "mock",
            "configuration": {"generation_temperature": runtime.temperature, "max_tokens_per_batch": 4096, "schema_retries": 1},
            "fixtures": str(args.fixtures.resolve()), "passed": sum(result["passed"] for result in results),
            "fixtures_sha256": fixtures_sha256,
            "generation_prompt_sha256": prompt_sha256,
            "generation_prompt_version": prompt.version,
            "review_prompt_sha256": review_prompt_sha256,
            "review_prompt_version": review_prompt.version,
            "rubric_prompt_sha256": rubric_prompt_sha256,
            "rubric_prompt_version": rubric_prompt.version,
            "total": len(results), "case_success_rate": sum(result["passed"] for result in results) / max(1, len(results)),
            "semantic_review_required": True,
            "semantic_status": "pending",
            "review_notes": "Automated checks cover source membership, exact quota, rubric and expected rejection. Human review must assess factual correctness, answer uniqueness, reasoning and grading quality.",
            "results": results,
        }
        report = _redact(report, runtime.api_key)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w" if args.overwrite else "x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        review_output.parent.mkdir(parents=True, exist_ok=True)
        with review_output.open("w" if args.overwrite else "x", encoding="utf-8") as handle:
            handle.write(render_review(report))
        print(f"{runtime.provider}: {report['passed']}/{report['total']} cases passed; report: {args.output.resolve()}")
        print(f"Human review required: {review_output.resolve()}")
        get_engine().dispose()
        return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
