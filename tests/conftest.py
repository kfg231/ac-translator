import codecs

import pytest

from ac_translator.core.store import Store


def loc_bytes(text: str) -> bytes:
    return codecs.BOM_UTF16_LE + text.encode("utf-16-le")


HEADER = """#define NEUTER 0
#define SINGULAR 2
#define PLURAL 3
#define VERB_GERUND 0
int WordCount( const wchar_t** vNoun )
{
}
const wchar_t* Word( const wchar_t** vNoun, int nForm )
{
}
const wchar_t* WordArticleIndefinite( const wchar_t** vNoun )
{
}
"""

CODE = """ParamStr(sName);
ParamStrArray(vNoun);
if( sName != 0 )
{
\tStrAdd( sOut, sName );
}
else
{
\tStrAdd( sOut, WordArticleIndefinite( vNoun ) );
\tStrAdd( sOut, Word( vNoun, SINGULAR ) );
}
StrAdd( sOut, L" has left the tribe" );"""

ENGLISH = (
    "#./Fame\nFame achieved: %lu\n"
    "#./Boar/Noun\nNEUTER\nCOUNTABLE\nwild boar\nwild boars\n"
    f"#./Left/Text\n{CODE}\n"
    "#./Empty\n\n"
    "#./Last\nHello"
)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("ACTRANSLATOR_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def dirs(tmp_path):
    """小さなゲームと翻訳mod。"""
    game, mod = tmp_path / "game", tmp_path / "mod"
    (game / "GUI").mkdir(parents=True)
    (game / "version.txt").write_text("1.0.0\nhash\n")
    (game / "Language/en").mkdir(parents=True)
    (game / "Language/en/Language.h").write_text(HEADER)
    (game / "GUI/Index.en.loc").write_bytes(loc_bytes(ENGLISH))
    (game / "Mod/Sample").mkdir(parents=True)
    (game / "Mod/Sample/x.en.loc").write_bytes(loc_bytes("#./x\ny"))

    (mod / "Ancient/Language/ja").mkdir(parents=True)
    (mod / "Index.art").write_bytes(loc_bytes('String:\n{\n\tName:"Type"\n\tValue:"Language"\n}\n'))
    (mod / "Ancient/Language/ja/Index.art").write_bytes(
        loc_bytes('Language:\n{\n\tName:"Definition"\n\tLanguage:"日本語"\n\tIso:"ja"\n}\n')
    )
    (mod / "Ancient/GUI").mkdir(parents=True)
    (mod / "Ancient/GUI/Index.ja.loc").write_bytes(loc_bytes(ENGLISH.replace("#./", "##./")))
    return game, mod


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    yield s
    s.close()
