"""Export eines Clips: Frames dekodieren -> reframen -> an FFmpeg-Encoder (ASS-Untertitel + Audio)."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from ..captions import presets as cap_presets
from ..captions.ass import write_ass
from ..captions.fonts import prepare_fonts_dir
from ..config import paths
from ..config.settings import Settings
from ..core.jobs import CancelToken, Cancelled, ProgressFn, UserError
from ..core.proc import StderrCollector, ffmpeg_error_summary, popen
from ..core.types import Clip, MediaInfo, Transcript
from ..ingest.media import FrameReader
from ..reframe.planner import ReframePlan
from .compose import Compositor, decode_scale
from .encoders import choose_encoder, encoder_args

log = logging.getLogger(__name__)


def safe_filename(text: str, max_len: int = 60) -> str:
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f…]', "", text).strip().strip(".,;! ")
    t = re.sub(r"\s+", " ", t)
    return (t[:max_len].rstrip() or "clip")


def caption_style_for(clip: Clip, settings: Settings) -> cap_presets.CaptionStyle:
    return cap_presets.resolve(clip.caption_preset or settings.caption_preset, settings.caption_font,
                               settings.caption_max_words, settings.caption_position,
                               settings.caption_emojis, settings.caption_uppercase)


def render_clip(info: MediaInfo, transcript: Transcript, clip: Clip, plan: ReframePlan, settings: Settings,
                out_path: Path, progress: ProgressFn | None = None, cancel: CancelToken | None = None,
                work_dir: Path | None = None, preview_seconds: float = 0.0) -> Path:
    """Rendert einen Clip. preview_seconds > 0 rendert nur die ersten Sekunden (schnelle Vorschau)."""
    ff = paths.require_ffmpeg(settings.ffmpeg_dir)
    fps = int(settings.fps)
    duration = clip.duration if not preview_seconds else min(clip.duration, preview_seconds)
    end = clip.start + duration
    ow, oh = plan.out_w, plan.out_h
    work = work_dir or (paths.cache_dir() / "render" / clip.id)
    work.mkdir(parents=True, exist_ok=True)

    # ---- Untertitel
    vf: list[str] = []
    emoji_events = []
    if settings.captions_enabled:
        style = caption_style_for(clip, settings)
        has_split = any(s.mode == "split" for s in plan.segments)
        ass_path = work / "subs.ass"
        emoji_events = write_ass(ass_path, clip.caption_words(transcript), clip.start, end, style, (ow, oh),
                                 position_override="center" if has_split and style.position == "bottom" else "")
        fonts_dir = prepare_fonts_dir([style.font], settings.custom_fonts_dir)
        try:
            rel_fonts = os.path.relpath(fonts_dir, work).replace("\\", "/")
        except ValueError:  # anderes Laufwerk -> Fonts in den Arbeitsordner kopieren
            local = work / "fonts"
            shutil.copytree(fonts_dir, local, dirs_exist_ok=True)
            rel_fonts = "fonts"
        # Relative Pfade (cwd = work) umgehen die Escape-Hölle von Windows-Pfaden in Filtergraphen
        vf.append(f"ass=subs.ass:fontsdir={rel_fonts}")
    vf.append("format=yuv420p")

    scale = decode_scale(plan)
    dw = max(2, int(round(plan.src_w * scale / 2)) * 2)
    dh = max(2, int(round(plan.src_h * scale / 2)) * 2)
    scale = dw / plan.src_w
    comp = Compositor(plan, scale, emoji_events)

    encoder = choose_encoder(settings.encoder)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_name(out_path.stem + ".part.mp4")
    try:
        _encode(ff, info, clip.start, duration, fps, (dw, dh), (ow, oh), comp, vf, encoder, settings, tmp_out,
                work, progress, cancel)
    except UserError:
        if encoder == "x264":
            raise
        log.warning("Hardware-Encoder %s fehlgeschlagen - wiederhole mit libx264", encoder)
        if progress:
            progress(0.0, "Hardware-Encoder fehlgeschlagen, nutze Software-Encoder ...")
        _encode(ff, info, clip.start, duration, fps, (dw, dh), (ow, oh), comp, vf, "x264", settings, tmp_out,
                work, progress, cancel)
    tmp_out.replace(out_path)
    log.info("Clip exportiert: %s", out_path)
    return out_path


def _encode(ff: str, info: MediaInfo, start: float, duration: float, fps: int, dsize: tuple[int, int],
            osize: tuple[int, int], comp: Compositor, vf: list[str], encoder: str, settings: Settings,
            out: Path, work: Path, progress: ProgressFn | None, cancel: CancelToken | None) -> None:
    ow, oh = osize
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{ow}x{oh}", "-r", str(fps), "-i", "-"]
    if info.has_audio:
        cmd += ["-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", info.path, "-map", "0:v:0", "-map", "1:a:0"]
    cmd += ["-vf", ",".join(vf), *encoder_args(encoder, settings.quality, fps), "-r", str(fps)]
    if info.has_audio:
        fade_out = max(0.0, duration - 0.08)
        cmd += ["-c:a", "aac", "-b:a", settings.audio_bitrate, "-ar", "48000", "-ac", "2",
                "-af", f"afade=t=in:d=0.04,afade=t=out:st={fade_out:.3f}:d=0.08"]
    cmd += ["-movflags", "+faststart", "-t", f"{duration:.3f}", str(out.resolve())]

    enc = popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd=str(work))
    err = StderrCollector(enc.stderr)
    err.start()
    reader = FrameReader(info.path, start, duration, fps, dsize, cancel)

    def _kill() -> None:
        for p in (enc, reader.proc):
            try:
                p.kill()
            except OSError:
                pass

    if cancel:
        cancel.on_cancel(_kill)
    total = max(1, int(round(duration * fps)))
    n = 0
    broken = False
    try:
        last = None
        for frame in reader:
            if cancel and cancel.cancelled:
                raise Cancelled("Export abgebrochen")
            t = n / fps
            last = comp.frame(frame, t)
            try:
                enc.stdin.write(last.tobytes())
            except (BrokenPipeError, OSError):
                broken = True
                break
            n += 1
            if progress and n % 5 == 0:
                progress(min(0.99, n / total), f"Frame {n}/{total} ({encoder})")
            if n >= total:
                break
        # Fehlende Frames am Ende auffüllen (Dekoder liefert manchmal 1 Frame weniger)
        while not broken and last is not None and n < total and not (cancel and cancel.cancelled):
            enc.stdin.write(last.tobytes())
            n += 1
    except (BrokenPipeError, OSError):
        broken = True
    finally:
        reader.close()
        try:
            enc.stdin.close()
        except OSError:
            pass
        enc.wait()
        err.join(timeout=2)
        if cancel:
            cancel.remove_callback(_kill)
    if cancel and cancel.cancelled:
        out.unlink(missing_ok=True)
        raise Cancelled("Export abgebrochen")
    if enc.returncode != 0 or broken or n == 0:
        out.unlink(missing_ok=True)
        log.error("Encoder-Fehler (%s):\n%s", encoder, err.text)
        if n == 0 and not err.text:
            raise UserError("Aus dem Video konnten keine Frames gelesen werden.")
        raise UserError(f"Export fehlgeschlagen ({encoder}).", ffmpeg_error_summary(err.text))
    if progress:
        progress(1.0, "Fertig")


def write_metadata_txt(clip: Clip, transcript: Transcript, out_txt: Path, language: str) -> Path:
    de = language.startswith("de")
    words = clip.caption_words(transcript)
    text = " ".join(w.text for w in words)
    alt_titles = _alt_titles(clip, de)
    lines = [
        ("TITEL" if de else "TITLE") + f": {clip.title}",
        "",
        ("Alternative Titel" if de else "Alternative titles") + ":",
        *[f"  - {t}" for t in alt_titles],
        "",
        ("Hashtags" if de else "Hashtags") + ": " + " ".join(clip.hashtags),
        "",
        ("Viral Score" if de else "Viral score") + f": {clip.score}/100",
        ("Begründung" if de else "Reason") + f": {clip.reason}",
        ("Zeitraum im Original" if de else "Source range") + f": {_tc(clip.start)} - {_tc(clip.end)} "
        f"({clip.duration:.1f}s)",
        "",
        ("Beschreibung (Vorschlag)" if de else "Description (suggestion)") + ":",
        f"{clip.hook or clip.title} {' '.join(clip.hashtags[:5])}",
        "",
        "Transkript:" if de else "Transcript:",
        text,
        "",
    ]
    out_txt.write_text("\n".join(lines), encoding="utf-8")
    return out_txt


def _tc(t: float) -> str:
    m, s = divmod(t, 60)
    h, m = divmod(int(m), 60)
    return f"{h:02d}:{m:02d}:{s:05.2f}"


def _alt_titles(clip: Clip, de: bool) -> list[str]:
    base = clip.title.rstrip("!?.… ")
    hook = (clip.hook or "").strip()
    if de:
        cands = [f"{base} 🤯", f"Niemand sagt dir das: {base}", f"Das ändert alles – {base}"]
    else:
        cands = [f"{base} 🤯", f"Nobody tells you this: {base}", f"This changes everything – {base}"]
    if hook and hook != clip.title:
        cands.insert(0, hook[:90])
    return cands[:4]
