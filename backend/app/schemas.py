"""Pydantic DTOs shared by the HTTP layer."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, PlainSerializer, field_validator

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


class ReviewSchedule(BaseModel):
    intervals_days: list[Annotated[int, Field(strict=True, ge=1, le=365)]] = Field(
        default_factory=lambda: [1, 3, 7], min_length=3, max_length=3,
    )
    failure_days: int = Field(default=1, strict=True, ge=1, le=365)

    @field_validator('intervals_days')
    @classmethod
    def increasing_intervals(cls, values: list[int]) -> list[int]:
        if values != sorted(set(values)):
            raise ValueError('复习间隔须按天数严格递增')
        return values


def _validate_hex_color(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) != 7 or not cleaned.startswith("#") or any(ch not in "0123456789abcdefABCDEF" for ch in cleaned[1:]):
        raise ValueError("颜色须为 6 位十六进制格式，例如 #2F6C5B")
    return cleaned.upper()


# ── subjects ────────────────────────────────────────────────
class SubjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    color: str = "#2F6C5B"

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @field_validator("color")
    @classmethod
    def check_color(cls, value: str) -> str:
        return _validate_hex_color(value)


class SubjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    color: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value

    @field_validator("color")
    @classmethod
    def check_color(cls, value: str | None) -> str | None:
        return _validate_hex_color(value) if value is not None else None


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
class ExtractionReport(BaseModel):
    status: Literal["complete", "partial", "fallback"]
    total_chunks: int
    total_batches: int
    successful_batches: int
    failed_batches: list[int] = Field(default_factory=list)
    ai_processed_chunks: int
    fallback_processed_chunks: int
    linked_chunks: int
    knowledge_point_count: int
    omitted_knowledge_point_count: int = 0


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
    extraction_report: ExtractionReport | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime
    ocr_status: Literal["available", "queued", "running", "failed", "draft", "confirmed"] | None = None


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

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value


class MaterialUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=240)

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value


# ── exams ───────────────────────────────────────────────────
class QuestionSpec(BaseModel):
    type: Literal["single", "multiple", "truefalse", "fill", "short", "calc"]
    count: int = Field(default=1, ge=0, le=40)
    points: float = Field(default=5.0, gt=0, le=100)
    difficulty: int | None = Field(default=None, ge=1, le=5)


RequestId = Annotated[str, Field(min_length=16, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]


class ExamCreate(BaseModel):
    request_id: RequestId | None = None
    subject_id: str
    title: str | None = None
    material_ids: list[str] = Field(default_factory=list)
    kp_ids: list[str] = Field(default_factory=list)
    specs: list[QuestionSpec]
    exam_preset: Literal["custom", "gaokao_math_new"] = "custom"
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
    attempts: list["AttemptOut"] = Field(default_factory=list)
    job: "JobOut | None" = None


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


class QuestionIssueIn(BaseModel):
    category: Literal["unsupported", "ambiguous", "answer", "grading"]
    note: str = Field(default="", max_length=500)


class QuestionIssueOut(QuestionIssueIn):
    model_config = ConfigDict(from_attributes=True)
    updated_at: UtcDatetime


class GradeRevisionOut(ApiModel):
    revision: int
    previous_score: float | None
    previous_source: str
    previous_pending: bool
    score: float
    reason: str
    created_at: UtcDatetime


class SourceChunkOut(BaseModel):
    id: str
    material_id: str
    material_title: str
    ordinal: int
    heading: str
    text: str
    quote: str | None = None


class QuestionSources(BaseModel):
    chunks: list[SourceChunkOut]
    missing: int


class ReportQuestion(BaseModel):
    question: QuestionDetail
    answer: AnswerOut
    issue: QuestionIssueOut | None = None
    revision: int = 0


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
    score: float = Field(ge=0, allow_inf_nan=False)
    feedback: str = Field(default="", max_length=500)
    expected_revision: int | None = Field(default=None, ge=0, strict=True)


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
class PracticeCounts(BaseModel):
    total: int = 0
    full_marks: int = 0


class WeeklyPair(BaseModel):
    kp_name: str
    difficulty: int
    initial_full: bool
    retest_full: bool


class WeeklyFocus(BaseModel):
    kp_id: str
    kp_name: str
    score: float


class WeeklyReport(BaseModel):
    subject_id: str
    week_start: date
    week_end: date
    time_zone: str
    refresh_at: UtcDatetime
    total_kp: int
    covered_kp: int
    covered_names: list[str]
    independent: PracticeCounts
    repeated: int
    manual: int
    incomplete_exams: int
    drills: int
    reviews: int
    chapters: int
    pair_page: int
    pair_page_size: int
    pair_total: int
    pair_improved: int
    pair_lost: int
    pairs: list[WeeklyPair]
    due_retests: int
    due_reviews: int
    weakest: list[WeeklyFocus]


class RetestTopic(BaseModel):
    kp_id: str
    kp_name: str
    independent: PracticeCounts
    repeated: PracticeCounts
    after_solution: int
    manual: int
    paired_initial: PracticeCounts
    retested: PracticeCounts
    baseline_id: str | None
    due_at: UtcDatetime | None
    due: bool
    difficulty: int | None
    session_id: str | None
    session_status: str | None


class TrainingCreate(BaseModel):
    request_id: RequestId | None = None
    subject_id: str
    source_attempt_id: str | None = None
    kp_ids: list[str] = Field(default_factory=list)
    mode: Literal["explain_heavy", "balanced", "drill_heavy"] = "balanced"
    item_count: int = Field(default=4, ge=2, le=8)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    adaptive: bool = False
    retest_answer_id: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("kp_ids")
    @classmethod
    def validate_targets(cls, values: list[str]) -> list[str]:
        targets = list(dict.fromkeys(values))
        if len(targets) > 4:
            raise ValueError("专项训练最多选择 4 个知识点")
        return targets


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
    job: "JobOut | None" = None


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

    @field_validator("model", "base_url", "api_key", mode="before")
    @classmethod
    def strip_model_settings(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        try:
            parsed = urlsplit(value)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc or not parsed.hostname
                or "\\" in value or any(char.isspace() for char in value)
            ):
                raise ValueError("invalid HTTP endpoint")
            # urlsplit catches malformed ports; Pydantic validates host syntax.
            _ = parsed.port
            AnyHttpUrl(value)
        except ValueError as exc:
            raise ValueError("Base URL 须为有效的 http:// 或 https:// 地址") from exc
        return value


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


class StudyGoalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=0)
    exam_date: date
    daily_minutes: int = Field(strict=True, ge=5, le=480)
    time_zone: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_+/-]+$")
    chapter_ids: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(max_length=40)
    paused: bool = Field(default=False, strict=True)


class StudyAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=1)
    today: date
    action: Literal["complete", "skip", "defer", "restore"]


class ChapterOption(BaseModel):
    chunk_id: str
    material_id: str
    material_title: str
    heading: str


class ChapterSlot(ChapterOption):
    status: Literal["done", "skipped", "scheduled", "overflow", "paused"]
    day: date | None
    minutes: int
    deferred_until: date | None


class StudyPlanOut(BaseModel):
    revision: int
    exam_date: date
    daily_minutes: int
    time_zone: str
    paused: bool
    today: date
    refresh_at: UtcDatetime
    days_left: int
    spent_today: int
    chapters: list[ChapterSlot]


class StatsOverview(BaseModel):
    study_plan: StudyPlanOut | None = None
    subject_count: int
    material_count: int
    ready_material_count: int
    processing_material_count: int
    kp_count: int
    measured_kp_count: int
    weak_kp_count: int
    overall_mastery: float
    resume_attempt_id: str | None
    resume_training_id: str | None
    unstarted_exam_id: str | None
    exam_count: int
    attempt_count: int
    average_accuracy: float
    due_review_count: int = 0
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
TrainingSessionOut.model_rebuild()
