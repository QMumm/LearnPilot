"""Check learning continuity across a restore on disposable, mock-only installations."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import secrets
from threading import Barrier
import time
from urllib.parse import urlsplit

from deploy_smoke import Client, SmokeFailure, require

HANDOUT = ("栈是一种后进先出的线性表，只允许在栈顶进行插入和删除操作，典型应用是函数调用栈。"
           "队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头，典型应用是任务调度。"
           "循环队列可以复用数组空间，避免假溢出问题，需要区分队空与队满的判定条件。")


@dataclass(frozen=True)
class Paper:
    subject: str
    exam: str
    graded: str
    draft: str | None
    answers: dict[str, dict]
    keys: dict[str, str]
    grading_source: str = ""
    revision: int = 0


@dataclass(frozen=True)
class Material:
    subject: str
    ref: str
    text: str


@dataclass(frozen=True, repr=False)
class Account:
    username: str
    password: str = field(repr=False)
    user_id: str
    paper: Paper | None = None
    material: Material | None = None


def draft_answer(key):
    return {"value": "B" if key == "A" else "A", "seq": 0}


def check_draft(detail, paper):
    attempt = detail["attempt"]
    first = next(iter(paper.keys))
    rows = detail["answers"]
    require(attempt["status"] == "in_progress" and attempt["id"] == paper.draft != paper.graded
            and attempt["exam_id"] == detail["exam"]["id"] == paper.exam
            and detail["exam"]["subject_id"] == paper.subject
            and [q["id"] for q in detail["questions"]] == list(paper.keys)
            and len(rows) == 1 and rows[0]["question_id"] == first
            and rows[0]["response"] == draft_answer(paper.keys[first]), "Saved draft changed or was replaced")


def check_report(report, paper, attempt_id, answers):
    attempt = report["attempt"]
    questions = report["questions"]
    require(attempt["id"] == attempt_id and attempt["exam_id"] == report["exam"]["id"] == paper.exam
            and report["exam"]["subject_id"] == paper.subject and attempt["status"] == "graded"
            and attempt["grading_status"] == "done" and attempt["max_score"] == 5 * len(paper.keys)
            and [item["question"]["id"] for item in questions] == list(paper.keys)
            and set(answers) == set(paper.keys) and bool(questions), "Unexpected paper or grading status")
    score = 0
    for item in questions:
        question, answer = item["question"], item["answer"]
        qid = question["id"]
        correct = answers[qid]["value"] == paper.keys[qid]
        points = 5 if correct else 0
        require(question["answer"]["value"] == paper.keys[qid] and question["points"] == 5
                and answer["question_id"] == qid and answer["response"] == answers[qid]
                and answer["is_correct"] is correct and answer["score"] == points
                and (not paper.grading_source or answer["grading_source"] == paper.grading_source)
                and item["revision"] == paper.revision,
                "A saved answer or per-question grade changed")
        score += points
    require(attempt["score"] == score, "Unexpected total score")


def wait_for_job(client, kind, ref, previous=None):
    deadline = time.monotonic() + 60
    while True:
        job = client.json(f"/api/jobs/latest?kind={kind}&ref_id={ref}")
        require(job["id"] and job["kind"] == kind and job["ref_id"] == ref and job["id"] != previous,
                "Missing or stale background job")
        if job["status"] == "succeeded":
            return job["id"]
        require(job["status"] in {"queued", "running"}, f"{kind} job failed")
        require(time.monotonic() < deadline, f"{kind} job timed out")
        time.sleep(.1)


def submit(client, attempt_id, answers):
    path = f"/api/attempts/{attempt_id}"
    for qid, response in answers.items():
        client.json(f"{path}/answers/{qid}", method="PATCH", payload={"response": response})
    receipt = client.json(path + "/submit", method="POST")
    require(receipt["id"] == attempt_id, "Unexpected submission receipt")
    wait_for_job(client, "grade_attempt", attempt_id)
    return client.json(path + "/report")


def resume_paper(client, paper):
    old = f"/api/attempts/{paper.graded}/report"
    check_report(client.json(old), paper, paper.graded, paper.answers)
    if paper.draft is None:
        require(paper.grading_source == "manual" and paper.revision > 0, "Invalid archived manual review")
        for qid in paper.keys:
            revisions = client.json(f"/api/attempts/{paper.graded}/questions/{qid}/revisions")
            require(len(revisions) == paper.revision and revisions[0]["revision"] == paper.revision
                    and revisions[0]["previous_score"] == 0 and revisions[0]["previous_source"] == "auto"
                    and revisions[0]["score"] == 5 and revisions[0]["reason"] == paper.subject,
                    "Manual grading history or its reason changed")
        return False
    detail = client.json(f"/api/exams/{paper.exam}/attempts", method="POST")
    check_draft(detail, paper)
    revised = {qid: {"value": key, "seq": 1} for qid, key in paper.keys.items()}
    check_report(submit(client, paper.draft, revised), paper, paper.draft, revised)
    # A retake must leave the previously graded attempt unchanged.
    check_report(client.json(old), paper, paper.graded, paper.answers)
    return True


def reparse_material(client, material):
    path = f"/api/materials/{material.ref}"

    def read():
        row = client.json(path)
        job = row["job"]
        require(row["id"] == material.ref and row["subject_id"] == material.subject and row["status"] == "ready"
                and row["knowledge_points"] and [part["text"] for part in row["chunks"]] == [material.text]
                and job["status"] == "succeeded" and job["kind"] == "ingest" and job["ref_id"] == material.ref,
                "Restored material content or ingestion result changed")
        return job["id"]

    previous = read()
    client.json(path + "/reparse", method="POST")
    current = wait_for_job(client, "ingest", material.ref, previous)
    require(read() == current, "Reparse did not publish the expected material")


def _verify_account(origin, account, start, https_connection):
    client = Client(origin, https_connection=https_connection)
    start.wait(timeout=10)
    before = time.perf_counter()
    user = client.login(account.username, account.password)
    login_ms = (time.perf_counter() - before) * 1000
    require(user["id"] == account.user_id and user["is_admin"] is False and user["is_active"],
            "Restored account identity changed")
    require(client.json("/api/health")["provider"] == "mock", "Recovery drills require the mock provider")
    resumed = account.paper is not None and resume_paper(client, account.paper)
    if account.material:
        reparse_material(client, account.material)
    client.request("/api/auth/logout", method="POST", expected=204)
    return login_ms, resumed


def verify_accounts(origin, accounts, *, batch_size=1, https_connection=None):
    require(bool(accounts) and len({a.user_id for a in accounts}) == len(accounts), "Invalid drill accounts")
    require(1 <= batch_size <= len(accounts), "Invalid recovery batch size")
    papers = [a.paper for a in accounts if a.paper is not None]
    require(papers, "Missing recovery paper")
    results = []
    # Finish each wave (including grading and logout) before admitting the next.
    with ThreadPoolExecutor(max_workers=batch_size) as workers:
        for offset in range(0, len(accounts), batch_size):
            batch = accounts[offset:offset + batch_size]
            start = Barrier(len(batch))
            pending = [workers.submit(_verify_account, origin, account, start, https_connection) for account in batch]
            results.extend(task.result() for task in pending)
    times = sorted(ms for ms, _ in results)
    drafts = sum(resumed for _, resumed in results)
    return {"verified": True, "verified_logins": len(results), "verified_prior_grades": len(papers),
            "resumed_drafts": drafts, "verified_new_grades": drafts,
            "verified_manual_reviews": sum(paper.grading_source == "manual" for paper in papers),
            "reparsed_materials": sum(a.material is not None for a in accounts),
            "login_and_identity": {"batch_size": batch_size, "batches": math.ceil(len(results) / batch_size),
                                   "p50_ms": round(times[math.ceil(.50 * len(times)) - 1], 2),
                                   "p95_ms": round(times[math.ceil(.95 * len(times)) - 1], 2)}}


def prepare_deployment(origin, admin_name, admin_password, password, *, https_connection=None):
    """Use only public application operations so this also exercises the reverse proxy."""
    admin = Client(origin, https_connection=https_connection)
    require(admin.login(admin_name, admin_password)["is_admin"], "Expected an isolated test administrator")
    name = "drill-" + secrets.token_hex(8)
    user = admin.json("/api/auth/users", method="POST", expected=201, payload={"username": name, "password": password})
    admin.request("/api/auth/logout", method="POST", expected=204)
    client = Client(origin, https_connection=https_connection)
    learner = client.login(name, password)
    require(learner["id"] == user["id"] and learner["is_admin"] is False, "Unexpected learner identity")
    require(client.json("/api/health")["provider"] == "mock", "Recovery drills require the mock provider")
    sid = client.json("/api/subjects")[0]["id"]
    mid = client.json("/api/materials/paste", method="POST", expected=201, payload={
        "subject_id": sid, "title": "Recovery drill", "text": HANDOUT})["id"]
    wait_for_job(client, "ingest", mid)
    exam = client.json("/api/exams", method="POST", expected=201, payload={
        "subject_id": sid, "material_ids": [mid], "specs": [{"type": "single", "count": 1}]})["id"]
    wait_for_job(client, "create_exam", exam)
    path = f"/api/exams/{exam}/attempts"
    initial = client.json(path, method="POST")
    qid = initial["questions"][0]["id"]
    aid = initial["attempt"]["id"]
    answers = {qid: {"value": "A", "seq": 0}}
    report = submit(client, aid, answers)
    key = report["questions"][0]["question"]["answer"]["value"]
    require(key in {"A", "B", "C", "D"}, "Unexpected single-choice key")
    draft = client.json(path, method="POST")["attempt"]["id"]
    paper = Paper(sid, exam, aid, draft, answers, {qid: key})
    check_report(report, paper, aid, answers)
    client.json(f"/api/attempts/{draft}/answers/{qid}", method="PATCH", payload={"response": draft_answer(key)})
    check_draft(client.json(f"/api/attempts/{draft}"), paper)
    client.request("/api/auth/logout", method="POST", expected=204)
    # Explicit allowlist. Neither login data nor server responses belong in this fixture.
    return {"username": name, "user_id": user["id"], "paper": asdict(paper), "material_id": mid}


def read_password(path):
    value = path.read_text(encoding="utf-8").strip()
    require(12 <= len(value) <= 128, "Expected a synthetic test password file")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "verify"))
    parser.add_argument("--base-url", required=True, help="Origin of an isolated mock deployment")
    parser.add_argument("--state", required=True, type=Path, help="New synthetic fixture on prepare, same file on verify")
    parser.add_argument("--learner-password-file", required=True, type=Path)
    parser.add_argument("--admin-username", default="admin")
    parser.add_argument("--admin-password-file", type=Path, help="Only needed for prepare")
    parser.add_argument("--allow-remote-test-origin", action="store_true",
                        help="Allow an isolated remote HTTPS staging endpoint")
    args = parser.parse_args()
    if args.action == "prepare" and not args.admin_password_file:
        parser.error("prepare requires --admin-password-file")
    try:
        url = urlsplit(args.base_url)
        if (not url.hostname or url.username is not None or url.query or url.fragment or url.path not in {"", "/"}
                or not (url.scheme == "https" or (url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}))
                or (url.scheme == "https" and url.hostname not in {"127.0.0.1", "localhost", "::1"}
                    and not args.allow_remote_test_origin)):
            parser.error("Choose loopback HTTP or a remote HTTPS staging origin with --allow-remote-test-origin")
        origin = args.base_url.rstrip("/")
        password = read_password(args.learner_password_file)
        if args.action == "prepare":
            admin_password = read_password(args.admin_password_file)
            require(admin_password != password, "Use separate synthetic test passwords")
            with args.state.open("x", encoding="utf-8") as stream:
                state = prepare_deployment(origin, args.admin_username, admin_password, password)
                json.dump(state, stream)
            print("PASS saved a graded paper, a draft and an ingested handout")
        else:
            state = json.loads(args.state.read_text(encoding="utf-8"))
            paper = Paper(**state["paper"])
            material = Material(paper.subject, state["material_id"], HANDOUT)
            account = Account(state["username"], password, state["user_id"], paper, material)
            print(json.dumps(verify_accounts(origin, [account])))
    except (OSError, SmokeFailure, IndexError, KeyError, TypeError, ValueError) as error:
        message = str(error) if isinstance(error, SmokeFailure) else type(error).__name__
        parser.exit(1, f"FAIL recovery drill: {message}\n")


if __name__ == "__main__":
    main()
