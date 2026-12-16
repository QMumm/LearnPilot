"""Saving answers shares the submission lock and cannot overwrite a grade."""

import threading

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.db import db_session
from app.models import Answer, Exam, ExamAttempt, Question
from app.routers.attempts import save_answer
from app.schemas import AnswerSaveIn
from app.services.grading import submit_attempt


def _attempt(subject_id, *, answered=False):
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="并发保存回归", status="ready", total_points=5)
        session.add(exam)
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status="in_progress", max_score=5)
        question = Question(exam_id=exam.id, ordinal=1, type="single", points=5,
                            stem="选择 A", answer_json={"value": "A"})
        session.add_all([attempt, question])
        session.flush()
        if answered:
            session.add(Answer(attempt_id=attempt.id, question_id=question.id,
                               response_json={"value": "B"}))
        return exam.id, attempt.id, question.id


def test_autosave_and_submit_keep_the_saved_answer_and_score_consistent(subject_id, monkeypatch):
    exam_id, attempt_id, question_id = _attempt(subject_id, answered=True)
    answer_read = threading.Event()
    release_save = threading.Event()
    submit_started = threading.Event()
    submit_finished = threading.Event()
    errors = []
    original_get = Session.get

    def pause_save_after_attempt_read(session, entity, key, *args, **kwargs):
        result = original_get(session, entity, key, *args, **kwargs)
        if (threading.current_thread().name == "answer-save"
                and entity is ExamAttempt and key == attempt_id):
            answer_read.set()
            assert release_save.wait(timeout=5)
        return result

    monkeypatch.setattr(Session, "get", pause_save_after_attempt_read)

    def save():
        try:
            save_answer(attempt_id, question_id, AnswerSaveIn(response={"value": "A"}))
        except BaseException as exc:
            errors.append(exc)

    def submit():
        try:
            submit_started.set()
            submit_attempt(attempt_id)
        except BaseException as exc:
            errors.append(exc)
        finally:
            submit_finished.set()

    saver = threading.Thread(target=save, name="answer-save")
    submitter = threading.Thread(target=submit, name="answer-submit")
    try:
        saver.start()
        assert answer_read.wait(timeout=5)
        submitter.start()
        assert submit_started.wait(timeout=5)
        # Without a shared lock the submission commits against the old B.
        # With the lock it waits until this save is allowed to finish.
        submit_finished.wait(timeout=0.5)
        release_save.set()
        saver.join(timeout=8)
        submitter.join(timeout=8)
        assert not saver.is_alive() and not submitter.is_alive()
        assert not errors, errors
        with db_session() as session:
            answer = session.scalar(select(Answer).where(Answer.attempt_id == attempt_id))
            assert answer.response_json == {"value": "A"}
            assert answer.score == 5, "Submission must grade the answer committed by the earlier save"
            assert session.get(ExamAttempt, attempt_id).score == 5
    finally:
        release_save.set()
        saver.join(timeout=8)
        if submitter.ident is not None:
            submitter.join(timeout=8)
        with db_session() as session:
            session.delete(original_get(session, Exam, exam_id))


@pytest.mark.parametrize("returning", [False, True])
def test_deferred_submission_freezes_answers_and_grades_blanks_on_replay(client, subject_id, monkeypatch, returning):
    from app.db import get_engine
    from app.models import Job
    from app.services.jobs import runner

    engine = get_engine()
    if returning and not engine.dialect.update_returning:
        pytest.skip("SQLite does not support RETURNING")
    monkeypatch.setattr(engine.dialect, "update_returning", returning)
    exam_id, attempt_id, question_id = _attempt(subject_id, answered=True)
    with db_session() as session:
        blank = Question(exam_id=exam_id, ordinal=2, type="single", points=5, answer_json={"value": "A"})
        session.add(blank)
    save_answer(attempt_id, question_id, AnswerSaveIn(response={"value": "A"}))
    statements = []

    def record(conn, cursor, statement, *_):
        if "exam_attempts" in statement:
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        attempt, job = submit_attempt(attempt_id, defer_objective=True)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(statements) == (2 if returning else 3)
    assert ("RETURNING" in statements[0]) == returning
    assert job and attempt.status == attempt.grading_status == "grading"
    assert submit_attempt(attempt_id, defer_objective=True)[1] is None
    late = client.patch(f"/api/attempts/{attempt_id}/answers/{question_id}", json={"response": {"value": "B"}})
    assert late.status_code == 409
    with db_session() as session:
        assert session.get(Job, job).status == "queued"
        assert session.scalar(select(Answer).where(Answer.attempt_id == attempt_id)).score is None
    runner.dispatch(job, kind="grade_attempt")
    runner.dispatch(job, kind="grade_attempt")
    with db_session() as session:
        assert session.get(Job, job).status == "succeeded"
        final = session.get(ExamAttempt, attempt_id)
        assert final.score == 5 and final.max_score == 10
        assert {a.question_id: a.score for a in final.answers} == {question_id: 5, blank.id: 0}
        session.delete(session.get(Exam, exam_id))
        session.delete(session.get(Job, job))


def test_concurrent_first_saves_create_only_one_answer(subject_id, monkeypatch):
    exam_id, attempt_id, question_id = _attempt(subject_id)
    both_read = threading.Barrier(2)
    original_scalar = Session.scalar
    errors = []

    def pause_initial_answer_read(session, statement, *args, **kwargs):
        result = original_scalar(session, statement, *args, **kwargs)
        if any(item.get("entity") is Answer for item in getattr(statement, "column_descriptions", [])):
            try:
                # A shared attempt lock serializes the readers, so the first
                # must also be able to continue while the second is blocked.
                both_read.wait(timeout=0.5)
            except threading.BrokenBarrierError:
                pass
        return result

    monkeypatch.setattr(Session, "scalar", pause_initial_answer_read)

    def save(value):
        try:
            save_answer(attempt_id, question_id, AnswerSaveIn(response={"value": value}))
        except BaseException as exc:
            errors.append(exc)

    workers = [threading.Thread(target=save, args=(value,)) for value in ("A", "B")]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=8)
        assert not any(worker.is_alive() for worker in workers)
        assert not errors, errors
        with db_session() as session:
            answers = list(session.scalars(select(Answer).where(Answer.attempt_id == attempt_id)))
            assert len(answers) == 1
            assert answers[0].response_json["value"] in {"A", "B"}
    finally:
        for worker in workers:
            worker.join(timeout=8)
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))
