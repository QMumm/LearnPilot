"""Run with: backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p test_data_backup.py"""

from __future__ import annotations

import json
from contextlib import closing
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from data_backup import create_backup, restore_backup


LEGACY_REVISION = "c6385aa1ee317d853d3db39ffd274f24539ece00"
LEGACY_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "legacy_c6385aa1"

# This is seed data, not a recreation of the old schema. The frozen legacy
# models/init_db create their actual pre-Alembic schema in a separate process.
LEGACY_SEED = r'''
from datetime import datetime, timedelta
from pathlib import Path
from app import db, models as m
from app.config import DATA_DIR, ensure_dirs

ensure_dirs()
db.init_db()
now = datetime(2026, 11, 29, 12, 0)
text = '队列遵循先进先出规则，栈遵循后进先出规则。二叉树每个结点最多有两个子结点。'
upload = DATA_DIR / 'uploads' / '旧版资料.txt'
upload.write_text(text, encoding='utf-8')
with db.db_session() as s:
    s.add(m.Subject(id='legacy-subject', name='旧版学习空间', description='跨版本恢复演练'))
    s.flush()
    s.add(m.Material(id='legacy-material', subject_id='legacy-subject', title='旧版资料',
                     source_type='txt', filename=upload.name, stored_path=str(upload),
                     size_bytes=upload.stat().st_size, char_count=len(text), chunk_count=1,
                     kp_count=1, status='ready'))
    s.add(m.KnowledgePoint(id='legacy-kp', subject_id='legacy-subject', name='队列', summary=text))
    s.flush()
    s.add(m.MaterialChunk(id='legacy-chunk', material_id='legacy-material', ordinal=0,
                         heading='队列与栈', text=text, char_count=len(text)))
    s.add(m.Exam(id='legacy-exam', subject_id='legacy-subject', title='旧版试卷', status='ready',
               question_count=1, total_points=5, config_json={'material_ids': ['legacy-material']}))
    s.flush()
    s.add(m.ChunkKP(chunk_id='legacy-chunk', kp_id='legacy-kp'))
    s.add(m.Question(id='legacy-question', exam_id='legacy-exam', ordinal=1, type='single',
                    stem='队列遵循什么规则？', options_json=[{'key':'A','text':'先进先出'},
                                                         {'key':'B','text':'后进先出'}],
                    answer_json={'choice':'A'}, explanation='队列先进先出。', points=5,
                    kp_ids_json=['legacy-kp'], source_chunk_ids_json=['legacy-chunk']))
    s.add(m.ExamAttempt(id='legacy-attempt', exam_id='legacy-exam', status='graded',
                       grading_status='completed', started_at=now - timedelta(minutes=2),
                       submitted_at=now, graded_at=now, score=0, max_score=5, accuracy=0,
                       duration_sec=120, report_json={'headline':'旧版报告','advice':['复习队列规则']}))
    s.flush()
    s.add(m.Answer(id='legacy-answer', attempt_id='legacy-attempt', question_id='legacy-question',
                  response_json={'choice':'B'}, score=0, is_correct=False, auto_graded=True,
                  needs_review=False, grading_source='auto', graded_at=now,
                  ai_feedback_json={'detail':'队列应为先进先出'}))
    s.flush()
    s.add(m.ReviewCard(id='legacy-card', subject_id='legacy-subject', question_id='legacy-question',
                      source_attempt_id='legacy-attempt', source_answer_id='legacy-answer',
                      wrong_count=1, review_count=1, streak=1, interval_days=3, status='active',
                      last_wrong_at=now, last_reviewed_at=now + timedelta(days=1),
                      due_at=now + timedelta(days=4)))
    s.add(m.ErrorTag(id='legacy-tag', answer_id='legacy-answer', kp_id='legacy-kp', tag='concept'))
    s.add(m.Mastery(id='legacy-mastery', subject_id='legacy-subject', kp_id='legacy-kp',
                   attempts=4, correct=1, score=0.42, last_practiced_at=now,
                   trend_json=[{'score':0.42, 'at':now.isoformat()}]))
    s.add(m.TrainingSession(id='legacy-training', subject_id='legacy-subject',
                           source_attempt_id='legacy-attempt', target_kp_ids_json=['legacy-kp'],
                           status='completed', summary_json={'headline':'旧版训练小结'}))
    s.flush()
    s.add(m.ReviewEvent(id='legacy-event', card_id='legacy-card', response_json={'choice':'A'},
                       score=5, is_correct=True, feedback_json={'detail':'复习答对'},
                       created_at=now + timedelta(days=1)))
    s.add(m.TrainingItem(id='legacy-item', session_id='legacy-training', ordinal=1,
                        stage='variant', type='single', kp_id='legacy-kp', answered=True,
                        correct=True, score=5, response_json={'choice':'A'},
                        payload_json={'stem':'队列规则','answer':{'choice':'A'}}))
    s.add(m.AppSetting(key='llm', value_json={'provider':'mock','model':'legacy-backup-model',
                                            'api_key':'synthetic-not-a-real-key'}))
    s.add(m.AiCall(id='legacy-call', provider='mock', model='legacy-backup-model', purpose='fixture'))
    s.add(m.Job(id='legacy-job', kind='create_exam', ref_id='legacy-exam', status='succeeded',
               progress=100, stage='done', started_at=now, finished_at=now))
db.get_engine().dispose()
'''

CURRENT_RESTORE_CHECK = r'''
from sqlalchemy import inspect, text
from fastapi.testclient import TestClient
from app import db

# Invoke the actual startup migration, twice, rather than creating current
# tables and deleting columns to manufacture an apparently old database.
db.init_db()
db.init_db()
schema = inspect(db.get_engine())
assert {'worker_id', 'heartbeat_at', 'lease_until'} <= {c['name'] for c in schema.get_columns('jobs')}
with db.get_engine().connect() as c:
    assert c.scalar(text('SELECT version_num FROM alembic_version')) == '0008_ocr_reviews'
    assert c.execute(text("SELECT worker_id, heartbeat_at, lease_until FROM jobs WHERE id='legacy-job'")).one() == ('', None, None)
    assert c.scalar(text("SELECT extraction_report_json FROM materials WHERE id='legacy-material'")) is None

from app.main import app
with TestClient(app) as c:
    def get(path):
        response = c.get('/api/' + path)
        assert response.status_code == 200, response.text
        return response.json()
    assert get('materials/legacy-material')['chunks'][0]['text'].startswith('队列遵循')
    assert get('exams/legacy-exam')['questions'][0]['id'] == 'legacy-question'
    report = get('attempts/legacy-attempt/report')
    assert report['attempt']['score'] == 0 and report['attempt']['max_score'] == 5
    assert report['questions'][0]['answer']['response'] == {'choice':'B'}
    assert report['headline'] == '旧版报告'
    assert report['questions'][0]['issue'] is None and report['questions'][0]['revision'] == 0
    sources = get('attempts/legacy-attempt/questions/legacy-question/sources')
    assert sources['chunks'][0]['text'].startswith('队列遵循')
    card = get('reviews/legacy-card')
    assert card['review_count'] == 1 and card['streak'] == 1 and card['interval_days'] == 3
    assert card['due_at'] == '2026-12-03T12:00:00Z'
    assert card['history'][0]['response'] == {'choice':'A'}
    assert get('training/sessions/legacy-training')['summary']['headline'] == '旧版训练小结'
    assert get('settings')['model'] == 'legacy-backup-model'
db.get_engine().dispose()
'''


class LegacyUpgradeTests(unittest.TestCase):
    """c6385aa1 pre-Alembic -> current head -> pre-upgrade backup rollback.

    Frozen legacy DB/model/config sources make this work in shallow CI clones.
    This checks old-schema data and old ORM bootstrap/read/write, not the full
    historical HTTP/UI, historical dependency lock, arbitrary older releases,
    PostgreSQL, or downgrading an already migrated database. Rollback restores
    the original backup and necessarily discards later writes.
    """

    def _run_app(self, source: Path, data: Path, code: str) -> None:
        env = dict(os.environ, LEARNPILOT_DATA_DIR=str(data),
                   DATABASE_URL=f"sqlite:///{(data / 'learnpilot.db').as_posix()}",
                   LLM_PROVIDER="mock", DEEPSEEK_API_KEY="", WORKER_THREADS="0", PYTHONUTF8="1",
                   PYTHONOPTIMIZE="")
        # Neither current nor historical code may load the user's .env files.
        disable_env_files = "from app.config import Settings\nSettings.model_config['env_file'] = None\n"
        result = subprocess.run([sys.executable, "-c", disable_env_files + code],
                                cwd=source, env=env, capture_output=True, text=True,
                                encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def _records(self, database: Path, columns: dict | None = None) -> dict:
        with closing(sqlite3.connect(database)) as connection:
            connection.row_factory = sqlite3.Row
            if columns is None:
                tables = [row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                columns = {table: [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
                           for table in tables}
            result = {}
            for table, names in columns.items():
                projection = ", ".join(f'"{name}"' for name in names)
                rows = [dict(row) for row in connection.execute(f'SELECT {projection} FROM "{table}"')]
                for row in rows:
                    if table == "materials" and row["stored_path"]:
                        row["stored_path"] = "uploads/" + Path(row["stored_path"]).name
                result[table] = sorted(rows, key=lambda row: json.dumps(row, sort_keys=True))
        return {"columns": columns, "rows": result}

    def test_legacy_backup_upgrades_and_original_backup_reopens_with_legacy_code(self) -> None:
        with tempfile.TemporaryDirectory(prefix="learnpilot-upgrade-restore-") as temporary:
            root = Path(temporary)
            legacy_code = root / "legacy-code"
            provenance = json.loads((LEGACY_FIXTURE / "source.json").read_text(encoding="utf-8"))
            self.assertEqual(provenance["revision"], LEGACY_REVISION)
            self.assertEqual(set(provenance["files"]), {"backend/app/config.py", "backend/app/db.py",
                                                       "backend/app/models.py"})
            for name, expected_hash in provenance["files"].items():
                content = (LEGACY_FIXTURE / "app" / Path(name).name).read_bytes()
                # git show uses LF; Windows checkouts may use CRLF.
                self.assertEqual(hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest(), expected_hash, name)
            shutil.copytree(LEGACY_FIXTURE / "app", legacy_code / "app")
            original = root / "original"
            self._run_app(legacy_code, original, LEGACY_SEED)
            original_db = original / "learnpilot.db"
            before = self._records(original_db)
            with closing(sqlite3.connect(original_db)) as connection:
                original_stored_path = connection.execute(
                    "SELECT stored_path FROM materials WHERE id='legacy-material'"
                ).fetchone()[0]
            self.assertNotIn("alembic_version", before["columns"])
            self.assertNotIn("lease_until", before["columns"]["jobs"])
            self.assertTrue(all(before["rows"].values()), "Every historical table must contain synthetic data")

            archive = root / "pre-upgrade.zip"
            create_backup(original, archive)
            archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
            upgraded = root / "upgraded"
            restore_backup(archive, upgraded)
            current_code = Path(__file__).resolve().parents[1] / "backend"
            self._run_app(current_code, upgraded, CURRENT_RESTORE_CHECK)
            self.assertEqual(self._records(upgraded / "learnpilot.db", before["columns"]), before)
            with closing(sqlite3.connect(upgraded / "learnpilot.db")) as connection:
                path = Path(connection.execute("SELECT stored_path FROM materials").fetchone()[0])
                self.assertEqual(path, upgraded / "uploads" / "旧版资料.txt")
                self.assertEqual(path.read_bytes(), (original / "uploads" / "旧版资料.txt").read_bytes())

            # Simulate post-upgrade writes. A rollback is a separate restore of
            # the unchanged pre-upgrade backup, never an in-place DB downgrade.
            self._run_app(current_code, upgraded, """
from app import db, models as m
with db.db_session() as s:
    s.get(m.AppSetting, 'llm').value_json = {'provider':'mock','model':'post-upgrade-only'}
db.get_engine().dispose()
""")
            with closing(sqlite3.connect(upgraded / "learnpilot.db")) as connection:
                settings = json.loads(connection.execute("SELECT value_json FROM app_settings WHERE key='llm'").fetchone()[0])
                self.assertEqual(settings["model"], "post-upgrade-only")
            rollback = root / "rollback"
            restore_backup(archive, rollback)
            self.assertEqual(self._records(rollback / "learnpilot.db"), before)
            self._run_app(legacy_code, rollback, """
from sqlalchemy import inspect
from app import db, models as m
db.init_db()
db.init_db()
assert 'alembic_version' not in inspect(db.get_engine()).get_table_names()
assert 'lease_until' not in {c['name'] for c in inspect(db.get_engine()).get_columns('jobs')}
with db.db_session() as s:
    assert s.get(m.AppSetting, 'llm').value_json['model'] == 'legacy-backup-model'
    assert s.get(m.ReviewCard, 'legacy-card').review_count == 1
    s.add(m.AppSetting(key='rollback-probe', value_json={'write':'ok'}))
with db.db_session() as s:
    assert s.get(m.AppSetting, 'rollback-probe').value_json == {'write':'ok'}
db.get_engine().dispose()
""")
            after_rollback = self._records(rollback / "learnpilot.db")
            after_rollback["rows"]["app_settings"] = [row for row in after_rollback["rows"]["app_settings"]
                                                        if row["key"] != "rollback-probe"]
            self.assertEqual(after_rollback, before)
            self.assertEqual(self._records(original_db), before)
            with closing(sqlite3.connect(original_db)) as connection:
                self.assertEqual(connection.execute("SELECT stored_path FROM materials").fetchone()[0],
                                 original_stored_path)
            self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), archive_hash)


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="learnpilot-backup-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.data = self.root / "original"
        self.uploads = self.data / "uploads"
        self.uploads.mkdir(parents=True)
        self.upload = self.uploads / "原始资料.txt"
        self.upload.write_text("二叉树每个结点最多有两个子结点。", encoding="utf-8")
        self.db_path = self.data / "learnpilot.db"
        # The open WAL connection catches raw database copies that omit WAL.
        self.connection = sqlite3.connect(self.db_path)
        self.addCleanup(self.connection.close)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript("""
            CREATE TABLE subjects(id TEXT PRIMARY KEY, name TEXT);
            CREATE TABLE materials(id TEXT PRIMARY KEY, subject_id TEXT REFERENCES subjects(id), stored_path TEXT, status TEXT);
            CREATE TABLE exam_attempts(id TEXT PRIMARY KEY, score REAL, status TEXT);
            CREATE TABLE review_cards(id TEXT PRIMARY KEY, review_count INTEGER, due_at TEXT);
            CREATE TABLE app_settings(key TEXT PRIMARY KEY, value_json TEXT);
            CREATE TABLE alembic_version(version_num TEXT);
            INSERT INTO subjects VALUES ('subject', '数据结构');
            INSERT INTO exam_attempts VALUES ('attempt', 82.5, 'graded');
            INSERT INTO review_cards VALUES ('review', 2, '2026-12-04T00:00:00');
            INSERT INTO app_settings VALUES ('llm', '{"provider":"mock","api_key":"private-test-setting"}');
            INSERT INTO alembic_version VALUES ('0002_job_leases');
        """)
        self.connection.execute("INSERT INTO materials VALUES ('material', 'subject', ?, 'ready')", (str(self.upload),))
        self.connection.commit()
        self.archive = self.root / "backup.zip"
        self.restored = self.root / "restored"

    def test_restore_preserves_learning_settings_wal_and_rebases_reparse_source(self) -> None:
        create_backup(self.data, self.archive)
        restore_backup(self.archive, self.restored)
        with closing(sqlite3.connect(self.restored / "learnpilot.db")) as restored:
            self.assertEqual(restored.execute("SELECT score, status FROM exam_attempts").fetchone(), (82.5, "graded"))
            self.assertEqual(restored.execute("SELECT review_count, due_at FROM review_cards").fetchone(), (2, "2026-12-04T00:00:00"))
            settings = json.loads(restored.execute("SELECT value_json FROM app_settings").fetchone()[0])
            self.assertEqual(settings["api_key"], "private-test-setting")
            path = Path(restored.execute("SELECT stored_path FROM materials").fetchone()[0])
            self.assertEqual(path, self.restored / "uploads" / self.upload.name)
            self.assertEqual(path.read_text(encoding="utf-8"), self.upload.read_text(encoding="utf-8"))
        # Restoring must never rewrite paths in the original database.
        self.assertEqual(self.connection.execute("SELECT stored_path FROM materials").fetchone()[0], str(self.upload))

    def test_pending_upload_cleanup_survives_restore_and_runs_under_new_root(self) -> None:
        actual = self.root / "pending-cleanup"
        actual.mkdir()
        backend = Path(__file__).resolve().parents[1] / "backend"
        env = dict(os.environ, LEARNPILOT_DATA_DIR=str(actual),
                   DATABASE_URL=f"sqlite:///{(actual / 'learnpilot.db').as_posix()}",
                   LLM_PROVIDER="mock", WORKER_THREADS="0", AUTH_ENABLED="false", PYTHONUTF8="1")
        seed = '''
from app.config import ensure_dirs, get_upload_dir
from app.db import init_db, db_session, get_engine
from app.models import Subject, Material
from app.services.upload_cleanup import stage_upload_cleanup
ensure_dirs()
init_db()
identifier = 'f' * 32
path = get_upload_dir() / (identifier + '.txt')
path.write_bytes(b'pending source bytes')
with db_session() as session:
    subject = Subject(name='backup cleanup fixture')
    session.add(subject)
    session.flush()
    material = Material(id=identifier, subject_id=subject.id, stored_path=str(path),
                        size_bytes=path.stat().st_size, title='cleanup fixture', status='ready')
    session.add(material)
    session.flush()
    stage_upload_cleanup(session, material)
    session.delete(material)
get_engine().dispose()
'''
        result = subprocess.run([sys.executable, "-c", seed], cwd=backend, env=env,
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        with closing(sqlite3.connect(actual / "learnpilot.db")) as connection:
            original = json.loads(connection.execute(
                "SELECT value_json FROM app_settings WHERE key LIKE 'upload-cleanup:%'").fetchone()[0])
        create_backup(actual, self.archive)
        restore_backup(self.archive, self.restored)
        restored_file = self.restored / "uploads" / original["name"]
        self.assertEqual(restored_file.read_bytes(), b"pending source bytes")
        with closing(sqlite3.connect(self.restored / "learnpilot.db")) as connection:
            self.assertEqual(json.loads(connection.execute(
                "SELECT value_json FROM app_settings WHERE key LIKE 'upload-cleanup:%'").fetchone()[0]), original)
        env.update(LEARNPILOT_DATA_DIR=str(self.restored),
                   DATABASE_URL=f"sqlite:///{(self.restored / 'learnpilot.db').as_posix()}")
        verify = '''
from sqlalchemy import select
from app.config import get_upload_dir
from app.db import db_session, get_engine
from app.models import AppSetting
from app.services.upload_cleanup import pending_upload_bytes, process_pending_upload_cleanup
with db_session() as session:
    assert pending_upload_bytes(session) == len(b'pending source bytes')
process_pending_upload_cleanup()
with db_session() as session:
    assert pending_upload_bytes(session) == 0
    assert session.scalar(select(AppSetting).where(AppSetting.key.like('upload-cleanup:%'))) is None
assert not (get_upload_dir() / ('f' * 32 + '.txt')).exists()
get_engine().dispose()
'''
        result = subprocess.run([sys.executable, "-c", verify], cwd=backend, env=env,
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertFalse(restored_file.exists())
        self.assertTrue((actual / "uploads" / original["name"]).exists(), "Restored cleanup touched the original data root")

    def test_existing_outputs_are_preserved(self) -> None:
        self.archive.write_bytes(b"keep-existing-backup")
        with self.assertRaisesRegex(ValueError, "already exists"):
            create_backup(self.data, self.archive)
        self.assertEqual(self.archive.read_bytes(), b"keep-existing-backup")
        self.archive.unlink()
        create_backup(self.data, self.archive)
        self.restored.mkdir()
        sentinel = self.restored / "keep.txt"
        sentinel.write_text("keep")
        with self.assertRaisesRegex(ValueError, "already exists"):
            restore_backup(self.archive, self.restored)
        self.assertEqual(sentinel.read_text(), "keep")

    def test_modified_upload_is_rejected_without_partial_restore(self) -> None:
        create_backup(self.data, self.archive)
        damaged = self.root / "damaged.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(damaged, "w") as target:
            for name in source.namelist():
                target.writestr(name, b"changed" if name.startswith("uploads/") else source.read(name))
        with self.assertRaisesRegex(ValueError, "mismatch"):
            restore_backup(damaged, self.restored)
        self.assertFalse(self.restored.exists())

    def test_size_mismatch_is_rejected_before_reading_payloads(self) -> None:
        create_backup(self.data, self.archive)
        damaged = self.root / "oversized.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(damaged, "w", compression=zipfile.ZIP_DEFLATED) as target:
            for name in source.namelist():
                target.writestr(name, b"x" * (1024 * 1024) if name.startswith("uploads/") else source.read(name))
        opened = []
        original_open = zipfile.ZipFile.open

        def record_open(archive, name, *args, **kwargs):
            opened.append(name.filename if isinstance(name, zipfile.ZipInfo) else name)
            return original_open(archive, name, *args, **kwargs)

        with patch("data_backup.zipfile.ZipFile.open", record_open):
            with self.assertRaisesRegex(ValueError, "mismatch"):
                restore_backup(damaged, self.restored)
        self.assertEqual(opened, ["manifest.json"], "Invalid archives must be rejected before extracting any payload")
        self.assertFalse(self.restored.exists())

    def test_oversized_manifest_is_rejected_without_reading_it(self) -> None:
        create_backup(self.data, self.archive)
        with patch("data_backup.MAX_MANIFEST_BYTES", 64, create=True), patch("zipfile.ZipFile.open", side_effect=AssertionError("Oversized manifest must not be decompressed")):
            with self.assertRaisesRegex(ValueError, "manifest.*limit"):
                restore_backup(self.archive, self.restored)
        self.assertFalse(self.restored.exists())

    def test_manifest_budget_rejects_backup_without_leaving_output(self) -> None:
        with patch("data_backup.MAX_MANIFEST_BYTES", 64, create=True):
            with self.assertRaisesRegex(ValueError, "manifest.*limit"):
                create_backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())

    def test_archive_creation_requests_private_mode_and_restore_root_is_private(self) -> None:
        with patch("os.open", wraps=os.open) as opening:
            create_backup(self.data, self.archive)
        creations = [call for call in opening.call_args_list if Path(call.args[0]) == self.archive]
        self.assertTrue(creations, "Backup must request private permissions during exclusive creation")
        creation = creations[0]
        self.assertEqual(creation.args[2], 0o600)
        self.assertTrue(creation.args[1] & os.O_EXCL)
        created_directories = []
        original_mkdir = Path.mkdir

        def record_mkdir(path, *args, **kwargs):
            if not path.exists():
                created_directories.append((path, kwargs.get("mode", args[0] if args else 0o777)))
            return original_mkdir(path, *args, **kwargs)

        with patch("pathlib.Path.mkdir", autospec=True, side_effect=record_mkdir):
            restore_backup(self.archive, self.restored)
        self.assertIn(0o700, [mode for path, mode in created_directories if path.name == "data"])
        if os.name != "nt":
            self.assertEqual(self.archive.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.restored.stat().st_mode & 0o777, 0o700)

    def test_path_traversal_rejected_before_extracting(self) -> None:
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("../outside.txt", "bad")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            restore_backup(self.archive, self.restored)
        self.assertFalse((self.root / "outside.txt").exists())
        self.assertFalse(self.restored.exists())

    def test_database_commit_during_backup_rejects_archive(self) -> None:
        write = zipfile.ZipFile.write
        changed = False

        def write_while_database_changes(archive, filename, *args, **kwargs):
            nonlocal changed
            result = write(archive, filename, *args, **kwargs)
            if not changed:
                changed = True
                self.connection.execute("UPDATE exam_attempts SET score=40")
                self.connection.commit()
            return result

        with patch("data_backup.zipfile.ZipFile.write", write_while_database_changes):
            with self.assertRaisesRegex(ValueError, "Database changed"):
                create_backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())

    def test_missing_upload_rejects_incomplete_backup(self) -> None:
        self.upload.unlink()
        with self.assertRaisesRegex(ValueError, "missing upload"):
            create_backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())

    def test_custom_database_path_and_empty_upload_directory(self) -> None:
        custom_database = self.root / "custom.db"
        with closing(sqlite3.connect(custom_database)) as custom:
            self.connection.backup(custom)
            custom.execute("DELETE FROM materials")
            custom.execute("INSERT INTO subjects VALUES ('custom-only', '自定义数据库')")
            custom.commit()
        self.upload.unlink()
        create_backup(self.data, self.archive, custom_database)
        restore_backup(self.archive, self.restored)
        self.assertTrue((self.restored / "uploads").is_dir())
        with closing(sqlite3.connect(self.restored / "learnpilot.db")) as restored:
            self.assertEqual(restored.execute("SELECT name FROM subjects WHERE id='custom-only'").fetchone()[0], "自定义数据库")

    def test_real_application_can_reopen_reparse_and_keep_learning_history(self) -> None:
        actual = self.root / "actual"
        actual.mkdir()
        env = dict(os.environ, LEARNPILOT_DATA_DIR=str(actual), DATABASE_URL=f"sqlite:///{(actual / 'learnpilot.db').as_posix()}", LLM_PROVIDER="mock", WORKER_THREADS="0", PYTHONUTF8="1")
        backend = Path(__file__).resolve().parents[1] / "backend"
        seed = '''
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as c:
    subject = c.get('/api/subjects').json()[0]['id']
    material = c.post('/api/materials/paste', json={'subject_id':subject,'title':'backup fixture','text':'二叉树每个结点最多有两个子结点。二叉搜索树的左子树结点小于根结点，右子树结点大于根结点。队列遵循先进先出规则，栈遵循后进先出规则。'}).json()
    assert material['status'] == 'ready', material
    exam = c.post('/api/exams', json={'subject_id':subject,'material_ids':[material['id']],'specs':[{'type':'single','count':1,'points':5}]}).json()
    assert exam['status'] == 'ready', exam
    attempt = c.post('/api/exams/' + exam['id'] + '/attempts').json()['attempt']
    identifier = attempt['id']
    result = c.post('/api/attempts/' + identifier + '/submit')
    assert result.status_code == 200, result.text
    assert c.get('/api/reviews?status=all').json()['total'] == 1
    c.put('/api/settings', json={'provider':'mock','model':'backup-test-model'})
'''
        created = subprocess.run([sys.executable, "-c", seed], cwd=backend, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(created.returncode, 0, created.stderr + created.stdout)
        with closing(sqlite3.connect(actual / "learnpilot.db")) as connection:
            original_report = json.loads(connection.execute("SELECT extraction_report_json FROM materials").fetchone()[0])
            self.assertEqual(original_report["status"], "complete")
            self.assertGreater(original_report["linked_chunks"], 0)
        create_backup(actual, self.archive)
        restore_backup(self.archive, self.restored)
        with closing(sqlite3.connect(self.restored / "learnpilot.db")) as connection:
            restored_report = json.loads(connection.execute("SELECT extraction_report_json FROM materials").fetchone()[0])
            self.assertEqual(restored_report, original_report)
        env.update(LEARNPILOT_DATA_DIR=str(self.restored), DATABASE_URL=f"sqlite:///{(self.restored / 'learnpilot.db').as_posix()}")
        verify = '''
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as c:
    assert c.get('/api/settings').json()['model'] == 'backup-test-model'
    assert c.get('/api/reviews?status=all').json()['total'] == 1
    exams = c.get('/api/exams').json()
    assert len(exams) == 1
    materials = c.get('/api/materials').json()
    response = c.post('/api/materials/' + materials[0]['id'] + '/reparse')
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'ready', response.json()
'''
        checked = subprocess.run([sys.executable, "-c", verify], cwd=backend, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(checked.returncode, 0, checked.stderr + checked.stdout)


if __name__ == "__main__":
    unittest.main()
