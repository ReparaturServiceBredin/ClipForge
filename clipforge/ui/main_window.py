"""Hauptfenster: Import, Clip-Liste, Player + Timeline, Details/Untertitel-Editor, Export, Log."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSpinBox, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..analyze.sentences import split_sentences
from ..captions import presets as cap_presets
from ..config import paths
from ..config.logging_setup import log_file_path
from ..config.settings import ASPECTS, Settings, save_settings
from ..core.jobs import UserError
from ..core.types import Clip, Transcript
from ..ingest.media import SUPPORTED_EXTENSIONS, is_supported
from ..ingest.youtube import is_url
from ..pipeline import Pipeline
from ..project.store import Project, list_projects, load_project
from .caption_editor import CaptionEditor, replace_in_clip
from .clip_list import ClipTable, fmt_time
from .log_panel import LogPanel
from .player import Player
from .settings_dialog import REFRAME_LABELS, SettingsDialog
from .setup_wizard import SetupWizard
from .timeline import RangeTimeline
from .workers import Job, run_async

log = logging.getLogger(__name__)
VIDEO_FILTER = "Videos (" + " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTENSIONS)) + ")"


class DropZone(QLabel):
    def __init__(self, on_file, parent=None):
        super().__init__(parent)
        self.on_file = on_file
        self.setObjectName("DropZone")
        self.setAlignment(Qt.AlignCenter)
        self.setText("⬇  Video hierher ziehen oder klicken  (MP4, MOV, MKV, WEBM)")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(54)

    def _set_active(self, on: bool) -> None:
        self.setProperty("active", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls() or ev.mimeData().hasText():
            ev.acceptProposedAction()
            self._set_active(True)

    def dragLeaveEvent(self, _ev):
        self._set_active(False)

    def dropEvent(self, ev):
        self._set_active(False)
        md = ev.mimeData()
        if md.hasUrls():
            u = md.urls()[0]
            self.on_file(u.toLocalFile() if u.isLocalFile() else u.toString())
        elif md.hasText():
            self.on_file(md.text().strip())

    def mousePressEvent(self, _ev):
        self.on_file(None)


class ProjectDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Projekt öffnen")
        self.setMinimumSize(560, 380)
        self.list = QListWidget()
        for p in list_projects():
            from datetime import datetime

            dt = datetime.fromtimestamp(p.updated).strftime("%d.%m.%Y %H:%M")
            it = QListWidgetItem(f"{p.name}\n   {len(p.clips)} Clips · {dt} · {p.source_path}")
            it.setData(Qt.UserRole, str(p.file))
            self.list.addItem(it)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        bb = QDialogButtonBox(QDialogButtonBox.Open | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.list)
        lay.addWidget(bb)

    def selected(self) -> str | None:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.pipeline = Pipeline(settings)
        self.project: Project | None = None
        self.transcript: Transcript | None = None
        self.job: Job | None = None
        self.clip: Clip | None = None
        self._loading_clip = False
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1480, 920)
        self.setAcceptDrops(True)
        self._save_timer = QTimer(self, singleShot=True, interval=700)
        self._save_timer.timeout.connect(self._save_project)
        self.view = "preview"  # preview = fertiger Clip im Zielformat, original = Quellvideo
        self.preview_job: Job | None = None
        self._preview_timer = QTimer(self, singleShot=True)
        self._preview_timer.timeout.connect(self.render_preview)
        self._build_ui()
        self._build_menu()
        if settings.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(settings.window_geometry.encode()))
        self._update_buttons()

    # ================================================================== UI-Aufbau
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 6)
        root.setSpacing(8)

        # --- Kopfzeile: Import
        top = QHBoxLayout()
        self.drop = DropZone(self.import_source)
        top.addWidget(self.drop, 3)
        url_box = QVBoxLayout()
        self.ed_url = QLineEdit(placeholderText="…oder YouTube-/Video-Link einfügen")
        self.ed_url.returnPressed.connect(lambda: self.import_source(self.ed_url.text().strip()))
        btn_url = QPushButton("Link laden")
        btn_url.clicked.connect(lambda: self.import_source(self.ed_url.text().strip()))
        url_row = QHBoxLayout()
        url_row.addWidget(self.ed_url, 1)
        url_row.addWidget(btn_url)
        url_box.addLayout(url_row)
        quick = QHBoxLayout()
        self.cb_aspect = QComboBox()
        for a in ASPECTS:
            self.cb_aspect.addItem(a, a)
        self.cb_aspect.setCurrentIndex(self.cb_aspect.findData(self.settings.aspect))
        self.cb_aspect.currentIndexChanged.connect(self._quick_changed)
        self.cb_preset = QComboBox()
        for name in cap_presets.all_presets():
            self.cb_preset.addItem(name, name)
        self.cb_preset.setCurrentIndex(max(0, self.cb_preset.findData(self.settings.caption_preset)))
        self.cb_preset.currentIndexChanged.connect(self._quick_changed)
        self.ck_emoji = QCheckBox("Emojis")
        self.ck_emoji.setChecked(self.settings.caption_emojis)
        self.ck_emoji.toggled.connect(self._quick_changed)
        quick.addWidget(QLabel("Format"))
        quick.addWidget(self.cb_aspect)
        quick.addWidget(QLabel("Untertitel"))
        quick.addWidget(self.cb_preset)
        quick.addWidget(self.ck_emoji)
        quick.addStretch(1)
        url_box.addLayout(quick)
        top.addLayout(url_box, 3)
        root.addLayout(top)

        # --- Hauptbereich
        split = QSplitter(Qt.Horizontal)
        left = QFrame(objectName="Card")
        ll = QVBoxLayout(left)
        head = QHBoxLayout()
        self.lbl_project = QLabel("Kein Projekt")
        self.lbl_project.setObjectName("Title")
        head.addWidget(self.lbl_project, 1)
        self.btn_reanalyze = QPushButton("↻ Neu analysieren")
        self.btn_reanalyze.setToolTip("Highlight-Erkennung mit den aktuellen Einstellungen neu ausführen")
        self.btn_reanalyze.clicked.connect(lambda: self.run_analysis(force_analysis=True))
        head.addWidget(self.btn_reanalyze)
        ll.addLayout(head)
        self.lbl_info = QLabel("")
        self.lbl_info.setObjectName("Subtle")
        ll.addWidget(self.lbl_info)
        credit_row = QHBoxLayout()
        credit_row.addWidget(QLabel("Quelle"))
        self.ed_credit = QLineEdit(placeholderText="z. B. YouTube · Kanalname – wird klein im Video eingeblendet")
        self.ed_credit.setToolTip("Quellenangabe für alle Clips dieses Projekts. Bei YouTube-Links automatisch "
                                  "ausgefüllt. Leer lassen = keine Einblendung.")
        self.ed_credit.textEdited.connect(self._credit_changed)
        credit_row.addWidget(self.ed_credit, 1)
        ll.addLayout(credit_row)
        self.table = ClipTable()
        self.table.clipSelected.connect(self.select_clip)
        self.table.model_.checkedChanged.connect(self._update_buttons)
        ll.addWidget(self.table, 1)
        sel_row = QHBoxLayout()
        b_all = QPushButton("Alle")
        b_all.clicked.connect(lambda: self.table.model_.set_all_checked(True))
        b_none = QPushButton("Keine")
        b_none.clicked.connect(lambda: self.table.model_.set_all_checked(False))
        self.btn_add = QPushButton("+ Clip")
        self.btn_add.setToolTip("Manuellen Clip an der aktuellen Player-Position anlegen")
        self.btn_add.clicked.connect(self.add_manual_clip)
        self.btn_del = QPushButton("Löschen")
        self.btn_del.clicked.connect(self.delete_clip)
        for b in (b_all, b_none, self.btn_add, self.btn_del):
            sel_row.addWidget(b)
        sel_row.addStretch(1)
        ll.addLayout(sel_row)
        exp_row = QHBoxLayout()
        self.btn_export_sel = QPushButton("Ausgewählte exportieren")
        self.btn_export_sel.setObjectName("Primary")
        self.btn_export_sel.clicked.connect(lambda: self.export_clips(self.table.model_.checked_clips()))
        self.btn_export_one = QPushButton("Diesen Clip exportieren")
        self.btn_export_one.clicked.connect(lambda: self.clip and self.export_clips([self.clip]))
        exp_row.addWidget(self.btn_export_one)
        exp_row.addWidget(self.btn_export_sel, 1)
        ll.addLayout(exp_row)
        split.addWidget(left)

        right = QSplitter(Qt.Vertical)
        pcard = QFrame(objectName="Card")
        pl = QVBoxLayout(pcard)
        self.player = Player()
        self.player.positionChanged.connect(self._on_player_pos)
        pl.addWidget(self.player, 1)
        self.timeline = RangeTimeline()
        self.timeline.rangeEdited.connect(self._on_range_edited)
        self.timeline.rangeChanged.connect(lambda a, b: self._set_spin_range(a, b))
        self.timeline.seekRequested.connect(self._seek_original)
        pl.addWidget(self.timeline)
        prow = QHBoxLayout()
        self.btn_preview = QPushButton("📱 Fertiger Clip (9:16)")
        self.btn_preview.setCheckable(True)
        self.btn_preview.setChecked(True)
        self.btn_preview.setToolTip("Zeigt den fertig geschnittenen Clip im Zielformat – "
                                    "mit Reframing, Schnitt, Untertiteln, Hook-Titel und Quellenangabe")
        self.btn_preview.clicked.connect(lambda: self._set_view("preview"))
        self.btn_original = QPushButton("Original")
        self.btn_original.setCheckable(True)
        self.btn_original.setToolTip("Originalvideo – zum genauen Setzen von Start und Ende")
        self.btn_original.clicked.connect(lambda: self._set_view("original"))
        self.lbl_cut = QLabel("")
        self.lbl_cut.setObjectName("Subtle")
        prow.addWidget(self.btn_preview)
        prow.addWidget(self.btn_original)
        prow.addWidget(self.lbl_cut, 1)
        pl.addLayout(prow)
        right.addWidget(pcard)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_details(), "Clip-Details")
        self.caption_editor = CaptionEditor()
        self.caption_editor.edited.connect(lambda c: self._mark_dirty())
        self.caption_editor.seekRequested.connect(self._seek_original)
        self.caption_editor.replaceAllRequested.connect(self._replace_all)
        self.tabs.addTab(self.caption_editor, "Untertitel bearbeiten")
        right.addWidget(self.tabs)
        right.setSizes([700, 220])
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 1)
        split.addWidget(right)
        split.setSizes([640, 840])
        root.addWidget(split, 1)

        # --- Statuszeile
        status = QHBoxLayout()
        self.lbl_status = QLabel("Bereit")
        self.lbl_status.setObjectName("Subtle")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setMaximumWidth(420)
        self.btn_cancel = QPushButton("Abbrechen")
        self.btn_cancel.setObjectName("Danger")
        self.btn_cancel.clicked.connect(self.cancel_job)
        self.btn_cancel.setVisible(False)
        status.addWidget(self.lbl_status, 1)
        status.addWidget(self.progress)
        status.addWidget(self.btn_cancel)
        root.addLayout(status)
        self.setCentralWidget(central)

        self.log_panel = LogPanel()
        self.log_dock = QDockWidget("Log", self)
        self.log_dock.setObjectName("LogDock")
        self.log_dock.setWidget(self.log_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.log_dock)
        self.log_dock.setVisible(False)

    def _build_details(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        score_row = QHBoxLayout()
        self.lbl_score = QLabel("–")
        self.lbl_score.setObjectName("Score")
        self.lbl_reason = QLabel("")
        self.lbl_reason.setWordWrap(True)
        self.lbl_reason.setObjectName("Subtle")
        score_row.addWidget(self.lbl_score)
        score_row.addWidget(self.lbl_reason, 1)
        f.addRow("Viral Score", score_row)
        self.ed_title = QLineEdit()
        self.ed_title.textEdited.connect(self._details_changed)
        f.addRow("Titel", self.ed_title)
        self.ed_tags = QLineEdit()
        self.ed_tags.textEdited.connect(self._details_changed)
        f.addRow("Hashtags", self.ed_tags)
        rng = QHBoxLayout()
        self.sp_start = QDoubleSpinBox(decimals=2, maximum=1e6, singleStep=0.1, suffix=" s")
        self.sp_end = QDoubleSpinBox(decimals=2, maximum=1e6, singleStep=0.1, suffix=" s")
        self.sp_start.editingFinished.connect(self._spins_changed)
        self.sp_end.editingFinished.connect(self._spins_changed)
        self.lbl_dur = QLabel("")
        rng.addWidget(self.sp_start)
        rng.addWidget(QLabel("bis"))
        rng.addWidget(self.sp_end)
        rng.addWidget(self.lbl_dur, 1)
        f.addRow("Zeitraum", rng)
        self.sp_score = QSpinBox(maximum=100)
        self.sp_score.valueChanged.connect(self._details_changed)
        f.addRow("Score anpassen", self.sp_score)
        self.cb_clip_reframe = QComboBox()
        self.cb_clip_reframe.addItem("(globale Einstellung)", "")
        for k, v in REFRAME_LABELS.items():
            self.cb_clip_reframe.addItem(v, k)
        self.cb_clip_reframe.currentIndexChanged.connect(self._details_changed)
        f.addRow("Reframing", self.cb_clip_reframe)
        self.cb_clip_preset = QComboBox()
        self.cb_clip_preset.addItem("(globales Preset)", "")
        for name in cap_presets.all_presets():
            self.cb_clip_preset.addItem(name, name)
        self.cb_clip_preset.currentIndexChanged.connect(self._details_changed)
        f.addRow("Untertitel-Preset", self.cb_clip_preset)
        self.txt_hook = QPlainTextEdit(readOnly=True)
        self.txt_hook.setMaximumHeight(70)
        f.addRow("Hook / Text", self.txt_hook)
        w.setEnabled(False)
        self.details_widget = w
        return w

    def _build_menu(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&Datei")
        a = QAction("Video öffnen …", self, shortcut=QKeySequence.Open)
        a.triggered.connect(lambda: self.import_source(None))
        m.addAction(a)
        a = QAction("Projekt öffnen …", self, shortcut="Ctrl+Shift+O")
        a.triggered.connect(self.open_project_dialog)
        m.addAction(a)
        a = QAction("Projekt speichern", self, shortcut=QKeySequence.Save)
        a.triggered.connect(self._save_project)
        m.addAction(a)
        m.addSeparator()
        a = QAction("Ausgabeordner öffnen", self)
        a.triggered.connect(lambda: self._open_dir(self.settings.resolved_output_dir()))
        m.addAction(a)
        m.addSeparator()
        a = QAction("Beenden", self, shortcut=QKeySequence.Quit)
        a.triggered.connect(self.close)
        m.addAction(a)
        m = mb.addMenu("&Bearbeiten")
        a = QAction("Einstellungen …", self, shortcut="Ctrl+,")
        a.triggered.connect(self.open_settings)
        m.addAction(a)
        m = mb.addMenu("&Werkzeuge")
        a = QAction("Einrichtung / Modelle …", self)
        a.triggered.connect(self.open_setup)
        m.addAction(a)
        a = QAction("Transkription neu berechnen", self)
        a.triggered.connect(lambda: self.run_analysis(force_transcript=True))
        m.addAction(a)
        a = self.log_dock.toggleViewAction()
        a.setText("Log-Fenster")
        a.setShortcut("Ctrl+L")
        m.addAction(a)
        a = QAction("Log-Ordner öffnen", self)
        a.triggered.connect(lambda: self._open_dir(log_file_path().parent))
        m.addAction(a)
        m = mb.addMenu("&Hilfe")
        a = QAction("Nach Updates suchen …", self)
        a.triggered.connect(self._check_updates)
        m.addAction(a)
        a = QAction("Über ClipForge", self)
        a.triggered.connect(self._about)
        m.addAction(a)

    # ================================================================== Jobs
    def _start_job(self, title: str, fn, on_done) -> bool:
        if self.job is not None:
            QMessageBox.information(self, APP_NAME, "Es läuft bereits ein Vorgang. Bitte warten oder abbrechen.")
            return False
        self._cancel_preview()
        job = Job(title, fn)
        job.progress.connect(self._on_progress)
        job.finished.connect(on_done)
        job.failed.connect(self._on_failed)
        job.cancelled.connect(lambda: self._status("Abgebrochen."))
        job.done.connect(self._job_done)
        self.job = job
        self.btn_cancel.setVisible(True)
        self.progress.setValue(0)
        self._status(f"{title} …")
        self._update_buttons()
        job.start()
        return True

    def _job_done(self) -> None:
        if self.job:
            self.job.wait(2000)
        self.job = None
        self.btn_cancel.setVisible(False)
        self.progress.setRange(0, 1000)
        self._update_buttons()

    def cancel_job(self) -> None:
        if self.job:
            self._status("Breche ab …")
            self.job.cancel()

    def _on_progress(self, f: float, msg: str) -> None:
        if f < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(f * 1000))
        if msg:
            self._status(msg)

    def _on_failed(self, msg: str, details: str) -> None:
        self._status("Fehler: " + msg.splitlines()[0])
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(APP_NAME)
        box.setText(msg)
        if details:
            box.setInformativeText(details if len(details) < 600 else details[:600] + " …")
        box.setDetailedText(f"Log-Datei: {log_file_path()}")
        box.exec()

    def _status(self, text: str) -> None:
        self.lbl_status.setText(text)

    def _update_buttons(self) -> None:
        busy = self.job is not None
        has_sel = bool(self.table.model_.checked_clips())
        self.btn_export_sel.setEnabled(not busy and has_sel and self.transcript is not None)
        self.btn_export_sel.setText(f"Ausgewählte exportieren ({len(self.table.model_.checked_clips())})")
        self.btn_export_one.setEnabled(not busy and self.clip is not None)
        self.btn_reanalyze.setEnabled(not busy and self.project is not None)
        self.btn_add.setEnabled(self.transcript is not None)
        self.btn_del.setEnabled(self.clip is not None and not busy)
        self.drop.setEnabled(not busy)

    # ================================================================== Import & Analyse
    def import_source(self, source: str | None) -> None:
        if self.job:
            QMessageBox.information(self, APP_NAME, "Bitte warte, bis der aktuelle Vorgang beendet ist.")
            return
        if not source:
            path, _ = QFileDialog.getOpenFileName(self, "Video öffnen", self.settings.last_open_dir, VIDEO_FILTER)
            if not path:
                return
            source = path
        if not is_url(source):
            if not Path(source).is_file():
                QMessageBox.warning(self, APP_NAME, f"Datei nicht gefunden:\n{source}")
                return
            if not is_supported(source):
                QMessageBox.warning(self, APP_NAME, "Dieses Format wird nicht unterstützt.\n"
                                    "Unterstützt: " + ", ".join(sorted(SUPPORTED_EXTENSIONS)))
                return
            self.settings.last_open_dir = str(Path(source).parent)
        self.ed_url.clear()
        self._clear_project()
        self.run_analysis(source=source)

    def run_analysis(self, source: str | None = None, force_transcript: bool = False,
                     force_analysis: bool = False) -> None:
        if source is None and self.project is None:
            return
        pipe = self.pipeline
        proj = self.project

        def work(progress, cancel):
            from ..core.jobs import Stage

            p = proj
            if source is not None:
                p = pipe.open_source(source, Stage(progress, 0, 0.1, "Import"), cancel)
            t = pipe.transcribe(p, Stage(progress, 0.1, 0.7, "Transkription"), cancel, force=force_transcript)
            if p.clips and not (force_analysis or force_transcript):
                return p, t, None
            try:
                pipe.analyze(p, t, Stage(progress, 0.7, 1.0, "KI-Analyse"), cancel,
                             force=force_analysis or force_transcript)
            except UserError as exc:
                # Transkript ist fertig -> Projekt trotzdem laden, Fehler danach anzeigen
                return p, t, exc
            return p, t, None

        self._start_job("Analyse", work, self._on_analysis_done)

    def _on_analysis_done(self, result) -> None:
        project, transcript, error = result
        self.load_project(project, transcript)
        self.progress.setValue(1000)
        if error is not None:
            self._on_failed(error.args[0] if error.args else str(error),
                            error.hint + "\n\nNach dem Anpassen der Einstellungen: „Neu analysieren“.")
            return
        self._status(f"{len(project.clips)} Clips gefunden – wähle einen Clip zur Bearbeitung.")

    def load_project(self, project: Project, transcript: Transcript | None) -> None:
        self.project = project
        self.transcript = transcript
        info = project.media
        self.lbl_project.setText(project.name)
        lang = {"de": "Deutsch", "en": "Englisch"}.get(project.language, project.language or "?")
        if info:
            self.lbl_info.setText(f"{info.display_size[0]}×{info.display_size[1]} · {fmt_time(info.duration)} · "
                                  f"Sprache: {lang} · {len(project.clips)} Clips")
        if transcript and info:
            words = transcript.words
            self.timeline.set_media(info.duration, [(w.start, w.end) for w in words],
                                    [s.start for s in split_sentences(words)])
        self.ed_credit.setText(project.source_credit)
        self.table.model_.set_clips(project.clips)
        self.table.sortByColumn(2, Qt.DescendingOrder)
        if Path(project.source_path).is_file() and self.view == "original":
            self._load_original()
        self._load_thumbs()
        if project.clips:
            best = max(project.clips, key=lambda c: c.score)
            self.table.select_clip(best.id)
        self._remember_project(project)
        self._update_buttons()

    def _clear_project(self) -> None:
        self.project, self.transcript, self.clip = None, None, None
        self.table.model_.set_clips([])
        self.timeline.clear()
        self.caption_editor.set_clip(None, None)
        self.details_widget.setEnabled(False)
        self.lbl_project.setText("Neues Projekt")
        self.lbl_info.setText("")
        self.ed_credit.clear()
        self._cancel_preview()
        self.player.release()

    def _load_thumbs(self) -> None:
        proj = self.project
        if not proj:
            return
        for c in proj.clips:
            def make(c=c):
                return c.id, self.pipeline.thumbnail(proj, c)

            def done(res, exc):
                if exc or not res or not res[1]:
                    return
                cid, path = res
                pix = QPixmap(str(path))
                if not pix.isNull():
                    self.table.model_.set_thumb(cid, pix)

            run_async(make, done)

    def open_project_dialog(self) -> None:
        dlg = ProjectDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.selected():
            return
        try:
            proj = load_project(dlg.selected())
        except Exception as exc:
            QMessageBox.warning(self, APP_NAME, f"Projekt konnte nicht geladen werden:\n{exc}")
            return
        if not Path(proj.source_path).is_file():
            QMessageBox.warning(self, APP_NAME, f"Die Quelldatei fehlt:\n{proj.source_path}\n\n"
                                "Bitte das Video erneut importieren.")
        transcript = proj.load_transcript()
        self._clear_project()
        if transcript is None:
            self.project = proj
            self.run_analysis()
        else:
            self.load_project(proj, transcript)

    def _remember_project(self, project: Project) -> None:
        rec = [p for p in self.settings.recent_projects if p != project.id]
        self.settings.recent_projects = [project.id] + rec[:9]
        self._persist_settings()

    # ================================================================== Clip-Bearbeitung
    def select_clip(self, clip: Clip | None) -> None:
        self.clip = clip
        self._loading_clip = True
        self.details_widget.setEnabled(clip is not None)
        if clip:
            self.lbl_score.setText(str(clip.score))
            self.lbl_reason.setText(clip.reason or "")
            self.ed_title.setText(clip.title)
            self.ed_tags.setText(" ".join(clip.hashtags))
            self.sp_score.setValue(clip.score)
            self._set_spin_range(clip.start, clip.end)
            self.cb_clip_reframe.setCurrentIndex(max(0, self.cb_clip_reframe.findData(clip.reframe_mode)))
            self.cb_clip_preset.setCurrentIndex(max(0, self.cb_clip_preset.findData(clip.caption_preset)))
            self.txt_hook.setPlainText(clip.hook or (self.transcript.text_between(clip.start, clip.start + 8)
                                                     if self.transcript else ""))
            self.timeline.set_range(clip.start, clip.end)
            self.player.set_loop(clip.start, clip.end)
            if self.view == "original":
                self.player.seek(clip.start)
            else:
                self._schedule_preview(0)
        else:
            self.timeline.clear()
        self.caption_editor.set_clip(clip, self.transcript)
        self._loading_clip = False
        self._update_buttons()

    def _set_spin_range(self, a: float, b: float) -> None:
        for sp, v in ((self.sp_start, a), (self.sp_end, b)):
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)
        self.lbl_dur.setText(f"  Dauer: {b - a:.1f} s")

    def _apply_range(self, a: float, b: float) -> None:
        if not self.clip:
            return
        dur = self.project.media.duration if self.project and self.project.media else b
        a = max(0.0, min(a, dur - 1))
        b = max(a + 1.0, min(b, dur))
        self.clip.start, self.clip.end = round(a, 3), round(b, 3)
        self._set_spin_range(self.clip.start, self.clip.end)
        self.timeline.set_range(self.clip.start, self.clip.end, recenter=False)
        self.player.set_loop(self.clip.start, self.clip.end)
        self.caption_editor.set_clip(self.clip, self.transcript)
        self.table.model_.refresh_clip(self.clip.id)
        self._mark_dirty()

    def _on_range_edited(self, a: float, b: float) -> None:
        self._apply_range(a, b)
        if self.view == "original":
            self.player.seek(a)

    def _spins_changed(self) -> None:
        if not self._loading_clip:
            self._apply_range(self.sp_start.value(), self.sp_end.value())

    def _details_changed(self, *_):
        if self._loading_clip or not self.clip:
            return
        c = self.clip
        c.title = self.ed_title.text().strip()
        c.hashtags = [t if t.startswith("#") else "#" + t for t in self.ed_tags.text().split() if t.strip("#")]
        c.score = self.sp_score.value()
        c.reframe_mode = self.cb_clip_reframe.currentData() or ""
        c.caption_preset = self.cb_clip_preset.currentData() or ""
        self.lbl_score.setText(str(c.score))
        self.table.model_.refresh_clip(c.id)
        self._mark_dirty()

    def add_manual_clip(self) -> None:
        if not self.project or not self.transcript:
            return
        info = self.project.media
        t = self.player.player.position() / 1000 if self.player.player is not None else 0.0
        if self.clip and t == 0:
            t = self.clip.end
        a = max(0.0, t)
        b = min(info.duration if info else a + 30, a + 30)
        clip = Clip(a, b, title="Manueller Clip", score=50, reason="Manuell angelegt", source="manual")
        self.project.clips.append(clip)
        self.table.model_.set_clips(self.project.clips)
        self.table.select_clip(clip.id)
        self._load_thumbs()
        self._mark_dirty()

    def delete_clip(self) -> None:
        if not self.project or not self.clip:
            return
        if QMessageBox.question(self, APP_NAME, f"Clip „{self.clip.title}“ entfernen?") != QMessageBox.Yes:
            return
        self.project.clips = [c for c in self.project.clips if c.id != self.clip.id]
        self.table.model_.set_clips(self.project.clips)
        self.select_clip(None)
        self._mark_dirty()

    def _replace_all(self, find: str, repl: str) -> None:
        if not self.project or not self.transcript:
            return
        total = sum(replace_in_clip(c, self.transcript, find, repl) for c in self.project.clips)
        self.caption_editor.set_clip(self.clip, self.transcript)
        self._mark_dirty()
        self._status(f"„{find}“ → „{repl}“: {total} Ersetzung(en)")

    def _mark_dirty(self) -> None:
        self._save_timer.start()
        self._schedule_preview()

    def _credit_changed(self, text: str) -> None:
        if self.project:
            self.project.source_credit = text.strip()
            self._mark_dirty()

    def _save_project(self) -> None:
        if self.project:
            try:
                self.project.save()
            except OSError as exc:
                log.error("Projekt konnte nicht gespeichert werden: %s", exc)

    # ================================================================== Player
    def _on_player_pos(self, t: float) -> None:
        self.timeline.set_playhead(t)

    def _seek_original(self, t: float) -> None:
        if self.view != "original":
            self._set_view("original")
        self.player.seek(t)

    def _set_view(self, view: str) -> None:
        self.view = view
        self.btn_preview.setChecked(view == "preview")
        self.btn_original.setChecked(view == "original")
        if view == "original":
            self._cancel_preview()
            self._load_original()
            if self.clip:
                self.player.seek(self.clip.start)
        else:
            self._schedule_preview(0)

    def _load_original(self) -> None:
        if self.project and Path(self.project.source_path).is_file():
            info = self.project.media
            ratio = info.display_size[0] / info.display_size[1] if info and info.display_size[1] else 16 / 9
            self.player.load(self.project.source_path, ratio=ratio)

    # ---- automatische Vorschau des fertigen Clips
    def _schedule_preview(self, delay_ms: int = 1200) -> None:
        if self.view != "preview" or not self.clip:
            return
        self._preview_timer.start(delay_ms)

    def _cancel_preview(self) -> None:
        self._preview_timer.stop()
        if self.preview_job is not None:
            self.preview_job.cancel()

    def render_preview(self) -> None:
        """Rendert den aktuellen Clip fertig geschnitten im Zielformat (halbe Auflösung, gecacht)."""
        if self.view != "preview" or not self.clip or not self.project or not self.transcript:
            return
        if self.job is not None:  # Export/Analyse läuft -> später erneut versuchen
            self._schedule_preview(3000)
            return
        if self.preview_job is not None:
            self.preview_job.cancel()
            self._schedule_preview(300)
            return
        proj, tr, clip, pipe = self.project, self.transcript, self.clip, self.pipeline
        w, h = self.settings.output_size
        cached = pipe.preview_path(proj, clip)
        if cached.is_file():
            if self.player.source_path != str(cached):
                self.player.load(str(cached), preview=True, ratio=w / h)
                self.player.play_clip()
            self._show_cut_info(clip)
            return
        self._save_project()
        self.player.release()
        self.player.set_message("⏳ Fertiger Clip wird gerendert …")
        job = Job("Vorschau", lambda progress, cancel: pipe.preview(proj, tr, clip, 0.0, progress, cancel))

        def prog(f, _msg):
            if f >= 0:
                self.player.set_message(f"⏳ Fertiger Clip wird gerendert … {int(f * 100)} %")

        def done(path):
            if self.clip is clip and self.view == "preview":
                self.player.load(str(path), preview=True, ratio=w / h)
                self.player.play_clip()
                self._show_cut_info(clip)

        def failed(msg, details):
            log.warning("Vorschau fehlgeschlagen: %s %s", msg, details)
            self.player.set_message(f"Vorschau fehlgeschlagen: {msg}")

        def finished_any():
            if self.preview_job is job:
                self.preview_job = None

        job.progress.connect(prog)
        job.finished.connect(done)
        job.failed.connect(failed)
        job.done.connect(finished_any)
        self.preview_job = job
        job.start()

    def _show_cut_info(self, clip: Clip) -> None:
        if not self.transcript:
            return
        from ..render.exporter import clip_timemap

        tm = clip_timemap(clip, self.transcript, self.settings)
        if tm.cut_count:
            self.lbl_cut.setText(f"✂ {tm.cut_count} Schnitte · {clip.duration:.0f} s → {tm.duration:.0f} s")
        else:
            self.lbl_cut.setText(f"{tm.duration:.0f} s")

    # ================================================================== Export
    def export_clips(self, clips: list[Clip]) -> None:
        if not clips or not self.project or not self.transcript:
            return
        self._save_project()
        proj, tr, pipe = self.project, self.transcript, self.pipeline

        def work(progress, cancel):
            return pipe.export_many(proj, tr, clips, None, progress, cancel)

        def done(paths_out):
            for c in clips:
                self.table.model_.refresh_clip(c.id)
            self._status(f"{len(paths_out)} Clip(s) exportiert.")
            if paths_out:
                box = QMessageBox(self)
                box.setWindowTitle(APP_NAME)
                box.setText(f"{len(paths_out)} Clip(s) exportiert nach:\n{Path(paths_out[0]).parent}")
                open_btn = box.addButton("Ordner öffnen", QMessageBox.AcceptRole)
                box.addButton(QMessageBox.Close)
                box.exec()
                if box.clickedButton() is open_btn:
                    self._open_dir(Path(paths_out[0]).parent)

        self._start_job(f"Export ({len(clips)} Clips)", work, done)

    # ================================================================== Einstellungen
    def _quick_changed(self, *_):
        self.settings.aspect = self.cb_aspect.currentData()
        self.settings.caption_preset = self.cb_preset.currentData()
        self.settings.caption_emojis = self.ck_emoji.isChecked()
        self._persist_settings()
        self._schedule_preview(300)

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() == QDialog.Accepted:
            new = dlg.result_settings()
            for k, v in new.to_dict().items():
                setattr(self.settings, k, v)
            self._persist_settings()
            for cb, val in ((self.cb_aspect, self.settings.aspect), (self.cb_preset, self.settings.caption_preset)):
                cb.blockSignals(True)
                cb.setCurrentIndex(max(0, cb.findData(val)))
                cb.blockSignals(False)
            self.ck_emoji.blockSignals(True)
            self.ck_emoji.setChecked(self.settings.caption_emojis)
            self.ck_emoji.blockSignals(False)
            self._status("Einstellungen gespeichert.")
            self._schedule_preview(300)

    def open_setup(self) -> None:
        SetupWizard(self.settings, self).exec()
        self._persist_settings()

    def _persist_settings(self) -> None:
        try:
            save_settings(self.settings)
        except OSError as exc:
            log.error("Einstellungen nicht speicherbar: %s", exc)

    # ================================================================== Sonstiges
    def _open_dir(self, path: Path) -> None:
        Path(path).mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _check_updates(self) -> None:
        from .updater import check_updates

        check_updates(self, self.settings, manual=True)

    def _about(self) -> None:
        QMessageBox.about(self, f"Über {APP_NAME}",
                          f"<h3>{APP_NAME} {__version__}</h3>"
                          "<p>Lokale KI-Clip-Fabrik: lange Videos → virale Kurzclips mit Auto-Reframing und "
                          "animierten Untertiteln.</p>"
                          "<p>Transkription: faster-whisper · Analyse: Ollama · Gesichtserkennung: MediaPipe · "
                          "Rendering: FFmpeg · Font: Inter (OFL)</p>"
                          f"<p>Daten: {paths.app_data_dir()}</p>")

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        urls = ev.mimeData().urls()
        if urls:
            u = urls[0]
            self.import_source(u.toLocalFile() if u.isLocalFile() else u.toString())

    def closeEvent(self, ev):
        if self.job:
            if QMessageBox.question(self, APP_NAME, "Ein Vorgang läuft noch. Abbrechen und beenden?") != QMessageBox.Yes:
                ev.ignore()
                return
            self.job.cancel()
            self.job.wait(8000)
        self._cancel_preview()
        if self.preview_job is not None:
            self.preview_job.wait(3000)
        self._save_project()
        self.settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode()
        self._persist_settings()
        self.player.release()
        self.log_panel.detach()
        super().closeEvent(ev)
