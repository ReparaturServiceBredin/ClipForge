"""GUI-Start: Logging, Theme, globale Fehlerbehandlung, Einrichtungsassistent, Hauptfenster."""
from __future__ import annotations

import logging
import sys
import traceback

from .. import APP_NAME, __version__
from ..config import paths
from ..config.logging_setup import log_file_path, setup_logging
from ..config.settings import load_settings, save_settings

log = logging.getLogger(__name__)


def _install_excepthook() -> None:
    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.critical("Unbehandelter Fehler:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            if QApplication.instance():
                QMessageBox.critical(None, APP_NAME, f"Unerwarteter Fehler: {exc}\n\n"
                                     f"Details stehen in der Log-Datei:\n{log_file_path()}")
        except Exception:
            pass

    sys.excepthook = hook


def run_gui(argv: list[str] | None = None) -> int:
    setup_logging(logging.INFO, console=not paths.is_frozen())
    _install_excepthook()
    log.info("%s %s startet (Python %s, frozen=%s)", APP_NAME, __version__, sys.version.split()[0], paths.is_frozen())
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(__version__)
    # Qt-Standarddialoge (OK/Abbrechen, Dateidialog) auf Deutsch
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

    translators = []
    for name in ("qtbase_de", "qt_de"):
        tr = QTranslator(app)
        if tr.load(name, QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(tr)
            translators.append(tr)
    QLocale.setDefault(QLocale(QLocale.German, QLocale.Germany))
    icon = paths.assets_dir() / "icon.ico"
    if not icon.is_file():
        icon = paths.assets_dir() / "icon.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))

    from .main_window import MainWindow
    from .setup_wizard import SetupWizard
    from .theme import apply_theme

    apply_theme(app)
    settings = load_settings()
    win = MainWindow(settings)
    win.show()
    if not settings.first_run_done:
        SetupWizard(settings, win).exec()
        settings.first_run_done = True
        save_settings(settings)
    # Datei als Argument (z. B. "Öffnen mit ClipForge")
    args = [a for a in (argv or []) if not a.startswith("-")]
    if args:
        win.import_source(args[0])
    if settings.auto_update_check and paths.is_frozen():
        from PySide6.QtCore import QTimer

        from .updater import check_updates

        QTimer.singleShot(4000, lambda: check_updates(win, settings))
    return app.exec()
