"""版どうしの差分表示。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import snapshot
from ..core.snapshot import ADDED, CHANGE_LABELS, CHANGED
from .workers import Worker
from ..i18n import T

CURRENT = "__current__"


class DiffTab(QWidget):
    translate_requested = Signal(set)  # {(file.lower(), key)}

    def __init__(self, game_dir, parent=None):
        super().__init__(parent)
        self.game_dir = game_dir  # 呼び出すと現在のゲームのパスを返す
        self.changes: list[snapshot.Change] = []
        self._worker: Worker | None = None

        top = QHBoxLayout()
        self.old_box, self.new_box = QComboBox(), QComboBox()
        for title, box in ((T("旧版"), self.old_box), (T("新版"), self.new_box)):
            label = QLabel(title)
            label.setBuddy(box)
            box.setMinimumWidth(160)
            top.addWidget(label)
            top.addWidget(box)
        self.compare_button = QPushButton(T("比較"))
        self.save_button = QPushButton(T("現在の版を保存"))
        self.import_button = QPushButton(T("UG TransLoc のファイルを取り込む…"))
        top.addWidget(self.compare_button)
        top.addStretch(1)
        top.addWidget(self.save_button)
        top.addWidget(self.import_button)

        self.summary = QLabel(T("版を選んで「比較」を押してください。"))
        self.summary.setWordWrap(True)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([T("ファイル / キー"), T("種類"), T("語数")])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setStretchLastSection(False)

        panes = QWidget()
        pl = QHBoxLayout(panes)
        pl.setContentsMargins(0, 0, 0, 0)
        self.old_text, self.new_text = QPlainTextEdit(readOnly=True), QPlainTextEdit(readOnly=True)
        for title, box in ((T("旧英文"), self.old_text), (T("新英文"), self.new_text)):
            col = QVBoxLayout()
            label = QLabel(title)
            label.setBuddy(box)
            col.addWidget(label)
            col.addWidget(box)
            pl.addLayout(col)

        split = QSplitter(Qt.Vertical)
        split.addWidget(self.tree)
        split.addWidget(panes)
        split.setSizes([400, 220])
        split.setChildrenCollapsible(False)

        bottom = QHBoxLayout()
        self.send_button = QPushButton(T("変更分を翻訳タブに表示"))
        self.send_button.setToolTip(T("新規と変更の項目を翻訳タブに絞り込みます。行を選んでいればその分だけ"))
        self.send_button.setEnabled(False)
        bottom.addStretch(1)
        bottom.addWidget(self.send_button)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.summary)
        layout.addWidget(split, 1)
        layout.addLayout(bottom)

        self.compare_button.clicked.connect(self.compare)
        self.save_button.clicked.connect(self._save)
        self.import_button.clicked.connect(self._import)
        self.send_button.clicked.connect(self._send)
        self.tree.currentItemChanged.connect(self._show)

    def reload_versions(self) -> None:
        old, new = self.old_box.currentData(), self.new_box.currentData()
        shots = snapshot.list_snapshots()
        if [self.old_box.itemData(i) for i in range(self.old_box.count())] != [s.name for s in shots]:
            old = None  # 版が増えたら、比較元は既定を選び直す
        for box in (self.old_box, self.new_box):
            box.clear()
        for s in shots:
            self.old_box.addItem(s.label, s.name)
            if s.kind == "full":
                self.new_box.addItem(s.label, s.name)
        self.new_box.addItem(T("現在のゲーム"), CURRENT)
        # 既定は「直前に保存した版」と「現在のゲーム」
        previous = shots[-2].name if len(shots) > 1 else (shots[-1].name if shots else None)
        for box, keep, default in ((self.old_box, old, previous), (self.new_box, new, CURRENT)):
            index = box.findData(keep if keep is not None else default)
            box.setCurrentIndex(max(index, 0))

    def _run(self, work, done) -> None:
        for b in (self.compare_button, self.save_button, self.import_button):
            b.setEnabled(False)
        self._worker = Worker(work, self)
        self._worker.succeeded.connect(done)
        self._worker.failed.connect(lambda m: QMessageBox.warning(self, T("更新差分"), m))
        self._worker.finished.connect(
            lambda: [b.setEnabled(True) for b in (self.compare_button, self.save_button, self.import_button)]
        )
        self._worker.start()

    def wait(self) -> None:
        if self._worker is not None:
            self._worker.wait()

    def compare(self) -> None:
        old, new = self.old_box.currentData(), self.new_box.currentData()
        if old is None:
            QMessageBox.information(self, T("更新差分"), T("保存した版がありません。「現在の版を保存」を押してください。"))
            return
        game = self.game_dir()

        def work(_):
            shots = {s.name: s for s in snapshot.list_snapshots()}
            target = snapshot.read_current(game) if new == CURRENT else shots[new]
            return snapshot.diff(shots[old], target)

        self._run(work, self._fill)

    def _fill(self, changes: list) -> None:
        self.changes = changes
        self.tree.clear()
        self.old_text.clear()
        self.new_text.clear()
        files: dict[str, list] = {}
        for c in changes:
            files.setdefault(c.file, []).append(c)
        for name, group in files.items():
            words = sum(c.words for c in group)
            top = QTreeWidgetItem([name, T("{0} 件").format(len(group)), str(words) if words else ""])
            for c in group:
                child = QTreeWidgetItem([c.key or T("(ファイル)"), T(CHANGE_LABELS[c.kind]), str(c.words) if c.words else ""])
                child.setData(0, Qt.UserRole, c)
                top.addChild(child)
            self.tree.addTopLevelItem(top)
        self.tree.expandAll()
        self.tree.resizeColumnToContents(1)
        counts = {k: sum(c.kind == k for c in changes) for k in CHANGE_LABELS}
        if changes:
            text = " / ".join(f"{T(CHANGE_LABELS[k])} {n}" for k, n in counts.items() if n)
            self.summary.setText(T("{0} ファイル: {1} / 翻訳する語数 {2}").format(len(files), text, sum((c.words for c in changes))))
        else:
            self.summary.setText(T("違いはありません。"))
        self.send_button.setEnabled(bool(counts[ADDED] or counts[CHANGED]))

    def _show(self, node, _previous=None) -> None:
        change = node.data(0, Qt.UserRole) if node else None
        self.old_text.clear()
        self.new_text.clear()
        if change is None:
            return
        if change.old is not None:
            self.old_text.setPlainText(change.old)
        elif change.kind != ADDED:
            self.old_text.setPlainText(T("(UG TransLoc の保存ファイルはハッシュだけのため、旧英文は表示できません)"))
        self.new_text.setPlainText(change.new or "")

    def _send(self) -> None:
        chosen = []
        for node in self.tree.selectedItems():
            change = node.data(0, Qt.UserRole)
            chosen += [change] if change else [node.child(i).data(0, Qt.UserRole) for i in range(node.childCount())]
        ids = {(c.file.lower(), c.key) for c in chosen or self.changes if c.kind in (ADDED, CHANGED)}
        if ids:
            self.translate_requested.emit(ids)

    def _save(self) -> None:
        game = self.game_dir()

        def done(result):
            shot, created = result
            self.reload_versions()
            state = T("保存しました") if created else T("同じ内容が保存済みです")
            self.summary.setText(f"{state}: {shot.name}")

        self._run(lambda _: snapshot.save_snapshot(game), done)

    def _import(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, T("UG TransLoc の保存ファイル(Ancient_Cities_*)"))
        if not paths:
            return

        def done(shots):
            self.reload_versions()
            self.old_box.setCurrentIndex(self.old_box.findData(shots[-1].name))
            self.summary.setText(T("{0} 件を取り込みました。「比較」を押してください。").format(len(shots)))

        self._run(lambda _: [snapshot.import_ug(Path(p)) for p in paths], done)
