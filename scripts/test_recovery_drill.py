"""The same mock-only recovery workflow runs locally and behind the CI proxy."""

import asyncio
from contextlib import closing, redirect_stderr
from copy import deepcopy
from io import StringIO
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

import capacity_baseline as baseline
from deploy_smoke import SmokeFailure
import recovery_drill as drill
from server_backup import backup_server, restore_server


def deployment_phase(root, action):
    """Use a new interpreter for each installation, just like two container starts."""
    sys.path.insert(0, str(baseline.ROOT / "backend"))

    async def execute():
        async with baseline.serving(listener):
            command = [sys.executable, str(Path(drill.__file__).resolve()), action, "--base-url", origin,
                       "--learner-password-file", str(root / "learner"), "--state", str(root / "state.json")]
            if action == "prepare":
                (root / "admin").write_text(os.environ["AUTH_ADMIN_PASSWORD"], encoding="utf-8")
                command.extend(["--admin-password-file", str(root / "admin"), "--admin-username", "baseline_admin"])
            result = await asyncio.to_thread(subprocess.run, command, capture_output=True, timeout=75, check=True)
            (root / action).write_bytes(result.stdout)

    with socket.socket() as listener:
        data = root / ("original" if action == "prepare" else "restored")
        origin = baseline.configure(listener, data, False, restored=action == "verify")
        from app.db import reset_engine

        try:
            asyncio.run(execute())
        finally:
            reset_engine()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.paper = drill.Paper("space", "exam", "graded", "draft", {"q": {"value": "B", "seq": 5}}, {"q": "A"})

    def test_deployment_cli_recovers_existing_learner_without_original_directory(self):
        def phase(action):
            process = multiprocessing.get_context("spawn").Process(target=deployment_phase, args=(self.root, action))
            process.start()
            try:
                process.join(100)
                self.assertEqual(process.exitcode, 0, action)
            finally:
                if process.is_alive():
                    process.kill()
                    process.join()
                process.close()

        (self.root / "learner").write_text(secrets.token_urlsafe(32), encoding="utf-8")
        original = self.root / "original"
        original.mkdir()
        phase("prepare")
        state = (self.root / "state.json").read_text(encoding="utf-8")
        self.assertEqual(set(json.loads(state)), {"user_id", "username", "material_id", "paper"})
        backup_server(original, self.root / "archive.zip")
        original.rename(self.root / "offline")
        restore_server(self.root / "archive.zip", self.root / "restored")
        phase("verify")
        result = (self.root / "verify").read_text(encoding="utf-8")
        checks = json.loads(result)
        login = checks.pop("login_and_identity")
        self.assertEqual((login["batch_size"], login["batches"]), (1, 1))
        self.assertEqual(login["p50_ms"], login["p95_ms"])
        self.assertEqual(checks, {"verified": True, "verified_logins": 1, "verified_prior_grades": 1,
                                  "resumed_drafts": 1, "verified_new_grades": 1,
                                  "verified_manual_reviews": 0, "reparsed_materials": 1})
        for secret in ("admin", "learner"):
            password = (self.root / secret).read_text(encoding="utf-8")
            self.assertNotIn(password, state + result + (self.root / "prepare").read_text(encoding="utf-8"))

    def test_simultaneous_logins_finish_before_the_partial_last_batch(self):
        accounts = [drill.Account(f"name{i}", "synthetic", f"id{i}", self.paper) for i in range(3)]
        concurrent = Barrier(2)
        finished = []

        class Client:
            def __init__(self, origin, *, https_connection=None):
                self.name = None

            def login(self, username, password):
                self.name = username
                if username != "name2":
                    concurrent.wait(timeout=3)
                elif sorted(finished) != ["name0", "name1"]:
                    raise AssertionError("Incomplete first batch")
                return {"id": "id" + username[-1], "is_admin": False, "is_active": True}

            def json(self, path):
                return {"provider": "mock"}

            def request(self, path, **kwargs):
                finished.append(self.name)

        with patch.object(drill, "Client", Client), patch.object(drill, "resume_paper", return_value=True):
            result = drill.verify_accounts("local", accounts, batch_size=2)
        self.assertCountEqual(finished, ["name0", "name1", "name2"])
        self.assertEqual(result["verified_new_grades"], 3)
        login = result["login_and_identity"]
        self.assertEqual((login["batch_size"], login["batches"]), (2, 2))
        self.assertLessEqual(login["p50_ms"], login["p95_ms"])
        self.assertNotIn("synthetic", json.dumps(result))

    def test_failed_identity_in_batch_stops_the_drill_before_next_batch(self):
        accounts = [drill.Account(str(i), "synthetic", str(i), self.paper) for i in range(3)]
        with patch.object(drill, "Client") as create, patch.object(drill, "resume_paper", return_value=True) as resume:
            client = create.return_value
            client.login.return_value = {"id": "0", "is_admin": False, "is_active": True}
            client.json.return_value = {"provider": "mock"}
            with self.assertRaisesRegex(SmokeFailure, "identity"):
                drill.verify_accounts("local", accounts, batch_size=2)
            self.assertEqual(create.call_count, 2)
            resume.assert_called_once()

    def test_identical_scores_do_not_hide_wrong_account_or_stale_answers(self):
        report = {"attempt": {"id": "graded", "exam_id": "exam", "status": "graded", "grading_status": "done",
                              "score": 0, "max_score": 5}, "exam": {"id": "exam", "subject_id": "space"},
                  "questions": [{"question": {"id": "q", "answer": {"value": "A"}, "points": 5},
                                 "answer": {"question_id": "q", "response": {"value": "B", "seq": 5},
                                            "score": 0, "is_correct": False}, "revision": 0}]}
        drill.check_report(report, self.paper, "graded", self.paper.answers)
        for key, value in [("exam.subject_id", "other"), ("attempt.score", 5), ("attempt.id", "other"),
                           ("answer.response", {"value": "B", "seq": 4}), ("answer.score", 5),
                           ("answer.is_correct", True), ("question.answer", {"value": "C"})]:
            changed = deepcopy(report)
            obj, name = key.split(".")
            (changed if obj in changed else changed["questions"][0])[obj][name] = value
            with self.subTest(key=key), self.assertRaises(SmokeFailure):
                drill.check_report(changed, self.paper, "graded", self.paper.answers)

    def test_replaced_or_incomplete_draft_is_rejected_before_writing(self):
        detail = {"attempt": {"status": "in_progress", "id": "draft", "exam_id": "exam"},
                  "exam": {"id": "exam", "subject_id": "space"}, "questions": [{"id": "q"}],
                  "answers": [{"question_id": "q", "response": {"value": "B", "seq": 0}}]}
        drill.check_draft(detail, self.paper)
        for change in ({"answers": []}, {"attempt": dict(detail["attempt"], id="replacement")},
                       {"questions": []}, {"answers": 2 * detail["answers"]}):
            with self.subTest(change=change), self.assertRaises(SmokeFailure):
                drill.check_draft({**detail, **change}, self.paper)

    def test_saved_manual_grade_and_review_reason_survive(self):
        paper = drill.Paper("space", "exam", "graded", None, {"q": {"value": "A"}}, {"q": "A"},
                            grading_source="manual", revision=1)
        report = {"attempt": {"id": "graded", "exam_id": "exam", "status": "graded", "grading_status": "done",
                              "score": 5, "max_score": 5}, "exam": {"id": "exam", "subject_id": "space"},
                  "questions": [{"question": {"id": "q", "answer": {"value": "A"}, "points": 5},
                                 "answer": {"question_id": "q", "response": {"value": "A"}, "score": 5,
                                            "is_correct": True, "grading_source": "manual"}, "revision": 1}]}
        drill.check_report(report, paper, "graded", paper.answers)
        client = Mock()
        revision = {"revision": 1, "previous_score": 0, "previous_source": "auto", "score": 5, "reason": "space"}
        client.json.side_effect = [report, [revision]]
        with patch.object(drill, "check_report") as check:
            self.assertFalse(drill.resume_paper(client, paper))
        check.assert_called_once_with(report, paper, "graded", paper.answers)
        client.json.side_effect = [report, [{**revision, "reason": ""}]]
        with patch.object(drill, "check_report"), self.assertRaises(SmokeFailure):
            drill.resume_paper(client, paper)

    def test_stale_or_failed_background_work_never_counts_as_reparse(self):
        client = Mock()
        job = {"id": "new", "status": "succeeded", "kind": "ingest", "ref_id": "r"}
        for change in ({"id": "old"}, {"kind": "other"}, {"ref_id": "other"}, {"status": "failed"}):
            client.json.return_value = {**job, **change}
            with self.subTest(change=change), self.assertRaises(SmokeFailure):
                drill.wait_for_job(client, "ingest", "r", "old")
        client.json.return_value = dict(job, status="running")
        with patch.object(drill.time, "monotonic", side_effect=[0, 60]), self.assertRaisesRegex(SmokeFailure, "timed out"):
            drill.wait_for_job(client, "ingest", "r", "old")

    def test_new_material_path_and_bytes_are_both_required(self):
        old, new = self.root / "old", self.root / "new"
        with closing(sqlite3.connect(":memory:")) as source, closing(sqlite3.connect(":memory:")) as copy:
            for db, root in ((source, old), (copy, new)):
                (root / "uploads").mkdir(parents=True)
                path = root / "uploads" / "notes.txt"
                path.write_bytes(b"first")
                db.execute("CREATE TABLE materials(id TEXT, stored_path TEXT)")
                db.execute("INSERT INTO materials VALUES ('r',?)", (str(path),))
            self.assertEqual(baseline.check_materials(source, copy, old, new), (1, 1))
            path.write_bytes(b"other")
            with self.assertRaisesRegex(RuntimeError, "contents"):
                baseline.check_materials(source, copy, old, new)
            path.write_bytes(b"first")
            copy.execute("UPDATE materials SET stored_path=?", (str(old / "uploads" / "notes.txt"),))
            with self.assertRaisesRegex(RuntimeError, "path"):
                baseline.check_materials(source, copy, old, new)

    def test_existing_state_is_preserved_without_contacting_service(self):
        for name in ("admin", "learner", "state"):
            (self.root / name).write_text(name * 5, encoding="utf-8")
        args = ["drill", "prepare", "--base-url", "http://127.0.0.1:8080", "--state", str(self.root / "state"),
                "--admin-password-file", str(self.root / "admin"), "--learner-password-file", str(self.root / "learner")]
        with patch.object(sys, "argv", args), patch.object(drill, "Client") as client, redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit) as exc:
                drill.main()
            self.assertEqual(exc.exception.code, 1)
            client.assert_not_called()
        self.assertEqual((self.root / "state").read_text(encoding="utf-8"), "state" * 5)

    def test_remote_https_target_requires_an_explicit_staging_option(self):
        (self.root / "admin").write_text(secrets.token_urlsafe(32), encoding="utf-8")
        (self.root / "learner").write_text(secrets.token_urlsafe(32), encoding="utf-8")
        args = ["drill", "prepare", "--base-url", "https://learn.example.com", "--state", str(self.root / "state"),
                "--admin-password-file", str(self.root / "admin"), "--learner-password-file", str(self.root / "learner")]
        with patch.object(sys, "argv", args), patch.object(drill, "Client") as client, redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit) as exc:
                drill.main()
        self.assertEqual(exc.exception.code, 2)
        client.assert_not_called()
        self.assertFalse((self.root / "state").exists())


if __name__ == "__main__":
    unittest.main()
