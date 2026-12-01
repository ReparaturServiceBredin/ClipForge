"""Emoji-Vorschläge passend zu Schlüsselwörtern (Deutsch + Englisch)."""
from __future__ import annotations

import re

EMOJI_MAP: dict[str, str] = {
    # Geld / Business
    "geld": "💰", "money": "💰", "euro": "💶", "dollar": "💵", "reich": "🤑", "rich": "🤑",
    "sparen": "🐷", "save": "🐷", "investieren": "📈", "invest": "📈", "business": "💼",
    "firma": "🏢", "company": "🏢", "erfolg": "🏆", "success": "🏆", "gewinnen": "🏆", "win": "🏆",
    "konto": "🏦", "bank": "🏦", "mathematik": "🧮", "math": "🧮",
    # Emotionen
    "liebe": "❤️", "love": "❤️", "glücklich": "😊", "happy": "😊", "traurig": "😢", "sad": "😢",
    "unglücklich": "😞", "unhappy": "😞", "angst": "😱", "fear": "😱", "wütend": "😡", "angry": "😡",
    "lachen": "😂", "funny": "😂", "lustig": "😂", "überrasch": "😲", "surpris": "😲", "schock": "😱",
    "shock": "😱", "verrückt": "🤯", "crazy": "🤯", "unglaublich": "🤯", "incredible": "🤯",
    "lächerlich": "🤡", "ridiculous": "🤡",
    # Zeit / Alltag
    "morgen": "🌅", "morning": "🌅", "nacht": "🌙", "night": "🌙", "schlafen": "😴", "sleep": "😴",
    "zeit": "⏰", "time": "⏰", "minuten": "⏱️", "minutes": "⏱️", "jahr": "📅", "year": "📅",
    "wasser": "💧", "water": "💧", "essen": "🍽️", "food": "🍽️", "kaffee": "☕", "coffee": "☕",
    "lesen": "📖", "read": "📖", "buch": "📚", "book": "📚", "sport": "🏋️", "training": "💪",
    "gesund": "🥗", "healthy": "🥗",
    # Denken / Lernen
    "idee": "💡", "idea": "💡", "trick": "💡", "tipp": "💡", "tip": "💡", "geheimnis": "🤫",
    "secret": "🤫", "gehirn": "🧠", "brain": "🧠", "wahrheit": "✅", "truth": "✅",
    "fehler": "❌", "mistake": "❌", "falsch": "❌", "wrong": "❌", "richtig": "✅", "right": "✅",
    "frage": "❓", "question": "❓", "warum": "🤔", "why": "🤔", "ziel": "🎯", "goal": "🎯",
    "wichtig": "❗", "important": "❗", "motivation": "🔥", "motiviert": "🔥", "feuer": "🔥",
    "fire": "🔥", "gewohnheit": "🔁", "habit": "🔁", "scheitern": "💥", "fail": "💥",
    "social": "📱", "handy": "📱", "phone": "📱", "kommentar": "💬", "comment": "💬",
    "video": "🎬", "welt": "🌍", "world": "🌍", "stark": "💪", "strong": "💪",
    "schnell": "⚡", "fast": "⚡", "start": "🚀", "launch": "🚀", "wachsen": "🌱", "grow": "🌱",
}

_KEYS = sorted(EMOJI_MAP, key=len, reverse=True)


def emoji_for(word: str) -> str | None:
    w = re.sub(r"[^\wäöüß]", "", word.lower())
    if len(w) < 3:
        return None
    for k in _KEYS:
        if w.startswith(k) or (len(k) >= 5 and k in w):
            return EMOJI_MAP[k]
    return None
