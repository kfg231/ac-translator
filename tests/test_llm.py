"""模擬サーバー(httpx.MockTransport)での確認。"""

import json
import threading

import httpx
import pytest

from ac_translator.core.project import Item, Project
from ac_translator.llm.client import Client, LLMError, normalize_base_url, parse_extra_body
from ac_translator.llm.limiter import Limiter
from ac_translator.llm.translate import Translator, context_of, place_of

from conftest import CODE

GOOD = {
    "Fame achieved: %lu": "名声: %lu",
    "Hello": "こんにちは",
    "NEUTER\nCOUNTABLE\nwild boar\nwild boars": "NEUTER\nCOUNTABLE\nイノシシ\nイノシシ",
    CODE: CODE.replace('L" has left the tribe"', 'L"が部族を去りました"'),
}


class Server:
    """provider ごとの形式で応答する。reply(item, n) が訳を返し、None なら ID を欠く。"""

    def __init__(self, provider, reply=None, statuses=(), stop=None):
        self.provider = provider
        self.reply = reply or (lambda item, n: GOOD.get(item.get("text") or item.get("source")))
        self.statuses = list(statuses)
        self.stop = stop
        self.requests = []
        self.items = []

    def __call__(self, request):
        self.requests.append(request)
        if self.statuses:
            status = self.statuses.pop(0)
            return httpx.Response(status, text="secret-key rejected", headers={"retry-after": "0"})
        if request.url.path == "/v1/models":
            if self.provider == "anthropic" and not request.url.params.get("after_id"):
                return httpx.Response(200, json={"data": [{"id": "b"}], "has_more": True, "last_id": "b"})
            return httpx.Response(200, json={"data": [{"id": "a"}], "has_more": False})
        body = json.loads(request.content)
        user = body["messages"][-1]["content"]
        items = json.loads(user[user.index('{\n "items"') :])["items"]
        self.items.append(items)
        answer = {}
        for item in items:
            value = self.reply(item, len(self.items))
            if value is not None:
                answer[item["id"]] = value
        text = "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
        if self.provider == "anthropic":
            content = [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}]
            return httpx.Response(200, json={"content": content, "stop_reason": self.stop or "end_turn"})
        choice = {"message": {"content": text}, "finish_reason": self.stop or "stop"}
        return httpx.Response(200, json={"choices": [choice]})


def make(server, **kw):
    return Client(
        server.provider, "http://test.local", "secret-key", "m", transport=httpx.MockTransport(server), backoff=0, **kw
    )


def run(dirs, store, server, **kw):
    project = Project(*dirs, store).load()
    summary = Translator(project, make(server), concurrency=2, **kw).run(project.items)
    return project, summary, {i.key: i for i in project.items}


def test_base_url():
    assert normalize_base_url("https://x.ai/") == "https://x.ai/v1"
    assert normalize_base_url("https://x.ai/v1/chat/completions") == "https://x.ai/v1"
    assert normalize_base_url("https://g.co/v1beta/openai") == "https://g.co/v1beta/openai"


@pytest.mark.parametrize("given,expected", [
    ("", ""),
    ("  ", ""),
    ("api.openai.com", "https://api.openai.com/v1"),
    ("API.OpenAI.com/V1/", "https://api.openai.com/v1"),
    ("HTTPS://api.openai.com/v1", "https://api.openai.com/v1"),
    ("https//api.openai.com", "https://api.openai.com/v1"),
    ("http:/x.ai", "http://x.ai/v1"),
    ("ｈｔｔｐｓ：／／ｘ．ａｉ／ｖ１　", "https://x.ai/v1"),
    ('"https://x.ai/v1"', "https://x.ai/v1"),
    ("<https://x.ai/v1>。", "https://x.ai/v1"),
    ("https:\\\\x.ai\\v1", "https://x.ai/v1"),
    ("https://x.ai//v1//models/", "https://x.ai/v1"),
    ("https://x.ai/v1/v1", "https://x.ai/v1"),
    ("https://x.ai/v1/chat", "https://x.ai/v1"),
    ("https://x.ai/v1/responses?a=1#b", "https://x.ai/v1"),
    ("https://openrouter.ai/api", "https://openrouter.ai/api/v1"),
    ("https://g.co/v1beta/openai/chat/completions", "https://g.co/v1beta/openai"),
    ("localhost:1234", "http://localhost:1234/v1"),
    ("192.168.0.5:8000/v1", "http://192.168.0.5:8000/v1"),
    ("http://localhost:11434/api/chat", "http://localhost:11434/v1"),
    ("https://httpbin.org", "https://httpbin.org/v1"),
    ("httpbin.org", "https://httpbin.org/v1"),
    ("ftp://x.ai", "ftp://x.ai/v1"),
])
def test_base_url_variants(given, expected):
    assert normalize_base_url(given) == expected
    assert normalize_base_url(expected) == expected


@pytest.mark.parametrize("provider,expected", [("openai", ["a"]), ("anthropic", ["a", "b"])])
def test_models_and_auth(provider, expected):
    server = Server(provider)
    assert make(server).list_models() == expected
    headers = server.requests[0].headers
    if provider == "openai":
        assert headers["authorization"] == "Bearer secret-key"
    else:
        assert headers["x-api-key"] == "secret-key" and headers["anthropic-version"]


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_translate_all(dirs, store, provider):
    server = Server(provider)
    _, summary, items = run(dirs, store, server)
    assert (summary.done, summary.review, summary.failed) == (4, 0, 0)
    assert items["./Left/Text"].state == "pending"
    # 名詞を先に訳して用語集にする
    assert server.items[0][0]["type"] == "noun"


def test_context_only_for_short_text(dirs, store):
    server = Server("openai")
    run(dirs, store, server)
    sent = {i["text"]: i for batch in server.items for i in batch}
    assert sent["Hello"]["context"] == "GUI/Index ./Last"
    assert sent["NEUTER\nCOUNTABLE\nwild boar\nwild boars"]["context"] == "GUI/Index ./Boar/Noun"
    assert "context" not in sent[CODE]


def test_context_splits_same_word_by_place():
    def item(file, key, source="Crop"):
        return Item(file, key, "text", source, None)

    a = item("Entity/Attribute/Crop/Index", "./Localization/Name")
    b = item("Entity/Trait/A/Index", "./Localization/Name/00")
    c = item("Entity/Trait/B/Index", "./Localization/Name/01")
    assert place_of(a) != place_of(b) == place_of(c)
    assert context_of(item("x/y", "./z", "one two three four")) == ""


def test_retry_429_and_missing_id(dirs, store):
    def reply(item, n):
        text = item.get("text")
        return None if (text == "Hello" and n < 3) else GOOD.get(text)

    server = Server("openai", reply, statuses=[429, 500])
    _, summary, items = run(dirs, store, server)
    assert summary.done == 4
    assert items["./Last"].text == "こんにちは"
    resent = [b for b in server.items if [i["text"] for i in b] == ["Hello"]]
    assert resent, "欠けた ID だけを再送する"


def test_repair_success_and_failure(dirs, store):
    def reply(item, n):
        source = item.get("source")
        if item.get("text") == "Fame achieved: %lu":
            return "名声"
        if item.get("text") == "Hello":
            return "#壊れた"
        if source == "Fame achieved: %lu":
            assert item["errors"] and item["rejected_translation"] == "名声"
            return "名声: %lu"
        if source == "Hello":
            return "#壊れたまま"
        return GOOD.get(item.get("text"))

    _, summary, items = run(dirs, store, Server("openai", reply))
    assert (summary.done, summary.review) == (3, 1)
    assert items["./Fame"].state == "pending"
    assert items["./Last"].state == "review" and items["./Last"].errors


def test_code_falls_back_to_strings_only(dirs, store):
    def reply(item, n):
        if item["type"] == "code":
            return "StrAdd( sOut, "
        if "script_context" in item:
            return 'は"去った"'
        return GOOD.get(item.get("text"))

    _, summary, items = run(dirs, store, Server("openai", reply))
    item = items["./Left/Text"]
    assert item.state == "pending", item.errors
    assert item.text == CODE.replace('L" has left the tribe"', 'L"は\\"去った\\""')


def test_invalid_json_and_truncation(dirs, store):
    class Bad(Server):
        def __call__(self, request):
            return httpx.Response(200, json={"choices": [{"message": {"content": "no json"}}]})

    _, summary, _ = run(dirs, store, Bad("openai"))
    assert summary.failed == 4 and summary.errors
    _, summary, _ = run(dirs, store, Server("openai", stop="length"))
    assert summary.failed == 4


def test_fatal_error_stops_and_hides_key(dirs, store):
    with pytest.raises(LLMError) as e:
        run(dirs, store, Server("openai", statuses=[401] * 10))
    assert e.value.fatal and "secret-key" not in str(e.value)


def test_cancel_and_resume(dirs, store):
    project = Project(*dirs, store).load()
    client = make(Server("openai"))
    stop_after_first = lambda done, total: done and client.cancel.set()
    summary = Translator(project, client, concurrency=1, progress=stop_after_first).run(project.items)
    assert summary.cancelled and 0 < summary.done < 4

    # 再起動後は残りだけを送る
    again = Project(*dirs, store).load()
    todo = [i for i in again.items if i.state in ("untranslated", "new")]
    assert len(todo) == 4 - summary.done
    assert Translator(again, make(Server("openai"))).run(todo).done == len(todo)


def test_limiter_lowers_concurrency_near_rpm():
    now = [0.0]
    limiter = Limiter(max_concurrency=4, rpm=20, clock=lambda: now[0])
    seen = []
    for _ in range(20):
        with limiter.slot(threading.Event()) as granted:
            assert granted
        seen.append(limiter.limit())
    # 残り4枠(上限の2割)を切ったら下がり、使い切ると 0
    assert seen[:16] == [4] * 16
    assert seen[16:] == [3, 2, 1, 0]
    now[0] = 60.0
    assert limiter.limit() == 4


def test_limiter_never_exceeds_max_and_cancels():
    limiter = Limiter(max_concurrency=2, rpm=1000)
    assert limiter.limit() == 2
    limiter.configure(2, 1)
    cancel = threading.Event()
    with limiter.slot(cancel) as first:
        assert first
    cancel.set()
    with limiter.slot(cancel) as second:
        assert not second


def test_batch_size_and_fresh_glossary(dirs, store):
    server = Server("openai")
    project, _, _ = run(dirs, store, server, batch_size=1)
    assert all(len(items) == 1 for items in server.items)

    again = Server("openai")
    Translator(project, make(again), batch_size=1).run(project.items, fresh=True)
    first = json.loads(again.requests[0].content)["messages"][-1]["content"]
    assert "Glossary:" not in first


def test_long_text_is_never_split(dirs, store):
    project = Project(*dirs, store).load()
    translator = Translator(project, make(Server("openai")), batch_chars=200)
    groups = [[Item("Text/a.loc", str(n), "TEXT", "hello " * n, None)] for n in (10, 100, 10)]
    batches = translator._batches(groups)
    # 上限を超える項目は、切らずに単独で送る
    assert [[g[0].source for g in b] for b in batches] == [[g[0].source] for g in groups]


@pytest.mark.parametrize("text", ['"provider": {"only": ["mistral/contributor"]}', ' {"provider": {"only": ["mistral/contributor"]}} '])
def test_extra_body(text):
    assert parse_extra_body(text) == {"provider": {"only": ["mistral/contributor"]}}


@pytest.mark.parametrize(
    "text, place",
    [
        ('"a": 1,', "1"),
        ('{"a": 1,\n "b" 2}', "2"),
        ('"a": [1, 2', "1"),
        ('"a": 1, "a": 2', "a"),
        ('"a": NaN', "NaN"),
        ('"model": "x"', "model"),
        ("[1]", ""),
    ],
)
def test_extra_body_errors(text, place):
    with pytest.raises(LLMError) as e:
        parse_extra_body(text)
    assert place in str(e.value)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_extra_body_is_sent(provider):
    server = Server(provider)
    client = make(server, extra_body='"provider": {"only": ["x"]}')
    client.complete("s", '{\n "items": []}')
    body = json.loads(server.requests[-1].content)
    assert body["provider"] == {"only": ["x"]} and body["model"] == "m"
