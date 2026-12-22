"""バッチ化、並列実行、再送、自動修正。"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from ..core import code
from ..core.classify import CODE, EMPTY, NAMES, NOUN, TEXT, enum_positions
from ..core.project import S_PENDING, S_TRANSLATED, Item, Project
from .client import Cancelled, Client, LLMError, Truncated
from ..i18n import T

MAX_BATCH_ITEMS = 40
ID_RETRIES = 2
MAX_GLOSSARY = 60
SHORT_WORDS = 3  # これ以下の語数の原文は意味が分かりにくいので、使われる場所を添える

_BASE = """You translate in-game text of "Ancient Cities", a Stone Age (Mesolithic and Neolithic) \
survival city-building game, from English into {language} (language code: {iso}).

Reply with one JSON object that maps each given id to its translation string, and nothing else:
{{"1": "...", "2": "..."}}
Translate every id. Use JSON escapes (\\n) for line breaks. Never start a line with "#".
Use natural, concise wording that fits game UI; keep labels about as short as the English. \
Follow the glossary when a term is used in the same sense.
Some items have "context": the game file and key where the text is used. Use it only to pick the \
right meaning (for example a skill name or an action); never translate or repeat it."""

_RULES = {
    TEXT: """Type "text": translate the whole value. Keep printf specifiers such as %u, %lu and %ls \
exactly, with the same count and order. Keep paragraph breaks.""",
    NOUN: """Type "noun": a positional grammar record, one field per line. A first line MASCULINE, \
FEMININE or NEUTER and a second line COUNTABLE or UNCOUNTABLE are enum values: keep them written in \
English (change the value only if {language} grammar needs it). Translate every other line as the \
corresponding word form. Return exactly the number of lines given in "lines".""",
    NAMES: """Type "names": one proper name per line. Write each name in the script of {language} \
(transliterate, do not translate the meaning). Keep the number and order of lines.""",
    CODE: """Type "code": a C-like script that builds a sentence. Translate only the text inside \
L"..." literals, and rearrange statements so the sentence reads naturally in {language} word order.
Rules: keep every Param* declaration unchanged and in the same order; use only identifiers that are \
in the original or in Language.h; keep using every variable the original uses; keep the same number \
of if / else / return; every string literal stays L"..."; every call statement ends with ";".
If {language} has no articles, remove ArticleIndefinite / WordArticleIndefinite calls (and a StrCap \
that only wraps an article). Adjust spaces in the literals to {language} conventions.""",
}


@dataclass
class Summary:
    done: int = 0
    review: int = 0
    failed: int = 0
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def processed(self) -> int:
        return self.done + self.review + self.failed


def context_of(item: Item) -> str:
    """短い原文にだけ、使われる場所を返す。"""
    if item.kind not in (TEXT, NOUN):
        return ""
    lines = item.source.split("\n")
    if item.kind == NOUN:
        skip = enum_positions(lines)
        lines = [line for i, line in enumerate(lines) if i not in skip][:1]
    if len(" ".join(lines).split()) > SHORT_WORDS:
        return ""
    return f"{item.file} {item.key}"


def place_of(item: Item) -> tuple[str, str] | None:
    """同じ短い原文をまとめてよい範囲。分類(Entity/Trait など)とキーの種類が同じ場合。"""
    if not context_of(item):
        return None
    names = [part for part in item.key.split("/") if not part.isdigit()]
    return "/".join(item.file.split("/")[:2]), names[-1]


def parse_reply(text: str) -> dict[str, str]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        data = json.loads(text[start : end + 1], strict=False)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, str)}


class Translator:
    def __init__(
        self,
        project: Project,
        client: Client,
        *,
        concurrency: int = 4,
        batch_size: int = MAX_BATCH_ITEMS,
        batch_chars: int = 3000,
        max_repairs: int = 2,
        instructions: str = "",
        glossary: list[list[str]] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ):
        self.project = project
        self.client = client
        self.cancel: threading.Event = client.cancel
        self.concurrency = max(1, concurrency)
        self.batch_size = max(1, batch_size)
        self.batch_chars = max(200, batch_chars)
        self.max_repairs = max(0, max_repairs)
        self.instructions = instructions.strip()
        self.user_glossary = {e[0]: e[1] for e in glossary or [] if len(e) == 2 and e[0] and e[1]}
        self.glossary: dict[str, str] = {}
        self.progress = progress or (lambda done, total: None)
        self.summary = Summary()
        self._lock = threading.Lock()
        self._total = 0

    # --- 全体の流れ ----------------------------------------------------------

    def run(self, items: list[Item], fresh: bool = False) -> Summary:
        """fresh は1からの翻訳し直し。今の訳を用語集の元にしない。"""
        groups: dict[tuple, list[Item]] = {}
        for item in items:
            if item.kind != EMPTY:
                key = (item.kind, item.source, item.expected_lines, place_of(item))
                groups.setdefault(key, []).append(item)
        self._total = sum(len(g) for g in groups.values())
        self.progress(0, self._total)

        unique = list(groups.values())
        nouns = [g for g in unique if g[0].kind == NOUN]
        rest = [g for g in unique if g[0].kind not in (NOUN, CODE)]
        scripts = [g for g in unique if g[0].kind == CODE]
        try:
            if fresh:
                self.glossary = dict(self.user_glossary)
            else:
                self._build_glossary()
            self._phase(self._batches(nouns))
            self._build_glossary()
            self._phase(self._batches(rest) + [[g] for g in scripts])
        except Cancelled:
            pass
        self.summary.cancelled = self.cancel.is_set()
        return self.summary

    def repair(self, items: list[Item]) -> Summary:
        """要確認の項目を、壊れた訳とエラー理由を渡して直し直す。"""
        self._total = len(items)
        self.progress(0, self._total)
        try:
            self._build_glossary()
            self._phase([[[item]] for item in items], self._repair_one)
        except Cancelled:
            pass
        self.summary.cancelled = self.cancel.is_set()
        return self.summary

    def _repair_one(self, groups: list[list[Item]]) -> None:
        item = groups[0][0]
        if self.cancel.is_set():
            raise Cancelled
        try:
            for _ in range(max(1, self.max_repairs)):
                reply = self._ask([self._repair_payload(item)], "Your translation was rejected. Fix it.").get("1")
                if reply is None or self.project.set_translation(item, reply).ok:
                    break
            if item.state != S_PENDING and item.kind == CODE:
                self._strings_only(item)
        except LLMError as e:
            if e.fatal:
                raise
            self._fail(groups, str(e))
            return
        self._count([item], "done" if item.state == S_PENDING else "review")

    def _batches(self, groups: list[list[Item]]) -> list[list[list[Item]]]:
        out: list[list[list[Item]]] = []
        current: list[list[Item]] = []
        size = 0
        for g in groups:
            n = len(g[0].source)
            if current and (size + n > self.batch_chars or len(current) >= self.batch_size):
                out.append(current)
                current, size = [], 0
            current.append(g)
            size += n
        if current:
            out.append(current)
        return out

    def _phase(self, batches: list[list[list[Item]]], work: Callable | None = None) -> None:
        if not batches or self.cancel.is_set():
            return
        fatal: LLMError | None = None
        with ThreadPoolExecutor(self.concurrency) as pool:
            futures = [pool.submit(work or self._batch, b) for b in batches]
            for future in as_completed(futures):
                try:
                    future.result()
                except Cancelled:
                    pass
                except LLMError as e:
                    # 接続の誤りは残りも失敗するので止める
                    if fatal is None:
                        fatal = e
                        for f in futures:
                            f.cancel()
                if fatal:
                    break
        if fatal:
            raise fatal

    # --- 1バッチ -------------------------------------------------------------

    def _batch(self, groups: list[list[Item]]) -> None:
        if self.cancel.is_set():
            raise Cancelled
        try:
            replies = self._ask([self._payload(g[0]) for g in groups])
        except Truncated as e:
            if len(groups) > 1:
                half = len(groups) // 2
                self._batch(groups[:half])
                self._batch(groups[half:])
                return
            self._fail(groups, str(e))
            return
        except LLMError as e:
            if e.fatal:
                raise
            self._fail(groups, str(e))
            return

        for i, group in enumerate(groups):
            text = replies.get(str(i + 1))
            if text is None:
                self._fail([group], T("応答にこの項目がありませんでした"))
                continue
            try:
                self._accept(group, text)
            except (LLMError, Cancelled) as e:
                if isinstance(e, Cancelled) or e.fatal:
                    raise
                self._count(group, "review")

    def _payload(self, item: Item) -> dict:
        p = {"type": item.kind, "text": item.source}
        if context := context_of(item):
            p["context"] = context
        if item.kind == NOUN:
            p["lines"] = item.expected_lines or len(item.source.split("\n"))
        return p

    def _ask(self, payloads: list[dict], task: str = "Translate these items.") -> dict[str, str]:
        """ID ごとの応答を集める。欠けた ID だけ再送する。"""
        pending = {str(i + 1): p for i, p in enumerate(payloads)}
        replies: dict[str, str] = {}
        for _ in range(ID_RETRIES + 1):
            if self.cancel.is_set():
                raise Cancelled
            items = [{"id": k, **p} for k, p in pending.items()]
            kinds = {p["type"] for p in pending.values()}
            text = " ".join(str(p.get("text") or p.get("source") or "") for p in pending.values())
            user = self._glossary_for(text) + task + "\n" + json.dumps({"items": items}, ensure_ascii=False, indent=1)
            answer = parse_reply(self.client.complete(self._system(kinds), user))
            for k in list(pending):
                if k in answer:
                    replies[k] = answer[k]
                    del pending[k]
            if not pending:
                break
        return replies

    def _system(self, kinds: set[str]) -> str:
        fmt = {"language": self.project.language.name, "iso": self.project.language.iso}
        parts = [_BASE.format(**fmt)]
        parts += [rule.replace("{language}", fmt["language"]) for kind, rule in _RULES.items() if kind in kinds]
        if CODE in kinds and self.project.header:
            parts.append("Language.h (functions available to the script):\n" + self.project.header)
        if self.instructions:
            parts.append("Additional instructions from the user:\n" + self.instructions)
        return "\n\n".join(parts)

    # --- 検査と修正 ----------------------------------------------------------

    def _accept(self, group: list[Item], text: str) -> None:
        first = group[0]
        result = self.project.set_translation(first, text)
        for _ in range(self.max_repairs):
            if result.ok:
                break
            reply = self._ask([self._repair_payload(first)], "Your translation was rejected. Fix it.").get("1")
            if reply is None:
                break
            result = self.project.set_translation(first, reply)
        if not result.ok and first.kind == CODE:
            self._strings_only(first)
        for other in group[1:]:
            self.project.set_translation(other, first.text)
        self._count(group, "done" if first.state == S_PENDING else "review")

    def _repair_payload(self, item: Item) -> dict:
        p = self._payload(item)
        p["source"] = p.pop("text")
        p["rejected_translation"] = item.text
        p["errors"] = item.errors
        return p

    def _strings_only(self, item: Item) -> None:
        """コードは原文のまま固定し、文字列リテラルだけを訳す。"""
        literals = code.string_literals(item.source)
        wanted = [
            (i, code.literal_body(t.text)) for i, t in enumerate(literals) if code.literal_body(t.text).strip(" .,!?")
        ]
        if not wanted:
            return
        payloads = [{"type": TEXT, "text": body, "script_context": item.source} for _, body in wanted]
        replies = self._ask(
            payloads,
            "These are string fragments of the script in script_context. The script cannot be changed. "
            "Translate each fragment so the assembled sentence reads as naturally as possible.",
        )
        if len(replies) != len(wanted):
            return
        replaced = {index: replies[str(n + 1)] for n, (index, _) in enumerate(wanted)}
        previous = item.text
        if not self.project.set_translation(item, code.replace_strings(item.source, replaced)).ok:
            self.project.set_translation(item, previous)

    # --- 用語集と集計 ----------------------------------------------------------

    def _build_glossary(self) -> None:
        terms: dict[str, str] = {}
        for item in self.project.items:
            if item.kind != NOUN or item.state not in (S_PENDING, S_TRANSLATED):
                continue
            src, out = item.source.split("\n"), item.text.split("\n")
            if len(src) != len(out):
                continue
            skip = enum_positions(src)
            for i, (a, b) in enumerate(zip(src, out)):
                if i not in skip and a.strip() and b.strip() and a != b:
                    terms.setdefault(a.strip(), b.strip())
        terms.update(self.user_glossary)
        self.glossary = terms

    def _glossary_for(self, text: str) -> str:
        found = []
        for en, tr in self.glossary.items():
            if re.search(rf"(?<![A-Za-z]){re.escape(en)}(?![A-Za-z])", text, re.IGNORECASE):
                found.append(f"{en} = {tr}")
            if len(found) >= MAX_GLOSSARY:
                break
        return "Glossary:\n" + "\n".join(found) + "\n\n" if found else ""

    def _count(self, group: list[Item], kind: str) -> None:
        with self._lock:
            setattr(self.summary, kind, getattr(self.summary, kind) + len(group))
            done = self.summary.processed
        self.progress(done, self._total)

    def _fail(self, groups: list[list[Item]], message: str) -> None:
        with self._lock:
            if message not in self.summary.errors:
                self.summary.errors.append(message)
        for group in groups:
            self._count(group, "failed")
