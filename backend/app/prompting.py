"""Prompt loading. Prompts live as editable markdown-ish files in ``app/prompts``.

File format::

    <!-- key: generate_exam -->
    <!-- version: 3 -->
    === SYSTEM ===
    ...
    === USER ===
    ...

Placeholders use ``{{name}}`` and are substituted literally, so prompts may
contain JSON braces without escaping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

_HEADER_RE = re.compile(r"<!--\s*key:\s*([a-z_0-9]+)\s*-->")
_VERSION_RE = re.compile(r"<!--\s*version:\s*([\w.\-]+)\s*-->")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_0-9]+)\s*\}\}")


def _substitute(template: str, values: dict[str, object]) -> str:
    def _sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            return match.group(0)
        return str(values[name])

    return _PLACEHOLDER_RE.sub(_sub, template)


@dataclass(frozen=True)
class Prompt:
    key: str
    version: str
    system: str
    user: str

    def render(self, **values: object) -> str:
        return _substitute(self.user, values)

    def render_system(self, **values: object) -> str:
        return _substitute(self.system, values)

    def render_parts(self, **values: object) -> tuple[str, str]:
        return _substitute(self.system, values), _substitute(self.user, values)


@lru_cache(maxsize=None)
def load_prompt(key: str) -> Prompt:
    path = PROMPT_DIR / f"{key}.md"
    if not path.exists():
        raise FileNotFoundError(f"prompt not found: {path}")
    raw = path.read_text(encoding="utf-8")
    header = _HEADER_RE.search(raw)
    version = _VERSION_RE.search(raw)
    _, _, body = raw.partition("=== SYSTEM ===")
    system_part, _, user_part = body.partition("=== USER ===")
    if not system_part.strip() or not user_part.strip():
        raise ValueError(f"prompt {key} is missing a SYSTEM or USER section")
    return Prompt(
        key=header.group(1) if header else key,
        version=version.group(1) if version else "1",
        system=system_part.strip(),
        user=user_part.strip(),
    )


def clear_prompt_cache() -> None:
    load_prompt.cache_clear()
