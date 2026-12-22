"""訳文の検査。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import code
from .classify import CODE, EMPTY, NAMES, NOUN, enum_positions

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
            r.errors.append("原文が空の項目には訳を入れられません")
        return r
    if not text.strip():
        r.errors.append("訳が空です")
        return r
    lines = text.split("\n")
    if any(ln.startswith("#") for ln in lines):
        r.errors.append("'#' で始まる行があります(見出しと解釈されます)")
    if "\x00" in text:
        r.errors.append("使えない制御文字があります")

    if kind == CODE:
        r.errors += code.check(source, text, header_ids or set())
    elif kind == NOUN:
        _check_noun(r, source, lines, expected_lines)
    elif kind == NAMES:
        src = source.split("\n")
        if len(src) != len(lines):
            r.errors.append(f"行数が違います (原文 {len(src)} / 訳 {len(lines)})")
        elif any(a.strip() and not b.strip() for a, b in zip(src, lines)):
            r.errors.append("空の行があります")
    else:
        want, got = printf_tokens(source), printf_tokens(text)
        if want != got:
            r.errors.append(f"変数が一致しません (原文 {' '.join(want) or 'なし'} / 訳 {' '.join(got) or 'なし'})")

    if text == source:
        r.warnings.append("原文と同じです")
    elif kind != CODE and len(text) > len(source) * 3 + 20:
        r.warnings.append("原文より極端に長い訳です")
    return r


def _check_noun(r: Result, source: str, lines: list[str], expected_lines: int | None) -> None:
    src = source.split("\n")
    allowed = {len(src)}
    if expected_lines:
        allowed.add(expected_lines)
    if len(lines) not in allowed:
        r.errors.append(f"行数が違います (必要 {' または '.join(map(str, sorted(allowed)))} / 訳 {len(lines)})")
        return
    enums = enum_positions(src)
    for i, line in enumerate(lines):
        if i in enums:
            if line not in enums[i]:
                r.errors.append(f"{i + 1}行目は {' / '.join(enums[i])} のいずれかにしてください (訳: {line!r})")
        elif not line.strip() and i < len(src) and src[i].strip():
            r.errors.append(f"{i + 1}行目が空です")
