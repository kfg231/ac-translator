"""SQLite による訳文候補と原文ハッシュの保存。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

CANDIDATE = "candidate"  # 検査合格、未適用
REVIEW = "review"  # 検査不合格
APPLIED = "applied"  # 適用済み(原文ハッシュの基準)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Record:
    source_hash: str
    text: str
    status: str
    errors: list[str] = field(default_factory=list)


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # 翻訳スレッドと画面の両方から使う
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock, self._db:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS translations(
                    project TEXT, file TEXT, key TEXT, source_hash TEXT, text TEXT,
                    status TEXT, errors TEXT, updated REAL,
                    PRIMARY KEY(project, file, key));
                CREATE TABLE IF NOT EXISTS history(
                    project TEXT, file TEXT, key TEXT, source_hash TEXT, text TEXT,
                    status TEXT, ts REAL);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def records(self, project: str) -> dict[tuple[str, str], Record]:
        with self._lock:
            rows = self._db.execute(
                "SELECT file, key, source_hash, text, status, errors FROM translations WHERE project=?",
                (project,),
            ).fetchall()
        return {(f, k): Record(h, t, s, json.loads(e or "[]")) for f, k, h, t, s, e in rows}

    def put(self, project: str, rows: list[tuple[str, str, Record]], history: bool = True) -> None:
        now = time.time()
        with self._lock, self._db:
            for file, key, r in rows:
                self._db.execute(
                    "INSERT OR REPLACE INTO translations VALUES(?,?,?,?,?,?,?,?)",
                    (project, file, key, r.source_hash, r.text, r.status, json.dumps(r.errors, ensure_ascii=False), now),
                )
                if history:
                    self._db.execute(
                        "INSERT INTO history VALUES(?,?,?,?,?,?,?)",
                        (project, file, key, r.source_hash, r.text, r.status, now),
                    )

    def delete(self, project: str, ids: list[tuple[str, str]]) -> None:
        with self._lock, self._db:
            self._db.executemany(
                "DELETE FROM translations WHERE project=? AND file=? AND key=?",
                [(project, f, k) for f, k in ids],
            )
