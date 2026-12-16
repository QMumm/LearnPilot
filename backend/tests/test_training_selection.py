"""Explicit training targets stay intact; invalid selections never become defaults."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.db import db_session
from app.models import Job, KnowledgePoint, Mastery, Subject, TrainingSession
from app.services import jobs


@pytest.fixture
def selection_source(client, monkeypatch):
    # Creation and selection are verified without generating a model plan.
    monkeypatch.setattr(jobs.runner, "dispatch_staged", lambda *_: None)
    with db_session() as session:
        subject = Subject(name=f"选择范围-{uuid4().hex}")
        other = Subject(name=f"其他选择范围-{uuid4().hex}")
        session.add_all([subject, other])
        session.flush()
        points = [KnowledgePoint(subject_id=subject.id, name=f"选择知识点-{index}", importance=0.2 + index / 10)
                  for index in range(5)]
        foreign = KnowledgePoint(subject_id=other.id, name="其他空间的知识点")
        session.add_all([*points, foreign])
        session.flush()
        data = {"subject_id": subject.id, "other_id": other.id,
                "kp_ids": [kp.id for kp in points], "foreign_id": foreign.id}
    yield data
    with db_session() as session:
        train_ids = list(session.scalars(select(TrainingSession.id).where(
            TrainingSession.subject_id == data["subject_id"],
        )))
        for job in session.scalars(select(Job).where(Job.ref_id.in_(train_ids))):
            session.delete(job)
        session.delete(session.get(Subject, data["subject_id"]))
        session.delete(session.get(Subject, data["other_id"]))


def _create(client, source, ids):
    return client.post("/api/training/sessions", json={"subject_id": source["subject_id"], "kp_ids": ids})


def test_four_explicit_targets_are_all_retained_in_order(client, selection_source):
    ids = selection_source["kp_ids"]
    requested = [ids[3], ids[0], ids[4], ids[1]]
    response = _create(client, selection_source, requested)
    assert response.status_code == 201, response.text
    assert response.json()["target_kp_ids"] == requested
    assert response.json()["target_kp_names"] == ["选择知识点-3", "选择知识点-0", "选择知识点-4", "选择知识点-1"]
    with db_session() as session:
        assert session.get(TrainingSession, response.json()["id"]).target_kp_ids_json == requested


def test_explicit_targets_are_deduplicated_before_the_limit_without_reordering(client, selection_source):
    ids = selection_source["kp_ids"]
    requested = [ids[3], ids[0], ids[3], ids[4], ids[1], ids[0]]
    response = _create(client, selection_source, requested)
    assert response.status_code == 201, response.text
    assert response.json()["target_kp_ids"] == [ids[3], ids[0], ids[4], ids[1]]


@pytest.mark.parametrize("kind", ["missing", "foreign", "mixed"])
def test_invalid_explicit_targets_are_rejected_without_training_or_job(client, selection_source, kind):
    ids = selection_source["kp_ids"]
    requested = {"missing": ["missing-knowledge-point"], "foreign": [selection_source["foreign_id"]],
                 "mixed": [ids[0], selection_source["foreign_id"]]}[kind]
    response = _create(client, selection_source, requested)
    assert response.status_code == 400, response.text
    assert "知识点" in response.json()["detail"]
    with db_session() as session:
        assert session.scalar(select(func.count(TrainingSession.id)).where(
            TrainingSession.subject_id == selection_source["subject_id"],
        )) == 0


def test_more_than_four_distinct_targets_is_a_validation_error(client, selection_source):
    response = _create(client, selection_source, selection_source["kp_ids"])
    assert response.status_code == 422, response.text
    assert "4" in response.text


def test_empty_selection_keeps_three_weakest_default_targets(client, selection_source):
    ids = selection_source["kp_ids"]
    with db_session() as session:
        session.add_all([Mastery(subject_id=selection_source["subject_id"], kp_id=kp_id,
                                attempts=1, correct=0, score=score)
                         for kp_id, score in zip(ids, [30, 5, 50, 10, 70])])
    response = _create(client, selection_source, [])
    assert response.status_code == 201, response.text
    assert response.json()["target_kp_ids"] == [ids[1], ids[3], ids[0]]
