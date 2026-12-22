"""パス、接続、翻訳の設定。"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.project import find_game_dir, find_language_mods
from ..llm.client import ANTHROPIC, OPENAI, Client, normalize_base_url
from ..settings import Settings, load_api_key, save_api_key
from .workers import Worker


def _with_button(widget: QWidget, *buttons: QPushButton) -> QWidget:
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(widget, 1)
    for b in buttons:
        row.addWidget(b)
    return box


class SettingsTab(QWidget):
    saved = Signal()

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self._worker: Worker | None = None

        # フォルダ
        paths = QGroupBox("フォルダ")
        form = QFormLayout(paths)
        self.game = QLineEdit(settings.game_dir)
        self.mod = QComboBox(editable=True)
        self.mod.addItems([str(p) for p in find_language_mods()])
        self.mod.setCurrentText(settings.mod_dir or self.mod.itemText(0))
        game_browse, game_detect, mod_browse = QPushButton("参照…"), QPushButton("自動検出"), QPushButton("参照…")
        form.addRow("ゲームのデータ(…\\Ancient\\Data\\Ancient)", _with_button(self.game, game_detect, game_browse))
        form.addRow("翻訳 mod", _with_button(self.mod, mod_browse))
        self.language = QLabel("未読み込み")
        form.addRow("翻訳先の言語", self.language)

        # 接続
        conn = QGroupBox("LLM への接続")
        form = QFormLayout(conn)
        self.provider = QComboBox()
        self.provider.addItem("OpenAI 互換", OPENAI)
        self.provider.addItem("Anthropic 互換", ANTHROPIC)
        self.provider.setCurrentIndex(max(self.provider.findData(settings.provider), 0))
        self.base_url = QLineEdit(settings.base_url)
        self.base_url.setPlaceholderText("例: https://api.openai.com  (/v1 は省略できます)")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("Windows の資格情報マネージャーに保存します")
        self.model = QComboBox(editable=True)
        self.model.setCurrentText(settings.model)
        self.fetch_button = QPushButton("モデル一覧を取得")
        self.test_button = QPushButton("接続テスト")
        form.addRow("方式", self.provider)
        form.addRow("Base URL", self.base_url)
        form.addRow("API キー", self.api_key)
        form.addRow("モデル", _with_button(self.model, self.fetch_button))
        self.status = QLabel()
        self.status.setWordWrap(True)
        form.addRow(self.test_button, self.status)

        # 翻訳
        trans = QGroupBox("翻訳")
        form = QFormLayout(trans)
        self.concurrency = QSpinBox(minimum=1, maximum=32, value=settings.concurrency)
        self.batch_chars = QSpinBox(minimum=200, maximum=40000, singleStep=500, value=settings.batch_chars)
        self.max_repairs = QSpinBox(minimum=0, maximum=10, value=settings.max_repairs)
        self.instructions = QPlainTextEdit(settings.instructions)
        self.instructions.setPlaceholderText("例: 説明文は「です・ます」調にする")
        self.instructions.setMaximumHeight(90)
        self.instructions.setTabChangesFocus(True)
        form.addRow("同時に送る数", self.concurrency)
        form.addRow("1回に送る原文の文字数", self.batch_chars)
        form.addRow("自動修正の回数", self.max_repairs)
        form.addRow("追加の指示", self.instructions)
        self.glossary = QTableWidget(0, 2)
        self.glossary.setHorizontalHeaderLabels(["英語", "訳語"])
        self.glossary.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.glossary.setMinimumHeight(140)
        for en, tr in settings.glossary:
            self._add_term(en, tr)
        add, remove = QPushButton("行を追加"), QPushButton("選択行を削除")
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.addWidget(self.glossary)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        col.addLayout(row)
        form.addRow("用語集", box)

        content = QWidget()
        inner = QVBoxLayout(content)
        for group in (paths, conn, trans):
            inner.addWidget(group)
        inner.addStretch(1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(content)

        self.save_button = QPushButton("保存して読み込み")
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.save_button)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
        layout.addLayout(bottom)

        game_detect.clicked.connect(self._detect)
        game_browse.clicked.connect(lambda: self._browse(self.game.setText, self.game.text()))
        mod_browse.clicked.connect(lambda: self._browse(self.mod.setCurrentText, self.mod.currentText()))
        add.clicked.connect(lambda: self._add_term("", ""))
        remove.clicked.connect(self._remove_terms)
        self.fetch_button.clicked.connect(self._fetch_models)
        self.test_button.clicked.connect(self._test)
        self.save_button.clicked.connect(self.save)
        self.provider.currentIndexChanged.connect(self._load_key)
        self.base_url.editingFinished.connect(self._load_key)
        if not self.game.text():
            self._detect()
        self._load_key()

    def _detect(self) -> None:
        found = find_game_dir()
        if found:
            self.game.setText(str(found))

    def _browse(self, setter, current: str) -> None:
        path = QFileDialog.getExistingDirectory(self, "フォルダを選択", current)
        if path:
            setter(path)

    def _add_term(self, en: str, tr: str) -> None:
        row = self.glossary.rowCount()
        self.glossary.insertRow(row)
        self.glossary.setItem(row, 0, QTableWidgetItem(en))
        self.glossary.setItem(row, 1, QTableWidgetItem(tr))

    def _remove_terms(self) -> None:
        for row in sorted({i.row() for i in self.glossary.selectedIndexes()}, reverse=True):
            self.glossary.removeRow(row)

    def _load_key(self) -> None:
        # 入力中のキーは残し、保存済みの表示だけを接続先に合わせて入れ替える
        if self.api_key.isModified():
            return
        try:
            self.api_key.setText(load_api_key(self.provider.currentData(), self._url()))
        except Exception as e:
            self.status.setText(f"APIキーを読み込めません: {e}")

    def _url(self) -> str:
        return normalize_base_url(self.base_url.text())

    def client(self, cancel=None) -> Client:
        """画面の現在の値で作る。"""
        return Client(
            self.provider.currentData(),
            self.base_url.text(),
            self.api_key.text(),
            self.model.currentText().strip(),
            cancel=cancel,
        )

    def _connect(self, label: str, call, done) -> None:
        try:
            client = self.client()
        except Exception as e:
            self.status.setText(str(e))
            return
        self.status.setText(label)
        self.fetch_button.setEnabled(False)
        self.test_button.setEnabled(False)
        client.attempts = 2
        self._worker = Worker(lambda _: call(client), self)
        self._worker.succeeded.connect(done)
        self._worker.failed.connect(lambda m: self.status.setText(f"失敗: {m}"))
        self._worker.finished.connect(client.close)
        self._worker.finished.connect(lambda: self.fetch_button.setEnabled(True))
        self._worker.finished.connect(lambda: self.test_button.setEnabled(True))
        self._worker.start()

    def _fetch_models(self) -> None:
        def done(models):
            current = self.model.currentText()
            self.model.clear()
            self.model.addItems(models)
            self.model.setCurrentText(current or (models[0] if models else ""))
            self.status.setText(f"モデルを {len(models)} 件取得しました。")

        self._connect("モデル一覧を取得中…", lambda c: c.list_models(), done)

    def _test(self) -> None:
        self._connect("接続を確認中…", lambda c: c.test(), self.status.setText)

    def wait(self) -> None:
        if self._worker is not None:
            self._worker.wait()

    def apply_to_settings(self) -> None:
        s = self.settings
        s.game_dir = self.game.text().strip()
        s.mod_dir = self.mod.currentText().strip()
        s.provider = self.provider.currentData()
        s.base_url = self.base_url.text().strip()
        s.model = self.model.currentText().strip()
        s.concurrency = self.concurrency.value()
        s.batch_chars = self.batch_chars.value()
        s.max_repairs = self.max_repairs.value()
        s.instructions = self.instructions.toPlainText()
        cell = lambda r, c: (self.glossary.item(r, c).text() if self.glossary.item(r, c) else "").strip()
        terms = [[cell(r, 0), cell(r, 1)] for r in range(self.glossary.rowCount())]
        s.glossary = [t for t in terms if t[0] and t[1]]

    def save(self) -> None:
        self.apply_to_settings()
        try:
            self.settings.save()
            if self.settings.base_url:
                save_api_key(self.settings.provider, self._url(), self.api_key.text().strip())
                self.api_key.setModified(False)
        except Exception as e:
            self.status.setText(f"保存できません: {e}")
            return
        self.saved.emit()
