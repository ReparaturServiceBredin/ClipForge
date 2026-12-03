"""Highlight-Erkennung: Transkript in Abschnitten an ein LLM, strikte JSON-Validierung mit Retry,
Snapping auf Satzgrenzen, Deduplizierung, Ranking."""
from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass

from ..core.jobs import CancelToken, ProgressFn
from ..core.types import Clip, Transcript
from .hashtags import normalize_hashtags
from .heuristic import heuristic_clips
from .llm import LLMClient, LLMError
from .sentences import SentenceIndex

log = logging.getLogger(__name__)

CHUNK_SEC = 600.0
OVERLAP_SEC = 90.0
MAX_ATTEMPTS = 3

SYSTEM_PROMPT = """You are an expert short-form video editor (TikTok, YouTube Shorts, Reels).
You receive a transcript with timestamps in seconds. Find the moments with the highest viral potential.

A good clip:
- starts with a strong HOOK in the first sentence (question, bold claim, surprising statement, number)
- is SELF-CONTAINED: understandable without the rest of the video, one clear message
- contains emotion, surprise, humor, a strong opinion or a concrete actionable tip
- starts at the beginning of a sentence and ends at the end of a sentence
- never starts with filler or a connector word ("and", "but", "so", "und", "aber", "also")

Respond with STRICT JSON only, no markdown, no comments, exactly this schema:
{"clips": [{"start": <number, seconds>, "end": <number, seconds>, "title": "<catchy on-screen hook title, max 50 chars>",
"hook": "<first sentence of the clip>", "reason": "<one short sentence why this goes viral>",
"viral_score": <integer 0-100>, "hashtags": ["#tag1", "#tag2", "#tag3"]}]}

Use the start time of the first sentence and the end time of the last sentence of each clip.
Write title, hook, reason and hashtags in the SAME LANGUAGE as the transcript."""


LANG_NAMES = {"de": "German (Deutsch)", "en": "English", "fr": "French", "es": "Spanish", "it": "Italian",
              "nl": "Dutch", "pt": "Portuguese", "pl": "Polish", "tr": "Turkish"}


LANG_EXAMPLES = {
    "de": '{"title": "<packender deutscher Titel>", "hook": "<erster Satz des Clips>", '
          '"reason": "<eigener kurzer deutscher Satz: warum genau DIESER Moment viral geht>", '
          '"hashtags": ["#<deutsches Thema>", "..."]}',
    "en": '{"title": "<catchy English title>", "hook": "<first sentence of the clip>", '
          '"reason": "<your own short sentence: why THIS moment goes viral>", "hashtags": ["#<topic>", "..."]}',
}


def build_user_prompt(lines: list[str], n: int, min_len: float, max_len: float, language: str) -> str:
    lang = LANG_NAMES.get(language, language)
    example = LANG_EXAMPLES.get(language, "")
    return (
        f"Transcript language: {lang}. Write title, hook, reason and hashtags in {lang} - "
        f"ALL text fields, including \"reason\", must be in {lang}.\n"
        + (f"Text fields per clip (write individual content for each clip): {example}\n" if example else "")
        + f"Find {n} clips. Each clip must be between {min_len:.0f} and {max_len:.0f} seconds long. "
        "Clips must not overlap.\n\nTRANSCRIPT (format: [start-end] sentence):\n" + "\n".join(lines)
    )


@dataclass
class RawClip:
    start: float
    end: float
    title: str
    hook: str
    reason: str
    score: int
    hashtags: list[str]


def _parse_time(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().strip("[]s")
    if ":" in s:
        parts = [float(p) for p in s.split(":")]
        sec = 0.0
        for p in parts:
            sec = sec * 60 + p
        return sec
    return float(s.split("-")[0])


def extract_json(text: str):
    """Robust: entfernt Markdown-Fences und sucht das erste vollständige JSON-Objekt/Array."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        while start != -1:
            depth = 0
            in_str = esc = False
            for i in range(start, len(text)):
                c = text[i]
                if in_str:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_str = False
                    continue
                if c == '"':
                    in_str = True
                elif c == opener:
                    depth += 1
                elif c == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start:i + 1])
                        except json.JSONDecodeError:
                            break
            start = text.find(opener, start + 1)
    raise ValueError("Keine gültige JSON-Struktur gefunden")


def validate(data, lo: float, hi: float) -> tuple[list[RawClip], list[str]]:
    """Prüft das Schema. Gibt gültige Clips und eine Liste von Fehlern zurück."""
    errors: list[str] = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("clips") or data.get("highlights") or data.get("moments")
        if items is None and {"start", "end"} <= set(data):
            items = [data]
    else:
        items = None
    if not isinstance(items, list):
        return [], ['Top-level object must be {"clips": [...]}']
    out: list[RawClip] = []
    for k, it in enumerate(items):
        if not isinstance(it, dict):
            errors.append(f"clips[{k}] is not an object")
            continue
        try:
            s = _parse_time(it.get("start", it.get("start_time")))
            e = _parse_time(it.get("end", it.get("end_time")))
        except (TypeError, ValueError):
            errors.append(f"clips[{k}]: start/end must be numbers in seconds")
            continue
        if not (math.isfinite(s) and math.isfinite(e)) or e <= s:
            errors.append(f"clips[{k}]: end must be greater than start")
            continue
        if e < lo - 5 or s > hi + 5:
            errors.append(f"clips[{k}]: times {s:.1f}-{e:.1f} are outside the transcript range {lo:.0f}-{hi:.0f}")
            continue
        try:
            score = int(round(float(it.get("viral_score", it.get("score", 50)))))
        except (TypeError, ValueError):
            score = 50
        tags = it.get("hashtags") or []
        if isinstance(tags, str):
            tags = re.findall(r"#?[\wÄÖÜäöüß]+", tags)
        out.append(RawClip(
            start=max(lo, s), end=min(hi, e),
            title=str(it.get("title", "")).strip()[:100],
            hook=str(it.get("hook", "")).strip(),
            reason=str(it.get("reason", "")).strip()[:300],
            score=max(0, min(100, score)),
            hashtags=[str(t) for t in tags if str(t).strip()][:10],
        ))
    if not out and not errors:
        errors.append("clips array is empty")
    return out, errors


def ask_llm(client: LLMClient, lines: list[str], n: int, min_len: float, max_len: float, language: str,
            lo: float, hi: float, cancel: CancelToken | None) -> list[RawClip]:
    user = build_user_prompt(lines, n, min_len, max_len, language)
    last_err = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if cancel:
            cancel.check()
        prompt = user
        if last_err:
            prompt += ("\n\nYour previous answer was INVALID: " + last_err +
                       "\nAnswer again with STRICT JSON matching the schema exactly.")
        try:
            raw = client.chat(SYSTEM_PROMPT, prompt, cancel)
        except LLMError as exc:
            log.warning("LLM-Aufruf fehlgeschlagen (Versuch %d): %s", attempt, exc)
            last_err = str(exc)
            if "nicht erreichbar" in str(exc) or "ungültig" in str(exc) or "nicht installiert" in str(exc):
                raise
            continue
        log.debug("LLM-Antwort (Versuch %d): %s", attempt, raw[:2000])
        try:
            data = extract_json(raw)
        except ValueError as exc:
            last_err = f"could not parse JSON ({exc})"
            log.warning("Ungültiges JSON vom LLM (Versuch %d) - neuer Versuch", attempt)
            continue
        clips, errors = validate(data, lo, hi)
        if clips:
            if errors:
                log.info("LLM-Antwort teilweise ungültig, %d Clips übernommen: %s", len(clips), "; ".join(errors[:3]))
            return clips
        last_err = "; ".join(errors[:5])
        log.warning("LLM-Antwort ungültig (Versuch %d): %s", attempt, last_err)
    log.error("LLM lieferte nach %d Versuchen kein gültiges JSON", MAX_ATTEMPTS)
    return []


def _overlap(a: Clip, b: Clip) -> float:
    inter = min(a.end, b.end) - max(a.start, b.start)
    if inter <= 0:
        return 0.0
    return inter / min(a.duration, b.duration)


def dedupe(clips: list[Clip], threshold: float = 0.3) -> list[Clip]:
    out: list[Clip] = []
    for c in sorted(clips, key=lambda c: -c.score):
        if all(_overlap(c, o) < threshold for o in out):
            out.append(c)
    return out


def _fix_repeated_titles(clips: list[Clip], transcript: Transcript) -> list[Clip]:
    """Kleine Modelle wiederholen oft denselben Titel/Score - dann aus dem Hook ableiten."""
    seen: dict[str, int] = {}
    for c in sorted(clips, key=lambda c: -c.score):
        key = c.title.strip().lower()
        if key in seen:
            first = SentenceIndex(Transcript(transcript.language, transcript.duration,
                                             [s for s in transcript.segments if s.end > c.start and s.start < c.end]))
            hook = first.sentences[0].text if first.sentences else c.title
            words = hook.split()
            c.title = " ".join(words[:8]) + ("…" if len(words) > 8 else "")
            c.hook = hook
            c.score = max(0, c.score - 5 * seen[key])
            seen[key] += 1
        else:
            seen[key] = 1
    return clips


def find_highlights(transcript: Transcript, client: LLMClient | None, min_len: float = 15,
                    max_len: float = 90, min_clips: int = 5, max_clips: int = 15,
                    progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> list[Clip]:
    index = SentenceIndex(transcript)
    lang = transcript.language or "en"
    if not index.sentences:
        log.warning("Transkript ist leer - keine Highlights möglich.")
        return []
    total = index.sentences[-1].end
    # Realistische Anzahl: kurze Videos geben nicht 15 Clips her
    possible = max(1, int(total / max(min_len, 1) * 0.6))
    want_max = max(1, min(max_clips, possible))
    want_min = min(min_clips, want_max)
    clips: list[Clip] = []

    if client is not None:
        chunks: list[tuple[float, float]] = []
        t = 0.0
        while t < total:
            chunks.append((t, min(total, t + CHUNK_SEC)))
            if t + CHUNK_SEC >= total:
                break
            t += CHUNK_SEC - OVERLAP_SEC
        for k, (a, b) in enumerate(chunks):
            if cancel:
                cancel.check()
            if progress:
                progress(k / len(chunks), f"KI analysiert Abschnitt {k + 1}/{len(chunks)} ({client.describe()})")
            lines = index.numbered_lines(a, b)
            if not lines:
                continue
            n = max(2, math.ceil(want_max * (b - a) / total) + 1)
            raw = ask_llm(client, lines, n, min_len, max_len, lang, a, b, cancel)
            for r in raw:
                snapped = index.snap(r.start, r.end, min_len, max_len)
                if not snapped:
                    log.debug("Clip verworfen (nicht snappbar): %.1f-%.1f", r.start, r.end)
                    continue
                s, e = snapped
                text = transcript.text_between(s, e)
                clips.append(Clip(start=s, end=e, title=r.title or text[:60], reason=r.reason,
                                  score=r.score, hook=r.hook,
                                  hashtags=normalize_hashtags(r.hashtags, text + " " + r.title, lang),
                                  source="llm"))
        clips = _fix_repeated_titles(dedupe(clips), transcript)
        log.info("LLM lieferte %d gültige Clips", len(clips))

    if len(clips) < want_min:
        missing = (want_max if client is None else want_min) - len(clips)
        extra = heuristic_clips(index, lang, min_len, max_len, missing,
                                exclude=[(c.start, c.end) for c in clips])
        if client is not None and extra:
            log.info("Ergänze %d heuristische Clips", len(extra))
        clips += extra
    clips = dedupe(clips)[:want_max]
    clips.sort(key=lambda c: -c.score)
    if progress:
        progress(1.0, f"{len(clips)} Clips gefunden")
    return clips
