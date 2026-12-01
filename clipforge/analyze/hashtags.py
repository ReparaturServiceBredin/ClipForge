"""Hashtag- und Titelvorschläge aus Text (ohne LLM)."""
from __future__ import annotations

import re
from collections import Counter

STOP_DE = set("""aber alle allem allen aller alles also auch auf aus bei bin bis bist da dabei damit
dann das dass dein deine dem den denn der des dich die dies diese dieser dieses dir doch dort du durch
ein eine einem einen einer eines einfach er es etwas euch euer für gar geht gibt hab habe haben hat
hatte hier ich ihr ihre im in ist ja jede jeden jeder jetzt kann kein keine man mehr mein meine mich
mir mit muss nach nicht nichts noch nur ob oder ohne schon sehr sein seine sich sie sind so soll
über um und uns unser unter viel vom von vor war waren was weil weißt welche wenn wer werden wie
wird wir wirklich wo zu zum zur zwei drei eigentlich genau immer heute ganz danke""".split())
STOP_EN = set("""about after again all also and any are because been before being but can could
did does doing down each few for from further had has have having her here hers him his how into
its just like more most not now off once only other our out over own same she should some such than
that the their them then there these they this those through too under until very was were what
when where which while who whom why will with would you your yours really thing things going get
gets know just one something probably exactly""".split())

BASE_TAGS = {"de": ["#shorts", "#viral", "#fürdich"], "en": ["#shorts", "#viral", "#fyp"]}


def keywords(text: str, language: str, n: int = 5) -> list[str]:
    lang = "de" if language.startswith("de") else "en"
    stop = STOP_DE if lang == "de" else STOP_EN
    tokens = re.findall(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß\-]{3,}", text)
    counts: Counter[str] = Counter()
    display: dict[str, str] = {}
    for t in tokens:
        low = t.lower()
        if low in stop:
            continue
        weight = 1.0 + (0.6 if lang == "de" and t[0].isupper() else 0) + min(len(t), 12) / 12
        counts[low] += weight
        display.setdefault(low, t)
    return [display[k] for k, _ in counts.most_common(n)]


def to_hashtag(word: str) -> str:
    w = re.sub(r"[^\wÄÖÜäöüß]", "", word.replace(" ", ""))
    return "#" + w[:1].upper() + w[1:] if w else ""


def suggest_hashtags(text: str, language: str, n: int = 5) -> list[str]:
    lang = "de" if language.startswith("de") else "en"
    tags = [to_hashtag(k) for k in keywords(text, language, n)]
    out: list[str] = []
    for t in tags + BASE_TAGS[lang]:
        if t and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out[: n + 3]


def normalize_hashtags(tags, text: str, language: str) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        t = str(t).strip()
        if not t:
            continue
        t = to_hashtag(t.lstrip("#"))
        if t and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    if len(out) < 3:
        for t in suggest_hashtags(text, language):
            if t.lower() not in {x.lower() for x in out}:
                out.append(t)
    return out[:10]
