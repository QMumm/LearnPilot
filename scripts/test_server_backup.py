from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from server_backup import backup_server, restore_server


class ServerBackupTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.data = self.root / "original"
        self.namespace = "a" * 32
        for namespace in ("local", self.namespace):
            directory = self.data if namespace == "local" else self.data / "users" / namespace
            (directory / "uploads").mkdir(parents=True)
            upload = directory / "uploads" / "source.txt"
            upload.write_text(namespace, encoding="utf-8")
            with closing(sqlite3.connect(directory / "learnpilot.db")) as connection:
                connection.executescript("CREATE TABLE subjects (id TEXT PRIMARY KEY); CREATE TABLE materials (id TEXT PRIMARY KEY, stored_path TEXT);")
                connection.execute("INSERT INTO subjects VALUES (?)", (namespace,))
                connection.execute("INSERT INTO materials VALUES (?, ?)", (namespace, str(upload)))
                connection.commit()
        with closing(sqlite3.connect(self.data / "accounts.db")) as connection:
            connection.executescript("CREATE TABLE users (id TEXT PRIMARY KEY, namespace TEXT); CREATE TABLE sessions (token_hash TEXT); CREATE TABLE login_limits (bucket TEXT);")
            connection.executemany("INSERT INTO users VALUES (?, ?)", [("admin", "local"), ("learner", self.namespace)])
            connection.execute("INSERT INTO sessions VALUES ('previous-browser-session')")
            connection.commit()
        self.archive = self.root / "server.zip"
        self.destination = self.root / "restored"

    def test_roundtrip_preserves_every_account_and_rebases_uploads_and_revokes_sessions(self):
        backup_server(self.data, self.archive)
        restore_server(self.archive, self.destination)
        for namespace in ("local", self.namespace):
            directory = self.destination if namespace == "local" else self.destination / "users" / namespace
            with closing(sqlite3.connect(directory / "learnpilot.db")) as connection:
                self.assertEqual(connection.execute("SELECT id FROM subjects").fetchone()[0], namespace)
                upload = Path(connection.execute("SELECT stored_path FROM materials").fetchone()[0])
                self.assertEqual(upload, directory / "uploads" / "source.txt")
                self.assertEqual(upload.read_text(), namespace)
        with closing(sqlite3.connect(self.destination / "accounts.db")) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM sessions").fetchone()[0], 0)
        with closing(sqlite3.connect(self.data / "accounts.db")) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM sessions").fetchone()[0], 1)

    def test_container_restore_paths_use_final_mount(self):
        backup_server(self.data, self.archive)
        final = self.root / "final-volume-mount"
        restore_server(self.archive, self.destination, material_root=final)
        with closing(sqlite3.connect(self.destination / "users" / self.namespace / "learnpilot.db")) as connection:
            self.assertEqual(Path(connection.execute("SELECT stored_path FROM materials").fetchone()[0]), final / "users" / self.namespace / "uploads" / "source.txt")

    def test_existing_destination_or_backup_is_never_overwritten(self):
        backup_server(self.data, self.archive)
        with self.assertRaisesRegex(ValueError, "already exists"):
            backup_server(self.data, self.archive)
        self.destination.mkdir()
        (self.destination / "keep.txt").write_text("keep")
        with self.assertRaisesRegex(ValueError, "already exists"):
            restore_server(self.archive, self.destination)
        self.assertEqual((self.destination / "keep.txt").read_text(), "keep")

    def test_tampering_and_unsafe_namespace_leave_no_partial_restore(self):
        backup_server(self.data, self.archive)
        damaged = self.root / "damaged.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(damaged, "w") as target:
            for name in source.namelist():
                target.writestr(name, b"changed" if name == "accounts.db" else source.read(name))
        with self.assertRaisesRegex(ValueError, "checksum"):
            restore_server(damaged, self.destination)
        self.assertFalse(self.destination.exists())
        unsafe = self.root / "unsafe.zip"
        with zipfile.ZipFile(unsafe, "w") as target:
            target.writestr("manifest.json", json.dumps({"format": "learnpilot-server-backup", "version": 1, "namespaces": ["../escape"]}))
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            restore_server(unsafe, self.destination)
        self.assertFalse(self.destination.exists())

    def test_registry_changes_during_backup_reject_incomplete_archive(self):
        original = zipfile.ZipFile.write
        changed = False

        def concurrent_write(archive, filename, *args, **kwargs):
            nonlocal changed
            result = original(archive, filename, *args, **kwargs)
            if not changed:
                changed = True
                with closing(sqlite3.connect(self.data / "accounts.db")) as connection:
                    connection.execute("DELETE FROM sessions")
                    connection.commit()
            return result

        with patch("server_backup.zipfile.ZipFile.write", concurrent_write):
            with self.assertRaisesRegex(ValueError, "Accounts changed"):
                backup_server(self.data, self.archive)
        self.assertFalse(self.archive.exists())

    def test_size_mismatch_is_rejected_before_reading_payloads(self):
        backup_server(self.data, self.archive)
        damaged = self.root / "oversized.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(damaged, "w", compression=zipfile.ZIP_DEFLATED) as target:
            for name in source.namelist():
                target.writestr(name, b"x" * (1024 * 1024) if name == "accounts.db" else source.read(name))
        opened = []
        original_open = zipfile.ZipFile.open

        def record_open(archive, name, *args, **kwargs):
            opened.append(name.filename if isinstance(name, zipfile.ZipInfo) else name)
            return original_open(archive, name, *args, **kwargs)

        with patch("server_backup.zipfile.ZipFile.open", record_open):
            with self.assertRaisesRegex(ValueError, "mismatch"):
                restore_server(damaged, self.destination)
        self.assertEqual(opened, ["manifest.json"], "Invalid archives must be rejected before extracting any payload")
        self.assertFalse(self.destination.exists())

    def test_oversized_manifest_is_rejected_without_reading_it(self):
        backup_server(self.data, self.archive)
        with patch("data_backup.MAX_MANIFEST_BYTES", 64, create=True), patch("zipfile.ZipFile.open", side_effect=AssertionError("Oversized manifest must not be decompressed")):
            with self.assertRaisesRegex(ValueError, "manifest.*limit"):
                restore_server(self.archive, self.destination)
        self.assertFalse(self.destination.exists())

    def test_manifest_budget_rejects_backup_without_leaving_output(self):
        # Each real tenant manifest fits in 512 bytes; the two-account server
        # manifest exceeds it, so this exercises the outer archive's check.
        with patch("data_backup.MAX_MANIFEST_BYTES", 512, create=True):
            with self.assertRaisesRegex(ValueError, "manifest.*limit"):
                backup_server(self.data, self.archive)
        self.assertFalse(self.archive.exists())

    def test_archive_creation_requests_private_mode_and_restore_root_is_private(self):
        with patch("os.open", wraps=os.open) as opening:
            backup_server(self.data, self.archive)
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
            restore_server(self.archive, self.destination)
        self.assertTrue(all(mode == 0o700 for path, mode in created_directories if path.name in {"data", "users"}))
        if os.name != "nt":
            self.assertEqual(self.archive.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.destination.stat().st_mode & 0o777, 0o700)
            self.assertEqual((self.destination / "users").stat().st_mode & 0o777, 0o700)
            self.assertEqual((self.destination / "users" / self.namespace).stat().st_mode & 0o777, 0o700)

    def test_real_multi_account_installation_reopens_after_restore(self):
        actual = self.root / "actual"
        actual.mkdir()
        backend = Path(__file__).resolve().parents[1] / "backend"
        env = dict(os.environ, LEARNPILOT_DATA_DIR=str(actual), DATABASE_URL=f"sqlite:///{(actual / 'learnpilot.db').as_posix()}",
                   AUTH_ENABLED="true", PUBLIC_ORIGIN="https://testserver", AUTH_COOKIE_SECURE="true",
                   AUTH_ADMIN_PASSWORD="server-backup-test-password", APP_ENV="development", LLM_PROVIDER="mock", WORKER_THREADS="0", PYTHONUTF8="1")
        seed = '''
from fastapi.testclient import TestClient
from app.main import app
password = 'server-backup-test-password'
with TestClient(app, base_url='https://testserver', headers={'Origin':'https://testserver'}) as c:
    assert c.post('/api/auth/login', json={'username':'admin','password':password}).status_code == 200
    subject = c.get('/api/subjects').json()[0]['id']
    assert c.post('/api/materials/paste', json={'subject_id':subject,'title':'admin-private','text':'管理员资料独立保留，恢复后仍然不能由普通账号读取。'}).status_code == 201
    assert c.post('/api/auth/users', json={'username':'learner','password':password}).status_code == 201
    c.post('/api/auth/logout')
    assert c.post('/api/auth/login', json={'username':'learner','password':password}).status_code == 200
    subject = c.get('/api/subjects').json()[0]['id']
    assert c.post('/api/materials/paste', json={'subject_id':subject,'title':'learner-private','text':'普通账号学习资料也要完整备份，恢复后能够继续重新解析。'}).status_code == 201
    material = c.get('/api/materials').json()[0]
    goal = '/api/subjects/' + subject + '/study-plan'
    anchor = c.get(goal + '/chapters').json()[0]['chunk_id']
    plan = c.put(goal, json={'expected_revision':0, 'daily_minutes':15, 'exam_date':'2099-01-01',
                            'time_zone':'Asia/Shanghai', 'chapter_ids':[anchor]}).json()
    done = c.patch(goal + '/chapters/' + anchor, json={'today':plan['today'], 'expected_revision':1, 'action':'complete'})
    assert done.json()['chapters'][0]['status'] == 'done'
    exam = c.post('/api/exams', json={'subject_id':subject, 'material_ids':[material['id']], 'request_id':'restore-test-exam-1',
                                      'specs':[{'type':'short','count':1,'points':5}]}).json()
    detail = c.post('/api/exams/' + exam['id'] + '/attempts').json()
    path = '/api/attempts/' + detail['attempt']['id']
    qid = detail['questions'][0]['id']
    assert c.post(path + '/submit').json()['status'] == 'graded'
    assert c.put(path + '/questions/' + qid + '/issue', json={'category':'grading','note':'待复核'}).status_code == 200
    assert c.post(path + '/answers/' + qid + '/grade', json={'score':5,'feedback':'复核通过'}).json()['score'] == 5
'''
        result = subprocess.run([sys.executable, "-c", seed], cwd=backend, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        backup_server(actual, self.archive)
        restore_server(self.archive, self.destination)
        env.update(LEARNPILOT_DATA_DIR=str(self.destination), DATABASE_URL=f"sqlite:///{(self.destination / 'learnpilot.db').as_posix()}")
        verify = '''
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app, base_url='https://testserver', headers={'Origin':'https://testserver'}) as c:
    for username in ('admin','learner'):
        assert c.post('/api/auth/login',json={'username':username,'password':'server-backup-test-password'}).status_code == 200
        materials = c.get('/api/materials').json()
        assert len(materials) == 1 and materials[0]['title'] == username + '-private', materials
        exams = c.get('/api/exams').json()
        assert len(exams) == int(username == 'learner')
        overview = '/api/stats/overview?subject_id=' + materials[0]['subject_id']
        plan = c.get(overview).json()['study_plan']
        if username == 'learner':
            assert plan['revision'] == 2 and plan['chapters'][0]['status'] == 'done'
            replay = c.post('/api/exams', json={'subject_id':materials[0]['subject_id'], 'material_ids':[materials[0]['id']],
                            'request_id':'restore-test-exam-1', 'specs':[{'type':'short','count':1,'points':5}]})
            assert replay.json()['id'] == exams[0]['id'] and len(c.get('/api/exams').json()) == 1
        else:
            assert plan is None
        if exams:
            detail = c.get('/api/exams/' + exams[0]['id']).json()
            path = '/api/attempts/' + detail['attempts'][0]['id']
            report = c.get(path + '/report').json()
            item = report['questions'][0]
            assert item['issue']['note'] == '待复核' and report['attempt']['score'] == 5
            question = path + '/questions/' + item['question']['id']
            assert c.get(question + '/revisions').json()[0]['reason'] == '复核通过'
            assert c.get(question + '/sources').json()['chunks'][0]['quote']
        result = c.post('/api/materials/' + materials[0]['id'] + '/reparse')
        assert result.status_code == 200 and result.json()['status'] == 'ready', result.text
        if exams:
            outdated = c.get(question + '/sources').json()
            assert not outdated['chunks'] and outdated['missing'] == 1
            assert c.get(question + '/revisions').json()[0]['score'] == 5
            assert c.get(overview).json()['study_plan']['chapters'] == []
        assert c.post('/api/auth/logout').status_code == 204
'''
        result = subprocess.run([sys.executable, "-c", verify], cwd=backend, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
