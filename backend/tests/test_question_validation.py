"""Question validation rejects malformed model structures with safe diagnostics."""

import json

import pytest

from app.services.question_validation import REJECTION_REASONS, normalise_question
from app.services.llm.contracts import GeneratedQuestion


def _question(qtype="short", **changes):
    data = {"type": qtype, "stem": "请依据资料解释栈的访问规则。",
            "answer": {"model_answer": "栈遵循后进先出。", "key_points": ["后进先出"]}}
    data.update(changes)
    return GeneratedQuestion.model_validate(data)


def _normalise(question, **changes):
    options = {"points": 5, "difficulty": 3, "kp_lookup": {"栈": "kp"},
               "fallback_kp_ids": ["kp"], "expected_type": question.type,
               "chunk_ids": ["source"]}
    options.update(changes)
    return normalise_question(question, **options)


@pytest.mark.parametrize("key_points", [1, True, {"private-answer": "content"}, "后进先出", [1], [["后进先出"]]])
def test_malformed_key_points_are_rejected_instead_of_crashing_or_becoming_answers(key_points):
    assert _normalise(_question(answer={"key_points": key_points})) is None


@pytest.mark.parametrize("blanks", [1, True, {"private-answer": ["value"]}, [1], [[None]], [[False]], [[{}]], [[["nested"]]]])
def test_malformed_fill_containers_are_rejected(blanks):
    assert _normalise(_question("fill", stem="栈遵循＿＿的访问规则。", answer={"blanks": blanks})) is None


@pytest.mark.parametrize("weight", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_rubric_weight_is_rejected_before_json_persistence(weight):
    question = _question(rubric=[{"point": "访问规则", "weight": weight, "keywords": []}])
    item = _normalise(question)
    if item is not None:
        json.dumps(item, allow_nan=False)
    assert item is None


def _single(qtype="single", **changes):
    data = {"type": qtype, "stem": "请依据资料选择正确的访问规则。",
            "options": [{"key": key, "text": text} for key, text in zip("ABCD", ["后进先出", "先进先出", "随机访问", "顺序遍历"])],
            "answer": {"value": "A"} if qtype == "single" else {"values": ["A", "B"]}}
    data.update(changes)
    return GeneratedQuestion.model_validate(data)


REJECTION_CASES = [
    (_single(), {"expected_type": "multiple"}, "type_mismatch"),
    (_single(stem="短题干"), {}, "stem_too_short"),
    (_single(options=[]), {}, "option_count_invalid"),
    (_single(options=[{"key": "A", "text": str(index)} for index in range(4)]), {}, "option_keys_duplicate"),
    (_single(options=[{"key": key, "text": "相同内容"} for key in "ABCD"]), {}, "option_texts_duplicate"),
    (_single(options=[{"key": key, "text": "长" * 201 + key} for key in "ABCD"]), {}, "option_texts_truncated_duplicate"),
    (_single(answer={"value": "PRIVATE-ANSWER"}), {}, "single_answer_invalid"),
    (_single("multiple", answer={"values": 1}), {}, "multiple_answer_invalid"),
    (_single("multiple", answer={"values": ["A"]}), {}, "multiple_answer_count_invalid"),
    (_question("truefalse", answer={"value": "PRIVATE-ANSWER"}), {}, "truefalse_answer_invalid"),
    (_question("fill", stem="填入＿＿的概念。", answer={"blanks": 1}), {}, "fill_answer_invalid"),
    (_question("fill", stem="没有可见空位的题干。", answer={"blanks": [["PRIVATE-ANSWER"]]}), {}, "fill_blank_count_mismatch"),
    (_question(answer={"key_points": {"PRIVATE-ANSWER": 1}}), {}, "subjective_key_points_invalid"),
    (_question(answer={}), {}, "subjective_answer_missing"),
    (_question(rubric=[{"point": "PRIVATE-ANSWER", "weight": float("inf")}]), {}, "rubric_weight_invalid"),
    (_single(kp_names=["PRIVATE-ANSWER"]), {"require_evidence": True}, "knowledge_point_unknown"),
    (_single(source_indices=[2]), {"source_chunks": [{"text": "当前可见资料内容。"}]}, "source_index_invalid"),
    (_single(), {"require_evidence": True}, "source_evidence_missing"),
    (_single(source_indices=[0], source_quote="PRIVATE-ANSWER"),
     {"require_evidence": True, "source_chunks": [{"text": "当前可见资料内容。"}]}, "source_quote_mismatch"),
]


@pytest.mark.parametrize("question, options, code", REJECTION_CASES, ids=[case[2] for case in REJECTION_CASES])
def test_each_rejection_has_a_stable_code_reason_and_caller_index(question, options, code):
    diagnostics = []
    assert _normalise(question, **options, rejections=diagnostics, question_index=7) is None
    assert diagnostics == [{"code": code, "reason": REJECTION_REASONS[code], "question_index": 7}]
    assert "PRIVATE-ANSWER" not in json.dumps(diagnostics, ensure_ascii=False)
    assert _normalise(question, **options) is None


def test_rejection_cases_cover_every_published_code():
    assert {case[2] for case in REJECTION_CASES} == set(REJECTION_REASONS)


@pytest.mark.parametrize("question, expected_answer", [
    (_single(options=[{"key": key, "text": text} for key, text in zip([" ONE ", "two", "three", "four"],
                                                                 ["后进先出", "先进先出", "随机访问", "顺序遍历"])],
             answer={"value": " TWO "}), {"value": "B"}),
    (_single("multiple", answer={"values": ["B", "A", "B"]}), {"values": ["A", "B"]}),
    (_question("truefalse", answer={"value": " false "}), {"value": False}),
    (_question("fill", stem="栈初始有＿＿个元素。", answer={"blanks": [[0, "零", 0.0]]}),
     {"blanks": [["0", "零", "0.0"]]}),
    (_question("short", answer={"model_answer": "按后进先出原则访问。"}),
     {"model_answer": "按后进先出原则访问。", "key_points": ["按后进先出原则访问。"]}),
    (_question("calc", answer={"key_points": ["第一步", "第二步"]}),
     {"model_answer": "第一步；第二步", "key_points": ["第一步", "第二步"]}),
])
def test_six_question_types_keep_existing_normalisation(question, expected_answer):
    diagnostics = []
    item = _normalise(question, rejections=diagnostics)
    assert item is not None
    assert item["type"] == question.type
    assert item["answer"] == expected_answer
    assert item["points"] == 5
    assert item["difficulty"] == 3
    assert item["kp_ids"] == ["kp"]
    assert item["source_chunk_ids"] == ["source"]
    assert item["explanation"] == "见参考答案。"
    assert diagnostics == []
    json.dumps(item, allow_nan=False)


def test_citations_and_rubric_weights_keep_existing_normalisation():
    question = _question(
        source_indices=[1, 1], source_quote="栈遵循后进先出的规则。", kp_names=["栈", "栈"],
        rubric=[{"point": "第一步", "weight": 2}, {"point": "第二步", "weight": 3}],
    )
    item = _normalise(question, chunk_ids=["other", "source"],
                      source_chunks=[{"text": "其他资料。"}, {"text": "栈遵循后进先出的规则。"}],
                      require_evidence=True)
    assert item["source_chunk_ids"] == ["source"]
    assert item["kp_ids"] == ["kp"]
    assert [point["weight"] for point in item["rubric"]] == [0.4, 0.6]


def test_overflowed_rubric_total_is_rejected():
    diagnostics = []
    question = _question(rubric=[{"point": "第一步", "weight": 1e308}, {"point": "第二步", "weight": 1e308}])
    assert _normalise(question, rejections=diagnostics) is None
    assert diagnostics[0]["code"] == "rubric_weight_invalid"
