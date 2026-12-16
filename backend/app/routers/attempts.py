"""Attempt lifecycle: autosave, submit, report, manual grading."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import JSON, bindparam, select, text, update

from ..capacity import submission_mark
from ..constants import ATTEMPT_IN_PROGRESS, JOB_KIND_GRADE_ATTEMPT
from ..db import db_session
from ..models import Answer, Exam, ExamAttempt, GradeRevision, Question, QuestionIssue, new_id, utcnow
from ..schemas import (
    AnswerSaveIn,
    AttemptDetail,
    AttemptReport,
    AttemptOut,
    GradeRevisionOut,
    ManualGradeIn,
    QuestionIssueIn,
    QuestionIssueOut,
    QuestionSources,
)
from ..serializers import answer_out, attempt_out, exam_out, question_out
from ..services import grading, jobs
from ..services.report import ReportNotReadyError, build_attempt_report, question_sources

router = APIRouter()


def _load_attempt(session, attempt_id: str) -> ExamAttempt:  # noqa: ANN001
    attempt = session.get(ExamAttempt, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=404, detail="作答记录不存在")
    return attempt


@router.get("/attempts/{attempt_id}", response_model=AttemptDetail)
def get_attempt(attempt_id: str) -> dict:
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        exam = session.get(Exam, attempt.exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="试卷不存在")
        questions = list(
            session.scalars(
                select(Question).where(Question.exam_id == exam.id).order_by(Question.ordinal)
            )
        )
        answers = list(
            session.scalars(select(Answer).where(Answer.attempt_id == attempt_id))
        )
        return {
            "attempt": attempt_out(attempt),
            "exam": exam_out(exam),
            "questions": [question_out(question) for question in questions],
            "answers": [answer_out(answer) for answer in answers],
        }


# Acquire SQLite's writer lock and check both ownership and status in the same
# statement. On conflict only the response and timestamp may change.
_SAVE_SQLITE = text("""
    INSERT INTO answers (id, attempt_id, question_id, response_json, updated_at,
                         auto_graded, needs_review, grading_source, ai_feedback_json)
    SELECT :id, a.id, q.id, :response, :now, 0, 0, '', '{}'
    FROM exam_attempts AS a JOIN questions AS q ON q.exam_id = a.exam_id
    WHERE a.id = :attempt_id AND q.id = :question_id AND a.status = :active
    ON CONFLICT (attempt_id, question_id) DO UPDATE SET
        response_json = excluded.response_json, updated_at = excluded.updated_at
""").bindparams(bindparam("response", type_=JSON))


@router.patch("/attempts/{attempt_id}/answers/{question_id}", response_model=AttemptOut)
def save_answer(attempt_id: str, question_id: str, payload: AnswerSaveIn) -> dict:
    with db_session() as session:
        sqlite = session.get_bind().dialect.name == "sqlite"
        if sqlite:
            saved = session.execute(_SAVE_SQLITE, {
                "id": new_id(), "attempt_id": attempt_id, "question_id": question_id,
                "response": payload.response or {}, "now": utcnow(), "active": ATTEMPT_IN_PROGRESS,
            })
        else:
            session.execute(update(ExamAttempt).where(ExamAttempt.id == attempt_id)
                            .values(status=ExamAttempt.status))
        attempt = _load_attempt(session, attempt_id)
        if attempt.status != ATTEMPT_IN_PROGRESS:
            raise HTTPException(status_code=409, detail="试卷已交卷，不能再修改答案")
        if sqlite:
            if saved.rowcount != 1:
                raise HTTPException(status_code=404, detail="题目不属于该试卷")
            return attempt_out(attempt)
        question = session.get(Question, question_id)
        if question is None or question.exam_id != attempt.exam_id:
            raise HTTPException(status_code=404, detail="题目不属于该试卷")
        answer = session.scalar(
            select(Answer).where(
                Answer.attempt_id == attempt_id, Answer.question_id == question_id
            )
        )
        if answer is None:
            answer = Answer(attempt_id=attempt_id, question_id=question_id)
            session.add(answer)
        answer.response_json = payload.response or {}
        session.add(answer)
        session.flush()
        return attempt_out(attempt)


@router.post("/attempts/{attempt_id}/submit", response_model=AttemptOut)
def submit_attempt(attempt_id: str) -> dict:
    submission_mark("routing")
    try:
        attempt, job_id = grading.submit_attempt(attempt_id, defer_objective=jobs.runner.running)
        submission_mark("commit")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job_id is None:
        return attempt_out(attempt)
    jobs.runner.dispatch_staged(JOB_KIND_GRADE_ATTEMPT, attempt_id, job_id)
    if jobs.runner.running:
        # Acknowledgement is the committed submission. Reports track the
        # asynchronous outcome; synchronous local mode returns the final grade.
        return attempt_out(attempt)
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        return attempt_out(attempt)


@router.get("/attempts/{attempt_id}/report", response_model=AttemptReport)
def get_report(attempt_id: str) -> dict:
    try:
        return build_attempt_report(attempt_id)
    except ReportNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/attempts/{attempt_id}/solutions-shown", status_code=204)
def solutions_shown(attempt_id: str, question_id: str | None = None) -> None:
    """Record first display of the report or one review solution, independently of polling GETs."""
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        if attempt.status == ATTEMPT_IN_PROGRESS or not attempt.submitted_at:
            raise HTTPException(status_code=409, detail="交卷后才能查看答案与解析")
        statement = update(Question).where(
            Question.exam_id == attempt.exam_id, Question.solution_shown_at.is_(None),
        )
        if question_id is not None:
            statement = statement.where(Question.id == question_id)
        session.execute(statement.values(solution_shown_at=utcnow()))


def _report_question(session, attempt_id: str, question_id: str, *, write: bool = False):
    if write:
        # Serialize upsert/delete on the attempt even before the first flag exists.
        session.execute(update(ExamAttempt).where(ExamAttempt.id == attempt_id)
                        .values(status=ExamAttempt.status))
    attempt = _load_attempt(session, attempt_id)
    if attempt.status == ATTEMPT_IN_PROGRESS:
        raise HTTPException(status_code=409, detail="交卷后才能复核题目")
    row = session.execute(select(Exam, Question).join(Question).where(
        Exam.id == attempt.exam_id, Question.id == question_id,
    )).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="题目不属于该试卷")
    return row


@router.get("/attempts/{attempt_id}/questions/{question_id}/sources", response_model=QuestionSources)
def get_sources(attempt_id: str, question_id: str) -> dict:
    with db_session() as session:
        exam, question = _report_question(session, attempt_id, question_id)
        return question_sources(session, exam, question)


@router.put("/attempts/{attempt_id}/questions/{question_id}/issue", response_model=QuestionIssueOut)
def save_issue(attempt_id: str, question_id: str, payload: QuestionIssueIn):
    with db_session() as session:
        _report_question(session, attempt_id, question_id, write=True)
        issue = session.get(QuestionIssue, (attempt_id, question_id))
        if issue is None:
            issue = QuestionIssue(attempt_id=attempt_id, question_id=question_id)
            session.add(issue)
        issue.category = payload.category
        issue.note = payload.note.strip()
        session.flush()
        return issue


@router.delete("/attempts/{attempt_id}/questions/{question_id}/issue", status_code=204)
def remove_issue(attempt_id: str, question_id: str) -> None:
    with db_session() as session:
        _report_question(session, attempt_id, question_id, write=True)
        issue = session.get(QuestionIssue, (attempt_id, question_id))
        if issue is not None:
            session.delete(issue)


@router.get("/attempts/{attempt_id}/questions/{question_id}/revisions", response_model=list[GradeRevisionOut])
def get_revisions(attempt_id: str, question_id: str, before: int | None = Query(None, ge=1, le=2147483647)):
    with db_session() as session:
        _report_question(session, attempt_id, question_id)
        query = select(GradeRevision).where(GradeRevision.attempt_id == attempt_id,
                                            GradeRevision.question_id == question_id)
        if before is not None:
            query = query.where(GradeRevision.revision < before)
        return list(session.scalars(query.order_by(GradeRevision.revision.desc()).limit(20)))


@router.post("/attempts/{attempt_id}/answers/{question_id}/grade", response_model=AttemptOut)
def manual_grade(attempt_id: str, question_id: str, payload: ManualGradeIn) -> dict:
    try:
        grading.apply_manual_grade(attempt_id, question_id, payload.score, payload.feedback, payload.expected_revision)
    except grading.StaleGradeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with db_session() as session:
        attempt = _load_attempt(session, attempt_id)
        return attempt_out(attempt)
