"""Lokale Transkription mit faster-whisper (Wort-Zeitstempel, Spracherkennung, CUDA/CPU)."""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

from ..core.jobs import CancelToken, Cancelled, ProgressFn, UserError
from ..core.types import Segment, Transcript, Word
from . import hardware, models

log = logging.getLogger(__name__)

_cache_lock = threading.Lock()
_model_cache: dict[tuple, object] = {}

_PUNCT_ONLY = re.compile(r"^[\W_]+$", re.UNICODE)


def _load(model_name: str, device: str, compute: str, progress: ProgressFn | None,
          cancel: CancelToken | None):
    from faster_whisper import WhisperModel

    key = (model_name, device, compute)
    with _cache_lock:
        if key in _model_cache:
            return _model_cache[key]
    path = models.ensure_model(model_name, progress, cancel)
    if progress:
        progress(-1, f"Lade Whisper-Modell '{model_name}' ({device}/{compute}) ...")
    import os

    threads = max(1, (os.cpu_count() or 4) - 1) if device == "cpu" else 0
    m = WhisperModel(str(path), device=device, compute_type=compute, cpu_threads=threads)
    with _cache_lock:
        _model_cache.clear()  # nur ein Modell im Speicher halten
        _model_cache[key] = m
    return m


def _clean_words(raw_words) -> list[Word]:
    out: list[Word] = []
    for w in raw_words:
        text = (w.word or "").strip()
        if not text:
            continue
        if _PUNCT_ONLY.match(text) and out:
            out[-1].text += text  # Satzzeichen an das vorige Wort hängen
            out[-1].end = max(out[-1].end, float(w.end))
            continue
        start, end = float(w.start), float(w.end)
        if out and start < out[-1].end:
            start = out[-1].end
        end = max(end, start + 0.05)
        out.append(Word(text, start, end, float(getattr(w, "probability", 1.0))))
    return out


def transcribe(audio_path: str | Path, duration: float, model_setting: str = "auto",
               device_setting: str = "auto", language: str = "auto",
               progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> Transcript:
    model_name, device, compute = hardware.choose_model(model_setting, device_setting)
    try:
        return _run(audio_path, duration, model_name, device, compute, language, progress, cancel)
    except Cancelled:
        raise
    except UserError:
        raise
    except Exception as exc:
        if device == "cuda":
            log.warning("CUDA-Transkription fehlgeschlagen (%s) - wechsle auf CPU (int8).", exc)
            if progress:
                progress(-1, "GPU nicht nutzbar - wechsle auf CPU ...")
            cpu_model = model_name if model_setting != "auto" else hardware.choose_model("auto", "cpu")[0]
            return _run(audio_path, duration, cpu_model, "cpu", "int8", language, progress, cancel)
        log.exception("Transkription fehlgeschlagen")
        raise UserError("Die Transkription ist fehlgeschlagen.", str(exc)) from exc


def _run(audio_path, duration, model_name, device, compute, language, progress, cancel) -> Transcript:
    model = _load(model_name, device, compute, progress, cancel)
    if cancel:
        cancel.check()
    lang = None if language in ("", "auto") else language
    log.info("Transkribiere mit %s auf %s (%s), Sprache=%s", model_name, device, compute, lang or "auto")
    if progress:
        progress(0.0, "Erkenne Sprache ...")
    segments_iter, info = model.transcribe(
        str(audio_path),
        language=lang,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        beam_size=5,
        condition_on_previous_text=False,  # verhindert Halluzinations-Schleifen
    )
    detected = info.language
    log.info("Erkannte Sprache: %s (p=%.2f)", detected, info.language_probability)
    segs: list[Segment] = []
    total = duration or info.duration or 1.0
    for s in segments_iter:
        if cancel and cancel.cancelled:
            raise Cancelled("Transkription abgebrochen")
        words = _clean_words(s.words or [])
        if not words:
            continue
        segs.append(Segment(words[0].start, words[-1].end, " ".join(w.text for w in words), words))
        if progress:
            progress(min(0.999, s.end / total), f"{s.end / 60:.1f} / {total / 60:.1f} min")
    if progress:
        progress(1.0, f"Fertig ({len(segs)} Segmente, Sprache: {detected})")
    return Transcript(language=detected, duration=total, segments=segs, model=f"{model_name}/{device}")
