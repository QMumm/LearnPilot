"""Replay actual stored samples and exercise the real training job and HTTP boundary."""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import (
    Answer, ChunkKP, Exam, ExamAttempt, KnowledgePoint, Material, MaterialChunk,
    Mastery, Question, ReviewCard, ReviewEvent, StudyChapter, StudyPlan, Subject, TrainingItem, TrainingSession, utcnow,
)
from app.services import learning_evidence as learning
from app.services import weekly
from app.services.llm.mock import MockProvider


@pytest.fixture
def course(client):
    with db_session() as db:
        subject = Subject(name=uuid4().hex)
        db.add(subject)
        db.flush()
        kp = KnowledgePoint(subject_id=subject.id, name="栈")
        material = Material(subject_id=subject.id, title="数据结构", status="ready")
        db.add_all([kp, material])
        db.flush()
        chunk = MaterialChunk(material_id=material.id, text="栈是一种仅允许在一端进行插入和删除操作的线性表。栈的插入操作通常称为入栈，删除操作称为出栈。")
        db.add(chunk)
        db.flush()
        db.add(ChunkKP(chunk_id=chunk.id, kp_id=kp.id))
        return {"subject_id": subject.id, "kp_ids": [kp.id]}


def submit(course, at, stem="栈的特点是什么？", score=5, level=3, source="auto", status="graded"):
    with db_session() as db:
        exam = Exam(subject_id=course["subject_id"], title="练习", status="ready")
        db.add(exam)
        db.flush()
        q = Question(exam_id=exam.id, stem=stem, kp_ids_json=course["kp_ids"], difficulty=level, points=5)
        attempt = ExamAttempt(exam_id=exam.id, submitted_at=at, status=status)
        db.add_all([q, attempt])
        db.flush()
        a = Answer(attempt_id=attempt.id, question_id=q.id, score=score,
                   response_json={"value": "B"}, grading_source=source)
        db.add(a)
        db.flush()
        return a.id, attempt.id, q.id


def report(client, course):
    response = client.get("/api/training/retests", params={"subject_id": course["subject_id"]})
    assert response.status_code == 200, response.text
    return response.json()


def create(client, course, **params):
    result = client.post("/api/training/sessions", json={**course, **params})
    assert result.status_code == 201, result.text
    return result.json()


def week(client, course, ago=0, zone="Asia/Shanghai"):
    response = client.get("/api/stats/weekly", params={"subject_id": course["subject_id"],
                          "weeks_ago": ago, "time_zone": zone})
    assert response.status_code == 200, response.text
    return response.json()


def test_weekly_cross_week_pair_and_correction(client, course, monkeypatch):
    now = datetime(2026, 12, 15, 8)
    monkeypatch.setattr(weekly, "utcnow", lambda: now)
    source, _, _ = submit(course, now - timedelta(days=8), score=0)
    assert week(client, course)["due_retests"] == 1
    with db_session() as db:
        train = TrainingSession(subject_id=course["subject_id"], status="completed",
                                config_json={"retest_answer_id": source})
        train.items.append(TrainingItem(kp_id=course["kp_ids"][0], answered=True, score=5,
                                        answered_at=now, payload_json={"stem": "新题", "difficulty": 3}))
        db.add(train)
    data = week(client, course)
    assert data["pairs"] == [dict(kp_name="栈", initial_full=False, retest_full=True, difficulty=3)]
    assert data["covered_kp"] == data["total_kp"] == 1
    assert not data["due_retests"] and not data["independent"]["total"] and not data["drills"]
    last = week(client, course, 1)
    assert last["independent"] == {"total": 1, "full_marks": 0} and not last["pairs"]
    with db_session() as db:
        db.get(Answer, source).grading_source = "manual"
    assert week(client, course, 1)["manual"] == 1
    assert not week(client, course)["pairs"] and not week(client, course)["covered_kp"]


def test_weekly_plan_zone_dst_and_completion_boundaries(client, course, monkeypatch):
    now = datetime(2026, 3, 9, 4)  # New York Monday 00:00 after a 167-hour week
    monkeypatch.setattr(weekly, "utcnow", lambda: now)
    sid = course["subject_id"]
    with db_session() as db:
        db.add(StudyPlan(subject_id=sid, time_zone="America/New_York", exam_date=now.date(), daily_minutes=30))
        db.flush()
        chunk = db.scalar(select(MaterialChunk.id).join(Material).where(Material.subject_id == sid))
        db.add(StudyChapter(subject_id=sid, chunk_id=chunk, completed_at=now, position=0, minutes=15))
    for i, hours in enumerate([168, 167, 1, 0]):
        submit(course, now - timedelta(hours=hours), f"边界题{i}")
    last = week(client, course, 1)
    assert last["week_start"] == "2026-03-02" and last["week_end"] == "2026-03-08"
    assert last["independent"]["total"] == 2 and last["chapters"] == 0
    data = week(client, course)
    assert data["refresh_at"] == "2026-03-16T04:00:00Z" and data["time_zone"] == "America/New_York"
    assert data["independent"]["total"] == 1 and data["chapters"] == 1


def test_weekly_distinct_coverage_review_and_unfinished_grading(client, course, monkeypatch):
    now = datetime(2026, 12, 15, 8)
    monkeypatch.setattr(weekly, "utcnow", lambda: now)
    sid = course["subject_id"]
    with db_session() as db:
        point = KnowledgePoint(subject_id=sid, name="队列")
        other = Subject(name=uuid4().hex)
        db.add_all([point, other, KnowledgePoint(subject_id=sid, name="未测")])
        db.flush()
        course["kp_ids"].extend([point.id, point.id])
        db.add(Mastery(subject_id=sid, kp_id=point.id, score=69, attempts=2))
    submit(course, now - timedelta(days=9), "以前做过")
    submit(course, now, "以前做过")
    source, attempt, q = submit(course, now, "新题")
    submit(course, now, "人工", source="manual")
    submit(course, now, "未评分", status="grading", score=None)
    submit(course, now, "失败", status="grading_failed", score=None)
    with db_session() as db:
        card = ReviewCard(subject_id=sid, question_id=q, source_attempt_id=attempt, source_answer_id=source, due_at=now)
        db.add(card)
        db.flush()
        db.add(ReviewEvent(card_id=card.id, created_at=now))
        train = TrainingSession(subject_id=sid, status="completed")
        for at, stage in [(now, "explain"), (None, "variant"), (now, "variant")]:
            train.items.append(TrainingItem(kp_id=point.id, answered=True, score=5, answered_at=at, stage=stage))
        db.add(train)
    data = week(client, course)
    assert data["total_kp"] == 3 and data["covered_kp"] == 2
    assert set(data["covered_names"]) == {"队列", "栈"}
    assert data["independent"] == {"total": 1, "full_marks": 1} and data["repeated"] == 1
    assert data["incomplete_exams"] == 2 and data["manual"] == 1
    assert data["reviews"] == data["due_reviews"] == data["drills"] == 1
    assert data["weakest"] == [dict(kp_id=point.id, kp_name="队列", score=69)]
    blank = week(client, {"subject_id": other.id})
    assert not any(blank[key] for key in ("reviews", "manual", "drills", "incomplete_exams", "total_kp", "weakest"))
    assert "新题" not in str(data) and source not in str(data)


def test_weekly_validation_and_browser_time_zone(client, course, monkeypatch):
    monkeypatch.setattr(weekly, "utcnow", lambda: datetime(2026, 12, 13, 16))
    assert week(client, course)["week_start"] == "2026-12-14"
    assert week(client, course, zone="UTC")["week_start"] == "2026-12-07"
    url = "/api/stats/weekly"
    assert client.get(url, params={"subject_id": "missing"}).status_code == 404
    for invalid in [{"weeks_ago": -1}, {"weeks_ago": 53}, {"time_zone": "Unknown/Region"}, {"pair_page": 0}]:
        assert client.get(url, params={"subject_id": course["subject_id"], **invalid}).status_code == 422


def test_weekly_pages_cover_all_pairs_in_order_after_correction(client, course, monkeypatch):
    now = datetime(2026, 12, 15, 8)
    monkeypatch.setattr(weekly, "utcnow", lambda: now)
    sid = course["subject_id"]
    with db_session() as db:
        points = [KnowledgePoint(subject_id=sid, name=f"主题{i}") for i in range(21)]
        db.add_all(points)
        db.flush()
    # Insert most recent first. Page two is the only full-to-loss pair.
    for i in reversed(range(21)):
        at = now - timedelta(minutes=20 - i)
        kp = points[i].id
        source, _, _ = submit({"subject_id": sid, "kp_ids": [kp]}, at - learning.DELAY, f"首答{i}", 5 if i == 20 else 0)
        with db_session() as db:
            train = TrainingSession(subject_id=sid, status="completed", config_json={"retest_answer_id": source})
            train.items.append(TrainingItem(kp_id=kp, answered=True, score=0 if i == 20 else 5,
                                            answered_at=at, payload_json={"stem": f"复测{i}", "difficulty": 3}))
            db.add(train)

    def page(number):
        response = client.get("/api/stats/weekly", params={"subject_id": sid, "pair_page": number})
        assert response.status_code == 200
        return response.json()

    first, second, out_of_range = week(client, course), page(2), page(3)
    assert first["pair_page_size"] == len(first["pairs"]) == 20 and first["pair_page"] == 1
    assert [p["kp_name"] for p in first["pairs"] + second["pairs"]] == [p.name for p in points]
    assert not out_of_range["pairs"]
    for data in (first, second, out_of_range):
        assert data["pair_total"] == data["covered_kp"] == 21
        assert data["pair_improved"] == 20 and data["pair_lost"] == 1
    with db_session() as db:
        db.get(Answer, source).grading_source = "manual"
    changed = page(2)
    assert changed["pair_total"] == 20 and changed["pair_improved"] == 19 and not changed["pairs"]


def test_ordered_replay_merges_drills_and_exposures_across_batches(client, course, monkeypatch):
    now = datetime(2026, 12, 15, 8)
    monkeypatch.setattr(weekly, "utcnow", lambda: now)
    sid = course["subject_id"]
    with db_session() as db:
        exam = Exam(subject_id=sid, title="长历史")
        db.add(exam)
        db.flush()
        attempt = ExamAttempt(exam_id=exam.id, submitted_at=now, status="graded")
        db.add(attempt)
        db.flush()
        # The first and last answers share a normalized stem and straddle the fetch boundary.
        for i in reversed(range(301)):
            q = Question(exam_id=exam.id, stem=f"测试{i}" if i < 300 else "第3题：测 试0?",
                         ordinal=i, kp_ids_json=course["kp_ids"], solution_shown_at=now if i == 299 else None)
            db.add(q)
            db.flush()
            db.add(Answer(id=f"{i + 1:032x}", attempt_id=attempt.id, question_id=q.id, score=0 if i == 300 else 5,
                          response_json={"value": "A"}, grading_source="auto"))
        # Identical timestamp and ordinal, sorted by session/answer ID. One drill precedes its
        # matching exam answer, the other follows it. A legacy drill uses creation time only.
        for i, session_id in [(1, "0" * 32), (2, "f" * 32), (3, "a" * 32)]:
            train = TrainingSession(id=session_id, subject_id=sid, status="completed")
            train.items.append(TrainingItem(answered=True, created_at=now - timedelta(days=10), ordinal=i,
                                            answered_at=now if i != 3 else None, score=5,
                                            payload_json={"stem": f"测试{i}"}))
            db.add(train)
    row = report(client, course)[0]
    assert row["independent"] == {"total": 297, "full_marks": 297}
    assert row["repeated"] == {"total": 4, "full_marks": 3} and row["after_solution"] == 1
    data = week(client, course)
    assert data["drills"] == 2 and data["independent"] == row["independent"] and data["repeated"] == 4


def test_due_boundary_replay_and_same_level_pair(client, course, monkeypatch):
    now = utcnow()
    baseline, _, _ = submit(course, now - timedelta(days=7), score=2, level=4)
    monkeypatch.setattr(learning, "utcnow", lambda: now - timedelta(microseconds=1))
    assert not report(client, course)[0]["due"]
    payload = {**course, "retest_answer_id": baseline}
    assert client.post("/api/training/sessions", json=payload).status_code == 400
    monkeypatch.setattr(learning, "utcnow", lambda: now)
    assert report(client, course)[0]["due"]
    first = create(client, payload, request_id="a" * 32)
    assert first["status"] == "active", first
    assert first["reason"]["retest"] and len(first["items"]) == 1
    assert create(client, payload, request_id="b" * 32)["id"] == first["id"]
    assert report(client, course)[0]["session_id"] == first["id"]
    item = first["items"][0]
    assert item["payload"]["difficulty"] == 4 and item["stage"] != "explain"
    assert not set(item["payload"]).intersection({"answer", "explanation", "rubric"})
    with db_session() as db:
        correct = db.get(TrainingItem, item["id"]).payload_json["answer"]
    url = f"/api/training/sessions/{first['id']}/items/{item['id']}/answer"
    assert client.post(url, json={"response": {}}).status_code == 400
    for _ in range(2):
        result = client.post(url, json={"response": correct})
        assert result.status_code == 200 and result.json()["status"] == "completed"
        assert result.json()["summary"]["verdict"] == "新题满分"
    row = report(client, course)[0]
    assert not row["due"] and row["baseline_id"] is None
    assert row["retested"] == {"total": 1, "full_marks": 1}
    assert row["paired_initial"] == {"total": 1, "full_marks": 0}
    assert create(client, payload, request_id="b" * 32)["id"] == first["id"]
    assert client.post("/api/training/sessions", json=payload).status_code == 400
    with db_session() as db:
        db.get(Answer, baseline).grading_source = "manual"
    row = report(client, course)[0]
    assert row["manual"] == 1 and row["retested"]["total"] == 0


def test_old_manual_edit_does_not_reattribute_a_later_pair(client, course):
    now = utcnow()
    first, _, _ = submit(course, now - timedelta(days=30), "第一题", source="manual")
    submit(course, now - timedelta(days=28), "中途练习", score=0)
    later, _, _ = submit(course, now - timedelta(days=15), "下一次首答")
    with db_session() as db:
        for source, day in [(first, 21), (later, 7)]:
            train = TrainingSession(subject_id=course["subject_id"], status="completed",
                                    config_json={"retest_answer_id": source})
            train.items.append(TrainingItem(kp_id=course["kp_ids"][0], answered=True, score=5,
                                            answered_at=now - timedelta(days=day),
                                            payload_json={"stem": f"新问题{day}", "difficulty": 3}))
            db.add(train)
    row = report(client, course)[0]
    assert row["paired_initial"] == row["retested"] == {"total": 1, "full_marks": 1}
    assert not row["due"]


def test_review_solution_display_only_marks_that_question(client, course):
    _, attempt, question = submit(course, utcnow())
    with db_session() as db:
        second = Question(exam_id=db.get(Question, question).exam_id, ordinal=2, stem="另一题")
        db.add(second)
    assert client.post(f"/api/attempts/{attempt}/solutions-shown?question_id={question}").status_code == 204
    with db_session() as db:
        assert db.get(Question, question).solution_shown_at is not None
        assert db.get(Question, second.id).solution_shown_at is None


def test_shown_repeats_and_review_events_are_separate(client, course):
    now = utcnow()
    baseline, attempt, question = submit(course, now - timedelta(days=9), score=0)
    submit(course, now - timedelta(days=8), "第 3 题：栈 的特点是什么?")
    path = f"/api/attempts/{attempt}/solutions-shown"
    assert client.post(path).status_code == 204
    with db_session() as db:
        shown = db.get(Question, question).solution_shown_at
        card = ReviewCard(subject_id=course["subject_id"], question_id=question,
                          source_attempt_id=attempt, source_answer_id=baseline, due_at=now)
        db.add(card)
        db.flush()
        db.add(ReviewEvent(card_id=card.id, is_correct=True, score=5))
    assert client.post(path).status_code == 204
    submit(course, utcnow(), "栈的特点是什么?", score=0)
    with db_session() as db:
        assert db.get(Question, question).solution_shown_at == shown
    row = report(client, course)[0]
    assert row["independent"] == {"total": 1, "full_marks": 0}
    assert row["repeated"] == {"total": 3, "full_marks": 2}
    assert row["after_solution"] == 2
    assert report(client, {"subject_id": "other"}) == []
    _, active, _ = submit(course, now, status="in_progress")
    assert client.post(f"/api/attempts/{active}/solutions-shown").status_code == 409


@pytest.mark.parametrize("scores,level,expected", [
    ([5], 3, 2), ([5, 5], 3, 4), ([5, 5], 5, 5), ([0, 4], 3, 2), ([0, 0], 1, 1),
    ([5, None, 5], 3, 2), ([5, 0, 5], 3, 2), ([5, 5, 5], 3, 4), ([0, 2], 5, 4),
])
def test_adaptive_replay_and_fixed_override(client, course, scores, level, expected):
    start = utcnow() - timedelta(hours=1)
    for index, score in enumerate(scores):
        submit(course, start + timedelta(minutes=index), f"不同题干{index}", score, level)
    adaptive = create(client, course, adaptive=True, difficulty=2, item_count=2)
    assert adaptive["status"] == "active", adaptive
    assert adaptive["items"][0]["stage"] == "explain"
    assert adaptive["items"][1]["payload"]["difficulty"] == expected
    fixed = create(client, course, adaptive=False, difficulty=5, item_count=2)
    assert fixed["items"][1]["payload"]["difficulty"] == 5


def test_manual_pending_and_ungraded_samples_break_the_streak(client, course):
    start = utcnow() - timedelta(hours=1)
    for i, (source, status) in enumerate([("auto", "graded"), ("manual", "graded"),
                                          ("ai", "graded"), ("auto", "grading"), ("ai", "graded")]):
        submit(course, start + timedelta(minutes=i), f"问题{i}", source=source, status=status)
    row = report(client, course)[0]
    assert row["manual"] == 1 and row["independent"]["total"] == 3
    assert create(client, course, adaptive=True, difficulty=1)["reason"]["difficulty"][0]["level"] == 1


@pytest.mark.parametrize("change", [
    {"stem": "第2题：栈 的特点是什么？"}, {"kp_name": "队列"}, {"difficulty": 4},
    {"content": {"concept": "提示"}}, {"stem": "另一份未作答的题"},
])
def test_retest_rejects_invalid_or_reused_items(client, course, monkeypatch, change):
    source, _, _ = submit(course, utcnow() - timedelta(days=8))
    with db_session() as db:
        paper = Exam(subject_id=course["subject_id"], title="预览卷")
        paper.questions.append(Question(stem="另一份未作答的题"))
        db.add(paper)
    item = {"stage": "variant", "type": "truefalse", "answer": {"value": True},
            "kp_name": "栈", "difficulty": 3, "stem": "栈只能从一端操作", **change}
    monkeypatch.setattr(MockProvider, "_training_plan", lambda self, ctx: {"items": [item]})
    train = create(client, course, retest_answer_id=source)
    assert train["status"] == "failed" and not train["items"]
    assert create(client, course, retest_answer_id=source)["id"] == train["id"]
    with db_session() as db:
        assert len(list(db.scalars(select(TrainingSession).where(
            TrainingSession.subject_id == course["subject_id"])))) == 1
