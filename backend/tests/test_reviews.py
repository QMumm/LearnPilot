"""Wrong-answer collection and spaced review through the public HTTP interface."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import Answer, Exam, ExamAttempt, KnowledgePoint, Mastery, Question, Subject, utcnow


def test_review_schedule_validation_and_persistence(client):
    previous = client.get('/api/settings/review').json()
    try:
        valid = {'intervals_days': [2, 5, 10], 'failure_days': 2}
        assert client.put('/api/settings/review', json=valid).json() == valid
        assert client.get('/api/settings/review').json() == valid
        for intervals in ([1, 1, 3], [3, 2, 1], [0, 3, 7], [1, 3, 366], [1, 3], [1.5, 3, 7]):
            assert client.put('/api/settings/review', json={'intervals_days': intervals}).status_code == 422
        assert client.get('/api/settings/review').json() == valid
    finally:
        client.put('/api/settings/review', json=previous)


def test_custom_review_intervals_apply_to_next_answer_without_moving_existing_due(client, make_review_exam, monkeypatch):
    from datetime import datetime
    from app.models import ReviewCard
    from app.services import review

    previous = client.get('/api/settings/review').json()
    now = datetime(2026, 11, 30, 15, 59, 59)  # 23:59:59 in Shanghai
    # Freeze collection as well as answering, before the card acquires due_at.
    monkeypatch.setattr(review, 'utcnow', lambda: now)
    record = make_review_exam(now=now)
    card = _cards(client, record)['items'][0]
    original_due = card['due_at']
    assert original_due == '2026-11-30T15:59:59Z'
    try:
        assert client.put('/api/settings/review', json={'intervals_days': [2, 5, 10], 'failure_days': 4}).status_code == 200
        assert _cards(client, record)['items'][0]['due_at'] == original_due
        url = f"/api/reviews/{card['id']}/answer"
        first = client.post(url, json={'response': {'value': 'A'}, 'expected_review_count': 0})
        assert first.status_code == 200, first.text
        assert first.json()['card']['due_at'] == '2026-12-02T15:59:59Z'
        assert client.post(url, json={'response': {'value': 'A'}, 'expected_review_count': 0}).status_code == 409
        # Crossing local midnight must not make a future UTC due time eligible.
        monkeypatch.setattr(review, 'utcnow', lambda: now + timedelta(seconds=1))
        assert client.post(url, json={'response': {'value': 'A'}, 'expected_review_count': 1}).status_code == 409
        monkeypatch.setattr(review, 'utcnow', lambda: now + timedelta(days=2) - timedelta(seconds=1))
        assert client.post(url, json={'response': {'value': 'B'}, 'expected_review_count': 1}).status_code == 409
        monkeypatch.setattr(review, 'utcnow', lambda: now + timedelta(days=2))
        wrong = client.post(url, json={'response': {'value': 'B'}, 'expected_review_count': 1})
        assert wrong.status_code == 200, wrong.text
        assert wrong.json()['card']['due_at'] == '2026-12-06T15:59:59Z'
        with db_session() as session:
            assert session.get(ReviewCard, card['id']).review_count == 2
    finally:
        client.put('/api/settings/review', json=previous)


@pytest.fixture
def make_review_exam(client):
    """Small persisted exams keep review regressions independent of AI generation."""
    subject_ids: list[str] = []

    def make(*, subject_id=None, status="graded", score=0.0, needs_review=False,
             grading_source="auto", stem="栈使用哪一种访问顺序？", sync=True, qtype="single", now=None):
        with db_session() as session:
            if subject_id is None:
                subject = Subject(name=f"复习测试-{uuid4().hex[:10]}")
                session.add(subject)
                session.flush()
                subject_id = subject.id
                subject_ids.append(subject_id)
            kp = KnowledgePoint(subject_id=subject_id, name=f"栈-{uuid4().hex[:8]}")
            session.add(kp)
            session.flush()
            exam = Exam(subject_id=subject_id, title="数据结构错题测试卷", status="ready",
                        question_count=1, total_points=5.0)
            session.add(exam)
            session.flush()
            question = Question(
                exam_id=exam.id, ordinal=1, type=qtype, stem=stem, points=5.0,
                options_json=[{"key": "A", "text": "后进先出"}, {"key": "B", "text": "先进先出"}],
                answer_json={"value": "A"} if qtype == "single" else {"key_points": ["后进先出"]},
                explanation="栈在同一端插入和删除，因此后进先出。",
                rubric_json=[{"point": "后进先出", "weight": 1.0, "keywords": ["后进先出"]}],
                kp_ids_json=[kp.id],
            )
            session.add(question)
            session.flush()
            now = now or utcnow()
            attempt = ExamAttempt(
                exam_id=exam.id, status=status, grading_status="completed" if status == "graded" else "pending",
                score=score or 0.0, max_score=5.0, started_at=now, submitted_at=now if status != "in_progress" else None,
                graded_at=now if status == "graded" else None,
            )
            session.add(attempt)
            session.flush()
            answer = Answer(
                attempt_id=attempt.id, question_id=question.id,
                response_json={"value": "B"} if qtype == "single" else {"text": "先进先出"},
                score=score, is_correct=score is not None and score >= 5.0,
                needs_review=needs_review, grading_source=grading_source, graded_at=attempt.graded_at,
                ai_feedback_json={"detail": "需要区分栈和队列。"},
            )
            session.add(answer)
            session.flush()
            if sync:
                from app.services.review import sync_attempt_reviews

                sync_attempt_reviews(session, attempt, {question.id: question}, [answer])
            return {"subject_id": subject_id, "exam_id": exam.id, "question_id": question.id,
                    "attempt_id": attempt.id, "answer_id": answer.id, "kp_id": kp.id}

    yield make
    with db_session() as session:
        for subject_id in subject_ids:
            subject = session.get(Subject, subject_id)
            if subject is not None:
                session.delete(subject)


def _cards(client, record, **params):
    response = client.get("/api/reviews", params={"subject_id": record["subject_id"], "status": "all", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _sync(record):
    from app.services.review import sync_attempt_reviews

    with db_session() as session:
        attempt = session.get(ExamAttempt, record["attempt_id"])
        question = session.get(Question, record["question_id"])
        answer = session.get(Answer, record["answer_id"])
        sync_attempt_reviews(session, attempt, {question.id: question}, [answer])


def test_submitting_objective_exam_automatically_collects_errors(client, make_review_exam):
    record = make_review_exam(status="in_progress", score=None, sync=False)
    submitted = client.post(f"/api/attempts/{record['attempt_id']}/submit")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "graded"
    cards = _cards(client, record)
    assert cards["total"] == 1
    card = cards["items"][0]
    assert card["source_attempt_id"] == record["attempt_id"]
    assert card["wrong_count"] == 1
    assert card["status"] == "active"


@pytest.mark.parametrize("status,score,needs_review,source", [
    ("in_progress", 0.0, False, "auto"),
    ("grading", 0.0, False, "auto"),
    ("grading_failed", 0.0, False, "auto"),
    ("graded", None, False, "ai"),
    ("graded", 0.0, True, "fallback"),
    ("graded", 0.0, False, "fallback"),
    ("graded", 5.0, False, "auto"),
])
def test_only_confirmed_graded_errors_are_collected(client, make_review_exam, status, score, needs_review, source):
    record = make_review_exam(status=status, score=score, needs_review=needs_review, grading_source=source)
    assert _cards(client, record)["items"] == []


def test_list_is_scoped_filtered_paginated_and_hides_reference_answers(client, make_review_exam):
    first = make_review_exam(stem="栈专题：后进先出")
    make_review_exam(subject_id=first["subject_id"], stem="队列专题：先进先出")
    make_review_exam(stem="其它学习空间的错题")
    result = _cards(client, first, page_size=1)
    assert result["total"] == 2
    assert len(result["items"]) == 1
    assert result["page"] == 1
    assert result["page_size"] == 1
    assert result["stats"] == {"total": 2, "active": 2, "due": 2, "mastered": 0}
    assert "answer" not in result["items"][0]["question"]
    assert "explanation" not in result["items"][0]["question"]
    next_page = _cards(client, first, page=2, page_size=1)
    assert next_page["items"][0]["id"] != result["items"][0]["id"]
    found = _cards(client, first, query="栈专题")
    assert found["total"] == 1
    assert found["items"][0]["question"]["id"] == first["question_id"]
    assert _cards(client, first, status="mastered")["total"] == 0
    assert _cards(client, first, query="无匹配文字")["items"] == []


@pytest.mark.parametrize("scoped", [True, False])
def test_knowledge_point_search_does_not_drop_matches_after_twenty(client, make_review_exam, scoped):
    first = make_review_exam(stem="无关题干")
    search_term = f"知识点检索-{uuid4().hex[:8]}"
    with db_session() as session:
        session.add_all([
            KnowledgePoint(subject_id=first["subject_id"], name=f"{search_term}-{index}")
            for index in range(24)
        ])
    target = make_review_exam(subject_id=first["subject_id"], stem="应当命中的题干")
    with db_session() as session:
        session.get(KnowledgePoint, target["kp_id"]).name = f"{search_term}-最后一个"
    params = {"status": "all", "query": search_term}
    if scoped:
        params["subject_id"] = first["subject_id"]
    response = client.get("/api/reviews", params=params)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total"] == 1
    assert [item["question"]["id"] for item in result["items"]] == [target["question_id"]]


def test_review_list_batches_related_record_queries(make_review_exam):
    from sqlalchemy import event

    from app.db import get_engine
    from app.services.review import list_reviews

    first = make_review_exam()
    for index in range(19):
        make_review_exam(subject_id=first["subject_id"], stem=f"批量查询回归题目 {index + 2}")

    selects: list[str] = []

    def count_select(_connection, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", count_select)
    try:
        result = list_reviews(subject_id=first["subject_id"], status="all", page_size=20)
    finally:
        event.remove(engine, "before_cursor_execute", count_select)

    assert result["total"] == 20
    assert len(result["items"]) == 20
    assert all(item["exam_title"] == "数据结构错题测试卷" for item in result["items"])
    assert all(item["kp_names"] for item in result["items"])
    # Stats, filtered total, joined page rows, source answers, and knowledge point names.
    # This stays constant as the page grows instead of issuing three SELECTs per card.
    assert len(selects) <= 5, f"expected batched review-list queries, got {len(selects)} SELECTs"


def test_repeated_sync_does_not_duplicate_or_reset_review_progress(client, make_review_exam):
    record = make_review_exam()
    initial = _cards(client, record)["items"][0]
    reviewed = client.post(f"/api/reviews/{initial['id']}/answer", json={"response": {"value": "A"}, "expected_review_count": 0})
    assert reviewed.status_code == 200, reviewed.text
    expected = reviewed.json()["card"]
    _sync(record)
    _sync(record)
    cards = _cards(client, record)
    assert cards["total"] == 1
    actual = cards["items"][0]
    for key in ("id", "wrong_count", "review_count", "streak", "interval_days", "due_at", "last_reviewed_at"):
        assert actual[key] == expected[key], key


def test_partial_credit_is_an_error_and_a_new_exam_error_reopens_mastered_card(client, make_review_exam):
    from app.models import ReviewCard

    record = make_review_exam(score=2.5, qtype="short")
    card = _cards(client, record)["items"][0]
    with db_session() as session:
        persisted = session.get(ReviewCard, card["id"])
        persisted.status = "mastered"
        persisted.streak = 3
        persisted.review_count = 3
        persisted.interval_days = 7
        persisted.due_at = utcnow() + timedelta(days=7)
        later = utcnow() + timedelta(seconds=1)
        attempt = ExamAttempt(exam_id=record["exam_id"], status="graded", grading_status="done",
                              submitted_at=later, graded_at=later, score=0.0, max_score=5.0)
        session.add(attempt)
        session.flush()
        answer = Answer(attempt_id=attempt.id, question_id=record["question_id"], response_json={"text": "不知道"},
                        score=0.0, is_correct=False, needs_review=False, grading_source="manual", graded_at=later)
        session.add(answer)
        session.flush()
        second = {**record, "attempt_id": attempt.id, "answer_id": answer.id}
    _sync(second)
    reopened = _cards(client, record)["items"][0]
    assert reopened["id"] == card["id"]
    assert reopened["wrong_count"] == 2
    assert reopened["status"] == "active"
    assert reopened["streak"] == 0
    assert reopened["source_attempt_id"] == second["attempt_id"]
    # A delayed retry of an earlier grading event must not roll back the source.
    _sync(record)
    assert _cards(client, record)["items"][0]["source_attempt_id"] == second["attempt_id"]


def test_review_schedule_mastery_history_and_original_score_are_independent(client, make_review_exam, monkeypatch):
    from app.services import review

    now = utcnow() + timedelta(days=30)
    monkeypatch.setattr(review, "utcnow", lambda: now)
    record = make_review_exam()
    card = _cards(client, record)["items"][0]
    for count, (value, streak, interval) in enumerate([("B", 0, 1), ("A", 1, 1), ("A", 2, 3), ("A", 3, 7)]):
        response = client.post(f"/api/reviews/{card['id']}/answer", json={"response": {"value": value}, "expected_review_count": count})
        assert response.status_code == 200, response.text
        payload = response.json()
        card = payload["card"]
        assert card["review_count"] == count + 1
        assert card["streak"] == streak
        assert card["interval_days"] == interval
        assert payload["answer"]["is_correct"] is (value == "A")
        assert payload["answer"]["score"] == (5.0 if value == "A" else 0.0)
        assert card["due_at"] == (now + timedelta(days=interval)).isoformat() + "Z"
        now += timedelta(days=interval)
    assert card["status"] == "mastered"
    detail = client.get(f"/api/reviews/{card['id']}")
    assert detail.status_code == 200, detail.text
    detail = detail.json()
    assert detail["question"]["answer"] == {"value": "A"}
    assert len(detail["history"]) == 4
    assert detail["previous_response"] == {"value": "B"}
    assert _cards(client, record, status="due")["total"] == 0
    assert _cards(client, record, status="mastered")["total"] == 1
    with db_session() as session:
        original = session.get(Answer, record["answer_id"])
        assert original.response_json == {"value": "B"}
        assert original.score == 0.0
        assert session.get(ExamAttempt, record["attempt_id"]).score == 0.0
        mastery = session.scalar(select(Mastery).where(Mastery.subject_id == record["subject_id"], Mastery.kp_id == record["kp_id"]))
        assert mastery is not None
        assert mastery.attempts == 4
        assert mastery.score > 0.0
    rejected = client.post(f"/api/reviews/{card['id']}/answer", json={"response": {"value": "A"}, "expected_review_count": 4})
    assert rejected.status_code == 409


def test_duplicate_and_early_answers_do_not_advance_schedule(client, make_review_exam):
    record = make_review_exam()
    card_id = _cards(client, record)["items"][0]["id"]
    url = f"/api/reviews/{card_id}/answer"
    first = client.post(url, json={"response": {"value": "A"}, "expected_review_count": 0})
    assert first.status_code == 200, first.text
    for expected_count in (0, 1):
        rejected = client.post(url, json={"response": {"value": "A"}, "expected_review_count": expected_count})
        assert rejected.status_code == 409, rejected.text
    current = client.get(f"/api/reviews/{card_id}").json()
    assert current["review_count"] == 1
    assert current["due_at"] == first.json()["card"]["due_at"]
    assert len(current["history"]) == 1


def test_manual_correction_removes_false_positive_card(client, make_review_exam):
    record = make_review_exam(qtype="short")
    card_id = _cards(client, record)["items"][0]["id"]
    corrected = client.post(f"/api/attempts/{record['attempt_id']}/answers/{record['question_id']}/grade", json={"score": 5.0, "feedback": "复核为满分"})
    assert corrected.status_code == 200, corrected.text
    assert _cards(client, record)["total"] == 0
    assert client.get(f"/api/reviews/{card_id}").status_code == 404


def test_correcting_one_attempt_keeps_other_confirmed_errors(client, make_review_exam):
    record = make_review_exam(qtype="short")
    card_id = _cards(client, record)["items"][0]["id"]
    with db_session() as session:
        now = utcnow() + timedelta(seconds=1)
        attempt = ExamAttempt(exam_id=record["exam_id"], status="graded", grading_status="done",
                              submitted_at=now, graded_at=now, score=2.5, max_score=5.0)
        session.add(attempt)
        session.flush()
        answer = Answer(attempt_id=attempt.id, question_id=record["question_id"], response_json={"text": "只答了一部分"},
                        score=2.5, is_correct=False, needs_review=False, grading_source="manual", graded_at=now)
        session.add(answer)
        session.flush()
        second = {**record, "attempt_id": attempt.id, "answer_id": answer.id}
    _sync(second)
    assert _cards(client, record)["items"][0]["wrong_count"] == 2
    corrected = client.post(f"/api/attempts/{second['attempt_id']}/answers/{record['question_id']}/grade", json={"score": 5.0, "feedback": "复核满分"})
    assert corrected.status_code == 200, corrected.text
    remaining = _cards(client, record)["items"][0]
    assert remaining["id"] == card_id
    assert remaining["wrong_count"] == 1
    assert remaining["source_attempt_id"] == record["attempt_id"]
    corrected = client.post(f"/api/attempts/{record['attempt_id']}/answers/{record['question_id']}/grade", json={"score": 5.0, "feedback": "另一份也复核满分"})
    assert corrected.status_code == 200, corrected.text
    assert _cards(client, record)["total"] == 0


def test_deleting_exam_cascades_review_cards_and_events(client, make_review_exam):
    from app.models import ReviewEvent

    record = make_review_exam()
    card_id = _cards(client, record)["items"][0]["id"]
    result = client.post(f"/api/reviews/{card_id}/answer", json={"response": {"value": "A"}, "expected_review_count": 0})
    assert result.status_code == 200, result.text
    event_id = result.json()["card"]["history"][0]["id"]
    deleted = client.delete(f"/api/exams/{record['exam_id']}")
    assert deleted.status_code == 204, deleted.text
    assert _cards(client, record)["total"] == 0
    assert client.get(f"/api/reviews/{card_id}").status_code == 404
    with db_session() as session:
        assert session.get(ReviewEvent, event_id) is None


def test_backfill_collects_existing_history_without_resetting_cards(client, make_review_exam):
    from app.services.review import backfill_review_cards

    record = make_review_exam(sync=False)
    assert _cards(client, record)["total"] == 0
    backfill_review_cards()
    card = _cards(client, record)["items"][0]
    first = client.post(f"/api/reviews/{card['id']}/answer", json={"response": {"value": "A"}, "expected_review_count": 0})
    assert first.status_code == 200, first.text
    backfill_review_cards()
    backfill_review_cards()
    cards = _cards(client, record)
    assert cards["total"] == 1
    assert cards["items"][0]["review_count"] == 1
    assert cards["items"][0]["due_at"] == first.json()["card"]["due_at"]


def test_failed_ai_grading_preserves_review_schedule(client, make_review_exam, monkeypatch):
    from app.services import review

    record = make_review_exam(qtype="short")
    card = _cards(client, record)["items"][0]
    monkeypatch.setattr(review, "_grade_response", lambda question, response: (False, 0.0, {"comment": "AI 不可用"}, "fallback"))
    result = client.post(f"/api/reviews/{card['id']}/answer", json={"response": {"text": "后进先出"}, "expected_review_count": 0})
    assert result.status_code == 502, result.text
    current = client.get(f"/api/reviews/{card['id']}").json()
    assert current["review_count"] == 0
    assert current["due_at"] == card["due_at"]
    assert current["history"] == []


def test_new_exam_error_during_ai_grading_rejects_outdated_review(client, make_review_exam, monkeypatch):
    from app.services import review

    record = make_review_exam(qtype="short")
    card_id = _cards(client, record)["items"][0]["id"]

    def grade_after_new_error(question, response):
        with db_session() as session:
            now = utcnow() + timedelta(seconds=1)
            attempt = ExamAttempt(exam_id=record["exam_id"], status="graded", grading_status="done",
                                  submitted_at=now, graded_at=now, score=0.0, max_score=5.0)
            session.add(attempt)
            session.flush()
            answer = Answer(attempt_id=attempt.id, question_id=question.id, response_json={"text": "再次答错"},
                            score=0.0, is_correct=False, needs_review=False, grading_source="manual", graded_at=now)
            session.add(answer)
            session.flush()
            review.sync_attempt_reviews(session, attempt, {question.id: question}, [answer])
        return True, 5.0, {"comment": "旧请求已完成评分"}, "ai"

    monkeypatch.setattr(review, "_grade_response", grade_after_new_error)
    result = client.post(f"/api/reviews/{card_id}/answer", json={"response": {"text": "后进先出"}, "expected_review_count": 0})
    assert result.status_code == 409, result.text
    current = client.get(f"/api/reviews/{card_id}").json()
    assert current["wrong_count"] == 2
    assert current["review_count"] == 0
    assert current["history"] == []
    with db_session() as session:
        assert session.scalar(select(Mastery).where(Mastery.subject_id == record["subject_id"])) is None


def test_review_input_validation_and_missing_resources(client, make_review_exam):
    record = make_review_exam()
    card_id = _cards(client, record)["items"][0]["id"]
    for params in ({"status": "unknown"}, {"page": 0}, {"page_size": 0}, {"page_size": 101}):
        result = client.get("/api/reviews", params={"subject_id": record["subject_id"], **params})
        assert result.status_code == 422, result.text
    assert client.get("/api/reviews/not-found").status_code == 404
    missing = client.post("/api/reviews/not-found/answer", json={"response": {"value": "A"}, "expected_review_count": 0})
    assert missing.status_code == 404
    invalid = client.post(f"/api/reviews/{card_id}/answer", json={"response": {"value": "A"}, "expected_review_count": -1})
    assert invalid.status_code == 422
