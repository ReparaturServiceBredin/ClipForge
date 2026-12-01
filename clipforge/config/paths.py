"""Pfade: AppData, Modelle, Cache, Logs, mitgelieferte Ressourcen und FFmpeg."""
from __future__ import annotations

import os
import shutil
import sys
from functools import lru_cache
from pathlib import Path

APP_DIR_NAME = "ClipForge"
IS_WINDOWS = sys.platform.startswith("win")
EXE_SUFFIX = ".exe" if IS_WINDOWS else ""


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    """Ordner, in dem die App liegt (bei PyInstaller: Ordner der .exe)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def resource_dir() -> Path:
    """Ordner mit gebündelten Ressourcen (assets/). Bei onefile: _MEIPASS."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return install_dir()


def assets_dir() -> Path:
    return resource_dir() / "assets"


def app_data_dir() -> Path:
    override = os.environ.get("CLIPFORGE_HOME")
    if override:
        base = Path(override)
    elif IS_WINDOWS:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_DIR_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sub(name: str) -> Path:
    p = app_data_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    return _sub("models")


def cache_dir() -> Path:
    return _sub("cache")


def projects_dir() -> Path:
    return _sub("projects")


def logs_dir() -> Path:
    return _sub("logs")


def downloads_dir() -> Path:
    return _sub("downloads")


def default_output_dir() -> Path:
    videos = Path.home() / ("Videos" if IS_WINDOWS else "Videos")
    out = videos / "ClipForge"
    return out


def settings_file() -> Path:
    return app_data_dir() / "settings.json"


@lru_cache(maxsize=None)
def _find_binary(name: str, custom: str = "") -> str | None:
    candidates: list[Path] = []
    if custom:
        c = Path(custom)
        candidates.append(c if c.suffix or not IS_WINDOWS else c.with_suffix(".exe"))
        candidates.append(c / f"{name}{EXE_SUFFIX}")
    for base in (install_dir(), resource_dir()):
        candidates += [
            base / f"{name}{EXE_SUFFIX}",
            base / "ffmpeg" / f"{name}{EXE_SUFFIX}",
            base / "ffmpeg" / "bin" / f"{name}{EXE_SUFFIX}",
            base / "vendor" / "ffmpeg" / f"{name}{EXE_SUFFIX}",
            base / "vendor" / "ffmpeg" / "bin" / f"{name}{EXE_SUFFIX}",
        ]
    for c in candidates:
        if c.is_file():
            return str(c)
    found = shutil.which(name)
    return found


def ffmpeg_path(custom: str = "") -> str | None:
    return _find_binary("ffmpeg", custom)


def ffprobe_path(custom: str = "") -> str | None:
    ff = ffmpeg_path(custom)
    if ff:
        sibling = Path(ff).with_name(f"ffprobe{EXE_SUFFIX}")
        if sibling.is_file():
            return str(sibling)
    return _find_binary("ffprobe", custom)


def require_ffmpeg(custom: str = "") -> str:
    ff = ffmpeg_path(custom)
    if not ff:
        raise FileNotFoundError(
            "FFmpeg wurde nicht gefunden. Lege ffmpeg.exe und ffprobe.exe in den Ordner "
            f"'{install_dir() / 'ffmpeg'}' oder installiere FFmpeg systemweit."
        )
    return ff


def require_ffprobe(custom: str = "") -> str:
    fp = ffprobe_path(custom)
    if not fp:
        raise FileNotFoundError(
            "FFprobe wurde nicht gefunden. Es gehört zu FFmpeg und muss neben ffmpeg.exe liegen."
        )
    return fp


def subprocess_flags() -> dict:
    """Unter Windows kein Konsolenfenster für Subprozesse öffnen."""
    if IS_WINDOWS:
        import subprocess

        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}
