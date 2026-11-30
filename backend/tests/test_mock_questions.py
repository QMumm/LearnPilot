"""Offline questions must replace terms in the fact they actually cite."""

from __future__ import annotations

import json
import random
import re

import pytest

from app.services.exam_gen import _normalise_question
from app.services.llm.base import LLMRequest
from app.services.llm.contracts import GeneratedQuestion
from app.services.llm.mock import MockProvider


SOURCE = """第一章 数据结构与线性表
线性表是由相同类型元素构成的有限序列，元素之间是一对一的线性关系。
线性表的顺序存储使用一块连续内存，随机访问的时间复杂度是 O(1)，插入和删除需要移动元素。
线性表的链式存储通过指针连接节点，插入和删除只需要修改指针，时间复杂度是 O(1)。
第二章 栈与队列
栈是一种后进先出的线性表，只允许在栈顶进行插入和删除操作，典型应用是函数调用栈。
队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头，典型应用是任务调度。
循环队列可以复用数组空间，避免假溢出问题，需要区分队空与队满的判定条件。
第三章 树与二叉树
二叉树每个节点最多有两个子节点，分为左子树和右子树。
二叉搜索树要求左子树所有节点小于根节点，右子树所有节点大于根节点。
二叉搜索树的查找、插入、删除的平均时间复杂度是 O(log n)，最坏情况退化为 O(n)。
"""
FACT = "线性表是由相同类型元素构成的有限序列，元素之间是一对一的线性关系。"


def _normalise(question):
    return _normalise_question(
        GeneratedQuestion.model_validate(question), points=5, difficulty=3,
        kp_lookup={"数据结构": "kp"}, fallback_kp_ids=["kp"],
        expected_type=question["type"], chunk_ids=["chunk"],
    )


def _reconstruct_fill(question):
    cloze = question["stem"].split("\n", 1)[1]
    answers = iter(question["answer"]["blanks"])
    return re.sub(r"[＿_]{2,}", lambda _match: next(answers)[0], cloze)


def test_offline_mixed_exam_keeps_fill_answer_fact_and_explanation_consistent():
    request = LLMRequest(purpose="generate_exam", system="", user="", mock_context={
        "chunks": [{"index": 0, "text": SOURCE, "kp_names": ["数据结构"]}],
        "specs": [{"type": "single", "count": 2}, {"type": "multiple", "count": 1},
                  {"type": "truefalse", "count": 1}, {"type": "fill", "count": 1},
                  {"type": "short", "count": 1}],
        "kp_names": ["数据结构"], "seed": "smoke-regression",
    })
    result = json.loads(MockProvider().complete(request).text)
    assert len(result["questions"]) == 6
    for question in result["questions"]:
        assert _normalise(question) is not None, question
        if question["type"] == "fill":
            assert len(re.findall(r"[＿_]{2,}", question["stem"])) == len(question["answer"]["blanks"])
            fact = _reconstruct_fill(question)
            assert fact in SOURCE
            assert fact in question["explanation"]
            for candidates in question["answer"]["blanks"]:
                assert candidates[0] in fact


@pytest.mark.parametrize("qtype", ["single", "fill"])
def test_cloze_question_uses_a_term_present_in_its_selected_fact(qtype):
    provider = MockProvider()
    kwargs = {"sentence": FACT, "terms": ["进先出的线性表", "线性表"],
              "kp_name": "数据结构", "difficulty": 3}
    if qtype == "single":
        question = provider._single_question(**kwargs, term_pool=["线性表", "栈", "队列"], rng=random.Random(4))
        key = question["answer"]["value"]
        answer = next(option["text"] for option in question["options"] if option["key"] == key)
        original = question["stem"].split("\n", 1)[1].replace("＿＿＿＿", answer, 1)
    else:
        question = provider._fill_question(**kwargs)
        original = _reconstruct_fill(question)
    assert "＿＿＿＿" in question["stem"]
    assert original == FACT
    assert FACT in question["explanation"]


def test_fill_answers_follow_visual_order_when_number_precedes_term():
    question = MockProvider()._fill_question("这种结构包含 2 个指针，并且支持线性访问。", ["线性访问"], "指针", 3)
    assert _reconstruct_fill(question) == "这种结构包含 2 个指针，并且支持线性访问。"


def test_false_statement_cannot_be_an_unchanged_true_fact():
    question = MockProvider()._truefalse_question(
        FACT, ["进先出的线性表"], ["栈", "队列"], "数据结构", 3, random.Random(1),
    )
    statement = question["stem"].split("\n", 1)[1]
    assert question["answer"]["value"] is True or statement != FACT


def test_multiple_choice_never_labels_duplicate_true_facts_as_false():
    sentences = ["栈在一端插入和删除元素，因此遵循后进先出的规则。",
                 "队列分别在两端插入和删除，因此遵循先进先出的规则。"]
    question = MockProvider()._multiple_question(
        sentences, ["其它段落才出现的更长术语", "后进先出", "先进先出"],
        ["后进先出", "先进先出", "随机访问"], "数据结构", 3, random.Random(2),
    )
    assert question is not None
    options = question["options"]
    assert len({option["text"] for option in options}) == len(options)
    correct_keys = question["answer"]["values"]
    correct_texts = {option["text"] for option in options if option["key"] in correct_keys}
    wrong_texts = {option["text"] for option in options if option["key"] not in correct_keys}
    assert correct_texts == set(sentences)
    assert not correct_texts & wrong_texts


def test_multiple_choice_fails_instead_of_inventing_a_second_true_fact():
    question = MockProvider()._multiple_question(
        ["栈在一端插入和删除元素，因此遵循后进先出的规则。"],
        ["后进先出"], ["先进先出"], "数据结构", 3, random.Random(2),
    )
    assert question is None


@pytest.mark.parametrize("stem,blanks", [
    ("根据资料补全空白处（1 空）：\n" + FACT, [["线性表"]]),
    ("补全两个概念：＿＿＿＿与＿＿＿＿。", [["栈"]]),
    ("补全一个概念：＿＿＿＿。", [["栈"], ["队列"]]),
    ("补全一个概念：＿＿＿＿。", [[" "]]),
])
def test_normalisation_rejects_missing_mismatched_or_empty_blanks(stem, blanks):
    assert _normalise({"type": "fill", "stem": stem, "answer": {"blanks": blanks}}) is None


def test_normalisation_accepts_matching_visible_blank_groups():
    result = _normalise({"type": "fill", "stem": "顺序存储的访问复杂度是 ____，链式存储通过＿＿＿＿连接。",
                         "answer": {"blanks": [["O(1)"], ["指针", "链接"]]}})
    assert result is not None
    assert result["answer"] == {"blanks": [["O(1)"], ["指针", "链接"]]}
