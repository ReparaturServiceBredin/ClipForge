"""Heuristische Highlight-Erkennung ohne LLM (Fallback und Auffüllen)."""
from __future__ import annotations

import re

from ..core.types import Clip
from .hashtags import suggest_hashtags
from .sentences import Sentence, SentenceIndex

HOOK_WORDS = {
    "de": ["warum", "wie", "geheimnis", "niemand", "nie", "immer", "wichtigste", "fehler", "wahrheit",
           "ehrlich", "überrasch", "trick", "stell dir vor", "die meisten", "größte", "schlimmste",
           "beste", "sofort", "verändert", "achtung", "stopp", "hör auf", "kein mensch"],
    "en": ["why", "how", "secret", "nobody", "never", "always", "most important", "mistake", "truth",
           "honest", "surpris", "trick", "imagine", "most people", "biggest", "worst", "best",
           "instantly", "changed", "stop", "here is", "here's", "the one thing"],
}
EMOTION_WORDS = {
    "de": ["unglaublich", "verrückt", "krass", "liebe", "hasse", "angst", "glücklich", "unglücklich",
           "wahnsinn", "schock", "lächerlich", "brutal", "genial", "fail", "scheitern", "geld", "erfolg"],
    "en": ["incredible", "crazy", "insane", "love", "hate", "fear", "happy", "unhappy", "shock",
           "ridiculous", "brutal", "genius", "fail", "money", "success", "amazing"],
}
WEAK_STARTS = {
    "de": ("und", "aber", "also", "oder", "denn", "dann", "äh", "ähm", "genau", "ja"),
    "en": ("and", "but", "so", "or", "then", "uh", "um", "yeah", "because"),
}


def _lang(code: str) -> str:
    return "de" if code.startswith("de") else "en"


def _count(text: str, words: list[str]) -> int:
    t = text.lower()
    return sum(t.count(w) for w in words)


def score_window(sents: list[Sentence], lang: str) -> tuple[float, list[str]]:
    lang = _lang(lang)
    first = sents[0].text
    full = " ".join(s.text for s in sents)
    dur = max(1.0, sents[-1].end - sents[0].start)
    n_words = len(full.split())
    reasons: list[str] = []
    score = 35.0
    if first.rstrip().endswith("?"):
        score += 14
        reasons.append("startet mit einer Frage")
    hooks = _count(first, HOOK_WORDS[lang])
    if hooks:
        score += min(18, 9 * hooks)
        reasons.append("starker Hook am Anfang")
    if re.search(r"\d", first):
        score += 6
        reasons.append("konkrete Zahl im Hook")
    emo = _count(full, EMOTION_WORDS[lang])
    if emo:
        score += min(15, 4 * emo)
        reasons.append("emotionale Begriffe")
    excl = full.count("!")
    score += min(8, 3 * excl)
    q = full.count("?")
    score += min(6, 2 * q)
    rate = n_words / dur
    if 2.2 <= rate <= 4.2:
        score += 6
        reasons.append("hohes Sprechtempo")
    elif rate < 1.5:
        score -= 10
    if first.lower().split(" ")[0].strip(",.") in WEAK_STARTS[lang]:
        score -= 12
    if not sents[-1].text.rstrip().endswith((".", "!", "?")):
        score -= 6
    return max(0.0, min(100.0, score)), reasons


def _title(text: str, max_words: int = 8) -> str:
    words = re.sub(r"\s+", " ", text).strip().split(" ")
    t = " ".join(words[:max_words]).rstrip(",;:")
    return t + ("…" if len(words) > max_words else "")


def heuristic_clips(index: SentenceIndex, language: str, min_len: float, max_len: float,
                    count: int, exclude: list[tuple[float, float]] | None = None) -> list[Clip]:
    sents = index.sentences
    if not sents:
        return []
    target = min(max_len, max(min_len, (min_len + max_len) / 2 * 0.7))
    cands: list[tuple[float, int, int, list[str]]] = []
    for i in range(len(sents)):
        j = i
        while j + 1 < len(sents) and sents[j].end - sents[i].start < target:
            j += 1
        length = sents[j].end - sents[i].start
        if length < min_len * 0.8 or length > max_len * 1.1:
            continue
        sc, reasons = score_window(sents[i:j + 1], language)
        cands.append((sc, i, j, reasons))
    cands.sort(key=lambda c: -c[0])
    taken: list[tuple[float, float]] = list(exclude or [])
    out: list[Clip] = []
    for sc, i, j, reasons in cands:
        s, e = sents[i].start, sents[j].end
        if any(min(e, b) - max(s, a) > 0.15 * (e - s) for a, b in taken):
            continue
        s, e = index.padded(s, e)
        text = " ".join(x.text for x in sents[i:j + 1])
        out.append(Clip(start=s, end=e, title=_title(sents[i].text), score=int(round(sc)),
                        reason=("Heuristik: " + ", ".join(reasons)) if reasons else "Heuristik: in sich geschlossener Abschnitt",
                        hook=sents[i].text, hashtags=suggest_hashtags(text, language), source="heuristic"))
        taken.append((s, e))
        if len(out) >= count:
            break
    return out
