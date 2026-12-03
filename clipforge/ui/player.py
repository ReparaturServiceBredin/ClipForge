"""Videoplayer (QtMultimedia) mit Clip-Loop. Fällt auf eine Standbild-Vorschau zurück, falls
QtMultimedia auf dem System nicht verfügbar ist."""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

from .clip_list import fmt_time

log = logging.getLogger(__name__)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAVE_MM = True
except Exception as _exc:  # pragma: no cover
    log.warning("QtMultimedia nicht verfügbar: %s", _exc)
    HAVE_MM = False


class AspectBox(QWidget):
    """Hält ein Kind-Widget im gewünschten Seitenverhältnis zentriert (z. B. 9:16 wie ein Handy)."""

    def __init__(self, child: QWidget, ratio: float = 16 / 9, parent=None):
        super().__init__(parent)
        self.child = child
        self.ratio = ratio
        child.setParent(self)
        self.setMinimumHeight(240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_ratio(self, ratio: float) -> None:
        self.ratio = max(0.2, ratio)
        self._layout()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._layout()

    def _layout(self) -> None:
        W, H = self.width(), self.height()
        w = min(W, int(H * self.ratio))
        h = min(H, int(w / self.ratio))
        self.child.setGeometry((W - w) // 2, (H - h) // 2, w, h)


class Player(QWidget):
    positionChanged = Signal(float)  # Sekunden (bezogen auf die Quelle)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loop_range: tuple[float, float] | None = None
        self.source_path = ""
        self.is_preview = False
        self.stack = QStackedWidget()
        self.still = QLabel("Kein Video geladen")
        self.still.setAlignment(Qt.AlignCenter)
        self.still.setObjectName("Subtle")
        self.still.setMinimumHeight(220)
        self.still.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.stack.addWidget(self.still)
        self.player = None
        if HAVE_MM:
            try:
                self.video = QVideoWidget()
                self.video.setMinimumHeight(220)
                self.video.setStyleSheet("background: black;")
                self.player = QMediaPlayer(self)
                self.audio = QAudioOutput(self)
                self.audio.setVolume(0.8)
                self.player.setAudioOutput(self.audio)
                self.player.setVideoOutput(self.video)
                self.player.positionChanged.connect(self._on_pos)
                self.player.durationChanged.connect(self._on_duration)
                self.player.playbackStateChanged.connect(self._on_state)
                self.player.errorOccurred.connect(lambda e, s: log.warning("Player: %s", s))
                self.stack.addWidget(self.video)
            except Exception as exc:  # pragma: no cover
                log.warning("Videoplayer nicht initialisierbar: %s", exc)
                self.player = None

        self.btn_play = QPushButton("▶")
        self.btn_play.setFixedWidth(44)
        self.btn_play.clicked.connect(self.toggle)
        self.btn_clip = QPushButton("⟲ Clip abspielen")
        self.btn_clip.clicked.connect(self.play_clip)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.sliderMoved.connect(self._seek_slider)
        self.lbl_time = QLabel("0:00.0 / 0:00.0")
        self.lbl_time.setObjectName("Subtle")
        self.lbl_mode = QLabel("")
        self.lbl_mode.setObjectName("Subtle")
        bar = QHBoxLayout()
        bar.addWidget(self.btn_play)
        bar.addWidget(self.btn_clip)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.lbl_time)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.box = AspectBox(self.stack)
        lay.addWidget(self.box, 1)
        lay.addWidget(self.lbl_mode)
        lay.addLayout(bar)
        self._duration = 0.0
        self._set_controls(False)

    # ------------------------------------------------------------------
    def _set_controls(self, on: bool) -> None:
        for w in (self.btn_play, self.btn_clip, self.slider):
            w.setEnabled(on)

    def load(self, path: str, preview: bool = False, ratio: float | None = None) -> None:
        self.source_path = path
        self.is_preview = preview
        if ratio:
            self.box.set_ratio(ratio)
        self.lbl_mode.setText("📱 Fertiger Clip – so sieht er auf TikTok/Reels aus" if preview
                              else "Original (zum Anpassen von Start/Ende)")
        if self.player is None:
            self.stack.setCurrentWidget(self.still)
            self._set_controls(False)
            return
        self.stack.setCurrentWidget(self.video)
        self.player.setSource(QUrl.fromLocalFile(path))
        self._set_controls(True)

    def set_message(self, text: str) -> None:
        self.lbl_mode.setText(text)

    def show_still(self, pix: QPixmap | None, text: str = "") -> None:
        if pix is not None:
            self.still.setPixmap(pix.scaled(self.still.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.still.setText(text)
        if self.player is None:
            self.stack.setCurrentWidget(self.still)

    def set_loop(self, start: float, end: float) -> None:
        self.loop_range = (start, end)

    def seek(self, t: float) -> None:
        if self.player is not None:
            self.player.setPosition(int(max(0.0, t) * 1000))

    def toggle(self) -> None:
        if self.player is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def play_clip(self) -> None:
        if self.player is None:
            return
        if self.is_preview:
            self.seek(0)
        elif self.loop_range:
            self.seek(self.loop_range[0])
        self.player.play()

    def stop(self) -> None:
        if self.player is not None:
            self.player.stop()

    def release(self) -> None:
        """Datei freigeben (Windows sperrt sonst die Vorschau-Datei beim Neu-Rendern)."""
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())

    # ------------------------------------------------------------------
    def _on_pos(self, ms: int) -> None:
        t = ms / 1000
        if not self.is_preview and self.loop_range and self.player.playbackState() == QMediaPlayer.PlayingState:
            a, b = self.loop_range
            if t >= b:
                self.player.pause()
                self.seek(a)
        if self._duration > 0 and not self.slider.isSliderDown():
            self.slider.setValue(int(t / self._duration * 1000))
        self.lbl_time.setText(f"{fmt_time(t)} / {fmt_time(self._duration)}")
        if not self.is_preview:
            self.positionChanged.emit(t)

    def _on_duration(self, ms: int) -> None:
        self._duration = ms / 1000

    def _on_state(self, state) -> None:
        self.btn_play.setText("⏸" if state == QMediaPlayer.PlayingState else "▶")

    def _seek_slider(self, v: int) -> None:
        if self._duration:
            self.seek(v / 1000 * self._duration)
