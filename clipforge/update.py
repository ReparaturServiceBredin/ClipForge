"""Auto-Update über GitHub-Releases.

Ablauf: neueste Release-Version abfragen -> mit der eigenen Version vergleichen -> Setup-exe herunterladen
-> Installer still starten (er schließt ClipForge, installiert und startet es neu).
Die portable Version kann sich nicht selbst ersetzen; dort wird nur auf die neue Version hingewiesen.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .config import paths
from .core.download import download_file
from .core.jobs import CancelToken, ProgressFn

log = logging.getLogger(__name__)

REPO = "ReparaturServiceBredin/ClipForge"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"


@dataclass
class UpdateInfo:
    version: str
    notes: str
    page_url: str
    setup_url: str = ""
    setup_name: str = ""
    setup_size: int = 0


def parse_version(text: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", text.split("-")[0].split("+")[0])
    return tuple(int(n) for n in nums[:4]) or (0,)


def is_newer(remote: str, local: str = __version__) -> bool:
    a, b = parse_version(remote), parse_version(local)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def check_for_update(timeout: float = 8.0) -> UpdateInfo | None:
    """Gibt Infos zur neuen Version zurück oder None, wenn ClipForge aktuell ist."""
    req = urllib.request.Request(API_LATEST, headers={"Accept": "application/vnd.github+json",
                                                      "User-Agent": f"ClipForge/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:  # noch kein Release veröffentlicht
            return None
        raise
    tag = data.get("tag_name") or ""
    if not tag or data.get("draft") or data.get("prerelease"):
        return None
    if not is_newer(tag):
        log.info("ClipForge ist aktuell (%s, neuestes Release %s)", __version__, tag)
        return None
    info = UpdateInfo(version=tag.lstrip("vV"), notes=(data.get("body") or "").strip(),
                      page_url=data.get("html_url") or RELEASES_PAGE)
    for asset in data.get("assets", []):
        name = asset.get("name", "")
        if name.lower().endswith(".exe") and "setup" in name.lower():
            info.setup_url = asset.get("browser_download_url", "")
            info.setup_name = name
            info.setup_size = int(asset.get("size") or 0)
            break
    log.info("Update verfügbar: %s -> %s", __version__, info.version)
    return info


def is_installed() -> bool:
    """True, wenn ClipForge über den Installer installiert wurde (Inno-Setup-Deinstaller liegt daneben)."""
    if not getattr(sys, "frozen", False) or not paths.IS_WINDOWS:
        return False
    app_dir = Path(sys.executable).resolve().parent
    return any(app_dir.glob("unins*.exe"))


def can_self_update(info: UpdateInfo) -> bool:
    return bool(info.setup_url) and is_installed()


def download_update(info: UpdateInfo, progress: ProgressFn | None = None,
                    cancel: CancelToken | None = None) -> Path:
    target = paths.downloads_dir() / "updates" / (info.setup_name or f"ClipForge-Setup-{info.version}.exe")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and info.setup_size and target.stat().st_size == info.setup_size:
        return target
    download_file(info.setup_url, target, progress, cancel)
    if info.setup_size and target.stat().st_size != info.setup_size:
        target.unlink(missing_ok=True)
        raise OSError("Update-Download unvollständig")
    return target


def launch_installer(setup: Path) -> None:
    """Startet den Installer still. Er schließt laufende ClipForge-Fenster und startet die App danach neu."""
    install_dir = Path(sys.executable).resolve().parent
    import os

    pf = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
    all_users = any(p and str(install_dir).lower().startswith(p.lower()) for p in pf)
    args = [str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
            "/ALLUSERS" if all_users else "/CURRENTUSER", f"/DIR={install_dir}"]
    log.info("Starte Update-Installer: %s", " ".join(args))
    flags = 0
    if paths.IS_WINDOWS:
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, close_fds=True, creationflags=flags)
