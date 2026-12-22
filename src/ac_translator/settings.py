"""設定の保存。URLやモデルは JSON、APIキーは資格情報マネージャー。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_NAME = "ACTranslator"


def data_dir() -> Path:
    override = os.environ.get("ACTRANSLATOR_HOME")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / APP_NAME


@dataclass
class Settings:
    ui_language: str = "auto"  # auto | ja | en
    game_dir: str = ""
    mod_dir: str = ""
    provider: str = "openai"  # openai | anthropic
    base_url: str = ""
    model: str = ""
    extra_body: str = ""  # リクエストに足す JSON(入力したままの文字列)
    concurrency: int = 4  # 最大並列数
    rpm: int = 0  # 1分あたりのリクエスト数の上限。0 は無制限
    batch_size: int = 40  # 1回に送る最大項目数
    batch_chars: int = 3000
    max_repairs: int = 2
    instructions: str = ""
    glossary: list[list[str]] = field(default_factory=list)  # [英語, 訳語]

    @classmethod
    def load(cls) -> "Settings":
        try:
            raw = json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in names})

    def save(self) -> None:
        d = data_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / "settings.json").write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8"
        )


def _account(provider: str, base_url: str) -> str:
    # 接続先ごとに別のキーにして、別サーバーへ送らないようにする
    return f"{provider}:{base_url.strip().rstrip('/')}"


def load_api_key(provider: str, base_url: str) -> str:
    import keyring

    return keyring.get_password(APP_NAME, _account(provider, base_url)) or ""


def save_api_key(provider: str, base_url: str, key: str) -> None:
    import keyring
    from keyring.errors import PasswordDeleteError

    if key:
        keyring.set_password(APP_NAME, _account(provider, base_url), key)
        return
    try:
        keyring.delete_password(APP_NAME, _account(provider, base_url))
    except PasswordDeleteError:
        pass


def delete_all_api_keys() -> int:
    """このアプリが保存した API キーをすべて消して、件数を返す。他のアプリの資格情報には触れない。"""
    from win32ctypes.pywin32 import pywintypes, win32cred

    try:
        credentials = win32cred.CredEnumerate(None, 0)
    except pywintypes.error as e:
        if e.winerror == 1168:  # 資格情報が1件もない
            return 0
        raise
    # keyring の保存名は APP_NAME か "接続先@APP_NAME"
    targets = [
        c["TargetName"]
        for c in credentials
        if c["Type"] == win32cred.CRED_TYPE_GENERIC
        and (c["TargetName"] == APP_NAME or c["TargetName"].endswith("@" + APP_NAME))
    ]
    for target in targets:
        win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC)
    return len(targets)
