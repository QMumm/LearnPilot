"""Measure weekly reports and retests on deterministic, disposable SQLite histories."""

import argparse
from datetime import datetime, timedelta
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import patch

from sqlalchemy import event
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 13, 22)  # Sunday UTC, including seven full study days.
SUBJECT = "history"


def seed(engine, weeks, *, end=NOW, subject_id=SUBJECT):
    from app.models import (Answer, Exam, ExamAttempt, KnowledgePoint, Question, ReviewCard,
                            ReviewEvent, Subject, TrainingItem, TrainingSession)

    days = weeks * 7
    with engine.begin() as connection:
        connection.execute(Subject.__table__.insert(), dict(id=subject_id, name="离线练习"))
        points = [f"{n:032x}" for n in range(48)]
        connection.execute(KnowledgePoint.__table__.insert(), [
            dict(id=kp, name=f"知识点 {n}", subject_id=subject_id) for n, kp in enumerate(points)
        ])
        for day in range(days):
            at = end - timedelta(days=days - day - 1, hours=12)
            paper = f"exam-{day}"
            connection.execute(Exam.__table__.insert(), dict(
                id=paper, subject_id=subject_id, title="模拟卷", status="ready", question_count=20, total_points=100))
            connection.execute(ExamAttempt.__table__.insert(), dict(
                id=paper, exam_id=paper, submitted_at=at, status="graded", grading_status="done"))
            questions, answers = [], []
            for i in range(20):
                key = f"{day * 20 + i:032x}"
                # One daily baseline rotates over eight topics. Two repeated stems,
                # one manual correction and one multi-topic item per paper.
                tags = [points[day % 8] if not i else points[8 + (day + i) % 40]]
                if i == 3:
                    tags.append(points[8 + (day + 4) % 40])
                stem = f"第{i + 1}题：给定第 {day if i < 18 else 0} 组数据，求第 {i} 步操作后的栈顶元素。"
                questions.append(dict(id=key, exam_id=paper, ordinal=i + 1, stem=stem, kp_ids_json=tags,
                                      solution_shown_at=at + timedelta(minutes=1) if i == 19 else None))
                answers.append(dict(id=key, attempt_id=paper, question_id=key, score=5 if (day + i) % 3 else 0,
                                    response_json={"value": "A"}, grading_source="manual" if i == 17 else "auto"))
            connection.execute(Question.__table__.insert(), questions)
            connection.execute(Answer.__table__.insert(), answers)
            connection.execute(ReviewCard.__table__.insert(), dict(
                id=paper, subject_id=subject_id, question_id=key, source_answer_id=key, source_attempt_id=paper, due_at=at))
            connection.execute(ReviewEvent.__table__.insert(), dict(
                card_id=paper, is_correct=True, created_at=at + timedelta(hours=1)))
            connection.execute(TrainingSession.__table__.insert(), dict(
                id=paper, subject_id=subject_id, status="completed", target_kp_ids_json=[points[8]]))
            connection.execute(TrainingItem.__table__.insert(), [dict(
                session_id=paper, ordinal=i, kp_id=points[8], score=5, answered=True,
                answered_at=at + timedelta(hours=2, minutes=i), payload_json={"stem": f"专项练习 {day}-{i}"},
            ) for i in range(4)])
            if day >= 7:
                kp = points[(day - 7) % 8]
                session = f"retest-{day}"
                connection.execute(TrainingSession.__table__.insert(), dict(
                    id=session, subject_id=subject_id, status="completed", target_kp_ids_json=[kp],
                    config_json={"retest_answer_id": f"{(day - 7) * 20:032x}"}))
                connection.execute(TrainingItem.__table__.insert(), dict(
                    session_id=session, kp_id=kp, answered=True, score=5 if day % 2 else 0,
                    answered_at=at + timedelta(hours=3), payload_json={"stem": f"隔周复测 {day}", "difficulty": 3}))


def measure(engine, read, repeats):
    from app.services.history_cache import history_cache

    statements = 0

    def count(*_):
        nonlocal statements
        statements += 1

    def run():
        with Session(engine) as db:
            return read(db)

    expected = run()  # Warm SQL compilation and the page cache before timing.
    before = history_cache.snapshot()
    timings = []
    for _ in range(repeats):
        start = time.perf_counter()
        result = run()
        timings.append(round((time.perf_counter() - start) * 1000, 2))
        if result != expected:
            raise RuntimeError("Unstable learning report")
    gc.collect()
    event.listen(engine, "before_cursor_execute", count)
    tracemalloc.start()
    try:
        result = run()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
        event.remove(engine, "before_cursor_execute", count)
    if result != expected:
        raise RuntimeError("Unstable traced report")
    data = [row.model_dump(mode="json") for row in result] if isinstance(result, list) else result.model_dump(mode="json")
    # The fixture fits a single page. Compare all legacy fields with the pre-pagination baseline.
    comparable = data if isinstance(data, list) else {k: v for k, v in data.items() if not k.startswith("pair_")}
    digest = sha256(json.dumps(comparable, sort_keys=True).encode()).hexdigest()
    after = history_cache.snapshot()
    hits = after["hits"] - before["hits"]
    if after["limit_mb"] and hits != repeats + 1:
        raise RuntimeError("Expected all repeated history reads to reuse their summaries")
    return data, dict(median_ms=statistics.median(timings), samples_ms=timings, python_peak_bytes=peak,
                      statements=statements, result_sha256=digest, cache_hits_including_trace=hits,
                      full_sha256=sha256(json.dumps(data, sort_keys=True).encode()).hexdigest())


def benchmark(path, weeks, repeats):
    from app.db import Base, _create_engine
    from app.services import learning_evidence, weekly

    engine = _create_engine(f"sqlite:///{path.as_posix()}")
    try:
        Base.metadata.create_all(engine)
        seed(engine, weeks)
        with patch.object(weekly, "utcnow", lambda: NOW), patch.object(learning_evidence, "utcnow", lambda: NOW):
            report, weekly_stats = measure(engine, lambda db: weekly.weekly_report(db, SUBJECT, 0, "UTC"), repeats)
            topics, retest_stats = measure(engine, lambda db: learning_evidence.retest_topics(db, SUBJECT), repeats)
        if (report["independent"]["total"], report["repeated"], report["manual"], report["drills"],
                report["reviews"], len(report["pairs"])) != (119, 14, 7, 28, 7, 7):
            raise RuntimeError("Incorrect weekly totals")
        improved = sum(not p["initial_full"] and p["retest_full"] for p in report["pairs"])
        lost = sum(p["initial_full"] and not p["retest_full"] for p in report["pairs"])
        if (report["pair_total"], report["pair_page"], report["pair_improved"], report["pair_lost"]) != (7, 1, improved, lost):
            raise RuntimeError("Incorrect pair summary")
        if (sum(t["retested"]["total"] for t in topics) != 7 * (weeks - 1)
                or sum(t["due"] for t in topics) != report["due_retests"]):
            raise RuntimeError("Incorrect retest totals")
        return dict(weeks=weeks, answers=140 * weeks, drills=28 * weeks, retests=7 * (weeks - 1),
                    reviews=7 * weeks, weekly=weekly_stats, retest_topics=retest_stats)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weeks", type=int, nargs="+", default=[8, 104])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--cache-mb", type=int, default=8, help="Use 0 to measure full replays")
    parser.add_argument("--compare", type=Path, help="Require matching report digests at each requested history length")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 50 or not all(2 <= w <= 520 for w in args.weeks):
        parser.error("Expected 2–520 weeks and 1–50 repeats")
    if not 0 <= args.cache_mb <= 128:
        parser.error("Expected 0–128 MiB for the history cache")
    if args.output.exists():
        parser.error("Choose a new output file")
    sys.path.insert(0, str(ROOT / "backend"))
    with tempfile.TemporaryDirectory(prefix="learnpilot-history-") as scratch:
        os.environ.update(LEARNPILOT_DATA_DIR=scratch, DATABASE_URL="", LLM_PROVIDER="mock", WORKER_THREADS="0",
                          HISTORY_CACHE_MB=str(args.cache_mb))
        runs = [benchmark(Path(scratch) / f"{i}.db", weeks, args.repeats) for i, weeks in enumerate(args.weeks)]
    result = dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version, system=platform.system(),
                  history_cache_mb=args.cache_mb, runs=runs)
    if args.compare:
        prior = {r["weeks"]: r for r in json.loads(args.compare.read_text(encoding="utf-8"))["runs"]}
        for row in runs:
            for view in ("weekly", "retest_topics"):
                reference = prior.get(row["weeks"], {}).get(view, {})
                if (row[view]["result_sha256"] != reference.get("result_sha256")
                        or ("full_sha256" in reference and row[view]["full_sha256"] != reference["full_sha256"])):
                    raise RuntimeError(f"Missing or mismatched {view} baseline for {row['weeks']} weeks")
        result["matched_baseline"] = True
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
