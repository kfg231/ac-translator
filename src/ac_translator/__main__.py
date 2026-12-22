import sys

from PySide6.QtCore import QLibraryInfo, QTranslator
from PySide6.QtWidgets import QApplication

from ac_translator.i18n import JA, set_language
from ac_translator.settings import Settings
from ac_translator.ui.main_window import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("ACTranslator")
    app.setStyle("Fusion")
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
