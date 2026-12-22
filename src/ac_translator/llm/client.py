"""OpenAI互換 / Anthropic互換の最小クライアント。"""

from __future__ import annotations

import json
import re
import threading
import unicodedata

import httpx
from ..i18n import N_, T
from .limiter import Limiter

OPENAI = "openai"
ANTHROPIC = "anthropic"
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_MAX_TOKENS = 16000
RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status

    @property
    def fatal(self) -> bool:
        """接続設定の誤りなど、続けても直らないもの。"""
        return self.status in (400, 401, 402, 403, 404)


class Truncated(LLMError):
    """出力が上限で打ち切られた。"""


class Cancelled(Exception):
    pass


_LOCAL_HOST = re.compile(
    r"(localhost|127(\.\d+){3}|0\.0\.0\.0|10(\.\d+){3}|192\.168(\.\d+){2}|172\.(1[6-9]|2\d|3[01])(\.\d+){2}"
    r"|\[::1\]|[^/:]+\.local)(:\d+)?"
)
_VERSION = r"v\d+[a-z]*"


def normalize_base_url(url: str) -> str:
    """貼り付けや入力の揺れを吸収して、末尾がバージョン付きの Base URL にする。"""
    url = unicodedata.normalize("NFKC", url)  # 全角の英数字と記号
    url = re.sub(r"\s+", "", url).replace("\\", "/")
    url = url.strip("\"'`<>()「」“”‘’、。,.;")
    url = re.split(r"[?#]", url)[0]
    if not url:
        return ""
    # "https//" "http:/" のような打ち間違いも直す
    url = re.sub(r"^(https?)(?::/*|//+)", lambda m: m[1].lower() + "://", url, flags=re.I)
    scheme, sep, rest = url.partition("://")
    if not sep:
        scheme, rest = "", url.lstrip("/")
    host, _, path = rest.partition("/")
    host = host.lower()
    scheme = scheme or ("http" if _LOCAL_HOST.fullmatch(host) else "https")
    path = re.sub(r"/{2,}", "/", "/" + path).rstrip("/")
    if host.endswith(":11434"):  # Ollama の独自APIのURLは、OpenAI 互換の /v1 に直す
        path = re.sub(r"^/api(/(chat|generate|tags))?$", "", path, flags=re.I)
    # エンドポイントまで貼り付けた場合は取り除く
    path = re.sub(r"(/(chat/completions|completions|messages|responses|embeddings|models))+$", "", path, flags=re.I)
    path = re.sub(rf"(/{_VERSION})/chat$", r"\1", path, flags=re.I)
    path = re.sub(rf"/{_VERSION}(?=/|$)", lambda m: m[0].lower(), path, flags=re.I)
    path = re.sub(rf"(/{_VERSION})(\1)+(?=/|$)", r"\1", path)  # /v1/v1
    if not re.search(rf"/{_VERSION}(/|$)", path):
        path += "/v1"
    return f"{scheme}://{host}{path}"


# アプリが組み立てる項目。上書きされると翻訳できなくなる
RESERVED_KEYS = ("model", "messages", "system", "stream")
# よくある json の英語メッセージは、直し方が分かる言葉にする
_JSON_ERRORS = {
    "Expecting property name enclosed in double quotes": N_('キーは " で囲んでください(末尾の余分な , も確認してください)'),
    "Illegal trailing comma before end of object": N_("末尾に余分な , があります"),
    "Illegal trailing comma before end of array": N_("末尾に余分な , があります"),
    "Expecting value": N_("値がないか、書き方が誤っています"),
    "Expecting ',' delimiter": N_(", がないか、かっこが閉じていません"),
    "Expecting ':' delimiter": N_(": がありません"),
    "Unterminated string starting at": N_('文字列の " が閉じていません'),
    "Extra data": N_("かっこの後ろに余分な文字があります"),
}


def parse_extra_body(text: str) -> dict:
    """リクエストに足す JSON を読む。外側の {} は省略できる。誤りは LLMError(行と列つき)。"""
    if not text.strip():
        return {}
    wrapped = not text.lstrip().startswith("{")
    source = "{" + text + "\n}" if wrapped else text

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise LLMError(T("キー {0} が重複しています").format(key))
            result[key] = value
        return result

    def constant(name):
        raise LLMError(T("{0} は JSON では使えません").format(name))

    try:
        data = json.loads(source, object_pairs_hook=pairs, parse_constant=constant)
    except json.JSONDecodeError as e:
        # 補った {} の分を引いて、入力欄での位置にする
        pos = min(max(e.pos - wrapped, 0), len(text))
        line = text.count("\n", 0, pos) + 1
        column = pos - text.rfind("\n", 0, pos)
        message = T(_JSON_ERRORS[e.msg]) if e.msg in _JSON_ERRORS else e.msg
        raise LLMError(T("{0} 行 {1} 列: {2}").format(line, column, message)) from None
    if not isinstance(data, dict):
        raise LLMError(T("{ } で囲んだオブジェクトで書いてください"))
    reserved = [k for k in RESERVED_KEYS if k in data]
    if reserved:
        raise LLMError(T("次のキーはアプリが使うので指定できません: {0}").format(", ".join(reserved)))
    return data


class Client:
    def __init__(
        self,
        provider: str,
        base_url: str,
        api_key: str,
        model: str = "",
        transport: httpx.BaseTransport | None = None,
        attempts: int = 5,
        backoff: float = 1.0,
        cancel: threading.Event | None = None,
        limiter: Limiter | None = None,
        extra_body: str = "",
    ):
        if provider not in (OPENAI, ANTHROPIC):
            raise LLMError(T("未対応の接続方式です: {0}").format(provider))
        self.provider = provider
        self.base_url = normalize_base_url(base_url)
        if not self.base_url.startswith(("http://", "https://")):
            raise LLMError(T("Base URL は http:// か https:// で始めてください"))
        self.model = model
        try:
            self.extra_body = parse_extra_body(extra_body)
        except LLMError as e:
            raise LLMError(T("追加の JSON に誤りがあります: {0}").format(e)) from None
        self.attempts = attempts
        self.backoff = backoff
        self.cancel = cancel or threading.Event()
        self.limiter = limiter
        self._key = api_key.strip()
        headers = {}
        if provider == ANTHROPIC:
            headers["anthropic-version"] = ANTHROPIC_VERSION
            if self._key:
                headers["x-api-key"] = self._key
        elif self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        self._http = httpx.Client(headers=headers, timeout=httpx.Timeout(600, connect=20), transport=transport)

    def close(self) -> None:
        self._http.close()

    def _redact(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def _request(self, method: str, path: str, **kwargs) -> dict:
        url = self.base_url + path
        for attempt in range(1, self.attempts + 1):
            if self.cancel.is_set():
                raise Cancelled
            delay = self.backoff * 2 ** (attempt - 1)
            try:
                r = self._send(method, url, **kwargs)
            except httpx.HTTPError as e:
                error = LLMError(self._redact(T("通信に失敗しました: {0}: {1}").format(type(e).__name__, e)))
            else:
                if r.is_success:
                    try:
                        data = r.json()
                    except ValueError:
                        raise LLMError(T("応答が JSON ではありません。Base URL を確認してください"), 404) from None
                    if not isinstance(data, dict):
                        raise LLMError(T("想定外の応答です"))
                    return data
                error = LLMError(self._redact(f"HTTP {r.status_code}: {r.text[:500]}"), r.status_code)
                if r.status_code not in RETRY_STATUS:
                    raise error
                try:
                    delay = max(delay, float(r.headers.get("retry-after", "")))
                except ValueError:
                    pass
            if attempt == self.attempts:
                raise error
            if self.cancel.wait(min(delay, 60)):
                raise Cancelled
        raise AssertionError("unreachable")

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        """再送も1回として数え、RPM の枠を取ってから送る。"""
        if self.limiter is None:
            return self._http.request(method, url, **kwargs)
        with self.limiter.slot(self.cancel) as granted:
            if not granted:
                raise Cancelled
            return self._http.request(method, url, **kwargs)

    def list_models(self) -> list[str]:
        ids: list[str] = []
        params: dict = {"limit": 1000} if self.provider == ANTHROPIC else {}
        for _ in range(20):
            data = self._request("GET", "/models", params=params)
            items = data.get("data") or data.get("models") or []
            ids += [m["id"] for m in items if isinstance(m, dict) and m.get("id")]
            if not (self.provider == ANTHROPIC and data.get("has_more") and data.get("last_id")):
                break
            params["after_id"] = data["last_id"]
        return sorted(set(ids))

    def complete(self, system: str, user: str) -> str:
        if not self.model:
            raise LLMError(T("モデルが選ばれていません"), 400)
        messages = [{"role": "user", "content": user}]
        try:
            if self.provider == ANTHROPIC:
                body = {"model": self.model, "max_tokens": ANTHROPIC_MAX_TOKENS, "system": system, "messages": messages}
                body.update(self.extra_body)
                data = self._request("POST", "/messages", json=body)
                reason = data.get("stop_reason")
                text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
                if reason == "max_tokens":
                    raise Truncated(T("出力が上限で打ち切られました"))
                if reason == "refusal":
                    raise LLMError(T("モデルが応答を拒否しました"))
            else:
                body = {"model": self.model, "messages": [{"role": "system", "content": system}, *messages]}
                body.update(self.extra_body)
                data = self._request("POST", "/chat/completions", json=body)
                choice = data["choices"][0]
                if choice.get("finish_reason") == "length":
                    raise Truncated(T("出力が上限で打ち切られました"))
                text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError):
            raise LLMError(T("応答の形式が想定と違います。接続方式を確認してください")) from None
        return text

    def test(self) -> str:
        """モデルを指定していれば短い応答を1回もらって確認する。"""
        if not self.model:
            return T("接続できました。モデル {0} 件").format(len(self.list_models()))
        reply = self.complete("Reply briefly.", "Say OK.")
        return T("接続できました。応答: {0!r}").format(reply.strip()[:40])
