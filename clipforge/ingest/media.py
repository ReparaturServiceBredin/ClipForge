"""Video einlesen: Format prüfen, Metadaten (ffprobe), Audio extrahieren, Thumbnails."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import numpy as np

from ..config import paths
from ..core.jobs import CancelToken, ProgressFn, UserError
from ..core.proc import popen, run_capture, run_ffmpeg
from ..core.types import MediaInfo

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


def is_supported(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_EXTENSIONS


def file_fingerprint(path: str | Path) -> str:
    """Schneller, stabiler Hash: Größe + Anfang + Ende der Datei (für den Cache)."""
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha1(str(size).encode())
    chunk = 4 * 1024 * 1024
    with p.open("rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(0, size - chunk))
            h.update(f.read(chunk))
    return h.hexdigest()[:16]


def _parse_fps(rate: str) -> float:
    try:
        if "/" in rate:
            a, b = rate.split("/")
            return float(a) / float(b) if float(b) else 0.0
        return float(rate)
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe(path: str | Path) -> MediaInfo:
    p = Path(path)
    if not p.is_file():
        raise UserError(f"Datei nicht gefunden: {p}")
    if not is_supported(p):
        raise UserError(f"Nicht unterstütztes Format: {p.suffix}",
                        "Unterstützt werden: " + ", ".join(sorted(SUPPORTED_EXTENSIONS)))
    res = run_capture([paths.require_ffprobe(), "-v", "error", "-print_format", "json",
                       "-show_format", "-show_streams", str(p)], timeout=60)
    if res.returncode != 0:
        raise UserError("Die Videodatei konnte nicht gelesen werden (beschädigt?).",
                        res.stderr.decode("utf-8", "replace")[-400:])
    data = json.loads(res.stdout.decode("utf-8", "replace") or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise UserError("Die Datei enthält keine Videospur.")
    duration = float(data.get("format", {}).get("duration") or v.get("duration") or 0)
    rotation = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(round(float(sd["rotation"]))) % 360
    if "rotate" in (v.get("tags") or {}):
        rotation = int(v["tags"]["rotate"]) % 360
    fps = _parse_fps(v.get("avg_frame_rate", "0/0")) or _parse_fps(v.get("r_frame_rate", "0/0")) or 30.0
    info = MediaInfo(
        path=str(p.resolve()), duration=duration, width=int(v.get("width", 0)),
        height=int(v.get("height", 0)), fps=fps, has_audio=a is not None,
        audio_channels=int(a.get("channels", 0)) if a else 0, rotation=rotation,
        video_codec=v.get("codec_name", ""),
    )
    if info.duration <= 0:
        raise UserError("Die Videolänge konnte nicht bestimmt werden.")
    log.info("Video: %s  %dx%d  %.2f fps  %.1fs  audio=%s", p.name, *info.display_size, info.fps,
             info.duration, info.has_audio)
    return info


def extract_audio(src: str | Path, dst: str | Path, progress: ProgressFn | None = None,
                  cancel: CancelToken | None = None, duration: float = 0.0, channels: int = 1) -> Path:
    """16 kHz WAV für Whisper bzw. Audioanalyse."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part.wav")
    run_ffmpeg(["-i", str(src), "-vn", "-ac", str(channels), "-ar", "16000", "-c:a", "pcm_s16le",
                str(tmp)], duration=duration, progress=progress, cancel=cancel)
    tmp.replace(dst)
    return dst


def load_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """Liest eine PCM16-WAV als float32-Array (frames, channels)."""
    import wave

    with wave.open(str(path), "rb") as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        raw = w.readframes(n)
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data.reshape(-1, ch), sr


def extract_frame(src: str | Path, t: float, width: int = 320) -> np.ndarray | None:
    """Einzelnes Frame als BGR-Array (für Thumbnails)."""
    cmd = [paths.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, t):.3f}",
           "-i", str(src), "-frames:v", "1", "-vf", f"scale={width}:-2", "-f", "image2pipe",
           "-vcodec", "png", "-"]
    res = run_capture(cmd, timeout=60)
    if res.returncode != 0 or not res.stdout:
        return None
    import cv2

    return cv2.imdecode(np.frombuffer(res.stdout, np.uint8), cv2.IMREAD_COLOR)


def save_thumbnail(src: str | Path, t: float, dst: str | Path, width: int = 320) -> Path | None:
    import cv2

    img = extract_frame(src, t, width)
    if img is None:
        return None
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if ok:
        dst.write_bytes(buf.tobytes())
        return dst
    return None


class FrameReader:
    """Liest Frames eines Zeitbereichs per ffmpeg-Pipe (BGR24, feste FPS, optional skaliert)."""

    def __init__(self, src: str | Path, start: float, duration: float, fps: float,
                 size: tuple[int, int], cancel: CancelToken | None = None):
        self.w, self.h = size
        self.frame_bytes = self.w * self.h * 3
        cmd = [paths.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin",
               "-ss", f"{max(0.0, start):.3f}", "-i", str(src), "-t", f"{duration:.3f}",
               "-an", "-sn", "-vf", f"fps={fps},scale={self.w}:{self.h}:flags=bicubic",
               "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
        import subprocess

        self.proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          bufsize=self.frame_bytes * 2)
        self.cancel = cancel
        if cancel:
            cancel.on_cancel(self.close)

    def __iter__(self):
        assert self.proc.stdout is not None
        while True:
            try:
                buf = self.proc.stdout.read(self.frame_bytes)
            except (ValueError, OSError):  # bei Abbruch von anderem Thread geschlossen
                break
            if not buf or len(buf) < self.frame_bytes:
                break
            yield np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)
        self.close()

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            if self.proc.stdout:
                self.proc.stdout.close()
            self.proc.wait(timeout=5)
        except Exception:
            pass
        if self.cancel:
            self.cancel.remove_callback(self.close)
