"""Pytest bootstrap: isolate data dir and pin the offline mock provider."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="learnpilot-test-"))
os.environ["LEARNPILOT_DATA_DIR"] = str(_TMP)
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["WORKER_THREADS"] = "0"
os.environ["UPLOAD_MAX_MB"] = "10"

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def subject_id(client) -> str:
    response = client.get("/api/subjects")
    assert response.status_code == 200
    subjects = response.json()
    assert subjects, "默认学习空间应被自动创建"
    return subjects[0]["id"]


def pytest_sessionfinish(session, exitstatus):  # noqa: ANN001
    from app.db import reset_engine

    reset_engine()
    shutil.rmtree(_TMP, ignore_errors=True)
