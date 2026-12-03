"""Orchestrierung: Import -> Transkription -> Highlights -> Reframing -> Export (mit Cache)."""
from __future__ import annotations

import logging
from pathlib import Path

from .analyze import llm as llm_mod
from .analyze.highlights import find_highlights
from .config.settings import Settings
from .core.jobs import NEVER, CancelToken, ProgressFn, Stage, UserError, null_progress
from .core.types import Clip, Transcript
from .ingest import media, youtube
from .project.store import Project, find_project_by_fingerprint, stable_hash
from .reframe.planner import ReframePlan, analyze_clip
from .render.exporter import clip_timemap, render_clip, safe_filename, write_metadata_txt
from .transcribe import hardware, whisper

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, settings: Settings):
        self.settings = settings

    # ------------------------------------------------------------------ Import
    def open_source(self, source: str, progress: ProgressFn | None = None,
                    cancel: CancelToken | None = None, reuse: bool = True) -> Project:
        progress = progress or null_progress
        cancel = cancel or NEVER
        url, meta = "", {}
        if youtube.is_url(source):
            url = source
            path = youtube.download(source, Stage(progress, 0, 0.95, "Download"), cancel, meta=meta)
        else:
            path = Path(source)
        info = media.probe(path)
        progress(0.97, "Berechne Fingerabdruck ...")
        fp = media.file_fingerprint(path)
        if reuse:
            existing = find_project_by_fingerprint(fp)
            if existing:
                existing.source_path = str(Path(path).resolve())
                existing.media = info
                if meta and not existing.source_credit:
                    existing.source_credit = youtube.credit_from_meta(meta)
                    existing.source_url = meta.get("url", url)
                existing.save()
                log.info("Vorhandenes Projekt geöffnet: %s (%d Clips)", existing.name, len(existing.clips))
                progress(1.0, "Projekt geladen")
                return existing
        proj = Project(name=Path(path).stem, source_path=str(Path(path).resolve()), fingerprint=fp, media=info,
                       source_url=meta.get("url", url), source_credit=youtube.credit_from_meta(meta) if meta else "")
        proj.save()
        progress(1.0, "Video importiert")
        return proj

    # ------------------------------------------------------------------ Transkription
    def transcribe(self, project: Project, progress: ProgressFn | None = None,
                   cancel: CancelToken | None = None, force: bool = False) -> Transcript:
        progress = progress or null_progress
        s = self.settings
        model, device, _ = hardware.choose_model(s.whisper_model, s.whisper_device)
        lang = s.language or "auto"
        cache = project.cache
        if not force:
            t = cache.load_transcript(model, lang)
            if t:
                log.info("Transkript aus Cache (%s, %s)", model, t.language)
                project.language, project.transcript_model = t.language, model
                project.state = "transcribed" if project.state == "new" else project.state
                project.save()
                progress(1.0, "Transkript aus Cache geladen")
                return t
        info = project.media or media.probe(project.source_path)
        if not info.has_audio:
            raise UserError("Das Video hat keine Tonspur - ohne Sprache keine Transkription.")
        if not cache.audio.is_file():
            media.extract_audio(info.path, cache.audio, Stage(progress, 0, 0.05, "Audio extrahieren"), cancel,
                                info.duration)
        t = whisper.transcribe(cache.audio, info.duration, s.whisper_model, s.whisper_device, lang,
                               Stage(progress, 0.05, 1.0, "Transkription"), cancel)
        if not t.segments:
            raise UserError("Im Video wurde keine Sprache erkannt.",
                            "Prüfe, ob das Video eine Tonspur mit Sprache hat, oder wähle ein größeres Modell.")
        cache.save_transcript(t, model, lang)
        project.language, project.transcript_model = t.language, model
        project.state = "transcribed"
        project.save()
        return t

    # ------------------------------------------------------------------ Highlights
    def analysis_key(self, transcript: Transcript) -> str:
        s = self.settings
        llm_id = {"ollama": s.ollama_model, "openai": s.openai_model, "anthropic": s.anthropic_model}.get(
            s.llm_provider, "")
        return stable_hash([s.llm_provider, llm_id, s.min_clip_sec, s.max_clip_sec, s.min_clips, s.max_clips,
                            transcript.model, len(transcript.words), round(transcript.duration, 1), 3])

    def analyze(self, project: Project, transcript: Transcript, progress: ProgressFn | None = None,
                cancel: CancelToken | None = None, force: bool = False) -> list[Clip]:
        progress = progress or null_progress
        s = self.settings
        key = self.analysis_key(transcript)
        if not force:
            cached = project.cache.load_analysis(key)
            if cached is not None:
                log.info("Highlights aus Cache (%d Clips)", len(cached))
                project.clips = cached
                project.state = "analyzed"
                project.save()
                progress(1.0, "Highlights aus Cache geladen")
                return cached
        client = llm_mod.make_client(s)
        clips = find_highlights(transcript, client, s.min_clip_sec, s.max_clip_sec, s.min_clips, s.max_clips,
                                Stage(progress, 0, 1.0, "Highlights"), cancel)
        if not clips:
            raise UserError("Es wurden keine geeigneten Clips gefunden.",
                            "Versuche eine kürzere Mindestlänge oder ein anderes KI-Modell.")
        project.cache.save_analysis(key, clips)
        project.clips = clips
        project.state = "analyzed"
        project.save()
        return clips

    # ------------------------------------------------------------------ Reframing
    def plan_key(self, clip: Clip) -> str:
        s = self.settings
        return stable_hash([round(clip.start, 2), round(clip.end, 2), s.aspect, clip.reframe_mode or s.reframe_mode,
                            s.face_detector, s.active_speaker, s.allow_split, s.analysis_fps, s.smoothing, 2])

    def plan(self, project: Project, clip: Clip, progress: ProgressFn | None = None,
             cancel: CancelToken | None = None) -> ReframePlan:
        import json

        s = self.settings
        key = self.plan_key(clip)
        path = project.cache.plan_path(key)
        if path.is_file():
            try:
                return ReframePlan.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except Exception:
                pass
        info = project.media or media.probe(project.source_path)
        plan = analyze_clip(info, clip.start, clip.end, s.output_size, clip.reframe_mode or s.reframe_mode,
                            s.face_detector, s.active_speaker, s.allow_split, s.analysis_fps, s.smoothing,
                            progress, cancel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan.to_dict()), encoding="utf-8")
        return plan

    # ------------------------------------------------------------------ Export
    def output_name(self, project: Project, clip: Clip, index: int) -> str:
        return f"{index:02d}_{safe_filename(clip.title or 'clip', 50)}_{clip.score}"

    def export(self, project: Project, transcript: Transcript, clip: Clip, out_dir: Path | None = None,
               progress: ProgressFn | None = None, cancel: CancelToken | None = None, index: int = 1) -> Path:
        progress = progress or null_progress
        out_dir = Path(out_dir) if out_dir else self.settings.resolved_output_dir() / safe_filename(project.name, 40)
        out_dir.mkdir(parents=True, exist_ok=True)
        info = project.media or media.probe(project.source_path)
        if not Path(info.path).is_file():
            raise UserError("Die Quelldatei des Projekts wurde nicht gefunden.", info.path)
        plan = self.plan(project, clip, Stage(progress, 0, 0.25, "Reframing"), cancel)
        name = self.output_name(project, clip, index)
        out = out_dir / f"{name}.mp4"
        render_clip(info, transcript, clip, plan, self.settings, out, Stage(progress, 0.25, 1.0, "Rendern"), cancel,
                    source_credit=project.source_credit)
        if self.settings.write_txt:
            tm = clip_timemap(clip, transcript, self.settings)
            write_metadata_txt(clip, transcript, out.with_suffix(".txt"), transcript.language,
                               project.source_credit, project.source_url, tm.duration)
        clip.exported_path = str(out)
        project.save()
        return out

    def export_many(self, project: Project, transcript: Transcript, clips: list[Clip], out_dir: Path | None = None,
                    progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> list[Path]:
        progress = progress or null_progress
        outs = []
        order = {c.id: i for i, c in enumerate(sorted(project.clips, key=lambda c: -c.score), 1)}
        for k, clip in enumerate(clips):
            if cancel:
                cancel.check()
            stage = Stage(progress, k / len(clips), (k + 1) / len(clips), f"Clip {k + 1}/{len(clips)}")
            outs.append(self.export(project, transcript, clip, out_dir, stage, cancel, order.get(clip.id, k + 1)))
        return outs

    def preview_key(self, project: Project, clip: Clip) -> str:
        """Ändert sich, sobald sich etwas an Clip oder Look ändert -> Vorschau neu rendern."""
        s = self.settings
        look = [s.aspect, s.caption_preset, s.caption_font, s.caption_max_words, s.caption_position,
                s.caption_emojis, s.caption_uppercase, s.captions_enabled, s.jump_cuts, s.max_pause,
                s.remove_fillers, s.punch_in, s.hook_overlay, s.hook_seconds, s.credit_enabled, s.credit_default]
        return stable_hash([clip.to_dict() | {"score": 0, "exported_path": ""}, project.source_credit, look,
                            self.plan_key(clip)])

    def preview_path(self, project: Project, clip: Clip) -> Path:
        return project.cache.dir / "preview" / f"{clip.id}_{self.preview_key(project, clip)}.mp4"

    def preview(self, project: Project, transcript: Transcript, clip: Clip, seconds: float = 0.0,
                progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> Path:
        """Vorschau des fertigen Clips (9:16, halbe Auflösung, schneller Encoder). Wird gecacht."""
        out = self.preview_path(project, clip)
        if out.is_file() and not seconds:
            return out
        info = project.media or media.probe(project.source_path)
        plan = self.plan(project, clip, Stage(progress, 0, 0.35, "Reframing"), cancel)
        for old in out.parent.glob(f"{clip.id}_*.mp4"):  # veraltete Vorschauen dieses Clips entfernen
            try:
                old.unlink()
            except OSError:
                pass
        return render_clip(info, transcript, clip, plan, self.settings, out, Stage(progress, 0.35, 1.0, "Vorschau"),
                           cancel, preview_seconds=seconds, source_credit=project.source_credit, preview=True)

    def thumbnail(self, project: Project, clip: Clip) -> Path | None:
        p = project.cache.thumb_path(clip.id)
        if p.is_file():
            return p
        return media.save_thumbnail(project.source_path, clip.start + min(1.0, clip.duration / 3), p)
