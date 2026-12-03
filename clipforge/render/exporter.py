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
from ..edit.cuts import TimeMap, plan_cuts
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


PUNCH_ZOOM = 1.12  # Zoom-Faktor für den "Punch-in" an Schnitten
PUNCH_MIN_GAP = 1.6  # frühestens so viele Sekunden nach dem letzten Zoomwechsel erneut wechseln


def clip_timemap(clip: Clip, transcript: Transcript, settings: Settings) -> TimeMap:
    """Behaltene Abschnitte des Clips (Jump-Cuts) gemäß Einstellungen."""
    if not settings.jump_cuts:
        return TimeMap.identity(clip.start, clip.end)
    return plan_cuts(transcript.words_between(clip.start - 0.5, clip.end + 0.5), clip.start, clip.end,
                     settings.max_pause, settings.remove_fillers)


def zoom_schedule(tm: TimeMap, enabled: bool) -> list[float]:
    """Zoom pro Abschnitt: abwechselnd normal/reingezoomt, kaschiert die Jump-Cuts."""
    zooms = [1.0] * len(tm.segments)
    if not enabled or tm.cut_count == 0:
        return zooms
    cur, since = 1.0, 0.0
    for i, (a, b) in enumerate(tm.segments):
        if i > 0 and since >= PUNCH_MIN_GAP:
            cur = PUNCH_ZOOM if cur == 1.0 else 1.0
            since = 0.0
        zooms[i] = cur
        since += b - a
    return zooms


def credit_text(project_credit: str, settings: Settings) -> str:
    if not settings.credit_enabled:
        return ""
    c = (project_credit or settings.credit_default or "").strip()
    if not c:
        return ""
    return c if c.lower().startswith(("quelle", "source", "credit", "©")) else f"Quelle: {c}"


def render_clip(info: MediaInfo, transcript: Transcript, clip: Clip, plan: ReframePlan, settings: Settings,
                out_path: Path, progress: ProgressFn | None = None, cancel: CancelToken | None = None,
                work_dir: Path | None = None, preview_seconds: float = 0.0, source_credit: str = "",
                preview: bool = False) -> Path:
    """Rendert einen Clip inkl. Jump-Cuts, Reframing, Untertiteln, Hook-Titel und Quellenangabe.

    preview=True rendert in halber Auflösung mit schnellem Encoder (In-App-Vorschau).
    preview_seconds > 0 begrenzt die Länge.
    """
    ff = paths.require_ffmpeg(settings.ffmpeg_dir)
    fps = int(settings.fps) if not preview else min(30, int(settings.fps))
    tm = clip_timemap(clip, transcript, settings)
    duration = tm.duration if not preview_seconds else min(tm.duration, preview_seconds)
    k = 0.5 if preview else 1.0
    ow, oh = int(plan.out_w * k) // 2 * 2, int(plan.out_h * k) // 2 * 2
    work = work_dir or (paths.cache_dir() / "render" / (clip.id + ("_preview" if preview else "")))
    work.mkdir(parents=True, exist_ok=True)
    if tm.cut_count:
        log.info("Schnitt: %d Schnitte, %.1f s entfernt (%.1f s -> %.1f s)", tm.cut_count, tm.removed(),
                 clip.duration, tm.duration)

    # ---- Untertitel + Overlays (ASS)
    style = caption_style_for(clip, settings)
    has_split = any(s.mode == "split" for s in plan.segments)
    words = tm.map_words(clip.caption_words(transcript)) if settings.captions_enabled else []
    hook = (clip.title or "") if settings.hook_overlay else ""
    credit = credit_text(source_credit, settings)
    vf: list[str] = []
    emoji_events = []
    if words or hook or credit:
        ass_path = work / "subs.ass"
        emoji_events = write_ass(ass_path, words, 0.0, tm.duration, style, (ow, oh),
                                 position_override="center" if has_split and style.position == "bottom" else "",
                                 hook_text=hook, hook_seconds=settings.hook_seconds, credit_text=credit)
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

    zooms = zoom_schedule(tm, settings.punch_in)
    scale = decode_scale(plan, k, max(zooms))
    dw = max(2, int(round(plan.src_w * scale / 2)) * 2)
    dh = max(2, int(round(plan.src_h * scale / 2)) * 2)
    scale = dw / plan.src_w
    comp = Compositor(plan, scale, emoji_events, (ow, oh))

    encoder = "x264_preview" if preview else choose_encoder(settings.encoder)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_name(out_path.stem + ".part.mp4")
    job = _EncodeJob(ff, info, clip.start, tm, zooms, duration, fps, (dw, dh), (ow, oh), comp, vf, settings,
                     tmp_out, work, progress, cancel)
    try:
        job.run(encoder)
    except UserError:
        if encoder.startswith("x264"):
            raise
        log.warning("Hardware-Encoder %s fehlgeschlagen - wiederhole mit libx264", encoder)
        if progress:
            progress(0.0, "Hardware-Encoder fehlgeschlagen, nutze Software-Encoder ...")
        job.run("x264")
    tmp_out.replace(out_path)
    log.info("Clip %s: %s", "Vorschau" if preview else "exportiert", out_path)
    return out_path


def _audio_graph(tm: TimeMap, origin: float, duration: float) -> str:
    """Filtergraph, der die behaltenen Audio-Abschnitte mit Mini-Blenden aneinanderhängt."""
    segs = []
    acc = 0.0
    for a, b in tm.segments:
        if acc >= duration:
            break
        b = min(b, a + (duration - acc))
        segs.append((a - origin, b - origin))
        acc += b - a
    n = len(segs)
    parts = []
    if n == 1:
        a, b = segs[0]
        parts.append(f"[1:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[cat]")
    else:
        parts.append("[1:a]asplit=" + str(n) + "".join(f"[s{i}]" for i in range(n)))
        for i, (a, b) in enumerate(segs):
            d = b - a
            parts.append(f"[s{i}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,"
                         f"afade=t=in:d=0.012,afade=t=out:st={max(0.0, d - 0.018):.3f}:d=0.018[c{i}]")
        parts.append("".join(f"[c{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[cat]")
    fade_out = max(0.0, duration - 0.08)
    parts.append(f"[cat]aresample=48000,afade=t=in:d=0.04,afade=t=out:st={fade_out:.3f}:d=0.08[aout]")
    return ";".join(parts)


class _EncodeJob:
    def __init__(self, ff, info, start, tm, zooms, duration, fps, dsize, osize, comp, vf, settings, out, work,
                 progress, cancel):
        self.__dict__.update(ff=ff, info=info, start=start, tm=tm, zooms=zooms, duration=duration, fps=fps,
                             dsize=dsize, osize=osize, comp=comp, vf=vf, settings=settings, out=out, work=work,
                             progress=progress, cancel=cancel)

    def run(self, encoder: str) -> None:
        ff, info, fps, tm, cancel, progress = self.ff, self.info, self.fps, self.tm, self.cancel, self.progress
        duration, out = self.duration, self.out
        ow, oh = self.osize
        src_end = tm.to_src(duration)
        src_span = max(0.05, src_end - self.start + 1.0 / fps)
        cmd = [ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{ow}x{oh}", "-r", str(fps), "-i", "-"]
        graph = f"[0:v]{','.join(self.vf)}[vout]"
        if info.has_audio:
            cmd += ["-ss", f"{self.start:.3f}", "-t", f"{src_span + 0.2:.3f}", "-i", info.path]
            graph += ";" + _audio_graph(tm, self.start, duration)
        cmd += ["-filter_complex", graph, "-map", "[vout]"]
        cmd += [*encoder_args(encoder, self.settings.quality, fps), "-r", str(fps)]
        if info.has_audio:
            cmd += ["-map", "[aout]", "-c:a", "aac", "-b:a", self.settings.audio_bitrate, "-ar", "48000", "-ac", "2"]
        cmd += ["-movflags", "+faststart", "-t", f"{duration:.3f}", str(out.resolve())]

        enc = popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    cwd=str(self.work))
        err = StderrCollector(enc.stderr)
        err.start()
        reader = FrameReader(info.path, self.start, src_span, fps, self.dsize, cancel)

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
        src_iter = iter(reader)
        src_idx = -1
        src_frame = None
        last = None
        try:
            while n < total:
                if cancel and cancel.cancelled:
                    raise Cancelled("Export abgebrochen")
                t_out = n / fps
                t_src = tm.to_src(t_out)
                want = int(round((t_src - self.start) * fps))
                while src_idx < want:  # vorspulen (herausgeschnittene Frames überspringen)
                    nxt = next(src_iter, None)
                    if nxt is None:
                        break
                    src_frame, src_idx = nxt, src_idx + 1
                if src_frame is None:
                    break
                seg_i = tm.segment_index_out(t_out)
                last = self.comp.frame(src_frame, t_src - self.start, t_out, self.zooms[seg_i])
                try:
                    enc.stdin.write(last.tobytes())
                except (BrokenPipeError, OSError):
                    broken = True
                    break
                n += 1
                if progress and n % 5 == 0:
                    progress(min(0.99, n / total), f"Frame {n}/{total}")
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


def write_metadata_txt(clip: Clip, transcript: Transcript, out_txt: Path, language: str,
                       source_credit: str = "", source_url: str = "", final_duration: float | None = None) -> Path:
    de = language.startswith("de")
    words = clip.caption_words(transcript)
    text = " ".join(w.text for w in words)
    alt_titles = _alt_titles(clip, de)
    cut_note = ""
    if final_duration and final_duration < clip.duration - 0.2:
        cut_note = f", {'geschnitten' if de else 'after cuts'}: {final_duration:.1f}s"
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
        f"({clip.duration:.1f}s{cut_note})",
        ("Quelle" if de else "Source") + f": {source_credit or '-'}" + (f"  {source_url}" if source_url else ""),
        "",
        ("Beschreibung (Vorschlag)" if de else "Description (suggestion)") + ":",
        f"{clip.hook or clip.title} {' '.join(clip.hashtags[:5])}"
        + (f"\n\n{'Quelle' if de else 'Source'}: {source_credit}" if source_credit else "")
        + (f" {source_url}" if source_url else ""),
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
