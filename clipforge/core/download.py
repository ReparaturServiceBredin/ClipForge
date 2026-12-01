"""HTTP-Downloads mit Fortschritt, Abbruch und atomarem Umbenennen."""
from __future__ import annotations

import logging
from pathlib import Path

import requests

from .jobs import CancelToken, Cancelled, ProgressFn, UserError

log = logging.getLogger(__name__)
USER_AGENT = "ClipForge/1.0"


def download_file(url: str, dst: Path, progress: ProgressFn | None = None,
                  cancel: CancelToken | None = None, expected_size: int = 0,
                  label: str = "", done_offset: int = 0, grand_total: int = 0) -> Path:
    """Lädt url nach dst. Mit grand_total/done_offset kann über mehrere Dateien summiert werden."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    try:
        with requests.get(url, stream=True, timeout=(15, 60), headers={"User-Agent": USER_AGENT},
                          allow_redirects=True) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or expected_size or 0)
            grand = grand_total or total
            done = 0
            with part.open("wb") as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    if cancel and cancel.cancelled:
                        raise Cancelled("Download abgebrochen")
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        cur = done_offset + done
                        msg = f"{label} {cur / 1e6:.0f} / {grand / 1e6:.0f} MB" if grand else f"{label} {cur / 1e6:.0f} MB"
                        progress(cur / grand if grand else -1, msg.strip())
        part.replace(dst)
        return dst
    except Cancelled:
        part.unlink(missing_ok=True)
        raise
    except requests.RequestException as exc:
        part.unlink(missing_ok=True)
        raise UserError(f"Download fehlgeschlagen: {url}",
                        f"{exc}\nPrüfe deine Internetverbindung (nur beim ersten Start nötig).") from exc
