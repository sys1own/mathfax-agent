"""Live progress of one run or plan: a line when a step starts, and a heartbeat while it is still working."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

HEARTBEAT_SECS = 7.0
Publish = Callable[[str, str, dict[str, Any]], None]  # (stage, text, extra fields of the step_log)


class Activity:
    """Names the step in flight. Nothing of the model's output passes through here, only counts and times."""

    def __init__(self, publish: Publish, interval: float | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._publish, self._clock = publish, clock
        self._interval = HEARTBEAT_SECS if interval is None else interval
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._stage, self._label, self._text = "", "", ""
        self._started = self._last = clock()
        self._tokens = 0

    def phase(self, stage: str, label: str, text: str) -> None:
        with self._lock:
            self._stage, self._label, self._text, self._tokens = stage, label, text, 0
            self._started = self._last = self._clock()
            self._publish(stage, text, {"phase": label})

    def note(self, stage: str, text: str, mark: str = "info") -> None:
        with self._lock:
            self._last = self._clock()
            self._publish(stage, text, {"mark": mark, **({"phase": self._label} if self._label else {})})

    def tokens(self, count: int) -> None:
        self._tokens = count

    def beat(self) -> None:
        """Publish a heartbeat when the current step has been silent for one interval."""
        with self._lock:
            now = self._clock()
            if not self._label or now - self._last < self._interval:
                return
            self._last = now
            spent = f", ~{self._tokens:,} tokens" if self._tokens else ""
            self._publish(self._stage, f"{self._text} in progress ({now - self._started:.0f}s elapsed{spent})",
                          {"phase": self._label, "heartbeat": True})

    def __enter__(self) -> Activity:
        def tick() -> None:
            while not self._stop.wait(min(0.5, self._interval / 2)):
                self.beat()

        self._thread = threading.Thread(target=tick, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5.0)
