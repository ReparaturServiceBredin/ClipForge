"""Datenmodelle: Transkript (Wort-Ebene), Clips, Medieninfos."""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Optional


@dataclass
class Word:
    text: str
    start: float
    end: float
    prob: float = 1.0

    def to_list(self) -> list:
        return [self.text, round(self.start, 3), round(self.end, 3), round(self.prob, 3)]

    @classmethod
    def from_any(cls, d) -> "Word":
        if isinstance(d, (list, tuple)):
            return cls(str(d[0]), float(d[1]), float(d[2]), float(d[3]) if len(d) > 3 else 1.0)
        return cls(str(d["text"]), float(d["start"]), float(d["end"]), float(d.get("prob", 1.0)))


@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
            "words": [w.to_list() for w in self.words],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Segment":
        return cls(float(d["start"]), float(d["end"]), d.get("text", ""),
                   [Word.from_any(w) for w in d.get("words", [])])


@dataclass
class Transcript:
    language: str
    duration: float
    segments: list[Segment] = field(default_factory=list)
    model: str = ""

    @property
    def words(self) -> list[Word]:
        return [w for s in self.segments for w in s.words]

    def words_between(self, start: float, end: float) -> list[Word]:
        """Alle Wörter, deren Mitte im Intervall liegt."""
        return [w for w in self.words if start <= (w.start + w.end) / 2 <= end]

    def text_between(self, start: float, end: float) -> str:
        return " ".join(w.text.strip() for w in self.words_between(start, end)).strip()

    def to_dict(self) -> dict:
        return {
            "language": self.language,
            "duration": round(self.duration, 3),
            "model": self.model,
            "segments": [s.to_dict() for s in self.segments],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Transcript":
        return cls(d.get("language", ""), float(d.get("duration", 0)),
                   [Segment.from_dict(s) for s in d.get("segments", [])], d.get("model", ""))


@dataclass
class MediaInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    audio_channels: int = 0
    rotation: int = 0
    video_codec: str = ""

    @property
    def display_size(self) -> tuple[int, int]:
        if self.rotation in (90, 270, -90):
            return self.height, self.width
        return self.width, self.height

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "MediaInfo":
        return cls(**d)


@dataclass
class Clip:
    start: float
    end: float
    title: str = ""
    reason: str = ""
    score: int = 50
    hook: str = ""
    hashtags: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    # Vom Nutzer korrigierte Untertitel-Wörter (absolute Zeiten). None = Transkript verwenden.
    edited_words: Optional[list[Word]] = None
    # Pro Clip überschreibbar: Reframe-Modus und Untertitel-Preset (leer = global)
    reframe_mode: str = ""
    caption_preset: str = ""
    source: str = "llm"  # llm | heuristic | manual
    exported_path: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def caption_words(self, transcript: Transcript) -> list[Word]:
        base = transcript.words_between(self.start, self.end)
        if self.edited_words is None:
            return base
        if not self.edited_words:
            return []
        a, b = self.edited_words[0].start, self.edited_words[-1].end
        before = [w for w in base if w.end <= a + 1e-3]
        after = [w for w in base if w.start >= b - 1e-3]
        inside = [w for w in self.edited_words if w.end > self.start and w.start < self.end]
        return before + inside + after

    def to_dict(self) -> dict:
        d = asdict(self)
        d["edited_words"] = None if self.edited_words is None else [w.to_list() for w in self.edited_words]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Clip":
        d = dict(d)
        ew = d.pop("edited_words", None)
        known = set(cls.__dataclass_fields__)
        c = cls(**{k: v for k, v in d.items() if k in known})
        c.edited_words = None if ew is None else [Word.from_any(w) for w in ew]
        return c
