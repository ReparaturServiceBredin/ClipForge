"""Font-Verwaltung: mitgelieferte, eigene und System-Fonts für libass (FFmpeg) bereitstellen.

libass bekommt über `fontsdir` einen kuratierten Ordner. So funktionieren Untertitel unabhängig
davon, ob die mitgelieferte FFmpeg-Version eine Fontconfig-Konfiguration besitzt.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

from ..config import paths

log = logging.getLogger(__name__)
FONT_EXT = {".ttf", ".otf", ".ttc"}


def system_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    if paths.IS_WINDOWS:
        dirs.append(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    elif paths.sys.platform == "darwin":
        dirs += [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library" / "Fonts"]
    else:
        dirs += [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".fonts",
                 Path.home() / ".local" / "share" / "fonts"]
    return [d for d in dirs if d.is_dir()]


def _font_names(path: Path) -> list[str]:
    """Familien-/Vollnamen einer Fontdatei (über Pillow/FreeType)."""
    try:
        from PIL import ImageFont

        f = ImageFont.truetype(str(path), 12)
        fam, sty = f.getname()
        names = {fam}
        if sty and sty.lower() not in ("regular", "normal", "book"):
            names.add(f"{fam} {sty}")
        return sorted(n for n in names if n)
    except Exception:
        return []


def _scan(dirs: list[Path]) -> dict[str, str]:
    index: dict[str, str] = {}
    for d in dirs:
        for p in d.rglob("*"):
            if p.suffix.lower() in FONT_EXT:
                for name in _font_names(p):
                    index.setdefault(name, str(p))
    return index


def font_index(custom_dir: str = "", refresh: bool = False) -> dict[str, str]:
    """Name -> Datei. System-Fonts werden gecacht, mitgelieferte/eigene jedes Mal gescannt."""
    cache = paths.cache_dir() / "font_index.json"
    system: dict[str, str] = {}
    if cache.is_file() and not refresh:
        try:
            system = json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            system = {}
    if not system:
        system = _scan(system_font_dirs())
        try:
            cache.write_text(json.dumps(system), encoding="utf-8")
        except OSError:
            pass
    own_dirs = [paths.assets_dir() / "fonts"]
    if custom_dir and Path(custom_dir).is_dir():
        own_dirs.append(Path(custom_dir))
    own = _scan(own_dirs)
    merged = dict(system)
    merged.update(own)
    return merged


def available_fonts(custom_dir: str = "") -> list[str]:
    return sorted(font_index(custom_dir), key=str.lower)


def prepare_fonts_dir(font_names: list[str], custom_dir: str = "") -> Path:
    """Kopiert mitgelieferte + eigene Fonts und die benötigten System-Fonts in einen Ordner."""
    target = paths.cache_dir() / "libass_fonts"
    target.mkdir(parents=True, exist_ok=True)
    sources: list[Path] = []
    for d in [paths.assets_dir() / "fonts", Path(custom_dir) if custom_dir else None]:
        if d and d.is_dir():
            sources += [p for p in d.iterdir() if p.suffix.lower() in FONT_EXT]
    idx = None
    for name in font_names:
        if not any(name.lower() in n.lower() for n in [p.stem for p in sources]):
            idx = idx or font_index(custom_dir)
            f = idx.get(name) or next((v for k, v in idx.items() if k.lower() == name.lower()), None)
            if f:
                sources.append(Path(f))
            else:
                log.warning("Font '%s' nicht gefunden - libass nutzt einen Ersatz-Font.", name)
    for src in sources:
        dst = target / src.name
        try:
            if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                shutil.copy2(src, dst)
        except OSError as exc:
            log.debug("Font %s nicht kopierbar: %s", src, exc)
    return target


def install_custom_font(src: Path, custom_dir: str) -> Path:
    d = Path(custom_dir) if custom_dir else paths.app_data_dir() / "fonts"
    d.mkdir(parents=True, exist_ok=True)
    dst = d / src.name
    shutil.copy2(src, dst)
    return dst


def emoji_font_path() -> str | None:
    candidates = []
    if paths.IS_WINDOWS:
        candidates.append(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "seguiemj.ttf")
    candidates += [paths.assets_dir() / "fonts" / "NotoColorEmoji.ttf",
                   Path("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"),
                   Path("/System/Library/Fonts/Apple Color Emoji.ttc")]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None
