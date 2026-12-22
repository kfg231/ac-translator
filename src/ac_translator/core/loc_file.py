"""`.loc` ファイルの無損失な読み書き。

形式は UTF-16LE + BOM。`#./path` または `##./path` の行が見出しで、
次の見出しまでが値。`##` は未翻訳の印。
"""

from __future__ import annotations

import codecs
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from ..i18n import T

_HEADER = re.compile(r"^(##?)(\./[^\r\n]+?)(\r\n|\n|\r)?\Z")
_EOL = re.compile(r"(\r\n|\n|\r)\Z")
# str.splitlines() は U+2028 なども改行扱いするので使わない
_LINES = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+\Z")


class LocError(ValueError):
    pass


@dataclass
class Entry:
    key: str
    value: str  # 次の見出し(またはEOF)直前の改行を除いた生の値
    marker: str = "#"
    header_eol: str = "\n"
    tail: str = ""  # 値の後ろの改行

    @property
    def untranslated(self) -> bool:
        return self.marker == "##"

    @property
    def text(self) -> str:
        """改行を LF にそろえた値。"""
        return self.value.replace("\r\n", "\n").replace("\r", "\n")

    def set_text(self, text: str) -> None:
        eol = "\r\n" if "\r\n" in self.value else "\n"
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.value = text.replace("\n", eol)
        if text and not self.header_eol:
            self.header_eol = eol

    def dump(self) -> str:
        return f"{self.marker}{self.key}{self.header_eol}{self.value}{self.tail}"


@dataclass
class LocFile:
    preamble: str = ""  # 見出しのない先頭部分
    entries: list[Entry] = field(default_factory=list)

    @classmethod
    def parse(cls, data: bytes) -> "LocFile":
        if not data.startswith(codecs.BOM_UTF16_LE):
            raise LocError(T("UTF-16LE の BOM がありません"))
        try:
            text = data[2:].decode("utf-16-le")
        except UnicodeDecodeError as e:
            raise LocError(T("UTF-16LE として読めません: {0}").format(e)) from e

        doc = cls()
        preamble: list[str] = []
        current: Entry | None = None
        body: list[str] = []

        def close() -> None:
            if current is None:
                return
            raw = "".join(body)
            m = _EOL.search(raw)
            current.tail = m.group(1) if m else ""
            current.value = raw[: len(raw) - len(current.tail)]
            doc.entries.append(current)

        for line in _LINES.findall(text):
            m = _HEADER.match(line)
            if m:
                close()
                current = Entry(key=m.group(2), value="", marker=m.group(1), header_eol=m.group(3) or "")
                body = []
            elif current is None:
                preamble.append(line)
            else:
                body.append(line)
        close()
        doc.preamble = "".join(preamble)
        return doc

    @classmethod
    def load(cls, path: Path) -> "LocFile":
        return cls.parse(Path(path).read_bytes())

    def dumps(self) -> bytes:
        text = self.preamble + "".join(e.dump() for e in self.entries)
        return codecs.BOM_UTF16_LE + text.encode("utf-16-le")

    def get(self, key: str) -> Entry | None:
        for e in self.entries:
            if e.key == key:
                return e
        return None

    def by_key(self) -> dict[str, Entry]:
        out: dict[str, Entry] = {}
        for e in self.entries:
            out.setdefault(e.key, e)
        return out

    def insert(self, index: int, entry: Entry) -> None:
        """見出しの前後の改行を補いながらエントリを挿入する。"""
        eol = "\n"
        index = max(0, min(index, len(self.entries)))
        if index == len(self.entries):
            if self.entries:
                prev = self.entries[-1]
                if not (prev.tail or (not prev.value and prev.header_eol)):
                    if prev.value:
                        prev.tail = eol
                    else:
                        prev.header_eol = eol
            elif self.preamble and not _EOL.search(self.preamble):
                self.preamble += eol
            entry.tail = ""
            entry.header_eol = eol
        else:
            entry.header_eol = eol
            entry.tail = eol if entry.value else ""
        self.entries.insert(index, entry)

    def remove(self, key: str) -> bool:
        for i, e in enumerate(self.entries):
            if e.key == key:
                was_last = i == len(self.entries) - 1
                del self.entries[i]
                # 末尾改行の有無を引き継ぐ
                if was_last and self.entries:
                    prev = self.entries[-1]
                    if prev.tail:
                        prev.tail = e.tail
                    elif not prev.value:
                        prev.header_eol = e.tail
                return True
        return False


def write_atomic(path: Path, data: bytes) -> None:
    """一時ファイル経由で置き換える。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".actr-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
