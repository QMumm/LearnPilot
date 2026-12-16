"""Offline, deterministic provider.

It is a real (if simple) question generator: it reads the same ``mock_context``
the online provider gets in its prompt, mines keywords, builds cloze/multiple
choice/true-false items with plausible distractors, and grades free-text answers
by rubric keyword coverage. That keeps the whole product demoable without an
API key while staying reproducible in tests.
"""

from __future__ import annotations

import json
import random
import re
from typing import Any

from ...constants import ERROR_TAGS
from ..textutil import (
    extract_terms,
    keyword_overlap,
    normalize_answer,
    split_sentences,
    stable_seed,
    truncate,
)
from .base import LLMError, LLMRequest, LLMResult

MAX_STEM = 320
OPTION_KEYS = ("A", "B", "C", "D", "E")


def _chunks(ctx: dict) -> list[dict]:
    return [c for c in (ctx.get("chunks") or []) if (c.get("text") or "").strip()]


def _swappable_sentence(sentences: list[str], terms: list[str]) -> tuple[str, str] | None:
    for sentence in sentences:
        for term in sorted(terms, key=len, reverse=True):
            if term in sentence and len(sentence) <= 160:
                return sentence, term
    return None


def _terms_in(sentence: str, terms: list[str]) -> list[str]:
    """A chunk keyword is usable only in a fact that actually contains it."""
    return [term for term in terms if term and term in sentence]


def _numbers_in(text: str) -> list[str]:
    import re

    return re.findall(r"\d+(?:\.\d+)?", text)


class MockProvider:
    name = "mock"
    model = "mock-local"

    # ── entrypoint ─────────────────────────────────────────
    def complete(self, request: LLMRequest) -> LLMResult:
        purpose = (request.purpose or "").split(":", 1)[0]
        handler = getattr(self, f"_{purpose}", None)
        if handler is None:
            raise LLMError(f"mock provider does not implement purpose {request.purpose!r}")
        payload = handler(request.mock_context or {})
        text = json.dumps(payload, ensure_ascii=False)
        return LLMResult(
            text=text,
            provider=self.name,
            model=self.model,
            prompt_chars=len(request.system) + len(request.user),
            completion_chars=len(text),
        )

    # ── knowledge point extraction ─────────────────────────
    def _extract_kps(self, ctx: dict) -> dict:
        chunks = _chunks(ctx)
        max_kps = int(ctx.get("max_kps") or 10)
        seen: dict[str, dict] = {}

        for chunk in chunks:
            index = int(chunk.get("index", 0))
            text = chunk.get("text", "")
            heading = (chunk.get("heading") or "").strip()
            terms = extract_terms(text, top_n=6)
            if heading and 2 <= len(heading) <= 16 and not re.fullmatch(r"第\s*\d+\s*页", heading):
                terms = [heading] + [t for t in terms if t != heading]
            for term in terms:
                entry = seen.setdefault(
                    term,
                    {"name": term, "count": 0, "chunk_indices": [], "sentences": []},
                )
                entry["count"] += 1
                if index not in entry["chunk_indices"]:
                    entry["chunk_indices"].append(index)
                if len(entry["sentences"]) < 2:
                    for sentence in split_sentences(text):
                        if term in sentence and len(sentence) > 8:
                            entry["sentences"].append(sentence)
                            break

        ranked = sorted(
            seen.values(), key=lambda e: (-(e["count"] * (1 + len(e["name"]) / 10)), e["name"])
        )
        kps = []
        for entry in ranked[:max_kps]:
            summary = entry["sentences"][0] if entry["sentences"] else f"与「{entry['name']}」相关的核心概念。"
            kps.append(
                {
                    "name": entry["name"],
                    "summary": truncate(summary, 110),
                    "importance": round(min(1.0, 0.35 + entry["count"] * 0.12), 2),
                    "chunk_indices": entry["chunk_indices"],
                }
            )
        if not kps and chunks:
            for chunk in chunks[:max_kps]:
                heading = (chunk.get("heading") or "").strip()
                label = heading or truncate(chunk.get("text", ""), 14)
                kps.append(
                    {
                        "name": label or f"知识点 {chunk.get('index', 0) + 1}",
                        "summary": truncate(chunk.get("text", ""), 110),
                        "importance": 0.5,
                        "chunk_indices": [int(chunk.get("index", 0))],
                    }
                )
        return {"knowledge_points": kps}

    # ── exam generation ────────────────────────────────────
    def _generate_exam(self, ctx: dict) -> dict:
        chunks = _chunks(ctx)
        specs = ctx.get("specs") or [{"type": "single", "count": 3, "points": 5}]
        seed = ctx.get("seed") or "exam"
        rng = random.Random(stable_seed(str(seed), "exam"))

        all_text = "\n".join(c.get("text", "") for c in chunks)
        term_pool = ctx.get("term_pool") or extract_terms(all_text, top_n=40)
        kp_names = [str(n) for n in (ctx.get("kp_names") or [])]
        if not chunks:
            raise LLMError("mock provider: no source chunks supplied")

        questions: list[dict] = []
        variant_offset = int(ctx.get("variant_offset") or 0)
        cursor = variant_offset
        for spec in specs:
            qtype = str(spec.get("type", "single"))
            count = int(spec.get("count", 0))
            difficulty = int(spec.get("difficulty") or 3)
            for i in range(count):
                chunk = chunks[cursor % len(chunks)]
                cursor += 1
                question = self._build_question(
                    qtype=qtype,
                    chunk=chunk,
                    rng=rng,
                    term_pool=term_pool,
                    kp_names=kp_names,
                    difficulty=difficulty,
                    variant_index=variant_offset + i,
                )
                if question:
                    question["source_indices"] = [int(chunk.get("index", 0))]
                    question["source_quote"] = chunk.get("text", "")[:500]
                    questions.append(question)
        if not questions:
            raise LLMError("mock provider: could not build any question from the material")
        return {"questions": questions}

    def _build_question(
        self,
        *,
        qtype: str,
        chunk: dict,
        rng: random.Random,
        term_pool: list[str],
        kp_names: list[str],
        difficulty: int,
        variant_index: int,
    ) -> dict | None:
        text = chunk.get("text", "")
        sentences = [
            s for s in split_sentences(text) if 12 <= len(s) <= 180 and normalize_answer(s)
        ]
        if not sentences:
            return None
        chunk_kps = [k for k in (chunk.get("kp_names") or []) if k]
        kp_name = chunk_kps[variant_index % len(chunk_kps)] if chunk_kps else (
            kp_names[variant_index % len(kp_names)] if kp_names else "本段内容"
        )
        terms = [t for t in extract_terms(text, top_n=12) if len(t) >= 2]
        sentence = sentences[variant_index % len(sentences)]

        if qtype in {"single", "fill"}:
            # Keep the chosen fact and the keyword paired. The longest keyword
            # in a chunk may belong to an entirely different sentence.
            offset = variant_index % len(sentences)
            pair = _swappable_sentence(sentences[offset:] + sentences[:offset], terms)
            if pair is None:
                return None
            sentence, term = pair
            terms = [term]

        if qtype == "single":
            return self._single_question(sentence, terms, term_pool, kp_name, difficulty, rng)
        if qtype == "multiple":
            return self._multiple_question(sentences, terms, term_pool, kp_name, difficulty, rng)
        if qtype == "truefalse":
            return self._truefalse_question(sentence, terms, term_pool, kp_name, difficulty, rng)
        if qtype == "fill":
            return self._fill_question(sentence, terms, kp_name, difficulty)
        return self._free_response_question(qtype, kp_name, sentences, text, difficulty)

    def _distractors(self, term: str, term_pool: list[str], count: int, rng: random.Random) -> list[str]:
        pool = [t for t in term_pool if t != term and term not in t and t not in term]
        pool = list(dict.fromkeys(pool))
        rng.shuffle(pool)
        picked = pool[:count]
        while len(picked) < count:
            picked.append(f"与本段无关的另一概念{len(picked) + 1}")
        return picked

    def _single_question(self, sentence, terms, term_pool, kp_name, difficulty, rng) -> dict | None:
        candidates = _terms_in(sentence, terms)
        if not candidates:
            return None
        term = max(candidates, key=len)
        cloze = sentence.replace(term, "＿＿＿＿", 1)
        options = [term] + self._distractors(term, term_pool, 3, rng)
        rng.shuffle(options)
        keys = list(OPTION_KEYS[: len(options)])
        answer_key = keys[options.index(term)]
        return {
            "type": "single",
            "stem": f"阅读以下表述，选择最恰当的一项填入空白处：\n{truncate(cloze, MAX_STEM)}",
            "options": [
                {"key": key, "text": truncate(option, 60)}
                for key, option in zip(keys, options, strict=False)
            ],
            "answer": {"value": answer_key},
            "explanation": f"原文表述为：「{truncate(sentence, 160)}」，因此空白处应填「{term}」。",
            "rubric": [],
            "difficulty": difficulty,
            "kp_names": [kp_name],
        }

    def _multiple_question(self, sentences, terms, term_pool, kp_name, difficulty, rng) -> dict | None:
        facts = []
        for sentence in dict.fromkeys(sentences):
            candidates = _terms_in(sentence, terms)
            if candidates:
                facts.append((sentence, max(candidates, key=len)))
            if len(facts) == 2:
                break
        if len(facts) < 2:
            return None
        # Keep complete source facts: truncating before replacement can remove
        # the keyword and turn an unchanged true option into a false one.
        true_items = [sentence for sentence, _term in facts]
        false_items = []
        used = set(true_items)
        for base, term in facts:
            for replacement in self._distractors(term, term_pool, 3, rng):
                broken = base.replace(term, replacement, 1)
                if broken not in used:
                    false_items.append(broken)
                    used.add(broken)
                    break
            else:
                return None
        options = true_items + false_items
        indexed = list(enumerate(options))
        rng.shuffle(indexed)
        keys = list(OPTION_KEYS[: len(indexed)])
        correct_keys = [keys[i] for i, (orig, _) in enumerate(indexed) if orig < 2]
        return {
            "type": "multiple",
            "stem": f"关于「{kp_name}」，下列说法正确的有（多选）：",
            "options": [
                {"key": keys[i], "text": text} for i, (_orig, text) in enumerate(indexed)
            ],
            "answer": {"values": sorted(correct_keys)},
            "explanation": f"正确的表述来自原文，涉及「{kp_name}」；其余选项偷换了关键概念。",
            "rubric": [],
            "difficulty": difficulty,
            "kp_names": [kp_name],
        }

    def _truefalse_question(self, sentence, terms, term_pool, kp_name, difficulty, rng) -> dict:
        statement = truncate(sentence, 150)
        terms = _terms_in(statement, terms)
        make_false = rng.random() < 0.5 and bool(terms)
        if make_false:
            term = max(terms, key=len) if terms else None
            if term:
                statement = statement.replace(term, self._distractors(term, term_pool, 1, rng)[0], 1)
            else:
                statement = statement.replace("是", "不是", 1)
        return {
            "type": "truefalse",
            "stem": f"判断下列说法是否正确：\n{statement}",
            "options": [
                {"key": "T", "text": "正确"},
                {"key": "F", "text": "错误"},
            ],
            "answer": {"value": not make_false},
            "explanation": (
                f"该表述与原文一致：「{truncate(sentence, 140)}」。"
                if not make_false
                else f"该表述被改动过，原文为：「{truncate(sentence, 140)}」。"
            ),
            "rubric": [],
            "difficulty": difficulty,
            "kp_names": [kp_name],
        }

    def _fill_question(self, sentence, terms, kp_name, difficulty) -> dict | None:
        candidates = _terms_in(sentence, terms)
        if not candidates:
            return None
        term = max(candidates, key=len)
        cloze = sentence.replace(term, "＿＿＿＿", 1)
        numbers = _numbers_in(sentence)
        blanks = [[term]]
        if numbers and term not in numbers[0] and len(cloze) < 140:
            target = numbers[0]
            if target in cloze:
                number_first = cloze.index(target) < cloze.index("＿＿＿＿")
                cloze = cloze.replace(target, "＿＿＿＿", 1)
                if number_first:
                    blanks.insert(0, [target])
                else:
                    blanks.append([target])
        return {
            "type": "fill",
            "stem": f"根据资料补全空白处（{len(blanks)} 空）：\n{truncate(cloze, MAX_STEM)}",
            "options": [],
            "answer": {"blanks": blanks},
            "explanation": f"原文：「{truncate(sentence, 160)}」。",
            "rubric": [],
            "difficulty": difficulty,
            "kp_names": [kp_name],
        }

    def _free_response_question(self, qtype, kp_name, sentences, text, difficulty) -> dict:
        key_points = [truncate(s, 40) for s in sentences[:3]]
        while len(key_points) < 2:
            key_points.append(f"说明「{kp_name}」的定义与作用")
        model_answer = truncate(" ".join(sentences[:2]) or text, 320)
        if qtype == "calc":
            stem = f"结合资料，写出「{kp_name}」的推导思路或计算步骤，并给出结论。"
        else:
            stem = f"结合资料，简述「{kp_name}」的含义、要点及适用条件。"
        return {
            "type": qtype,
            "stem": stem,
            "options": [],
            "answer": {"model_answer": model_answer, "key_points": key_points},
            "explanation": f"评分要点：{ '；'.join(key_points) }。",
            "rubric": [
                {"point": point, "weight": round(1.0 / len(key_points), 2), "keywords": []}
                for point in key_points
            ],
            "difficulty": difficulty,
            "kp_names": [kp_name],
        }

    # ── subjective grading ─────────────────────────────────
    def _grade_subjective(self, ctx: dict) -> dict:
        response = ctx.get("response") or ""
        points = float(ctx.get("points") or 5)
        model_answer = ctx.get("model_answer") or ""
        key_points = [str(p) for p in (ctx.get("key_points") or []) if str(p).strip()]
        rubric = ctx.get("rubric") or []

        if not key_points and model_answer:
            key_points = extract_terms(model_answer, top_n=6)
        if not key_points:
            key_points = [truncate(model_answer, 20)] if model_answer else ["要点"]

        hits, total = keyword_overlap(response, key_points) if response.strip() else (0, len(key_points))
        coverage = hits / total if total else 0.0
        raw = points * coverage
        score = round(raw * 2) / 2
        score = max(0.0, min(points, score))

        rubric_hits = []
        for item in rubric or [{"point": kp} for kp in key_points]:
            point = str(item.get("point") or "")
            hit = bool(normalize_answer(point)) and (
                normalize_answer(point) in normalize_answer(response)
                or keyword_overlap(response, [point])[0] > 0
            )
            rubric_hits.append(
                {
                    "point": point,
                    "hit": hit,
                    "comment": "已覆盖该要点" if hit else "未体现该要点",
                }
            )

        if not response.strip():
            tag = "知识缺口"
        elif coverage >= 0.85:
            tag = ""
        elif coverage < 0.34:
            tag = "知识缺口"
        else:
            tag = "方法不熟"
        if tag not in ERROR_TAGS:
            tag = ""

        return {
            "score": score,
            "rubric_hits": rubric_hits,
            "strengths": f"覆盖了 {hits}/{total} 个关键要点。" if hits else "暂未命中关键要点。",
            "gaps": "" if coverage >= 0.85 else f"缺少对「{key_points[min(hits, len(key_points) - 1)]}」等要点的说明。",
            "comment": f"按要点覆盖度给出的参考评分（{hits}/{total} 要点命中）。",
            "error_tag": tag,
            "confidence": 0.6,
        }

    # ── diagnosis ──────────────────────────────────────────
    def _diagnose(self, ctx: dict) -> dict:
        items = ctx.get("items") or []
        # Grading supplies a percentage (0..100), including 1 for one percent.
        # Inferring the unit from its magnitude turns that boundary into 100%.
        accuracy = float(ctx.get("accuracy") or 0.0) / 100.0
        per_question = []
        tag_counts: dict[str, int] = {}

        for item in items:
            index = int(item.get("index", 0))
            if item.get("correct"):
                continue
            response = str(item.get("response") or "")
            qtype = str(item.get("type") or "single")
            reference = str(item.get("reference") or "")
            tag = self._infer_tag(qtype, response, reference)
            tag_counts[tag] = tag_counts.get(tag, 0) + 1
            per_question.append(
                {
                    "question_index": index,
                    "primary_tag": tag,
                    "reason": self._reason_for(tag, qtype, response),
                    "suggestion": self._suggestion_for(tag, item.get("kp_name") or "该知识点"),
                }
            )

        if accuracy >= 0.85:
            headline = "整体掌握扎实，可以用更高难度或新题型的试卷继续验证。"
            overall = f"本次正确率 {accuracy:.0%}，属于掌握较好区间。"
        elif accuracy >= 0.6:
            headline = "基础已经建立，但仍有明确漏洞需要补齐。"
            overall = f"本次正确率 {accuracy:.0%}，处在及格线以上、稳定线以下。"
        else:
            headline = "当前存在结构性缺口，建议先回到概念层再做题。"
            overall = f"本次正确率 {accuracy:.0%}，知识网络尚未形成。"

        advice = []
        if tag_counts.get("概念混淆"):
            advice.append("把容易混淆的概念两两对照做成表格，写出各自的判定条件与反例。")
        if tag_counts.get("计算失误"):
            advice.append("固定一套检查流程（单位、边界、符号），每道题留 30 秒复核。")
        if tag_counts.get("知识缺口"):
            advice.append("先回到资料原文重建该知识点的定义与前提，再做 3 道基础题确认。")
        if tag_counts.get("审题偏差"):
            advice.append("作答前先圈出题目中的限定词（最、不正确、除…外）。")
        if tag_counts.get("记忆遗忘"):
            advice.append("用间隔复习：今天、明天、第 7 天各回顾一次该知识点。")
        if tag_counts.get("方法不熟"):
            advice.append("针对该题型整理 2 个标准解法模板，并各练 2 道变式题。")
        if not advice:
            advice.append("保持当前节奏，适当提高难度以检验迁移能力。")

        return {
            "headline": headline,
            "overall": overall,
            "per_question": per_question,
            "advice": advice,
        }

    def _infer_tag(self, qtype: str, response: str, reference: str) -> str:
        if not response.strip():
            return "知识缺口"
        if qtype in {"short", "calc"}:
            hits, total = keyword_overlap(response, extract_terms(reference or "", top_n=5))
            if total and hits / total < 0.5:
                return "知识缺口"
            return "方法不熟"
        return "概念混淆"

    def _reason_for(self, tag: str, qtype: str, response: str) -> str:
        if not response.strip():
            return "该题未作答，属于知识点层面的直接缺失。"
        mapping = {
            "概念混淆": "选择的选项贴近正确答案的定义域，说明相邻概念之间的边界没有厘清。",
            "计算失误": "解题路径正确，但中间步骤或最终结果出现偏差。",
            "审题偏差": "忽略或误读了题干中的限定条件。",
            "记忆遗忘": "相关事实性内容未能及时提取。",
            "知识缺口": "答案缺少该题所需的核心要点，属于未掌握区间。",
            "方法不熟": "作答方向基本正确，但缺少标准化的解题步骤与表述结构。",
        }
        return mapping.get(tag, "作答与标准答案存在偏差。")

    def _suggestion_for(self, tag: str, kp_name: str) -> str:
        mapping = {
            "概念混淆": f"用对照表厘清「{kp_name}」与相邻概念的区别，并各举一个反例。",
            "计算失误": f"把「{kp_name}」相关的计算整理成固定步骤模板，逐步核对。",
            "审题偏差": "做题前先划出题干限定词，再动笔。",
            "记忆遗忘": f"对「{kp_name}」做一次主动回忆 + 间隔复习。",
            "知识缺口": f"回到资料中「{kp_name}」对应的段落重新建立概念，再练 3 道基础题。",
            "方法不熟": f"整理「{kp_name}」题型的标准解法，并练 2 道变式题。",
        }
        return mapping.get(tag, f"针对「{kp_name}」做一次专项回顾。")

    # ── targeted training ──────────────────────────────────
    def _training_plan(self, ctx: dict) -> dict:
        targets = ctx.get("targets") or []
        chunks = _chunks(ctx)
        item_count = int(ctx.get("item_count") or 4)
        mode = str(ctx.get("mode") or "balanced")
        seed = ctx.get("seed") or "training"
        rng = random.Random(stable_seed(str(seed), "training"))

        all_text = "\n".join(c.get("text", "") for c in chunks)
        term_pool = extract_terms(all_text, top_n=40)
        kp_names = [str(t.get("kp_name") or "") for t in targets] or ["薄弱知识点"]
        focus = "、".join(kp_names[:3])

        items: list[dict] = []
        first = targets[0] if targets else {}
        if ctx.get("retest"):
            from ..learning_evidence import stem_key

            blocked = set(ctx.get("blocked", []))
            for index in range(8):
                for chunk in chunks:
                    for kind in ("single", "truefalse", "fill"):
                        question = self._build_question(
                            qtype=kind, chunk={**chunk, "kp_names": kp_names}, rng=rng,
                            term_pool=term_pool, kp_names=kp_names,
                            difficulty=first["difficulty"], variant_index=index,
                        )
                        if question and stem_key(question["stem"]) not in blocked:
                            question.update(stage="variant", kp_name=kp_names[0])
                            return {"focus": focus, "items": [question]}
            raise LLMError("未找到可用的复测新题，请补充相关资料")
        first_chunk = chunks[0] if chunks else {"text": "", "kp_names": kp_names}
        sentences = [s for s in split_sentences(first_chunk.get("text", "")) if len(s) > 10]
        concept = truncate(
            str(first.get("summary") or " ".join(sentences[:2]) or "该知识点需要回到资料原文重建。"),
            220,
        )
        items.append(
            {
                "stage": "explain",
                "type": "short",
                "kp_name": kp_names[0],
                "stem": "",
                "options": [],
                "answer": {},
                "explanation": "",
                "rubric": [],
                "difficulty": 1,
                "content": {
                    "kp_name": kp_names[0],
                    "concept": concept,
                    "why_wrong": str(
                        first.get("reason")
                        or "上一轮作答中该知识点出现失分，说明概念边界或步骤规范还不稳定。"
                    ),
                    "pitfalls": [
                        f"把「{kp_names[0]}」与相邻概念混用",
                        "只看结论不检查前提条件",
                        "答题时缺少关键要点的书面表述",
                    ],
                    "example": truncate(" ".join(sentences[:1]) or concept, 200),
                },
            }
        )

        type_cycle = (
            ["single", "fill", "short"]
            if mode == "explain_heavy"
            else ["fill", "short", "single"]
            if mode == "balanced"
            else ["single", "single", "calc"]
        )
        for i in range(max(0, item_count - 1)):
            kp_name = kp_names[i % len(kp_names)]
            level = (targets[i % len(targets)].get("difficulty") if targets else None) or (2 if i < 2 else 3)
            chunk = chunks[(i + 1) % len(chunks)] if chunks else first_chunk
            qtype = type_cycle[i % len(type_cycle)]
            question = self._build_question(
                qtype=qtype,
                chunk={**chunk, "kp_names": [kp_name]},
                rng=rng,
                term_pool=term_pool,
                kp_names=[kp_name],
                difficulty=level,
                variant_index=i,
            )
            if not question:
                chunk_text = chunk.get("text", "")
                chunk_sentences = [s for s in split_sentences(chunk_text) if len(s) > 8]
                question = self._free_response_question(
                    "short",
                    kp_name,
                    chunk_sentences,
                    chunk_text,
                    level,
                )
            question["stage"] = "variant" if i < 2 else "drill"
            question["kp_name"] = kp_name
            items.append(question)

        return {"focus": focus, "items": items}

    def _training_summary(self, ctx: dict) -> dict:
        total = int(ctx.get("total") or 0)
        correct = int(ctx.get("correct") or 0)
        kp_names = [str(k) for k in (ctx.get("kp_names") or [])]
        accuracy = correct / total if total else 0.0
        if accuracy >= 0.8:
            verdict = "达标"
            next_steps = ["进入更高难度的综合卷检验迁移能力", "隔天复述一次本轮的关键概念"]
        elif accuracy >= 0.5:
            verdict = "接近达标"
            next_steps = ["对仍然出错的要点再做一轮变式题", "把易错点写进笔记并标注触发条件"]
        else:
            verdict = "仍需巩固"
            next_steps = ["回到资料原文重建概念，再走一轮基础专项", "放慢节奏，先保证要点说全"]
        return {
            "verdict": verdict,
            "mastered": list(dict.fromkeys(k for k in kp_names if k and accuracy >= 0.5)),
            "next_steps": next_steps,
            "encouragement": "每补上一个漏洞，你的知识网络就更稳一分。",
        }

    # ── helpers ────────────────────────────────────────────
    def _unused(self, *_args: Any) -> None:  # pragma: no cover - keeps linters calm
        return None
