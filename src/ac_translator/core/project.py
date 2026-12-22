"""ゲームと翻訳modの検出、原文と訳文の対応付け。"""

from __future__ import annotations

import codecs
import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import code
from .classify import CODE, EMPTY, NOUN, classify
from .loc_file import LocError, LocFile
from .store import APPLIED, CANDIDATE, REVIEW, Record, Store, text_hash
from .validate import Result, validate
from ..i18n import N_, T

GAME_SUBDIR = Path("steamapps/common/Ancient Cities/Ancient/Data/Ancient")

# 項目の状態
S_EMPTY = "empty"
S_NEW = "new"
S_UNTRANSLATED = "untranslated"
S_OUTDATED = "outdated"
S_PENDING = "pending"
S_REVIEW = "review"
S_TRANSLATED = "translated"

STATE_LABELS = {
    S_NEW: N_("新規"),
    S_UNTRANSLATED: N_("未翻訳"),
    S_OUTDATED: N_("要更新"),
    S_PENDING: N_("適用待ち"),
    S_REVIEW: N_("要確認"),
    S_TRANSLATED: N_("翻訳済み"),
    S_EMPTY: N_("空"),
}
NEEDS_TRANSLATION = (S_NEW, S_UNTRANSLATED, S_OUTDATED)


class ProjectError(Exception):
    pass


def read_text_auto(path: Path) -> str:
    data = Path(path).read_bytes()
    if data.startswith(codecs.BOM_UTF16_LE):
        return data[2:].decode("utf-16-le", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def steam_libraries() -> list[Path]:
    roots: list[Path] = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
    except (ImportError, OSError):
        pass
    roots.append(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam")
    libs = list(roots)
    for root in roots:
        try:
            vdf = (root / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        libs += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf)]
    return libs


def find_game_dir() -> Path | None:
    for lib in steam_libraries():
        d = lib / GAME_SUBDIR
        if (d / "version.txt").is_file():
            return d
    return None


def documents_dir() -> Path:
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0]))
    except (ImportError, OSError):
        return Path.home() / "Documents"


def is_language_mod(mod_dir: Path) -> bool:
    try:
        text = read_text_auto(mod_dir / "Index.art")
    except OSError:
        return False
    m = re.search(r'Name:\s*"Type"\s*Value:\s*"([^"]*)"', text)
    return bool(m and m.group(1) == "Language")


def find_language_mods() -> list[Path]:
    root = documents_dir() / "Uncasual Games/Ancient Cities/Mod"
    if not root.is_dir():
        return []
    return sorted(d for d in root.iterdir() if d.is_dir() and is_language_mod(d))


@dataclass
class Language:
    iso: str
    name: str


def detect_language(mod_dir: Path) -> Language:
    if not is_language_mod(mod_dir):
        raise ProjectError(T("言語modではありません(Index.art の Type が Language ではない)"))
    found = []
    for art in sorted((mod_dir / "Ancient/Language").glob("*/Index.art")):
        text = read_text_auto(art)
        iso = re.search(r'Iso:\s*"([^"]+)"', text)
        name = re.search(r'Language:\s*"([^"]+)"', text)
        if iso and re.fullmatch(r"[A-Za-z0-9_-]+", iso.group(1)):
            found.append(Language(iso.group(1), name.group(1) if name else iso.group(1)))
    if not found:
        raise ProjectError(T("言語の定義(Ancient/Language/<iso>/Index.art)が見つかりません"))
    if len(found) > 1:
        raise ProjectError(T("言語の定義が複数あります: ") + ", ".join(x.iso for x in found))
    if found[0].iso == "en":
        raise ProjectError(T("英語は翻訳先にできません"))
    return found[0]


def game_version(game_dir: Path) -> str:
    try:
        first = read_text_auto(game_dir / "version.txt").splitlines()[0].strip()
    except (OSError, IndexError):
        return "master"
    return re.sub(r"[^\w.\-]", "_", first) or "master"


def source_files(game_dir: Path) -> dict[str, Path]:
    """英語原文の {相対パス(拡張子 .en.loc を除く): パス}。Mod 配下は除く。"""
    out = {}
    for p in Path(game_dir).rglob("*.en.loc"):
        rel = p.relative_to(game_dir)
        if rel.parts[0].lower() == "mod":
            continue
        out[rel.as_posix()[: -len(".en.loc")]] = p
    return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))


@dataclass
class Item:
    file: str
    key: str
    kind: str
    source: str
    target: str | None  # mod 内の現在の値(キーがなければ None)
    marker: str = "##"
    state: str = S_UNTRANSLATED
    text: str = ""  # 訳の候補、または現在の訳
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    expected_lines: int | None = None

    @property
    def id(self) -> tuple[str, str]:
        return (self.file.lower(), self.key)


@dataclass
class TargetFile:
    path: Path
    digest: str | None  # 読み込み時点の内容。None はファイルなし


class Project:
    def __init__(self, game_dir: Path | str, mod_dir: Path | str, store: Store):
        self.game_dir = Path(game_dir)
        self.mod_dir = Path(mod_dir)
        self.store = store
        self.pid = str(self.mod_dir.resolve()).lower()
        self.language = Language("", "")
        self.version = ""
        self.items: list[Item] = []
        self.deleted: list[tuple[str, str, str]] = []  # (file, key, mod内の値)
        self.problems: list[str] = []
        self.sources: dict[str, Path] = {}
        self.targets: dict[str, TargetFile] = {}
        self.header = ""
        self.header_ids: set[str] = set()

    def target_path(self, rel: str) -> Path:
        return self.mod_dir / "Ancient" / f"{rel}.{self.language.iso}.loc"

    def load(self) -> "Project":
        if not (self.game_dir / "version.txt").is_file():
            raise ProjectError(T("ゲームのデータフォルダではありません(version.txt がない)"))
        self.language = detect_language(self.mod_dir)
        self.version = game_version(self.game_dir)
        self.sources = source_files(self.game_dir)
        if not self.sources:
            raise ProjectError(T("英語の .en.loc が見つかりません"))
        self._load_header()
        records = self.store.records(self.pid)
        adopted: list[tuple[str, str, Record]] = []
        self.items, self.deleted, self.problems, self.targets = [], [], [], {}

        for rel, path in self.sources.items():
            tpath = self.target_path(rel)
            try:
                en = LocFile.load(path)
                data = tpath.read_bytes() if tpath.is_file() else None
                target = LocFile.parse(data).by_key() if data is not None else {}
            except (LocError, OSError) as e:
                self.problems.append(f"{rel}: {e}")
                continue
            self.targets[rel.lower()] = TargetFile(tpath, hashlib.sha256(data).hexdigest() if data is not None else None)
            seen = set()
            for entry in en.entries:
                if entry.key in seen:
                    continue
                seen.add(entry.key)
                t = target.get(entry.key)
                item = Item(
                    rel,
                    entry.key,
                    classify(entry.key, entry.text),
                    entry.text,
                    None if t is None else t.text,
                    "##" if t is None else t.marker,
                )
                self._resolve(item, records.get(item.id), adopted)
                self.items.append(item)
            self.deleted += [(rel, k, e.text) for k, e in target.items() if k not in seen]

        self._find_orphans()
        if adopted:
            self.store.put(self.pid, adopted, history=False)
        return self

    def _load_header(self) -> None:
        for p in (
            self.mod_dir / "Ancient/Language" / self.language.iso / "Language.h",
            self.game_dir / "Language/en/Language.h",
        ):
            if p.is_file():
                self.header = read_text_auto(p)
                break
        else:
            self.header = ""
        self.header_ids = code.header_identifiers(self.header)

    def _find_orphans(self) -> None:
        """英語原文がなくなったファイルのキー。"""
        root = self.mod_dir / "Ancient"
        suffix = f".{self.language.iso}.loc"
        known = {r.lower() for r in self.sources}
        for p in sorted(root.rglob("*" + suffix)):
            rel = p.relative_to(root).as_posix()[: -len(suffix)]
            if rel.lower() in known:
                continue
            try:
                doc = LocFile.load(p)
            except (LocError, OSError) as e:
                self.problems.append(f"{rel}: {e}")
                continue
            self.targets[rel.lower()] = TargetFile(p, digest(p))
            self.deleted += [(rel, e.key, e.text) for e in doc.entries]

    def _resolve(self, item: Item, rec: Record | None, adopted: list) -> None:
        h = text_hash(item.source)
        translated = item.target is not None and item.marker == "#"
        if translated and item.kind == NOUN:
            n = len(item.target.split("\n"))
            if n != len(item.source.split("\n")):
                item.expected_lines = n
        item.text = item.target if translated else ""
        item.errors, item.warnings = [], []

        if item.kind == EMPTY:
            item.state = S_EMPTY
        elif rec and rec.status in (CANDIDATE, REVIEW):
            item.text = rec.text
            if rec.source_hash != h:
                item.state = S_OUTDATED
            else:
                result = self.check(item, rec.text)
                item.warnings = result.warnings
                if rec.status == REVIEW or not result.ok:
                    item.state = S_REVIEW
                    item.errors = result.errors or rec.errors
                else:
                    item.state = S_PENDING
        elif rec and not translated and rec.source_hash == h and self.check(item, rec.text).ok:
            # 復元などで mod 側が未翻訳に戻っても、訳し直さずに適用できるようにする
            item.text, item.state = rec.text, S_PENDING
        elif item.target is None:
            item.state = S_NEW
        elif not translated:
            item.state = S_UNTRANSLATED
        elif rec and rec.source_hash != h:
            item.state = S_OUTDATED
        else:
            item.state = S_TRANSLATED
            if not rec:
                # 既存の訳は現在の原文に対応するものとして基準を記録する
                adopted.append((item.file.lower(), item.key, Record(h, item.target, APPLIED)))

    def check(self, item: Item, text: str) -> Result:
        return validate(
            item.kind,
            item.source,
            text,
            self.header_ids if item.kind == CODE else None,
            item.expected_lines,
        )

    def set_translation(self, item: Item, text: str, extra_error: str = "") -> Result:
        """訳の候補を検査して保存する。"""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        result = self.check(item, text)
        if extra_error:
            result.errors.append(extra_error)
        item.text = text
        item.errors, item.warnings = list(result.errors), list(result.warnings)
        item.state = S_PENDING if result.ok else S_REVIEW
        rec = Record(text_hash(item.source), text, CANDIDATE if result.ok else REVIEW, item.errors)
        self.store.put(self.pid, [(item.file.lower(), item.key, rec)])
        return result

    def discard(self, item: Item) -> None:
        """候補を捨てて、modの現在の内容に戻す。"""
        self.store.delete(self.pid, [item.id])
        adopted: list = []
        self._resolve(item, None, adopted)
        if adopted:
            self.store.put(self.pid, adopted, history=False)
