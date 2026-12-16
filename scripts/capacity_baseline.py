"""Run synchronized exam bursts against a disposable loopback LearnPilot server."""

import argparse
import asyncio
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager, closing, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
import json
import math
import multiprocessing
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import time

from recovery_drill import Account, HANDOUT, Material, Paper, check_draft, draft_answer, verify_accounts

ROOT = Path(__file__).resolve().parents[1]
CREATIONS = {"ingest": "/api/materials", "create_exam": "/api/exams", "training_plan": "/api/training/sessions"}


def summary(samples):
    durations = sorted(ms for status, ms in samples if status in (200, 201))

    def percentile(p):
        return round(durations[math.ceil(p * len(durations)) - 1], 2) if durations else None

    return {"requests": len(samples), "status": dict(Counter(str(status) for status, _ in samples)),
            "p50_ms": percentile(.50), "p95_ms": percentile(.95), "p99_ms": percentile(.99)}


@dataclass(frozen=True)
class Schedule:
    duration: int
    interval_ms: int
    window: int

    @property
    def slots(self):
        return math.ceil(self.duration * 1000 / self.interval_ms)

    async def ticks(self, start):
        """Skip elapsed slots instead of creating overlapping writes or a catch-up storm."""
        for slot in range(self.slots):
            scheduled = start + slot * self.interval_ms / 1000
            delay = scheduled - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)
            if time.perf_counter() < min(start + self.duration, scheduled + self.interval_ms / 1000):
                yield slot
        await asyncio.sleep(max(0, start + self.duration - time.perf_counter()))


class Measurements:
    """Keep completed requests in disjoint time windows and report global percentiles separately."""

    def __init__(self, schedule, data_dir):
        self.schedule = schedule
        self.data_dir = data_dir
        self.samples = defaultdict(list)
        self.windows = defaultdict(lambda: defaultdict(list))
        self.resources = []
        self.start = time.perf_counter()

    def record(self, label, status, elapsed, finished):
        sample = (status, elapsed)
        self.samples[label].append(sample)
        if self.schedule:
            bucket = int((finished - self.start) // self.schedule.window)
            self.windows[bucket][label].append(sample)

    @asynccontextmanager
    async def observing(self, snapshot):
        if not self.schedule:
            yield
            return
        stop = asyncio.Event()
        observer = asyncio.create_task(self._observe(snapshot, stop))
        try:
            yield
        finally:
            # Let an in-flight HTTP read finish before closing its connection.
            stop.set()
            await observer

    async def _observe(self, snapshot, stop):
        import httpx

        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), self.schedule.window)
                return
            except TimeoutError:
                pass
            try:
                stats = await snapshot()
            except (httpx.HTTPError, ValueError):
                # An overloaded ordinary lane must not cancel the exam.
                self.resources.append({"elapsed_seconds": round(time.perf_counter() - self.start, 3),
                                       "unavailable": True})
            else:
                await self.collect(stats)

    async def collect(self, stats):
        self.resources.append({"elapsed_seconds": round(time.perf_counter() - self.start, 3),
                               "wal_bytes": await asyncio.to_thread(wal_bytes, self.data_dir),
                               "resources": stats["resources"], "warnings": stats["health"]["warnings"],
                               "disk_free_mb": stats["health"]["disk_free_mb"],
                               "exam_waiting": stats["lanes"]["exam_write"]["waiting"],
                               "history_waiting": stats["history_reads"]["waiting"],
                               "pending_jobs": stats["workers"]["pending_notifications"]})

    def report(self, completed, elapsed):
        plan = self.schedule
        if not plan:
            return {}
        return {"sustained": {
            "duration_seconds": plan.duration, "interval_ms": plan.interval_ms,
            "planned_rounds": plan.slots, "missed_rounds": plan.slots - completed,
            "schedule_met": plan.slots == completed,
            "window_seconds": plan.window, "resource_samples": self.resources,
            "windows": [{"start_seconds": i * plan.window,
                         "end_seconds": round(min((i + 1) * plan.window, elapsed), 3),
                         "phases": {name: summary(rows) for name, rows in self.windows[i].items()}}
                        for i in range(max(self.windows, default=-1) + 1)],
        }}


def wal_bytes(data_dir):
    """Only inspect files in the benchmark's disposable installation, never the live app."""
    total = 0
    try:
        files = [data_dir / "learnpilot.db-wal", data_dir / "accounts.db-wal",
                 *(data_dir / "users").glob("*/learnpilot.db-wal")]
        for path in files:
            with suppress(FileNotFoundError):  # last SQLite connection closed during the sample
                total += path.stat().st_size
    except OSError:
        return None
    return total


def valid_progress(response, job, ref):
    if not response.headers.get("content-type", "").startswith("text/event-stream"):
        return False
    blocks = response.text.replace("\r\n", "\n").strip().split("\n\n")
    if blocks.pop() != "event: done\ndata: {}":
        return False
    succeeded = False
    for block in blocks:
        if block.startswith(":"):
            continue
        if succeeded or not block.startswith("event: job\ndata: "):
            return False
        row = json.loads(block.split("data: ", 1)[1])
        if row["id"] != job or row["ref_id"] != ref or row["kind"] != "ingest":
            return False
        if row["status"] not in ("queued", "running", "succeeded"):
            return False
        succeeded = row["status"] == "succeeded"
    return succeeded


def history_subject_id(sid):
    # Distinct per reader and disjoint from the app's hex IDs.
    return "h" + sid[:31]


def seed(username, password, questions, reviewer, chapters=0, producer=False, history_weeks=0, history_end=None):
    from sqlalchemy import select
    from app import auth
    from app.db import db_session
    from app.models import (Answer, Exam, ExamAttempt, GradeRevision, KnowledgePoint, Mastery,
                            Material, MaterialChunk, Question, Subject, StudyChapter, StudyPlan, utcnow)
    from app.tenancy import tenant_scope

    user = auth.create_user(username, password)
    with tenant_scope(user["id"]), db_session() as session:
        sid = session.scalar(select(Subject.id))
        if reviewer and not producer and history_weeks:
            from history_baseline import seed as seed_history

            seed_history(session.get_bind(), history_weeks, end=history_end, subject_id=history_subject_id(sid))
        if producer:
            from app.models import ChunkKP

            material = Material(subject_id=sid, title="Synthetic handout", status="ready")
            point = KnowledgePoint(subject_id=sid, name="栈")
            session.add_all([material, point])
            session.flush()
            chunk = MaterialChunk(material_id=material.id, text=HANDOUT)
            session.add(chunk)
            session.flush()
            session.add(ChunkKP(chunk_id=chunk.id, kp_id=point.id))
            return sid, material.id, [point.id], None
        points = [KnowledgePoint(subject_id=sid, name=f"Topic {i}") for i in range(40)]
        exam = Exam(subject_id=sid, title=sid, status="ready", question_count=questions,
                    total_points=5 * questions)
        session.add_all([exam, *points])
        session.flush()
        session.add_all(Mastery(subject_id=sid, kp_id=point.id, attempts=1, score=i * 2)
                        for i, point in enumerate(points))
        sources = []
        if chapters and not reviewer:
            material = Material(subject_id=sid, title=sid, status="ready")
            session.add(material)
            session.add(StudyPlan(subject_id=sid, daily_minutes=35, exam_date=utcnow().date() + timedelta(days=30),
                                  time_zone="UTC"))
            session.flush()
            anchors = [MaterialChunk(material_id=material.id, heading=str(i), ordinal=i) for i in range(chapters)]
            session.add_all(anchors)
            session.flush()
            session.add_all(StudyChapter(subject_id=sid, chunk_id=chunk.id, position=i)
                            for i, chunk in enumerate(anchors))
        if reviewer:
            material = Material(subject_id=sid, title="Synthetic handout", status="ready")
            session.add(material)
            session.flush()
            chunk = MaterialChunk(material_id=material.id, text=(sid + " example ") * 24)
            session.add(chunk)
            session.flush()
            sources = [chunk.id]
        items = [Question(exam_id=exam.id, ordinal=i + 1, type="single", stem=f"{i + 1} + 1 = ?",
                          options_json=[{"key": "A", "text": str(i + 2)}, {"key": "B", "text": str(i + 3)}],
                          answer_json={"value": "A"}, kp_ids_json=[points[i].id], points=5,
                          source_chunk_ids_json=sources) for i in range(questions)]
        attempt = ExamAttempt(exam_id=exam.id, max_score=exam.total_points)
        session.add_all([*items, attempt])
        session.flush()
        if reviewer:
            attempt.status, attempt.grading_status = "graded", "done"
            attempt.submitted_at = attempt.graded_at = utcnow()
            attempt.score, attempt.accuracy = exam.total_points, 1
            for item in items:
                session.add(Answer(attempt_id=attempt.id, question_id=item.id, response_json={"value": "A"},
                                   score=5, grading_source="manual", is_correct=True))
                session.add(GradeRevision(attempt_id=attempt.id, question_id=item.id, revision=1,
                                          previous_score=0, previous_source="auto", previous_pending=False,
                                          score=5, reason=sid))
        return sid, attempt.id, [item.id for item in items], exam.id


def answer(seq, questions, rounds):
    # Timed tests can miss slots. Vary correctness on every pass over the paper.
    correct = seq + questions >= rounds if rounds is not None else (seq // questions + seq % questions) % 2 == 0
    return {"value": "A" if correct else "B", "seq": seq}


def expected_answers(ids, completed, rounds):
    return {qid: answer(i + (completed - 1 - i) // len(ids) * len(ids), len(ids), rounds)
            for i, qid in enumerate(ids) if i < completed}


SCAN_FIXTURES = {
    "prose": "Review the study plan for 2026.",
    "formula": "2 x + 3 = 17",
    "table": "Item      Count\nAlpha     12\nBeta       19",
}


async def prepare_scan(client):
    """Upload an image-only fixture before timing. Its ordinary ingest fails by design."""
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont

    images = []
    for text in SCAN_FIXTURES.values():
        image = Image.new("RGB", (1450, 600), "white")
        ImageDraw.Draw(image).multiline_text((70, 100), text, fill="black", spacing=30,
                                              font=ImageFont.load_default(size=64))
        images.append(image)
    pdf = BytesIO()
    images[0].save(pdf, "PDF", save_all=True, append_images=images[1:], resolution=180)
    subject = (await client.get("/api/subjects")).json()[0]["id"]
    result = await client.post("/api/materials", data={"subject_id": subject},
                               files={"files": ("fixture.pdf", pdf.getvalue(), "application/pdf")})
    result.raise_for_status()
    path = "/api/materials/" + result.json()[0]["id"]
    async with asyncio.timeout(15):
        while True:
            row = (await client.get(path)).json()
            if row["ocr_status"] == "available" and row["job"]["status"] == "failed":
                return path + "/ocr"
            await asyncio.sleep(.1)


async def verify_scan(client, path, overlap):
    async with asyncio.timeout(90):
        while True:
            result = await client.get(path)
            result.raise_for_status()
            row = result.json()
            if row["status"] not in ("queued", "running"):
                break
            await asyncio.sleep(.15)
    pages = row["pages"]
    material = (await client.get(path.removesuffix("/ocr"))).json()
    measured = {kind: {"elapsed_ms": page["elapsed_ms"], "low_confidence": page["low_confidence"],
                       "check_symbols": page["check_symbols"], "confidence": page["confidence"],
                       "exact_ignoring_spaces": "".join(page["text"].split()) == "".join(text.split())}
                for (kind, text), page in zip(SCAN_FIXTURES.items(), pages)}
    return {"status": row["status"], "stage_before_submit": overlap, "synthetic_pages": measured,
            "verified": row["status"] == "draft" and len(pages) == len(SCAN_FIXTURES)
            and all(page["text"].strip() for page in pages) and not material["chunks"] and not material["knowledge_points"]}


def login_probe_client(origin):
    import httpx

    # Each probe sends only one request. Release the socket with the response
    # instead of holding it past the server's idle timeout until exam teardown.
    return httpx.AsyncClient(base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=15,
                             limits=httpx.Limits(max_keepalive_connections=0))


async def prepare_restart(identities, learners, reviewers, creators, resources, completed, rounds):
    """Save one draft per writer after measurement. Keep synthetic logins out of reports."""
    accounts = []
    for client, sid, path, ids in learners:
        username, password, user_id, exam = identities[client]
        draft = await client.post(f"/api/exams/{exam}/attempts")
        draft.raise_for_status()
        aid = draft.json()["attempt"]["id"]
        paper = Paper(sid, exam, path.rsplit("/", 1)[1], aid, expected_answers(ids, completed, rounds),
                      dict.fromkeys(ids, "A"))
        saved = await client.patch(f"/api/attempts/{aid}/answers/{ids[0]}", json={"response": draft_answer("A")})
        saved.raise_for_status()
        detail = await client.get(f"/api/attempts/{aid}")
        detail.raise_for_status()
        check_draft(detail.json(), paper)
        accounts.append(Account(username, password, user_id, paper=paper))
    for client, sid, path, ids in reviewers:
        username, password, user_id, exam = identities[client]
        attempt = path.rsplit("/", 1)[1]
        paper = Paper(sid, exam, attempt, None, {qid: {"value": "A"} for qid in ids},
                      dict.fromkeys(ids, "A"), grading_source="manual", revision=1)
        accounts.append(Account(username, password, user_id, paper=paper))
    for client, sid, _, _ in creators:
        username, password, user_id, _ = identities[client]
        ref = next(ref for owner, _, kind, ref in resources if owner is client and kind == "ingest")
        accounts.append(Account(username, password, user_id, material=Material(sid, ref, HANDOUT)))
    return accounts


async def exercise(origin, users, rounds, questions, readers, chapters, producers, every, pause_ms, ocr=False,
                   history_weeks=0, history_readers=1, check_login=False, schedule=None, with_files=False,
                   verify_restart=False):
    import httpx
    from app.config import DATA_DIR, get_settings

    measurements = Measurements(schedule, DATA_DIR)
    samples = measurements.samples
    learners = []
    reviewers = []
    creators = []
    identities = {}
    resources = []
    today = datetime.now(timezone.utc).date()
    sunday = today - timedelta(days=today.weekday() + 1)
    history_end = datetime.combine(sunday, datetime.min.time()) + timedelta(hours=22)
    async with AsyncExitStack() as stack:
        monitor = await stack.enter_async_context(httpx.AsyncClient(
            base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=15))
        login = await monitor.post("/api/auth/login", headers={"Connection": "close"}, json={
            "username": os.environ["AUTH_ADMIN_USERNAME"], "password": os.environ["AUTH_ADMIN_PASSWORD"],
        })
        login.raise_for_status()

        async def snapshot():
            response = await monitor.get("/api/auth/capacity")
            response.raise_for_status()
            return response.json()

        for index in range(users + readers + producers):
            password = secrets.token_urlsafe(24)
            username = f"synthetic_{index}"
            reviewer = index >= users
            producer = index >= users + readers
            sid, aid, ids, exam_id = await asyncio.to_thread(seed, username, password, questions, reviewer, chapters,
                                                            producer, history_weeks, history_end)
            client = await stack.enter_async_context(httpx.AsyncClient(
                base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=15))
            # The first setup connection may be idle for several seconds while
            # other accounts migrate. Start the timed burst on fresh connections.
            login = await client.post("/api/auth/login", headers={"Connection": "close"},
                                      json={"username": username, "password": password})
            login.raise_for_status()
            client.headers["X-LearnPilot-User"] = login.json()["id"]
            if verify_restart:
                identities[client] = username, password, login.json()["id"], exam_id
            if index == 0:
                pdf = (client, sid, exam_id)
            if check_login and index == 0:
                login_data = {"username": username, "password": password}
                expected_id = login.json()["id"]
            if producer:
                creators.append((client, sid, aid, ids))
                continue
            (reviewers if reviewer else learners).append((client, sid, f"/api/attempts/{aid}", ids))

        async def timed(label, client, method, path, *, check=None, raw=False, expected=200, **kwargs):
            start = time.perf_counter()
            try:
                async with asyncio.timeout(30):
                    resp = await client.request(method, path, **kwargs)
                status = resp.status_code
                if status in (200, 201) and status != expected:
                    status = "unexpected_status"
                if status == expected and check is not None:
                    try:
                        if not check(resp if raw else resp.json()):
                            status = "data_mismatch"
                    except (KeyError, IndexError, TypeError, ValueError):
                        status = "invalid_payload"
            except (httpx.TransportError, TimeoutError):
                status = "transport_error"
            finished = time.perf_counter()
            measurements.record(label, status, (finished - start) * 1000, finished)
            return status == expected

        # Prepare two separate browsers outside timed bursts to avoid blocking
        # the client event loop during connection pool and TLS context creation.
        probes = [await stack.enter_async_context(login_probe_client(origin)) for _ in range(2)] if check_login else []

        def login_wave():
            if not check_login:
                return []
            return [timed("login", probes.pop(), "POST", "/api/auth/login", json=login_data,
                          check=lambda row: row["id"] == expected_id and not row["is_admin"])]

        async def produce(creator, kind):
            client, sid, mid, kids = creator
            path = CREATIONS[kind]
            data = {"subject_id": sid}
            if kind == "ingest" and not with_files:
                path += "/paste"
                data.update(title="Synthetic notes", text=HANDOUT)
            elif kind == "create_exam":
                data.update(material_ids=[mid], specs=[{"type": "single", "count": 1}])
            elif kind == "training_plan":
                data.update(kp_ids=kids, item_count=2, difficulty=3, adaptive=True)

            ref = job = None

            def created(row):
                nonlocal ref
                if row["subject_id"] != sid or not row["id"]:
                    return False
                ref = row["id"]
                resources.append((client, sid, kind, row["id"]))
                return True

            if with_files and kind == "ingest":
                def latest(row):
                    nonlocal job
                    job = row["id"]
                    return bool(job) and row["kind"] == kind and row["ref_id"] == ref

                if not await timed(kind, client, "POST", path, data=data, expected=201,
                                   files={"files": ("handout.txt", HANDOUT.encode(), "text/plain")},
                                   check=lambda rows: len(rows) == 1 and created(rows[0])):
                    return False
                if not await timed("latest_job", client, "GET", "/api/jobs/latest", check=latest,
                                   params={"kind": kind, "ref_id": ref}):
                    return False
                return await timed("progress", client, "GET", f"/api/jobs/{job}/events", raw=True,
                                   check=lambda resp: valid_progress(resp, job, ref))
            return await timed(kind, client, "POST", path, json=data, expected=201, check=created)

        def wave():
            calls = [produce(creator, kind) for creator in creators for kind in CREATIONS]
            if with_files:
                client, sid, exam_id = pdf
                calls.append(timed("pdf", client, "GET", f"/api/exams/{exam_id}/pdf", raw=True,
                                   check=lambda resp: resp.headers.get("content-type") == "application/pdf"
                                   and resp.headers["content-disposition"].endswith(sid + ".pdf")
                                   and resp.content.startswith(b"%PDF-") and resp.content.rstrip().endswith(b"%%EOF")))
            return calls

        async def read_weekly(index):
            # Rotate through isolated histories, never querying a reader twice in a burst.
            client, sid, _, _ = reviewers[index % len(reviewers)]
            history_id = history_subject_id(sid)
            offset = (datetime.now(timezone.utc).date() - sunday).days
            return await timed("weekly", client, "GET", "/api/stats/weekly",
                               params={"subject_id": history_id, "weeks_ago": (offset + 6) // 7, "time_zone": "UTC"},
                               check=lambda row: row["week_end"] == sunday.isoformat() and row["subject_id"] == history_id
                               and row["manual"] == 7 and row["independent"]["total"] == 119 and row["reviews"] == 7
                               and row["drills"] == 28 and row["pair_total"] == len(row["pairs"]) == 7)

        def weekly_wave(index):
            return [read_weekly(index + i) for i in range(history_readers)] if history_weeks else []

        async def review(learner, index):
            client, sid, path, ids = learner
            target = path + "/questions/" + ids[index % questions]
            if index % 3 == 1:
                return await timed("sources", client, "GET", target + "/sources",
                                   check=lambda row: row["chunks"][0]["text"].startswith(sid))
            if index % 3 == 2:
                return await timed("revisions", client, "GET", target + "/revisions",
                                   check=lambda rows: rows[0]["reason"] == sid)
            return await timed("report", client, "GET", path + "/report",
                               check=lambda row: row["exam"]["subject_id"] == sid and
                               [item["question"]["id"] for item in row["questions"]] == ids and
                               all(item["revision"] == 1 for item in row["questions"]))

        def check_plan(row, sid):
            plan = row["study_plan"]
            if not chapters:
                return plan is None
            return (len(plan["chapters"]) == chapters and all(ch["material_title"] == sid for ch in plan["chapters"])
                    and plan["chapters"][0]["day"] == plan["today"])

        scan = await prepare_scan(monitor) if ocr else None
        initial = await snapshot()
        start = measurements.start = time.perf_counter()
        if schedule:
            await measurements.collect(initial)

        async def overview():
            await asyncio.gather(*(timed("overview", c, "GET", "/api/stats/overview?subject_id=" + sid,
                                         check=lambda row, sid=sid: check_plan(row, sid))
                                   for c, sid, _, _ in learners))

        async def burst(i):
            if not schedule:
                await overview()
            await asyncio.gather(*(timed("save", c, "PATCH", path + "/answers/" + ids[i % questions],
                                         json={"response": answer(i, questions, rounds)})
                                   for c, _, path, ids in learners),
                                 *(review(reader, i + j) for j, reader in enumerate(reviewers)),
                                 *weekly_wave(i),
                                 *(login_wave() if i == 0 else []),
                                 *(wave() if i % every == 0 and (schedule or i < rounds - 1) else []))
            if schedule:
                await overview()
            if pause_ms:
                await asyncio.sleep(pause_ms / 1000)

        async with measurements.observing(snapshot):
            completed = 0
            if schedule:
                async for _ in schedule.ticks(start):
                    await burst(completed)
                    completed += 1
            else:
                for i in range(rounds):
                    await burst(i)
                completed = rounds
            if scan:
                setup_start = time.perf_counter()
                started = await monitor.post(scan)
                started.raise_for_status()
                async with asyncio.timeout(5):
                    while (overlap := (await monitor.get(scan)).json()["status"]) == "queued":
                        await asyncio.sleep(.02)
                start += time.perf_counter() - setup_start
            submit_start = time.perf_counter()
            sent = await asyncio.gather(*(timed("submit", c, "POST", path + "/submit") for c, _, path, _ in learners),
                                        *(review(reader, 0) for reader in reviewers),
                                        *weekly_wave(completed), *wave(), *login_wave())
            elapsed = time.perf_counter() - start
        accepted = sent[:users]
        correct = sum(answer(i, questions, rounds)["value"] == "A"
                      for i in range(max(0, completed - questions), completed))

        async def verify(learner, submitted):
            client, _, path, ids = learner
            deadline = submit_start + 60
            while True:
                try:
                    response = await client.get(path)
                except httpx.TransportError:
                    return False, False
                if response.status_code == 503 and time.perf_counter() < deadline:
                    await asyncio.sleep(.25)
                    continue
                if response.status_code != 200:
                    return False, False
                detail = response.json()
                attempt = detail["attempt"]
                if not submitted or attempt["status"] in {"graded", "grading_failed"} or time.perf_counter() >= deadline:
                    break
                await asyncio.sleep(.25)
            answers = detail["answers"]
            saved = len(answers) == questions and {
                row["question_id"]: row["response"] for row in answers
            } == expected_answers(ids, completed, rounds)
            return saved, (submitted and saved and attempt["status"] == "graded" and
                           attempt["score"] == correct * 5 and attempt["max_score"] == questions * 5 and
                           all(row["is_correct"] is (row["response"]["value"] == "A")
                               and row["score"] == (5 if row["is_correct"] else 0) for row in answers))

        results = await asyncio.gather(*(verify(learner, sent) for learner, sent in zip(learners, accepted)))
        verified_elapsed = time.perf_counter() - submit_start
        # Business state changes just before the worker commits its terminal state.
        expected = Counter(kind for _, _, kind, _ in resources)
        if scan:
            expected["ingest"] += 1
        expected["grade_attempt"] = sum(accepted)
        stats = await snapshot()
        while (any(stats["workers"]["jobs"][kind]["completed"] < total for kind, total in expected.items())
               and time.perf_counter() < submit_start + 60 and all(row[1] for row in results)):
            await asyncio.sleep(.05)
            stats = await snapshot()
        if schedule:
            await measurements.collect(stats)
        tasks = stats["workers"]["jobs"]
        jobs = tasks["grade_attempt"]
        verified = Counter()
        unique = set()
        for client, sid, kind, ref in resources:
            try:
                result = await client.get(CREATIONS[kind] + "/" + ref)
                row = result.json()
                if result.status_code != 200 or row["id"] != ref or row["subject_id"] != sid or ref in unique:
                    continue
                unique.add(ref)
                if ((kind == "ingest" and row["status"] == "ready" and row["chunk_count"] > 0 and row["kp_count"] > 0)
                        or (kind == "create_exam" and row["status"] == "ready" and len(row["questions"]) == 1)
                        or (kind == "training_plan" and row["status"] == "active" and len(row["items"]) == 2)):
                    verified[kind] += 1
            except (httpx.TransportError, ValueError, KeyError, TypeError):
                continue
        per_kind = producers * (math.ceil((completed if schedule else completed - 1) / every) + 1)
        created_ok = all(verified[k] == per_kind and tasks[k]["completed"] == expected[k]
                         and tasks[k]["failed"] == int(bool(scan) and k == "ingest") for k in CREATIONS)
        scan_report = await verify_scan(monitor, scan, overlap) if scan else None
        # Outside the timed workload. A fresh report should contain only the
        # writer's graded answers, never the manual grades from reader accounts.
        verified_reports = 0
        for client, sid, _, _ in learners:
            try:
                for offset in (0, 1):  # submission and verification may straddle a Monday
                    resp = await client.get("/api/stats/weekly", params={"subject_id": sid, "weeks_ago": offset})
                    row = resp.json()
                    if (resp.status_code == 200 and row["subject_id"] == sid and row["total_kp"] == 40
                            and row["covered_kp"] == questions and not row["manual"] and not row["incomplete_exams"]
                            and row["independent"] == {"total": questions, "full_marks": correct}):
                        verified_reports += 1
                        break
            except (httpx.TransportError, ValueError, KeyError, TypeError):
                continue
        consistent = ((not scan_report or scan_report["verified"]) and verified_reports == users and stats["submission"]["samples"] == users
                      and created_ok and jobs["completed"] == users and not jobs["failed"])
        count = sum(map(len, samples.values()))
        phases = {key: summary(values) for key, values in samples.items()}
        limits = {"save": 500, "submit": 1000, "overview": 800}
        report = {"mode": "loopback-mock", "users": users, "rounds": completed, "login_probes_prepared": check_login,
                **measurements.report(completed, elapsed), "expected_correct_per_exam": correct,
                "readers": readers, "questions_per_exam": questions, "grading_jobs": jobs,
                "history_weeks_per_reader": history_weeks,
                "weekly_readers_per_burst": history_readers if history_weeks else 0,
                "chapters_per_writer": chapters,
                "tenant_pool_limit": get_settings().tenant_pool_limit,
                "producers": producers, "producer_every": every, "pause_ms": pause_ms, "with_files": with_files,
                "expected_per_kind": per_kind, "verified_creations": dict(verified),
                "creation_jobs": {kind: tasks[kind] for kind in CREATIONS},
                **({"ocr": scan_report} if scan else {}),
                "p95_targets_ms": limits,
                "p95_targets_met": all(key in phases and phases[key]["p95_ms"] is not None and phases[key]["p95_ms"] <= limit
                                       for key, limit in limits.items()),
                "requests": count, "burst_seconds": round(elapsed, 3),
                "requests_per_second": round(count / elapsed, 2),
                "phases": phases,
                "verified_last_answers": sum(row[0] for row in results),
                "verified_grades": sum(row[1] for row in results),
                "verified_weekly_reports": verified_reports,
                "submit_to_verified_seconds": round(verified_elapsed, 3),
                "capacity": {key: stats[key] for key in ("lanes", "submission", "history_reads", "history_cache",
                             "history_yield_ms", "resources", "uptime_seconds",
                             "exam_write_backlog", "exam_write_wait_ms", "creation_yield_ms")},
                "passed": consistent and all(row[1] for row in results) and all(
                    status in (200, 201) for values in samples.values() for status, _ in values)}
        accounts = None
        if verify_restart and report["passed"]:
            accounts = await prepare_restart(identities, learners, reviewers, creators, resources, completed, rounds)
        return report, accounts


def client_process(params, data):
    from app.config import DATA_DIR, get_settings
    from app.db import reset_engine

    if DATA_DIR != data or get_settings().database_url or get_settings().llm_provider != "mock":
        raise RuntimeError("Client must use the disposable server data directory")
    try:
        return asyncio.run(exercise(*params))
    finally:
        reset_engine()


@asynccontextmanager
async def serving(listener):
    import uvicorn
    from app.main import app

    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", proxy_headers=False))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(60):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Local test server exited during startup")
                await asyncio.sleep(.05)
        yield
    finally:
        server.should_exit = True
        await task


async def run(listener, origin, args):
    from app.config import DATA_DIR

    async with serving(listener):
        params = (origin, args.users, args.rounds, args.questions, args.readers, args.chapters,
                  args.producers, args.producer_every, args.pause_ms, args.ocr, args.history_weeks, args.history_readers,
                  args.check_login, args.schedule, args.with_files, args.verify_restart)
        if args.in_process:
            return await exercise(*params)
        # Never fork a live server with worker threads or open SQLite handles.
        with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
            return await asyncio.get_running_loop().run_in_executor(pool, client_process, params, DATA_DIR)


def configure(listener, data, ocr, *, restored=False):
    if any(name == "app" or name.startswith("app.") for name in sys.modules):
        raise RuntimeError("The isolated server needs a fresh interpreter")
    listener.bind(("127.0.0.1", 0))
    origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    os.environ.update(LEARNPILOT_DATA_DIR=str(data), DATABASE_URL="", APP_ENV="development",
                      AUTH_ENABLED="true", AUTH_COOKIE_SECURE="false", PUBLIC_ORIGIN=origin,
                      AUTH_ADMIN_USERNAME="baseline_admin", AUTH_ADMIN_PASSWORD="" if restored else secrets.token_urlsafe(32),
                      AUTH_ADMIN_PASSWORD_FILE="", MAX_ACCOUNTS="100", WORKER_THREADS="2",
                      OCR_ENABLED="true" if ocr else "false", OCR_ACCOUNTS="baseline_admin",
                      LLM_PROVIDER="mock", DEEPSEEK_API_KEY="")
    from app.config import DATA_DIR, get_settings

    settings = get_settings()
    if (DATA_DIR != data.resolve(strict=True) or settings.database_url or settings.llm_provider != "mock"
            or not settings.auth_enabled or settings.public_origin != origin):
        raise RuntimeError("Isolated configuration required")
    return origin


def restart_process(restored, accounts, batch_size, started, pipe):
    from deploy_smoke import Client, require

    async def check():
        async with serving(listener):
            status = await asyncio.to_thread(Client(origin).json, "/api/health/ready")
            require(status["status"] == "ok", "Restored server is not ready")
            ready = time.perf_counter()
            result = await asyncio.to_thread(verify_accounts, origin, accounts, batch_size=batch_size)
            return {**result, "startup_seconds": round(ready - started, 3),
                    "acceptance_seconds": round(time.perf_counter() - ready, 3)}

    with pipe, socket.socket() as listener:
        origin = configure(listener, restored, os.environ["OCR_ENABLED"] == "true", restored=True)
        from app.db import reset_engine

        try:
            result = asyncio.run(check())
        finally:
            reset_engine()
        pipe.send(result)


def verify_restart(restored, accounts, batch_size):
    # Isolate import-time data paths, tenant engines and workers. A hard deadline
    # also bounds blocking migrations and shutdown outside the event loop.
    ctx = multiprocessing.get_context("spawn")
    receiver, sender = ctx.Pipe(duplex=False)
    with receiver, sender:
        proc = ctx.Process(target=restart_process, args=(restored, accounts, batch_size, time.perf_counter(), sender))
        proc.start()
        sender.close()
        try:
            proc.join(180)
            if proc.exitcode is None:
                raise TimeoutError("Restored server exceeded the 180 second drill timeout")
            if proc.exitcode != 0:
                raise RuntimeError("Restored server did not complete acceptance")
            result = receiver.recv()
            if (not result["verified"] or result["verified_logins"] != len(accounts)
                    or result["login_and_identity"]["batch_size"] != batch_size
                    or result["login_and_identity"]["batches"] != math.ceil(len(accounts) / batch_size)
                    or result["reparsed_materials"] != sum(a.material is not None for a in accounts)
                    or result["verified_prior_grades"] != sum(a.paper is not None for a in accounts)
                    or result["resumed_drafts"] != sum(a.paper is not None and a.paper.draft is not None for a in accounts)
                    or result["verified_new_grades"] != result["resumed_drafts"]
                    or result["verified_manual_reviews"] != sum(a.paper is not None and a.paper.revision > 0 for a in accounts)):
                raise RuntimeError("Incomplete restart checks")
            return result
        finally:
            if proc.is_alive():
                proc.kill()
                proc.join()
            proc.close()


def check_materials(source, copy, original, restored):
    """Compare complete material rows, normalizing only the expected upload root."""
    from data_backup import _hash

    query = "SELECT * FROM materials ORDER BY rowid"
    rows = source.execute(query)
    path_column = [field[0] for field in rows.description].index("stored_path")
    materials = uploads = 0
    for before, after in zip_longest(rows, copy.execute(query)):
        if before is None or after is None:
            raise RuntimeError("Restored material count mismatch")
        expected = list(before)
        if before[path_column]:
            old = Path(before[path_column]).resolve(strict=True)
            relative = old.relative_to(original / "uploads")
            new = restored / "uploads" / relative
            if new.resolve(strict=True) != new or _hash(new) != _hash(old):
                raise RuntimeError("Restored upload contents mismatch")
            expected[path_column] = str(new)
            uploads += 1
        if tuple(expected) != after:
            raise RuntimeError("Restored material or upload path mismatch")
        materials += 1
    return materials, uploads


def verify_restore(data: Path, expected_accounts: int, restart_accounts=None, *, batch_size=1) -> dict:
    """Exercise the offline server tools only after this benchmark has stopped its server."""
    from data_backup import _connect
    from server_backup import backup_server, restore_server

    tables = ("subjects", "knowledge_points", "exams", "questions", "exam_attempts", "answers", "grade_revisions",
              "study_plans", "study_chapters", "training_sessions", "training_items", "review_cards", "review_events",
              "mastery", "jobs", "ocr_reviews", "ocr_previews", "material_chunks", "chunk_kps",
              "error_tags", "question_issues", "generation_requests")
    counts = Counter()
    verified_uploads = 0
    with tempfile.TemporaryDirectory(prefix="learnpilot-recovery-") as scratch:
        archive = Path(scratch) / "server.zip"
        restored = Path(scratch).resolve() / "restored"
        start = time.perf_counter()
        backup_server(data, archive)
        saved = time.perf_counter()
        manifest = restore_server(archive, restored)
        finished = time.perf_counter()
        with closing(_connect(data / "accounts.db")) as source, closing(_connect(restored / "accounts.db")) as copy:
            users = "SELECT * FROM users ORDER BY id"
            active_sessions = source.execute("SELECT count(*) FROM sessions").fetchone()[0]
            if (len(manifest["namespaces"]) != expected_accounts or active_sessions < 1
                    or source.execute(users).fetchall() != copy.execute(users).fetchall()
                    or copy.execute("SELECT count(*) FROM sessions").fetchone()[0] != 0
                    or copy.execute("SELECT count(*) FROM login_limits").fetchone()[0] != 0):
                raise RuntimeError("Unexpected account or session state after restore")
        for namespace in manifest["namespaces"]:
            relative = Path("learnpilot.db") if namespace == "local" else Path("users") / namespace / "learnpilot.db"
            with closing(_connect(data / relative)) as source, closing(_connect(restored / relative)) as copy:
                materials, uploads = check_materials(source, copy, data / relative.parent, restored / relative.parent)
                counts["materials"] += materials
                verified_uploads += uploads
                for table in tables:
                    query = f"SELECT * FROM {table} ORDER BY rowid"
                    for before, after in zip_longest(source.execute(query), copy.execute(query)):
                        if before != after:
                            raise RuntimeError(f"Restored {table} mismatch")
                        counts[table] += 1
        result = {"verified": True, "accounts": expected_accounts, "revoked_sessions": active_sessions,
                  "verified_rows": dict(counts), "verified_uploads": verified_uploads,
                  "archive_bytes": archive.stat().st_size, "backup_seconds": round(saved - start, 3),
                  "restore_seconds": round(finished - saved, 3),
                  "verification_seconds": round(time.perf_counter() - finished, 3)}
        if restart_accounts is not None:
            result["restart"] = verify_restart(restored, restart_accounts, batch_size)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=8)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rounds", type=int, help="Fixed number of bursts (default 10)")
    mode.add_argument("--duration-seconds", type=int, help="Timed workload up to two hours before submission")
    parser.add_argument("--interval-ms", type=int, help="Scheduled interval for timed bursts (default 10000)")
    parser.add_argument("--window-seconds", type=int, help="Timed report window and sampling interval (default 15)")
    parser.add_argument("--questions", type=int, default=1, help="Rotate writes through 1-30 questions per paper")
    parser.add_argument("--readers", type=int, default=0, help="Additional accounts reviewing separate graded papers")
    parser.add_argument("--history-weeks", type=int, default=0, help="Read long-history reports per round and at submit")
    parser.add_argument("--history-readers", type=int, default=1, help="Simultaneous long-history readers per burst")
    parser.add_argument("--check-login", action="store_true", help="Check synthetic learner login at first save and submission")
    parser.add_argument("--verify-restore", action="store_true", help="Back up and restore the disposable installation after shutdown")
    parser.add_argument("--verify-restart", action="store_true",
                        help="Include --verify-restore, cold start, resume exams and reparse original materials")
    parser.add_argument("--restart-batch-size", type=int,
                        help="Start this many restored learners together per wave (1-16, default 1)")
    parser.add_argument("--chapters", type=int, default=0, help="Study chapters per answering account (0-40)")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ocr", action="store_true", help="Start real offline recognition just before submission")
    parser.add_argument("--in-process", action="store_true", help="Share the server event loop for comparison")
    parser.add_argument("--producers", type=int, default=0, help="Additional accounts importing, generating and training")
    parser.add_argument("--with-files", action="store_true", help="Upload TXT, track ingestion via SSE and fetch a PDF per wave")
    parser.add_argument("--producer-every", type=int, default=5, help="Rounds between job waves, plus one at submit")
    parser.add_argument("--pause-ms", type=int, default=0, help="Pause after each save burst for sustained tests")
    args = parser.parse_args()
    if args.users < 1 or args.readers < 0 or args.producers < 0 or args.users + args.readers + args.producers > 64:
        parser.error("Use 1-64 total accounts with at least one writer")
    if args.restart_batch_size is not None and (not args.verify_restart or
            not 1 <= args.restart_batch_size <= min(16, args.users + args.readers + args.producers)):
        parser.error("Use --restart-batch-size with --verify-restart and 1-16 participating learners per batch")
    args.schedule = None
    if args.duration_seconds is not None:
        schedule = args.schedule = Schedule(args.duration_seconds, 10000 if args.interval_ms is None else args.interval_ms,
                                            15 if args.window_seconds is None else args.window_seconds)
        if args.pause_ms or args.ocr or not 1 <= schedule.duration <= 7200 or not 100 <= schedule.interval_ms <= 60000:
            parser.error("Use 1-7200 seconds, interval 100-60000 ms and no --pause-ms or --ocr in timed mode")
        if not 2 <= schedule.window <= 300 or schedule.slots > 3600:
            parser.error("Use 2-300 second windows and at most 3600 scheduled bursts")
        planned = schedule.slots
    else:
        args.rounds = 10 if args.rounds is None else args.rounds
        if args.interval_ms is not None or args.window_seconds is not None or not 1 <= args.rounds <= 100:
            parser.error("Use 1-100 fixed rounds or --duration-seconds for scheduled bursts and interval reports")
        planned = args.rounds
    if not 1 <= args.producer_every <= 100 or not 0 <= args.pause_ms <= 60000:
        parser.error("Use 1-100 rounds between waves and a pause of 0-60000 milliseconds")
    if args.with_files and not args.producers:
        parser.error("--with-files requires at least one producer")
    if not 1 <= args.questions <= min(30, planned):
        parser.error("Use 1-30 questions and at least as many rounds as questions")
    if not 0 <= args.chapters <= 40:
        parser.error("Use 0-40 chapters per account")
    if args.history_weeks and (not args.readers or not 2 <= args.history_weeks <= 260):
        parser.error("Use 2-260 history weeks and at least one reader")
    if args.history_readers != 1 and (not args.history_weeks or not 1 <= args.history_readers <= args.readers):
        parser.error("Set --history-weeks and choose 1 to --readers concurrent history readers")
    if args.output and args.output.exists():
        parser.error("Choose a new output filename")
    if any(name == "app" or name.startswith("app.") for name in sys.modules):
        parser.error("Run this script in a fresh Python process")
    sys.path.insert(0, str(ROOT / "backend"))
    with tempfile.TemporaryDirectory(prefix="learnpilot-capacity-") as data, socket.socket() as listener:
        origin = configure(listener, Path(data), args.ocr)
        from app.config import DATA_DIR
        from app.db import reset_engine

        try:
            report, accounts = asyncio.run(run(listener, origin, args))
            report["client_process"] = "shared" if args.in_process else "separate"
        finally:
            reset_engine()
        if args.verify_restore or args.verify_restart:
            report["recovery"] = verify_restore(DATA_DIR, 1 + args.users + args.readers + args.producers, accounts,
                                                batch_size=args.restart_batch_size or 1)
            if args.verify_restart and accounts is None:
                report["recovery"]["restart"] = {"verified": False, "skipped": "workload_failed"}
                report["passed"] = False
    content = json.dumps(report, indent=2, ensure_ascii=False)
    print(content)
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        with args.output.open("x", encoding="utf-8") as stream:
            print(content, file=stream)
    return 0 if report["passed"] and report.get("sustained", {}).get("schedule_met", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
