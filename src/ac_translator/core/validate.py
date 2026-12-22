"""訳文の検査。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import code
from .classify import CODE, EMPTY, NAMES, NOUN, enum_positions
from ..i18n import T

# 空白フラグは含めない(文章中の "% p" を変数とみなさないため)
PRINTF = re.compile(r"%(?:%|[-+#0]*\d*(?:\.\d+)?(?:ll|l|h)?[diuoxXfFeEgGcs])")


@dataclass
class Result:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def printf_tokens(text: str) -> list[str]:
    return [t for t in PRINTF.findall(text) if t != "%%"]


def validate(
    kind: str,
    source: str,
    text: str,
    header_ids: set[str] | None = None,
    expected_lines: int | None = None,
) -> Result:
    """source と text は改行を LF にそろえたもの。"""
    r = Result()
    if kind == EMPTY:
        if text.strip():
            r.errors.append(T("原文が空の項目には訳を入れられません"))
        return r
    if not text.strip():
        r.errors.append(T("訳が空です"))
        return r
    lines = text.split("\n")
    if any(ln.startswith("#") for ln in lines):
        r.errors.append(T("'#' で始まる行があります(見出しと解釈されます)"))
    if "\x00" in text:
        r.errors.append(T("使えない制御文字があります"))

    if kind == CODE:
        r.errors += code.check(source, text, header_ids or set())
    elif kind == NOUN:
        _check_noun(r, source, lines, expected_lines)
    elif kind == NAMES:
        src = source.split("\n")
        if len(src) != len(lines):
            r.errors.append(T("行数が違います (原文 {0} / 訳 {1})").format(len(src), len(lines)))
        elif any(a.strip() and not b.strip() for a, b in zip(src, lines)):
            r.errors.append(T("空の行があります"))
    else:
        want, got = printf_tokens(source), printf_tokens(text)
        if want != got:
            r.errors.append(T("変数が一致しません (原文 {0} / 訳 {1})").format(' '.join(want) or T("なし"), ' '.join(got) or T("なし")))

    if text == source:
        r.warnings.append(T("原文と同じです"))
    elif kind != CODE and len(text) > len(source) * 3 + 20:
        r.warnings.append(T("原文より極端に長い訳です"))
    return r


def _check_noun(r: Result, source: str, lines: list[str], expected_lines: int | None) -> None:
    src = source.split("\n")
    allowed = {len(src)}
    if expected_lines:
        allowed.add(expected_lines)
    if len(lines) not in allowed:
        r.errors.append(T("行数が違います (必要 {0} / 訳 {1})").format(T(" または ").join(map(str, sorted(allowed))), len(lines)))
        return
    enums = enum_positions(src)
    for i, line in enumerate(lines):
        if i in enums:
            if line not in enums[i]:
                r.errors.append(T("{0}行目は {1} のいずれかにしてください (訳: {2!r})").format(i + 1, ' / '.join(enums[i]), line))
        elif not line.strip() and i < len(src) and src[i].strip():
            r.errors.append(T("{0}行目が空です").format(i + 1))
