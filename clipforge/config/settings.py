"""Benutzereinstellungen, persistiert als settings.json im AppData-Ordner."""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import paths

log = logging.getLogger(__name__)

ASPECTS = {"9:16": (1080, 1920), "1:1": (1080, 1080), "16:9": (1920, 1080)}
WHISPER_MODELS = ["auto", "tiny", "base", "small", "medium", "large-v3"]
LLM_PROVIDERS = ["ollama", "openai", "anthropic", "heuristic"]
ENCODERS = ["auto", "nvenc", "qsv", "amf", "x264"]
REFRAME_MODES = ["auto", "track", "blur", "split", "center"]
FACE_DETECTORS = ["mediapipe", "yolo", "opencv"]


@dataclass
class Settings:
    # Allgemein
    output_dir: str = ""
    ffmpeg_dir: str = ""
    first_run_done: bool = False
    # Transkription
    whisper_model: str = "auto"
    whisper_device: str = "auto"  # auto | cuda | cpu
    language: str = "auto"  # auto | de | en | ...
    # Highlight-Analyse
    llm_provider: str = "ollama"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    min_clip_sec: float = 15.0
    max_clip_sec: float = 90.0
    min_clips: int = 5
    max_clips: int = 15
    # Reframing
    aspect: str = "9:16"
    reframe_mode: str = "auto"
    face_detector: str = "mediapipe"
    active_speaker: bool = True
    allow_split: bool = True
    analysis_fps: float = 6.0
    smoothing: float = 0.5  # 0 = direkt, 1 = sehr träge
    # Untertitel
    captions_enabled: bool = True
    caption_preset: str = "Hormozi"
    caption_font: str = ""  # leer = Font aus Preset
    caption_max_words: int = 0  # 0 = aus Preset
    caption_position: str = ""  # leer = aus Preset; bottom | center | top
    caption_emojis: bool = False
    caption_uppercase: str = ""  # "" = Preset, "yes", "no"
    custom_fonts_dir: str = ""
    # Schnitt & Overlays
    jump_cuts: bool = True  # Sprechpausen herausschneiden
    max_pause: float = 0.4  # längere Pausen (s) werden geschnitten
    remove_fillers: bool = True  # "äh", "ähm", "uh", "um" entfernen
    punch_in: bool = True  # abwechselnder Zoom an den Schnitten
    hook_overlay: bool = True  # Clip-Titel als Textbox in den ersten Sekunden
    hook_seconds: float = 3.0
    credit_enabled: bool = True  # Quellenangabe im Video
    credit_default: str = ""  # Quellenangabe, wenn das Projekt keine eigene hat
    # Export
    fps: int = 30
    encoder: str = "auto"
    quality: int = 20  # CRF-ähnlich (niedriger = besser)
    audio_bitrate: str = "192k"
    write_txt: bool = True
    # Updates
    auto_update_check: bool = True
    skipped_version: str = ""
    # UI
    window_geometry: str = ""
    last_open_dir: str = ""
    recent_projects: list = field(default_factory=list)

    # ---- Abgeleitet ---------------------------------------------------------
    @property
    def output_size(self) -> tuple[int, int]:
        return ASPECTS.get(self.aspect, ASPECTS["9:16"])

    def resolved_output_dir(self) -> Path:
        p = Path(self.output_dir) if self.output_dir else paths.default_output_dir()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def validate(self) -> None:
        self.min_clip_sec = max(5.0, float(self.min_clip_sec))
        self.max_clip_sec = max(self.min_clip_sec + 5.0, float(self.max_clip_sec))
        self.min_clips = max(1, int(self.min_clips))
        self.max_clips = max(self.min_clips, int(self.max_clips))
        if self.aspect not in ASPECTS:
            self.aspect = "9:16"
        if self.fps not in (24, 25, 30, 50, 60):
            self.fps = 30
        if self.encoder not in ENCODERS:
            self.encoder = "auto"
        if self.llm_provider not in LLM_PROVIDERS:
            self.llm_provider = "ollama"
        if self.whisper_model not in WHISPER_MODELS:
            self.whisper_model = "auto"
        if self.reframe_mode not in REFRAME_MODES:
            self.reframe_mode = "auto"
        if self.face_detector not in FACE_DETECTORS:
            self.face_detector = "mediapipe"
        self.quality = min(35, max(14, int(self.quality)))
        self.analysis_fps = min(15.0, max(2.0, float(self.analysis_fps)))
        self.smoothing = min(1.0, max(0.0, float(self.smoothing)))
        self.max_pause = min(2.0, max(0.15, float(self.max_pause)))
        self.hook_seconds = min(10.0, max(1.0, float(self.hook_seconds)))

    # ---- Persistenz ---------------------------------------------------------
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in (data or {}).items() if k in known})
        s.validate()
        return s


_lock = threading.Lock()
_current: Settings | None = None


def load_settings(path: Path | None = None) -> Settings:
    global _current
    path = path or paths.settings_file()
    with _lock:
        if path.is_file():
            try:
                _current = Settings.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except Exception as exc:  # beschädigte Datei -> Backup + Defaults
                log.warning("settings.json unlesbar (%s) - verwende Standardwerte", exc)
                try:
                    path.replace(path.with_suffix(".broken.json"))
                except OSError:
                    pass
                _current = Settings()
        else:
            _current = Settings()
        return _current


def save_settings(settings: Settings, path: Path | None = None) -> None:
    global _current
    path = path or paths.settings_file()
    settings.validate()
    with _lock:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(settings.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        _current = settings


def get_settings() -> Settings:
    return _current if _current is not None else load_settings()
