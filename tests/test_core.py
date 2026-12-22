import hashlib

import pytest

from ac_translator.core import apply, snapshot
from ac_translator.core.classify import CODE as K_CODE
from ac_translator.core.classify import EMPTY, NAMES, NOUN, TEXT, classify
from ac_translator.core.code import header_identifiers
from ac_translator.core.loc_file import LocFile
from ac_translator.core.project import Project
from ac_translator.core.validate import validate

from conftest import CODE, ENGLISH, HEADER, loc_bytes

IDS = header_identifiers(HEADER)


@pytest.mark.parametrize(
    "text",
    [
        "#./a\nx",
        "#./a\nx\n",
        "#./a\n\nx  \n\n##./b\n",
        "#./a\r\nx\ny\r\n#./b c/ö\n",
        "preamble\n",
        "",
        "#./a",
    ],
)
def test_roundtrip(text):
    data = loc_bytes(text)
    assert LocFile.parse(data).dumps() == data


def test_classify():
    assert classify("./a", "") == EMPTY
    assert classify("./a/Noun", "NEUTER\nCOUNTABLE\nx\nys") == NOUN
    assert classify("./a/NounScript", "ParamStrArray(v);\nStrAdd(sOut, v[0]);") == K_CODE
    assert classify("./Localization/Name/Male", "Ayu\nArav") == NAMES
    assert classify("./Localization/Name", "Hunting") == TEXT


def test_printf_and_keys():
    assert not validate(TEXT, "Fame: %lu", "名声").ok
    assert not validate(TEXT, "%ls and %u", "%u と %ls").ok
    assert validate(TEXT, "Fame: %lu", "名声: %lu").ok
    assert validate(TEXT, "100% pure", "純度100%").ok
    assert not validate(TEXT, "a", "a\n#./b\nc").ok
    assert not validate(TEXT, "a", "  ").ok


def test_noun():
    src = "NEUTER\nCOUNTABLE\nwild boar\nwild boars"
    assert validate(NOUN, src, "NEUTER\nUNCOUNTABLE\nイノシシ\nイノシシ").ok
    assert not validate(NOUN, src, "中性\nCOUNTABLE\nイノシシ\nイノシシ").ok
    assert not validate(NOUN, src, "NEUTER\nCOUNTABLE\nイノシシ").ok
    assert validate(NOUN, src, "NEUTER\nCOUNTABLE\nイノシシ", expected_lines=3).ok


def test_code_accepts_reorder():
    text = """ParamStr(sName);
ParamStrArray(vNoun);
if( sName != 0 )
{
\tStrAdd( sOut, sName );
}
else
{
\tStrAdd( sOut, Word( vNoun, SINGULAR ) );
}
StrAdd( sOut, L"が部族を去りました" );"""
    assert validate(K_CODE, CODE, text, IDS).errors == []


@pytest.mark.parametrize(
    "broken",
    [
        CODE + "}",
        CODE.replace('tribe"', "tribe"),
        CODE.replace("ParamStr(sName);\n", ""),
        CODE.replace("vNoun, SINGULAR", "vNoun, 単数"),
        CODE.replace("sName != 0", "vNoun != 0").replace("sOut, sName", 'sOut, L"x"'),
        CODE.replace('L" has', '" has'),
        CODE.replace("else\n", ""),
        CODE.replace("sName );", "sName )"),
        CODE.replace("Word( vNoun", "Plural( vNoun"),
    ],
)
def test_code_rejects(broken):
    assert not validate(K_CODE, CODE, broken, IDS).ok


def _project(dirs, store):
    return Project(*dirs, store).load()


def _by_key(p):
    return {i.key: i for i in p.items}


def test_project_states(dirs, store):
    p = _project(dirs, store)
    items = _by_key(p)
    assert p.language.iso == "ja" and p.version == "1.0.0" and len(p.sources) == 1
    assert items["./Fame"].state == "untranslated"
    assert items["./Empty"].state == "empty"
    assert items["./Left/Text"].kind == K_CODE


def test_apply_restore(dirs, store):
    game, mod = dirs
    target = mod / "Ancient/GUI/Index.ja.loc"
    original = target.read_bytes()
    p = _project(dirs, store)
    items = _by_key(p)
    p.set_translation(items["./Fame"], "名声: %lu")
    p.set_translation(items["./Last"], "こんにちは")
    assert not p.set_translation(items["./Boar/Noun"], "中性\nCOUNTABLE\na\nb").ok

    result = apply.apply_translations(p, p.items)
    assert (result.applied, result.files, result.failed) == (2, 1, [])
    expected = original.decode("utf-16")
    expected = expected.replace("##./Fame\nFame achieved: %lu", "#./Fame\n名声: %lu")
    expected = expected.replace("##./Last\nHello", "#./Last\nこんにちは")
    assert target.read_bytes().decode("utf-16") == expected

    again = _by_key(_project(dirs, store))
    assert again["./Fame"].state == "translated"
    assert again["./Boar/Noun"].state == "review"

    apply.restore(p, result.backup)
    assert target.read_bytes() == original
    # 訳は残るので、訳し直さずに再適用できる
    restored = _by_key(_project(dirs, store))["./Fame"]
    assert (restored.state, restored.text) == ("pending", "名声: %lu")


def test_external_change_is_not_overwritten(dirs, store):
    p = _project(dirs, store)
    target = dirs[1] / "Ancient/GUI/Index.ja.loc"
    p.set_translation(_by_key(p)["./Fame"], "名声: %lu")
    changed = target.read_bytes() + "!".encode("utf-16-le")
    target.write_bytes(changed)
    result = apply.apply_translations(p, p.items)
    assert result.conflicts == ["GUI/Index"] and target.read_bytes() == changed
    assert apply.apply_translations(p, p.items, force=True).applied == 1
    assert "Hello!" in target.read_bytes().decode("utf-16")


def test_update_flow(dirs, store):
    game, mod = dirs
    old, created = snapshot.save_snapshot(game)
    assert created and not snapshot.save_snapshot(game)[1]
    p = _project(dirs, store)
    p.set_translation(_by_key(p)["./Fame"], "名声: %lu")
    p.set_translation(_by_key(p)["./Last"], "こんにちは")
    apply.apply_translations(p, p.items)

    english = ENGLISH.replace("Fame achieved", "Total fame").replace("#./Last\nHello", "#./New\nfresh words")
    (game / "GUI/Index.en.loc").write_bytes(loc_bytes(english))
    new, created = snapshot.save_snapshot(game)
    assert created and new.name == "1.0.0_2"
    changes = {(c.key, c.kind) for c in snapshot.diff(old, new)}
    assert changes == {("./Fame", "changed"), ("./New", "added"), ("./Last", "removed")}

    p = _project(dirs, store)
    assert _by_key(p)["./Fame"].state == "outdated"
    assert _by_key(p)["./New"].state == "new"
    assert [d[1] for d in p.deleted] == ["./Last"]

    p.set_translation(_by_key(p)["./New"], "新しい言葉")
    assert apply.apply_translations(p, p.items).applied == 1
    assert apply.remove_deleted(p, [("GUI/Index", "./Last")]).applied == 1
    doc = LocFile.load(mod / "Ancient/GUI/Index.ja.loc")
    assert [e.key for e in doc.entries] == ["./Fame", "./Boar/Noun", "./Left/Text", "./Empty", "./New"]
    assert doc.get("./New").text == "新しい言葉"


def test_new_file_is_created_and_removed_by_restore(dirs, store):
    game, mod = dirs
    (game / "GUI/New.en.loc").write_bytes(loc_bytes("#./a\nA\n#./b\nB"))
    p = _project(dirs, store)
    item = next(i for i in p.items if i.file == "GUI/New" and i.key == "./b")
    p.set_translation(item, "ビー")
    result = apply.apply_translations(p, [item])
    target = mod / "Ancient/GUI/New.ja.loc"
    assert target.read_bytes() == loc_bytes("##./a\nA\n#./b\nビー")
    apply.restore(p, result.backup)
    assert not target.exists()


def test_eol_only_change(dirs):
    game, _ = dirs
    old, _ = snapshot.save_snapshot(game)
    (game / "GUI/Index.en.loc").write_bytes(loc_bytes(ENGLISH.replace("wild boar\n", "wild boar\r\n")))
    assert [(c.key, c.kind) for c in snapshot.diff(old, snapshot.read_current(game))] == [("./Boar/Noun", "eol")]


def test_ug_import(dirs, tmp_path):
    game, _ = dirs
    data = (game / "GUI/Index.en.loc").read_bytes()
    md5 = lambda b: hashlib.md5(b).hexdigest().upper()
    lines = ["\\GUI\\Index.en.loc", md5(data)]
    for e in LocFile.parse(data).entries:
        lines += [e.key, md5(e.value.replace("\n", "").encode())]
    lines += ["./Gone", md5(b"x")]
    path = tmp_path / "Ancient_Cities_0.9"
    path.write_bytes("\r\n".join(lines).encode("utf-8"))
    old = snapshot.import_ug(path)
    assert old.version == "0.9"
    assert snapshot.diff(old, snapshot.read_current(game)) == []

    (game / "GUI/Index.en.loc").write_bytes(loc_bytes(ENGLISH.replace("Hello", "Hi")))
    changes = [(c.key, c.kind) for c in snapshot.diff(old, snapshot.read_current(game))]
    assert changes == [("./Last", "changed"), ("./Gone", "removed")]
