"""Structured-output contracts. Every AI task returns one of these models."""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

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
    source_indices: list[int] = Field(default_factory=list)
    source_quote: str = ""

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
    score: float = Field(default=0.0, allow_inf_nan=False)
    rubric_hits: list[RubricHit] = Field(default_factory=list)
    strengths: str = ""
    gaps: str = ""
    comment: str = ""
    error_tag: str = ""
    confidence: float = Field(default=0.75, allow_inf_nan=False)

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

    @model_validator(mode="after")
    def _gradable_item(self) -> TrainingItemSpec:
        if self.stage == "explain":
            if self.content is None or not any(
                text.strip() for text in (self.content.concept, self.content.why_wrong, self.content.example)
            ):
                raise ValueError("讲解项必须包含可阅读的 content 内容")
            return self
        self.stem = self.stem.strip()
        if not self.stem:
            raise ValueError("训练练习必须包含非空题干")
        if any(not math.isfinite(point.weight) or point.weight <= 0 for point in self.rubric):
            raise ValueError("评分要点权重必须为有限正数")

        if self.type in {"single", "multiple"}:
            keys = [option.key.strip().upper() for option in self.options]
            texts = [option.text.strip() for option in self.options]
            if (len(keys) != 4 or any(not key for key in keys) or len(set(keys)) != 4
                    or any(not text for text in texts)
                    or len({re.sub(r"\s+", "", text).casefold() for text in texts}) != 4):
                raise ValueError("选择题必须包含四个标识与内容均不重复的非空选项")
            mapping = dict(zip(keys, "ABCD"))
            if self.type == "single":
                value = self.answer.get("value")
                if not isinstance(value, str) or value.strip().upper() not in mapping:
                    raise ValueError("单选题答案必须指向一个已有选项")
                self.answer = {"value": mapping[value.strip().upper()]}
            else:
                values = self.answer.get("values")
                if (not isinstance(values, list) or any(
                    not isinstance(value, str) or value.strip().upper() not in mapping for value in values
                )):
                    raise ValueError("多选题答案必须是已有选项标识组成的数组")
                mapped = {mapping[value.strip().upper()] for value in values}
                if not 2 <= len(mapped) < 4:
                    raise ValueError("多选题必须包含两个或三个正确选项")
                self.answer = {"values": sorted(mapped)}
            self.options = [GeneratedOption(key=key, text=text) for key, text in zip("ABCD", texts)]
        elif self.type == "truefalse":
            value = self.answer.get("value")
            if isinstance(value, str):
                normalized = value.strip().lower()
                if normalized in {"true", "t", "正确", "对", "是", "1"}:
                    value = True
                elif normalized in {"false", "f", "错误", "错", "否", "0"}:
                    value = False
            if not isinstance(value, bool):
                raise ValueError("判断题必须包含明确的布尔答案")
            self.answer = {"value": value}
            self.options = [GeneratedOption(key="T", text="正确"), GeneratedOption(key="F", text="错误")]
        elif self.type == "fill":
            raw = self.answer.get("blanks", self.answer.get("values"))
            if isinstance(raw, str):
                raw = [raw]
            if not isinstance(raw, list) or not raw:
                raise ValueError("填空题必须包含非空答案数组")
            blanks = []
            for blank in raw:
                candidates = [blank] if isinstance(blank, (str, int, float)) else blank
                if (not isinstance(candidates, list) or not candidates or any(
                    isinstance(candidate, bool)
                    or not isinstance(candidate, (str, int, float))
                    or (isinstance(candidate, float) and not math.isfinite(candidate))
                    or not str(candidate).strip() for candidate in candidates
                )):
                    raise ValueError("填空题每个空必须包含非空文本答案")
                blanks.append([str(candidate).strip() for candidate in candidates])
            if len(re.findall(r"[＿_]{2,}", self.stem)) != len(blanks):
                raise ValueError("填空题题干的可填写空数必须与答案数量一致")
            self.answer = {"blanks": blanks}
            self.options = []
        else:
            model_answer = self.answer.get("model_answer", self.answer.get("value", ""))
            key_points = self.answer.get("key_points", [])
            if (not isinstance(model_answer, str) or not isinstance(key_points, list)
                    or any(not isinstance(point, str) or not point.strip() for point in key_points)):
                raise ValueError("主观题参考答案必须是文本，评分要点必须是非空文本数组")
            if not model_answer.strip() and not key_points:
                raise ValueError("主观题必须包含参考答案或评分要点")
            self.answer = {"model_answer": model_answer.strip(), "key_points": [point.strip() for point in key_points]}
            self.options = []
        return self


class TrainingPlan(BaseModel):
    focus: str = ""
    items: list[TrainingItemSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _has_practice(self) -> TrainingPlan:
        if not any(item.stage != "explain" for item in self.items):
            raise ValueError("训练计划必须包含至少一道 variant 或 drill 练习题，不能只有讲解")
        return self


class TrainingSummary(BaseModel):
    verdict: str = ""
    mastered: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    encouragement: str = ""


class ExamQualityIssue(BaseModel):
    model_config = {"extra": "forbid"}

    question_index: int = Field(ge=0, strict=True)
    kind: Literal["answer_leakage", "rubric_scope", "duplicate_fact", "incorrect_answer", "ambiguous_question"]
    reason: str

    @field_validator("reason")
    @classmethod
    def _nonempty_reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("审查问题必须说明具体原因")
        return value


class ExamQualityReview(BaseModel):
    model_config = {"extra": "forbid"}

    checked_question_indices: list[int]
    issues: list[ExamQualityIssue]

    @field_validator("checked_question_indices", mode="before")
    @classmethod
    def _explicit_indices(cls, value):
        if not isinstance(value, list) or any(type(index) is not int for index in value):
            raise ValueError("checked_question_indices 必须是从 0 起的整数数组")
        return value


class RubricScopeDecision(BaseModel):
    model_config = {"extra": "forbid"}

    criterion_id: int = Field(ge=0, strict=True)
    scope: Literal["required", "extra", "mixed"]
    stem_quote: str
    extra_quotes: list[str]
    reason: str

    @field_validator("stem_quote", "reason")
    @classmethod
    def _trim_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("extra_quotes")
    @classmethod
    def _nonempty_extra_quotes(cls, value: list[str]) -> list[str]:
        if any(not quote.strip() for quote in value):
            raise ValueError("额外得分要求的引用不能为空")
        return [quote.strip() for quote in value]

    @model_validator(mode="after")
    def _consistent_evidence(self) -> RubricScopeDecision:
        if not self.reason:
            raise ValueError("评分范围判断必须说明具体原因")
        if self.scope == "required":
            if not self.stem_quote or self.extra_quotes:
                raise ValueError("required 必须引用对应提问且不得列出额外要求")
        elif self.scope == "extra":
            if self.stem_quote or not self.extra_quotes:
                raise ValueError("extra 不得引用对应提问，必须引用额外要求")
        elif not self.stem_quote or not self.extra_quotes:
            raise ValueError("mixed 必须同时引用对应提问与额外要求")
        return self


class RubricScopeReview(BaseModel):
    model_config = {"extra": "forbid"}

    decisions: list[RubricScopeDecision]
