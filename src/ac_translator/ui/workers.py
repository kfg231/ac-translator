"""通信や読み込みを画面と別のスレッドで実行する。"""

from __future__ import annotations

import traceback
from collections.abc import Callable

from PySide6.QtCore import QThread, Signal


class Worker(QThread):
    progress = Signal(int, int)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, work: Callable[["Worker"], object], parent=None):
        super().__init__(parent)
        self._work = work

    def run(self) -> None:
        try:
            result = self._work(self)
        except Exception as e:  # 画面に出すためすべて受け取る
            traceback.print_exc()
            self.failed.emit(str(e) or type(e).__name__)
        else:
            self.succeeded.emit(result)
