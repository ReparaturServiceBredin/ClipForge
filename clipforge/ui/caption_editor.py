"""Untertitel-Editor: Transkript-Fehler pro Satz korrigieren (Zeiten bleiben erhalten)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..analyze.sentences import split_sentences
from ..captions.ass import retime_words
from ..core.types import Clip, Transcript, Word
from .clip_list import fmt_time


class CaptionEditor(QWidget):
    edited = Signal(object)  # Clip
    seekRequested = Signal(float)
    replaceAllRequested = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.clip: Clip | None = None
        self.transcript: Transcript | None = None
        self._groups: list[list[Word]] = []
        self._loading = False

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Zeit", "Text (doppelklicken zum Bearbeiten)"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.table.itemChanged.connect(self._on_changed)
        self.table.cellClicked.connect(self._on_click)

        self.find = QLineEdit(placeholderText="Suchen")
        self.repl = QLineEdit(placeholderText="Ersetzen durch")
        btn_repl = QPushButton("In allen Clips ersetzen")
        btn_repl.clicked.connect(lambda: self.find.text() and self.replaceAllRequested.emit(self.find.text(),
                                                                                             self.repl.text()))
        self.btn_reset = QPushButton("Original wiederherstellen")
        self.btn_reset.clicked.connect(self._reset)
        self.lbl = QLabel("")
        self.lbl.setObjectName("Subtle")
        row = QHBoxLayout()
        row.addWidget(self.find)
        row.addWidget(self.repl)
        row.addWidget(btn_repl)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)
        bottom = QHBoxLayout()
        bottom.addWidget(self.lbl, 1)
        bottom.addWidget(self.btn_reset)
        lay.addLayout(bottom)

    def set_clip(self, clip: Clip | None, transcript: Transcript | None) -> None:
        self.clip, self.transcript = clip, transcript
        self._loading = True
        self.table.setRowCount(0)
        self._groups = []
        if clip and transcript:
            words = clip.caption_words(transcript)
            for s in split_sentences(words):
                self._groups.append(words[s.i0:s.i1 + 1])
            self.table.setRowCount(len(self._groups))
            for r, g in enumerate(self._groups):
                t = QTableWidgetItem(fmt_time(g[0].start))
                t.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                t.setForeground(Qt.gray)
                self.table.setItem(r, 0, t)
                self.table.setItem(r, 1, QTableWidgetItem(" ".join(w.text for w in g)))
            self.table.resizeRowsToContents()
            self.lbl.setText("✎ bearbeitet" if clip.edited_words is not None else "Original-Transkript")
        self.btn_reset.setEnabled(bool(clip and clip.edited_words is not None))
        self._loading = False

    def _on_click(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._groups):
            self.seekRequested.emit(self._groups[row][0].start)

    def _on_changed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != 1 or not self.clip or not self.transcript:
            return
        r = item.row()
        new_words = retime_words(self._groups[r], item.text())
        self._groups[r] = new_words or self._groups[r][:0]
        self.clip.edited_words = [w for g in self._groups for w in g]
        self.lbl.setText("✎ bearbeitet")
        self.btn_reset.setEnabled(True)
        self.edited.emit(self.clip)

    def _reset(self) -> None:
        if self.clip:
            self.clip.edited_words = None
            self.set_clip(self.clip, self.transcript)
            self.edited.emit(self.clip)


def replace_in_clip(clip: Clip, transcript: Transcript, find: str, repl: str) -> int:
    """Ersetzt Text in den Untertiteln eines Clips, gibt Anzahl der Treffer zurück."""
    words = clip.caption_words(transcript)
    groups = [words[s.i0:s.i1 + 1] for s in split_sentences(words)]
    hits = 0
    out: list[Word] = []
    for g in groups:
        text = " ".join(w.text for w in g)
        if find in text:
            hits += text.count(find)
            out += retime_words(g, text.replace(find, repl))
        else:
            out += g
    if hits:
        clip.edited_words = out
    return hits
