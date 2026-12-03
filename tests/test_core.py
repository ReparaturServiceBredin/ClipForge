"""Unit-Tests für die Kernlogik (ohne Modelle/Netzwerk)."""
from __future__ import annotations

import json

import numpy as np
import pytest

from clipforge.analyze.hashtags import normalize_hashtags, suggest_hashtags
from clipforge.analyze.heuristic import heuristic_clips
from clipforge.analyze.highlights import dedupe, extract_json, find_highlights, validate
from clipforge.analyze.llm import LLMClient
from clipforge.analyze.sentences import SentenceIndex, split_sentences
from clipforge.captions.ass import ass_color, ass_time, build_ass, paginate, retime_words
from clipforge.captions.presets import BUILTIN, resolve
from clipforge.config.settings import Settings
from clipforge.core.types import Clip, Segment, Transcript, Word
from clipforge.reframe.planner import crop_size
from clipforge.reframe.smooth import kalman_rts, smooth_path

SENTENCES_DE = [
    "Wie schafft man es eigentlich, jeden Morgen motiviert aufzustehen?",
    "Die ehrliche Antwort wird dich überraschen.",
    "Motivation ist völlig überbewertet.",
    "Ich habe drei Jahre lang auf Motivation gewartet.",
    "Und weißt du, was passiert ist?",
    "Gar nichts.",
    "Erst als ich feste Gewohnheiten aufgebaut habe, hat sich mein Leben verändert.",
    "Der wichtigste Trick ist ganz einfach.",
    "Mach die erste Aufgabe des Tages so klein, dass du nicht scheitern kannst.",
    "Zwei Minuten, mehr nicht.",
    "Dein Gehirn liebt kleine Erfolge.",
    "Kommen wir zum Thema Geld.",
    "Die meisten Menschen sparen falsch.",
    "Zahl dich zuerst selbst.",
    "Zehn Prozent gehen am Monatsanfang automatisch auf ein separates Konto.",
    "Nach einem Jahr wirst du nicht glauben, wie viel sich angesammelt hat.",
] * 2


def make_transcript(sentences=SENTENCES_DE, wps: float = 2.8, pause: float = 0.5, lang="de") -> Transcript:
    t = 0.0
    segs = []
    for s in sentences:
        words = []
        for tok in s.split():
            d = 0.12 + len(tok) / (wps * 6)
            words.append(Word(tok, t, t + d))
            t += d + 0.05
        segs.append(Segment(words[0].start, words[-1].end, s, words))
        t += pause
    return Transcript(lang, t, segs, "test")


# --------------------------------------------------------------------------- Satz-Snapping
def test_split_sentences_and_snap_on_boundaries():
    tr = make_transcript()
    idx = SentenceIndex(tr)
    assert len(idx) == len(SENTENCES_DE)
    starts = {round(s.start, 3) for s in idx.sentences}
    ends = {round(s.end, 3) for s in idx.sentences}
    # Grenzen mitten im Satz -> auf Satzgrenzen
    mid = idx.sentences[2]
    res = idx.snap(mid.start + 0.3, idx.sentences[6].start + 0.4, 10, 60)
    assert res is not None
    s, e = res
    assert any(abs(s - x) <= 0.13 for x in starts)
    assert any(abs(e - x) <= 0.36 for x in ends)
    # nie mitten in einem Wort
    for w in tr.words:
        assert not (w.start < s < w.end - 0.01)
        assert not (w.start + 0.01 < e < w.end)


def test_snap_respects_min_max():
    idx = SentenceIndex(make_transcript())
    s, e = idx.snap(0, 2, 15, 30)
    assert 15 * 0.6 <= e - s <= 30 * 1.15
    s, e = idx.snap(0, 200, 15, 30)
    assert e - s <= 30 * 1.15


def test_split_sentences_pause_break():
    words = [Word("hallo", 0, 0.4), Word("welt", 0.5, 0.9), Word("neu", 2.5, 2.8), Word("satz", 2.9, 3.2)]
    sents = split_sentences(words)
    assert len(sents) == 2


# --------------------------------------------------------------------------- JSON-Validierung
def test_extract_json_variants():
    assert extract_json('{"clips": []}') == {"clips": []}
    assert extract_json('```json\n{"clips": [{"start": 1}]}\n```')["clips"][0]["start"] == 1
    assert extract_json('Sure! Here you go: {"clips": [{"start": 1, "end": 3}]} hope it helps')["clips"]
    assert extract_json('[{"start": 1, "end": 2}]') == [{"start": 1, "end": 2}]
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_validate_schema():
    data = {"clips": [
        {"start": "1:05", "end": 90.5, "title": "A", "viral_score": "87", "hashtags": "#a #b"},
        {"start": 50, "end": 40},
        {"start": 9999, "end": 10000},
        "junk",
    ]}
    clips, errors = validate(data, 0, 300)
    assert len(clips) == 1
    assert clips[0].start == 65.0 and clips[0].score == 87 and clips[0].hashtags
    assert len(errors) == 3
    clips, errors = validate({"foo": 1}, 0, 100)
    assert not clips and errors


class FakeLLM(LLMClient):
    """Liefert zuerst kaputtes JSON, dann gültiges -> testet Retry."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def chat(self, system, user, cancel=None):
        self.calls += 1
        return self.responses.pop(0) if self.responses else '{"clips": []}'


def test_find_highlights_retry_and_snap():
    tr = make_transcript()
    good = json.dumps({"clips": [
        {"start": 0.4, "end": 21.0, "title": "Motivation ist überbewertet", "hook": "Wie schafft man ...",
         "reason": "Überraschende These", "viral_score": 91, "hashtags": ["motivation", "#Gewohnheiten"]},
        {"start": 30.0, "end": 52.0, "title": "Spar richtig", "reason": "Konkreter Tipp", "viral_score": 80,
         "hashtags": []},
    ]})
    llm = FakeLLM(["{broken json", good])
    clips = find_highlights(tr, llm, 15, 40, 2, 5)
    assert llm.calls >= 2
    assert clips[0].title == "Motivation ist überbewertet"
    assert clips[0].hashtags[0] == "#Motivation"
    idx = SentenceIndex(tr)
    for c in clips:
        assert 15 * 0.6 <= c.duration <= 40 * 1.15
        assert any(abs(c.start - s.start) < 0.2 for s in idx.sentences)


def test_heuristic_without_llm():
    tr = make_transcript()
    clips = find_highlights(tr, None, 15, 40, 3, 6)
    assert 1 <= len(clips) <= 6
    assert all(c.source == "heuristic" for c in clips)
    assert clips == sorted(clips, key=lambda c: -c.score)
    # keine starken Überlappungen
    for a in clips:
        for b in clips:
            if a is not b:
                assert min(a.end, b.end) - max(a.start, b.start) < 0.31 * min(a.duration, b.duration)


def test_heuristic_prefers_question_hook():
    idx = SentenceIndex(make_transcript())
    clips = heuristic_clips(idx, "de", 10, 30, 3)
    assert clips and clips[0].score >= clips[-1].score


def test_dedupe():
    a = Clip(0, 30, score=90)
    b = Clip(5, 32, score=70)
    c = Clip(40, 60, score=60)
    assert [x.score for x in dedupe([a, b, c])] == [90, 60]


def test_hashtags():
    tags = suggest_hashtags("Motivation Gewohnheiten Motivation Erfolg Geld", "de")
    assert tags[0] == "#Motivation" and "#shorts" in tags
    assert normalize_hashtags(["motivation", "#Motivation", "  "], "Geld sparen", "de")[0] == "#Motivation"


# --------------------------------------------------------------------------- Untertitel
def test_ass_helpers():
    assert ass_color("#FFE000") == "&H0000E0FF"
    assert ass_time(3723.456) == "1:02:03.46"


def test_build_ass_all_presets():
    tr = make_transcript()
    for name in BUILTIN:
        style = resolve(name, emojis=True)
        text, emojis = build_ass(tr.words, 2.0, 20.0, style, (1080, 1920))
        assert "[Events]" in text and "Dialogue:" in text
        assert "PlayResX: 1080" in text
        assert "\\fad(" not in text or "{\\fad(" in text  # Override-Tags immer in geschweiften Klammern
        for line in text.splitlines():
            if line.startswith("Dialogue:"):
                start, end = line.split(",")[1:3]
                assert start <= end or len(start) != len(end)
    # Emojis passend zu Schlüsselwörtern
    _, emojis = build_ass(tr.words, 30, 60, resolve("Hormozi", emojis=True), (1080, 1920))
    assert any(e.emoji for e in emojis)


def test_pagination_max_words():
    tr = make_transcript()
    style = resolve("Hormozi")
    pages = paginate(tr.words, style, 14)
    assert all(len(p.words) <= style.max_words for p in pages)
    assert all(p.end >= p.start for p in pages)


def test_retime_words():
    old = [Word("werde", 1.0, 1.3), Word("ich", 1.3, 1.5), Word("überraschen", 1.5, 2.2)]
    same = retime_words(old, "wird dich überraschen")
    assert [w.text for w in same] == ["wird", "dich", "überraschen"]
    assert same[0].start == 1.0 and same[-1].end == 2.2
    more = retime_words(old, "wird dich total überraschen")
    assert len(more) == 4 and abs(more[-1].end - 2.2) < 1e-6 and more[0].start == 1.0


# --------------------------------------------------------------------------- Reframing
def test_crop_size():
    assert crop_size(1920, 1080, 1080, 1920) == (607.5, 1080.0)
    assert crop_size(1080, 1920, 1080, 1080) == (1080.0, 1080.0)


def test_kalman_smoothing_reduces_jitter():
    rng = np.random.default_rng(0)
    t = np.arange(0, 10, 1 / 6)
    truth = 500 + 300 * np.sin(t / 3)
    noisy = truth + rng.normal(0, 25, len(t))
    noisy[10:14] = np.nan  # fehlende Messungen
    sm = smooth_path(t, noisy, 0.5, 1920)
    assert not np.any(np.isnan(sm))
    assert np.std(np.diff(sm)) < np.nanstd(np.diff(noisy))
    assert np.mean(np.abs(sm - truth)) < 40
    flat = kalman_rts(t, np.full(len(t), 100.0), 1.0, 1.0)
    assert np.allclose(flat, 100.0, atol=1e-6)


# --------------------------------------------------------------------------- Settings / Modelle
def test_settings_roundtrip(tmp_path):
    from clipforge.config.settings import load_settings, save_settings

    f = tmp_path / "settings.json"
    s = Settings(aspect="1:1", fps=60, min_clip_sec=3, max_clip_sec=1)
    save_settings(s, f)
    s2 = load_settings(f)
    assert s2.aspect == "1:1" and s2.fps == 60
    assert s2.min_clip_sec == 5 and s2.max_clip_sec == 10  # validiert
    f.write_text("{kaputt", encoding="utf-8")
    assert load_settings(f).aspect == "9:16"


def test_clip_roundtrip():
    c = Clip(1, 20, "T", edited_words=[Word("a", 1, 2)], hashtags=["#x"])
    c2 = Clip.from_dict(json.loads(json.dumps(c.to_dict())))
    assert c2.edited_words[0].text == "a" and c2.hashtags == ["#x"] and c2.id == c.id
    tr = make_transcript()
    assert Transcript.from_dict(json.loads(json.dumps(tr.to_dict()))).words[3].text == tr.words[3].text


def test_edited_words_survive_range_extension():
    tr = make_transcript()
    words = tr.words
    clip = Clip(words[5].start, words[15].end)
    inside = clip.caption_words(tr)
    clip.edited_words = retime_words(inside, " ".join(w.text for w in inside).replace(inside[0].text, "KORRIGIERT"))
    # Clip nach vorne und hinten erweitern -> Korrektur bleibt, neue Wörter kommen aus dem Transkript
    clip.start, clip.end = words[2].start, words[20].end
    got = clip.caption_words(tr)
    texts = [w.text for w in got]
    assert "KORRIGIERT" in texts
    assert texts[0] == words[2].text and texts[-1] == words[20].text
    assert all(a.start <= b.start for a, b in zip(got, got[1:]))


# ---------------------------------------------------------------- Schnitt (Jump-Cuts)
def test_plan_cuts_removes_pauses_and_fillers():
    from clipforge.core.types import Word
    from clipforge.edit.cuts import plan_cuts

    words = [Word("Das", 0.0, 0.3), Word("ist", 0.35, 0.6), Word("ähm", 0.8, 1.2), Word("wichtig.", 1.3, 1.8),
             Word("Danach", 3.5, 3.9), Word("kommt", 4.0, 4.3), Word("mehr.", 4.35, 4.8)]
    tm = plan_cuts(words, 0.0, 5.0, max_pause=0.4, remove_fillers=True)
    assert tm.cut_count >= 2
    assert tm.duration < 4.0
    mapped = tm.map_words(words)
    assert "ähm" not in [w.text for w in mapped]
    assert [w.text for w in mapped] == ["Das", "ist", "wichtig.", "Danach", "kommt", "mehr."]
    # Reihenfolge/Monotonie und Rückrechnung
    assert all(a.start <= b.start for a, b in zip(mapped, mapped[1:]))
    for w in words:
        if w.text != "ähm":
            t_out = tm.to_out((w.start + w.end) / 2)
            assert t_out is not None and abs(tm.to_src(t_out) - (w.start + w.end) / 2) < 1e-6


def test_plan_cuts_identity_without_pauses():
    from clipforge.core.types import Word
    from clipforge.edit.cuts import plan_cuts

    words = [Word(f"w{i}", i * 0.3, i * 0.3 + 0.25) for i in range(20)]
    tm = plan_cuts(words, 0.0, 6.0, max_pause=0.4)
    assert tm.cut_count == 0
    assert abs(tm.duration - 6.0) < 1e-6


def test_zoom_schedule_and_audio_graph():
    from clipforge.edit.cuts import TimeMap
    from clipforge.render.exporter import _audio_graph, zoom_schedule

    tm = TimeMap([(10.0, 12.0), (12.5, 13.0), (14.0, 17.0), (18.0, 20.0)])
    z = zoom_schedule(tm, True)
    assert z[0] == 1.0 and len(set(z)) == 2
    assert zoom_schedule(tm, False) == [1.0] * 4
    g = _audio_graph(tm, 10.0, tm.duration)
    assert "concat=n=4" in g and "asplit=4" in g and "[aout]" in g
    g1 = _audio_graph(TimeMap([(10.0, 20.0)]), 10.0, 10.0)
    assert "asplit" not in g1 and "atrim=start=0.000:end=10.000" in g1


def test_ass_hook_and_credit_overlay():
    from clipforge.captions.ass import build_ass
    from clipforge.captions.presets import resolve
    from clipforge.core.types import Word

    style = resolve("Hormozi")
    text, _ = build_ass([Word("Hallo", 0.0, 0.5)], 0.0, 10.0, style, (1080, 1920),
                        hook_text="Das hat mir niemand gesagt", hook_seconds=3.0, credit_text="Quelle: YouTube · X")
    assert "Style: Hook," in text and "Style: Credit," in text
    assert ",Hook,,0,0,0,," in text and "0:00:03.00" in text
    assert "Quelle: YouTube · X" in text


# ---------------------------------------------------------------- Auto-Update
def test_update_version_compare(monkeypatch):
    from clipforge import update

    assert update.is_newer("v1.0.1", "1.0.0")
    assert update.is_newer("1.1", "1.0.9")
    assert not update.is_newer("v1.0.0", "1.0.0")
    assert not update.is_newer("0.9.9", "1.0.0")
    assert update.parse_version("v2.3.4-beta") == (2, 3, 4)


def test_update_check_parses_release(monkeypatch):
    import io
    import json

    from clipforge import update

    payload = {"tag_name": "v9.0.0", "body": "Neu: Updater", "html_url": "https://example.invalid/r",
               "assets": [{"name": "ClipForge-portable-win64.zip", "browser_download_url": "https://x/zip"},
                          {"name": "ClipForge-Setup-9.0.0.exe", "browser_download_url": "https://x/setup.exe",
                           "size": 123}]}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(update.urllib.request, "urlopen", lambda *a, **k: Resp(json.dumps(payload).encode()))
    info = update.check_for_update()
    assert info and info.version == "9.0.0" and info.setup_url.endswith("setup.exe") and info.setup_size == 123
    payload["tag_name"] = "v0.0.1"
    assert update.check_for_update() is None
    assert not update.can_self_update(info)  # nicht installiert (Tests laufen nicht als exe)
