"""Kommandozeile: Video rein, Clips raus.

Beispiele:
    clipforge process video.mp4
    clipforge process "https://youtu.be/..." --aspect 9:16 --preset Hormozi --limit 5
    clipforge process talk.mp4 --llm heuristic --min 20 --max 60 --out D:/Clips
    clipforge check
    clipforge setup --whisper small --ollama-model qwen2.5:7b
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from . import __version__
from .config.logging_setup import log_file_path, setup_logging
from .config.settings import ASPECTS, ENCODERS, LLM_PROVIDERS, REFRAME_MODES, WHISPER_MODELS, load_settings
from .core.jobs import Cancelled, CancelToken, UserError

log = logging.getLogger("clipforge.cli")


class ConsoleProgress:
    def __init__(self) -> None:
        self.last = ""
        self.tty = sys.stderr.isatty() if sys.stderr else False

    def __call__(self, f: float, msg: str) -> None:
        bar = ""
        if f >= 0:
            n = int(f * 30)
            bar = f"[{'#' * n}{'.' * (30 - n)}] {f * 100:5.1f}% "
        line = f"{bar}{msg}"[:110]
        if self.tty:
            sys.stderr.write("\r" + line.ljust(110))
            sys.stderr.flush()
        elif line != self.last and (f < 0 or int(f * 100) % 10 == 0):
            print(line, file=sys.stderr)
        self.last = line

    def done(self) -> None:
        if self.tty:
            sys.stderr.write("\n")


def _apply_overrides(s, a) -> None:
    mapping = {"model": "whisper_model", "device": "whisper_device", "lang": "language", "llm": "llm_provider",
               "ollama_model": "ollama_model", "min": "min_clip_sec", "max": "max_clip_sec",
               "min_clips": "min_clips", "max_clips": "max_clips", "aspect": "aspect", "reframe": "reframe_mode",
               "detector": "face_detector", "preset": "caption_preset", "fps": "fps", "encoder": "encoder",
               "quality": "quality"}
    for arg, attr in mapping.items():
        v = getattr(a, arg, None)
        if v is not None:
            setattr(s, attr, v)
    if getattr(a, "no_captions", False):
        s.captions_enabled = False
    if getattr(a, "emojis", False):
        s.caption_emojis = True
    if getattr(a, "no_cuts", False):
        s.jump_cuts = False
    if getattr(a, "no_zoom", False):
        s.punch_in = False
    if getattr(a, "no_hook", False):
        s.hook_overlay = False
    if getattr(a, "max_pause", None) is not None:
        s.max_pause = a.max_pause
    s.validate()


def cmd_process(a) -> int:
    from .pipeline import Pipeline

    s = load_settings()
    _apply_overrides(s, a)
    pipe = Pipeline(s)
    cancel = CancelToken()
    prog = ConsoleProgress()
    t0 = time.time()
    try:
        print(f"ClipForge {__version__} - {a.input}", file=sys.stderr)
        project = pipe.open_source(a.input, prog, cancel, reuse=not a.force)
        prog.done()
        if a.credit is not None:
            project.source_credit = a.credit
            project.save()
        transcript = pipe.transcribe(project, prog, cancel, force=a.force)
        prog.done()
        print(f"Transkript: {len(transcript.words)} Wörter, Sprache {transcript.language}", file=sys.stderr)
        clips = pipe.analyze(project, transcript, prog, cancel, force=a.force or a.reanalyze)
        prog.done()
        clips = sorted(clips, key=lambda c: -c.score)
        print(f"\n{len(clips)} Clips gefunden:", file=sys.stderr)
        for i, c in enumerate(clips, 1):
            print(f"  {i:2d}. [{c.score:3d}] {c.start:7.1f}s - {c.end:7.1f}s ({c.duration:4.1f}s)  {c.title}",
                  file=sys.stderr)
        if a.analyze_only:
            return 0
        chosen = clips[: a.limit] if a.limit else clips
        outs = pipe.export_many(project, transcript, chosen, a.out, prog, cancel)
        prog.done()
        print(f"\n{len(outs)} Clips exportiert in {time.time() - t0:.0f}s:", file=sys.stderr)
        for o in outs:
            print(str(o))
        return 0
    except KeyboardInterrupt:
        cancel.cancel()
        print("\nAbgebrochen.", file=sys.stderr)
        return 130
    except Cancelled:
        print("\nAbgebrochen.", file=sys.stderr)
        return 130
    except UserError as exc:
        prog.done()
        print(f"\nFehler: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover
        prog.done()
        log.exception("Unerwarteter Fehler")
        print(f"\nUnerwarteter Fehler: {exc}\nDetails im Log: {log_file_path()}", file=sys.stderr)
        return 1


def cmd_check(_a) -> int:
    from .analyze.llm import ollama_status
    from .config import paths
    from .render.encoders import available_encoders
    from .transcribe import hardware, models

    s = load_settings()
    ok = True
    ff = paths.ffmpeg_path(s.ffmpeg_dir)
    print(f"FFmpeg:          {ff or 'NICHT GEFUNDEN'}")
    ok &= bool(ff)
    print(f"FFprobe:         {paths.ffprobe_path(s.ffmpeg_dir) or 'NICHT GEFUNDEN'}")
    if ff:
        print(f"Encoder:         {', '.join(available_encoders())}")
    hw = hardware.detect()
    print(f"Hardware:        {hw.summary()}")
    m, d, c = hardware.choose_model(s.whisper_model, s.whisper_device)
    print(f"Whisper:         {m} auf {d} ({c}) - {'heruntergeladen' if models.is_downloaded(m) else 'noch nicht geladen'}")
    st = ollama_status(s.ollama_url)
    print(f"Ollama:          installiert={st['installed']} läuft={st['running']} Version={st['version'] or '-'}")
    if st["running"]:
        print(f"Ollama-Modelle:  {', '.join(st['models']) or '-'} (benötigt: {s.ollama_model})")
    try:
        from .reframe.detect import create_detector

        det = create_detector(s.face_detector)
        print(f"Gesichtserkennung: {det.name}")
        det.close()
    except Exception as exc:
        print(f"Gesichtserkennung: FEHLER {exc}")
        ok = False
    print(f"Einstellungen:   {paths.settings_file()}")
    print(f"Log:             {log_file_path()}")
    return 0 if ok else 1


def cmd_setup(a) -> int:
    from .analyze.llm import ollama_status, pull_ollama_model
    from .reframe.detect import ensure_mediapipe_models
    from .transcribe import hardware, models

    s = load_settings()
    prog = ConsoleProgress()
    m = a.whisper or hardware.choose_model(s.whisper_model, s.whisper_device)[0]
    models.ensure_model(m, prog)
    prog.done()
    ensure_mediapipe_models(prog)
    prog.done()
    if not a.skip_ollama:
        st = ollama_status(s.ollama_url)
        if st["running"]:
            pull_ollama_model(s.ollama_url, a.ollama_model or s.ollama_model, prog)
            prog.done()
        else:
            print("Ollama läuft nicht - Modell-Download übersprungen. Download: https://ollama.com/download")
    print("Setup abgeschlossen.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="clipforge", description="ClipForge - lange Videos zu viralen Kurzclips")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("process", help="Video verarbeiten und Clips exportieren")
    pr.add_argument("input", help="Videodatei oder YouTube-URL")
    pr.add_argument("-o", "--out", help="Ausgabeordner")
    pr.add_argument("--limit", type=int, help="nur die besten N Clips exportieren")
    pr.add_argument("--analyze-only", action="store_true", help="nur analysieren, nicht rendern")
    pr.add_argument("--force", action="store_true", help="Cache ignorieren")
    pr.add_argument("--reanalyze", action="store_true", help="Highlight-Analyse neu ausführen")
    pr.add_argument("--model", choices=WHISPER_MODELS)
    pr.add_argument("--device", choices=["auto", "cuda", "cpu"])
    pr.add_argument("--lang", help="Sprache (auto, de, en, ...)")
    pr.add_argument("--llm", choices=LLM_PROVIDERS)
    pr.add_argument("--ollama-model")
    pr.add_argument("--min", type=float, help="min. Cliplänge (s)")
    pr.add_argument("--max", type=float, help="max. Cliplänge (s)")
    pr.add_argument("--min-clips", type=int)
    pr.add_argument("--max-clips", type=int)
    pr.add_argument("--aspect", choices=list(ASPECTS))
    pr.add_argument("--reframe", choices=REFRAME_MODES)
    pr.add_argument("--detector", choices=["mediapipe", "yolo", "opencv"])
    pr.add_argument("--preset", help="Untertitel-Preset (Hormozi, OpusClip, Beast, Karaoke, Neon, Minimal)")
    pr.add_argument("--emojis", action="store_true")
    pr.add_argument("--no-captions", action="store_true")
    pr.add_argument("--no-cuts", action="store_true", help="Sprechpausen/Füllwörter nicht herausschneiden")
    pr.add_argument("--max-pause", type=float, help="Pausen länger als N Sekunden schneiden (Standard 0.4)")
    pr.add_argument("--no-zoom", action="store_true", help="keine Zoom-Sprünge an Schnitten")
    pr.add_argument("--no-hook", action="store_true", help="keinen Hook-Titel am Anfang einblenden")
    pr.add_argument("--credit", help='Quellenangabe im Video, z. B. "YouTube · Kanalname" ("" = keine)')
    pr.add_argument("--fps", type=int, choices=[24, 25, 30, 50, 60])
    pr.add_argument("--encoder", choices=ENCODERS)
    pr.add_argument("--quality", type=int, help="14 (beste) - 35; Standard 20")
    pr.set_defaults(func=cmd_process)

    ch = sub.add_parser("check", help="Systemprüfung (FFmpeg, GPU, Ollama, Modelle)")
    ch.set_defaults(func=cmd_check)

    st = sub.add_parser("setup", help="Modelle herunterladen (Whisper, MediaPipe, Ollama)")
    st.add_argument("--whisper", choices=WHISPER_MODELS[1:])
    st.add_argument("--ollama-model")
    st.add_argument("--skip-ollama", action="store_true")
    st.set_defaults(func=cmd_setup)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(logging.DEBUG if args.verbose else logging.WARNING)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
