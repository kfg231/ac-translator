"""版ごとの英語原文の保存と比較。UG TransLoc の形式も取り込める。"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from ..settings import data_dir
from .loc_file import LocError, LocFile
from .project import ProjectError, game_version, source_files
from ..i18n import N_, T

ADDED = "added"
CHANGED = "changed"
REMOVED = "removed"
EOL_ONLY = "eol"
CHANGE_LABELS = {ADDED: N_("新規"), CHANGED: N_("変更"), REMOVED: N_("削除"), EOL_ONLY: N_("改行のみ")}


@dataclass
class Change:
    file: str
    key: str
    kind: str
    old: str | None = None
    new: str | None = None

    @property
    def words(self) -> int:
        return len(self.new.split()) if self.new and self.kind in (ADDED, CHANGED) else 0


@dataclass
class Snapshot:
    name: str
    version: str
    created: str
    kind: str  # "full" | "ug"
    path: Path | None = None
    files: dict[str, bytes] = field(default_factory=dict)  # full のみ
    file_md5: dict[str, str] = field(default_factory=dict)  # ug のみ
    key_md5: dict[str, dict[str, str]] = field(default_factory=dict)  # ug のみ

    @property
    def label(self) -> str:
        suffix = T("(UGハッシュ)") if self.kind == "ug" else ""
        return f"{self.name}{suffix}"


def snapshots_dir() -> Path:
    return data_dir() / "snapshots"


def read_current(game_dir: Path) -> Snapshot:
    if not (Path(game_dir) / "version.txt").is_file():
        raise ProjectError(T("ゲームのデータフォルダではありません。設定を確認してください"))
    files = {rel: p.read_bytes() for rel, p in source_files(Path(game_dir)).items()}
    version = game_version(Path(game_dir))
    return Snapshot(T("現在のゲーム"), version, "", "full", files=files)


def _digest(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files, key=str.lower):
        h.update(rel.lower().encode("utf-8") + b"\0" + hashlib.sha256(files[rel]).digest())
    return h.hexdigest()


def _meta(d: Path) -> dict | None:
    try:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_snapshots() -> list[Snapshot]:
    """古い順。内容は load() で読む。"""
    out = []
    if snapshots_dir().is_dir():
        for d in snapshots_dir().iterdir():
            m = _meta(d)
            if m:
                out.append(Snapshot(d.name, m["version"], m["created"], m["kind"], path=d))
    return sorted(out, key=lambda s: s.created)


def _free_name(base: str) -> str:
    name, n = base, 2
    while (snapshots_dir() / name).exists():
        name, n = f"{base}_{n}", n + 1
    return name


def _write_meta(d: Path, **meta) -> None:
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def save_snapshot(game_dir: Path) -> tuple[Snapshot, bool]:
    """現在の英語原文を保存する。同じ内容があれば作らない。戻り値は (snapshot, 新規か)。"""
    current = read_current(game_dir)
    digest = _digest(current.files)
    for s in list_snapshots():
        if s.kind == "full" and (_meta(s.path) or {}).get("digest") == digest:
            return s, False
    name = _free_name(current.version)
    final = snapshots_dir() / name
    tmp = snapshots_dir() / f".{name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    for rel, data in current.files.items():
        p = tmp / "files" / f"{rel}.en.loc"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    created = dt.datetime.now().isoformat()
    _write_meta(tmp, version=current.version, created=created, kind="full", digest=digest)
    tmp.rename(final)
    return Snapshot(name, current.version, created, "full", path=final, files=current.files), True


def load(s: Snapshot) -> Snapshot:
    if s.path is None or s.files or s.file_md5:
        return s
    if s.kind == "ug":
        raw = json.loads((s.path / "ug.json").read_text(encoding="utf-8"))
        s.file_md5, s.key_md5 = raw["files"], raw["keys"]
    else:
        root = s.path / "files"
        s.files = {p.relative_to(root).as_posix()[: -len(".en.loc")]: p.read_bytes() for p in root.rglob("*.en.loc")}
    return s


# --- UG TransLoc 形式 -------------------------------------------------------

_MD5 = re.compile(r"^[0-9A-Fa-f]{32}$")


def parse_ug(path: Path) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    data = Path(path).read_bytes()
    for enc in ("utf-8-sig", "mbcs", "cp932", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    lines = text.splitlines()
    files: dict[str, str] = {}
    keys: dict[str, dict[str, str]] = {}
    current = None
    for name, md5 in zip(lines[0::2], lines[1::2]):
        if not _MD5.match(md5.strip()):
            raise LocError(T("UG TransLoc の保存ファイルではありません"))
        if name.lower().endswith(".en.loc"):
            current = name.replace("\\", "/").lstrip("/")[: -len(".en.loc")]
            files[current] = md5.strip().upper()
            keys[current] = {}
        elif current is not None:
            keys[current][name] = md5.strip().upper()
    if not files:
        raise LocError(T("UG TransLoc の保存ファイルではありません"))
    return files, keys


def import_ug(path: Path) -> Snapshot:
    files, keys = parse_ug(path)
    stem = Path(path).name
    version = stem[len("Ancient_Cities_") :] if stem.startswith("Ancient_Cities_") else stem
    version = re.sub(r"[^\w.\-]", "_", version)
    name = _free_name(f"ug_{version}")
    d = snapshots_dir() / name
    d.mkdir(parents=True)
    (d / "ug.json").write_text(json.dumps({"files": files, "keys": keys}, ensure_ascii=False), encoding="utf-8")
    created = dt.datetime.fromtimestamp(Path(path).stat().st_mtime).isoformat()
    _write_meta(d, version=version, created=created, kind="ug")
    return Snapshot(name, version, created, "ug", path=d, file_md5=files, key_md5=keys)


def _ug_value_md5(value: str) -> str:
    joined = value.replace("\r", "").replace("\n", "")
    return hashlib.md5(joined.encode("utf-8")).hexdigest().upper()


# --- 比較 -------------------------------------------------------------------


def _values(data: bytes) -> dict[str, str]:
    return {k: e.value for k, e in LocFile.parse(data).by_key().items()}


def _lf(v: str) -> str:
    return v.replace("\r\n", "\n").replace("\r", "\n")


def diff(old: Snapshot, new: Snapshot) -> list[Change]:
    """old から new への変更。old は UG 形式でもよい(旧英文は None)。"""
    load(old), load(new)
    if new.kind != "full":
        raise ValueError(T("比較先には英語原文のある版を選んでください"))
    changes: list[Change] = []
    new_by = {r.lower(): r for r in new.files}
    old_names = old.files if old.kind == "full" else old.file_md5
    old_by = {r.lower(): r for r in old_names}

    for low in sorted(set(new_by) | set(old_by)):
        o, n = old_by.get(low), new_by.get(low)
        rel = n or o
        if old.kind == "full":
            if o and n and old.files[o] == new.files[n]:
                continue
            a = _values(old.files[o]) if o else {}
            b = _values(new.files[n]) if n else {}
            found = []
            for k, v in b.items():
                if k not in a:
                    found.append(Change(rel, k, ADDED, None, _lf(v)))
                elif a[k] != v:
                    kind = EOL_ONLY if _lf(a[k]) == _lf(v) else CHANGED
                    found.append(Change(rel, k, kind, _lf(a[k]), _lf(v)))
            found += [Change(rel, k, REMOVED, _lf(v), None) for k, v in a.items() if k not in b]
            if not found:
                # キーの値は同じで、ファイルの改行や見出しだけが違う
                found.append(Change(rel, "", EOL_ONLY))
            changes += found
        else:
            if o and n and hashlib.md5(new.files[n]).hexdigest().upper() == old.file_md5[o]:
                continue
            a = old.key_md5.get(o, {}) if o else {}
            b = _values(new.files[n]) if n else {}
            ci = {k.lower(): k for k in a}
            found = []
            for k, v in b.items():
                prev = ci.get(k.lower())
                if prev is None:
                    found.append(Change(rel, k, ADDED, None, _lf(v)))
                elif a[prev] != _ug_value_md5(v):
                    found.append(Change(rel, k, CHANGED, None, _lf(v)))
            present = {k.lower() for k in b}
            found += [Change(rel, k, REMOVED) for k in a if k and k.lower() not in present]
            if not found:
                found.append(Change(rel, "", EOL_ONLY))
            changes += found
    return changes
