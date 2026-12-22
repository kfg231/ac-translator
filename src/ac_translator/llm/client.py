"""OpenAI互換 / Anthropic互換の最小クライアント。"""

from __future__ import annotations

import re
import threading

import httpx
from ..i18n import T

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


def normalize_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    url = re.sub(r"/(chat/completions|messages|models)$", "", url)
    if url and not re.search(r"/v\d+[a-z]*(/|$)", url):
        url += "/v1"
    return url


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
    ):
        if provider not in (OPENAI, ANTHROPIC):
            raise LLMError(T("未対応の接続方式です: {0}").format(provider))
        self.provider = provider
        self.base_url = normalize_base_url(base_url)
        if not self.base_url.startswith(("http://", "https://")):
            raise LLMError(T("Base URL は http:// か https:// で始めてください"))
        self.model = model
        self.attempts = attempts
        self.backoff = backoff
        self.cancel = cancel or threading.Event()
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
                r = self._http.request(method, url, **kwargs)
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
                data = self._request("POST", "/messages", json=body)
                reason = data.get("stop_reason")
                text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
                if reason == "max_tokens":
                    raise Truncated(T("出力が上限で打ち切られました"))
                if reason == "refusal":
                    raise LLMError(T("モデルが応答を拒否しました"))
            else:
                body = {"model": self.model, "messages": [{"role": "system", "content": system}, *messages]}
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
