"""Log-Fenster: leitet Python-Logging thread-sicher in ein Textfeld."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from ..config.logging_setup import log_file_path


class _Bridge(QObject):
    line = Signal(str, int)


class QtLogHandler(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.bridge = _Bridge()
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bridge.line.emit(self.format(record), record.levelno)
        except Exception:
            pass


class LogPanel(QWidget):
    MAX_LINES = 3000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setMaximumBlockCount(self.MAX_LINES)
        f = QFont("Consolas")
        f.setStyleHint(QFont.Monospace)
        f.setPointSize(9)
        self.text.setFont(f)
        btn_clear = QPushButton("Leeren")
        btn_clear.clicked.connect(self.text.clear)
        btn_open = QPushButton("Log-Datei öffnen")
        btn_open.clicked.connect(self._open_file)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(btn_open)
        bar.addWidget(btn_clear)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(self.text)
        lay.addLayout(bar)
        self.handler = QtLogHandler()
        self.handler.bridge.line.connect(self.append)
        logging.getLogger().addHandler(self.handler)

    def append(self, line: str, level: int) -> None:
        color = {logging.WARNING: "#FFC857", logging.ERROR: "#FF5470", logging.CRITICAL: "#FF5470"}.get(level)
        if color:
            self.text.appendHtml(f'<span style="color:{color}">{line.replace("<", "&lt;")}</span>')
        else:
            self.text.appendPlainText(line)
        self.text.moveCursor(QTextCursor.End)

    def _open_file(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_file_path())))

    def detach(self) -> None:
        logging.getLogger().removeHandler(self.handler)
