"""Whisper-Modelle (CTranslate2-Format) beim ersten Start herunterladen - mit Fortschritt."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import requests

from ..config import paths
from ..core.download import USER_AGENT, download_file
from ..core.jobs import CancelToken, ProgressFn, UserError

log = logging.getLogger(__name__)

REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
}
APPROX_SIZE_MB = {"tiny": 75, "base": 145, "small": 485, "medium": 1530, "large-v3": 3100}
REQUIRED = ("config.json", "model.bin", "tokenizer.json")
OPTIONAL_PREFIXES = ("vocabulary", "preprocessor_config.json")
HF = "https://huggingface.co"


def model_dir(name: str) -> Path:
    return paths.models_dir() / "whisper" / name


def is_downloaded(name: str) -> bool:
    d = model_dir(name)
    return all((d / f).is_file() for f in REQUIRED)


def _file_list(repo: str) -> list[tuple[str, int]]:
    r = requests.get(f"{HF}/api/models/{repo}/tree/main", timeout=30, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    files = []
    for item in r.json():
        if item.get("type") != "file":
            continue
        p = item["path"]
        if p in REQUIRED or p.startswith(OPTIONAL_PREFIXES):
            size = int((item.get("lfs") or {}).get("size") or item.get("size") or 0)
            files.append((p, size))
    return files


def ensure_model(name: str, progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> Path:
    """Stellt sicher, dass das Modell lokal liegt, und gibt den Ordner zurück."""
    if name not in REPOS:
        # Eigener Pfad zu einem CT2-Modell
        p = Path(name)
        if p.is_dir():
            return p
        raise UserError(f"Unbekanntes Whisper-Modell: {name}")
    target = model_dir(name)
    if is_downloaded(name):
        return target
    repo = REPOS[name]
    log.info("Lade Whisper-Modell '%s' (~%d MB) herunter ...", name, APPROX_SIZE_MB[name])
    try:
        files = _file_list(repo)
    except requests.RequestException as exc:
        raise UserError(f"Whisper-Modell '{name}' konnte nicht geladen werden.",
                        f"Keine Verbindung zu huggingface.co ({exc}).\n"
                        "Das Modell wird nur einmal beim ersten Start heruntergeladen.") from exc
    total = sum(s for _, s in files)
    done = 0
    for fname, size in files:
        dst = target / fname
        if dst.is_file() and (not size or dst.stat().st_size == size):
            done += size
            continue
        download_file(f"{HF}/{repo}/resolve/main/{fname}", dst, progress, cancel, expected_size=size,
                      label=f"Whisper {name}", done_offset=done, grand_total=total)
        done += size
    (target / "clipforge.json").write_text(json.dumps({"repo": repo}), encoding="utf-8")
    if not is_downloaded(name):
        raise UserError(f"Whisper-Modell '{name}' ist unvollständig.")
    return target
