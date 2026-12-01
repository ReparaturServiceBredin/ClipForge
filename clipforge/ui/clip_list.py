"""Clip-Liste: Thumbnail, Auswahl-Checkbox, Score, Titel, Dauer, Start, Status - sortierbar."""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from ..core.types import Clip

COLS = ["", "Vorschau", "Score", "Titel", "Dauer", "Start", "✓"]
SORT_ROLE = Qt.UserRole + 1
THUMB_W, THUMB_H = 96, 54


def fmt_time(t: float) -> str:
    m, s = divmod(max(0.0, t), 60)
    h, m = divmod(int(m), 60)
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m}:{s:04.1f}"


def score_color(score: int) -> QColor:
    if score >= 80:
        return QColor("#00D2A0")
    if score >= 60:
        return QColor("#FFC857")
    return QColor("#FF8A5C")


class ClipTableModel(QAbstractTableModel):
    checkedChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.clips: list[Clip] = []
        self.checked: set[str] = set()
        self.thumbs: dict[str, QPixmap] = {}

    def set_clips(self, clips: list[Clip]) -> None:
        self.beginResetModel()
        self.clips = list(clips)
        self.checked = {c.id for c in clips}
        self.endResetModel()
        self.checkedChanged.emit()

    def clip_at(self, row: int) -> Clip | None:
        return self.clips[row] if 0 <= row < len(self.clips) else None

    def row_of(self, clip_id: str) -> int:
        return next((i for i, c in enumerate(self.clips) if c.id == clip_id), -1)

    def refresh_clip(self, clip_id: str) -> None:
        r = self.row_of(clip_id)
        if r >= 0:
            self.dataChanged.emit(self.index(r, 0), self.index(r, len(COLS) - 1))

    def set_thumb(self, clip_id: str, pix: QPixmap) -> None:
        self.thumbs[clip_id] = pix.scaled(THUMB_W, THUMB_H, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        r = self.row_of(clip_id)
        if r >= 0:
            self.dataChanged.emit(self.index(r, 1), self.index(r, 1))

    def checked_clips(self) -> list[Clip]:
        return [c for c in self.clips if c.id in self.checked]

    def set_all_checked(self, on: bool) -> None:
        self.checked = {c.id for c in self.clips} if on else set()
        if self.clips:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.clips) - 1, 0))
        self.checkedChanged.emit()

    # --- Qt-Model-API
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.clips)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(COLS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLS[section]
        return None

    def flags(self, index):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == 0:
            f |= Qt.ItemIsUserCheckable
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        c = self.clips[index.row()]
        col = index.column()
        if role == Qt.CheckStateRole and col == 0:
            return Qt.Checked if c.id in self.checked else Qt.Unchecked
        if role == Qt.DecorationRole and col == 1:
            return self.thumbs.get(c.id)
        if role == Qt.SizeHintRole and col == 1:
            return QSize(THUMB_W + 8, THUMB_H + 8)
        if role == Qt.DisplayRole:
            return {2: str(c.score), 3: c.title, 4: f"{c.duration:.1f}s", 5: fmt_time(c.start),
                    6: "✓" if c.exported_path else ("✎" if c.source == "manual" else "")}.get(col)
        if role == SORT_ROLE:
            return {0: int(c.id in self.checked), 1: c.start, 2: c.score, 3: c.title.lower(), 4: c.duration,
                    5: c.start, 6: int(bool(c.exported_path))}.get(col)
        if role == Qt.ForegroundRole and col == 2:
            return score_color(c.score)
        if role == Qt.TextAlignmentRole and col in (2, 4, 5, 6):
            return int(Qt.AlignCenter)
        if role == Qt.ToolTipRole:
            if col == 6:
                return f"Exportiert: {c.exported_path}" if c.exported_path else "Noch nicht exportiert"
            return f"{c.title}\n\n{c.reason}\n\n{' '.join(c.hashtags)}"
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role == Qt.CheckStateRole and index.column() == 0:
            c = self.clips[index.row()]
            if Qt.CheckState(value) == Qt.Checked:
                self.checked.add(c.id)
            else:
                self.checked.discard(c.id)
            self.dataChanged.emit(index, index)
            self.checkedChanged.emit()
            return True
        return False


class ClipTable(QTableView):
    clipSelected = Signal(object)  # Clip | None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.model_ = ClipTableModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model_)
        self.proxy.setSortRole(SORT_ROLE)
        self.setModel(self.proxy)
        self.setSortingEnabled(True)
        self.sortByColumn(2, Qt.DescendingOrder)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(THUMB_H + 10)
        self.setShowGrid(False)
        self.setIconSize(QSize(THUMB_W, THUMB_H))
        self.setWordWrap(True)
        h = self.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Fixed)
        h.setSectionResizeMode(3, QHeaderView.Stretch)
        for col, width in {0: 30, 1: THUMB_W + 12, 2: 58, 4: 58, 5: 64, 6: 34}.items():
            self.setColumnWidth(col, width)
        self.selectionModel().selectionChanged.connect(self._on_sel)

    def _on_sel(self, *_):
        idx = self.selectionModel().selectedRows()
        if not idx:
            self.clipSelected.emit(None)
            return
        src = self.proxy.mapToSource(idx[0])
        self.clipSelected.emit(self.model_.clip_at(src.row()))

    def current_clip(self) -> Clip | None:
        idx = self.selectionModel().selectedRows()
        return self.model_.clip_at(self.proxy.mapToSource(idx[0]).row()) if idx else None

    def select_clip(self, clip_id: str) -> None:
        r = self.model_.row_of(clip_id)
        if r < 0:
            return
        pidx = self.proxy.mapFromSource(self.model_.index(r, 0))
        self.selectRow(pidx.row())
        self.scrollTo(pidx)
