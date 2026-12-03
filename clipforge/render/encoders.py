"""H.264-Encoder-Erkennung: NVENC / QSV / AMF (Hardware) mit Fallback auf libx264."""
from __future__ import annotations

import logging
import threading

from ..config import paths
from ..core.proc import run_capture

log = logging.getLogger(__name__)

HW_ENCODERS = {"nvenc": "h264_nvenc", "qsv": "h264_qsv", "amf": "h264_amf"}
_lock = threading.Lock()
_available: list[str] | None = None


def _probe_encoder(ff: str, codec: str) -> bool:
    """Echter Test-Encode: Ein gelistetes Encoder-Modul heißt nicht, dass die Hardware vorhanden ist."""
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=320x240:d=0.2",
           "-frames:v", "3", "-c:v", codec, "-f", "null", "-"]
    try:
        res = run_capture(cmd, timeout=20)
        return res.returncode == 0
    except Exception:
        return False


def available_encoders() -> list[str]:
    """Liste der nutzbaren Encoder-Kürzel in Prioritätsreihenfolge, immer inkl. 'x264'."""
    global _available
    with _lock:
        if _available is not None:
            return _available
        ff = paths.ffmpeg_path()
        found: list[str] = []
        if ff:
            try:
                listing = run_capture([ff, "-hide_banner", "-encoders"], timeout=20).stdout.decode("utf-8", "ignore")
            except Exception:
                listing = ""
            for key, codec in HW_ENCODERS.items():
                if codec in listing and _probe_encoder(ff, codec):
                    found.append(key)
        found.append("x264")
        _available = found
        log.info("Verfügbare Encoder: %s", ", ".join(found))
        return found


def choose_encoder(preference: str) -> str:
    avail = available_encoders()
    if preference != "auto":
        if preference in avail:
            return preference
        log.warning("Encoder '%s' nicht verfügbar - nutze %s", preference, avail[0])
    return avail[0]


def encoder_args(kind: str, quality: int, fps: int) -> list[str]:
    gop = str(fps * 2)
    if kind == "nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(quality),
                "-b:v", "0", "-maxrate", "20M", "-bufsize", "40M", "-profile:v", "high", "-g", gop]
    if kind == "qsv":
        return ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", str(quality + 2),
                "-look_ahead", "0", "-profile:v", "high", "-g", gop]
    if kind == "amf":
        return ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", str(quality),
                "-qp_p", str(quality + 2), "-profile:v", "high", "-g", gop]
    if kind == "x264_preview":  # schnelle In-App-Vorschau
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "27", "-tune", "zerolatency", "-g", gop]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(quality), "-profile:v", "high",
            "-g", gop]
