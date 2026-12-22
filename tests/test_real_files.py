"""実ファイルを使う読み取り専用の確認。ゲームがない環境ではスキップする。"""

import pytest

from ac_translator.core.classify import classify
from ac_translator.core.code import header_identifiers
from ac_translator.core.loc_file import LocFile
from ac_translator.core.project import find_game_dir, find_language_mods, read_text_auto, source_files
from ac_translator.core.validate import validate

GAME = find_game_dir()
pytestmark = pytest.mark.skipif(GAME is None, reason="Ancient Cities がインストールされていない")


def test_roundtrip_all():
    roots = [GAME, *find_language_mods()]
    count = 0
    for root in roots:
        for path in root.rglob("*.loc"):
            data = path.read_bytes()
            assert LocFile.parse(data).dumps() == data, path
            count += 1
    assert count > 500


def _ids():
    return header_identifiers(read_text_auto(GAME / "Language/en/Language.h"))


def test_english_has_no_false_positives():
    ids = _ids()
    bad = []
    for rel, path in source_files(GAME).items():
        for e in LocFile.load(path).entries:
            r = validate(classify(e.key, e.text), e.text, e.text, ids)
            if r.errors:
                bad.append((rel, e.key, r.errors))
    assert bad == []


def _official_errors(name, iso):
    ids = _ids()
    out = []
    mod = GAME / "Mod" / name / "Ancient"
    for rel, path in source_files(GAME).items():
        target = mod / f"{rel}.{iso}.loc"
        if not target.is_file():
            continue
        tr = LocFile.load(target).by_key()
        for e in LocFile.load(path).entries:
            t = tr.get(e.key)
            if t and t.marker == "#" and e.text.strip():
                for err in validate(classify(e.key, e.text), e.text, t.text, ids).errors:
                    out.append((rel, e.key, err))
    return out


def test_detects_known_problems_in_official_translations():
    zh = _official_errors("Chinese", "zh")
    assert any("中性" in err for _, _, err in zh)
    it = _official_errors("Italian", "it")
    assert any("DamageCrop" in rel and "}" in err for rel, _, err in it)
