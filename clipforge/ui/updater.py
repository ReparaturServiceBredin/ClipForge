"""Update-Prüfung beim Start und Update-Dialog (Download mit Fortschritt, Installer starten)."""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QTextBrowser, QVBoxLayout)

from .. import APP_NAME, __version__
from .. import update as upd
from ..config.settings import Settings, save_settings
from .workers import Job, run_async

log = logging.getLogger(__name__)


class UpdateDialog(QDialog):
    def __init__(self, info: upd.UpdateInfo, settings: Settings, parent=None):
        super().__init__(parent)
        self.info, self.s = info, settings
        self.job: Job | None = None
        self.setWindowTitle(f"{APP_NAME} – Update verfügbar")
        self.setMinimumWidth(520)
        title = QLabel(f"Version {info.version} ist verfügbar")
        title.setObjectName("Title")
        sub = QLabel(f"Installiert: {__version__}")
        sub.setObjectName("Subtle")
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(info.notes or "_Keine Versionshinweise._")
        notes.setMaximumHeight(220)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        self.lbl = QLabel("")
        self.lbl.setObjectName("Subtle")
        self.lbl.setWordWrap(True)
        self.self_update = upd.can_self_update(info)
        self.btn_go = QPushButton("Jetzt aktualisieren" if self.self_update else "Download-Seite öffnen")
        self.btn_go.setObjectName("Primary")
        self.btn_go.clicked.connect(self._go)
        self.btn_skip = QPushButton("Diese Version überspringen")
        self.btn_skip.clicked.connect(self._skip)
        self.btn_later = QPushButton("Später")
        self.btn_later.clicked.connect(self.reject)
        if not self.self_update:
            self.lbl.setText("Die portable Version kann sich nicht selbst ersetzen. Lade die neue Version herunter "
                             "und entpacke sie über die alte – Projekte und Einstellungen bleiben erhalten.")
        btns = QHBoxLayout()
        btns.addWidget(self.btn_skip)
        btns.addStretch(1)
        btns.addWidget(self.btn_later)
        btns.addWidget(self.btn_go)
        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addWidget(notes)
        lay.addWidget(self.bar)
        lay.addWidget(self.lbl)
        lay.addLayout(btns)

    def _skip(self) -> None:
        self.s.skipped_version = self.info.version
        try:
            save_settings(self.s)
        except OSError:
            pass
        self.reject()

    def _go(self) -> None:
        if not self.self_update:
            QDesktopServices.openUrl(QUrl(self.info.page_url))
            self.accept()
            return
        if self.job:
            self.job.cancel()
            return
        self.bar.setVisible(True)
        self.btn_go.setText("Abbrechen")
        self.btn_skip.setEnabled(False)
        self.btn_later.setEnabled(False)
        info = self.info
        self.job = Job("Update", lambda progress, cancel: upd.download_update(info, progress, cancel))
        self.job.progress.connect(self._prog)
        self.job.finished.connect(self._downloaded)
        self.job.failed.connect(lambda m, d: self._end(f"Download fehlgeschlagen: {m} {d}"))
        self.job.cancelled.connect(lambda: self._end("Abgebrochen."))
        self.job.start()

    def _prog(self, f: float, msg: str) -> None:
        if f >= 0:
            self.bar.setValue(int(f * 1000))
        self.lbl.setText(msg)

    def _end(self, msg: str) -> None:
        self.job = None
        self.lbl.setText(msg)
        self.btn_go.setText("Erneut versuchen")
        self.btn_skip.setEnabled(True)
        self.btn_later.setEnabled(True)

    def _downloaded(self, setup) -> None:
        self.job = None
        self.lbl.setText("Installiere … ClipForge startet danach automatisch neu.")
        try:
            upd.launch_installer(setup)
        except OSError as exc:
            self._end(f"Installer konnte nicht gestartet werden: {exc}")
            return
        self.accept()
        main = self.parent()
        if main is not None:
            main.close()  # speichert Projekt + Einstellungen
        QApplication.quit()

    def reject(self) -> None:
        if self.job:
            self.job.cancel()
            self.job.wait(3000)
        super().reject()


def check_updates(parent, settings: Settings, manual: bool = False) -> None:
    """Prüft im Hintergrund auf ein neues Release. manual=True meldet auch "aktuell" und Fehler."""

    def done(info, exc):
        if exc is not None:
            log.info("Update-Prüfung fehlgeschlagen: %s", exc)
            if manual:
                QMessageBox.warning(parent, APP_NAME, f"Update-Prüfung fehlgeschlagen:\n{exc}\n\n"
                                    f"Manuell: {upd.RELEASES_PAGE}")
            return
        if info is None:
            if manual:
                QMessageBox.information(parent, APP_NAME, f"ClipForge {__version__} ist aktuell.")
            return
        if not manual and info.version == settings.skipped_version:
            return
        if getattr(parent, "job", None) is not None and not manual:
            return  # nicht mitten in einen Export platzen
        UpdateDialog(info, settings, parent).exec()

    run_async(upd.check_for_update, done)


__all__ = ["UpdateDialog", "check_updates", "Qt"]
