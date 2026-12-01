"""Timeline mit zwei Griffen (Start/Ende) zum Feinjustieren, Satz-/Wortmarken und Abspielkopf."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .clip_list import fmt_time
from .theme import ACCENT, ACCENT_2, BG_2, BG_3, BORDER, TEXT_DIM

HANDLE_W = 10


class RangeTimeline(QWidget):
    """Zeigt ein Fenster um den Clip (±Kontext). Griffe ziehen, Klick setzt den Abspielkopf.

    Beim Loslassen snappen die Griffe auf Wortgrenzen (Alt gedrückt halten = frei).
    """

    rangeChanged = Signal(float, float)  # während des Ziehens
    rangeEdited = Signal(float, float)  # nach dem Loslassen (gesnappt)
    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(74)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.total = 1.0
        self.view0, self.view1 = 0.0, 1.0
        self.start, self.end = 0.0, 0.0
        self.playhead = -1.0
        self.word_bounds: list[tuple[float, float]] = []
        self.sentence_starts: list[float] = []
        self._drag: str | None = None
        self._enabled = False

    # ------------------------------------------------------------------ API
    def set_media(self, duration: float, word_bounds: list[tuple[float, float]], sentence_starts: list[float]):
        self.total = max(0.1, duration)
        self.word_bounds = word_bounds
        self.sentence_starts = sentence_starts
        self.update()

    def set_range(self, start: float, end: float, recenter: bool = True) -> None:
        self.start, self.end = start, end
        self._enabled = True
        if recenter:
            ctx = max(10.0, (end - start) * 0.5)
            self.view0 = max(0.0, start - ctx)
            self.view1 = min(self.total, end + ctx)
            if self.view1 - self.view0 < 5:
                self.view1 = min(self.total, self.view0 + 5)
        self.update()

    def clear(self) -> None:
        self._enabled = False
        self.update()

    def set_playhead(self, t: float) -> None:
        self.playhead = t
        self.update()

    # ------------------------------------------------------------------ Geometrie
    def _track_rect(self) -> QRectF:
        return QRectF(HANDLE_W, 22, self.width() - 2 * HANDLE_W, self.height() - 40)

    def _x(self, t: float) -> float:
        r = self._track_rect()
        return r.left() + (t - self.view0) / max(1e-6, self.view1 - self.view0) * r.width()

    def _t(self, x: float) -> float:
        r = self._track_rect()
        return self.view0 + (x - r.left()) / max(1.0, r.width()) * (self.view1 - self.view0)

    # ------------------------------------------------------------------ Zeichnen
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._track_rect()
        p.setPen(QPen(QColor(BORDER)))
        p.setBrush(QColor(BG_2))
        p.drawRoundedRect(r, 6, 6)
        if not self._enabled:
            p.setPen(QColor(TEXT_DIM))
            p.drawText(r, Qt.AlignCenter, "Clip auswählen, um Start und Ende anzupassen")
            return
        # Wörter als feine Balken (zeigt Sprechpausen)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BG_3))
        for a, b in self.word_bounds:
            if b < self.view0 or a > self.view1:
                continue
            p.drawRect(QRectF(self._x(a), r.top() + r.height() * 0.35, max(1.0, self._x(b) - self._x(a)),
                              r.height() * 0.3))
        # Satzanfänge
        p.setPen(QPen(QColor("#4A4A60"), 1, Qt.DashLine))
        for s in self.sentence_starts:
            if self.view0 <= s <= self.view1:
                p.drawLine(QPointF(self._x(s), r.top() + 2), QPointF(self._x(s), r.bottom() - 2))
        # Clip-Bereich
        x0, x1 = self._x(self.start), self._x(self.end)
        sel = QRectF(x0, r.top(), x1 - x0, r.height())
        c = QColor(ACCENT)
        c.setAlpha(70)
        p.setPen(QPen(QColor(ACCENT), 2))
        p.setBrush(c)
        p.drawRoundedRect(sel, 4, 4)
        # Griffe
        for x in (x0, x1):
            path = QPainterPath()
            path.addRoundedRect(QRectF(x - HANDLE_W / 2, r.top() - 4, HANDLE_W, r.height() + 8), 3, 3)
            p.fillPath(path, QColor(ACCENT))
            p.setPen(QPen(QColor("white"), 1.5))
            p.drawLine(QPointF(x, r.top() + 8), QPointF(x, r.bottom() - 8))
        # Abspielkopf
        if self.view0 <= self.playhead <= self.view1:
            xp = self._x(self.playhead)
            p.setPen(QPen(QColor(ACCENT_2), 2))
            p.drawLine(QPointF(xp, r.top() - 6), QPointF(xp, r.bottom() + 6))
        # Beschriftung
        p.setPen(QColor(TEXT_DIM))
        f = QFont(self.font())
        f.setPointSize(8)
        p.setFont(f)
        p.drawText(QRectF(0, 0, self.width(), 18), Qt.AlignLeft | Qt.AlignVCenter, fmt_time(self.view0))
        p.drawText(QRectF(0, 0, self.width(), 18), Qt.AlignRight | Qt.AlignVCenter, fmt_time(self.view1))
        p.setPen(QColor("white"))
        p.drawText(QRectF(0, 0, self.width(), 18), Qt.AlignCenter,
                   f"{fmt_time(self.start)}  →  {fmt_time(self.end)}   ({self.end - self.start:.1f}s)")
        p.setPen(QColor(TEXT_DIM))
        p.drawText(QRectF(0, self.height() - 16, self.width(), 16), Qt.AlignCenter,
                   "Griffe ziehen (snappt auf Wörter, Alt = frei) · Klick = springen · Mausrad = Zoom")

    # ------------------------------------------------------------------ Maus
    def _hit(self, x: float) -> str | None:
        if abs(x - self._x(self.start)) <= HANDLE_W:
            return "start"
        if abs(x - self._x(self.end)) <= HANDLE_W:
            return "end"
        return None

    def mousePressEvent(self, ev):
        if not self._enabled:
            return
        x = ev.position().x()
        self._drag = self._hit(x)
        if not self._drag:
            self.seekRequested.emit(max(0.0, min(self.total, self._t(x))))

    def mouseMoveEvent(self, ev):
        x = ev.position().x()
        if not self._drag:
            self.setCursor(Qt.SizeHorCursor if self._enabled and self._hit(x) else Qt.ArrowCursor)
            return
        t = max(0.0, min(self.total, self._t(x)))
        if self._drag == "start":
            self.start = min(t, self.end - 1.0)
        else:
            self.end = max(t, self.start + 1.0)
        self.update()
        self.rangeChanged.emit(self.start, self.end)

    def mouseReleaseEvent(self, ev):
        if not self._drag:
            return
        free = bool(ev.modifiers() & Qt.AltModifier)
        if not free and self.word_bounds:
            if self._drag == "start":
                cands = [a for a, _ in self.word_bounds]
                self.start = min(cands, key=lambda a: abs(a - self.start))
                self.start = max(0.0, self.start - 0.08)
            else:
                cands = [b for _, b in self.word_bounds]
                self.end = min(cands, key=lambda b: abs(b - self.end)) + 0.25
                self.end = min(self.total, self.end)
        self._drag = None
        self.update()
        self.rangeEdited.emit(round(self.start, 3), round(self.end, 3))

    def wheelEvent(self, ev):
        if not self._enabled:
            return
        center = self._t(ev.position().x())
        factor = 0.8 if ev.angleDelta().y() > 0 else 1.25
        span = max(3.0, min(self.total, (self.view1 - self.view0) * factor))
        rel = (center - self.view0) / max(1e-6, self.view1 - self.view0)
        self.view0 = max(0.0, center - rel * span)
        self.view1 = min(self.total, self.view0 + span)
        self.update()
