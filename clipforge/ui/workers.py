"""Hintergrund-Jobs (QThread) mit Fortschritt, Abbruch und Fehlerweitergabe - die UI friert nie ein."""
from __future__ import annotations

import logging
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Qt, QThread, QThreadPool, Signal, Slot

from ..core.jobs import CancelToken, Cancelled, UserError

log = logging.getLogger(__name__)
_running: set["Job"] = set()  # Referenzen halten, bis der Thread wirklich beendet ist


class _Worker(QObject):
    """Lebt im Worker-Thread und führt die eigentliche Arbeit aus."""

    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str, str)
    cancelled = Signal()
    done = Signal()

    def __init__(self, title: str, fn: Callable, token: CancelToken):
        super().__init__()
        self.title, self.fn, self.token = title, fn, token

    @Slot()
    def run(self) -> None:
        try:
            result = self.fn(lambda f, m="": self.progress.emit(float(f), m or ""), self.token)
            if self.token.cancelled:
                self.cancelled.emit()
            else:
                self.finished.emit(result)
        except Cancelled:
            self.cancelled.emit()
        except UserError as exc:
            log.warning("%s: %s", self.title, exc)
            self.failed.emit(exc.args[0] if exc.args else str(exc), exc.hint)
        except Exception as exc:
            log.exception("Fehler in Job '%s'", self.title)
            self.failed.emit(f"{self.title} ist fehlgeschlagen: {exc}", traceback.format_exc(limit=6))
        finally:
            self.done.emit()


class Job(QObject):
    """Führt fn(progress, cancel) in einem eigenen QThread aus.

    Das Job-Objekt selbst bleibt im UI-Thread: alle Signale (und damit verbundene Lambdas)
    werden im UI-Thread ausgeführt, nie im Worker-Thread.
    """

    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str, str)  # Nachricht, Details
    cancelled = Signal()
    done = Signal()  # immer am Ende

    def __init__(self, title: str, fn: Callable[[Callable, CancelToken], Any]):
        super().__init__()
        self.title = title
        self.fn = fn
        self.token = CancelToken()
        self._thread: QThread | None = None
        self._worker: _Worker | None = None

    @Slot(float, str)
    def _on_progress(self, f: float, m: str) -> None:
        self.progress.emit(f, m)

    @Slot(object)
    def _on_finished(self, r) -> None:
        self.finished.emit(r)

    @Slot(str, str)
    def _on_failed(self, m: str, d: str) -> None:
        self.failed.emit(m, d)

    @Slot()
    def _on_cancelled(self) -> None:
        self.cancelled.emit()

    @Slot()
    def _on_done(self) -> None:
        self.done.emit()

    def start(self) -> None:
        self._thread = QThread()
        self._worker = _Worker(self.title, self.fn, self.token)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        w = self._worker
        w.progress.connect(self._on_progress, Qt.QueuedConnection)
        w.finished.connect(self._on_finished, Qt.QueuedConnection)
        w.failed.connect(self._on_failed, Qt.QueuedConnection)
        w.cancelled.connect(self._on_cancelled, Qt.QueuedConnection)
        w.done.connect(self._on_done, Qt.QueuedConnection)
        # quit() direkt im Worker-Thread aufrufen (thread-sicher) - sonst hinge wait() im UI-Thread
        w.done.connect(self._thread.quit, Qt.DirectConnection)
        self._thread.finished.connect(lambda: _running.discard(self))
        _running.add(self)
        self._thread.start()

    def cancel(self) -> None:
        self.token.cancel()

    def wait(self, ms: int = 5000) -> None:
        if self._thread:
            self._thread.wait(ms)


class _Emitter(QObject):
    """Lebt im UI-Thread; liefert das Ergebnis per Queued Connection an den Callback aus."""

    done = Signal(object, object)  # result, exception

    def __init__(self, callback: Callable[[Any, Exception | None], None]):
        super().__init__()
        self.callback = callback
        self.done.connect(self._deliver, Qt.QueuedConnection)

    @Slot(object, object)
    def _deliver(self, result, exc) -> None:
        _keep.discard(self)
        try:
            self.callback(result, exc)
        except Exception:
            log.exception("Fehler im Callback")


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], emitter: _Emitter):
        super().__init__()
        self.fn, self.emitter = fn, emitter
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            self.emitter.done.emit(self.fn(), None)
        except Exception as exc:  # an den Aufrufer weitergeben
            self.emitter.done.emit(None, exc)


_keep: set[_Emitter] = set()


def run_async(fn: Callable[[], Any], on_done: Callable[[Any, Exception | None], None]) -> None:
    """Kleine Hintergrundaufgaben (Thumbnails, Statusabfragen) im Thread-Pool; Callback im UI-Thread."""
    em = _Emitter(on_done)
    _keep.add(em)
    QThreadPool.globalInstance().start(_Task(fn, em))
