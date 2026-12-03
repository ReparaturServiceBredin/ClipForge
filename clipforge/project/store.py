"""Projekte (JSON) und Cache (Audio, Transkript, Analyse, Reframe-Pläne, Thumbnails)."""
from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..config import paths
from ..core.types import Clip, MediaInfo, Transcript

log = logging.getLogger(__name__)
PROJECT_VERSION = 1


def stable_hash(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception as exc:
        log.warning("Cache-Datei unlesbar (%s): %s", path.name, exc)
        return None


class Cache:
    """Cache pro Quelldatei (identifiziert über Fingerprint)."""

    def __init__(self, fingerprint: str):
        self.dir = paths.cache_dir() / fingerprint
        self.dir.mkdir(parents=True, exist_ok=True)

    @property
    def audio(self) -> Path:
        return self.dir / "audio16k.wav"

    def transcript_path(self, model: str, language: str) -> Path:
        return self.dir / f"transcript_{model.replace('/', '_')}_{language}.json"

    def load_transcript(self, model: str, language: str) -> Transcript | None:
        d = _read(self.transcript_path(model, language))
        return Transcript.from_dict(d) if d else None

    def any_transcript(self) -> Transcript | None:
        files = sorted(self.dir.glob("transcript_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for f in files:
            d = _read(f)
            if d:
                return Transcript.from_dict(d)
        return None

    def save_transcript(self, t: Transcript, model: str, language: str) -> None:
        _atomic_write(self.transcript_path(model, language), t.to_dict())

    def analysis_path(self, key: str) -> Path:
        return self.dir / f"analysis_{key}.json"

    def load_analysis(self, key: str) -> list[Clip] | None:
        d = _read(self.analysis_path(key))
        return [Clip.from_dict(c) for c in d["clips"]] if d else None

    def save_analysis(self, key: str, clips: list[Clip]) -> None:
        _atomic_write(self.analysis_path(key), {"clips": [c.to_dict() for c in clips]})

    def plan_path(self, key: str) -> Path:
        return self.dir / "reframe" / f"{key}.json"

    def thumb_path(self, clip_id: str) -> Path:
        return self.dir / "thumbs" / f"{clip_id}.jpg"


@dataclass
class Project:
    name: str
    source_path: str
    fingerprint: str
    media: MediaInfo | None = None
    source_url: str = ""
    source_credit: str = ""  # z. B. "YouTube · Kanalname"
    language: str = ""
    transcript_model: str = ""
    clips: list[Clip] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    state: str = "new"  # new | transcribed | analyzed

    @property
    def dir(self) -> Path:
        return paths.projects_dir() / self.id

    @property
    def file(self) -> Path:
        return self.dir / "project.json"

    @property
    def cache(self) -> Cache:
        return Cache(self.fingerprint)

    def to_dict(self) -> dict:
        return {
            "version": PROJECT_VERSION, "id": self.id, "name": self.name, "source_path": self.source_path,
            "source_url": self.source_url, "source_credit": self.source_credit, "fingerprint": self.fingerprint,
            "media": self.media.to_dict() if self.media else None, "language": self.language,
            "transcript_model": self.transcript_model, "clips": [c.to_dict() for c in self.clips],
            "created": self.created, "updated": self.updated, "state": self.state,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        return cls(
            id=d["id"], name=d.get("name", ""), source_path=d["source_path"], fingerprint=d["fingerprint"],
            media=MediaInfo.from_dict(d["media"]) if d.get("media") else None,
            source_url=d.get("source_url", ""), source_credit=d.get("source_credit", ""), language=d.get("language", ""),
            transcript_model=d.get("transcript_model", ""),
            clips=[Clip.from_dict(c) for c in d.get("clips", [])], created=d.get("created", time.time()),
            updated=d.get("updated", time.time()), state=d.get("state", "new"),
        )

    def save(self) -> Path:
        self.updated = time.time()
        _atomic_write(self.file, self.to_dict())
        return self.file

    def load_transcript(self) -> Transcript | None:
        if self.transcript_model:
            t = self.cache.load_transcript(self.transcript_model, self.language or "auto")
            if t:
                return t
        return self.cache.any_transcript()

    def clip(self, clip_id: str) -> Clip | None:
        return next((c for c in self.clips if c.id == clip_id), None)


def load_project(path: str | Path) -> Project:
    p = Path(path)
    if p.is_dir():
        p = p / "project.json"
    d = _read(p)
    if not d:
        raise FileNotFoundError(f"Projekt nicht lesbar: {p}")
    return Project.from_dict(d)


def list_projects() -> list[Project]:
    out = []
    for f in paths.projects_dir().glob("*/project.json"):
        try:
            out.append(load_project(f))
        except Exception as exc:
            log.debug("Projekt %s übersprungen: %s", f, exc)
    return sorted(out, key=lambda p: -p.updated)


def find_project_by_fingerprint(fp: str) -> Project | None:
    for p in list_projects():
        if p.fingerprint == fp:
            return p
    return None
