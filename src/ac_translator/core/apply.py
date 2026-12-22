"""modへの書き込み。事前にバックアップし、書き込み後に読み直して確認する。"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path

from ..settings import data_dir
from .loc_file import Entry, LocError, LocFile, write_atomic
from .project import S_PENDING, Item, Project, ProjectError, digest
from .store import APPLIED, Record, text_hash
from ..i18n import T


@dataclass
class ApplyResult:
    applied: int = 0
    files: int = 0
    conflicts: list[str] = field(default_factory=list)  # 外部で変更されたファイル
    failed: list[str] = field(default_factory=list)
    backup: Path | None = None


def backups_dir() -> Path:
    return data_dir() / "backups"


def _guard(project: Project, path: Path) -> None:
    real = path.resolve()
    if not real.is_relative_to(project.mod_dir.resolve()):
        raise ProjectError(T("modフォルダの外には書き込みません: {0}").format(path))
    if real.is_relative_to(project.game_dir.resolve()):
        raise ProjectError(T("ゲーム本体のフォルダには書き込みません: {0}").format(path))


class Backup:
    def __init__(self, mod_dir: Path):
        self.mod_dir = Path(mod_dir).resolve()
        self.dir = backups_dir() / dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.entries: list[dict] = []

    def add(self, path: Path) -> None:
        rel = path.resolve().relative_to(self.mod_dir).as_posix()
        existed = path.is_file()
        self.dir.mkdir(parents=True, exist_ok=True)
        if existed:
            dst = self.dir / "files" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(path.read_bytes())
        self.entries.append({"path": rel, "existed": existed})
        # 途中で止まっても復元できるように都度書く
        manifest = {"mod": str(self.mod_dir), "files": self.entries}
        (self.dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")


def list_backups(mod_dir: Path) -> list[tuple[Path, int]]:
    """新しい順の (フォルダ, ファイル数)。"""
    out = []
    target = str(Path(mod_dir).resolve()).lower()
    if backups_dir().is_dir():
        for d in sorted(backups_dir().iterdir(), reverse=True):
            try:
                m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if m["mod"].lower() == target:
                out.append((d, len(m["files"])))
    return out


def restore(project: Project, backup: Path) -> int:
    """バックアップの状態に戻す。戻す前の状態も別のバックアップに残す。"""
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    if manifest["mod"].lower() != str(project.mod_dir.resolve()).lower():
        raise ProjectError(T("別のmodのバックアップです"))
    current = Backup(project.mod_dir)
    plan = []
    for f in manifest["files"]:
        path = project.mod_dir / f["path"]
        _guard(project, path)
        data = (backup / "files" / f["path"]).read_bytes() if f["existed"] else None
        plan.append((path, data))
    for path, data in plan:
        current.add(path)
        if data is None:
            path.unlink(missing_ok=True)
        else:
            write_atomic(path, data)
    return len(plan)


def _from_english(path: Path) -> LocFile:
    doc = LocFile.load(path)
    for e in doc.entries:
        e.marker = "##"
    return doc


def _add_missing(doc: LocFile, english: LocFile) -> None:
    """英語にあって訳ファイルにないキーを、英語の順序を保って追加する。"""
    have = doc.by_key()
    previous: str | None = None
    for e in english.entries:
        if e.key not in have:
            index = 0
            if previous is not None:
                index = next(i for i, x in enumerate(doc.entries) if x.key == previous) + 1
            new = Entry(e.key, e.value, "##")
            doc.insert(index, new)
            have[e.key] = new
        previous = e.key


def _snapshot_values(doc: LocFile) -> dict[str, tuple[str, str]]:
    return {k: (e.marker, e.text) for k, e in doc.by_key().items()}


def apply_translations(project: Project, items: list[Item], force: bool = False) -> ApplyResult:
    """適用待ちの項目を書き込む。force なら外部変更のあるファイルも最新の内容に上書き適用する。"""
    result = ApplyResult()
    by_file: dict[str, list[Item]] = {}
    for item in items:
        if item.state == S_PENDING and project.check(item, item.text).ok:
            by_file.setdefault(item.file, []).append(item)
    if not by_file:
        return result
    backup = Backup(project.mod_dir)

    for rel, group in by_file.items():
        target = project.targets[rel.lower()]
        path = target.path
        _guard(project, path)
        try:
            if digest(path) != target.digest and not force:
                result.conflicts.append(rel)
                continue
            english = LocFile.load(project.sources[rel])
            original = path.read_bytes() if path.is_file() else None
            doc = LocFile.parse(original) if original is not None else _from_english(project.sources[rel])
            before = _snapshot_values(doc)
            _add_missing(doc, english)
            expected = _snapshot_values(doc)
            entries = doc.by_key()
            for item in group:
                e = entries[item.key]
                e.marker = "#"
                e.set_text(item.text)
                expected[item.key] = ("#", item.text)
            data = doc.dumps()
            backup.add(path)
            write_atomic(path, data)
            written = _snapshot_values(LocFile.load(path))
            if written != expected or any(k not in written for k in before):
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    write_atomic(path, original)
                result.failed.append(T("{0}: 書き込み後の確認に失敗したため元に戻しました").format(rel))
                continue
        except (LocError, OSError, KeyError) as e:
            result.failed.append(f"{rel}: {e}")
            continue

        target.digest = digest(path)
        project.store.put(
            project.pid,
            [(rel.lower(), i.key, Record(text_hash(i.source), i.text, APPLIED)) for i in group],
        )
        for item in group:
            item.target, item.marker, item.state, item.errors = item.text, "#", "translated", []
        result.applied += len(group)
        result.files += 1

    result.backup = backup.dir if backup.entries else None
    return result


def remove_deleted(project: Project, ids: list[tuple[str, str]], force: bool = False) -> ApplyResult:
    """原文からなくなったキーを mod から消す。"""
    result = ApplyResult()
    wanted = set(ids)
    by_file: dict[str, list[str]] = {}
    for rel, key, _ in project.deleted:
        if (rel, key) in wanted:
            by_file.setdefault(rel, []).append(key)
    backup = Backup(project.mod_dir)
    for rel, keys in by_file.items():
        target = project.targets[rel.lower()]
        _guard(project, target.path)
        try:
            if digest(target.path) != target.digest and not force:
                result.conflicts.append(rel)
                continue
            doc = LocFile.load(target.path)
            backup.add(target.path)
            removed = sum(doc.remove(k) for k in keys)
            if not doc.entries and not doc.preamble.strip():
                target.path.unlink()
            else:
                write_atomic(target.path, doc.dumps())
        except (LocError, OSError) as e:
            result.failed.append(f"{rel}: {e}")
            continue
        target.digest = digest(target.path)
        project.store.delete(project.pid, [(rel.lower(), k) for k in keys])
        project.deleted = [d for d in project.deleted if not (d[0] == rel and d[1] in keys)]
        result.applied += removed
        result.files += 1
    result.backup = backup.dir if backup.entries else None
    return result
