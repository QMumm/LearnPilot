"""Review transport and validation with controlled responses, not semantic accuracy."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from app.services.exam_quality import review_exam_quality
from app.services.llm import service as llm_service
from app.services.llm.base import LLMError, LLMResult


ORIGINAL = json.loads((Path(__file__).parent / "fixtures/exam_quality_original.json").read_text(encoding="utf-8"))


class ReviewProvider:
    name = "controlled-review"
    model = "review-contract-test"

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        payload = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        return LLMResult(text=json.dumps(payload, ensure_ascii=False), provider=self.name, model=self.model)


def _service(monkeypatch, responses):
    provider = ReviewProvider(responses)
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    service = llm_service.LLMService()
    monkeypatch.setattr(service, "_log", lambda *args: None)
    return service, provider


def _review(**overrides):
    return {"checked_question_indices": list(range(7)), "issues": [], **overrides}


def test_original_seven_questions_and_sources_are_sent_together(monkeypatch):
    issues = [
        {"question_index": 4, "kind": "answer_leakage", "reason": "第5题题干给出第1、3、4题所问的队列端点规则。"},
        {"question_index": 5, "kind": "rubric_scope", "reason": "只问实现方式，却要求随机访问复杂度与插删代价。"},
    ]
    service, provider = _service(monkeypatch, [_review(issues=issues)])
    questions = deepcopy(ORIGINAL["questions"])
    for question in questions:
        question.update(kp_ids=["kp"], kp_names=["知识点"], source_chunk_ids=["source"],
                        source_indices=[0], source_quote=ORIGINAL["source_text"][:20])
    unchanged = deepcopy(questions)
    context = "[0]（数据结构资料）\n" + ORIGINAL["source_text"]
    assert review_exam_quality(service, questions, context) == issues
    assert questions == unchanged
    assert len(provider.requests) == 1
    request = provider.requests[0]
    assert request.purpose == "review_exam"
    assert context in request.user
    for index, question in enumerate(questions):
        assert json.dumps({**question, "question_index": index}, ensure_ascii=False) in request.user
    assert "仅有词语重合" in request.system
    assert "评分要点" in request.system
    assert "五类问题必须独立检查，彼此不互斥" in request.system
    assert "也必须检查 j→i" in request.system
    assert "rubric.point、rubric.keywords 和 answer.key_points" in request.system
    assert "同一道题可以分别列出多个 kind" in request.system
    assert "不要输出分析过程" in request.user


@pytest.mark.parametrize("payload", [
    {},
    _review(checked_question_indices=[]),
    _review(checked_question_indices=list(range(6))),
    _review(checked_question_indices=[0, 1, 2, 3, 4, 5, 5]),
    _review(checked_question_indices=list(range(8))),
    _review(checked_question_indices=[False, 1, 2, 3, 4, 5, 6]),
    _review(checked_question_indices=["0", 1, 2, 3, 4, 5, 6]),
    _review(issues=[{"question_index": 7, "kind": "rubric_scope", "reason": "越界"}]),
    _review(issues=[{"question_index": -1, "kind": "rubric_scope", "reason": "越界"}]),
    _review(issues=[{"question_index": 0, "kind": "unknown", "reason": "问题"}]),
    _review(issues=[{"question_index": 0, "kind": "rubric_scope", "reason": "   "}]),
    _review(issues=[{"question_index": True, "kind": "rubric_scope", "reason": "非法序号"}]),
    _review(issues=[{"question_index": 0, "kind": "rubric_scope"}]),
])
def test_incomplete_or_invalid_review_repairs_through_service_schema(monkeypatch, payload):
    service, provider = _service(monkeypatch, [payload, _review()])
    assert review_exam_quality(service, ORIGINAL["questions"], ORIGINAL["source_text"]) == []
    assert len(provider.requests) == 2
    assert "上一次输出无法通过 JSON 校验" in provider.requests[1].user


def test_unrepairable_empty_review_fails_closed(monkeypatch):
    service, provider = _service(monkeypatch, [_review(checked_question_indices=[])])
    with pytest.raises(LLMError, match="格式"):
        review_exam_quality(service, ORIGINAL["questions"], ORIGINAL["source_text"])
    assert len(provider.requests) == 2


def test_complete_no_issue_review_accepts_arbitrary_check_order(monkeypatch):
    service, _ = _service(monkeypatch, [_review(checked_question_indices=list(reversed(range(7))))])
    assert review_exam_quality(service, ORIGINAL["questions"], ORIGINAL["source_text"]) == []


@pytest.mark.parametrize("kind", ["answer_leakage", "rubric_scope", "duplicate_fact", "incorrect_answer", "ambiguous_question"])
def test_supported_issue_kinds_and_trimmed_reasons(monkeypatch, kind):
    service, _ = _service(monkeypatch, [_review(issues=[{"question_index": 0, "kind": kind, "reason": "  具体问题  "}])])
    assert review_exam_quality(service, ORIGINAL["questions"], ORIGINAL["source_text"]) == [
        {"question_index": 0, "kind": kind, "reason": "具体问题"},
    ]


def test_empty_exam_is_rejected_without_provider_call(monkeypatch):
    service, provider = _service(monkeypatch, [_review()])
    with pytest.raises(LLMError):
        review_exam_quality(service, [], ORIGINAL["source_text"])
    assert provider.requests == []


def test_coverage_validation_uses_current_paper_length(monkeypatch):
    service, provider = _service(monkeypatch, [_review(), {"checked_question_indices": [0], "issues": []}])
    assert review_exam_quality(service, ORIGINAL["questions"][:1], ORIGINAL["source_text"]) == []
    assert len(provider.requests) == 2


def test_provider_failure_is_propagated_instead_of_becoming_a_clean_review(monkeypatch):
    service, provider = _service(monkeypatch, [_review()])

    def fail(_request):
        raise LLMError("review service unavailable")

    monkeypatch.setattr(provider, "complete", fail)
    with pytest.raises(LLMError, match="review service unavailable"):
        review_exam_quality(service, ORIGINAL["questions"], ORIGINAL["source_text"])


@pytest.mark.parametrize("oversized_field", ["context", "answer", "rubric"])
def test_oversized_complete_review_is_rejected_before_provider_call(monkeypatch, oversized_field):
    service, provider = _service(monkeypatch, [_review()])
    questions = deepcopy(ORIGINAL["questions"])
    context = ORIGINAL["source_text"]
    oversized_text = "完整内容不得截断" * 10_000
    if oversized_field == "context":
        context = oversized_text
    elif oversized_field == "answer":
        questions[0]["answer"] = {"model_answer": oversized_text, "key_points": ["正确要点"]}
    else:
        questions[0]["rubric"] = [{"point": "评分点", "weight": 1, "keywords": [oversized_text]}]
    unchanged = deepcopy(questions)
    with pytest.raises(LLMError, match="输入过长"):
        review_exam_quality(service, questions, context)
    assert provider.requests == []
    assert questions == unchanged


def test_review_budget_counts_context_and_paper_together(monkeypatch):
    service, provider = _service(monkeypatch, [_review()])
    questions = deepcopy(ORIGINAL["questions"])
    questions[0]["answer"] = {"model_answer": "答" * 25_000}
    with pytest.raises(LLMError, match="输入过长"):
        review_exam_quality(service, questions, "原" * 40_000)
    assert provider.requests == []


def test_review_budget_counts_serialized_json_escaping(monkeypatch):
    service, provider = _service(monkeypatch, [_review()])
    questions = deepcopy(ORIGINAL["questions"])
    # The raw value fits, but its complete JSON representation exceeds the
    # limit. Estimating from visible stems alone would miss this case.
    questions[0]["answer"] = {"model_answer": "\\" * 32_000}
    with pytest.raises(LLMError, match="输入过长"):
        review_exam_quality(service, questions, ORIGINAL["source_text"])
    assert provider.requests == []
