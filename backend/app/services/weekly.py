"""Calendar-week activity and current next steps, rebuilt from retained records."""

from bisect import bisect_right
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..constants import ATTEMPT_GRADED, ATTEMPT_IN_PROGRESS
from ..models import Exam, ExamAttempt, Mastery, ReviewCard, ReviewEvent, StudyChapter, StudyPlan, Subject, utcnow
from ..schemas import PracticeCounts, WeeklyPair, WeeklyReport
from .analytics import weakest_topics
from .history_cache import history_cache, read_snapshot
from .learning_evidence import DELAY, PAIR_PAGE_SIZE, EvidenceWindow, evidence


class _Activity(BaseModel):
    total_kp: int
    covered_kp: int
    covered_names: list[str]
    independent: PracticeCounts
    repeated: int
    manual: int
    drills: int
    pair_total: int
    pair_improved: int
    pair_lost: int
    pairs: list[WeeklyPair]
    due_times: list[datetime]


def _activity(db: Session, subject_id: str, snapshot: tuple | None, start: datetime, end: datetime,
              now: datetime, page: int) -> dict:
    # Collect at most ten adjacent pages per replay. Aggregate counts span the entire week.
    block_size = PAIR_PAGE_SIZE * (10 if snapshot else 1)
    offset = (page - 1) * PAIR_PAGE_SIZE
    block = offset // block_size * block_size
    key = (snapshot, "weekly", start, end, block)
    if snapshot and (cached := history_cache.get(key, now)):
        summary = _Activity.model_validate_json(cached)
    else:
        window = EvidenceWindow(start, min(end, now + timedelta(microseconds=1)), block, block_size)
        topics = evidence(db, subject_id, window=window)
        summary = _Activity(
            total_kp=len(topics), covered_kp=len(window.covered), independent=window.independent,
            covered_names=sorted(topics[kp].name for kp in window.covered)[:20],
            repeated=window.repeated, manual=window.manual, drills=window.drills,
            pair_total=window.pair_total, pair_improved=window.pair_improved, pair_lost=window.pair_lost,
            pairs=[WeeklyPair(kp_name=topics[kp].name, difficulty=base.difficulty,
                              initial_full=base.full, retest_full=sample.full) for kp, base, sample in window.pairs],
            due_times=sorted(t.baseline.at + DELAY for t in topics.values() if t.baseline),
        )
        if snapshot:
            # Once the week is complete, later weeks cannot change its counters as time advances.
            until = window.next_event if window.next_event < end else datetime.max
            history_cache.put(key, summary.model_dump_json().encode(), now, until)
    index = offset - block
    return summary.model_dump(exclude={"pairs", "due_times"}) | dict(
        due_retests=bisect_right(summary.due_times, now), pairs=summary.pairs[index:index + PAIR_PAGE_SIZE],
    )


def weekly_report(db: Session, subject_id: str, weeks_ago: int, time_zone: str, *, pair_page: int = 1) -> WeeklyReport:
    snapshot = read_snapshot(db, subject_id)
    if db.get(Subject, subject_id) is None:
        raise HTTPException(404, "学习空间不存在")
    plan = db.get(StudyPlan, subject_id)
    try:
        zone = ZoneInfo(plan.time_zone if plan else time_zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422, "请选择有效的周报时区") from exc
    now = utcnow()
    today = now.replace(tzinfo=timezone.utc).astimezone(zone).date()
    monday = today - timedelta(days=today.weekday())
    start = monday - timedelta(weeks=weeks_ago)

    def midnight(day):
        # Convert the two local midnights independently across daylight saving changes.
        return datetime.combine(day, time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)

    begin, end = midnight(start), midnight(start + timedelta(weeks=1))
    activity = _activity(db, subject_id, snapshot, begin, end, now, pair_page)
    stop = min(end, now + timedelta(microseconds=1))

    def during(column):
        return (column >= begin) & (column < stop)

    incomplete = db.scalar(select(func.count(ExamAttempt.id)).join(Exam).where(
        Exam.subject_id == subject_id, during(ExamAttempt.submitted_at), ExamAttempt.status != ATTEMPT_IN_PROGRESS,
        or_(ExamAttempt.status != ATTEMPT_GRADED, ExamAttempt.grading_status == "partial"),
    ))
    reviews = db.scalar(select(func.count(ReviewEvent.id)).join(ReviewCard).where(
        ReviewCard.subject_id == subject_id, during(ReviewEvent.created_at),
    ))
    chapters = db.scalar(select(func.count()).select_from(StudyChapter).where(
        StudyChapter.subject_id == subject_id, during(StudyChapter.completed_at),
    )) if plan else 0
    due = db.scalar(select(func.count(ReviewCard.id)).where(
        ReviewCard.subject_id == subject_id, ReviewCard.status == "active", ReviewCard.due_at <= now,
    ))
    weakest = db.execute(weakest_topics().where(Mastery.subject_id == subject_id).limit(5))
    return WeeklyReport(
        subject_id=subject_id, week_start=start, week_end=start + timedelta(days=6), time_zone=zone.key,
        refresh_at=midnight(monday + timedelta(weeks=1)),
        **activity, incomplete_exams=incomplete, reviews=reviews, chapters=chapters, due_reviews=due,
        pair_page=pair_page, pair_page_size=PAIR_PAGE_SIZE,
        weakest=[dict(kp_id=kp.id, kp_name=kp.name, score=row.score) for row, kp in weakest],
    )
