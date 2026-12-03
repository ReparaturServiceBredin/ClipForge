"""Automatischer Schnitt: Sprechpausen und Füllwörter entfernen (Jump-Cuts).

Ergebnis ist eine TimeMap: eine Liste behaltener Abschnitte (Quellzeit) plus Umrechnung
Quellzeit <-> Ausgabezeit. Video, Audio und Untertitel werden damit synchron geschnitten.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field

from ..core.types import Word

FILLERS = {
    "äh", "ähm", "öh", "öhm", "ehm", "hm", "hmm", "mhm", "äääh", "ääh", "ähh", "ähmm",
    "uh", "uhm", "um", "umm", "er", "erm", "uhh", "mm",
}
MIN_SEGMENT = 0.30   # kürzere Restschnipsel werden mit dem Nachbarn verschmolzen
MIN_CUT = 0.12       # kleinere Lücken lohnen keinen Schnitt


def _norm(text: str) -> str:
    return re.sub(r"[^\wäöüß]", "", text.lower())


def is_filler(word: Word) -> bool:
    return _norm(word.text) in FILLERS


@dataclass
class TimeMap:
    """Behaltene Abschnitte [(start, end), ...] in Quellzeit, sortiert und überlappungsfrei."""
    segments: list[tuple[float, float]]
    _out_starts: list[float] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        acc, self._out_starts = 0.0, []
        for a, b in self.segments:
            self._out_starts.append(acc)
            acc += b - a
        self._duration = acc

    @classmethod
    def identity(cls, start: float, end: float) -> "TimeMap":
        return cls([(start, end)])

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def start(self) -> float:
        return self.segments[0][0]

    @property
    def cut_count(self) -> int:
        return len(self.segments) - 1

    def removed(self) -> float:
        return (self.segments[-1][1] - self.segments[0][0]) - self._duration

    def segment_index_out(self, t_out: float) -> int:
        return max(0, bisect.bisect_right(self._out_starts, t_out) - 1)

    def to_src(self, t_out: float) -> float:
        i = self.segment_index_out(t_out)
        a, b = self.segments[i]
        return min(b, a + (t_out - self._out_starts[i]))

    def to_out(self, t_src: float) -> float | None:
        """Ausgabezeit zu einer Quellzeit, None wenn die Stelle herausgeschnitten wurde."""
        starts = [a for a, _ in self.segments]
        i = bisect.bisect_right(starts, t_src) - 1
        if i < 0:
            return None
        a, b = self.segments[i]
        if t_src > b + 1e-6:
            return None
        return self._out_starts[i] + (t_src - a)

    def out_boundaries(self) -> list[float]:
        """Ausgabezeiten der Schnitte (ohne 0)."""
        return self._out_starts[1:]

    def map_words(self, words: list[Word]) -> list[Word]:
        """Wörter auf die Ausgabezeit umrechnen; Wörter in entfernten Bereichen fallen weg."""
        out = []
        for w in words:
            mid = (w.start + w.end) / 2
            if self.to_out(mid) is None:
                continue
            # Start/Ende auf den Abschnitt des Wortes begrenzen
            i = bisect.bisect_right([a for a, _ in self.segments], mid) - 1
            a, b = self.segments[i]
            s = self._out_starts[i] + (max(w.start, a) - a)
            e = self._out_starts[i] + (min(w.end, b) - a)
            out.append(Word(w.text, s, max(e, s + 0.04), w.prob))
        return out

    def to_dict(self) -> list:
        return [[round(a, 3), round(b, 3)] for a, b in self.segments]


def plan_cuts(words: list[Word], start: float, end: float, max_pause: float = 0.4,
              remove_fillers: bool = True, pad: float = 0.12) -> TimeMap:
    """Berechnet die behaltenen Abschnitte eines Clips.

    - Pausen zwischen zwei Wörtern, die länger als max_pause sind, werden auf ~2*pad gekürzt.
    - Füllwörter (äh, ähm, uh, um ...) werden entfernt.
    - Anfang/Ende des Clips bleiben unverändert (Satzgrenzen aus der Highlight-Analyse).
    """
    inside = [w for w in words if w.end > start and w.start < end and w.text.strip()]
    keep_words = [w for w in inside if not (remove_fillers and is_filler(w))]
    if not keep_words:
        return TimeMap.identity(start, end)

    segs: list[list[float]] = []
    cur_a = start
    prev_end = keep_words[0].start
    # Pause/Füller vor dem ersten Wort kürzen
    if keep_words[0].start - start > max_pause:
        cur_a = keep_words[0].start - pad
    for w in keep_words[1:]:
        gap = w.start - prev_end
        removed_filler = any(f.start >= prev_end - 1e-3 and f.end <= w.start + 1e-3 and is_filler(f)
                             for f in inside) if remove_fillers else False
        if gap > max_pause or (removed_filler and gap > MIN_CUT):
            cut_a, cut_b = prev_end + pad, w.start - pad
            if cut_b - cut_a > MIN_CUT:
                segs.append([cur_a, cut_a])
                cur_a = cut_b
        prev_end = max(prev_end, w.end)
    tail_end = end
    if end - prev_end > max_pause + 0.35:  # lange Stille am Ende
        tail_end = prev_end + 0.35
    segs.append([cur_a, tail_end])

    # Zu kurze Abschnitte mit dem Nachbarn verschmelzen
    merged: list[list[float]] = []
    for s in segs:
        if s[1] - s[0] <= 0:
            continue
        if merged and (s[1] - s[0] < MIN_SEGMENT or merged[-1][1] - merged[-1][0] < MIN_SEGMENT):
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    merged = [(max(start, a), min(end, b)) for a, b in merged if b > a]
    return TimeMap(merged or [(start, end)])
