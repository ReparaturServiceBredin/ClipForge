"""YouTube-/Web-Video-Download über yt-dlp (optional)."""
from __future__ import annotations

import logging
import re
from pathlib import Path

from ..config import paths
from ..core.jobs import CancelToken, Cancelled, ProgressFn, UserError

log = logging.getLogger(__name__)

URL_RE = re.compile(r"^https?://", re.I)


def is_url(text: str) -> bool:
    return bool(URL_RE.match(text.strip()))


def download(url: str, progress: ProgressFn | None = None, cancel: CancelToken | None = None,
             out_dir: Path | None = None, max_height: int = 1080, meta: dict | None = None) -> Path:
    """Lädt ein Video. Ist `meta` ein dict, werden Kanal/Titel/URL für die Quellenangabe eingetragen."""
    try:
        import yt_dlp
    except ImportError as exc:  # pragma: no cover
        raise UserError("yt-dlp ist nicht installiert.", "pip install yt-dlp") from exc

    out_dir = out_dir or paths.downloads_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict = {}

    def hook(d: dict) -> None:
        if cancel and cancel.cancelled:
            raise Cancelled("Download abgebrochen")
        if d.get("status") == "downloading" and progress:
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes", 0)
            speed = d.get("speed") or 0
            msg = f"{done / 1e6:.1f} MB" + (f" / {total / 1e6:.1f} MB" if total else "")
            if speed:
                msg += f"  ({speed / 1e6:.1f} MB/s)"
            progress(done / total if total else -1, msg)
        elif d.get("status") == "finished":
            result["file"] = d.get("filename")

    def pp_hook(d: dict) -> None:
        if d.get("status") == "finished":
            fp = d.get("info_dict", {}).get("filepath")
            if fp:
                result["file"] = fp

    ff = paths.ffmpeg_path()
    opts = {
        "format": f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/bv*[height<={max_height}]+ba/"
                  f"b[height<={max_height}]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(out_dir / "%(title).80B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [hook],
        "postprocessor_hooks": [pp_hook],
        "restrictfilenames": False,
        "windowsfilenames": True,
    }
    if ff:
        opts["ffmpeg_location"] = str(Path(ff).parent)
    log.info("Lade Video herunter: %s", url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            final = result.get("file") or ydl.prepare_filename(info)
            if meta is not None and isinstance(info, dict):
                meta.update(channel=info.get("channel") or info.get("uploader") or "",
                            title=info.get("title") or "", url=info.get("webpage_url") or url,
                            site=info.get("extractor_key") or "")
    except Cancelled:
        raise
    except Exception as exc:
        if cancel and cancel.cancelled:
            raise Cancelled("Download abgebrochen") from exc
        raise UserError("Download fehlgeschlagen.", f"{exc}\n\nPrüfe den Link und deine Internetverbindung.") from exc
    path = Path(final)
    if not path.exists():
        # Nach dem Mergen kann sich die Endung geändert haben
        candidates = sorted(path.parent.glob(path.stem + ".*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not candidates:
            raise UserError("Download beendet, aber die Datei wurde nicht gefunden.")
        path = candidates[0]
    log.info("Download fertig: %s", path)
    return path


def credit_from_meta(meta: dict) -> str:
    """Quellenangabe aus yt-dlp-Metadaten, z. B. "YouTube · Kanalname"."""
    site = {"Youtube": "YouTube", "YoutubeTab": "YouTube", "TikTok": "TikTok", "Instagram": "Instagram",
            "Twitch": "Twitch", "TwitchVod": "Twitch", "Vimeo": "Vimeo"}.get(meta.get("site", ""), meta.get("site", ""))
    channel = (meta.get("channel") or "").strip()
    return " · ".join(x for x in (site, channel) if x)
