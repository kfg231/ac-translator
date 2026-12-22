"""RPM(1分あたりのリクエスト数)の上限を守る安全装置。"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager

WINDOW = 60.0
NEAR = 0.2  # 残りの枠が上限のこの割合を切ったら、並列数を下げ始める


class Limiter:
    """直近1分の送信数を数え、上限に近づくほど同時に送る数を減らす。

    同時に送る数は max_concurrency を超えない(RPM を大きくしても増えない)。rpm=0 は無制限。
    """

    def __init__(self, max_concurrency: int = 4, rpm: int = 0, clock: Callable[[], float] = time.monotonic):
        self._cond = threading.Condition()
        self._clock = clock
        self._sent: deque[float] = deque()
        self._in_flight = 0
        self.configure(max_concurrency, rpm)

    def configure(self, max_concurrency: int, rpm: int) -> None:
        """送信の記録は残したまま、上限を変える。"""
        with self._cond:
            self.max_concurrency = max(1, max_concurrency)
            self.rpm = max(0, rpm)
            self._cond.notify_all()

    def limit(self) -> int:
        """今、同時に送ってよい数。0 は枠が空くまで待つ。"""
        with self._cond:
            return self._limit()

    def _limit(self) -> int:
        now = self._clock()
        while self._sent and now - self._sent[0] >= WINDOW:
            self._sent.popleft()
        if not self.rpm:
            return self.max_concurrency
        remaining = max(0, self.rpm - len(self._sent))
        margin = max(1, math.ceil(self.rpm * NEAR))
        if remaining >= margin:
            return self.max_concurrency
        return math.ceil(self.max_concurrency * remaining / margin)

    @contextmanager
    def slot(self, cancel: threading.Event) -> Iterator[bool]:
        """送信の枠が空くまで待つ。中断されたら False を渡す。"""
        with self._cond:
            while not cancel.is_set() and self._in_flight >= self._limit():
                self._cond.wait(0.2)  # 中断と、時間の経過で枠が空くのを確認する
            granted = not cancel.is_set()
            if granted:
                self._sent.append(self._clock())
                self._in_flight += 1
        try:
            yield granted
        finally:
            if granted:
                with self._cond:
                    self._in_flight -= 1
                    self._cond.notify_all()
