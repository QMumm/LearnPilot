"""Structured-output contracts. Every AI task returns one of these models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ...constants import ERROR_TAGS, QUESTION_TYPES


class RubricPoint(BaseModel):
    point: str = ""
    weight: float = 1.0
    keywords: list[str] = Field(default_factory=list)


class GeneratedOption(BaseModel):
    key: str = "A"
    text: str = ""


# ── knowledge extraction ────────────────────────────────────
class KPItem(BaseModel):
    name: str = ""
    summary: str = ""
    importance: float = 0.5
    chunk_indices: list[int] = Field(default_factory=list)


class KPExtraction(BaseModel):
    knowledge_points: list[KPItem] = Field(default_factory=list)


# ── exam generation ─────────────────────────────────────────
class GeneratedQuestion(BaseModel):
    type: str = "single"
    stem: str = ""
    options: list[GeneratedOption] = Field(default_factory=list)
    answer: dict = Field(default_factory=dict)
    explanation: str = ""
    rubric: list[RubricPoint] = Field(default_factory=list)
    difficulty: int = 3
    kp_names: list[str] = Field(default_factory=list)

    @field_validator("type")
    @classmethod
    def _known_type(cls, value: str) -> str:
        if value not in QUESTION_TYPES:
            raise ValueError(f"未知题型 {value!r}")
        return value


class GeneratedExam(BaseModel):
    questions: list[GeneratedQuestion] = Field(default_factory=list)


# ── subjective grading ──────────────────────────────────────
class RubricHit(BaseModel):
    point: str = ""
    hit: bool = False
    comment: str = ""


class SubjectiveGrade(BaseModel):
    score: float = 0.0
    rubric_hits: list[RubricHit] = Field(default_factory=list)
    strengths: str = ""
    gaps: str = ""
    comment: str = ""
    error_tag: str = ""
    confidence: float = 0.75

    @field_validator("error_tag")
    @classmethod
    def _known_tag(cls, value: str) -> str:
        return value if value in ERROR_TAGS else ""


# ── diagnosis ───────────────────────────────────────────────
class QuestionDiagnosis(BaseModel):
    question_index: int = 0
    primary_tag: str = ""
    reason: str = ""
    suggestion: str = ""

    @field_validator("primary_tag")
    @classmethod
    def _known_tag(cls, value: str) -> str:
        return value if value in ERROR_TAGS else "知识缺口"


class DiagnosisReport(BaseModel):
    headline: str = ""
    overall: str = ""
    per_question: list[QuestionDiagnosis] = Field(default_factory=list)
    advice: list[str] = Field(default_factory=list)


# ── targeted training ───────────────────────────────────────
class TrainingExplain(BaseModel):
    kp_name: str = ""
    concept: str = ""
    why_wrong: str = ""
    pitfalls: list[str] = Field(default_factory=list)
    example: str = ""


class TrainingItemSpec(BaseModel):
    stage: Literal["explain", "variant", "drill"] = "variant"
    type: str = "short"
    kp_name: str = ""
    stem: str = ""
    options: list[GeneratedOption] = Field(default_factory=list)
    answer: dict = Field(default_factory=dict)
    explanation: str = ""
    rubric: list[RubricPoint] = Field(default_factory=list)
    difficulty: int = 3
    content: TrainingExplain | None = None

    @field_validator("type")
    @classmethod
    def _known_type(cls, value: str) -> str:
        if value not in QUESTION_TYPES:
            raise ValueError(f"未知题型 {value!r}")
        return value


class TrainingPlan(BaseModel):
    focus: str = ""
    items: list[TrainingItemSpec] = Field(default_factory=list)


class TrainingSummary(BaseModel):
    verdict: str = ""
    mastered: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    encouragement: str = ""
