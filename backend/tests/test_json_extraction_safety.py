"""Malformed model JSON must have bounded CPU work and controlled failures."""

import json
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import BaseModel

from app.services.llm import service
from app.services.llm.base import LLMOutputError, LLMResult
from app.services.settings_service import RuntimeLLMSettings


class CountedText(str):
    """Count actual character visits, without timing-sensitive assertions."""

    visits = 0

    def __getitem__(self, key):
        if isinstance(key, int):
            self.visits += 1
        return super().__getitem__(key)


def test_unclosed_braces_do_not_rescan_the_suffix_quadratically():
    text = CountedText("{" * 1800)
    try:
        service._iter_balanced_slices(text)
    except ValueError:
        pass  # Exceeding a documented nesting budget is a controlled outcome.
    assert text.visits <= len(text) * 4, text.visits


@pytest.mark.parametrize("case", ["interior-whitespace", "unclosed-fence"])
def test_malformed_fence_scanning_finishes_within_a_coarse_process_budget(case):
    # Half a million spaces are comfortably within the accepted response size.
    # The old regex paths take minutes here; a separate process bounds a
    # regression without leaving the test runner or a live job thread hung.
    script = """
import sys
from app.services.llm.service import extract_json
prefix = '说明' if sys.argv[1] == 'interior-whitespace' else '说明```json'
try:
    extract_json(prefix + ' ' * 500_000 + 'invalid')
except ValueError:
    pass
else:
    raise AssertionError('Malformed output should be rejected')
"""
    try:
        result = subprocess.run([sys.executable, "-c", script, case],
                                cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, timeout=8)
    except subprocess.TimeoutExpired:
        pytest.fail("Fence scanning exhausted the 8-second process budget")
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_deep_model_json_is_rejected_as_a_format_error():
    depth = sys.getrecursionlimit() + 100
    with pytest.raises(ValueError):
        service.extract_json("[" * depth + "0" + "]" * depth)


def test_prose_wrapped_array_keeps_all_items():
    assert service.extract_json('结果如下：[{"score": 1}, {"score": 2}] 完毕') == [
        {"score": 1}, {"score": 2},
    ]


@pytest.mark.parametrize("content", [
    '引号 \\" 与逗号 ,} / ,] / \\\\',
    '正文含 { [ ] } 和换行\n下一行',
    '``` 与中文标点，。',
])
def test_trailing_comma_repair_preserves_quoted_text(content):
    text = json.dumps({"text": content, "values": [1, 2]}, ensure_ascii=False)
    malformed = text[:-1].replace('[1, 2]', '[1, 2,]') + ',}'
    assert service.extract_json(malformed) == {"text": content, "values": [1, 2]}


@pytest.mark.parametrize("text,expected", [
    ('说明 {invalid} 再给出 {"ok": true}', {"ok": True}),
    ('说明 { never closed, then {"ok": true}', {"ok": True}),
    ('说明 [ never closed, then {"ok": true}', {"ok": True}),
    ('说明 {"a": [1, {"x": "escaped \\\" } ]"}]} 结束', {"a": [1, {"x": 'escaped " } ]'}]}),
    ('[说明] ```json\n{"ok": true}\n```', {"ok": True}),
])
def test_bounded_scanner_preserves_supported_recovery(text, expected):
    assert service.extract_json(text) == expected


def test_too_many_invalid_candidates_have_a_controlled_budget():
    with pytest.raises(ValueError, match="上限"):
        service.extract_json("{invalid} " * 1000)


def test_many_items_in_one_array_do_not_consume_candidate_budget():
    expected = [{"index": index} for index in range(1000)]
    assert service.extract_json("结果：" + json.dumps(expected)) == expected


def test_nesting_budget_ignores_delimiters_inside_strings():
    expected = {"content": "[" * 1000 + "}" * 1000}
    assert service.extract_json(json.dumps(expected)) == expected


def test_nesting_budget_accepts_boundary_and_rejects_next_level():
    allowed = "[" * service.MAX_JSON_DEPTH + "0" + "]" * service.MAX_JSON_DEPTH
    assert service.extract_json(allowed) is not None
    with pytest.raises(ValueError, match="嵌套深度.*上限"):
        service.extract_json("[" + allowed + "]")


def test_candidate_budget_accepts_boundary_and_rejects_next_candidate():
    prefix = "{invalid} " * (service.MAX_JSON_CANDIDATES - 1)
    assert service.extract_json(prefix + '{"ok": true}') == {"ok": True}
    with pytest.raises(ValueError, match="候选数量.*上限"):
        service.extract_json(prefix + '{invalid} {"ok": true}')


def test_unclosed_wrapper_keeps_bounded_recovery_without_limiting_valid_arrays():
    prefix = "{ never closed "
    assert service.extract_json(prefix + "{invalid} " * 63 + '{"ok": true}') == {"ok": True}
    with pytest.raises(ValueError, match="候选数量.*上限"):
        service.extract_json(prefix + "{invalid} " * 64 + '{"ok": true}')


def test_overlong_model_output_is_rejected_before_json_parsing(monkeypatch):
    calls = []
    original = service.json.loads

    def capture(value, **kwargs):
        calls.append(len(value))
        return original(value, **kwargs)

    monkeypatch.setattr(service.json, "loads", capture)
    with pytest.raises(ValueError, match="上限"):
        service.extract_json('"' + "x" * (4 * 1024 * 1024) + '"')
    assert calls == []


def test_deep_output_follows_normal_repair_and_safe_error_path(monkeypatch):
    class Reply(BaseModel):
        ok: bool

    class Provider:
        name = "memory"
        model = "json-budget"
        calls = 0

        def complete(self, _request):
            self.calls += 1
            depth = sys.getrecursionlimit() + 100
            return LLMResult(text="[" * depth + "0" + "]" * depth,
                             provider=self.name, model=self.model)

    provider = Provider()
    monkeypatch.setattr(service, "build_provider", lambda _runtime: provider)
    runtime = RuntimeLLMSettings(requested_provider="mock", provider="mock", model="json-budget",
                                 base_url="", api_key="", temperature=0, source="test")
    operation = service.LLMService(runtime)
    logs = []
    monkeypatch.setattr(operation, "_log", lambda *args: logs.append(args))
    with pytest.raises(LLMOutputError, match="模型输出不符合约定格式"):
        operation.generate(prompt_key="extract_kps", schema=Reply, chunks_text="", retries=1)
    assert provider.calls == 2
    assert len(logs) == 2 and all(log[5] is False for log in logs)
