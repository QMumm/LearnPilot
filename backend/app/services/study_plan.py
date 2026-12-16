"""Daily review slots are projections of a goal and explicit learner decisions."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..mastery_safety import lock_learning_subject
from ..models import Material, MaterialChunk, StudyChapter, StudyPlan, Subject, utcnow
from ..schemas import StudyAction, StudyGoalIn

DAY = timedelta(days=1)
CONFLICT = "备考计划已有更新，请查看最新安排后再操作"


def _options(subject_id: str, ids: list[str] | None = None):
    # One anchor for each distinct heading within a material, including untitled notes.
    first = (select(MaterialChunk.material_id, MaterialChunk.heading,
                    func.min(MaterialChunk.ordinal).label("ordinal"))
             .join(Material, Material.id == MaterialChunk.material_id)
             .where(Material.subject_id == subject_id, Material.status == "ready")
             .group_by(MaterialChunk.material_id, MaterialChunk.heading))
    if ids is not None:
        # Saving a selection should only group chapters in the chosen materials.
        selected = select(MaterialChunk.material_id).where(MaterialChunk.id.in_(ids))
        first = first.where(Material.id.in_(selected))
    first = first.subquery()
    return (select(MaterialChunk.id.label("chunk_id"), Material.id.label("material_id"),
                   Material.title.label("material_title"), MaterialChunk.heading)
            .join(Material, Material.id == MaterialChunk.material_id)
            .join(first, (first.c.material_id == Material.id) & (first.c.heading == MaterialChunk.heading)
                  & (first.c.ordinal == MaterialChunk.ordinal)))


def chapter_options(session: Session, subject_id: str, query: str, offset: int) -> list[dict]:
    if session.get(Subject, subject_id) is None:
        raise HTTPException(404, "学习空间不存在")
    stmt = _options(subject_id)
    if query.strip():
        stmt = stmt.where(or_(Material.title.contains(query.strip(), autoescape=True),
                              MaterialChunk.heading.contains(query.strip(), autoescape=True)))
    stmt = stmt.order_by(Material.created_at.desc(), Material.id, MaterialChunk.ordinal, MaterialChunk.id)
    return [dict(row) for row in session.execute(stmt.offset(offset).limit(50)).mappings()]


def _local_day(instant: datetime, zone: ZoneInfo):
    return instant.replace(tzinfo=timezone.utc).astimezone(zone).date()


def read_plan(session: Session, subject_id: str, now: datetime) -> dict | None:
    plan = session.get(StudyPlan, subject_id)
    if plan is None:
        return None
    zone = ZoneInfo(plan.time_zone)
    today = _local_day(now, zone)
    tomorrow = datetime.combine(today + DAY, time.min, tzinfo=zone).astimezone(timezone.utc)
    rows = session.execute(
        select(StudyChapter, MaterialChunk.heading, Material.id, Material.title)
        .join(MaterialChunk, MaterialChunk.id == StudyChapter.chunk_id)
        .join(Material, Material.id == MaterialChunk.material_id)
        .where(StudyChapter.subject_id == subject_id, Material.subject_id == subject_id,
               Material.status == "ready", or_(StudyChapter.position >= 0,
                                               StudyChapter.completed_at >= now - 2 * DAY))
        .order_by(StudyChapter.position, StudyChapter.chunk_id)
    ).all()
    spent = sum(ch.minutes for ch, *_ in rows if ch.completed_at and _local_day(ch.completed_at, zone) == today)
    used = {today: spent}
    slots = []
    for chapter, heading, material_id, title in rows:
        if chapter.position < 0:
            continue
        day = None
        minutes = 0
        if chapter.completed_at:
            status, day, minutes = "done", _local_day(chapter.completed_at, zone), chapter.minutes
        elif chapter.skipped:
            status = "skipped"
        elif plan.paused:
            status = "paused"
        else:
            # Unfinished work rolls forward. A postponed chapter cannot block a free slot today.
            candidate = max(today, chapter.deferred_until or today)
            while candidate < plan.exam_date and plan.daily_minutes - used.get(candidate, 0) < 5:
                candidate += DAY
            if candidate >= plan.exam_date:
                status = "overflow"
            else:
                status, day = "scheduled", candidate
                minutes = min(20, plan.daily_minutes - used.get(day, 0))
                used[day] = used.get(day, 0) + minutes
        slots.append(dict(chunk_id=chapter.chunk_id, material_id=material_id, material_title=title,
                          heading=heading, status=status, day=day, minutes=minutes,
                          deferred_until=chapter.deferred_until))
    return dict(revision=plan.revision, exam_date=plan.exam_date, daily_minutes=plan.daily_minutes,
                time_zone=plan.time_zone, paused=plan.paused, today=today, refresh_at=tomorrow,
                days_left=(plan.exam_date - today).days, spent_today=spent, chapters=slots)


def _locked_plan(session: Session, subject_id: str, revision: int) -> StudyPlan | None:
    try:
        lock_learning_subject(session, subject_id)
    except ValueError as exc:
        raise HTTPException(404, "学习空间不存在") from exc
    plan = session.get(StudyPlan, subject_id)
    if (plan.revision if plan else 0) != revision:
        raise HTTPException(409, CONFLICT)
    return plan


def save_goal(session: Session, subject_id: str, goal: StudyGoalIn) -> dict:
    try:
        zone = ZoneInfo(goal.time_zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422, "请选择有效的备考时区") from exc
    ids = goal.chapter_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "请勿重复选择同一章节")
    plan = _locked_plan(session, subject_id, goal.expected_revision)
    now = utcnow()
    if not goal.paused and goal.exam_date <= _local_day(now, zone):
        raise HTTPException(422, "考试日期须晚于备考时区的今天")
    if ids and set(session.scalars(_options(subject_id, ids).where(MaterialChunk.id.in_(ids)))) != set(ids):
        raise HTTPException(409, "部分章节已失效，请重新选择当前空间的就绪资料")
    if plan is None:
        plan = StudyPlan(subject_id=subject_id)
        session.add(plan)
    plan.exam_date = goal.exam_date
    plan.time_zone = goal.time_zone
    plan.daily_minutes = goal.daily_minutes
    plan.paused = goal.paused
    plan.revision = goal.expected_revision + 1
    session.flush()
    previous = {row.chunk_id: row for row in session.scalars(select(StudyChapter).where(
        StudyChapter.subject_id == subject_id, or_(StudyChapter.position >= 0, StudyChapter.chunk_id.in_(ids))))}
    for key, chapter in previous.items():
        if key not in ids:
            if chapter.completed_at:
                chapter.position = -1  # Preserve completed work across deselection and re-selection.
            else:
                session.delete(chapter)
    for index, key in enumerate(ids):
        chapter = previous.get(key)
        if chapter is None:
            chapter = StudyChapter(subject_id=subject_id, chunk_id=key)
            session.add(chapter)
        chapter.position = index
        if chapter.deferred_until and chapter.deferred_until >= plan.exam_date:
            chapter.deferred_until = None
    session.flush()
    return read_plan(session, subject_id, now)


def update_chapter(session: Session, subject_id: str, chunk_id: str, change: StudyAction) -> dict:
    plan = _locked_plan(session, subject_id, change.expected_revision)
    now = utcnow()
    view = read_plan(session, subject_id, now)
    if not plan or plan.paused or not view or view["today"] != change.today:
        raise HTTPException(409, CONFLICT)
    slot = next((item for item in view["chapters"] if item["chunk_id"] == chunk_id), None)
    if slot is None:
        raise HTTPException(404, "计划中的章节已失效")
    chapter = session.get(StudyChapter, (subject_id, chunk_id))
    if change.action == "restore":
        chapter.skipped = False
        chapter.deferred_until = chapter.completed_at = None
        chapter.minutes = 0
    elif slot["status"] != "scheduled" or slot["day"] != change.today:
        raise HTTPException(409, CONFLICT)
    elif change.action == "complete":
        chapter.completed_at = now
        chapter.minutes = slot["minutes"]
        chapter.deferred_until = None
    elif change.action == "skip":
        chapter.skipped = True
        chapter.deferred_until = None
    else:
        if change.today + DAY >= plan.exam_date:
            raise HTTPException(422, "明天已到考试日，无法再延期")
        chapter.deferred_until = change.today + DAY
    plan.revision += 1
    session.flush()
    return read_plan(session, subject_id, now)
