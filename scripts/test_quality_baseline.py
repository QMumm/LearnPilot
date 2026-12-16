"""Run with backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p test_quality_baseline.py."""

from __future__ import annotations

from contextlib import closing
import json
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from quality_baseline import _fenced, _redact, load_cases

ROOT = Path(__file__).resolve().parents[1]


class QualityBaselineTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="learnpilot-quality-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixtures = self.root / "fixtures.json"
        self.output = self.root / "report.json"
        self.cases = json.loads((ROOT / "scripts/fixtures/generation_quality.json").read_text(encoding="utf-8"))

    def run_baseline(self, cases: list, *extra: str) -> subprocess.CompletedProcess:
        self.fixtures.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, PYTHONUTF8="1", LLM_PROVIDER="deepseek",
                   DEEPSEEK_API_KEY="quality-baseline-test-secret", DEEPSEEK_BASE_URL="http://127.0.0.1:9",
                   MAX_QUESTIONS_PER_EXAM="30")
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/quality_baseline.py"),
             "--fixtures", str(self.fixtures), "--output", str(self.output), *extra],
            cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
        )

    def run_captured_baseline(self, *extra: str) -> tuple[subprocess.CompletedProcess, list[dict]]:
        self.fixtures.write_text(json.dumps([self.cases[0]], ensure_ascii=False), encoding="utf-8")
        source_dir = self.root / "source-data"
        source_dir.mkdir(exist_ok=True)
        source_database = source_dir / "source.db"
        with closing(sqlite3.connect(source_database)) as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value_json TEXT)")
            connection.execute("INSERT OR REPLACE INTO app_settings VALUES (?, ?)",
                               ("llm", json.dumps({"temperature": 1.6})))
            connection.commit()
        fingerprint = hashlib.sha256(source_database.read_bytes()).hexdigest()
        capture_path = self.root / "requests.json"
        wrapper = """
import json, os, runpy, sys
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root / 'backend'))
from app.config import Settings
Settings.model_config['env_file'] = None
from app.services.llm.mock import MockProvider
from app.db import get_engine
requests = []
complete = MockProvider.complete
def capture(self, request):
    requests.append({'purpose': request.purpose, 'temperature': request.temperature,
                     'database': str(get_engine().url.database)})
    return complete(self, request)
MockProvider.complete = capture
sys.argv = [str(root / 'scripts/quality_baseline.py'), *sys.argv[1:]]
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
finally:
    Path(os.environ['QUALITY_CAPTURE_PATH']).write_text(json.dumps(requests), encoding='utf-8')
"""
        env = dict(os.environ, PYTHONUTF8="1", LEARNPILOT_DATA_DIR=str(source_dir),
                   DATABASE_URL=f"sqlite:///{source_database.as_posix()}",
                   DEEPSEEK_API_KEY="quality-capture-test-secret", LLM_PROVIDER="mock",
                   QUALITY_CAPTURE_PATH=str(capture_path), MAX_QUESTIONS_PER_EXAM="30")
        result = subprocess.run(
            [sys.executable, "-c", wrapper, "--fixtures", str(self.fixtures),
             "--output", str(self.output), *extra],
            cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(hashlib.sha256(source_database.read_bytes()).hexdigest(), fingerprint,
                         "the baseline must not change existing application settings")
        requests = json.loads(capture_path.read_text(encoding="utf-8"))
        self.assertTrue(all(Path(request["database"]) != source_database for request in requests))
        return result, requests

    def run_controlled_review_baseline(self, *, fail: bool = False, scenario: str = "clean") -> subprocess.CompletedProcess:
        """Use the actual service/logger with an in-process provider; no HTTP."""
        case = {**self.cases[0], "specs": [{"type": "single", "count": 1, "points": 5}]}
        if scenario.startswith("rubric_"):
            case["specs"][0]["type"] = "short"
        if scenario == "quota":
            case["specs"][0]["count"] = 2
        if scenario == "mixed_rejections":
            case["specs"][0]["count"] = 2
        if scenario == "real_rejection":
            replay = json.loads((ROOT / "scripts/fixtures/generation_rejection_original.json").read_text(encoding="utf-8"))
            case = replay["case"]
        cases = [case] if fail or scenario != "clean" else [case, {**case, "id": "second_paper"}, self.cases[-1]]
        self.fixtures.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
        wrapper = """
import json, os, runpy, sys
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root / 'backend'))
from app.config import Settings
Settings.model_config['env_file'] = None
from app.services.llm import service
from app.services.llm.base import LLMError, LLMResult
from app.services import exam_gen
original_review = exam_gen.review_exam_quality
original_service_factory = exam_gen.llm_service
original_generate_batch = exam_gen._generate_batch
active_render_values = {}
original_generate = service.LLMService.generate

def track_render_values(self, **kwargs):
    active_render_values.clear()
    active_render_values.update(kwargs)
    return original_generate(self, **kwargs)

service.LLMService.generate = track_render_values

class ControlledProvider:
    name = 'controlled-local'
    model = 'review-trace-test'

    def __init__(self):
        self.review_attempts = 0
        self.generation_calls = 0
        self.rubric_attempts = 0

    def complete(self, request):
        if request.purpose == 'review_exam':
            self.review_attempts += 1
            if os.environ['QUALITY_REVIEW_FAIL'] == '1':
                raise LLMError('controlled review transport failure ' + os.environ['DEEPSEEK_API_KEY'])
            # A missing coverage list must be repaired by the real schema path.
            issues = []
            if os.environ['QUALITY_REVIEW_SCENARIO'] in {'reject', 'rubric_whole_reject'} or (os.environ['QUALITY_REVIEW_SCENARIO'] == 'repair' and self.generation_calls == 1):
                issues = [{'question_index': 0, 'kind': 'ambiguous_question',
                           'reason': '需明确题干指代 ' + os.environ['DEEPSEEK_API_KEY']}]
            payload = {'checked_question_indices': [] if self.review_attempts % 2 else [0], 'issues': issues}
        elif request.purpose == 'review_rubric_scope':
            self.rubric_attempts += 1
            if os.environ['QUALITY_REVIEW_SCENARIO'] == 'rubric_error':
                raise LLMError('controlled rubric transport failure ' + os.environ['DEEPSEEK_API_KEY'])
            criteria = json.loads(active_render_values['criteria'])
            stems = {question['question_index']: question['stem'] for question in json.loads(active_render_values['questions'])}
            decisions = []
            for index, criterion in enumerate(criteria):
                extra = index == 0 and (os.environ['QUALITY_REVIEW_SCENARIO'] == 'rubric_reject' or
                        (os.environ['QUALITY_REVIEW_SCENARIO'] == 'rubric_repair' and self.generation_calls == 1))
                decisions.append({'criterion_id': criterion['criterion_id'], 'scope': 'extra' if extra else 'required',
                                  'stem_quote': '' if extra else stems[criterion['question_index']],
                                  'extra_quotes': [criterion['text']] if extra else [],
                                  'reason': '受控评分范围证据 ' + os.environ['DEEPSEEK_API_KEY']})
            # Exercise actual schema repair independently of whole-paper review.
            payload = {'decisions': [] if self.rubric_attempts % 2 else decisions}
        else:
            self.generation_calls += 1
            if os.environ['QUALITY_REVIEW_SCENARIO'] == 'generation_error':
                raise LLMError('controlled generation transport failure ' + os.environ['DEEPSEEK_API_KEY'])
            context = request.mock_context
            payload = {'questions': [{
                'type': 'single', 'stem': '根据原文，线性表的元素之间是什么关系？' + ('（修订）' if self.generation_calls > 1 else ''),
                'options': [{'key': key, 'text': text} for key, text in zip('ABCD', ['一对一', '一对多', '多对一', '多对多'])],
                'answer': {'value': 'A'}, 'explanation': '线性表的元素之间为一对一关系。',
                'kp_names': context['kp_names'][:1], 'source_indices': [0],
                'source_quote': context['chunks'][0]['text'][:30],
            }]}
            if os.environ['QUALITY_REVIEW_SCENARIO'] == 'invalid_quote':
                payload['questions'][0]['source_quote'] = '不存在的引用 ' + os.environ['DEEPSEEK_API_KEY']
            if os.environ['QUALITY_REVIEW_SCENARIO'] == 'quota':
                payload['questions'][0]['explanation'] += os.environ['DEEPSEEK_API_KEY']
            if os.environ['QUALITY_REVIEW_SCENARIO'].startswith('rubric_'):
                payload['questions'][0].update(
                    type='short', stem='简述线性表的顺序存储与链式存储的实现方式。', options=[],
                    answer={'model_answer': '顺序存储使用连续内存，链式存储通过指针连接节点。',
                            'key_points': ['连续内存', '指针连接节点']},
                    rubric=[{'point': '连续内存与指针连接节点', 'weight': 1}],
                )
                if os.environ['QUALITY_REVIEW_SCENARIO'] == 'rubric_many':
                    payload['questions'][0]['rubric'] = [
                        {'point': '受控得分要求' + str(index), 'weight': 1} for index in range(18)
                    ]
            if os.environ['QUALITY_REVIEW_SCENARIO'] == 'real_rejection':
                replay = json.loads((root / 'scripts/fixtures/generation_rejection_original.json').read_text(encoding='utf-8'))
                payload = replay['generated_exam']
            if os.environ['QUALITY_REVIEW_SCENARIO'] == 'mixed_rejections':
                question = payload['questions'][0]
                payload['questions'] = [dict(question, answer={'value': 'PRIVATE-ANSWER'}),
                                        dict(question, source_quote='PRIVATE-SOURCE'), question, dict(question)]
            if os.environ['QUALITY_REVIEW_SCENARIO'] == 'over_quota':
                question = payload['questions'][0]
                payload['questions'].append(dict(question, stem='短题干'))
        return LLMResult(text=json.dumps(payload, ensure_ascii=False), provider=self.name, model=self.model)

provider = ControlledProvider()
service.build_provider = lambda runtime: provider
sys.argv = [str(root / 'scripts/quality_baseline.py'), *sys.argv[1:]]
try:
    runpy.run_path(sys.argv[0], run_name='__main__')
finally:
    assert exam_gen.review_exam_quality is original_review, 'baseline capture must restore the production function'
    assert exam_gen.llm_service is original_service_factory, 'baseline capture must restore the service factory'
    assert exam_gen._generate_batch is original_generate_batch, 'baseline capture must restore the batch function'
"""
        env = dict(os.environ, PYTHONUTF8="1", LLM_PROVIDER="deepseek",
                   DEEPSEEK_API_KEY="controlled-review-test-secret", DEEPSEEK_BASE_URL="http://127.0.0.1:9",
                   QUALITY_REVIEW_FAIL="1" if fail else "0", QUALITY_REVIEW_SCENARIO=scenario, MAX_QUESTIONS_PER_EXAM="30")
        return subprocess.run(
            [sys.executable, "-c", wrapper, "--provider", "deepseek", "--fixtures", str(self.fixtures),
             "--output", str(self.output)],
            cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
        )

    def test_review_attempts_include_schema_repair_and_are_isolated_per_paper(self) -> None:
        result = self.run_controlled_review_baseline()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(report["semantic_status"], "pending")
        for case_result in report["results"][:2]:
            self.assertEqual(case_result["quality_review"], {
                "enabled": True, "status": "completed", "attempts": 2,
                "valid_responses": 1, "failed_attempts": 1, "models": ["review-trace-test"],
            })
        self.assertEqual(report["results"][2]["quality_review"], {
            "enabled": True, "status": "not_reached", "attempts": 0,
            "valid_responses": 0, "failed_attempts": 0, "models": [],
        })
        self.assertEqual(report["results"][2]["generation_batches"], [])

    def test_review_transport_failure_is_recorded_without_semantic_pass(self) -> None:
        result = self.run_controlled_review_baseline(fail=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(report["semantic_status"], "pending")
        case_result = report["results"][0]
        self.assertEqual(case_result["status"], "failed")
        self.assertEqual(case_result["questions"], [])
        self.assertEqual(case_result["quality_review"], {
            "enabled": True, "status": "failed", "attempts": 1,
            "valid_responses": 0, "failed_attempts": 1, "models": ["review-trace-test"],
        })
        review_round = case_result["review_rounds"][0]
        self.assertEqual(review_round["round"], 1)
        self.assertEqual(review_round["status"], "error")
        self.assertIsNone(review_round["issues"])
        self.assertEqual(review_round["error"]["type"], "LLMError")
        self.assertIn("[redacted]", review_round["error"]["message"])
        self.assertTrue(review_round["questions"])
        self.assertNotIn("controlled-review-test-secret", self.output.read_text(encoding="utf-8") + self.output.with_suffix(".review.md").read_text(encoding="utf-8"))

    def test_review_rounds_preserve_rejected_and_repaired_papers_without_semantic_acceptance(self) -> None:
        result = self.run_controlled_review_baseline(scenario="repair")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(report["semantic_status"], "pending")
        case_result = report["results"][0]
        rounds = case_result["review_rounds"]
        self.assertEqual([entry["round"] for entry in rounds], [1, 2])
        self.assertEqual([entry["status"] for entry in rounds], ["issues_reported", "no_issues"])
        self.assertEqual(rounds[0]["issues"][0]["kind"], "ambiguous_question")
        self.assertIn("[redacted]", rounds[0]["issues"][0]["reason"])
        self.assertEqual(rounds[1]["issues"], [])
        self.assertEqual(rounds[0]["questions"][0]["source_indices"], [0])
        self.assertTrue(rounds[0]["questions"][0]["source_chunk_ids"])
        self.assertIn(rounds[0]["questions"][0]["source_quote"], rounds[0]["context"])
        self.assertNotIn("（修订）", rounds[0]["questions"][0]["stem"])
        self.assertIn("（修订）", rounds[1]["questions"][0]["stem"])
        self.assertEqual(case_result["questions"][0]["stem"], rounds[1]["questions"][0]["stem"])
        self.assertEqual(case_result["quality_review"]["attempts"], 4)
        self.assertEqual([batch["batch_index"] for batch in case_result["generation_batches"]], [1, 2])
        self.assertEqual(case_result["generation_batches"][0]["result"]["questions"][0]["stem"], rounds[0]["questions"][0]["stem"])
        self.assertEqual(case_result["generation_batches"][1]["result"]["questions"][0]["stem"], rounds[1]["questions"][0]["stem"])
        review_text = self.output.with_suffix(".review.md").read_text(encoding="utf-8")
        self.assertIn("第 1 轮整卷复核", review_text)
        self.assertIn("第 2 轮整卷复核", review_text)
        self.assertNotIn("controlled-review-test-secret", self.output.read_text(encoding="utf-8") + review_text)

    def test_final_review_rejection_retains_both_unpublished_papers(self) -> None:
        result = self.run_controlled_review_baseline(scenario="reject")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(report["semantic_status"], "pending")
        case_result = report["results"][0]
        self.assertEqual(case_result["questions"], [])
        self.assertEqual(case_result["status"], "failed")
        self.assertEqual([entry["status"] for entry in case_result["review_rounds"]], ["issues_reported", "issues_reported"])
        self.assertTrue(all(entry["questions"] and entry["issues"] for entry in case_result["review_rounds"]))

    def test_rubric_evidence_is_separate_from_whole_review_and_schema_attempts(self) -> None:
        result = self.run_controlled_review_baseline(scenario="rubric_clean")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        self.assertEqual(report["semantic_status"], "pending")
        self.assertEqual(case_result["quality_review"]["attempts"], 2)
        self.assertEqual(case_result["rubric_review"], {
            "enabled": True, "status": "completed", "attempts": 2,
            "valid_responses": 1, "failed_attempts": 1, "models": ["review-trace-test"],
        })
        self.assertEqual(len(case_result["review_rounds"]), 1)
        batch = case_result["rubric_batches"][0]
        self.assertEqual((batch["batch_index"], batch["purpose"], batch["status"]),
                         (1, "review_rubric_scope", "returned"))
        self.assertEqual(set(batch["input"]), {"questions", "criteria"})
        criteria = json.loads(batch["input"]["criteria"])
        self.assertTrue(criteria and all("text" in criterion for criterion in criteria))
        self.assertEqual({decision["criterion_id"] for decision in batch["result"]["decisions"]},
                         {criterion["criterion_id"] for criterion in criteria})
        self.assertTrue(all(decision["scope"] == "required" for decision in batch["result"]["decisions"]))
        self.assertTrue(all("[redacted]" in decision["reason"] for decision in batch["result"]["decisions"]))
        review = self.output.with_suffix(".review.md").read_text(encoding="utf-8")
        self.assertIn("第 1 批评分范围证据复核", review)
        self.assertNotIn("controlled-review-test-secret", self.output.read_text(encoding="utf-8") + review)
        self.assertNotIn("127.0.0.1:9", self.output.read_text(encoding="utf-8") + review)

    def test_rubric_repair_and_final_rejection_keep_both_evidence_batches(self) -> None:
        for scenario in ("rubric_repair", "rubric_reject"):
            with self.subTest(scenario=scenario):
                if self.output.exists():
                    self.output.unlink()
                    self.output.with_suffix(".review.md").unlink()
                result = self.run_controlled_review_baseline(scenario=scenario)
                self.assertEqual(result.returncode, 0 if scenario == "rubric_repair" else 1, result.stdout + result.stderr)
                report = json.loads(self.output.read_text(encoding="utf-8"))
                case_result = report["results"][0]
                self.assertEqual(report["semantic_status"], "pending")
                self.assertEqual([batch["batch_index"] for batch in case_result["rubric_batches"]], [1, 2])
                self.assertEqual(len(case_result["review_rounds"]), 2)
                self.assertTrue(all(review["status"] == "no_issues" for review in case_result["review_rounds"]))
                self.assertEqual(case_result["rubric_batches"][0]["result"]["decisions"][0]["scope"], "extra")
                self.assertEqual(case_result["rubric_batches"][1]["result"]["decisions"][0]["scope"],
                                 "required" if scenario == "rubric_repair" else "extra")
                self.assertEqual(case_result["rubric_review"]["attempts"], 4)
                self.assertEqual(case_result["quality_review"]["status"], "completed")
                self.assertEqual(case_result["rubric_review"]["status"], "completed")
                self.assertEqual(case_result["status"], "ready" if scenario == "rubric_repair" else "failed")
                self.assertEqual(bool(case_result["questions"]), scenario == "rubric_repair")

    def test_rubric_failure_records_redacted_error_and_keeps_prior_review(self) -> None:
        result = self.run_controlled_review_baseline(scenario="rubric_error")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        self.assertEqual(case_result["status"], "failed")
        self.assertEqual(case_result["questions"], [])
        self.assertEqual(case_result["review_rounds"][0]["status"], "no_issues")
        self.assertEqual(case_result["quality_review"]["status"], "completed")
        self.assertEqual(case_result["rubric_review"]["status"], "failed")
        self.assertEqual(case_result["rubric_review"]["attempts"], 1)
        self.assertEqual(case_result["rubric_review"]["valid_responses"], 0)
        batch = case_result["rubric_batches"][0]
        self.assertEqual(batch["status"], "error")
        self.assertIsNone(batch["result"])
        self.assertIn("[redacted]", batch["error"]["message"])
        self.assertTrue(batch["input"]["criteria"])
        self.assertNotIn("controlled-review-test-secret", self.output.read_text(encoding="utf-8") + self.output.with_suffix(".review.md").read_text(encoding="utf-8"))

    def test_rubric_batches_preserve_every_criterion_without_mixing_stages(self) -> None:
        result = self.run_controlled_review_baseline(scenario="rubric_many")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        self.assertEqual(len(case_result["review_rounds"]), 1)
        self.assertEqual(len(case_result["generation_batches"]), 1)
        self.assertEqual([batch["batch_index"] for batch in case_result["rubric_batches"]], [1, 2])
        criteria = [criterion for batch in case_result["rubric_batches"] for criterion in json.loads(batch["input"]["criteria"])]
        self.assertEqual(len(criteria), 20)
        self.assertEqual(len({criterion["criterion_id"] for criterion in criteria}), 20)
        for batch in case_result["rubric_batches"]:
            self.assertLessEqual(len(json.loads(batch["input"]["criteria"])), 16)
            self.assertEqual(batch["status"], "returned")
        self.assertEqual(case_result["rubric_review"]["attempts"], 4)
        self.assertEqual(case_result["quality_review"]["attempts"], 2)
        self.assertEqual(report["semantic_status"], "pending")

    def test_whole_paper_issues_skip_rubric_stage_for_subjective_questions(self) -> None:
        result = self.run_controlled_review_baseline(scenario="rubric_whole_reject")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        self.assertEqual(case_result["status"], "failed")
        self.assertEqual(len(case_result["review_rounds"]), 2)
        self.assertEqual(case_result["rubric_batches"], [])
        self.assertEqual(case_result["rubric_review"]["status"], "not_reached")
        self.assertEqual(case_result["rubric_review"]["attempts"], 0)

    def test_quota_failure_retains_raw_generation_before_review(self) -> None:
        result = self.run_controlled_review_baseline(scenario="quota")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        self.assertEqual(case_result["status"], "failed")
        self.assertEqual(case_result["questions"], [])
        self.assertEqual(case_result["review_rounds"], [])
        batch = case_result["generation_batches"][0]
        self.assertEqual((batch["batch_index"], batch["purpose"], batch["question_type"], batch["status"]),
                         (1, "generate_exam:single", "single", "returned"))
        self.assertEqual(len(batch["result"]["questions"]), 1)
        self.assertIsNone(batch["error"])
        self.assertIn("[redacted]", batch["result"]["questions"][0]["explanation"])
        self.assertEqual(batch["normalization"]["status"], "quota_failed")
        self.assertEqual((batch["normalization"]["requested_count"], batch["normalization"]["generated_count"],
                          batch["normalization"]["checked_count"], batch["normalization"]["accepted_count"]),
                         (2, 1, 1, 1))
        self.assertEqual(batch["normalization"]["rejection_counts"], {})
        self.assertEqual(report["semantic_status"], "pending")
        review = self.output.with_suffix(".review.md").read_text(encoding="utf-8")
        self.assertIn("第 1 批模型命题结果", review)
        self.assertNotIn("controlled-review-test-secret", self.output.read_text(encoding="utf-8") + review)

    def test_invalid_quote_retains_rejected_model_question(self) -> None:
        result = self.run_controlled_review_baseline(scenario="invalid_quote")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        self.assertEqual(case_result["questions"], [])
        self.assertEqual(case_result["review_rounds"], [])
        batch = case_result["generation_batches"][0]
        self.assertEqual(batch["status"], "returned")
        raw_question = batch["result"]["questions"][0]
        self.assertEqual(raw_question["source_indices"], [0])
        self.assertEqual(raw_question["source_quote"], "不存在的引用 [redacted]")
        self.assertEqual(raw_question["answer"], {"value": "A"})
        self.assertEqual(batch["normalization"]["status"], "quota_failed")
        self.assertEqual(batch["normalization"]["rejection_counts"], {"source_quote_mismatch": 1})
        self.assertEqual(batch["normalization"]["rejected_count"], 1)
        rejection = batch["normalization"]["rejections"][0]
        self.assertEqual((rejection["question_index"], rejection["code"]), (0, "source_quote_mismatch"))
        self.assertNotIn("不存在的引用", json.dumps(batch["normalization"], ensure_ascii=False))
        self.assertNotIn("answer", json.dumps(batch["normalization"], ensure_ascii=False))
        self.assertNotIn("controlled-review-test-secret", self.output.read_text(encoding="utf-8") + self.output.with_suffix(".review.md").read_text(encoding="utf-8"))

    def test_generation_transport_failure_retains_redacted_error(self) -> None:
        result = self.run_controlled_review_baseline(scenario="generation_error")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        self.assertEqual(case_result["review_rounds"], [])
        batch = case_result["generation_batches"][0]
        self.assertEqual(batch["status"], "error")
        self.assertIsNone(batch["result"])
        self.assertEqual(batch["error"]["type"], "LLMError")
        self.assertEqual(batch["normalization"]["status"], "not_reached")
        self.assertIsNone(batch["normalization"]["generated_count"])
        self.assertIn("[redacted]", batch["error"]["message"])
        self.assertEqual(report["semantic_status"], "pending")
        self.assertNotIn("controlled-review-test-secret", self.output.read_text(encoding="utf-8") + self.output.with_suffix(".review.md").read_text(encoding="utf-8"))

    def test_structural_counts_preserve_each_rejection_and_duplicate_without_private_text(self) -> None:
        result = self.run_controlled_review_baseline(scenario="mixed_rejections")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        batch = case_result["generation_batches"][0]
        diagnostics = batch["normalization"]
        self.assertEqual((diagnostics["generated_count"], diagnostics["checked_count"], diagnostics["accepted_count"],
                          diagnostics["rejected_count"], diagnostics["unchecked_count"]), (4, 4, 1, 3, 0))
        self.assertEqual(diagnostics["rejection_counts"], {
            "single_answer_invalid": 1, "source_quote_mismatch": 1, "duplicate_question": 1,
        })
        self.assertEqual([item["question_index"] for item in diagnostics["rejections"]], [0, 1, 3])
        self.assertNotIn("PRIVATE", json.dumps(diagnostics, ensure_ascii=False))
        self.assertEqual(batch["result"]["questions"][0]["answer"]["value"], "PRIVATE-ANSWER")
        self.assertEqual(case_result["questions"], [])
        self.assertEqual(case_result["review_rounds"], [])
        self.assertEqual(report["semantic_status"], "pending")

    def test_unchecked_excess_model_questions_are_retained_without_claiming_validation(self) -> None:
        result = self.run_controlled_review_baseline(scenario="over_quota")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        batch = report["results"][0]["generation_batches"][0]
        diagnostics = batch["normalization"]
        self.assertEqual(diagnostics["status"], "complete")
        self.assertEqual((diagnostics["generated_count"], diagnostics["checked_count"], diagnostics["accepted_count"],
                          diagnostics["rejected_count"], diagnostics["unchecked_count"]), (2, 1, 1, 0, 1))
        self.assertEqual(diagnostics["rejections"], [])
        self.assertEqual(batch["result"]["questions"][1]["stem"], "短题干")
        self.assertEqual(report["semantic_status"], "pending")

    def test_original_failed_model_batch_is_replayed_locally_with_exact_rejection(self) -> None:
        fixture = json.loads((ROOT / "scripts/fixtures/generation_rejection_original.json").read_text(encoding="utf-8"))
        result = self.run_controlled_review_baseline(scenario="real_rejection")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        case_result = report["results"][0]
        batch = case_result["generation_batches"][0]
        self.assertEqual(batch["result"], fixture["generated_exam"])
        self.assertEqual(batch["normalization"]["rejection_counts"], {fixture["expected_rejection"]: 1})
        self.assertEqual((batch["normalization"]["accepted_count"], batch["normalization"]["checked_count"]), (0, 1))
        self.assertNotIn(fixture["generated_exam"]["questions"][0]["source_quote"], fixture["case"]["text"])
        self.assertEqual(case_result["questions"], [])
        self.assertEqual(case_result["review_rounds"], [])
        self.assertEqual(report["semantic_status"], "pending")

    def test_default_temperature_report_matches_actual_generation(self) -> None:
        result, requests = self.run_captured_baseline()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(requests, "the baseline must actually call the provider")
        self.assertTrue(all(request["purpose"].startswith("generate_exam") for request in requests))
        self.assertTrue(all(request["temperature"] == 0.3 for request in requests))
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(report["configuration"]["generation_temperature"], requests[0]["temperature"])

    def test_cli_temperature_changes_actual_requests_without_changing_source_settings(self) -> None:
        for temperature in (0.0, 0.8):
            with self.subTest(temperature=temperature):
                result, requests = self.run_captured_baseline("--temperature", str(temperature), "--overwrite")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(requests)
                self.assertTrue(all(request["temperature"] == temperature for request in requests))
                report = json.loads(self.output.read_text(encoding="utf-8"))
                self.assertEqual(report["configuration"]["generation_temperature"], temperature)

    def test_invalid_temperature_is_rejected_before_initializing_database(self) -> None:
        for value in ("nan", "inf", "-inf", "-0.1", "2.1", "not-a-number"):
            with self.subTest(temperature=value):
                result = self.run_baseline(self.cases, f"--temperature={value}")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("temperature", result.stderr)
                self.assertNotIn("Running upgrade", result.stderr)
                self.assertFalse(self.output.exists())

    def test_empty_fixtures_cannot_pass_without_exercising_generation(self) -> None:
        result = self.run_baseline([])
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("non-empty", result.stderr)
        self.assertFalse(self.output.exists())

    def test_invalid_case_fields_are_rejected_before_running_any_case(self) -> None:
        invalid = [
            {"id": ""}, {"expected": []}, {"text": ""}, {"kp_names": []},
            {"kp_names": ["栈", " 栈 "]}, {"specs": []},
            {"specs": [{"type": [], "count": 1}]},
            {"specs": [{"type": "single", "count": True}]},
            {"specs": [{"type": "single", "count": 0}]},
            {"specs": [{"type": "single", "count": 1, "points": float("nan")}]},
            {"specs": [{"type": "single", "count": 1, "points": 10**1000}]},
            {"specs": [{"type": "single", "count": 1, "difficulty": 6}]},
        ]
        for overrides in invalid:
            with self.subTest(overrides=overrides):
                case = {**self.cases[0], **overrides}
                self.fixtures.write_text(json.dumps([case], ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_cases(self.fixtures)

    def test_duplicate_ids_are_rejected(self) -> None:
        self.fixtures.write_text(json.dumps([self.cases[0], self.cases[0]]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate id"):
            load_cases(self.fixtures)

    def test_fixture_fingerprint_describes_the_loaded_snapshot(self) -> None:
        self.fixtures.write_text(json.dumps(self.cases, ensure_ascii=False), encoding="utf-8")
        original = self.fixtures.read_bytes()
        cases, fingerprint = load_cases(self.fixtures)
        self.fixtures.write_text("[]", encoding="utf-8")
        self.assertEqual(cases, self.cases)
        self.assertEqual(fingerprint, hashlib.sha256(original).hexdigest())

    def test_all_requests_are_preflighted_before_generation(self) -> None:
        oversized = {**self.cases[1], "specs": [{"type": "single", "count": 31}]}
        result = self.run_baseline([self.cases[0], oversized])
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("application limits", result.stderr)
        self.assertNotIn("Running upgrade", result.stderr)
        self.assertFalse(self.output.exists())

    def test_baseline_writes_self_contained_reports_and_stays_offline_by_default(self) -> None:
        result = self.run_baseline(self.cases)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        review = self.output.with_suffix(".review.md").read_text(encoding="utf-8")
        self.assertEqual(report["provider"], "mock")
        self.assertEqual((report["passed"], report["total"]), (3, 3))
        self.assertEqual(report["fixtures_sha256"], hashlib.sha256(self.fixtures.read_bytes()).hexdigest())
        self.assertEqual(report["semantic_status"], "pending")
        self.assertTrue(report["semantic_review_required"])
        self.assertEqual(report["report_version"], 6)
        self.assertRegex(report["review_prompt_sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(report["review_prompt_version"])
        self.assertRegex(report["rubric_prompt_sha256"], r"^[0-9a-f]{64}$")
        self.assertTrue(report["rubric_prompt_version"])
        self.assertIn("整卷模型复核", review)
        for case, case_result in zip(self.cases, report["results"]):
            self.assertEqual(case_result["source_text"], case["text"])
            previous_count = 0
            for batch in case_result["generation_batches"]:
                self.assertEqual(set(batch["input"]), {"paper_specs", "previous_questions"})
                paper_specs = json.loads(batch["input"]["paper_specs"])
                self.assertEqual([(spec["type"], spec["count"]) for spec in paper_specs],
                                 [(spec["type"], spec["count"]) for spec in case["specs"]])
                previous = json.loads(batch["input"]["previous_questions"])
                self.assertEqual([question["question_index"] for question in previous], list(range(previous_count)))
                self.assertTrue(all(set(question) == {"question_index", "type", "stem", "options", "answer", "rubric"}
                                    for question in previous))
                previous_count += batch["normalization"]["accepted_count"]
            self.assertEqual(case_result["review_rounds"], [])
            self.assertEqual(case_result["rubric_batches"], [])
            self.assertEqual(case_result["rubric_review"], {
                "enabled": False, "status": "skipped_offline", "attempts": 0,
                "valid_responses": 0, "failed_attempts": 0, "models": [],
            })
            self.assertEqual(case_result["quality_review"], {
                "enabled": False, "status": "skipped_offline", "attempts": 0,
                "valid_responses": 0, "failed_attempts": 0, "models": [],
            })
            self.assertIn(case["title"], review)
            if case["text"]:
                self.assertIn(case["text"], review)
            for ordinal, question in enumerate(case_result["questions"], start=1):
                self.assertEqual(question["ordinal"], ordinal)
                self.assertGreater(question["points"], 0)
        self.assertIn("结论：待复核", review)
        self.assertNotIn("quality-baseline-test-secret", self.output.read_text(encoding="utf-8") + review)

    def test_automatic_failure_still_produces_review_material_and_nonzero_exit(self) -> None:
        case = {**self.cases[0], "expected": "failed", "specs": [{"type": "single", "count": 1}]}
        self.output.write_text("old report", encoding="utf-8")
        self.output.with_suffix(".review.md").write_text("old review", encoding="utf-8")
        result = self.run_baseline([case], "--overwrite")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(report["passed"], 0)
        self.assertEqual(report["results"][0]["status"], "ready")
        self.assertTrue(self.output.with_suffix(".review.md").exists())

    def test_completed_manual_review_is_preserved_on_a_repeat_run(self) -> None:
        self.output.write_text('{"kept": true}', encoding="utf-8")
        review = self.output.with_suffix(".review.md")
        review.write_text("- [x] 人工审题完成\n结论：通过", encoding="utf-8")
        result = self.run_baseline(self.cases)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("already exists", result.stderr)
        self.assertNotIn("Running upgrade", result.stderr)
        self.assertEqual(json.loads(self.output.read_text(encoding="utf-8")), {"kept": True})
        self.assertEqual(review.read_text(encoding="utf-8"), "- [x] 人工审题完成\n结论：通过")

    def test_report_paths_cannot_overwrite_fixtures(self) -> None:
        result = self.run_baseline(self.cases, "--output", str(self.fixtures))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.fixtures.read_text(encoding="utf-8")), self.cases)

    def test_review_fences_and_redaction_cover_model_output(self) -> None:
        source = "first\n```\n# injected heading\n````\nlast"
        rendered = _fenced(source)
        self.assertTrue(rendered.startswith("`````\n"))
        self.assertTrue(rendered.endswith("\n`````"))
        secret = 'test-secret-with-"quotes'
        report = {"results": [{"error": secret, "answer": {secret: "prefix " + secret}}]}
        self.assertNotIn(secret, json.dumps(_redact(report, secret), ensure_ascii=False))
        encoded_input = json.dumps({"criteria": [{"text": secret}]}, ensure_ascii=False)
        redacted_input = _redact(encoded_input, secret)
        self.assertEqual(json.loads(redacted_input)["criteria"][0]["text"], "[redacted]")


if __name__ == "__main__":
    unittest.main()
