"""FFmpeg/Subprozess-Hilfen mit Fortschritt und Abbruch."""
from __future__ import annotations

import logging
import re
import subprocess
import threading
from collections import deque
from typing import Optional, Sequence

from ..config import paths
from .jobs import CancelToken, Cancelled, ProgressFn, UserError

log = logging.getLogger(__name__)

_TIME_RE = re.compile(r"out_time_(?:us|ms)=(\d+)")


def popen(cmd: Sequence[str], **kw) -> subprocess.Popen:
    log.debug("RUN %s", " ".join(map(str, cmd)))
    return subprocess.Popen(list(map(str, cmd)), **paths.subprocess_flags(), **kw)


def run_capture(cmd: Sequence[str], timeout: float = 120) -> subprocess.CompletedProcess:
    log.debug("RUN %s", " ".join(map(str, cmd)))
    return subprocess.run(list(map(str, cmd)), capture_output=True, timeout=timeout,
                          **paths.subprocess_flags())


class StderrCollector(threading.Thread):
    """Liest stderr eines Prozesses kontinuierlich (verhindert Deadlocks) und behält das Ende."""

    def __init__(self, stream, keep: int = 60):
        super().__init__(daemon=True)
        self.stream = stream
        self.lines: deque[str] = deque(maxlen=keep)

    def run(self) -> None:
        try:
            for raw in iter(self.stream.readline, b""):
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    self.lines.append(line)
        except (ValueError, OSError):
            pass

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def ffmpeg_error_summary(stderr: str) -> str:
    lines = [l for l in stderr.splitlines() if l.strip()]
    interesting = [l for l in lines if re.search(r"error|invalid|no such|not found|failed|unable", l, re.I)]
    return "\n".join((interesting or lines)[-6:])


def run_ffmpeg(args: Sequence[str], duration: float = 0.0, progress: Optional[ProgressFn] = None,
               cancel: Optional[CancelToken] = None, ffmpeg: str = "") -> None:
    """Startet ffmpeg mit -progress pipe:1 und meldet Fortschritt anhand out_time."""
    ff = ffmpeg or paths.require_ffmpeg()
    cmd = [ff, "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err = StderrCollector(proc.stderr)
    err.start()

    def _kill() -> None:
        try:
            proc.kill()
        except OSError:
            pass

    if cancel:
        cancel.on_cancel(_kill)
    try:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            m = _TIME_RE.search(raw.decode("ascii", "ignore"))
            if m and duration > 0 and progress:
                progress(min(1.0, int(m.group(1)) / 1e6 / duration), "")
        proc.wait()
        err.join(timeout=2)
    finally:
        if cancel:
            cancel.remove_callback(_kill)
    if cancel and cancel.cancelled:
        raise Cancelled("Vorgang abgebrochen")
    if proc.returncode != 0:
        log.error("ffmpeg fehlgeschlagen (%s):\n%s", proc.returncode, err.text)
        raise UserError("FFmpeg ist fehlgeschlagen.", ffmpeg_error_summary(err.text))
