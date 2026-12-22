"""項目の種別判定。"""

from __future__ import annotations

import re
from ..i18n import N_

TEXT = "text"
CODE = "code"
NOUN = "noun"
NAMES = "names"
EMPTY = "empty"

KIND_LABELS = {TEXT: N_("通常文"), CODE: N_("コード"), NOUN: N_("名詞"), NAMES: N_("人名"), EMPTY: N_("空")}

GENDERS = ("MASCULINE", "FEMININE", "NEUTER")
COUNTABILITY = ("COUNTABLE", "UNCOUNTABLE")

_CODE = re.compile(r"\b(?:ParamStr|ParamStrArray|ParamInt|StrAdd)\b")


def classify(key: str, value: str) -> str:
    if not value.strip():
        return EMPTY
    if _CODE.search(value):
        return CODE
    parts = key.split("/")
    if parts[-1].endswith("Noun"):
        return NOUN
    if "Name" in parts:
        lines = [ln.strip() for ln in value.split("\n") if ln.strip()]
        if parts[-1] in ("Female", "Male") or (len(lines) >= 5 and all(" " not in ln for ln in lines)):
            return NAMES
    return TEXT


def enum_positions(source_lines: list[str]) -> dict[int, tuple[str, ...]]:
    """名詞レコードで列挙値を持つ行の位置と許可値。"""
    out: dict[int, tuple[str, ...]] = {}
    if source_lines and source_lines[0].strip() in GENDERS:
        out[0] = GENDERS
        if len(source_lines) > 1 and source_lines[1].strip() in COUNTABILITY:
            out[1] = COUNTABILITY
    return out
