"""バックアップの復元と、削除されたキーの整理。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from ..core import apply
from .items import one_line
from ..i18n import T


class _ListDialog(QDialog):
    def __init__(self, title: str, note: str, action: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 440)
        layout = QVBoxLayout(self)
        label = QLabel(note)
        label.setWordWrap(True)
        self.list = QListWidget()
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = buttons.addButton(action, QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(label)
        layout.addWidget(self.list, 1)
        layout.addWidget(buttons)


class RestoreDialog(_ListDialog):
    def __init__(self, mod_dir, parent=None):
        super().__init__(T("バックアップから復元"), T("戻したい時点を選んでください。新しい順です。"), T("復元する"), parent)
        for path, count in apply.list_backups(mod_dir):
            stamp = path.name
            text = T("{0}-{1}-{2} {3}:{4}:{5}  ({6} ファイル)").format(stamp[0:4], stamp[4:6], stamp[6:8], stamp[9:11], stamp[11:13], stamp[13:15], count)
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, str(path))
            self.list.addItem(item)
        self.ok.setEnabled(False)
        self.list.currentItemChanged.connect(lambda cur, _: self.ok.setEnabled(cur is not None))

    def selected(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else None


class DeletedDialog(_ListDialog):
    def __init__(self, deleted, parent=None):
        super().__init__(
            T("原文からなくなったキー"),
            T("英語原文にないキーです。mod から消すものにチェックを入れてください。事前にバックアップします。"),
            T("チェックしたキーを削除"),
            parent,
        )
        for file, key, value in deleted:
            item = QListWidgetItem(f"{file}  {key}  —  {one_line(value)}")
            item.setData(Qt.UserRole, (file, key))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.list.addItem(item)
        self.ok.setEnabled(False)
        self.list.itemChanged.connect(lambda _: self.ok.setEnabled(bool(self.selected())))

    def selected(self) -> list[tuple[str, str]]:
        rows = (self.list.item(i) for i in range(self.list.count()))
        return [tuple(i.data(Qt.UserRole)) for i in rows if i.checkState() == Qt.Checked]
