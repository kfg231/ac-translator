"""項目の表と、原文/訳文の編集欄。翻訳タブと要確認タブで使う。"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..core.classify import KIND_LABELS
from ..core.project import NEEDS_TRANSLATION, S_EMPTY, S_PENDING, S_REVIEW, S_TRANSLATED, STATE_LABELS, Item
from ..i18n import N_, T

# 明暗どちらの配色でも読める中間色。状態は文字でも表示する
STATE_COLORS = {S_TRANSLATED: "#2e9d57", S_PENDING: "#3b82c4", S_REVIEW: "#d64545", "outdated": "#b7791f"}
NEEDS = "needs"


def one_line(text: str) -> str:
    text = text.replace("\n", " ⏎ ")
    return text if len(text) <= 120 else text[:119] + "…"


class ItemModel(QAbstractTableModel):
    HEADERS = (N_("状態"), N_("種別"), N_("ファイル"), N_("キー"), N_("原文"), N_("訳文"), N_("エラー・注意"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[Item] = []

    def set_items(self, items: list[Item]) -> None:
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def refresh(self) -> None:
        """選択を保ったまま表示を更新する。"""
        if self.items:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.items) - 1, len(self.HEADERS) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return T(self.HEADERS[section])
        return None

    def data(self, index, role=Qt.DisplayRole):
        item = self.items[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            return (
                T(STATE_LABELS[item.state]),
                T(KIND_LABELS[item.kind]),
                item.file,
                item.key,
                one_line(item.source),
                one_line(item.text),
                one_line(" / ".join(item.errors or item.warnings)),
            )[col]
        if role == Qt.ToolTipRole and col >= 2:
            return (None, None, item.file, item.key, item.source, item.text, "\n".join(item.errors + item.warnings))[col]
        if role == Qt.ForegroundRole and col == 0 and item.state in STATE_COLORS:
            return QColor(STATE_COLORS[item.state])
        return None


class ItemFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.state: str | None = None
        self.kind: str | None = None
        self.text = ""
        self.ids: set[tuple[str, str]] | None = None

    def update(self, **kwargs) -> None:
        self.beginFilterChange()
        for k, v in kwargs.items():
            setattr(self, k, v)
        self.endFilterChange()

    def filterAcceptsRow(self, row, parent):
        item = self.sourceModel().items[row]
        if self.ids is not None and item.id not in self.ids:
            return False
        if self.state is None:
            if item.state == S_EMPTY:
                return False
        elif self.state == NEEDS:
            if item.state not in NEEDS_TRANSLATION:
                return False
        elif item.state != self.state:
            return False
        if self.kind and item.kind != self.kind:
            return False
        if self.text:
            hay = f"{item.file}\n{item.key}\n{item.source}\n{item.text}".lower()
            return self.text in hay
        return True


class ItemPanel(QWidget):
    save_requested = Signal(object, str)
    discard_requested = Signal(object)
    filtered = Signal()

    def __init__(self, model: ItemModel, fixed_state: str | None = None, parent=None):
        super().__init__(parent)
        self.model = model
        self.proxy = ItemFilter(self)
        self.proxy.setSourceModel(model)
        self.proxy.state = fixed_state
        self._current: Item | None = None
        self._busy = False

        top = QHBoxLayout()
        self.state_box = QComboBox()
        self.state_box.addItem(T("すべての状態"), None)
        self.state_box.addItem(T("要翻訳(新規・未翻訳・要更新)"), NEEDS)
        for key, label in STATE_LABELS.items():
            self.state_box.addItem(T(label), key)
        self.kind_box = QComboBox()
        self.kind_box.addItem(T("すべての種別"), None)
        for key, label in KIND_LABELS.items():
            self.kind_box.addItem(T(label), key)
        self.search = QLineEdit(placeholderText=T("ファイル、キー、原文、訳文を検索 (Ctrl+F)"))
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName(T("検索"))
        self.state_box.setAccessibleName(T("状態の絞り込み"))
        self.kind_box.setAccessibleName(T("種別の絞り込み"))
        self.id_reset = QPushButton(T("差分の絞り込みを解除"))
        self.id_reset.hide()
        self.count = QLabel()
        if fixed_state is None:
            top.addWidget(self.state_box)
        top.addWidget(self.kind_box)
        top.addWidget(self.search, 1)
        top.addWidget(self.id_reset)
        top.addWidget(self.count)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(2, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        for col, width in enumerate((105, 60, 170, 170, 260, 260)):
            self.table.setColumnWidth(col, width)
        if fixed_state is None:
            self.table.hideColumn(6)

        editor = QWidget()
        el = QVBoxLayout(editor)
        el.setContentsMargins(0, 0, 0, 0)
        panes = QHBoxLayout()
        self.source = QPlainTextEdit(readOnly=True)
        self.target = QPlainTextEdit()
        for title, box in ((T("原文(英語)"), self.source), (T("訳文"), self.target)):
            col = QVBoxLayout()
            label = QLabel(title)
            label.setBuddy(box)
            box.setTabChangesFocus(True)
            col.addWidget(label)
            col.addWidget(box)
            panes.addLayout(col)
        el.addLayout(panes)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row = QHBoxLayout()
        row.addWidget(self.message, 1)
        self.discard_button = QPushButton(T("候補を破棄"))
        self.discard_button.setToolTip(T("未適用の訳を捨てて、mod の現在の内容に戻します"))
        self.save_button = QPushButton(T("保存して検査 (Ctrl+S)"))
        row.addWidget(self.discard_button)
        row.addWidget(self.save_button)
        el.addLayout(row)

        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(editor)
        split.setSizes([420, 240])
        split.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(split, 1)

        self.state_box.currentIndexChanged.connect(lambda: self._filter(state=self.state_box.currentData()))
        self.kind_box.currentIndexChanged.connect(lambda: self._filter(kind=self.kind_box.currentData()))
        self.search.textChanged.connect(lambda t: self._filter(text=t.strip().lower()))
        self.id_reset.clicked.connect(lambda: self.show_ids(None))
        self.table.selectionModel().currentRowChanged.connect(lambda *_: self._show_current())
        model.modelReset.connect(self._show_current)
        model.modelReset.connect(self._update_count)
        self.save_button.clicked.connect(self._save)
        self.discard_button.clicked.connect(lambda: self._current and self.discard_requested.emit(self._current))
        for keys, slot in ((QKeySequence.Save, self._save), (QKeySequence.Find, self.search.setFocus)):
            QShortcut(keys, self, slot, context=Qt.WidgetWithChildrenShortcut)
        self._show_current()

    def _filter(self, **kwargs) -> None:
        self.proxy.update(**kwargs)
        self._update_count()

    def _update_count(self) -> None:
        self.count.setText(T("{0} 件").format(self.proxy.rowCount()))
        self.filtered.emit()

    def show_ids(self, ids: set[tuple[str, str]] | None) -> None:
        self.state_box.setCurrentIndex(0)
        self.id_reset.setVisible(ids is not None)
        self._filter(ids=ids)

    def selected(self) -> list[Item]:
        rows = self.table.selectionModel().selectedRows()
        return [self.model.items[self.proxy.mapToSource(i).row()] for i in rows]

    def visible(self) -> list[Item]:
        return [self.model.items[self.proxy.mapToSource(self.proxy.index(r, 0)).row()] for r in range(self.proxy.rowCount())]

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_buttons()

    def refresh(self) -> None:
        # 編集中の内容は上書きしない
        if not self.target.document().isModified():
            self._show_current()
        self._update_count()

    def _update_buttons(self) -> None:
        item = self._current
        editable = item is not None and item.state != S_EMPTY and not self._busy
        self.target.setReadOnly(not editable)
        self.save_button.setEnabled(editable)
        self.discard_button.setEnabled(editable and item.state in (S_PENDING, S_REVIEW, "outdated"))

    def _show_current(self) -> None:
        index = self.table.currentIndex()
        item = self.model.items[self.proxy.mapToSource(index).row()] if index.isValid() else None
        self._current = item
        self.source.setPlainText(item.source if item else "")
        self.target.setPlainText(item.text if item else "")
        self.target.document().setModified(False)
        if item is None:
            self.message.setText(T("行を選ぶと原文と訳文を表示します。"))
        else:
            lines = [T("エラー: {0}").format(e) for e in item.errors] + [T("注意: {0}").format(w) for w in item.warnings]
            self.message.setText("\n".join(lines))
        self._update_buttons()

    def _save(self) -> None:
        if self._current is not None and self.save_button.isEnabled():
            self.target.document().setModified(False)
            self.save_requested.emit(self._current, self.target.toPlainText())
