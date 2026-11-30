"""Shared literals: statuses, question types, error taxonomy."""

from __future__ import annotations

from typing import Literal

# ── material lifecycle ───────────────────────────────────────
MATERIAL_PENDING = "pending"
MATERIAL_PARSING = "parsing"
MATERIAL_EXTRACTING = "extracting"
MATERIAL_READY = "ready"
MATERIAL_FAILED = "failed"

# ── generic job lifecycle ────────────────────────────────────
JOB_QUEUED = "queued"
JOB_RUNNING = "running"
JOB_SUCCEEDED = "succeeded"
JOB_FAILED = "failed"

JOB_KIND_INGEST = "ingest"
JOB_KIND_CREATE_EXAM = "create_exam"
JOB_KIND_GRADE_ATTEMPT = "grade_attempt"
JOB_KIND_TRAINING_PLAN = "training_plan"

# ── exam lifecycle ───────────────────────────────────────────
EXAM_GENERATING = "generating"
EXAM_READY = "ready"
EXAM_FAILED = "failed"

# ── attempt lifecycle ────────────────────────────────────────
ATTEMPT_IN_PROGRESS = "in_progress"
ATTEMPT_SUBMITTED = "submitted"
ATTEMPT_GRADING = "grading"
ATTEMPT_GRADED = "graded"
ATTEMPT_GRADING_FAILED = "grading_failed"

# ── training lifecycle ───────────────────────────────────────
TRAINING_GENERATING = "generating"
TRAINING_ACTIVE = "active"
TRAINING_COMPLETED = "completed"
TRAINING_FAILED = "failed"

QuestionType = Literal["single", "multiple", "truefalse", "fill", "short", "calc"]

QUESTION_TYPES: tuple[str, ...] = (
    "single",
    "multiple",
    "truefalse",
    "fill",
    "short",
    "calc",
)

QUESTION_TYPE_LABELS: dict[str, str] = {
    "single": "单选题",
    "multiple": "多选题",
    "truefalse": "判断题",
    "fill": "填空题",
    "short": "简答题",
    "calc": "计算/分析题",
}

OBJECTIVE_TYPES = frozenset({"single", "multiple", "truefalse", "fill"})
SUBJECTIVE_TYPES = frozenset({"short", "calc"})

DIFFICULTY_LABELS: dict[int, str] = {
    1: "入门",
    2: "基础",
    3: "进阶",
    4: "挑战",
    5: "压轴",
}

# ── error attribution taxonomy (closed set) ──────────────────
ERROR_TAGS: tuple[str, ...] = (
    "概念混淆",
    "计算失误",
    "审题偏差",
    "记忆遗忘",
    "知识缺口",
    "方法不熟",
)

TAG_SEVERITY = {"概念混淆": 0.8, "计算失误": 0.4, "审题偏差": 0.35, "记忆遗忘": 0.6, "知识缺口": 1.0, "方法不熟": 0.7}

# ── training item stages ─────────────────────────────────────
STAGE_EXPLAIN = "explain"
STAGE_VARIANT = "variant"
STAGE_DRILL = "drill"
STAGE_SUMMARY = "summary"

GRADING_SOURCE_AUTO = "auto"
GRADING_SOURCE_AI = "ai"
GRADING_SOURCE_MANUAL = "manual"
GRADING_SOURCE_FALLBACK = "fallback"
