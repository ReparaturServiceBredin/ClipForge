"""Satzsegmentierung auf Wort-Ebene und Snapping von Clip-Grenzen auf Satzgrenzen."""
from __future__ import annotations

import bisect
from dataclasses import dataclass

from ..core.types import Transcript, Word

SENTENCE_END = (".", "!", "?", "…", "。", "！", "？")
PAUSE_BREAK = 0.9  # Sekunden Stille gelten als Satzgrenze
MAX_SENTENCE_SEC = 20.0


@dataclass
class Sentence:
    start: float
    end: float
    text: str
    i0: int  # Index erstes Wort
    i1: int  # Index letztes Wort (inklusive)


def split_sentences(words: list[Word]) -> list[Sentence]:
    out: list[Sentence] = []
    if not words:
        return out
    begin = 0
    for i, w in enumerate(words):
        last = i == len(words) - 1
        gap = (words[i + 1].start - w.end) if not last else 0
        ends = w.text.rstrip("\"'»«“”)").endswith(SENTENCE_END)
        too_long = w.end - words[begin].start > MAX_SENTENCE_SEC and w.text.endswith((",", ";", ":"))
        if last or ends or gap >= PAUSE_BREAK or too_long:
            seg = words[begin:i + 1]
            out.append(Sentence(seg[0].start, seg[-1].end, " ".join(x.text for x in seg), begin, i))
            begin = i + 1
    return out


class SentenceIndex:
    def __init__(self, transcript: Transcript):
        self.words = transcript.words
        self.sentences = split_sentences(self.words)
        self.starts = [s.start for s in self.sentences]
        self.ends = [s.end for s in self.sentences]

    def __len__(self) -> int:
        return len(self.sentences)

    def index_at(self, t: float) -> int:
        """Index des Satzes, der t enthält (oder des nächstgelegenen)."""
        if not self.sentences:
            return -1
        i = bisect.bisect_right(self.starts, t) - 1
        i = max(0, min(i, len(self.sentences) - 1))
        s = self.sentences[i]
        if s.start <= t <= s.end:
            return i
        # t liegt in einer Pause: nächsten Satz nehmen, wenn er näher ist
        if i + 1 < len(self.sentences) and abs(self.sentences[i + 1].start - t) < abs(t - s.end):
            return i + 1
        return i

    def snap(self, start: float, end: float, min_len: float, max_len: float) -> tuple[float, float] | None:
        """Snappt (start, end) auf ganze Sätze und hält min/max-Länge ein.

        Gibt None zurück, wenn kein sinnvoller Clip möglich ist.
        """
        if not self.sentences:
            return None
        a = self.index_at(start)
        # Startet der Clip erst spät im Satz, lieber mit dem nächsten Satz beginnen
        sa = self.sentences[a]
        if start > sa.start + 0.6 * (sa.end - sa.start) and a + 1 < len(self.sentences):
            a += 1
        b = self.index_at(end)
        sb = self.sentences[b]
        if end < sb.start + 0.35 * (sb.end - sb.start) and b - 1 >= a:
            b -= 1
        b = max(a, b)

        def length(x: int, y: int) -> float:
            return self.sentences[y].end - self.sentences[x].start

        # Zu lang -> Sätze am Ende entfernen (Hook am Anfang bleibt erhalten)
        while b > a and length(a, b) > max_len:
            b -= 1
        # Zu kurz -> Sätze anhängen, sonst vorne ergänzen
        while length(a, b) < min_len:
            can_next = b + 1 < len(self.sentences) and length(a, b + 1) <= max_len
            can_prev = a - 1 >= 0 and length(a - 1, b) <= max_len
            if can_next:
                b += 1
            elif can_prev:
                a -= 1
            else:
                break
        if length(a, b) > max_len * 1.15 or length(a, b) < min_len * 0.6:
            return None
        return self.padded(self.sentences[a].start, self.sentences[b].end)

    def padded(self, start: float, end: float, pre: float = 0.12, post: float = 0.35) -> tuple[float, float]:
        """Kleiner Puffer, ohne in das vorherige/nächste Wort zu schneiden."""
        prev_end = 0.0
        next_start = float("inf")
        for w in self.words:
            if w.end <= start + 1e-3:
                prev_end = max(prev_end, w.end)
            if w.start >= end - 1e-3:
                next_start = min(next_start, w.start)
        s = max(prev_end, start - pre, 0.0)
        e = min(next_start, end + post) if next_start != float("inf") else end + post
        return round(s, 3), round(e, 3)

    def numbered_lines(self, start: float = 0.0, end: float = float("inf")) -> list[str]:
        return [f"[{s.start:.1f}-{s.end:.1f}] {s.text}" for s in self.sentences
                if s.end > start and s.start < end]
