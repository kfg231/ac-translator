import sys

from PySide6.QtCore import QLibraryInfo, QTranslator
from PySide6.QtWidgets import QApplication, QMessageBox

from ac_translator.i18n import JA, T, set_language
from ac_translator.settings import Settings, data_dir, prepare_data_dir
from ac_translator.ui.main_window import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("ACTranslator")
    app.setStyle("Fusion")
    try:
        prepare_data_dir()
    except OSError as e:
        set_language("auto")
        message = T("データの保存先を用意できません。書き込めるフォルダにアプリを置いてください。\n{0}\n{1}")
        QMessageBox.critical(None, "ACTranslator", message.format(data_dir(), e))
        sys.exit(1)
    if set_language(Settings.load().ui_language) == JA:
        # Yes/No/Cancel などの標準ボタンも日本語にする
        translator = QTranslator(app)
        if translator.load("qtbase_ja", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(translator)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
