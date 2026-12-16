"""Malformed training questions must be repaired before they can affect learning."""

from copy import deepcopy

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.db import db_session
from app.models import Mastery, TrainingItem, TrainingSession
from app.public_errors import MODEL_OUTPUT_PUBLIC_ERROR
from app.services import training
from app.services.llm import service as llm_service
from app.services.llm.contracts import TrainingItemSpec
from app.services.retrieval import RetrievedChunk, build_context, context_chunks
from test_training_plan import EXPLAIN, QUIZ, PlanProvider, _create, _finish, training_source


SINGLE = {
    "stage": "variant", "type": "single", "stem": "以下哪一项描述栈？",
    "options": [{"key": key, "text": text} for key, text in zip("ABCD", ["后进先出", "先进先出", "随机访问", "树形结构"])],
    "answer": {"value": "A"},
}


def _single(**overrides):
    return {**deepcopy(SINGLE), **overrides}


INVALID_ITEMS = [
    _single(stem="  "),
    _single(answer={}),
    _single(answer={"value": "Z"}),
    _single(options=SINGLE["options"][:3]),
    _single(options=[{"key": "A", "text": str(index)} for index in range(4)]),
    _single(options=[{"key": key, "text": "同一选项"} for key in "ABCD"]),
    _single(type="multiple", answer={"values": ["A", "Z"]}),
    _single(type="multiple", answer={"values": "AB"}),
    {**QUIZ, "answer": {}},
    {**QUIZ, "answer": {"value": "不确定"}},
    {"stage": "variant", "type": "fill", "stem": "栈遵循何种原则？", "answer": {"blanks": [["后进先出"]]}},
    {"stage": "variant", "type": "fill", "stem": "栈遵循＿＿原则。", "answer": {"blanks": [[]]}},
    {"stage": "variant", "type": "fill", "stem": "栈遵循＿＿原则。", "answer": {"blanks": [[None]]}},
    {"stage": "variant", "type": "fill", "stem": "栈遵循＿＿原则。", "answer": {"blanks": [[False]]}},
    {"stage": "variant", "type": "short", "stem": "请简述栈的特点。", "answer": {}},
    {"stage": "variant", "type": "calc", "stem": "请计算栈的容量。", "answer": {"key_points": "不是数组"}},
]


@pytest.mark.parametrize("payload", INVALID_ITEMS)
def test_training_item_contract_rejects_ungradable_questions(payload):
    with pytest.raises(ValidationError):
        TrainingItemSpec.model_validate(payload)


def test_bad_question_repairs_before_training_is_persisted(client, training_source, monkeypatch):
    provider = PlanProvider([{"items": [EXPLAIN, {**QUIZ, "answer": {}}]}, {"items": [EXPLAIN, QUIZ]}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    train = _create(client, training_source)
    assert train["status"] == "active"
    assert len(provider.requests) == 2
    assert "判断题" in provider.requests[1].user
    _finish(client, train)
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == training_source[1]))
        assert mastery.attempts == mastery.correct == 1


def test_unrepairable_question_has_no_items_or_mastery_and_can_retry(client, training_source, monkeypatch):
    provider = PlanProvider([{"items": [EXPLAIN, _single(answer={"value": "Z"})]}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    train = _create(client, training_source)
    assert train["status"] == "failed"
    assert train["error"] == MODEL_OUTPUT_PUBLIC_ERROR
    with db_session() as session:
        assert "单选题" in session.get(TrainingSession, train["id"]).error
        assert session.scalar(select(TrainingItem).where(TrainingItem.session_id == train["id"])) is None
        assert session.scalar(select(Mastery).where(Mastery.kp_id == training_source[1])) is None
    job = client.get("/api/jobs/latest", params={"kind": "training_plan", "ref_id": train["id"]}).json()
    assert job["status"] == "failed"
    provider.plans = [{"items": [EXPLAIN, QUIZ]}]
    assert client.post(f"/api/jobs/{job['id']}/retry").json()["status"] == "succeeded"
    recovered = client.get(f"/api/training/sessions/{train['id']}").json()
    _finish(client, recovered)


def test_training_contract_normalizes_answers_without_inventing_them():
    item = TrainingItemSpec.model_validate(_single(
        options=[{"key": key, "text": option["text"]} for key, option in zip([" one ", "two", "three", "four"], SINGLE["options"])],
        answer={"value": " TWO "},
    ))
    assert [option.key for option in item.options] == list("ABCD")
    assert item.answer == {"value": "B"}
    item = TrainingItemSpec.model_validate({**QUIZ, "answer": {"value": " false "}})
    assert item.answer == {"value": False}
    item = TrainingItemSpec.model_validate({
        "stage": "variant", "type": "fill", "stem": "栈遵循＿＿原则。", "answer": {"blanks": ["后进先出"]},
    })
    assert item.answer == {"blanks": [["后进先出"]]}
    item = TrainingItemSpec.model_validate({
        "stage": "variant", "type": "fill", "stem": "空栈的元素数为＿＿。", "answer": {"blanks": [[0]]},
    })
    assert item.answer == {"blanks": [["0"]]}


def test_training_uses_the_same_bounded_target_sources_for_real_and_mock(client, training_source, monkeypatch):
    chunks = [RetrievedChunk(str(index), "material", "title", index, f"段落-{index}", f"section-{index}:" + "原文" * 1000)
              for index in range(12)]
    searches = []

    def search(*args, **kwargs):
        searches.append(kwargs)
        return chunks

    monkeypatch.setattr(training, "search_chunks", search)
    provider = PlanProvider([{"items": [EXPLAIN, QUIZ]}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    assert _create(client, training_source)["status"] == "active"
    assert searches[0]["strict_kp"] is True
    assert searches[0]["kp_ids"] == [training_source[1]]
    visible = context_chunks(chunks, budget=7000)
    request = provider.requests[0]
    assert len(visible) < len(chunks)
    assert [chunk["text"] for chunk in request.mock_context["chunks"]] == [chunk.text for chunk in visible]
    assert build_context(visible, budget=7000) in request.user
    assert f"section-{len(visible)}:" not in request.user
