"""英語対応の漏れを機械的に確認する。"""

import ast
import re
import string
from pathlib import Path

from ac_translator import i18n
from ac_translator.core.classify import TEXT
from ac_translator.core.validate import validate
from ac_translator.i18n_en import EN

SRC = Path(__file__).parents[1] / "src/ac_translator"
JA = re.compile("[\u3040-\u30ff\u4e00-\u9fff]")
# 言語に関係なくそのまま出すもの
ALWAYS_AS_IS = {"自動 / Auto", "日本語", "表示言語 / Language",
                "表示言語は、次に起動したときに切り替わります。保存して読み込みを押してください。\n"
                'The language changes the next time you start the app. Press "Save and load".'}


def _scan():
    """(訳す対象の文字列, 包み忘れの文字列)"""
    used, bare = set(), []
    for path in SRC.rglob("*.py"):
        if path.name.startswith("i18n"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and isinstance(node.body[0], ast.Expr) \
                    if getattr(node, "body", None) else False:
                skip.add(id(node.body[0].value))
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("T", "N_") and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant):
                    skip.add(id(arg))
                    used.add(arg.value)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
                if JA.search(node.value) and node.value not in ALWAYS_AS_IS:
                    bare.append(f"{path.name}:{node.lineno} {node.value!r}")
    return used, bare


def _fields(text):
    return sorted((name, spec, conv) for _, name, spec, conv in string.Formatter().parse(text) if name is not None)


def test_every_japanese_string_has_english():
    used, bare = _scan()
    assert bare == []
    assert sorted(used - EN.keys()) == []
    assert sorted(EN.keys() - used) == []


def test_placeholders_match():
    for ja, en in EN.items():
        assert not JA.search(en), en
        if "<iso>" not in ja:
            assert _fields(ja) == _fields(en), ja


def test_switch_language(monkeypatch):
    monkeypatch.delenv("ACTRANSLATOR_LANG", raising=False)
    try:
        assert i18n.set_language("en") == "en"
        assert validate(TEXT, "a", " ").errors == ["The translation is empty"]
        assert i18n.set_language("ja") == "ja"
        assert validate(TEXT, "a", " ").errors == ["訳が空です"]
        assert i18n.set_language("auto") in ("ja", "en")
    finally:
        i18n.set_language("ja")
