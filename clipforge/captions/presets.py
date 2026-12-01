"""Untertitel-Presets (Stil der animierten Wort-für-Wort-Untertitel)."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, fields, replace

from ..config import paths

log = logging.getLogger(__name__)


@dataclass
class CaptionStyle:
    name: str
    font: str = "Inter Black"
    size: float = 0.072  # relativ zu sqrt(Breite*Höhe)
    color: str = "#FFFFFF"
    highlight: str = "#FFE000"
    outline_color: str = "#000000"
    outline: float = 0.075  # relativ zur Schriftgröße
    shadow: float = 0.0
    shadow_color: str = "#000000"
    bold: bool = False
    uppercase: bool = True
    max_words: int = 3
    position: str = "bottom"  # bottom | center | top
    margin_v: float = 0.24  # Abstand vom Rand relativ zur Höhe (bei bottom/top)
    # Animation des aktiven Worts: pop | color | box | karaoke | none
    animation: str = "pop"
    pop_scale: int = 118
    box_color: str = "#00C853"
    box_text_color: str = "#FFFFFF"
    letter_spacing: float = 0.0
    fade_ms: int = 0
    emojis: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CaptionStyle":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


BUILTIN: dict[str, CaptionStyle] = {
    "Hormozi": CaptionStyle("Hormozi", font="Inter Black", highlight="#FFE000", animation="pop",
                            max_words=3, uppercase=True, outline=0.09, shadow=0.04),
    "OpusClip": CaptionStyle("OpusClip", font="Inter ExtraBold", size=0.062, highlight="#FFFFFF",
                             animation="box", box_color="#04C46A", max_words=4, uppercase=False,
                             outline=0.06, margin_v=0.26),
    "Beast": CaptionStyle("Beast", font="Inter Black", size=0.085, highlight="#FF2D2D", animation="pop",
                          pop_scale=125, max_words=2, uppercase=True, outline=0.11, shadow=0.05,
                          position="center"),
    "Karaoke": CaptionStyle("Karaoke", font="Inter ExtraBold", size=0.06, color="#FFFFFF",
                            highlight="#38E1FF", animation="karaoke", max_words=5, uppercase=False,
                            outline=0.07),
    "Neon": CaptionStyle("Neon", font="Inter Black", size=0.066, color="#E9FFFE", highlight="#39FF14",
                         outline_color="#0B3D0B", animation="color", max_words=3, uppercase=True,
                         outline=0.05, shadow=0.06, shadow_color="#39FF14"),
    "Minimal": CaptionStyle("Minimal", font="Inter SemiBold", size=0.045, highlight="#FFFFFF",
                            animation="none", max_words=7, uppercase=False, outline=0.0, shadow=0.0,
                            margin_v=0.12, fade_ms=120),
}


def custom_presets_file():
    return paths.app_data_dir() / "caption_presets.json"


def load_custom() -> dict[str, CaptionStyle]:
    f = custom_presets_file()
    if not f.is_file():
        return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return {d["name"]: CaptionStyle.from_dict(d) for d in data}
    except Exception as exc:
        log.warning("Eigene Untertitel-Presets unlesbar: %s", exc)
        return {}


def save_custom(styles: dict[str, CaptionStyle]) -> None:
    custom = [s.to_dict() for name, s in styles.items() if name not in BUILTIN]
    custom_presets_file().write_text(json.dumps(custom, indent=2, ensure_ascii=False), encoding="utf-8")


def all_presets() -> dict[str, CaptionStyle]:
    out = dict(BUILTIN)
    out.update(load_custom())
    return out


def resolve(name: str, font: str = "", max_words: int = 0, position: str = "", emojis: bool | None = None,
            uppercase: str = "") -> CaptionStyle:
    """Preset holen und mit globalen Overrides aus den Einstellungen kombinieren."""
    style = all_presets().get(name) or BUILTIN["Hormozi"]
    changes: dict = {}
    if font:
        changes["font"] = font
    if max_words:
        changes["max_words"] = int(max_words)
    if position in ("bottom", "center", "top"):
        changes["position"] = position
    if emojis is not None:
        changes["emojis"] = bool(emojis)
    if uppercase in ("yes", "no"):
        changes["uppercase"] = uppercase == "yes"
    return replace(style, **changes) if changes else style
