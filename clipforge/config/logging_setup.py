"""Logging in eine rotierende Datei + Konsole."""
from __future__ import annotations

import logging
import logging.handlers
import sys

from . import paths

LOG_FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
_configured = False


def log_file_path():
    return paths.logs_dir() / "clipforge.log"


def setup_logging(level: int = logging.INFO, console: bool = True) -> None:
    global _configured
    if _configured:
        return
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    fh = logging.handlers.RotatingFileHandler(
        log_file_path(), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(LOG_FORMAT))
    root.addHandler(fh)
    if console and sys.stderr is not None:
        ch = logging.StreamHandler(sys.stderr)
        ch.setLevel(level)
        ch.setFormatter(logging.Formatter("%(levelname)-7s %(message)s"))
        root.addHandler(ch)
    for noisy in ("urllib3", "httpx", "httpcore", "huggingface_hub", "faster_whisper", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True
