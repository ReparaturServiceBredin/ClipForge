"""Erzeugt animierte ASS-Untertitel (Wort-für-Wort-Highlighting) aus Wort-Zeitstempeln."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..core.types import Word
from .emojis import emoji_for
from .presets import CaptionStyle

SENTENCE_END = (".", "!", "?", "…")


@dataclass
class Page:
    words: list[Word]  # relative Zeiten (Sekunden ab Clip-Start)
    start: float
    end: float
    lines: list[list[int]] = field(default_factory=list)  # Wort-Indizes pro Zeile
    emoji: str | None = None


@dataclass
class EmojiEvent:
    start: float
    end: float
    emoji: str
    y: float  # vertikale Mitte (Pixel)
    size: int


def ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def font_px(style: CaptionStyle, w: int, h: int) -> int:
    return max(16, int(round(style.size * math.sqrt(w * h))))


def relative_words(words: list[Word], clip_start: float, clip_end: float) -> list[Word]:
    dur = clip_end - clip_start
    out = []
    for w in words:
        s = max(0.0, w.start - clip_start)
        e = min(dur, w.end - clip_start)
        if e <= 0 or s >= dur or not w.text.strip():
            continue
        out.append(Word(w.text.strip(), s, max(e, s + 0.04), w.prob))
    return out


def paginate(words: list[Word], style: CaptionStyle, max_line_chars: int) -> list[Page]:
    pages: list[Page] = []
    cur: list[Word] = []

    def flush():
        if cur:
            pages.append(Page(list(cur), cur[0].start, cur[-1].end))
            cur.clear()

    for i, w in enumerate(words):
        if cur:
            gap = w.start - cur[-1].end
            chars = sum(len(x.text) + 1 for x in cur) + len(w.text)
            limit_chars = max_line_chars * 2
            if (len(cur) >= style.max_words or gap > 0.6 or chars > limit_chars
                    or cur[-1].text.endswith(SENTENCE_END)):
                flush()
        cur.append(w)
    flush()
    # Anzeigezeiten: Lücken < 0.35 s überbrücken, damit nichts flackert
    for a, b in zip(pages, pages[1:]):
        if b.start - a.end < 0.35:
            a.end = b.start
        else:
            a.end = min(a.end + 0.25, b.start)
    if pages:
        pages[-1].end += 0.3
    # Zeilenumbruch innerhalb einer Seite
    for p in pages:
        total = sum(len(w.text) for w in p.words) + len(p.words) - 1
        if total <= max_line_chars or len(p.words) == 1:
            p.lines = [list(range(len(p.words)))]
        else:
            best, best_diff = 1, 1e9
            for k in range(1, len(p.words)):
                left = sum(len(w.text) + 1 for w in p.words[:k])
                diff = abs(left - total / 2)
                if diff < best_diff:
                    best, best_diff = k, diff
            p.lines = [list(range(best)), list(range(best, len(p.words)))]
    return pages


def _alignment(style: CaptionStyle) -> int:
    return {"bottom": 2, "center": 5, "top": 8}.get(style.position, 2)


def wrap_text(text: str, max_chars: int, max_lines: int = 3) -> list[str]:
    """Einfacher Zeilenumbruch nach Zeichen (libass bricht mit WrapStyle 2 nicht selbst um)."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > max_chars:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,;:!? ") + "…"
    return lines


def overlay_ass(style: CaptionStyle, size: tuple[int, int], duration: float, hook_text: str = "",
                hook_seconds: float = 3.0, credit_text: str = "") -> tuple[list[str], list[str]]:
    """Styles + Events für Hook-Titel (Textbox am Anfang) und Quellenangabe (dezent, ganzer Clip)."""
    w_px, h_px = size
    base = math.sqrt(w_px * h_px)
    styles: list[str] = []
    events: list[str] = []
    if hook_text.strip():
        fs = max(14, int(round(base * 0.048)))
        pad = max(4.0, round(fs * 0.30, 1))
        # Bei Untertiteln oben rutscht der Hook nach unten, damit sich nichts überlagert
        top = style.position != "top"
        align = 8 if top else 2
        margin = int(h_px * (0.13 if top else 0.20))
        styles.append(
            f"Style: Hook,{style.font},{fs},{ass_color('#111111')},{ass_color('#111111')},{ass_color('#FFFFFF')},"
            f"{ass_color('#FFFFFF')},-1,0,0,0,100,100,0,0,3,{pad},0,{align},{int(w_px * 0.08)},"
            f"{int(w_px * 0.08)},{margin},1")
        max_chars = max(10, int(w_px * 0.80 / (fs * 0.58)))
        text = "\\N".join(escape(line) for line in wrap_text(hook_text.strip(), max_chars))
        end = min(duration, hook_seconds)
        events.append(f"Dialogue: 2,{ass_time(0)},{ass_time(end)},Hook,,0,0,0,,"
                      f"{{\\fad(120,220)\\fscx70\\fscy70\\t(0,160,\\fscx104\\fscy104)"
                      f"\\t(160,260,\\fscx100\\fscy100)}}{text}")
    if credit_text.strip():
        fs = max(12, int(round(base * 0.021)))
        styles.append(
            f"Style: Credit,{style.font},{fs},{ass_color('#FFFFFF', 0x30)},{ass_color('#FFFFFF', 0x30)},"
            f"{ass_color('#000000', 0x40)},{ass_color('#000000', 0x80)},0,0,0,0,100,100,0,0,1,"
            f"{max(1.0, round(fs * 0.08, 1))},0,8,{int(w_px * 0.05)},{int(w_px * 0.05)},{int(h_px * 0.075)},1")
        events.append(f"Dialogue: 2,{ass_time(0)},{ass_time(duration)},Credit,,0,0,0,,{escape(credit_text.strip())}")
    return styles, events


def build_ass(words: list[Word], clip_start: float, clip_end: float, style: CaptionStyle,
              size: tuple[int, int], position_override: str = "", hook_text: str = "",
              hook_seconds: float = 3.0, credit_text: str = "") -> tuple[str, list[EmojiEvent]]:
    """Gibt (ASS-Text, Emoji-Events) zurück. Emojis werden farbig vom Renderer eingeblendet."""
    w_px, h_px = size
    if position_override:
        from dataclasses import replace

        style = replace(style, position=position_override)
    fs = font_px(style, w_px, h_px)
    outline = round(style.outline * fs, 1)
    shadow = round(style.shadow * fs, 1)
    margin_v = int(style.margin_v * h_px) if style.position != "center" else 0
    margin_lr = int(w_px * 0.06)
    avg_char = fs * (0.68 if style.uppercase else 0.58)
    max_line_chars = max(8, int((w_px - 2 * margin_lr) / avg_char))
    align = _alignment(style)
    spacing = round(style.letter_spacing * fs, 1)

    header = [
        "[Script Info]",
        "; Generated by ClipForge",
        "ScriptType: v4.00+",
        f"PlayResX: {w_px}",
        f"PlayResY: {h_px}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    bold = -1 if style.bold else 0
    primary = ass_color(style.color)
    secondary = ass_color(style.color) if style.animation != "karaoke" else ass_color(style.color)
    back = ass_color(style.shadow_color, 0x40)
    header.append(
        f"Style: Main,{style.font},{fs},{primary},{secondary},{ass_color(style.outline_color)},{back},"
        f"{bold},0,0,0,100,100,{spacing},0,1,{outline},{shadow},{align},{margin_lr},{margin_lr},{margin_v},1")
    if style.animation == "box":
        pad = max(4.0, round(fs * 0.16, 1))
        header.append(
            f"Style: Box,{style.font},{fs},{ass_color(style.box_text_color)},{secondary},"
            f"{ass_color(style.box_color)},{ass_color(style.box_color)},{bold},0,0,0,100,100,{spacing},0,3,"
            f"{pad},0,{align},{margin_lr},{margin_lr},{margin_v},1")
    ov_styles, ov_events = overlay_ass(style, size, clip_end - clip_start, hook_text, hook_seconds, credit_text)
    header += ov_styles
    header += ["", "[Events]",
               "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    rel = relative_words(words, clip_start, clip_end)
    pages = paginate(rel, style, max_line_chars)
    events: list[str] = []
    emoji_events: list[EmojiEvent] = []
    hl = ass_color(style.highlight)
    base = ass_color(style.color)
    fade = f"{{\\fad({style.fade_ms},{style.fade_ms})}}" if style.fade_ms else ""

    def word_text(w: Word) -> str:
        t = w.text.upper() if style.uppercase else w.text
        return escape(t)

    def render_line(page: Page, active: int | None, mode: str) -> str:
        parts_lines = []
        for line in page.lines:
            parts = []
            for i in line:
                txt = word_text(page.words[i])
                if mode == "box_layer":
                    parts.append(("{\\alpha&H00&}" if i == active else "{\\alpha&HFF&}") + txt)
                elif i == active and mode == "pop":
                    s = style.pop_scale
                    parts.append(f"{{\\c{hl}\\fscx{s}\\fscy{s}\\t(0,110,\\fscx106\\fscy106)}}{txt}"
                                 f"{{\\c{base}\\fscx100\\fscy100}}")
                elif i == active and mode == "color":
                    parts.append(f"{{\\c{hl}}}{txt}{{\\c{base}}}")
                else:
                    parts.append(txt)
            parts_lines.append(" ".join(parts))
        return "\\N".join(parts_lines)

    line_h = fs * 1.15
    for p in pages:
        if style.emojis:
            for w in p.words:
                e = emoji_for(w.text)
                if e:
                    p.emoji = e
                    break
        anim = style.animation
        if anim in ("none",):
            events.append(f"Dialogue: 0,{ass_time(p.start)},{ass_time(p.end)},Main,,0,0,0,,{fade}"
                          f"{render_line(p, None, 'none')}")
        elif anim == "karaoke":
            parts_lines = []
            for line in p.lines:
                parts = []
                for i in line:
                    w = p.words[i]
                    nxt = p.words[i + 1].start if i + 1 < len(p.words) else w.end
                    dur_cs = max(1, int(round((nxt - w.start) * 100)))
                    parts.append(f"{{\\kf{dur_cs}}}{word_text(w)}")
                parts_lines.append(" ".join(parts))
            lead = max(0, int(round((p.words[0].start - p.start) * 100)))
            text = (f"{{\\k{lead}}}" if lead else "") + "\\N".join(parts_lines)
            # Karaoke: SecondaryColour = noch nicht gesungen, PrimaryColour = gesungen
            events.append(f"Dialogue: 0,{ass_time(p.start)},{ass_time(p.end)},Main,,0,0,0,,"
                          f"{{\\1c{hl}\\2c{base}}}{fade}{text}")
        else:
            for i, w in enumerate(p.words):
                s = p.start if i == 0 else w.start
                e = p.words[i + 1].start if i + 1 < len(p.words) else p.end
                if e - s < 0.01:
                    continue
                if anim == "box":
                    events.append(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Main,,0,0,0,,"
                                  f"{render_line(p, None, 'none')}")
                    events.append(f"Dialogue: 1,{ass_time(s)},{ass_time(e)},Box,,0,0,0,,"
                                  f"{render_line(p, i, 'box_layer')}")
                else:
                    events.append(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Main,,0,0,0,,"
                                  f"{render_line(p, i, anim)}")
        if p.emoji:
            n_lines = len(p.lines)
            if style.position == "bottom":
                text_top = h_px - margin_v - n_lines * line_h
            elif style.position == "top":
                text_top = margin_v
            else:
                text_top = h_px / 2 - n_lines * line_h / 2
            esize = int(fs * 1.1)
            if style.position == "bottom":
                y = text_top - esize * 0.65  # über dem Text
            else:
                y = text_top + n_lines * line_h + esize * 0.6  # unter dem Text (nicht ins Gesicht)
            emoji_events.append(EmojiEvent(p.start, p.end, p.emoji, y, esize))
    return "\n".join(header + ov_events + events) + "\n", emoji_events


def write_ass(path: Path, *args, **kwargs) -> list[EmojiEvent]:
    text, emojis = build_ass(*args, **kwargs)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8-sig")
    return emojis


def retime_words(old: list[Word], new_text: str) -> list[Word]:
    """Ersetzt den Text eines Wortbereichs. Gleiche Wortzahl -> Zeiten 1:1, sonst proportional verteilt."""
    new_tokens = [t for t in re.split(r"\s+", new_text.strip()) if t]
    if not old:
        return []
    if not new_tokens:
        return []
    if len(new_tokens) == len(old):
        return [Word(t, w.start, w.end, w.prob) for t, w in zip(new_tokens, old)]
    start, end = old[0].start, old[-1].end
    weights = [max(1, len(t)) for t in new_tokens]
    total = sum(weights)
    out, t = [], start
    for tok, wgt in zip(new_tokens, weights):
        d = (end - start) * wgt / total
        out.append(Word(tok, t, t + d, 1.0))
        t += d
    return out
