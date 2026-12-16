"""Report actions use the original attempt's account, exam, question and sources."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import (Exam, ExamAttempt, GradeRevision, KnowledgePoint, Mastery, Material,
                        MaterialChunk, Question, QuestionIssue, ReviewCard, Subject)
from app.services import exam_gen, grading


@pytest.fixture
def paper(client):
    with db_session() as session:
        subject = Subject(name=uuid4().hex)
        session.add(subject)
        session.flush()
        exam = Exam(subject_id=subject.id, title="复核", status="ready", question_count=1, total_points=5)
        topic = KnowledgePoint(subject_id=subject.id, name="队列")
        session.add_all([exam, topic])
        session.flush()
        question = Question(exam_id=exam.id, ordinal=1, type="single", stem="队列", points=5,
                            answer_json={"value": "A"}, kp_ids_json=[topic.id])
        attempt = ExamAttempt(exam_id=exam.id, max_score=5)
        session.add_all([question, attempt])
    path = f"/api/attempts/{attempt.id}"
    yield SimpleNamespace(subject=subject.id, exam=exam.id, aid=attempt.id, qid=question.id, kp=topic.id,
                          path=path, item=path + f"/questions/{question.id}", grade=path + f"/answers/{question.id}/grade")
    assert client.delete(f"/api/subjects/{subject.id}").status_code == 204


def test_report_actions_require_submission_and_matching_question(client, paper):
    def blocked(url, status):
        assert client.get(url + "/sources").status_code == status
        assert client.get(url + "/revisions").status_code == status
        assert client.put(url + "/issue", json={"category": "answer"}).status_code == status
        assert client.delete(url + "/issue").status_code == status

    blocked(paper.item, 409)
    assert client.post(paper.path + "/submit").status_code == 200
    with db_session() as session:
        exam = Exam(subject_id=paper.subject, title="其他试卷")
        session.add(exam)
        session.flush()
        other = Question(exam_id=exam.id)
        session.add(other)
    blocked(paper.path + f"/questions/{other.id}", 404)
    assert client.get(paper.item + "/sources").json() == {"chunks": [], "missing": 0}


def test_source_order_scope_quote_and_material_deletion(client, paper, subject_id):
    with db_session() as session:
        chosen = Material(subject_id=paper.subject, title="队列讲义", status="ready")
        excluded = Material(subject_id=paper.subject, title="未选资料", status="ready")
        foreign = Material(subject_id=subject_id, title="别的空间", status="ready")
        session.add_all([chosen, excluded, foreign])
        session.flush()
        chunks = [MaterialChunk(material_id=m.id, ordinal=i, text=t) for i, (m, t) in enumerate([
            (chosen, "  📚 队列遵循先进先出。"), (chosen, "补充内容"), (excluded, "排除"), (foreign, "跨空间"),
        ])]
        session.add_all(chunks)
        session.flush()
        question = session.get(Question, paper.qid)
        ids = [chunks[i].id for i in [1, 0, 0, 2, 3]]
        question.source_chunk_ids_json = ids
        question.source_span_json = exam_gen._citation_span(
            {"source_chunk_ids": ids, "source_quote": "遵循先进先出"},
            [SimpleNamespace(chunk_id=chunks[0].id, text=chunks[0].text.strip())],
        )
        session.get(Exam, paper.exam).config_json = {"material_ids": [chosen.id, foreign.id]}
    try:
        assert client.post(paper.path + "/submit").status_code == 200
        assert "遵循先进先出" not in client.get(paper.path + "/report").text
        sources = client.get(paper.item + "/sources").json()
        assert sources["missing"] == 2
        assert [c["id"] for c in sources["chunks"]] == ids[:2]
        assert sources["chunks"][1]["quote"] == "遵循先进先出"
        with db_session() as session:
            session.get(MaterialChunk, chunks[0].id).text = "  📚 队列不同的正文内容。"
        assert client.get(paper.item + "/sources").json()["chunks"][1]["quote"] is None
        assert client.delete(f"/api/materials/{chosen.id}").status_code == 204
        assert client.get(paper.item + "/sources").json() == {"chunks": [], "missing": 4}
    finally:
        with db_session() as session:
            session.delete(session.get(Material, foreign.id))


def test_issue_is_editable_idempotent_and_has_no_score_effect(client, paper):
    assert client.post(paper.path + "/submit").status_code == 200
    path = paper.item + "/issue"
    for data in ({"category": "invalid"}, {"category": "ambiguous", "note": "a" * 501}):
        assert client.put(path, json=data).status_code == 422
    for category in ["unsupported", "ambiguous", "answer", "grading"]:
        payload = {"category": category, "note": " 请复核 "}
        first = client.put(path, json=payload).json()
        assert first["category"] == category and first["note"] == "请复核"
        assert first["updated_at"].endswith("Z")
        assert client.put(path, json=payload).json() == first
        report = client.get(paper.path + "/report").json()
        assert report["questions"][0]["issue"] == first
        assert report["questions"][0]["revision"] == 0 and report["attempt"]["score"] == 0
    for _ in range(2):
        assert client.delete(path).status_code == 204
    assert client.get(paper.path + "/report").json()["questions"][0]["issue"] is None


def test_concurrent_retry_stale_edit_mastery_reviews_and_cascade(client, paper, monkeypatch):
    assert client.post(paper.path + "/submit").status_code == 200
    calls = []
    monkeypatch.setattr(grading, "_diagnose", lambda *_: calls.append(1) or {})
    correction = {"score": 5, "feedback": " 另一种解法 ", "expected_revision": 0}
    assert client.post(paper.grade, json={**correction, "feedback": "  "}).status_code == 400
    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(lambda _: client.post(paper.grade, json=correction), range(3)))
    assert all(r.status_code == 200 and r.json()["score"] == 5 for r in responses)
    assert len(calls) == 1
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == paper.kp))
        assert (mastery.score, mastery.attempts) == (100, 1)
        assert session.scalar(select(ReviewCard).where(ReviewCard.question_id == paper.qid)) is None
    assert client.post(paper.grade, json={**correction, "score": 1}).status_code == 409
    assert client.post(paper.grade, json={"score": 6}).status_code == 400
    assert client.post(paper.grade, json={"score": 1, "feedback": "x" * 501}).status_code == 422
    assert client.post(paper.grade, json={"score": 2, "feedback": "扣分", "expected_revision": 1}).status_code == 200
    assert client.post(paper.grade, json=correction).status_code == 409
    assert len(calls) == 2
    history = client.get(paper.item + "/revisions").json()
    assert [(r["revision"], r["previous_score"], r["score"], r["reason"]) for r in history] == [
        (2, 5, 2, "扣分"), (1, 0, 5, "另一种解法"),
    ]
    assert history[1]["previous_source"] == "auto" and history[0]["created_at"].endswith("Z")
    assert client.get(paper.item + "/revisions?before=2").json() == history[1:]
    assert client.get(paper.path + "/report").json()["questions"][0]["revision"] == 2
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == paper.kp))
        assert (mastery.score, mastery.attempts) == (40, 1)
        assert session.scalar(select(ReviewCard).where(ReviewCard.question_id == paper.qid)).wrong_count == 1
    assert client.put(paper.item + "/issue", json={"category": "answer"}).status_code == 200
    assert client.delete(f"/api/exams/{paper.exam}").status_code == 204
    with db_session() as session:
        for model in (GradeRevision, QuestionIssue):
            assert session.scalar(select(model).where(model.attempt_id == paper.aid)) is None


def test_model_outage_after_manual_correction_discards_stale_advice(client, paper, monkeypatch):
    from app.services.settings_service import ModelSettingsUnavailable

    def unavailable():
        raise ModelSettingsUnavailable()

    assert client.post(paper.path + "/submit").status_code == 200
    monkeypatch.setattr(grading, "llm_service", unavailable)
    assert client.post(paper.grade, json={"score": 5}).status_code == 200
    report = client.get(paper.path + "/report").json()
    assert report["headline"] == "" and not report["tag_distribution"]
    assert report["attempt"]["score"] == 5 and report["questions"][0]["revision"] == 1


def test_shared_topic_keeps_order_and_batch_read_when_grading_multiple_questions(client, paper):
    from sqlalchemy import event
    from app.db import get_engine
    from app.models import Answer

    with db_session() as session:
        questions = [session.get(Question, paper.qid)] + [Question(
            exam_id=paper.exam, ordinal=i + 1, type="single", points=5,
            stem=str(i), kp_ids_json=[paper.kp, paper.kp], answer_json={"value": "A"},
        ) for i in range(1, 4)]
        session.add_all(questions)
        session.flush()
        for question, value in zip(questions, "BABA"):
            session.add(Answer(attempt_id=paper.aid, question_id=question.id, response_json={"value": value}))
    reads = []

    def capture(_connection, _cursor, statement, *_):
        if "FROM mastery" in statement:
            reads.append(statement)

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert client.post(paper.path + "/submit").json()["score"] == 10
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(reads) == 1
    with db_session() as session:
        assert [session.scalar(select(Answer).where(Answer.question_id == q.id)).ai_feedback_json[
            "_mastery_applied"][paper.kp]["sample"] for q in questions] == [1, 2, 3, 4]
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == paper.kp))
        assert [s["s"] for s in mastery.trend_json] == [0, 30, 21, 44.7]
    assert client.post(paper.grade, json={"score": 5, "feedback": "复核"}).json()["score"] == 15
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == paper.kp))
        assert (mastery.attempts, mastery.correct, mastery.score) == (4, 3, 79)


def test_online_timeout_does_not_block_same_account_save_or_submission(client, paper, monkeypatch):
    from threading import Event
    import httpx
    from app.config import get_settings
    from app.models import AppSetting, Job
    from app.services.llm import LLMError, LLMRequest, budget, deepseek

    started, release = Event(), Event()
    def stall(*args, **kwargs):
        started.set()
        assert release.wait(8)
        raise httpx.ReadTimeout("offline")

    monkeypatch.setattr(get_settings(), "llm_daily_calls", 10)
    monkeypatch.setattr(get_settings(), "llm_max_inflight", 1)
    monkeypatch.setattr(deepseek, "_read_bounded_response", stall)
    online = deepseek.DeepSeekProvider(api_key="unused", base_url="https://provider.invalid", max_retries=1)
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(online.complete, LLMRequest(purpose="test", system="", user=""))
        try:
            assert started.wait(5)
            saved = pool.submit(client.patch, paper.path + "/answers/" + paper.qid, json={"response": {"value": "A"}})
            assert saved.result(timeout=3).status_code == 200
            for _ in range(2):
                submitted = pool.submit(client.post, paper.path + "/submit").result(timeout=3)
                assert submitted.status_code == 200 and submitted.json()["score"] == 5
            assert not pending.done()
            with db_session() as session:
                assert len(session.scalars(select(Job).where(Job.ref_id == paper.aid)).all()) == 1
                assert session.scalar(select(Mastery).where(Mastery.kp_id == paper.kp)).attempts == 1
        finally:
            release.set()
            with db_session() as session:
                row = session.get(AppSetting, budget.DAILY_KEY)
                if row:
                    session.delete(row)
        with pytest.raises(LLMError, match="请求超时"):
            pending.result()


def test_submit_passes_only_committed_job_to_background_runner(client, paper, monkeypatch):
    from app.models import Job
    from app.services.jobs import JobRunner, runner

    seen = []

    def check_commit(job_id, *, kind):
        assert kind == "grade_attempt"
        with db_session() as session:
            job = session.get(Job, job_id)
            assert (job.kind, job.ref_id, job.status) == ("grade_attempt", paper.aid, "queued")
            assert session.get(ExamAttempt, paper.aid).status == "grading"
            seen.append(job.id)

    monkeypatch.setattr(runner, "dispatch", check_commit)
    monkeypatch.setattr(JobRunner, "running", property(lambda _: True))
    for _ in range(2):
        result = client.post(paper.path + "/submit").json()
        assert result["status"] == "grading" and result["score"] == 0 and result["max_score"] == 5
    assert len(seen) == 1
