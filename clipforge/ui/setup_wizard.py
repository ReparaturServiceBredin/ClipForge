"""Einrichtung beim ersten Start: FFmpeg prüfen, Whisper/MediaPipe-Modelle laden, Ollama prüfen/Modell laden."""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QVBoxLayout)

from ..analyze import llm as llm_mod
from ..config import paths
from ..config.settings import Settings
from ..reframe.detect import ensure_mediapipe_models, mediapipe_model_path
from ..transcribe import hardware, models
from .workers import Job, run_async

OK = '<span style="color:#00D2A0">✓</span>'
WARN = '<span style="color:#FFC857">!</span>'
ERR = '<span style="color:#FF5470">✗</span>'


class OllamaPullDialog(QDialog):
    def __init__(self, url: str, model: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ollama-Modell herunterladen")
        self.setMinimumWidth(480)
        self.url, self.model = url, model
        self.lbl = QLabel(f"Lade '{model}' über Ollama herunter (einmalig, mehrere GB) …")
        self.lbl.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.btn = QPushButton("Abbrechen")
        self.btn.clicked.connect(self._cancel)
        lay = QVBoxLayout(self)
        lay.addWidget(self.lbl)
        lay.addWidget(self.bar)
        lay.addWidget(self.btn, 0, Qt.AlignRight)
        def work(progress, cancel):
            if not llm_mod.ollama_status(url)["running"]:
                progress(-1, "Starte Ollama …")
                llm_mod.start_ollama_server(url)
            llm_mod.pull_ollama_model(url, model, progress, cancel)

        self.job = Job("Ollama-Download", work)
        self.job.progress.connect(self._prog)
        self.job.finished.connect(lambda _: self._end("✓ Modell ist bereit."))
        self.job.failed.connect(lambda m, d: self._end(f"Fehler: {m}\n{d}"))
        self.job.cancelled.connect(lambda: self._end("Abgebrochen."))
        self.job.start()

    def _prog(self, f: float, msg: str) -> None:
        if f < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(f * 1000))
        self.lbl.setText(msg)

    def _end(self, msg: str) -> None:
        self.bar.setRange(0, 1000)
        self.bar.setValue(1000 if msg.startswith("✓") else self.bar.value())
        self.lbl.setText(msg)
        self.btn.setText("Schließen")
        self.btn.clicked.disconnect()
        self.btn.clicked.connect(self.accept)

    def _cancel(self) -> None:
        self.job.cancel()

    def closeEvent(self, ev):
        self.job.cancel()
        self.job.wait(3000)
        super().closeEvent(ev)


class SetupWizard(QDialog):
    """Prüft alle Voraussetzungen und lädt fehlende Modelle mit Fortschrittsanzeige."""

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("ClipForge einrichten")
        self.setMinimumWidth(640)
        self.s = settings
        self.job: Job | None = None
        title = QLabel("Willkommen bei ClipForge")
        title.setObjectName("Title")
        intro = QLabel("ClipForge arbeitet komplett lokal. Beim ersten Start werden die KI-Modelle einmalig "
                       "heruntergeladen (sie sind nicht in der .exe enthalten).")
        intro.setWordWrap(True)
        intro.setObjectName("Subtle")
        grid = QGridLayout()
        self.rows: dict[str, QLabel] = {}
        for r, (key, name) in enumerate([("hw", "Hardware"), ("ffmpeg", "FFmpeg"), ("whisper", "Whisper-Modell"),
                                         ("mp", "Gesichtserkennung"), ("ollama", "Ollama (lokale KI)")]):
            lbl = QLabel(name)
            lbl.setStyleSheet("font-weight:600")
            st = QLabel("…")
            st.setWordWrap(True)
            st.setTextFormat(Qt.RichText)
            st.setOpenExternalLinks(True)
            grid.addWidget(lbl, r, 0, Qt.AlignTop)
            grid.addWidget(st, r, 1)
            self.rows[key] = st
        grid.setColumnStretch(1, 1)
        self.cb_model = QComboBox()
        for m in ["auto", "small", "medium", "large-v3", "base"]:
            self.cb_model.addItem({"auto": "Automatisch (empfohlen)"}.get(m, m), m)
        self.cb_model.setCurrentIndex(max(0, self.cb_model.findData(self.s.whisper_model)))
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.lbl_prog = QLabel("")
        self.lbl_prog.setObjectName("Subtle")
        self.btn_dl = QPushButton("Modelle herunterladen")
        self.btn_dl.setObjectName("Primary")
        self.btn_dl.clicked.connect(self._download)
        self.btn_ollama = QPushButton("Ollama-Modell laden")
        self.btn_ollama.clicked.connect(self._pull)
        self.btn_ollama.setVisible(False)
        self.btn_get_ollama = QPushButton("Ollama herunterladen")
        self.btn_get_ollama.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(llm_mod.OLLAMA_DOWNLOAD_URL)))
        self.btn_get_ollama.setVisible(False)
        self.btn_close = QPushButton("Fertig")
        self.btn_close.clicked.connect(self.accept)
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("Whisper-Modell:"))
        mrow.addWidget(self.cb_model)
        mrow.addStretch(1)
        btns = QHBoxLayout()
        btns.addWidget(self.btn_get_ollama)
        btns.addWidget(self.btn_ollama)
        btns.addStretch(1)
        btns.addWidget(self.btn_dl)
        btns.addWidget(self.btn_close)
        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addWidget(intro)
        lay.addSpacing(8)
        lay.addLayout(grid)
        lay.addLayout(mrow)
        lay.addWidget(self.bar)
        lay.addWidget(self.lbl_prog)
        lay.addLayout(btns)
        self.cb_model.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        ff = paths.ffmpeg_path(self.s.ffmpeg_dir)
        self.rows["ffmpeg"].setText(f"{OK} {ff}" if ff else f"{ERR} Nicht gefunden – ffmpeg.exe gehört in den "
                                    f"Ordner „ffmpeg“ neben ClipForge.exe")
        mp_ok = all(mediapipe_model_path(k).is_file() for k in ("face_detector", "face_landmarker"))
        self.rows["mp"].setText(f"{OK} MediaPipe-Modelle vorhanden" if mp_ok else f"{WARN} MediaPipe-Modelle fehlen (~4 MB)")

        def hw_done(hw, exc):
            if exc:
                self.rows["hw"].setText(f"{WARN} {exc}")
                return
            setting = self.cb_model.currentData()
            m, d, c = hardware.choose_model(setting, self.s.whisper_device)
            cuda = "NVIDIA-GPU wird genutzt" if d == "cuda" else "CPU-Modus (keine nutzbare NVIDIA-GPU)"
            self.rows["hw"].setText(f"{OK} {hw.summary()}<br><span style='color:#9A9AB0'>{cuda}</span>")
            have = models.is_downloaded(m)
            self.rows["whisper"].setText(f"{OK} '{m}' ist vorhanden" if have else
                                         f"{WARN} '{m}' fehlt (~{models.APPROX_SIZE_MB.get(m, 0)} MB)")
            self._whisper_model = m

        run_async(hardware.detect, hw_done)

        def ol_done(st, exc):
            if exc or not st:
                return
            model = self.s.ollama_model
            self.btn_get_ollama.setVisible(not st["installed"])
            if not st["installed"]:
                self.rows["ollama"].setText(
                    f"{ERR} Ollama ist nicht installiert. Ohne Ollama nutzt ClipForge eine einfache Heuristik "
                    f"(oder einen API-Key). <a href='{llm_mod.OLLAMA_DOWNLOAD_URL}'>Download: ollama.com/download</a>")
                self.btn_ollama.setVisible(False)
            elif not st["running"]:
                self.rows["ollama"].setText(f"{WARN} Ollama ist installiert, läuft aber nicht. Wird bei Bedarf gestartet.")
                self.btn_ollama.setVisible(True)
            elif llm_mod.ollama_has_model(st["models"], model):
                self.rows["ollama"].setText(f"{OK} Ollama {st['version']} mit Modell '{model}'")
                self.btn_ollama.setVisible(False)
            else:
                self.rows["ollama"].setText(f"{WARN} Ollama läuft, Modell '{model}' fehlt (~4–5 GB)")
                self.btn_ollama.setVisible(True)

        run_async(lambda: llm_mod.ollama_status(self.s.ollama_url), ol_done)

    def _download(self) -> None:
        if self.job:
            self.job.cancel()
            return
        model = getattr(self, "_whisper_model", None) or hardware.choose_model(self.cb_model.currentData(),
                                                                               self.s.whisper_device)[0]
        self.s.whisper_model = self.cb_model.currentData()

        def work(progress, cancel):
            ensure_mediapipe_models(lambda f, m: progress(f * 0.02, m), cancel)
            models.ensure_model(model, lambda f, m: progress(0.02 + f * 0.98, m), cancel)

        self.job = Job("Modell-Download", work)
        self.job.progress.connect(self._prog)
        self.job.finished.connect(lambda _: self._job_end("✓ Alle Modelle sind bereit."))
        self.job.failed.connect(lambda m, d: self._job_end(f"Fehler: {m} {d}"))
        self.job.cancelled.connect(lambda: self._job_end("Abgebrochen."))
        self.btn_dl.setText("Abbrechen")
        self.btn_close.setEnabled(False)
        self.job.start()

    def _prog(self, f: float, msg: str) -> None:
        if f < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(f * 1000))
        self.lbl_prog.setText(msg)

    def _job_end(self, msg: str) -> None:
        self.job = None
        self.bar.setRange(0, 1000)
        self.lbl_prog.setText(msg)
        self.btn_dl.setText("Modelle herunterladen")
        self.btn_close.setEnabled(True)
        self.refresh()

    def _pull(self) -> None:
        OllamaPullDialog(self.s.ollama_url, self.s.ollama_model, self).exec()
        self.refresh()

    def reject(self) -> None:
        if self.job:
            self.job.cancel()
            self.job.wait(3000)
        super().reject()
