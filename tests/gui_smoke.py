"""GUI-Smoke-Test (offscreen): Import -> Analyse -> Clip wählen -> Untertitel editieren -> Vorschau -> Export.

    QT_QPA_PLATFORM=offscreen python tests/gui_smoke.py <video.mp4> <screenshot-ordner>
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from clipforge.config.logging_setup import setup_logging  # noqa: E402
from clipforge.config.settings import load_settings  # noqa: E402


def wait_job(win, timeout=900):
    t0 = time.time()
    loop = QEventLoop()
    while win.job is not None and time.time() - t0 < timeout:
        QTimer.singleShot(100, loop.quit)
        loop.exec()
    assert win.job is None, "Job hängt"
    for _ in range(5):
        QTimer.singleShot(50, loop.quit)
        loop.exec()


def main() -> int:
    video, shots = sys.argv[1], Path(sys.argv[2])
    shots.mkdir(parents=True, exist_ok=True)
    setup_logging()
    app = QApplication([])
    from clipforge.ui.main_window import MainWindow
    from clipforge.ui.settings_dialog import SettingsDialog
    from clipforge.ui.setup_wizard import SetupWizard
    from clipforge.ui.theme import apply_theme

    apply_theme(app)
    errors = []
    QMessageBox.warning = lambda *a, **k: errors.append(a[2] if len(a) > 2 else a)  # keine modalen Dialoge
    QMessageBox.information = lambda *a, **k: None
    s = load_settings()
    s.first_run_done = True
    win = MainWindow(s)
    win._on_failed = lambda m, d: errors.append(f"{m} {d}")
    win.resize(1480, 920)
    win.show()
    win.import_source(video)
    wait_job(win)
    assert not errors, errors
    assert win.project and win.project.clips, "keine Clips"
    print("Clips:", len(win.project.clips), "UI-Ready")
    win.log_dock.setVisible(True)
    clip = win.clip
    assert clip is not None
    QApplication.processEvents()
    time.sleep(1.5)
    QApplication.processEvents()
    win.grab().save(str(shots / "main.png"))

    # Untertitel korrigieren
    win.tabs.setCurrentIndex(1)
    ed = win.caption_editor
    item = ed.table.item(0, 1)
    orig = item.text()
    item.setText(orig.replace("werde ich", "wird dich") if "werde ich" in orig else orig + " Test")
    assert clip.edited_words is not None
    win.grab().save(str(shots / "captions.png"))
    # Zeitraum per Timeline-Signal ändern
    win._on_range_edited(clip.start + 0.5, clip.end - 0.5)
    assert abs(win.sp_start.value() - clip.start) < 1e-6
    # Vorschau rendern
    win.render_preview()
    wait_job(win)
    assert not errors, errors
    prev = win.project.cache.dir / "preview" / f"{clip.id}.mp4"
    assert prev.is_file(), "Vorschau fehlt"
    print("Vorschau:", prev)
    # Export (ein Clip)
    QMessageBox.exec = lambda self: 0
    win.export_clips([clip])
    wait_job(win)
    assert not errors, errors
    assert clip.exported_path and Path(clip.exported_path).is_file()
    print("Export:", clip.exported_path)

    dlg = SettingsDialog(s, win)
    dlg.resize(700, 600)
    dlg.show()
    for i in range(dlg.findChild(type(win.tabs)).count()):
        dlg.findChild(type(win.tabs)).setCurrentIndex(i)
        QApplication.processEvents()
        time.sleep(0.3)
        QApplication.processEvents()
        dlg.grab().save(str(shots / f"settings_{i}.png"))
    dlg.close()
    wiz = SetupWizard(s, win)
    wiz.show()
    for _ in range(30):
        QApplication.processEvents()
        time.sleep(0.1)
    wiz.grab().save(str(shots / "setup.png"))
    wiz.close()
    win.close()
    print("GUI-Smoke-Test OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
