"""Objective grading rules and JSON repair."""

from __future__ import annotations

import pytest

from app.services.grading import grade_objective_parts
from app.services.llm.service import extract_json


def test_single_choice_grading() -> None:
    correct, score, feedback = grade_objective_parts(
        qtype="single", points=5, answer={"value": "B"}, response={"value": "b"}
    )
    assert correct is True
    assert score == 5
    assert feedback["verdict"] == "正确"

    correct, score, _ = grade_objective_parts(
        qtype="single", points=5, answer={"value": "B"}, response={"value": "C"}
    )
    assert correct is False
    assert score == 0


def test_multiple_choice_requires_exact_set() -> None:
    answer = {"values": ["A", "C"]}
    assert grade_objective_parts(qtype="multiple", points=6, answer=answer, response={"values": ["C", "A"]})[0]
    correct, score, feedback = grade_objective_parts(
        qtype="multiple", points=6, answer=answer, response={"values": ["A"]}
    )
    assert correct is False
    assert score == 0
    assert "不全" in feedback["detail"]

    correct, _, feedback = grade_objective_parts(
        qtype="multiple", points=6, answer=answer, response={"values": ["A", "C", "D"]}
    )
    assert correct is False
    assert "错误选项" in feedback["detail"]


def test_truefalse_accepts_text_input() -> None:
    correct, score, _ = grade_objective_parts(
        qtype="truefalse", points=3, answer={"value": False}, response={"value": "错误"}
    )
    assert correct is True
    assert score == 3


def test_fill_grading_awards_partial_credit() -> None:
    answer = {"blanks": [["后进先出", "LIFO"], ["先进先出"]]}
    correct, score, feedback = grade_objective_parts(
        qtype="fill",
        points=4,
        answer=answer,
        response={"blanks": ["后进先出", "随机"]},
    )
    assert correct is False
    assert score == 2
    assert "1/2" in feedback["detail"]

    correct, score, _ = grade_objective_parts(
        qtype="fill",
        points=4,
        answer=answer,
        response={"blanks": ["后 进 先 出", "先进先出"]},
    )
    assert correct is True
    assert score == 4


def test_fill_accepts_synonym_and_embedded_text() -> None:
    answer = {"blanks": [["哈希表"]]}
    correct, _, _ = grade_objective_parts(
        qtype="fill", points=2, answer=answer, response={"blanks": ["这里应当填哈希表结构"]}
    )
    assert correct is True


def test_extract_json_handles_fences_and_trailing_commas() -> None:
    assert extract_json('```json\n{"a": 1,}\n```') == {"a": 1}
    assert extract_json('好的，结果如下：{"a": [1, 2,], "b": "x"} 希望有帮助') == {
        "a": [1, 2],
        "b": "x",
    }
    assert extract_json('[{"a": 1}]') == [{"a": 1}]


def test_extract_json_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        extract_json("完全没有 JSON 的回复")
    with pytest.raises(ValueError):
        extract_json("")
