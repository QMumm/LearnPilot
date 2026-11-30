"""Pydantic DTOs shared by the HTTP layer."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator

from .constants import ERROR_TAGS, QUESTION_TYPES


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat().replace("+00:00", "Z")


UtcDatetime = Annotated[datetime, PlainSerializer(_iso, return_type=str, when_used="always")]


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ── subjects ────────────────────────────────────────────────
class SubjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    color: str = "#2F6C5B"


class SubjectOut(ApiModel):
    id: str
    name: str
    description: str
    color: str
    created_at: UtcDatetime
    material_count: int = 0
    kp_count: int = 0
    exam_count: int = 0


# ── materials ───────────────────────────────────────────────
class MaterialOut(ApiModel):
    id: str
    subject_id: str
    title: str
    source_type: str
    filename: str
    mime: str
    size_bytes: int
    char_count: int
    chunk_count: int
    kp_count: int
    status: str
    error: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ChunkOut(ApiModel):
    id: str
    ordinal: int
    heading: str
    text: str
    char_count: int
    kp_ids: list[str] = Field(default_factory=list)


class KnowledgePointOut(ApiModel):
    id: str
    subject_id: str
    name: str
    summary: str
    importance: float
    mastery_score: float | None = None
    chunk_count: int = 0
    material_count: int = 0


class MaterialDetail(MaterialOut):
    chunks: list[ChunkOut] = Field(default_factory=list)
    knowledge_points: list[KnowledgePointOut] = Field(default_factory=list)
    job: "JobOut | None" = None


class PasteMaterialIn(BaseModel):
    subject_id: str
    title: str = Field(min_length=1, max_length=240)
    text: str = Field(min_length=1)
    auto_extract: bool = True


# ── exams ───────────────────────────────────────────────────
class QuestionSpec(BaseModel):
    type: Literal["single", "multiple", "truefalse", "fill", "short", "calc"]
    count: int = Field(default=1, ge=0, le=40)
    points: float = Field(default=5.0, gt=0, le=100)
    difficulty: int | None = Field(default=None, ge=1, le=5)


class ExamCreate(BaseModel):
    subject_id: str
    title: str | None = None
    material_ids: list[str] = Field(default_factory=list)
    kp_ids: list[str] = Field(default_factory=list)
    specs: list[QuestionSpec]
    difficulty: Literal["easy", "balanced", "hard"] = "balanced"
    time_limit_min: int = Field(default=0, ge=0, le=600)
    instructions: str = ""

    @field_validator("specs")
    @classmethod
    def _has_questions(cls, value: list[QuestionSpec]) -> list[QuestionSpec]:
        if not value or sum(spec.count for spec in value) == 0:
            raise ValueError("至少需要生成一道题")
        return value


class QuestionOut(ApiModel):
    id: str
    exam_id: str
    ordinal: int
    type: str
    stem: str
    options: list[dict] = Field(default_factory=list)
    difficulty: int
    points: float
    kp_ids: list[str] = Field(default_factory=list)


class QuestionDetail(QuestionOut):
    answer: dict = Field(default_factory=dict)
    explanation: str = ""
    rubric: list[dict] = Field(default_factory=list)
    source_chunk_ids: list[str] = Field(default_factory=list)


class ReviewCardOut(ApiModel):
    id: str
    subject_id: str
    source_attempt_id: str
    exam_title: str
    question: QuestionOut
    previous_response: dict = Field(default_factory=dict)
    wrong_count: int
    review_count: int
    streak: int
    interval_days: int
    status: Literal["active", "mastered"]
    due_at: UtcDatetime
    last_reviewed_at: UtcDatetime | None
    kp_names: list[str] = Field(default_factory=list)


class ReviewStats(ApiModel):
    total: int = 0
    active: int = 0
    due: int = 0
    mastered: int = 0


class ReviewList(ApiModel):
    items: list[ReviewCardOut]
    total: int
    page: int
    page_size: int
    stats: ReviewStats


class ReviewEventOut(ApiModel):
    id: str
    response: dict
    score: float
    is_correct: bool
    feedback: dict
    created_at: UtcDatetime


class ReviewCardDetail(ReviewCardOut):
    question: QuestionDetail
    previous_feedback: dict = Field(default_factory=dict)
    history: list[ReviewEventOut] = Field(default_factory=list)


class ReviewAnswerIn(BaseModel):
    response: dict[str, Any]
    expected_review_count: int = Field(ge=0)


class ExamOut(ApiModel):
    id: str
    subject_id: str
    title: str
    status: str
    error: str
    question_count: int
    total_points: float
    time_limit_sec: int
    config: dict = Field(default_factory=dict)
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ExamDetail(ExamOut):
    questions: list[QuestionOut] = Field(default_factory=list)
    kp_names: list[str] = Field(default_factory=list)
    latest_attempt: "AttemptOut | None" = None


class ExamReview(ExamOut):
    questions: list[QuestionDetail] = Field(default_factory=list)


# ── attempts ────────────────────────────────────────────────
class AttemptOut(ApiModel):
    id: str
    exam_id: str
    status: str
    grading_status: str
    score: float
    max_score: float
    accuracy: float
    duration_sec: int
    grading_error: str = ""
    started_at: UtcDatetime
    submitted_at: UtcDatetime | None = None
    graded_at: UtcDatetime | None = None


class AnswerSaveIn(BaseModel):
    response: dict[str, Any] = Field(default_factory=dict)


class AnswerOut(ApiModel):
    question_id: str
    response: dict = Field(default_factory=dict)
    is_correct: bool | None = None
    score: float | None = None
    grading_source: str = ""
    needs_review: bool = False
    feedback: dict = Field(default_factory=dict)


class AttemptDetail(ApiModel):
    attempt: AttemptOut
    exam: ExamOut
    questions: list[QuestionOut] = Field(default_factory=list)
    answers: list[AnswerOut] = Field(default_factory=list)


class KpBreakdownItem(BaseModel):
    kp_id: str
    kp_name: str
    total: int
    correct: int
    score_rate: float
    mastery_score: float | None = None


class ReportQuestion(BaseModel):
    question: QuestionDetail
    answer: AnswerOut


class AttemptReport(BaseModel):
    attempt: AttemptOut
    exam: ExamOut
    questions: list[ReportQuestion] = Field(default_factory=list)
    kp_breakdown: list[KpBreakdownItem] = Field(default_factory=list)
    tag_distribution: dict[str, int] = Field(default_factory=dict)
    weakest_kp_ids: list[str] = Field(default_factory=list)
    headline: str = ""
    advice: list[str] = Field(default_factory=list)


class ManualGradeIn(BaseModel):
    score: float = Field(ge=0)
    feedback: str = ""


# ── diagnostics ─────────────────────────────────────────────
class MasteryOut(BaseModel):
    kp_id: str
    kp_name: str
    importance: float
    attempts: int
    correct: int
    score: float
    trend: list[dict] = Field(default_factory=list)
    last_practiced_at: str | None = None
    level: str = "未测"


class RecentAttemptOut(BaseModel):
    attempt_id: str
    exam_id: str
    exam_title: str
    score: float
    max_score: float
    accuracy: float
    submitted_at: str | None = None


class DiagnosticsOut(BaseModel):
    subject_id: str
    subject_name: str
    overall_mastery: float
    measured_kp_count: int
    total_kp_count: int
    mastery: list[MasteryOut] = Field(default_factory=list)
    weakest: list[MasteryOut] = Field(default_factory=list)
    tag_distribution: dict[str, int] = Field(default_factory=dict)
    recent_attempts: list[RecentAttemptOut] = Field(default_factory=list)
    headline: str = ""


# ── training ────────────────────────────────────────────────
class TrainingCreate(BaseModel):
    subject_id: str
    source_attempt_id: str | None = None
    kp_ids: list[str] = Field(default_factory=list)
    mode: Literal["explain_heavy", "balanced", "drill_heavy"] = "balanced"
    item_count: int = Field(default=4, ge=2, le=8)


class TrainingItemOut(ApiModel):
    id: str
    ordinal: int
    stage: str
    type: str
    kp_id: str
    payload: dict = Field(default_factory=dict)
    answered: bool = False
    correct: bool | None = None
    score: float | None = None
    response: dict = Field(default_factory=dict)
    feedback: dict = Field(default_factory=dict)


class TrainingSessionOut(ApiModel):
    id: str
    subject_id: str
    source_attempt_id: str
    mode: str
    status: str
    error: str
    target_kp_ids: list[str] = Field(default_factory=list)
    target_kp_names: list[str] = Field(default_factory=list)
    reason: dict = Field(default_factory=dict)
    progress: dict = Field(default_factory=dict)
    summary: dict = Field(default_factory=dict)
    created_at: UtcDatetime
    updated_at: UtcDatetime
    items: list[TrainingItemOut] = Field(default_factory=list)


class TrainingAnswerIn(BaseModel):
    response: dict[str, Any] = Field(default_factory=dict)


# ── settings / jobs / stats ─────────────────────────────────
class SettingsOut(BaseModel):
    provider: str
    provider_label: str
    model: str
    base_url: str
    api_key_set: bool
    api_key_masked: str
    temperature: float
    offline: bool
    notice: str
    options: dict = Field(default_factory=dict)


class SettingsIn(BaseModel):
    provider: Literal["auto", "deepseek", "mock"] | None = None
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)


class JobOut(ApiModel):
    id: str
    kind: str
    ref_id: str
    status: str
    progress: int
    stage: str
    message: str
    error: str
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None


class StatsOverview(BaseModel):
    subject_count: int
    material_count: int
    ready_material_count: int
    kp_count: int
    exam_count: int
    attempt_count: int
    average_accuracy: float
    weakest: list[MasteryOut] = Field(default_factory=list)
    recent_exams: list[ExamOut] = Field(default_factory=list)
    tag_distribution: dict[str, int] = Field(default_factory=dict)
    provider_label: str = ""
    offline: bool = False


class ErrorBody(BaseModel):
    detail: str


ERROR_TAG_OPTIONS: tuple[str, ...] = ERROR_TAGS
QUESTION_TYPE_OPTIONS: tuple[str, ...] = QUESTION_TYPES

MaterialDetail.model_rebuild()
ExamDetail.model_rebuild()
