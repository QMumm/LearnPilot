"""Criterion coverage and evidence contracts, not model semantic accuracy."""

from copy import deepcopy
import json

import pytest

from app.services.rubric_quality import review_rubric_scope
from app.services.llm import service as llm_service
from app.services.llm.base import LLMError, LLMResult


QUESTION = {
    "type": "short", "stem": "比较顺序存储与链式存储的实现方式。",
    "rubric": [{"point": "连续内存", "weight": 1, "keywords": ["连续内存"]}],
    "answer": {"key_points": ["连续内存"], "model_answer": "不应传给审查的完整参考答案"},
    "explanation": "不应传给审查的解析", "source_quote": "不应传给审查的原文",
}


def decision(criterion_id=0, scope="required", stem_quote="实现方式", extra_quotes=None, reason="属于所问实现方式"):
    return {"criterion_id": criterion_id, "scope": scope, "stem_quote": stem_quote,
            "extra_quotes": extra_quotes or [], "reason": reason}


class ScopeProvider:
    name = "controlled-scope"
    model = "scope-contract-test"

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        if callable(response):
            response = response(request)
        return LLMResult(text=json.dumps(response, ensure_ascii=False), provider=self.name, model=self.model)


def service(monkeypatch, responses):
    provider = ScopeProvider(responses)
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    result = llm_service.LLMService()
    monkeypatch.setattr(result, "_log", lambda *args: None)
    return result, provider


def test_required_criterion_is_deduplicated_and_only_stem_and_requirements_are_sent(monkeypatch):
    instance, provider = service(monkeypatch, [{"decisions": [decision()]}])
    questions = [deepcopy(QUESTION)]
    unchanged = deepcopy(questions)
    assert review_rubric_scope(instance, questions) == []
    assert questions == unchanged
    assert len(provider.requests) == 1
    request = provider.requests[0]
    assert request.purpose == "review_rubric_scope" and request.max_tokens == 4096
    assert "连续内存" in request.user and QUESTION["stem"] in request.user
    assert all(text not in request.user for text in [QUESTION["answer"]["model_answer"], QUESTION["explanation"], QUESTION["source_quote"]])
    assert all(source in request.user for source in ["rubric[0].point", "rubric[0].keywords[0]", "answer.key_points[0]"])


def test_objective_questions_do_not_call_provider_even_if_they_contain_rubrics(monkeypatch):
    instance, provider = service(monkeypatch, [RuntimeError("must not call")])
    assert review_rubric_scope(instance, [{**QUESTION, "type": "single"}]) == []
    assert provider.requests == []


@pytest.mark.parametrize("payload", [
    {}, {"decisions": []}, {"checked_question_indices": [0], "issues": []},
    {"decisions": [decision(criterion_id=True)]},
    {"decisions": [decision(criterion_id="0")]},
    {"decisions": [decision(criterion_id=0.0)]},
    {"decisions": [decision(criterion_id=-1)]},
    {"decisions": [decision(criterion_id=1)]},
    {"decisions": [decision(), decision()]},
    {"decisions": [decision(scope="unknown")]},
    {"decisions": [decision(stem_quote="不存在的题干引用")]},
    {"decisions": [decision(stem_quote="")]},
    {"decisions": [decision(extra_quotes=["连续内存"])]},
    {"decisions": [decision(scope="extra", stem_quote="", extra_quotes=[])]},
    {"decisions": [decision(scope="extra", extra_quotes=["连续内存"])]},
    {"decisions": [decision(scope="extra", stem_quote="", extra_quotes=["不存在的要求"])]},
    {"decisions": [decision(scope="mixed", extra_quotes=[])]},
    {"decisions": [decision(scope="mixed", stem_quote="", extra_quotes=["连续内存"])]},
    {"decisions": [decision(reason=" ")]},
])
def test_invalid_or_incomplete_review_fails_closed_after_schema_retry(monkeypatch, payload):
    instance, provider = service(monkeypatch, [payload])
    with pytest.raises(LLMError, match="格式"):
        review_rubric_scope(instance, [QUESTION])
    assert len(provider.requests) == 2


def test_invalid_first_response_is_repaired_to_complete_evidence(monkeypatch):
    instance, provider = service(monkeypatch, [{"decisions": []}, {"decisions": [decision()]}])
    assert review_rubric_scope(instance, [QUESTION]) == []
    assert len(provider.requests) == 2
    assert "上一次输出无法通过 JSON 校验" in provider.requests[1].user


def test_mixed_point_and_extra_keyword_are_both_inspected_and_merged(monkeypatch):
    question = deepcopy(QUESTION)
    question["rubric"] = [{"point": "连续内存，随机访问O(1)", "keywords": ["O(1)"]}]
    question["answer"]["key_points"] = ["连续内存，随机访问O(1)"]
    instance, _ = service(monkeypatch, [{"decisions": [
        decision(scope="mixed", extra_quotes=["随机访问O(1)"], reason="实现方式不要求访问复杂度"),
        decision(criterion_id=1, scope="extra", stem_quote="", extra_quotes=["O(1)"], reason="未问访问复杂度"),
    ]}])
    issues = review_rubric_scope(instance, [{"type": "single", "stem": "客观题"}, question])
    assert len(issues) == 1
    assert issues[0]["question_index"] == 1 and issues[0]["kind"] == "rubric_scope"
    assert "随机访问O(1)" in issues[0]["reason"]
    assert "rubric[0].keywords[0]" in issues[0]["reason"]


def test_provider_failure_does_not_become_a_clean_review(monkeypatch):
    instance, provider = service(monkeypatch, [LLMError("scope service unavailable")])
    with pytest.raises(LLMError, match="scope service unavailable"):
        review_rubric_scope(instance, [QUESTION])
    assert len(provider.requests) == 1


def test_criteria_ids_are_global_across_batches_and_questions(monkeypatch):
    class PlannedService:
        def __init__(self):
            self.calls = []

        def generate(self, **kwargs):
            self.calls.append(kwargs)
            criteria = json.loads(kwargs["criteria"])
            return kwargs["schema"].model_validate({"decisions": [
                decision(criterion_id=item["criterion_id"]) for item in reversed(criteria)
            ]})

    instance = PlannedService()
    question = {**QUESTION, "rubric": [], "answer": {"key_points": [f"实现细节{index}" for index in range(17)]}}
    assert review_rubric_scope(instance, [question, deepcopy(QUESTION)]) == []
    ids = [[item["criterion_id"] for item in json.loads(call["criteria"])] for call in instance.calls]
    assert ids == [list(range(16)), [16, 17]]
    assert all(len(batch) <= 16 for batch in ids)


def test_more_than_160_requirements_are_rejected_without_any_model_call(monkeypatch):
    instance, provider = service(monkeypatch, [RuntimeError("must not call")])
    question = {**QUESTION, "rubric": [], "answer": {"key_points": [f"实现细节{index}" for index in range(161)]}}
    with pytest.raises(LLMError, match="160"):
        review_rubric_scope(instance, [question])
    assert provider.requests == []


def test_all_batch_input_budgets_are_checked_before_the_first_model_call(monkeypatch):
    instance, provider = service(monkeypatch, [RuntimeError("must not call")])
    question = {**QUESTION, "rubric": [], "answer": {"key_points": [f"实现细节{index}" for index in range(16)]}}
    oversized_later_question = {**QUESTION, "stem": "原" * 70_000}
    with pytest.raises(LLMError, match="输入过长"):
        review_rubric_scope(instance, [question, oversized_later_question])
    assert provider.requests == []


def test_160_criteria_are_all_reviewed_in_ten_complete_batches():
    class PlannedService:
        def __init__(self):
            self.checked = []

        def generate(self, **kwargs):
            criteria = json.loads(kwargs["criteria"])
            self.checked.extend(item["criterion_id"] for item in criteria)
            assert len(criteria) <= 16
            return kwargs["schema"].model_validate({"decisions": [
                decision(criterion_id=item["criterion_id"]) for item in criteria
            ]})

    instance = PlannedService()
    question = {**QUESTION, "rubric": [], "answer": {"key_points": [f"实现细节{index}" for index in range(160)]}}
    assert review_rubric_scope(instance, [question]) == []
    assert instance.checked == list(range(160))


def test_quote_from_a_different_question_is_not_valid_evidence(monkeypatch):
    second_question = {**QUESTION, "stem": "说明节点的连接方式。"}
    instance, provider = service(monkeypatch, [{"decisions": [
        decision(), decision(criterion_id=1),
    ]}])
    with pytest.raises(LLMError, match="格式"):
        review_rubric_scope(instance, [QUESTION, second_question])
    assert len(provider.requests) == 2


def test_oversized_criterion_is_rejected_without_provider_call(monkeypatch):
    instance, provider = service(monkeypatch, [RuntimeError("must not call")])
    question = {**QUESTION, "rubric": [], "answer": {"key_points": ["长" * 65_000]}}
    with pytest.raises(LLMError, match="输入过长"):
        review_rubric_scope(instance, [question])
    assert provider.requests == []


def test_output_budget_keeps_coverage_and_repairs_instead_of_truncating(monkeypatch):
    instance, provider = service(monkeypatch, [
        {"decisions": [decision(reason="过长原因" * 2000)]},
        {"decisions": [decision()]},
    ])
    assert review_rubric_scope(instance, [QUESTION]) == []
    assert len(provider.requests) == 2


def test_criteria_are_not_deduplicated_across_questions(monkeypatch):
    instance, provider = service(monkeypatch, [{"decisions": [decision(), decision(criterion_id=1)]}])
    assert review_rubric_scope(instance, [QUESTION, deepcopy(QUESTION)]) == []
    assert '"criterion_id": 1' in provider.requests[0].user
    assert '"question_index": 1' in provider.requests[0].user
