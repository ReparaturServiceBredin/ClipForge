"""Abbruch-Token, Fortschritts-Reporter und nutzerfreundliche Fehler."""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

# progress(fraction 0..1 oder -1 für unbestimmt, nachricht)
ProgressFn = Callable[[float, str], None]


class Cancelled(Exception):
    """Wird geworfen, wenn der Nutzer einen Job abbricht."""


class UserError(Exception):
    """Fehler mit einer verständlichen Meldung für den Nutzer."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint

    def __str__(self) -> str:
        base = super().__str__()
        return f"{base}\n\n{self.hint}" if self.hint else base


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._callbacks: list[Callable[[], None]] = []

    def cancel(self) -> None:
        self._event.set()
        for cb in list(self._callbacks):
            try:
                cb()
            except Exception:
                pass

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise Cancelled("Vorgang abgebrochen")

    def on_cancel(self, cb: Callable[[], None]) -> None:
        self._callbacks.append(cb)

    def remove_callback(self, cb: Callable[[], None]) -> None:
        try:
            self._callbacks.remove(cb)
        except ValueError:
            pass


NEVER = CancelToken()  # wird nie abgebrochen


def null_progress(_f: float, _m: str) -> None:
    return None


class Stage:
    """Bildet den Fortschritt einer Teilaufgabe auf einen Bereich des Gesamtfortschritts ab."""

    def __init__(self, progress: Optional[ProgressFn], start: float, end: float, label: str = ""):
        self.progress = progress or null_progress
        self.start, self.end, self.label = start, end, label
        self._last = 0.0

    def __call__(self, fraction: float, message: str = "") -> None:
        now = time.monotonic()
        if fraction < 0:
            self.progress(-1, message or self.label)
            return
        fraction = min(1.0, max(0.0, fraction))
        if fraction < 1.0 and now - self._last < 0.1:  # UI nicht fluten
            return
        self._last = now
        msg = f"{self.label}: {message}" if self.label and message else (message or self.label)
        self.progress(self.start + (self.end - self.start) * fraction, msg)

    def sub(self, start: float, end: float, label: str = "") -> "Stage":
        a = self.start + (self.end - self.start) * start
        b = self.start + (self.end - self.start) * end
        return Stage(self.progress, a, b, label or self.label)
