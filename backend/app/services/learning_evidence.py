"""Replay answer history without counting feedback, regrades or repeated stems as new tests."""

from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from heapq import merge
import re
import unicodedata

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..constants import ATTEMPT_GRADED, GRADING_SOURCE_AI, GRADING_SOURCE_AUTO, GRADING_SOURCE_MANUAL
from ..models import (
    Answer, Exam, ExamAttempt, KnowledgePoint, Question, ReviewCard, ReviewEvent,
    TrainingItem, TrainingSession, utcnow,
)
from ..schemas import PracticeCounts, RetestTopic
from .grading import _has_response
from .history_cache import history_cache, read_snapshot

DELAY = timedelta(days=7)
PAIR_PAGE_SIZE = 20
_RETEST_ROWS = TypeAdapter(list[RetestTopic])


def _stem_digest(stem: str) -> bytes:
    # Ignore presentation and numbering, but retain mathematical operators and digits.
    text = unicodedata.normalize("NFKC", stem).casefold().strip()
    text = re.sub(r"^(?:第\s*\d+\s*题\s*[:、.]?|\d+\s*[、)]|\d+\.\s+)", "", text)
    text = re.sub(r"[\s,。;:!?、\u200b]+", "", text).strip(".")
    return sha256(text.encode()).digest() if text else b""


def stem_key(stem: str) -> str:
    return _stem_digest(stem).hex()


def unavailable_stems(db: Session, subject_id: str) -> Iterator[str]:
    """Also exclude unattempted papers and sessions, which can already be previewed."""
    papers = select(Question.stem).join(Exam).where(Exam.subject_id == subject_id)
    drills = select(TrainingItem.payload_json["stem"].as_string()).join(TrainingSession).where(
        TrainingSession.subject_id == subject_id, TrainingItem.stage != "explain",
    )
    with db.scalars(papers.union_all(drills).execution_options(yield_per=256)) as stems:
        for stem in stems:
            yield stem_key(stem or "")


@dataclass(frozen=True, slots=True)
class Sample:
    id: str
    at: datetime
    difficulty: int
    full: bool


@dataclass(slots=True)
class _Event:
    sample: Sample
    ordinal: int
    key: bytes
    ids: list[str]
    valid: bool
    manual: bool = False
    source: str | None = None
    referenced: bool = False

    def order(self):
        return self.sample.at, self.ordinal, self.sample.id


@dataclass
class EvidenceWindow:
    """Count answers once, including questions tagged with several topics."""

    start: datetime
    stop: datetime
    pair_offset: int = 0
    pair_limit: int = PAIR_PAGE_SIZE
    next_event: datetime = datetime.max
    covered: set[str] = field(default_factory=set)
    independent: PracticeCounts = field(default_factory=PracticeCounts)
    repeated: int = 0
    manual: int = 0
    drills: int = 0
    pair_total: int = 0
    pair_improved: int = 0
    pair_lost: int = 0
    pairs: list[tuple[str, Sample, Sample]] = field(default_factory=list)

    def includes(self, at: datetime | None) -> bool:
        if at is not None and self.stop <= at < self.next_event:
            self.next_event = at
        return at is not None and self.start <= at < self.stop

    def record_pair(self, kp_id: str, base: Sample, retest: Sample) -> None:
        self.covered.add(kp_id)
        if self.pair_offset <= self.pair_total < self.pair_offset + self.pair_limit:
            self.pairs.append((kp_id, base, retest))
        self.pair_total += 1
        self.pair_improved += int(not base.full and retest.full)
        self.pair_lost += int(base.full and not retest.full)


def _record(counts: PracticeCounts, full: bool) -> None:
    counts.total += 1
    counts.full_marks += int(full)


@dataclass
class Topic:
    name: str
    independent: PracticeCounts = field(default_factory=PracticeCounts)
    repeated: PracticeCounts = field(default_factory=PracticeCounts)
    paired_initial: PracticeCounts = field(default_factory=PracticeCounts)
    retested: PracticeCounts = field(default_factory=PracticeCounts)
    after_solution: int = 0
    manual: int = 0
    recent: deque[Sample] = field(default_factory=lambda: deque(maxlen=2))
    baseline: Sample | None = None
    pending: dict[str, tuple[str, str]] = field(default_factory=dict)

    def difficulty(self, selected: int) -> tuple[int, str]:
        if len(self.recent) == 2:
            first, last = self.recent
            if first.difficulty == last.difficulty and first.full == last.full:
                if last.full:
                    return min(5, last.difficulty + 1), "连续两道同级新题满分"
                return max(1, last.difficulty - 1), "连续两道同级新题失分，先讲解再练习"
        return selected, "未达到调整条件，沿用所选难度"

    def report(self, kp_id: str, now: datetime | None = None) -> RetestTopic:
        now = now or utcnow()
        base = self.baseline
        due_at = base.at + DELAY if base else None
        session_id, status = self.pending.get(base.id, (None, None)) if base else (None, None)
        return RetestTopic(
            kp_id=kp_id, kp_name=self.name, independent=self.independent, repeated=self.repeated,
            paired_initial=self.paired_initial, retested=self.retested, manual=self.manual,
            after_solution=self.after_solution, baseline_id=base.id if base else None,
            difficulty=base.difficulty if base else None, due_at=due_at,
            due=due_at is not None and now >= due_at, session_id=session_id, session_status=status,
        )


def _exam_rows(subject_id: str, *columns):
    return select(*columns).select_from(Exam).join(ExamAttempt, ExamAttempt.exam_id == Exam.id).join(
        Answer, Answer.attempt_id == ExamAttempt.id,
    ).join(Question, Question.id == Answer.question_id).where(
        Exam.subject_id == subject_id, Question.exam_id == Exam.id, ExamAttempt.submitted_at.is_not(None),
    )


def _shown_solutions(db: Session, subject_id: str) -> dict[bytes, datetime]:
    # An earlier display may belong to a different copy of the same normalized question.
    shown = {}
    rows = _exam_rows(subject_id, Question.stem, Question.solution_shown_at).where(
        Question.solution_shown_at.is_not(None),
    )
    for stem, at in db.execute(rows.execution_options(yield_per=256)):
        key = _stem_digest(stem)
        shown[key] = min(shown.get(key, datetime.max), at)
    return shown


def _exam_events(db: Session, subject_id: str):
    # Let SQLite check membership once per answer without keeping every past source in Python.
    source = TrainingSession.config_json["retest_answer_id"].as_string()
    sources = select(source).join(TrainingItem, TrainingItem.session_id == TrainingSession.id).where(
        TrainingSession.subject_id == subject_id, source.is_not(None), TrainingItem.answered.is_(True),
    )
    rows = _exam_rows(
        subject_id, ExamAttempt.submitted_at, Question.ordinal, Answer.id, Question.stem,
        Question.kp_ids_json, Question.difficulty, Question.points, ExamAttempt.status,
        Answer.score, Answer.grading_source, Answer.needs_review, Answer.response_json, Answer.id.in_(sources),
    ).order_by(ExamAttempt.submitted_at, Question.ordinal, Answer.id)
    for at, ordinal, aid, stem, ids, level, points, status, score, grader, review, response, referenced in db.execute(
        rows.execution_options(yield_per=256)
    ):
        valid = (status == ATTEMPT_GRADED and not review and score is not None
                 and grader in (GRADING_SOURCE_AI, GRADING_SOURCE_AUTO)
                 and points > 0 and 1 <= level <= 5 and _has_response(response))
        sample = Sample(aid, at, level, valid and score + 1e-6 >= points)
        yield _Event(sample, ordinal, _stem_digest(stem), ids, valid,
                     manual=grader == GRADING_SOURCE_MANUAL, referenced=referenced)


def _training_events(db: Session, subject_id: str, topics: dict[str, Topic], window: EvidenceWindow | None):
    sessions = select(
        TrainingSession.id, TrainingSession.status, TrainingSession.target_kp_ids_json,
        TrainingSession.config_json["retest_answer_id"].as_string(),
        TrainingItem.answered_at, TrainingItem.answered, TrainingItem.created_at, TrainingItem.score,
        TrainingItem.payload_json["stem"].as_string(), TrainingItem.payload_json["difficulty"].as_integer(),
        TrainingItem.kp_id, TrainingItem.ordinal, TrainingItem.stage,
    ).outerjoin(TrainingItem, TrainingItem.session_id == TrainingSession.id).where(
        TrainingSession.subject_id == subject_id,
    ).order_by(func.coalesce(TrainingItem.answered_at, TrainingItem.created_at), TrainingItem.ordinal, TrainingSession.id)
    for sid, status, targets, source, answered_at, answered, created, score, stem, level, kp, ordinal, stage in db.execute(
        sessions.execution_options(yield_per=256)
    ):
        if not answered:
            if source and window is None:
                for kp_id in targets:
                    if kp_id in topics:
                        topics[kp_id].pending[source] = (sid, status)
            continue
        if (window and window.includes(answered_at) and stage != "explain" and not source and score is not None):
            window.drills += 1
        if not stem:
            continue
        # Legacy drills only exclude reused stems. They never supply independent scores.
        at = answered_at or created
        sample = Sample(sid, at, level, score is not None and score + 1e-6 >= 5)
        valid = answered_at is not None and score is not None
        yield _Event(sample, ordinal, _stem_digest(stem), [kp] if source else [], valid, source=source)


def evidence(db: Session, subject_id: str, *, window: EvidenceWindow | None = None) -> dict[str, Topic]:
    """Replay both ordered cursors without materializing the subject's full answer history."""
    topics = {kp: Topic(name) for kp, name in db.execute(select(
        KnowledgePoint.id, KnowledgePoint.name,
    ).where(KnowledgePoint.subject_id == subject_id))}
    if not topics and window is None:
        return topics
    seen: set[bytes] = set()
    originals: dict[tuple[str, str], Sample] = {}
    shown = _shown_solutions(db, subject_id)
    events = merge(_exam_events(db, subject_id), _training_events(db, subject_id, topics, window), key=_Event.order)
    for event in events:
        sample, key = event.sample, event.key
        exposed = shown.get(key, datetime.max) <= sample.at
        repeated = key in seen or exposed
        seen.add(key)
        tagged = [kp for kp in dict.fromkeys(event.ids or []) if kp in topics]
        in_window = window is not None and window.includes(sample.at)
        if in_window and not event.source:
            if event.manual:
                window.manual += 1
            elif event.valid and key and tagged:
                if repeated:
                    window.repeated += 1
                else:
                    _record(window.independent, sample.full)
                    window.covered.update(tagged)
        for kp_id in tagged:
            topic = topics[kp_id]
            if event.manual:
                topic.manual += 1
            if not event.valid or not key:
                if not repeated:
                    topic.recent.clear()
                continue
            if repeated:
                _record(topic.repeated, sample.full)
                topic.after_solution += int(exposed)
                continue
            if event.source:
                # A correction to an earlier cycle must not invalidate a later
                # pair or silently attach this result to another initial answer.
                base = originals.pop((kp_id, event.source), None)
                if (not base or sample.at < base.at + DELAY
                        or base.difficulty != sample.difficulty):
                    continue
                _record(topic.paired_initial, base.full)
                _record(topic.retested, sample.full)
                if in_window:
                    window.record_pair(kp_id, base, sample)
                topic.baseline = None
            else:
                _record(topic.independent, sample.full)
                if event.referenced:
                    originals[kp_id, sample.id] = sample
                if not topic.baseline:
                    topic.baseline = sample
            topic.recent.append(sample)

    return topics


def _add_review_counts(db: Session, subject_id: str, topics: dict[str, Topic]) -> None:
    # Reviews never affect the adaptive level or baseline. Only the retest view needs this detail.
    reviews = select(Question.kp_ids_json, Question.solution_shown_at, ReviewEvent.created_at,
                     ReviewEvent.is_correct).select_from(ReviewCard).join(
        Question, Question.id == ReviewCard.question_id,
    ).join(ReviewEvent, ReviewEvent.card_id == ReviewCard.id).where(ReviewCard.subject_id == subject_id)
    for ids, displayed, at, correct in db.execute(reviews.execution_options(yield_per=256)):
        for kp_id in dict.fromkeys(ids or []):
            if topic := topics.get(kp_id):
                _record(topic.repeated, correct)
                topic.after_solution += int(bool(displayed and displayed <= at))


def retest_topics(db: Session, subject_id: str) -> list[RetestTopic]:
    snapshot = read_snapshot(db, subject_id)
    now = utcnow()
    key = (snapshot, "retests")
    if snapshot and (cached := history_cache.get(key, now)):
        rows = _RETEST_ROWS.validate_json(cached)
        for row in rows:
            if row.due_at is not None:
                # The wire serializer adds Z to the database's naive UTC timestamps.
                row.due_at = row.due_at.replace(tzinfo=None)
                row.due = row.due_at <= now
        return rows
    topics = evidence(db, subject_id)
    if topics:
        _add_review_counts(db, subject_id, topics)
    rows = [t.report(kp, now) for kp, t in topics.items()
            if t.independent.total or t.repeated.total or t.manual]
    rows.sort(key=lambda r: (r.due_at or datetime.max, r.kp_name, r.kp_id))
    if snapshot and rows:
        history_cache.put(key, _RETEST_ROWS.dump_json(rows), now)
    return rows
