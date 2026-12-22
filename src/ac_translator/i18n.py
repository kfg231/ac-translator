"""画面とメッセージの言語切り替え。日本語の原文をキーにして英語を引く。

`T("…{0}…").format(x)` で使う。モジュールの定数は `N_()` で印を付け、表示するときに `T()` を通す。
"""

from __future__ import annotations

import locale
import os

from .i18n_en import EN

JA = "ja"
ENGLISH = "en"
AUTO = "auto"

_language = JA


def system_language() -> str:
    """Windows の表示言語が日本語なら ja、それ以外は en。"""
    try:
        import ctypes

        return JA if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x11 else ENGLISH
    except (AttributeError, OSError):
        return JA if (locale.getlocale()[0] or "").lower().startswith("ja") else ENGLISH


def set_language(choice: str) -> str:
    global _language
    choice = os.environ.get("ACTRANSLATOR_LANG") or choice
    _language = choice if choice in (JA, ENGLISH) else system_language()
    return _language


def language() -> str:
    return _language


def T(text: str) -> str:
    return EN.get(text, text) if _language == ENGLISH else text


def N_(text: str) -> str:
    """定数の定義に使う印。ここでは訳さない。"""
    return text
