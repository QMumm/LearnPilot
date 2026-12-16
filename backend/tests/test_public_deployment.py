"""Exercise real HTTP sessions and isolated data, not mocked ownership filters."""

import hashlib
from pathlib import Path
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from app import auth
from app.config import Settings, get_settings, get_upload_dir
from app.db import db_session
from app.models import Job, Material
from app.services import jobs
from app.tenancy import current_namespace, tenant_scope

PASSWORD = "Deployment-test-password-42"


@pytest.fixture
def public_client(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "public_origin", "https://testserver")
    monkeypatch.setattr(settings, "auth_cookie_secure", True)
    monkeypatch.setattr(settings, "auth_admin_password", PASSWORD)
    auth.initialize_auth()
    from app.main import app

    # The outer client fixture owns lifecycle; alternate cookies/origins must
    # not start and stop the same global worker pool a second time.
    browser = TestClient(app, base_url="https://testserver", headers={"Origin": "https://testserver"})
    try:
        yield browser
    finally:
        browser.close()


def _login(browser, username="admin", password=PASSWORD):
    response = browser.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response


def _account(browser):
    _login(browser)
    username = "learner_" + uuid4().hex[:12]
    response = browser.post("/api/auth/users", json={"username": username, "password": PASSWORD})
    assert response.status_code == 201, response.text
    browser.post("/api/auth/logout")
    _login(browser, username)
    return response.json()


def test_production_rejects_unsafe_configuration():
    for values in ({"auth_enabled": False}, {"auth_cookie_secure": False}, {"public_origin": "http://example.com"}, {"worker_threads": 0}):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, app_env="production", **{
                **{"auth_enabled": True, "auth_cookie_secure": True, "public_origin": "https://example.com", "worker_threads": 2}, **values})


def test_capacity_is_admin_only_and_bounded(public_client):
    browser = public_client
    assert browser.get("/api/auth/capacity").status_code == 401
    user = _login(browser).json()
    response = browser.get("/api/auth/capacity")
    assert response.status_code == 200
    assert user["id"] not in response.text and PASSWORD not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["lanes"]["general"]["active"] >= 1
    assert "pending_notifications" in response.json()["workers"]
    assert "oldest_notification_sec" in response.json()["workers"]
    assert "disk_free_mb" in response.json()["health"]
    assert response.json()["lanes"]["login"]["completed"] >= 1
    assert set(response.json()["history_cache"]) == {"hits", "misses", "bytes", "limit_mb", "evictions", "entries", "oversized"}
    readings = response.json()["resources"]
    assert set(readings) == {"cpu_percent", "sample_seconds", "rss_bytes", "group_bytes", "group_limit_bytes",
                             "temp_free_bytes", "age_seconds", "window"}
    assert set(readings["window"]) == {"seconds", "samples", "cpu_peak_percent", "rss_peak_bytes",
                                       "group_peak_bytes", "temp_min_free_bytes", "sustained_memory_high"}
    assert readings["window"]["samples"] >= 1
    _account(browser)
    assert browser.get("/api/auth/capacity").status_code == 403


def test_pilot_accounts_have_independent_drafts_and_quota_rollback(public_client, monkeypatch):
    from app.models import OcrReview, OcrPreview

    browser = public_client
    user = _account(browser)
    settings = get_settings()
    monkeypatch.setattr(settings, "ocr_enabled", True)
    monkeypatch.setattr(settings, "ocr_accounts", user["username"] + ",admin")
    monkeypatch.setattr(settings, "max_active_jobs_per_account", 1)
    with tenant_scope(user["id"]), db_session() as session:
        from app.models import Subject
        from app.services.ocr import NO_TEXT, text_bytes

        sid = session.scalar(select(Subject.id))
        material = Material(subject_id=sid, title="私有扫描页", status="failed", source_type="pdf", error=NO_TEXT)
        session.add(material)
        session.flush()
        pages = [{"text": "这是一份隔离的校对稿，讲述信道复用的基本原理和应用。"}]
        session.add(OcrReview(material_id=material.id, status="draft", pages_json=pages,
                              size_bytes=text_bytes(pages) + 4))
        session.flush()
        session.add(OcrPreview(material_id=material.id, page=1, jpeg=b"test"))
        session.add(Job(kind="ingest", ref_id="busy", status="queued"))
    url = f"/api/materials/{material.id}/ocr"
    assert browser.get(url + "/pages/1").content == b"test"
    data = {"revision": 1, "pages": [pages[0]["text"]], "confirmed": True}
    assert browser.post(url + "/confirm", json=data).status_code == 429
    assert browser.get(url).json()["revision"] == 1
    assert browser.get(url + "/pages/1").content == b"test"
    browser.post("/api/auth/logout")
    _login(browser)
    assert browser.get(url).status_code == 404
    assert browser.get(url + "/pages/1").status_code == 404
    assert browser.post(url + "/confirm", json=data).status_code == 404
    monkeypatch.setattr(settings, "ocr_accounts", user["username"])
    assert browser.get(url).status_code == 403


def test_plan_is_private_even_with_known_subject_and_chapter_ids(public_client):
    browser = public_client
    _account(browser)
    sid = browser.get("/api/subjects").json()[0]["id"]
    browser.post("/api/materials/paste", json={"subject_id": sid, "title": "备考私有", "text": "复习先进先出队列的特点和循环队列的区别。"})
    path = f"/api/subjects/{sid}/study-plan"
    anchor = browser.get(path + "/chapters").json()[0]["chunk_id"]
    goal = dict(expected_revision=0, daily_minutes=10, exam_date="2099-01-01", time_zone="UTC", chapter_ids=[anchor])
    assert browser.put(path, json=goal).status_code == 200
    assert browser.get(f"/api/stats/weekly?subject_id={sid}").json()["time_zone"] == "UTC"
    browser.post("/api/auth/logout")
    _login(browser)
    own = browser.get("/api/subjects").json()[0]["id"]
    assert browser.get(path + "/chapters").status_code == 404
    assert browser.put(path, json=goal).status_code == 404
    assert browser.put(f"/api/subjects/{own}/study-plan", json=goal).status_code == 409
    assert browser.get(f"/api/stats/overview?subject_id={sid}").json()["study_plan"] is None
    assert browser.get(f"/api/stats/weekly?subject_id={sid}").status_code == 404


def test_grading_reserve_is_bounded_and_duplicate_safe(public_client, monkeypatch):
    from app.main import app
    from app.models import Exam, ExamAttempt

    before = app.state.capacity.snapshot()["submission"]["samples"]
    user = _account(public_client)
    subject_id = public_client.get("/api/subjects").json()[0]["id"]
    monkeypatch.setattr(get_settings(), "max_active_jobs_per_account", 1)
    monkeypatch.setattr(jobs.runner, "dispatch_staged", lambda *_: None)
    with tenant_scope(user["id"]), db_session() as session:
        exam = Exam(subject_id=subject_id, title="限流测试", status="ready")
        session.add(exam)
        session.flush()
        first, second = ExamAttempt(exam_id=exam.id), ExamAttempt(exam_id=exam.id)
        session.add_all([first, second, Job(kind="ingest", ref_id="busy")])
    for _ in range(2):
        assert public_client.post(f"/api/attempts/{first.id}/submit").status_code == 200
    assert public_client.post(f"/api/attempts/{second.id}/submit").status_code == 429
    timings = app.state.capacity.snapshot()["submission"]
    assert timings["samples"] == before + 1
    assert all(0 <= value <= timings["total_p95_ms"] for value in timings["p95_ms"].values())
    assert first.id not in str(timings) and user["id"] not in str(timings)
    with tenant_scope(user["id"]), db_session() as session:
        assert session.get(ExamAttempt, second.id).status == "in_progress"
        assert len(list(session.scalars(select(Job)))) == 2


def test_report_reviews_and_citations_are_private_to_the_account(public_client):
    from app.models import Exam, ExamAttempt, MaterialChunk, Question

    owner = _account(public_client)
    sid = public_client.get("/api/subjects").json()[0]["id"]
    with tenant_scope(owner["id"]), db_session() as session:
        exam = Exam(subject_id=sid, title="个人试卷", status="ready")
        material = Material(subject_id=sid, title="个人讲义", status="ready")
        session.add_all([exam, material])
        session.flush()
        chunk = MaterialChunk(material_id=material.id, text="私有原文")
        session.add(chunk)
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status="graded")
        question = Question(exam_id=exam.id, stem="个人题目", source_chunk_ids_json=[chunk.id])
        session.add_all([attempt, question])
    path = f"/api/attempts/{attempt.id}"
    item = path + f"/questions/{question.id}"
    flag = {"category": "grading", "note": "私有说明"}
    assert public_client.put(item + "/issue", json=flag).status_code == 200
    assert public_client.post(path + f"/answers/{question.id}/grade", json={"score": 5}).status_code == 200
    assert public_client.get(item + "/sources").json()["chunks"][0]["text"] == "私有原文"
    assert public_client.get(item + "/revisions").json()[0]["score"] == 5
    public_client.post("/api/auth/logout")
    _login(public_client)
    for url in (path + "/report", item + "/sources", item + "/revisions"):
        assert public_client.get(url).status_code == 404
    assert public_client.put(item + "/issue", json=flag).status_code == 404
    assert public_client.delete(item + "/issue").status_code == 404
    assert public_client.post(path + f"/answers/{question.id}/grade", json={"score": 0}).status_code == 400


def test_anonymous_cannot_read_or_mutate_any_learning_data(public_client):
    browser = public_client
    for path in ("/api/subjects", "/api/materials", "/api/settings", "/api/jobs/latest?kind=ingest&ref_id=x", "/docs", "/openapi.json"):
        assert browser.get(path).status_code == 401
    assert browser.post("/api/subjects", json={"name": "anonymous"}).status_code == 401
    assert browser.get("/api/health/live").json() == {"status": "ok"}
    assert browser.get("/api/health/ready").status_code == 200


def test_session_is_secure_revocable_and_not_stored_in_plaintext(public_client):
    browser = public_client
    response = _login(browser)
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    token = browser.cookies.get(auth.COOKIE_NAME)
    with auth.control_db() as connection:
        stored = connection.execute("SELECT token_hash FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        assert stored and stored[0] != token
    assert browser.get("/api/auth/me").json()["is_admin"]
    assert browser.post("/api/auth/logout").status_code == 204
    browser.cookies.set(auth.COOKIE_NAME, token)
    assert browser.get("/api/auth/me").status_code == 401


def test_cookie_mutations_require_exact_origin_including_login(public_client):
    browser = public_client
    assert browser.post("/api/auth/login", headers={"Origin": "https://evil.example"}, json={"username": "admin", "password": PASSWORD}).status_code == 403
    _login(browser)
    assert browser.post("/api/subjects", headers={"Origin": "https://testserver.evil.example"}, json={"name": "blocked"}).status_code == 403
    assert browser.post("/api/auth/logout", headers={"Origin": "null"}).status_code == 403


def test_accounts_isolate_subjects_files_settings_and_job_retries(public_client, subject_id):
    browser = public_client
    _login(browser)
    material = browser.post("/api/materials/paste", json={"subject_id": subject_id, "title": "管理员私有资料", "text": "管理员独有的资料内容，任何普通账号都不能读取或修改。"}).json()
    assert material.get("id"), material
    with db_session() as session:
        job = session.scalar(select(Job).where(Job.ref_id == material["id"]))
        job_id = job.id
    user = _account(browser)
    subjects = browser.get("/api/subjects").json()
    assert len(subjects) == 1 and subjects[0]["id"] != subject_id
    assert browser.get("/api/materials").json() == []
    for method, path, kwargs in (
        ("get", f"/api/materials/{material['id']}", {}),
        ("patch", f"/api/materials/{material['id']}", {"json": {"title": "stolen"}}),
        ("delete", f"/api/materials/{material['id']}", {}),
        ("get", f"/api/jobs/{job_id}", {}),
        ("post", f"/api/jobs/{job_id}/retry", {}),
    ):
        assert getattr(browser, method)(path, **kwargs).status_code == 404
    denied = browser.post("/api/materials/paste", json={"subject_id": subject_id, "title": "越权", "text": "尝试将资料写入另一个账号的学习空间，这是必须被拒绝的写入。"})
    assert denied.status_code == 404
    assert browser.get("/api/auth/users").status_code == 403
    own = browser.post("/api/materials/paste", json={"subject_id": subjects[0]["id"], "title": "普通账号资料", "text": "本账号独立学习资料，文件和知识点需要保存在本账号目录中。"})
    assert own.status_code == 201, own.text
    with tenant_scope(user["id"]), db_session() as session:
        path = Path(session.get(Material, own.json()["id"]).stored_path)
        assert path.is_relative_to(get_upload_dir()) and path.exists()
    assert browser.put("/api/settings/review", json={"intervals_days": [1, 5, 10], "failure_days": 2}).status_code == 200
    browser.post("/api/auth/logout")
    _login(browser)
    assert browser.get("/api/settings/review").json()["intervals_days"] != [1, 5, 10]
    assert browser.get(f"/api/materials/{own.json()['id']}").status_code == 404
    assert browser.get(f"/api/materials/{material['id']}").status_code == 200


def test_disable_revokes_existing_sessions_and_password_change_revokes_all(public_client):
    browser = public_client
    user = _account(browser)
    old_token = browser.cookies.get(auth.COOKIE_NAME)
    replacement = PASSWORD + "new"
    assert browser.put("/api/auth/password", json={"current_password": PASSWORD, "new_password": replacement}).status_code == 204
    browser.cookies.set(auth.COOKIE_NAME, old_token)
    assert browser.get("/api/auth/me").status_code == 401
    browser.cookies.clear()
    _login(browser, user["username"], replacement)
    learner_token = browser.cookies.get(auth.COOKIE_NAME)
    browser.post("/api/auth/logout")
    _login(browser)
    assert browser.post(f"/api/auth/users/{user['id']}/disable").status_code == 200
    browser.cookies.clear()
    browser.cookies.set(auth.COOKIE_NAME, learner_token)
    assert browser.get("/api/auth/me").status_code == 401
    browser.cookies.clear()
    assert browser.post("/api/auth/login", json={"username": user["username"], "password": replacement}).status_code == 401


def test_login_attempts_are_limited_in_persistent_control_database(public_client):
    browser = public_client
    username = "missing_" + uuid4().hex[:12]
    for _ in range(8):
        assert browser.post("/api/auth/login", json={"username": username, "password": "incorrect"}).status_code == 401
    response = browser.post("/api/auth/login", json={"username": username, "password": "incorrect"})
    assert response.status_code == 429 and response.headers.get("retry-after")


def test_ordinary_users_never_inherit_operator_model_key(public_client, monkeypatch):
    _account(public_client)
    monkeypatch.setattr(get_settings(), "deepseek_api_key", "operator-secret-key")
    assert public_client.get("/api/settings").json()["api_key_set"] is False


def test_tenant_worker_queue_and_recovery_keep_account_context(public_client, monkeypatch):
    user = _account(public_client)
    seen = []
    with tenant_scope(user["id"]), db_session() as session:
        job = Job(kind="test_tenant", ref_id="resource", status="queued")
        session.add(job)
        session.flush()
        job_id = job.id
    monkeypatch.setattr(jobs, "_handler_for", lambda _kind: lambda *_args: seen.append(current_namespace()))
    runner = jobs.JobRunner(workers=1)
    with tenant_scope(user["id"]):
        runner._reap_expired()
    assert (user["id"], job_id) in list(runner._queue.queue)
    worker = threading.Thread(target=runner._execute, args=((user["id"], job_id),))
    worker.start()
    worker.join(10)
    assert not worker.is_alive() and seen == [user["id"]]
    with tenant_scope(user["id"]), db_session() as session:
        assert session.get(Job, job_id).status == "succeeded"
    with db_session() as session:
        assert session.get(Job, job_id) is None


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000", "https://169.254.169.254", "https://api.deepseek.com.evil.example", "https://api.deepseek.com:8443", "https://user:secret@api.deepseek.com"])
def test_public_model_requests_reject_internal_and_unapproved_endpoints(public_client, url):
    from app.services.llm.network_policy import check_model_endpoint
    from app.services.llm import LLMError

    with pytest.raises(LLMError):
        check_model_endpoint(url)


def test_public_model_gateway_accepts_only_exact_operator_allowlist(public_client):
    from app.services.llm.network_policy import check_model_endpoint

    check_model_endpoint("https://api.deepseek.com/v1/chat/completions")


def test_batch_capacity_rejection_leaves_no_files_materials_or_jobs(public_client, monkeypatch):
    browser = public_client
    user = _account(browser)
    subject = browser.get("/api/subjects").json()[0]["id"]
    monkeypatch.setattr(get_settings(), "max_active_jobs_per_account", 1)
    response = browser.post("/api/materials", data={"subject_id": subject}, files=[
        ("files", ("first.txt", "第一份独立资料内容，测试整批容量拒绝不会产生部分导入。".encode(), "text/plain")),
        ("files", ("second.txt", "第二份独立资料内容，超过一个后台名额需要拒绝整个批次。".encode(), "text/plain")),
    ])
    assert response.status_code == 429
    assert browser.get("/api/materials").json() == []
    with tenant_scope(user["id"]), db_session() as session:
        assert list(get_upload_dir().iterdir()) == []
        assert list(session.scalars(select(Job))) == []


def test_office_expansion_and_sparse_sheet_budgets_reject_before_heavy_parsing(public_client, tmp_path, monkeypatch):
    import zipfile
    from openpyxl import Workbook
    from app.parsers import parse_document
    from app.parsers.limits import DocumentLimitExceeded

    monkeypatch.setattr(get_settings(), "document_max_expanded_mb", 1)
    compressed = tmp_path / "compressed.docx"
    with zipfile.ZipFile(compressed, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "A" * (1024 * 1024 + 1))
    assert compressed.stat().st_size < 5000
    with pytest.raises(DocumentLimitExceeded):
        parse_document(compressed, "docx")
    sparse = tmp_path / "sparse.xlsx"
    workbook = Workbook()
    workbook.active.cell(row=10000, column=100, value="only one filled cell")
    workbook.save(sparse)
    with pytest.raises(DocumentLimitExceeded):
        parse_document(sparse, "xlsx")


def test_expired_session_is_rejected(public_client):
    browser = public_client
    _login(browser)
    token = browser.cookies.get(auth.COOKIE_NAME)
    with auth.control_db() as connection:
        connection.execute("UPDATE sessions SET expires_at=0 WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
    assert browser.get("/api/materials").status_code == 401


def test_identical_resource_ids_do_not_reuse_another_account_retrieval_cache(public_client):
    from datetime import datetime
    from app.models import MaterialChunk, Subject
    from app.services.retrieval import search_chunks

    user = _account(public_client)
    subject_id = uuid4().hex
    material_id = uuid4().hex
    chunk_id = uuid4().hex
    for namespace, text in (("local", "管理员独有原文"), (user["id"], "普通账号独有原文")):
        with tenant_scope(namespace), db_session() as session:
            session.add(Subject(id=subject_id, name="cache-" + subject_id))
            session.flush()
            session.add(Material(id=material_id, subject_id=subject_id, title="Same ID", status="ready", updated_at=datetime(2026, 1, 1)))
            session.flush()
            session.add(MaterialChunk(id=chunk_id, material_id=material_id, text=text, ordinal=0))
        with tenant_scope(namespace):
            results = search_chunks(subject_id, "", top_k=1)
            assert [chunk.text for chunk in results] == [text]


def test_exam_answers_reports_pdf_and_statistics_remain_private(public_client):
    browser = public_client
    owner = _account(browser)
    subject = browser.get("/api/subjects").json()[0]["id"]
    material = browser.post("/api/materials/paste", json={"subject_id": subject, "title": "二分查找", "text": "二分查找要求序列有序。每一步比较中间元素，将待查范围缩小一半。二分查找的时间复杂度为对数级别。"}).json()
    response = browser.post("/api/exams", json={"subject_id": subject, "material_ids": [material["id"]], "specs": [{"type": "single", "count": 1, "points": 5}]})
    assert response.status_code == 201 and response.json()["status"] == "ready", response.text
    exam = response.json()["id"]
    attempt = browser.post(f"/api/exams/{exam}/attempts").json()
    attempt_id = attempt["attempt"]["id"]
    question_id = attempt["questions"][0]["id"]
    assert browser.post(f"/api/attempts/{attempt_id}/submit").status_code == 200
    other = _account(browser)
    assert other["id"] != owner["id"]
    for path in (f"/api/exams/{exam}", f"/api/exams/{exam}/review", f"/api/exams/{exam}/pdf", f"/api/attempts/{attempt_id}", f"/api/attempts/{attempt_id}/report"):
        assert browser.get(path).status_code == 404
    assert browser.patch(f"/api/attempts/{attempt_id}/answers/{question_id}", json={"response": {"choice": "A"}}).status_code == 404
    assert browser.post(f"/api/exams/{exam}/attempts").status_code == 404
    assert browser.get("/api/exams").json() == []
