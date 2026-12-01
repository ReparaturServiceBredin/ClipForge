"""Integrationstest: synthetisches Video -> Reframe-Plan -> Render mit Untertiteln (braucht FFmpeg)."""
from __future__ import annotations

import subprocess

import pytest

from clipforge.config import paths
from clipforge.config.settings import Settings
from clipforge.core.jobs import CancelToken, Cancelled
from clipforge.core.types import Clip, Segment, Transcript, Word
from clipforge.ingest import media
from clipforge.reframe.planner import PlanSegment, ReframePlan, analyze_clip
from clipforge.render.exporter import render_clip, write_metadata_txt

pytestmark = pytest.mark.skipif(not paths.ffmpeg_path(), reason="FFmpeg nicht installiert")


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    d = tmp_path_factory.mktemp("vid")
    out = d / "test.mp4"
    subprocess.run([paths.ffmpeg_path(), "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=1280x720:rate=25:duration=6", "-f", "lavfi", "-i",
                    "sine=frequency=330:duration=6", "-ac", "2", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out)], check=True)
    return out


def transcript() -> Transcript:
    words = [Word(w, 0.3 + i * 0.4, 0.3 + i * 0.4 + 0.35) for i, w in
             enumerate("Das ist ein Test für animierte Untertitel mit Geld und Erfolg".split())]
    return Transcript("de", 6.0, [Segment(words[0].start, words[-1].end, "", words)])


def test_probe(sample):
    info = media.probe(sample)
    assert (info.width, info.height) == (1280, 720)
    assert info.has_audio and abs(info.duration - 6) < 0.2
    assert len(media.file_fingerprint(sample)) == 16


@pytest.mark.parametrize("aspect,preset,mode", [("9:16", "Hormozi", "center"), ("1:1", "OpusClip", "blur"),
                                                 ("16:9", "Karaoke", "auto")])
def test_render(sample, tmp_path, aspect, preset, mode):
    info = media.probe(sample)
    s = Settings(aspect=aspect, caption_preset=preset, reframe_mode=mode, caption_emojis=True, face_detector="opencv")
    s.validate()
    clip = Clip(0.5, 4.5, "Test")
    plan = analyze_clip(info, clip.start, clip.end, s.output_size, mode, "opencv")
    out = tmp_path / "out.mp4"
    render_clip(info, transcript(), clip, plan, s, out, work_dir=tmp_path / "work")
    got = media.probe(out)
    assert (got.width, got.height) == s.output_size
    assert abs(got.duration - 4.0) < 0.25
    assert got.has_audio
    txt = write_metadata_txt(clip, transcript(), tmp_path / "out.txt", "de")
    assert "TITEL" in txt.read_text(encoding="utf-8")


def test_render_track_and_split_plan(sample, tmp_path):
    info = media.probe(sample)
    s = Settings()
    plan = ReframePlan(1280, 720, 1080, 1920, 3.0, 405, 720, [
        PlanSegment(0, 1.5, "track", [0, 1.5], [300, 900], [360, 360]),
        PlanSegment(1.5, 3.0, "split", [1.5, 3.0], [320, 320], [360, 360], [960, 960], [360, 360], zoom_h=400),
    ])
    out = tmp_path / "ts.mp4"
    render_clip(info, transcript(), Clip(0, 3), plan, s, out, work_dir=tmp_path / "w")
    assert media.probe(out).height == 1920


def test_render_cancel(sample, tmp_path):
    info = media.probe(sample)
    s = Settings(captions_enabled=False)
    plan = ReframePlan(1280, 720, 1080, 1920, 5, 405, 720, [PlanSegment(0, 5, "center", [0], [640], [360])])
    tok = CancelToken()
    calls = []

    def prog(f, m):
        calls.append(f)
        if f > 0.2:
            tok.cancel()

    with pytest.raises(Cancelled):
        render_clip(info, transcript(), Clip(0, 5), plan, s, tmp_path / "c.mp4", prog, tok, work_dir=tmp_path / "w")
    assert not (tmp_path / "c.mp4").exists()
