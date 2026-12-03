"""Einstellungsdialog (Allgemein, Transkription, KI, Reframing, Untertitel, Schnitt, Export)."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSlider,
                               QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from ..analyze import llm as llm_mod
from ..captions import fonts as fonts_mod
from ..captions import presets as cap_presets
from ..config.settings import (ASPECTS, ENCODERS, FACE_DETECTORS, LLM_PROVIDERS, REFRAME_MODES, WHISPER_MODELS,
                               Settings)
from .workers import run_async

PROVIDER_LABELS = {"ollama": "Ollama (lokal, empfohlen)", "openai": "OpenAI (API-Key)",
                   "anthropic": "Anthropic (API-Key)", "heuristic": "Heuristik (ohne KI)"}
REFRAME_LABELS = {"auto": "Automatisch (Tracking / Split / Blur)", "track": "Immer Personen-Tracking",
                  "blur": "Ganzes Bild + Blur-Hintergrund", "split": "Split-Screen bei 2 Personen",
                  "center": "Statischer Center-Crop"}
ENCODER_LABELS = {"auto": "Automatisch (Hardware bevorzugt)", "nvenc": "NVIDIA NVENC", "qsv": "Intel Quick Sync",
                  "amf": "AMD AMF", "x264": "Software (libx264)"}


def _combo(items: list[str], labels: dict | None = None, current: str = "") -> QComboBox:
    c = QComboBox()
    for it in items:
        c.addItem((labels or {}).get(it, it), it)
    i = c.findData(current)
    c.setCurrentIndex(max(0, i))
    return c


def _path_row(edit: QLineEdit, title: str, directory: bool = True) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    btn = QPushButton("…")
    btn.setFixedWidth(36)

    def pick():
        if directory:
            p = QFileDialog.getExistingDirectory(w, title, edit.text())
        else:
            p, _ = QFileDialog.getOpenFileName(w, title, edit.text())
        if p:
            edit.setText(p)

    btn.clicked.connect(pick)
    lay.addWidget(edit, 1)
    lay.addWidget(btn)
    return w


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Einstellungen")
        self.setMinimumWidth(620)
        self.s = copy.deepcopy(settings)
        tabs = QTabWidget()
        tabs.addTab(self._tab_general(), "Allgemein")
        tabs.addTab(self._tab_transcribe(), "Transkription")
        tabs.addTab(self._tab_ai(), "KI-Analyse")
        tabs.addTab(self._tab_reframe(), "Reframing")
        tabs.addTab(self._tab_captions(), "Untertitel")
        tabs.addTab(self._tab_edit(), "Schnitt & Overlays")
        tabs.addTab(self._tab_export(), "Export")
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(bb)

    # ------------------------------------------------------------------ Tabs
    def _tab_general(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.ed_out = QLineEdit(self.s.output_dir)
        self.ed_out.setPlaceholderText(str(self.s.resolved_output_dir()))
        f.addRow("Ausgabeordner", _path_row(self.ed_out, "Ausgabeordner wählen"))
        self.ed_ff = QLineEdit(self.s.ffmpeg_dir)
        self.ed_ff.setPlaceholderText("leer = mitgeliefertes FFmpeg")
        f.addRow("FFmpeg-Ordner", _path_row(self.ed_ff, "Ordner mit ffmpeg.exe wählen"))
        return w

    def _tab_transcribe(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.cb_model = _combo(WHISPER_MODELS, {"auto": "Automatisch (nach Hardware)", "large-v3": "large-v3 (beste Qualität)",
                                                "small": "small (schnell, gut)", "medium": "medium (ausgewogen)"},
                               self.s.whisper_model)
        f.addRow("Whisper-Modell", self.cb_model)
        self.cb_device = _combo(["auto", "cuda", "cpu"], {"auto": "Automatisch (CUDA wenn verfügbar)",
                                                          "cuda": "NVIDIA-GPU (CUDA)", "cpu": "CPU (int8)"},
                                self.s.whisper_device)
        f.addRow("Rechengerät", self.cb_device)
        self.cb_lang = _combo(["auto", "de", "en", "fr", "es", "it", "nl", "pl", "pt", "tr"],
                              {"auto": "Automatisch erkennen", "de": "Deutsch", "en": "Englisch", "fr": "Französisch",
                               "es": "Spanisch", "it": "Italienisch", "nl": "Niederländisch", "pl": "Polnisch",
                               "pt": "Portugiesisch", "tr": "Türkisch"}, self.s.language)
        f.addRow("Sprache", self.cb_lang)
        from ..transcribe import hardware

        hw = QLabel("…")
        hw.setObjectName("Subtle")
        hw.setWordWrap(True)
        f.addRow("Erkannte Hardware", hw)

        def show(res, exc):
            if exc:
                hw.setText(f"Unbekannt ({exc})")
                return
            m, d, c = hardware.choose_model("auto", "auto")
            hw.setText(f"{res.summary()}\nAutomatische Wahl: {m} auf {d} ({c})")

        run_async(hardware.detect, show)
        return w

    def _tab_ai(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.cb_provider = _combo(LLM_PROVIDERS, PROVIDER_LABELS, self.s.llm_provider)
        f.addRow("KI-Anbieter", self.cb_provider)
        self.ed_ollama_url = QLineEdit(self.s.ollama_url)
        f.addRow("Ollama-URL", self.ed_ollama_url)
        self.cb_ollama_model = QComboBox()
        self.cb_ollama_model.setEditable(True)
        for m in ["qwen2.5:7b", "llama3.1:8b", "qwen2.5:14b", "gemma2:9b", "mistral-nemo:12b", "qwen2.5:3b"]:
            self.cb_ollama_model.addItem(m)
        self.cb_ollama_model.setCurrentText(self.s.ollama_model)
        f.addRow("Ollama-Modell", self.cb_ollama_model)
        self.lbl_ollama = QLabel("")
        self.lbl_ollama.setWordWrap(True)
        self.lbl_ollama.setOpenExternalLinks(True)
        btn_test = QPushButton("Verbindung prüfen")
        btn_test.clicked.connect(self._test_ollama)
        btn_pull = QPushButton("Modell herunterladen …")
        btn_pull.clicked.connect(self._pull_model)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(btn_test)
        rl.addWidget(btn_pull)
        rl.addStretch(1)
        f.addRow("", row)
        f.addRow("", self.lbl_ollama)
        self.ed_openai = QLineEdit(self.s.openai_api_key)
        self.ed_openai.setEchoMode(QLineEdit.Password)
        self.ed_openai.setPlaceholderText("sk-…  (optional)")
        f.addRow("OpenAI-API-Key", self.ed_openai)
        self.ed_openai_model = QLineEdit(self.s.openai_model)
        f.addRow("OpenAI-Modell", self.ed_openai_model)
        self.ed_anthropic = QLineEdit(self.s.anthropic_api_key)
        self.ed_anthropic.setEchoMode(QLineEdit.Password)
        self.ed_anthropic.setPlaceholderText("sk-ant-…  (optional)")
        f.addRow("Anthropic-API-Key", self.ed_anthropic)
        self.ed_anthropic_model = QLineEdit(self.s.anthropic_model)
        f.addRow("Anthropic-Modell", self.ed_anthropic_model)
        note = QLabel("API-Keys werden nur lokal in settings.json gespeichert. Standard bleibt die lokale Analyse.")
        note.setObjectName("Subtle")
        note.setWordWrap(True)
        f.addRow("", note)
        self.sp_min = QDoubleSpinBox(minimum=5, maximum=300, value=self.s.min_clip_sec, suffix=" s")
        self.sp_max = QDoubleSpinBox(minimum=10, maximum=600, value=self.s.max_clip_sec, suffix=" s")
        f.addRow("Clip-Länge min.", self.sp_min)
        f.addRow("Clip-Länge max.", self.sp_max)
        self.sp_cmin = QSpinBox(minimum=1, maximum=50, value=self.s.min_clips)
        self.sp_cmax = QSpinBox(minimum=1, maximum=50, value=self.s.max_clips)
        f.addRow("Anzahl Clips min.", self.sp_cmin)
        f.addRow("Anzahl Clips max.", self.sp_cmax)
        self._test_ollama()
        return w

    def _tab_reframe(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.cb_aspect = _combo(list(ASPECTS), {"9:16": "9:16 Hochformat (1080×1920)", "1:1": "1:1 Quadrat (1080×1080)",
                                                "16:9": "16:9 Querformat (1920×1080)"}, self.s.aspect)
        f.addRow("Format", self.cb_aspect)
        self.cb_reframe = _combo(REFRAME_MODES, REFRAME_LABELS, self.s.reframe_mode)
        f.addRow("Reframing", self.cb_reframe)
        self.cb_detector = _combo(FACE_DETECTORS, {"mediapipe": "MediaPipe Face Detection (Standard)",
                                                   "yolo": "YOLO (falls installiert)", "opencv": "OpenCV Haar (Fallback)"},
                                  self.s.face_detector)
        f.addRow("Gesichtserkennung", self.cb_detector)
        self.ck_speaker = QCheckBox("Aktiven Sprecher über Lippenbewegung + Audio erkennen")
        self.ck_speaker.setChecked(self.s.active_speaker)
        f.addRow("", self.ck_speaker)
        self.ck_split = QCheckBox("Split-Screen erlauben, wenn kein klarer Sprecher erkennbar ist")
        self.ck_split.setChecked(self.s.allow_split)
        f.addRow("", self.ck_split)
        self.sl_smooth = QSlider(Qt.Horizontal)
        self.sl_smooth.setRange(0, 100)
        self.sl_smooth.setValue(int(self.s.smoothing * 100))
        f.addRow("Kamera-Glättung", self.sl_smooth)
        self.sp_afps = QDoubleSpinBox(minimum=2, maximum=15, value=self.s.analysis_fps, suffix=" fps")
        f.addRow("Analyse-Rate", self.sp_afps)
        return w

    def _tab_captions(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.ck_captions = QCheckBox("Untertitel einbrennen")
        self.ck_captions.setChecked(self.s.captions_enabled)
        f.addRow("", self.ck_captions)
        self.cb_preset = _combo(list(cap_presets.all_presets()), None, self.s.caption_preset)
        f.addRow("Preset", self.cb_preset)
        self.cb_font = QComboBox()
        self.cb_font.setEditable(True)
        self.cb_font.addItem("(aus Preset)", "")
        self.cb_font.setCurrentIndex(0)
        if self.s.caption_font:
            self.cb_font.setEditText(self.s.caption_font)

        def fill_fonts(res, exc):
            if exc or not res:
                return
            current = self.cb_font.currentText()
            self.cb_font.blockSignals(True)
            for name in res:
                self.cb_font.addItem(name, name)
            self.cb_font.setEditText(current)
            self.cb_font.blockSignals(False)

        run_async(lambda: fonts_mod.available_fonts(self.s.custom_fonts_dir), fill_fonts)
        f.addRow("Schriftart", self.cb_font)
        self.ed_fonts = QLineEdit(self.s.custom_fonts_dir)
        self.ed_fonts.setPlaceholderText("Ordner mit eigenen .ttf/.otf-Dateien")
        f.addRow("Eigene Fonts", _path_row(self.ed_fonts, "Font-Ordner wählen"))
        btn_font = QPushButton("Font-Datei hinzufügen …")
        btn_font.setToolTip("Kopiert eine .ttf/.otf-Datei in den Ordner für eigene Fonts")
        btn_font.clicked.connect(self._add_font_file)
        f.addRow("", btn_font)
        self.sp_words = QSpinBox(minimum=0, maximum=12, value=self.s.caption_max_words)
        self.sp_words.setSpecialValueText("aus Preset")
        f.addRow("Max. Wörter pro Einblendung", self.sp_words)
        self.cb_pos = _combo(["", "bottom", "center", "top"], {"": "aus Preset", "bottom": "unten", "center": "Mitte",
                                                               "top": "oben"}, self.s.caption_position)
        f.addRow("Position", self.cb_pos)
        self.cb_upper = _combo(["", "yes", "no"], {"": "aus Preset", "yes": "GROSSBUCHSTABEN", "no": "normal"},
                               self.s.caption_uppercase)
        f.addRow("Schreibweise", self.cb_upper)
        self.ck_emoji = QCheckBox("Passende Emojis einblenden")
        self.ck_emoji.setChecked(self.s.caption_emojis)
        f.addRow("", self.ck_emoji)
        return w

    def _tab_edit(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.ck_cuts = QCheckBox("Sprechpausen automatisch herausschneiden (Jump-Cuts)")
        self.ck_cuts.setChecked(self.s.jump_cuts)
        f.addRow("Schnitt", self.ck_cuts)
        self.sp_pause = QDoubleSpinBox(minimum=0.15, maximum=2.0, singleStep=0.05, decimals=2, suffix=" s",
                                       value=self.s.max_pause)
        self.sp_pause.setToolTip("Pausen, die länger sind, werden gekürzt. Kleiner = schnellerer, dichterer Clip.")
        f.addRow("Pausen schneiden ab", self.sp_pause)
        self.ck_fillers = QCheckBox("Füllwörter entfernen („äh“, „ähm“, „uh“, „um“)")
        self.ck_fillers.setChecked(self.s.remove_fillers)
        f.addRow("", self.ck_fillers)
        self.ck_zoom = QCheckBox("Zoom-Sprünge an den Schnitten (Punch-in)")
        self.ck_zoom.setChecked(self.s.punch_in)
        f.addRow("", self.ck_zoom)
        self.ck_hook = QCheckBox("Clip-Titel als Hook-Textbox am Anfang einblenden")
        self.ck_hook.setChecked(self.s.hook_overlay)
        f.addRow("Hook-Titel", self.ck_hook)
        self.sp_hook = QDoubleSpinBox(minimum=1.0, maximum=10.0, singleStep=0.5, decimals=1, suffix=" s",
                                      value=self.s.hook_seconds)
        f.addRow("Hook-Dauer", self.sp_hook)
        self.ck_credit = QCheckBox("Quellenangabe klein oben im Video einblenden")
        self.ck_credit.setChecked(self.s.credit_enabled)
        f.addRow("Quelle", self.ck_credit)
        self.ed_credit_default = QLineEdit(self.s.credit_default)
        self.ed_credit_default.setPlaceholderText("z. B. @deinkanal – gilt, wenn das Projekt keine eigene Quelle hat")
        f.addRow("Standard-Quelle", self.ed_credit_default)
        hint = QLabel("Bei YouTube-Links wird die Quelle (Plattform · Kanal) automatisch übernommen und kann "
                      "im Hauptfenster pro Projekt geändert werden.")
        hint.setWordWrap(True)
        hint.setObjectName("Subtle")
        f.addRow("", hint)
        return w

    def _tab_export(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.cb_fps = _combo(["30", "60", "25", "24", "50"], None, str(self.s.fps))
        f.addRow("Bildrate", self.cb_fps)
        self.cb_encoder = _combo(ENCODERS, ENCODER_LABELS, self.s.encoder)
        f.addRow("Encoder", self.cb_encoder)
        self.sp_quality = QSpinBox(minimum=14, maximum=35, value=self.s.quality)
        self.sp_quality.setToolTip("CRF/CQ-Wert: 18 = sehr hoch, 20 = Standard, 26 = klein")
        f.addRow("Qualität (niedriger = besser)", self.sp_quality)
        self.cb_abr = _combo(["128k", "192k", "256k", "320k"], None, self.s.audio_bitrate)
        f.addRow("Audio-Bitrate", self.cb_abr)
        self.ck_txt = QCheckBox(".txt mit Titel- und Hashtag-Vorschlägen schreiben")
        self.ck_txt.setChecked(self.s.write_txt)
        f.addRow("", self.ck_txt)
        self.ck_update = QCheckBox("Beim Start automatisch nach Updates suchen")
        self.ck_update.setChecked(self.s.auto_update_check)
        f.addRow("Updates", self.ck_update)
        lbl = QLabel("…")
        lbl.setObjectName("Subtle")
        from ..render.encoders import available_encoders

        run_async(available_encoders, lambda r, e: lbl.setText("Verfügbar: " + ", ".join(
            ENCODER_LABELS.get(x, x) for x in (r or []))))
        f.addRow("", lbl)
        return w

    def _add_font_file(self) -> None:
        src, _ = QFileDialog.getOpenFileName(self, "Font-Datei wählen", "", "Fonts (*.ttf *.otf *.ttc)")
        if not src:
            return
        from pathlib import Path

        try:
            dst = fonts_mod.install_custom_font(Path(src), self.ed_fonts.text().strip())
        except OSError as exc:
            QMessageBox.warning(self, "Font", f"Font konnte nicht kopiert werden:\n{exc}")
            return
        self.ed_fonts.setText(str(dst.parent))
        names = fonts_mod.font_names(dst)
        for n in names:
            if self.cb_font.findText(n) < 0:
                self.cb_font.addItem(n, n)
        if names:
            self.cb_font.setEditText(names[0])
        QMessageBox.information(self, "Font", f"Font hinzugefügt: {', '.join(names) or dst.name}")

    # ------------------------------------------------------------------ Ollama
    def _test_ollama(self) -> None:
        url = self.ed_ollama_url.text().strip() or "http://127.0.0.1:11434"
        model = self.cb_ollama_model.currentText().strip()
        self.lbl_ollama.setText("Prüfe Ollama …")

        def done(st, exc):
            if exc or st is None:
                self.lbl_ollama.setText(f"Fehler: {exc}")
                return
            if not st["installed"] and not st["running"]:
                self.lbl_ollama.setText(f'<span style="color:#FF5470">Ollama ist nicht installiert.</span> '
                                        f'<a href="{llm_mod.OLLAMA_DOWNLOAD_URL}">Ollama herunterladen</a>')
            elif not st["running"]:
                self.lbl_ollama.setText('<span style="color:#FFC857">Ollama ist installiert, läuft aber nicht.</span> '
                                        "ClipForge startet es bei der Analyse automatisch.")
            elif llm_mod.ollama_has_model(st["models"], model):
                self.lbl_ollama.setText(f'<span style="color:#00D2A0">✓ Ollama {st["version"]} läuft, '
                                        f"Modell '{model}' ist vorhanden.</span>")
            else:
                self.lbl_ollama.setText(f'<span style="color:#FFC857">Ollama läuft, aber Modell \'{model}\' fehlt.</span> '
                                        "Klicke auf „Modell herunterladen“.")

        run_async(lambda: llm_mod.ollama_status(url), done)

    def _pull_model(self) -> None:
        from .setup_wizard import OllamaPullDialog

        dlg = OllamaPullDialog(self.ed_ollama_url.text().strip(), self.cb_ollama_model.currentText().strip(), self)
        dlg.exec()
        self._test_ollama()

    # ------------------------------------------------------------------ Übernehmen
    def _accept(self) -> None:
        s = self.s
        s.output_dir = self.ed_out.text().strip()
        s.ffmpeg_dir = self.ed_ff.text().strip()
        s.whisper_model = self.cb_model.currentData()
        s.whisper_device = self.cb_device.currentData()
        s.language = self.cb_lang.currentData()
        s.llm_provider = self.cb_provider.currentData()
        s.ollama_url = self.ed_ollama_url.text().strip() or "http://127.0.0.1:11434"
        s.ollama_model = self.cb_ollama_model.currentText().strip()
        s.openai_api_key = self.ed_openai.text().strip()
        s.openai_model = self.ed_openai_model.text().strip() or "gpt-4o-mini"
        s.anthropic_api_key = self.ed_anthropic.text().strip()
        s.anthropic_model = self.ed_anthropic_model.text().strip() or "claude-sonnet-5-5"
        s.min_clip_sec, s.max_clip_sec = self.sp_min.value(), self.sp_max.value()
        s.min_clips, s.max_clips = self.sp_cmin.value(), self.sp_cmax.value()
        s.aspect = self.cb_aspect.currentData()
        s.reframe_mode = self.cb_reframe.currentData()
        s.face_detector = self.cb_detector.currentData()
        s.active_speaker = self.ck_speaker.isChecked()
        s.allow_split = self.ck_split.isChecked()
        s.smoothing = self.sl_smooth.value() / 100
        s.analysis_fps = self.sp_afps.value()
        s.captions_enabled = self.ck_captions.isChecked()
        s.caption_preset = self.cb_preset.currentData()
        font = self.cb_font.currentText().strip()
        s.caption_font = "" if font in ("", "(aus Preset)") else font
        s.custom_fonts_dir = self.ed_fonts.text().strip()
        s.caption_max_words = self.sp_words.value()
        s.caption_position = self.cb_pos.currentData()
        s.caption_uppercase = self.cb_upper.currentData()
        s.caption_emojis = self.ck_emoji.isChecked()
        s.fps = int(self.cb_fps.currentData())
        s.encoder = self.cb_encoder.currentData()
        s.quality = self.sp_quality.value()
        s.audio_bitrate = self.cb_abr.currentData()
        s.write_txt = self.ck_txt.isChecked()
        s.auto_update_check = self.ck_update.isChecked()
        s.jump_cuts = self.ck_cuts.isChecked()
        s.max_pause = self.sp_pause.value()
        s.remove_fillers = self.ck_fillers.isChecked()
        s.punch_in = self.ck_zoom.isChecked()
        s.hook_overlay = self.ck_hook.isChecked()
        s.hook_seconds = self.sp_hook.value()
        s.credit_enabled = self.ck_credit.isChecked()
        s.credit_default = self.ed_credit_default.text().strip()
        if s.llm_provider == "openai" and not s.openai_api_key:
            QMessageBox.warning(self, "API-Key fehlt", "Für OpenAI wird ein API-Key benötigt.")
            return
        if s.llm_provider == "anthropic" and not s.anthropic_api_key:
            QMessageBox.warning(self, "API-Key fehlt", "Für Anthropic wird ein API-Key benötigt.")
            return
        s.validate()
        self.accept()

    def result_settings(self) -> Settings:
        return self.s
