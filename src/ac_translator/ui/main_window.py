"""メイン画面。"""

from __future__ import annotations

import threading
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import apply, snapshot
from ..core.classify import EMPTY
from ..core.project import NEEDS_TRANSLATION, S_PENDING, S_REVIEW, STATE_LABELS, Item, Project
from ..core.store import Store
from ..llm.translate import Translator
from ..settings import Settings, data_dir
from .dialogs import DeletedDialog, RestoreDialog
from .diff_tab import DiffTab
from .items import ItemModel, ItemPanel
from .settings_tab import SettingsTab
from .workers import Worker


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Ancient Cities AI翻訳")
        self.resize(1280, 820)
        self.settings = Settings.load()
        self.store = Store(data_dir() / "translations.db")
        self.project: Project | None = None
        self.worker: Worker | None = None
        self.cancel = threading.Event()

        self.model = ItemModel(self)
        self.translate_panel = ItemPanel(self.model)
        self.review_panel = ItemPanel(self.model, fixed_state=S_REVIEW)
        self.diff_tab = DiffTab(lambda: Path(self.settings.game_dir))
        self.settings_tab = SettingsTab(self.settings)

        # 翻訳タブ
        translate = QWidget()
        layout = QVBoxLayout(translate)
        row = QHBoxLayout()
        self.translate_selected = QPushButton("選択を翻訳")
        self.translate_all = QPushButton("差分だけ翻訳")
        self.translate_all.setToolTip("新規・未翻訳・要更新の項目を翻訳します")
        self.apply_selected = QPushButton("選択を適用")
        self.apply_all = QPushButton("適用待ちをすべて適用")
        self.deleted_button = QPushButton("削除されたキー…")
        self.restore_button = QPushButton("復元…")
        self.reload_button = QPushButton("再読み込み")
        for b in (self.translate_selected, self.translate_all, None, self.apply_selected, self.apply_all):
            row.addWidget(b) if b else row.addSpacing(24)
        row.addStretch(1)
        for b in (self.deleted_button, self.restore_button, self.reload_button):
            row.addWidget(b)
        layout.addLayout(row)
        layout.addWidget(self.translate_panel, 1)

        # 要確認タブ
        review = QWidget()
        layout = QVBoxLayout(review)
        row = QHBoxLayout()
        self.repair_button = QPushButton("LLM で再修正")
        self.repair_button.setToolTip("選択した行を直します。未選択なら一覧のすべて")
        row.addWidget(self.repair_button)
        row.addWidget(QLabel("検査に通らなかった訳は適用されません。手で直すか、再修正してください。"), 1)
        layout.addLayout(row)
        layout.addWidget(self.review_panel, 1)

        self.tabs = QTabWidget()
        self.tabs.addTab(translate, "翻訳")
        self.tabs.addTab(self.diff_tab, "更新差分")
        self.tabs.addTab(review, "要確認")
        self.tabs.addTab(self.settings_tab, "設定")
        self.setCentralWidget(self.tabs)

        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.cancel_button = QPushButton("中断")
        self.counts = QLabel()
        bar = self.statusBar()
        bar.addPermanentWidget(self.counts)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.cancel_button)
        self.progress.hide()
        self.cancel_button.hide()

        # 進捗の通知は多いので、表の更新はまとめる
        self.refresh_timer = QTimer(self, interval=700, timeout=self._refresh)

        self.translate_selected.clicked.connect(lambda: self.translate(self.translate_panel.selected()))
        self.translate_all.clicked.connect(self._translate_needed)
        self.apply_selected.clicked.connect(lambda: self.apply_items(self.translate_panel.selected()))
        self.apply_all.clicked.connect(lambda: self.apply_items(self.model.items))
        self.deleted_button.clicked.connect(self._deleted)
        self.restore_button.clicked.connect(self._restore)
        self.reload_button.clicked.connect(self.load_project)
        self.repair_button.clicked.connect(self._repair)
        self.cancel_button.clicked.connect(self._cancel)
        for panel in (self.translate_panel, self.review_panel):
            panel.save_requested.connect(self._save_item)
            panel.discard_requested.connect(self._discard_item)
        self.diff_tab.translate_requested.connect(self._show_changes)
        self.settings_tab.saved.connect(self.load_project)

        self.diff_tab.reload_versions()
        self._set_busy(False)
        if self.settings_tab.game.text() and self.settings_tab.mod.currentText():
            self.settings_tab.apply_to_settings()
            QTimer.singleShot(0, self.load_project)
        else:
            self.tabs.setCurrentWidget(self.settings_tab)

    # --- 共通 ----------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.worker is not None

    def _set_busy(self, busy: bool, cancellable: bool = False) -> None:
        ready = self.project is not None and not busy
        for b in (
            self.translate_selected,
            self.translate_all,
            self.apply_selected,
            self.apply_all,
            self.deleted_button,
            self.restore_button,
            self.repair_button,
        ):
            b.setEnabled(ready)
        self.reload_button.setEnabled(not busy)
        self.settings_tab.save_button.setEnabled(not busy)
        for panel in (self.translate_panel, self.review_panel):
            panel.set_busy(not ready)
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy and cancellable)
        self.cancel_button.setEnabled(True)

    def _start(self, work, done, message: str, cancellable: bool = False) -> None:
        self.statusBar().showMessage(message)
        self.progress.setRange(0, 0)
        worker = Worker(work, self)
        self.worker = worker

        def finish():
            self.worker = None
            self.refresh_timer.stop()
            self._set_busy(False)
            self._refresh()

        def succeeded(result):
            finish()
            done(result)

        def failed(text):
            finish()
            self.statusBar().showMessage("失敗しました")
            QMessageBox.warning(self, "エラー", text)

        worker.succeeded.connect(succeeded)
        worker.failed.connect(failed)
        worker.progress.connect(self._on_progress)
        self._set_busy(True, cancellable)
        worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.progress.setFormat(f"{done} / {total}")

    def _refresh(self) -> None:
        self.model.refresh()
        self.translate_panel.refresh()
        self.review_panel.refresh()
        self._update_counts()

    def _update_counts(self) -> None:
        if self.project is None:
            self.counts.setText("")
            return
        c = Counter(i.state for i in self.model.items)
        self.counts.setText("  ".join(f"{label} {c[key]}" for key, label in STATE_LABELS.items() if c[key] and key != EMPTY))
        self.tabs.setTabText(2, f"要確認 ({c[S_REVIEW]})" if c[S_REVIEW] else "要確認")

    # --- 読み込み ------------------------------------------------------------

    def load_project(self) -> None:
        if self.busy:
            return
        game, mod = self.settings.game_dir, self.settings.mod_dir
        if not game or not mod:
            self.tabs.setCurrentWidget(self.settings_tab)
            self.statusBar().showMessage("ゲームと翻訳 mod のフォルダを指定してください")
            return
        self.project = None
        self.model.set_items([])
        self.settings_tab.language.setText("未読み込み")
        self._update_counts()

        def work(_):
            project = Project(game, mod, self.store).load()
            shot, created = snapshot.save_snapshot(project.game_dir)
            return project, shot, created

        def done(result):
            project, shot, created = result
            self.project = project
            self.model.set_items(project.items)
            lang = project.language
            self.settings_tab.language.setText(f"{lang.name} ({lang.iso}) / ゲーム版 {project.version}")
            self.diff_tab.reload_versions()
            self._set_busy(False)
            self._update_counts()
            note = f"読み込みました: {lang.name} / {len(project.items)} 項目"
            if created:
                note += f" / 英語原文を版 {shot.name} として保存しました"
            if project.deleted:
                note += f" / 原文にないキー {len(project.deleted)} 件"
            self.statusBar().showMessage(note)
            if project.problems:
                QMessageBox.warning(self, "読めないファイル", "\n".join(project.problems[:20]))

        self._start(work, done, "読み込み中…")

    # --- 翻訳 ----------------------------------------------------------------

    def _translate_needed(self) -> None:
        # 差分タブから絞り込んでいる間は、その範囲だけを対象にする
        scoped = self.translate_panel.proxy.ids is not None
        items = self.translate_panel.visible() if scoped else self.model.items
        self.translate([i for i in items if i.state in NEEDS_TRANSLATION])

    def _repair(self) -> None:
        items = self.review_panel.selected() or self.review_panel.visible()
        self.translate([i for i in items if i.state == S_REVIEW], repair=True)

    def translate(self, items: list[Item], repair: bool = False) -> None:
        items = [i for i in items if i.kind != EMPTY]
        if self.busy or self.project is None:
            return
        if not items:
            self.statusBar().showMessage("対象の項目がありません")
            return
        self.settings_tab.apply_to_settings()
        s = self.settings
        self.cancel = threading.Event()
        try:
            client = self.settings_tab.client(self.cancel)
            if not client.model:
                raise ValueError("モデルを指定してください")
        except Exception as e:
            self.tabs.setCurrentWidget(self.settings_tab)
            QMessageBox.information(self, "接続設定", str(e))
            return
        chars = sum(len(i.source) for i in items)
        verb = "再修正" if repair else "翻訳"
        answer = QMessageBox.question(
            self,
            verb,
            f"{len(items)} 項目(原文 {chars:,} 文字)を {verb}します。\n"
            f"送信先: {client.base_url}\nモデル: {client.model}\n\n開始しますか?",
        )
        if answer != QMessageBox.Yes:
            client.close()
            return
        project = self.project

        def work(worker):
            translator = Translator(
                project,
                client,
                concurrency=s.concurrency,
                batch_chars=s.batch_chars,
                max_repairs=s.max_repairs,
                instructions=s.instructions,
                glossary=s.glossary,
                progress=worker.progress.emit,
            )
            try:
                return translator.repair(items) if repair else translator.run(items)
            finally:
                client.close()

        def done(summary):
            text = f"合格 {summary.done} / 要確認 {summary.review} / 失敗 {summary.failed}"
            if summary.cancelled:
                text = "中断しました。" + text
            self.statusBar().showMessage(text)
            if summary.errors:
                QMessageBox.warning(self, verb, text + "\n\n" + "\n".join(summary.errors[:10]))

        self._start(work, done, f"{verb}中…", cancellable=True)
        self.refresh_timer.start()

    def _cancel(self) -> None:
        self.cancel.set()
        self.cancel_button.setEnabled(False)
        self.statusBar().showMessage("中断しています。送信済みの分が返るまで待ちます…")

    def _save_item(self, item: Item, text: str) -> None:
        if self.busy or self.project is None:
            return
        result = self.project.set_translation(item, text)
        self._refresh()
        self.statusBar().showMessage("保存しました(適用待ち)" if result.ok else "保存しました。検査に通らないため要確認です")

    def _discard_item(self, item: Item) -> None:
        if self.busy or self.project is None:
            return
        self.project.discard(item)
        self.translate_panel.target.document().setModified(False)
        self.review_panel.target.document().setModified(False)
        self._refresh()

    def _show_changes(self, ids: set) -> None:
        self.translate_panel.show_ids(ids)
        self.tabs.setCurrentIndex(0)

    # --- 書き込み ------------------------------------------------------------

    def apply_items(self, items: list[Item], confirm: bool = True, force: bool = False) -> None:
        if self.busy or self.project is None:
            return
        pending = [i for i in items if i.state == S_PENDING]
        if not pending:
            self.statusBar().showMessage("適用待ちの項目がありません")
            return
        files = len({i.file for i in pending})
        if confirm:
            answer = QMessageBox.question(
                self,
                "適用",
                f"{len(pending)} 項目を {files} ファイルに書き込みます。\n"
                f"書き込み先: {self.project.mod_dir}\n事前にバックアップします。\n\n適用しますか?",
            )
            if answer != QMessageBox.Yes:
                return
        project = self.project

        def done(result):
            self.statusBar().showMessage(f"{result.applied} 項目を {result.files} ファイルに適用しました")
            if result.failed:
                QMessageBox.warning(self, "適用", "\n".join(result.failed[:20]))
            if result.conflicts:
                self._resolve_conflicts(pending, result.conflicts)

        self._start(lambda _: apply.apply_translations(project, pending, force), done, "適用中…")

    def _resolve_conflicts(self, pending: list[Item], conflicts: list[str]) -> None:
        answer = QMessageBox.question(
            self,
            "外部で変更されたファイル",
            "読み込んだ後に次のファイルが変更されています。\n\n"
            + "\n".join(conflicts[:15])
            + "\n\n現在の内容を残したまま、訳した項目だけを書き込みますか?\n"
            "「No」なら書き込みません。再読み込みで内容を確認できます。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            wanted = set(conflicts)
            self.apply_items([i for i in pending if i.file in wanted], confirm=False, force=True)

    def _deleted(self) -> None:
        if not self.project.deleted:
            QMessageBox.information(self, "削除されたキー", "原文にないキーはありません。")
            return
        dialog = DeletedDialog(self.project.deleted, self)
        if dialog.exec() != DeletedDialog.Accepted:
            return
        result = apply.remove_deleted(self.project, dialog.selected())
        self.statusBar().showMessage(f"{result.applied} 件のキーを削除しました")
        problems = result.failed + [f"外部で変更されているため削除していません: {f}" for f in result.conflicts]
        if problems:
            QMessageBox.warning(self, "削除されたキー", "\n".join(problems[:20]))

    def _restore(self) -> None:
        dialog = RestoreDialog(self.project.mod_dir, self)
        if dialog.list.count() == 0:
            QMessageBox.information(self, "復元", "バックアップはまだありません。")
            return
        if dialog.exec() != RestoreDialog.Accepted or not dialog.selected():
            return
        answer = QMessageBox.question(
            self, "復元", "選んだ時点の内容でファイルを上書きします。現在の内容もバックアップします。\n\n復元しますか?"
        )
        if answer != QMessageBox.Yes:
            return
        try:
            count = apply.restore(self.project, Path(dialog.selected()))
        except Exception as e:
            QMessageBox.warning(self, "復元", str(e))
            return
        self.load_project()
        self.statusBar().showMessage(f"{count} ファイルを復元しました")

    def closeEvent(self, event):
        self.cancel.set()
        if self.worker is not None:
            self.worker.wait()
        self.diff_tab.wait()
        self.settings_tab.wait()
        self.store.close()
        super().closeEvent(event)
