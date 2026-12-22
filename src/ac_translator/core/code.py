"""コード項目(C風スクリプト)の字句解析。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from ..i18n import T

_TOKEN = re.compile(
    r"""
    (?P<comment>//[^\n]*|/\*.*?\*/)
  | (?P<string>L?"(?:\\.|[^"\\\n])*")
  | (?P<char>L?'(?:\\.|[^'\\\n])*')
  | (?P<ident>[^\W\d]\w*)
  | (?P<number>\d+)
  | (?P<space>\s+)
  | (?P<punct>.)
    """,
    re.VERBOSE | re.DOTALL,
)

CONTROL = ("if", "else", "for", "while", "do", "switch", "case", "return", "break", "continue", "goto")
_STATEMENT_CALL = re.compile(r"^(?:StrAdd|IntAdd|YearAdd|Param\w+)$")
_BUILTINS = {"StrAdd", "StrCap", "StrLower", "StrEqual", "StrLength", "IntAdd", "IntAbs"}


@dataclass
class Token:
    kind: str
    text: str
    start: int
    end: int


def tokenize(source: str) -> list[Token]:
    return [Token(m.lastgroup or "punct", m.group(), m.start(), m.end()) for m in _TOKEN.finditer(source)]


def significant(source: str) -> list[Token]:
    return [t for t in tokenize(source) if t.kind not in ("space", "comment")]


def string_literals(source: str) -> list[Token]:
    return [t for t in tokenize(source) if t.kind == "string"]


def literal_body(token_text: str) -> str:
    return token_text[token_text.index('"') + 1 : -1]


def escape_body(text: str) -> str:
    """訳文を文字列リテラルの中身として安全にする。"""
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text) and text[i + 1] in 'n\\"t':
            out.append(text[i : i + 2])
            i += 2
            continue
        out.append({"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": ""}.get(c, c))
        i += 1
    return "".join(out)


def replace_strings(source: str, replacements: dict[int, str]) -> str:
    """n番目の文字列リテラルの中身を差し替える。コードは変えない。"""
    literals = string_literals(source)
    out = source
    for index in sorted(replacements, reverse=True):
        t = literals[index]
        prefix = "L" if t.text.startswith("L") else ""
        out = out[: t.start] + f'{prefix}"{escape_body(replacements[index])}"' + out[t.end :]
    return out


def declarations(tokens: list[Token]) -> list[tuple[str, str]]:
    out = []
    for i, t in enumerate(tokens[:-2]):
        if t.kind == "ident" and t.text.startswith("Param") and tokens[i + 1].text == "(":
            out.append((t.text, tokens[i + 2].text))
    return out


def bracket_error(tokens: list[Token]) -> str | None:
    pairs = {")": "(", "}": "{", "]": "["}
    stack: list[str] = []
    for t in tokens:
        if t.kind != "punct":
            continue
        if t.text in ('"', "'"):
            return T("引用符が閉じていません")
        if t.text in pairs.values():
            stack.append(t.text)
        elif t.text in pairs:
            if not stack or stack.pop() != pairs[t.text]:
                return T("対応する開き括弧のない '{0}' があります").format(t.text)
    if stack:
        return T("'{0}' が閉じていません").format(stack[-1])
    return None


def missing_semicolon(tokens: list[Token]) -> str | None:
    for i, t in enumerate(tokens):
        if t.kind != "ident" or not _STATEMENT_CALL.match(t.text):
            continue
        depth = 0
        for j in range(i + 1, len(tokens)):
            if tokens[j].text == "(":
                depth += 1
            elif tokens[j].text == ")":
                depth -= 1
                if depth == 0:
                    if j + 1 >= len(tokens) or tokens[j + 1].text != ";":
                        return T("{0}(...) の後に ';' がありません").format(t.text)
                    break
    return None


def header_identifiers(header: str) -> set[str]:
    """Language.h で定義される関数名と定数名。"""
    names = set(re.findall(r"^\s*#define\s+(\w+)", header, re.MULTILINE))
    names |= set(re.findall(r"^[\w \t\*]+?\b(\w+)\s*\([^;{)]*\)\s*\{", header, re.MULTILINE))
    return names


def check(source: str, text: str, header_ids: set[str]) -> list[str]:
    errors: list[str] = []
    src, out = significant(source), significant(text)

    err = bracket_error(out)
    if err:
        errors.append(err)

    if declarations(src) != declarations(out):
        want = ", ".join(f"{f}({v})" for f, v in declarations(src)) or T("なし")
        errors.append(T("Param 宣言は内容も順序も原文のままにしてください (原文: {0})").format(want))

    src_ids = {t.text for t in src if t.kind == "ident"}
    out_ids = {t.text for t in out if t.kind == "ident"}
    # 文字列の外の L は接頭辞ではなく識別子として現れる
    unknown = out_ids - src_ids - header_ids - _BUILTINS
    if unknown:
        errors.append(T("使えない識別子があります: ") + ", ".join(sorted(unknown)))

    declared = {v for _, v in declarations(src)}
    count = {}
    for t in src:
        if t.kind == "ident":
            count[t.text] = count.get(t.text, 0) + 1
    functions = {src[i].text for i in range(len(src) - 1) if src[i].kind == "ident" and src[i + 1].text == "("}
    used = {
        name
        for name, n in count.items()
        if name not in functions
        and name not in header_ids
        and name not in CONTROL
        and (name not in declared or n > 1)
    }
    # 宣言だけ残して使わないのも欠落とみなす
    out_count = {}
    for t in out:
        if t.kind == "ident":
            out_count[t.text] = out_count.get(t.text, 0) + 1
    missing = {v for v in used if out_count.get(v, 0) < (2 if v in declared else 1)}
    if missing:
        errors.append(T("原文で使っている変数がありません: ") + ", ".join(sorted(missing)))

    for word in CONTROL:
        a = sum(1 for t in src if t.text == word)
        b = sum(1 for t in out if t.text == word)
        if a != b:
            errors.append(T("'{0}' の数が違います (原文 {1} / 訳 {2})").format(word, a, b))

    src_strings = [t for t in src if t.kind == "string"]
    if src_strings and all(t.text.startswith("L") for t in src_strings):
        if any(t.kind == "string" and not t.text.startswith("L") for t in out):
            errors.append(T("文字列は L\"...\" の形にしてください"))

    err = missing_semicolon(out)
    if err:
        errors.append(err)
    return errors
