"""パス、接続、翻訳の設定。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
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
from ..llm.client import ANTHROPIC, OPENAI, Client, LLMError, normalize_base_url, parse_extra_body
from ..settings import Settings, delete_all_api_keys, load_api_key, save_api_key
from .workers import Worker
from ..i18n import AUTO, ENGLISH, JA, T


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

        # 表示言語(どちらの言語の利用者にも分かるように併記する)
        settings_language = settings.ui_language  # 起動時の値。保存で settings は書き換わる
        self.ui_language = QComboBox()
        for label, code in (("自動 / Auto", AUTO), ("日本語", JA), ("English", ENGLISH)):
            self.ui_language.addItem(label, code)
        self.ui_language.setCurrentIndex(max(self.ui_language.findData(settings.ui_language), 0))

        # フォルダ
        paths = QGroupBox(T("フォルダ"))
        form = QFormLayout(paths)
        self.game = QLineEdit(settings.game_dir)
        self.mod = QComboBox(editable=True)
        self.mod.addItems([str(p) for p in find_language_mods()])
        self.mod.setCurrentText(settings.mod_dir or self.mod.itemText(0))
        game_browse, game_detect, mod_browse = QPushButton(T("参照…")), QPushButton(T("自動検出")), QPushButton(T("参照…"))
        form.addRow(T("ゲームのデータ(…\\Ancient\\Data\\Ancient)"), _with_button(self.game, game_detect, game_browse))
        form.addRow(T("翻訳 mod"), _with_button(self.mod, mod_browse))
        self.language = QLabel(T("未読み込み"))
        form.addRow(T("翻訳先の言語"), self.language)

        # 接続
        conn = QGroupBox(T("LLM への接続"))
        form = QFormLayout(conn)
        self.provider = QComboBox()
        self.provider.addItem(T("OpenAI 互換"), OPENAI)
        self.provider.addItem(T("Anthropic 互換"), ANTHROPIC)
        self.provider.setCurrentIndex(max(self.provider.findData(settings.provider), 0))
        self.base_url = QLineEdit(settings.base_url)
        self.base_url.setPlaceholderText(T("例: https://api.openai.com  (/v1 は省略できます)"))
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText(T("Windows の資格情報マネージャーに保存します"))
        self.model = QComboBox(editable=True)
        self.model.setCurrentText(settings.model)
        self.fetch_button = QPushButton(T("モデル一覧を取得"))
        self.test_button = QPushButton(T("接続テスト"))
        form.addRow(T("方式"), self.provider)
        form.addRow("Base URL", self.base_url)
        self.delete_keys_button = QPushButton(T("保存済みの API キーをすべて削除"))
        form.addRow(T("API キー"), _with_button(self.api_key, self.delete_keys_button))
        form.addRow(T("モデル"), _with_button(self.model, self.fetch_button))
        self.extra_body = QPlainTextEdit(settings.extra_body)
        self.extra_body.setPlaceholderText(T('例: "provider": { "only": ["mistral/contributor"] }'))
        self.extra_body.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.extra_body.setMaximumHeight(110)
        self.extra_body.setTabChangesFocus(True)
        self.extra_body.setToolTip(T("翻訳と接続テストのリクエストに、そのまま足します。外側の {} は省略できます"))
        self.extra_body_status = QLabel()
        self.extra_body_status.setWordWrap(True)
        self.extra_body_status.setTextFormat(Qt.PlainText)
        extra = QWidget()
        extra_col = QVBoxLayout(extra)
        extra_col.setContentsMargins(0, 0, 0, 0)
        extra_col.addWidget(self.extra_body)
        extra_col.addWidget(self.extra_body_status)
        form.addRow(T("追加の JSON"), extra)
        self.status = QLabel()
        self.status.setWordWrap(True)
        form.addRow(self.test_button, self.status)

        # 翻訳
        trans = QGroupBox(T("翻訳"))
        form = QFormLayout(trans)
        self.concurrency = QSpinBox(minimum=1, maximum=32, value=settings.concurrency)
        self.rpm = QSpinBox(minimum=0, maximum=100000, value=settings.rpm)
        self.rpm.setSpecialValueText(T("無制限"))
        self.rpm.setToolTip(T("上限に近づくと並列数を自動で下げます。大きくしても並列数は最大並列数を超えません"))
        self.batch_size = QSpinBox(minimum=1, maximum=200, value=settings.batch_size)
        self.batch_chars = QSpinBox(minimum=200, maximum=40000, singleStep=500, value=settings.batch_chars)
        self.max_repairs = QSpinBox(minimum=0, maximum=10, value=settings.max_repairs)
        self.instructions = QPlainTextEdit(settings.instructions)
        self.instructions.setPlaceholderText(T("例: 説明文は「です・ます」調にする"))
        self.instructions.setMaximumHeight(90)
        self.instructions.setTabChangesFocus(True)
        form.addRow(T("最大並列数"), self.concurrency)
        form.addRow(T("RPM 上限(1分あたりのリクエスト数)"), self.rpm)
        form.addRow(T("バッチサイズ(1回に送る最大項目数)"), self.batch_size)
        form.addRow(T("1回に送る原文の最大文字数"), self.batch_chars)
        form.addRow(T("自動修正の回数"), self.max_repairs)
        form.addRow(T("追加の指示"), self.instructions)
        self.glossary = QTableWidget(0, 2)
        self.glossary.setHorizontalHeaderLabels([T("英語"), T("訳語")])
        self.glossary.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.glossary.setMinimumHeight(140)
        for en, tr in settings.glossary:
            self._add_term(en, tr)
        add, remove = QPushButton(T("行を追加")), QPushButton(T("選択行を削除"))
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.addWidget(self.glossary)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        col.addLayout(row)
        form.addRow(T("用語集"), box)

        content = QWidget()
        inner = QVBoxLayout(content)
        language_row = QFormLayout()
        language_row.addRow("表示言語 / Language", self.ui_language)
        # 切り替え前後のどちらでも読めるように併記する
        self.language_note = QLabel(
            "表示言語は、次に起動したときに切り替わります。保存して読み込みを押してください。\n"
            'The language changes the next time you start the app. Press "Save and load".'
        )
        self.language_note.hide()
        # 起動時の設定と違う間だけ出す(保存後も、再起動するまで出し続ける)
        self.ui_language.currentIndexChanged.connect(
            lambda: self.language_note.setVisible(self.ui_language.currentData() != settings_language)
        )
        language_row.addRow("", self.language_note)
        inner.addLayout(language_row)
        for group in (paths, conn, trans):
            inner.addWidget(group)
        inner.addStretch(1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(content)

        self.save_button = QPushButton(T("保存して読み込み"))
        self.reset_button = QPushButton(T("設定をデフォルトに戻す"))
        bottom = QHBoxLayout()
        bottom.addWidget(self.reset_button)  # 保存と押し間違えないよう、反対側に置く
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
        self.reset_button.clicked.connect(self._reset)
        self.delete_keys_button.clicked.connect(self._delete_keys)
        self.provider.currentIndexChanged.connect(self._load_key)
        self.base_url.editingFinished.connect(self._load_key)
        self.extra_body.textChanged.connect(self._check_extra_body)
        self._check_extra_body()
        if not self.game.text():
            self._detect()
        self._load_key()

    def _check_extra_body(self) -> bool:
        """入力のたびに確認して、結果を欄の下に出す。"""
        text = self.extra_body.toPlainText()
        try:
            parse_extra_body(text)
        except LLMError as e:
            self.extra_body_status.setText("✕ " + str(e))
            self.extra_body_status.setStyleSheet("color: #d32f2f;")
            return False
        self.extra_body_status.setText(T("✓ 正しい JSON です") if text.strip() else "")
        self.extra_body_status.setStyleSheet("color: #2e7d32;")
        return True

    def _detect(self) -> None:
        found = find_game_dir()
        if found:
            self.game.setText(str(found))

    def _browse(self, setter, current: str) -> None:
        path = QFileDialog.getExistingDirectory(self, T("フォルダを選択"), current)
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
            self.status.setText(T("APIキーを読み込めません: {0}").format(e))

    def _url(self) -> str:
        return normalize_base_url(self.base_url.text())

    def client(self, cancel=None, limiter=None) -> Client:
        """画面の現在の値で作る。"""
        return Client(
            self.provider.currentData(),
            self.base_url.text(),
            self.api_key.text(),
            self.model.currentText().strip(),
            cancel=cancel,
            limiter=limiter,
            extra_body=self.extra_body.toPlainText(),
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
        self._worker.failed.connect(lambda m: self.status.setText(T("失敗: {0}").format(m)))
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
            self.status.setText(T("モデルを {0} 件取得しました。").format(len(models)))

        self._connect(T("モデル一覧を取得中…"), lambda c: c.list_models(), done)

    def _test(self) -> None:
        self._connect(T("接続を確認中…"), lambda c: c.test(), self.status.setText)

    def wait(self) -> None:
        if self._worker is not None:
            self._worker.wait()

    def _delete_keys(self) -> None:
        answer = QMessageBox.question(
            self,
            T("保存済みの API キーをすべて削除"),
            T("このアプリが Windows の資格情報マネージャーに保存した API キーを、接続先を問わずすべて削除します。\n元に戻せません。\n\n削除しますか?"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            count = delete_all_api_keys()
        except Exception as e:
            self.status.setText(T("APIキーを削除できません: {0}").format(e))
            return
        self.api_key.setText("")  # 残すと「保存して読み込み」でまた保存される
        self.status.setText(T("保存済みの API キーを {0} 件削除しました。").format(count))

    def _reset(self) -> None:
        answer = QMessageBox.question(
            self,
            T("設定をデフォルトに戻す"),
            T("表示言語、フォルダ、翻訳の設定、追加の指示、用語集を初期値に戻します。\n接続の設定(方式、Base URL、API キー、モデル、追加の JSON)は変えません。「保存して読み込み」を押すまで保存されません。\n\n戻しますか?"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self.show_defaults()

    def show_defaults(self) -> None:
        """画面の値だけを初期値にする。接続の設定はそのまま。"""
        d = Settings()
        self.ui_language.setCurrentIndex(self.ui_language.findData(d.ui_language))
        self.game.setText(d.game_dir)
        self._detect()
        self.mod.setCurrentText(d.mod_dir or self.mod.itemText(0))
        self.concurrency.setValue(d.concurrency)
        self.rpm.setValue(d.rpm)
        self.batch_size.setValue(d.batch_size)
        self.batch_chars.setValue(d.batch_chars)
        self.max_repairs.setValue(d.max_repairs)
        self.instructions.setPlainText(d.instructions)
        self.glossary.setRowCount(0)
        for en, tr in d.glossary:
            self._add_term(en, tr)
        self.status.setText(T("初期値に戻しました。反映するには「保存して読み込み」を押してください。"))

    def apply_to_settings(self) -> None:
        s = self.settings
        s.ui_language = self.ui_language.currentData()
        s.game_dir = self.game.text().strip()
        s.mod_dir = self.mod.currentText().strip()
        s.provider = self.provider.currentData()
        s.base_url = self.base_url.text().strip()
        s.model = self.model.currentText().strip()
        s.extra_body = self.extra_body.toPlainText()
        s.concurrency = self.concurrency.value()
        s.rpm = self.rpm.value()
        s.batch_size = self.batch_size.value()
        s.batch_chars = self.batch_chars.value()
        s.max_repairs = self.max_repairs.value()
        s.instructions = self.instructions.toPlainText()
        cell = lambda r, c: (self.glossary.item(r, c).text() if self.glossary.item(r, c) else "").strip()
        terms = [[cell(r, 0), cell(r, 1)] for r in range(self.glossary.rowCount())]
        s.glossary = [t for t in terms if t[0] and t[1]]

    def save(self) -> None:
        if not self._check_extra_body():
            self.status.setText(T("追加の JSON の誤りを直してから保存してください。"))
            self.extra_body.setFocus()
            return
        self.apply_to_settings()
        try:
            self.settings.save()
            if self.settings.base_url:
                save_api_key(self.settings.provider, self._url(), self.api_key.text().strip())
                self.api_key.setModified(False)
        except Exception as e:
            self.status.setText(T("保存できません: {0}").format(e))
            return
        self.saved.emit()
