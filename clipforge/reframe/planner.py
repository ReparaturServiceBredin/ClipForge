"""Reframe-Planung: Analyse eines Clips -> Kamerapfad (Crop-Zentrum pro Zeitpunkt) und Modus-Segmente.

Modi pro Segment:
  track  - Crop folgt der (aktiven) Person, geglättet
  split  - zwei Personen übereinander (Split-Screen), wenn kein klarer Sprecher erkennbar ist
  blur   - ganzes Bild eingepasst, Hintergrund unscharf (kein Gesicht / Screen-Recording)
  center - statischer Center-Crop
  fit    - Quelle hat bereits das Zielformat -> nur skalieren
"""
from __future__ import annotations

import bisect
import logging
import subprocess
from dataclasses import dataclass, field

import numpy as np

from ..config import paths
from ..core.jobs import CancelToken, ProgressFn
from ..core.proc import popen
from ..core.types import MediaInfo
from ..ingest.media import FrameReader
from .detect import Face, create_detector, create_mouth_analyzer
from .smooth import smooth_path

log = logging.getLogger(__name__)

ANALYSIS_WIDTH = 640
MIN_RUN_SEC = 1.5
SWITCH_HOLD_SEC = 1.0
TRACK_GAP_SEC = 1.5


@dataclass
class Track:
    id: int
    cx: float
    cy: float
    w: float
    last_t: float
    mouths: list[tuple[float, float]] = field(default_factory=list)  # (t, mouth)

    def activity(self, t: float, win: float = 0.8) -> float:
        vals = [m for (tt, m) in self.mouths if abs(tt - t) <= win and m >= 0]
        if len(vals) < 3:
            return 0.0
        arr = np.array(vals)
        return float(np.std(arr) + np.mean(np.abs(np.diff(arr))))


@dataclass
class PlanSegment:
    t0: float
    t1: float
    mode: str
    times: list[float] = field(default_factory=list)
    cx: list[float] = field(default_factory=list)
    cy: list[float] = field(default_factory=list)
    cx2: list[float] = field(default_factory=list)
    cy2: list[float] = field(default_factory=list)
    zoom_h: float = 0.0  # Crop-Höhe (Quellpixel) für split

    def to_dict(self) -> dict:
        r = lambda xs: [round(float(v), 2) for v in xs]  # noqa: E731
        return {"t0": round(self.t0, 3), "t1": round(self.t1, 3), "mode": self.mode,
                "times": r(self.times), "cx": r(self.cx), "cy": r(self.cy), "cx2": r(self.cx2),
                "cy2": r(self.cy2), "zoom_h": round(self.zoom_h, 1)}

    @classmethod
    def from_dict(cls, d: dict) -> "PlanSegment":
        return cls(**d)


@dataclass
class ReframePlan:
    src_w: int
    src_h: int
    out_w: int
    out_h: int
    duration: float
    crop_w: float
    crop_h: float
    segments: list[PlanSegment]
    stats: dict = field(default_factory=dict)

    def segment_at(self, t: float) -> PlanSegment:
        starts = [s.t0 for s in self.segments]
        i = max(0, bisect.bisect_right(starts, t) - 1)
        return self.segments[i]

    @staticmethod
    def _interp(seg: PlanSegment, xs: list[float], t: float, default: float) -> float:
        if not xs:
            return default
        if len(xs) == 1:
            return xs[0]
        return float(np.interp(t, seg.times, xs))

    def center_at(self, seg: PlanSegment, t: float, second: bool = False) -> tuple[float, float]:
        xs, ys = (seg.cx2, seg.cy2) if second else (seg.cx, seg.cy)
        return (self._interp(seg, xs, t, self.src_w / 2), self._interp(seg, ys, t, self.src_h / 2))

    def modes_summary(self) -> str:
        acc: dict[str, float] = {}
        for s in self.segments:
            acc[s.mode] = acc.get(s.mode, 0) + s.t1 - s.t0
        return ", ".join(f"{k} {v:.1f}s" for k, v in acc.items())

    def to_dict(self) -> dict:
        return {"src_w": self.src_w, "src_h": self.src_h, "out_w": self.out_w, "out_h": self.out_h,
                "duration": self.duration, "crop_w": self.crop_w, "crop_h": self.crop_h,
                "segments": [s.to_dict() for s in self.segments], "stats": self.stats}

    @classmethod
    def from_dict(cls, d: dict) -> "ReframePlan":
        d = dict(d)
        d["segments"] = [PlanSegment.from_dict(s) for s in d["segments"]]
        return cls(**d)


def crop_size(src_w: int, src_h: int, out_w: int, out_h: int) -> tuple[float, float]:
    """Größter Ausschnitt mit Ziel-Seitenverhältnis innerhalb der Quelle."""
    target = out_w / out_h
    if src_w / src_h > target:
        return src_h * target, float(src_h)
    return float(src_w), src_w / target


# --------------------------------------------------------------------------- Audio-Hinweise
def stereo_balance(src: str, start: float, duration: float, times: np.ndarray, win: float = 0.4,
                   channels: int = 2) -> tuple[np.ndarray, np.ndarray]:
    """Gibt pro Zeitpunkt (Lautstärke, Links/Rechts-Balance -1..1) zurück."""
    sr = 8000
    ch = 2 if channels >= 2 else 1
    cmd = [paths.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
           "-i", src, "-t", f"{duration:.3f}", "-vn", "-ac", str(ch), "-ar", str(sr), "-f", "s16le", "-"]
    try:
        p = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        raw, _ = p.communicate(timeout=300)
    except Exception as exc:
        log.debug("Audioanalyse fehlgeschlagen: %s", exc)
        return np.zeros(len(times)), np.zeros(len(times))
    data = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if data.size == 0:
        return np.zeros(len(times)), np.zeros(len(times))
    data = data.reshape(-1, ch)
    energy = np.zeros(len(times))
    balance = np.zeros(len(times))
    half = int(win * sr / 2)
    for i, t in enumerate(times):
        c = int(t * sr)
        seg = data[max(0, c - half):c + half]
        if len(seg) == 0:
            continue
        rms = np.sqrt(np.mean(seg ** 2, axis=0) + 1e-12)
        energy[i] = float(np.mean(rms))
        if ch == 2:
            balance[i] = float((rms[0] - rms[1]) / (rms[0] + rms[1] + 1e-9))
    return energy, balance


# --------------------------------------------------------------------------- Analyse
def _associate(tracks: list[Track], faces: list[Face], t: float, aw: int, next_id: list[int]) -> list[int]:
    ids: list[int] = []
    used: set[int] = set()
    for f in sorted(faces, key=lambda f: -f.area):
        best, best_d = None, 1e9
        for tr in tracks:
            if tr.id in used or t - tr.last_t > TRACK_GAP_SEC:
                continue
            d = np.hypot(f.cx - tr.cx, f.cy - tr.cy) / aw
            size_ratio = max(f.w, tr.w) / max(1e-6, min(f.w, tr.w))
            if d < 0.15 and size_ratio < 1.8 and d < best_d:
                best, best_d = tr, d
        if best is None:
            best = Track(next_id[0], f.cx, f.cy, f.w, t)
            next_id[0] += 1
            tracks.append(best)
        best.cx, best.cy, best.w, best.last_t = f.cx, f.cy, f.w, t
        if f.mouth >= 0:
            best.mouths.append((t, f.mouth))
        used.add(best.id)
        ids.append(best.id)
    # IDs in der ursprünglichen Reihenfolge der faces zurückgeben
    order = sorted(range(len(faces)), key=lambda i: -faces[i].area)
    out = [0] * len(faces)
    for k, i in enumerate(order):
        out[i] = ids[k]
    return out


def _runs(labels: list[str]) -> list[tuple[int, int, str]]:
    runs = []
    i = 0
    while i < len(labels):
        j = i
        while j + 1 < len(labels) and labels[j + 1] == labels[i]:
            j += 1
        runs.append((i, j, labels[i]))
        i = j + 1
    return runs


def _merge_short_runs(labels: list[str], min_len: int) -> list[str]:
    labels = list(labels)
    for _ in range(3):
        runs = _runs(labels)
        if len(runs) <= 1:
            break
        changed = False
        for k, (a, b, lab) in enumerate(runs):
            if b - a + 1 < min_len:
                repl = runs[k - 1][2] if k > 0 else runs[k + 1][2]
                for i in range(a, b + 1):
                    labels[i] = repl
                changed = True
        if not changed:
            break
    return labels


def analyze_clip(info: MediaInfo, start: float, end: float, out_size: tuple[int, int], mode: str = "auto",
                 detector_kind: str = "mediapipe", active_speaker: bool = True, allow_split: bool = True,
                 analysis_fps: float = 6.0, smoothing: float = 0.5,
                 progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> ReframePlan:
    src_w, src_h = info.display_size
    out_w, out_h = out_size
    duration = max(0.1, end - start)
    cw, ch = crop_size(src_w, src_h, out_w, out_h)
    base = dict(src_w=src_w, src_h=src_h, out_w=out_w, out_h=out_h, duration=duration, crop_w=cw, crop_h=ch)

    src_ratio, out_ratio = src_w / src_h, out_w / out_h
    if abs(src_ratio - out_ratio) / out_ratio < 0.04:
        return ReframePlan(**base, segments=[PlanSegment(0, duration, "fit")], stats={"reason": "gleiches Format"})
    if src_ratio < out_ratio and mode in ("auto", "track", "split"):
        # Hochkant-Quelle -> Querformat-Ziel: einpassen mit Blur-Hintergrund
        return ReframePlan(**base, segments=[PlanSegment(0, duration, "blur")], stats={"reason": "Hochkant-Quelle"})
    if mode in ("blur", "center"):
        seg = PlanSegment(0, duration, mode, [0.0], [src_w / 2], [src_h / 2])
        return ReframePlan(**base, segments=[seg], stats={"reason": "manuell"})

    aw = min(ANALYSIS_WIDTH, src_w)
    ah = int(round(aw * src_h / src_w / 2) * 2)
    sx, sy = src_w / aw, src_h / ah
    detector = create_detector(detector_kind)
    mouth = create_mouth_analyzer() if active_speaker else None

    samples: list[tuple[float, list[Face], list[int]]] = []
    tracks: list[Track] = []
    next_id = [1]
    n_expected = max(1, int(duration * analysis_fps))
    try:
        reader = FrameReader(info.path, start, duration, analysis_fps, (aw, ah), cancel)
        for i, frame in enumerate(reader):
            if cancel:
                cancel.check()
            t = i / analysis_fps
            faces = [f for f in detector.detect(frame) if f.score >= 0.5 and f.h >= ah * 0.05]
            faces = sorted(faces, key=lambda f: -f.area)[:4]
            # Winzige Gesichter neben einem dominanten ignorieren (Publikum, Poster ...)
            if faces:
                faces = [f for f in faces if f.area >= faces[0].area * 0.18]
            if mouth is not None and len(faces) >= 2:
                for f in faces:
                    f.mouth = mouth.measure(frame, f)
            ids = _associate(tracks, faces, t, aw, next_id)
            samples.append((t, faces, ids))
            if progress:
                progress(min(0.99, (i + 1) / n_expected), "Analysiere Gesichter")
    finally:
        detector.close()
        if mouth is not None:
            mouth.close()

    if not samples:
        return ReframePlan(**base, segments=[PlanSegment(0, duration, "blur")], stats={"reason": "keine Frames"})

    times = np.array([s[0] for s in samples])
    n = len(samples)
    coverage = sum(1 for s in samples if s[1]) / n
    multi = sum(1 for s in samples if len(s[1]) >= 2) / n
    track_by_id = {t.id: t for t in tracks}
    energy, balance = (stereo_balance(info.path, start, duration, times, channels=info.audio_channels)
                       if info.has_audio else (np.zeros(n), np.zeros(n)))
    speech_thr = max(0.01, float(np.percentile(energy, 60)) * 0.3) if n else 0.01

    if coverage < 0.25:
        log.info("Kaum Gesichter (%.0f %%) -> Blur-Hintergrund", coverage * 100)
        return ReframePlan(**base, segments=[PlanSegment(0, duration, "blur")],
                           stats={"coverage": coverage, "reason": "keine Gesichter"})

    # ---- Ziel pro Sample bestimmen
    raw_target: list[int | None] = []
    ambiguous: list[bool] = []
    group: list[bool] = []
    for k, (t, faces, ids) in enumerate(samples):
        if not faces:
            raw_target.append(None)
            ambiguous.append(False)
            group.append(False)
            continue
        if len(faces) == 1:
            raw_target.append(ids[0])
            ambiguous.append(False)
            group.append(False)
            continue
        # Passen alle Gesichter in einen Crop? -> Gruppenbild statt Split
        xs = [f.cx * sx for f in faces[:2]]
        fits = (max(xs) - min(xs)) + faces[0].w * sx * 1.2 < cw
        acts = sorted(((track_by_id[i].activity(t), i) for i in ids), reverse=True)
        clear = acts[0][0] > 0.02 and acts[0][0] > 1.4 * acts[1][0]
        if clear:
            raw_target.append(acts[0][1])
            ambiguous.append(False)
        elif abs(balance[k]) > 0.25 and energy[k] > speech_thr:
            side_left = balance[k] > 0
            pick = min(zip(faces, ids), key=lambda p: p[0].cx if side_left else -p[0].cx)[1]
            raw_target.append(pick)
            ambiguous.append(False)
        else:
            prev = raw_target[-1] if raw_target else None
            raw_target.append(prev if prev in ids else ids[int(np.argmax([f.area for f in faces]))])
            ambiguous.append(True)
        group.append(fits)

    # Hysterese: Sprecherwechsel erst, wenn der neue Sprecher SWITCH_HOLD_SEC lang dominiert
    hold = max(1, int(SWITCH_HOLD_SEC * analysis_fps))
    target: list[int | None] = []
    cur: int | None = None
    for k, cand in enumerate(raw_target):
        if cand is None:
            target.append(cur)
            continue
        if cur is None:
            cur = cand
        elif cand != cur:
            window = raw_target[k:k + hold]
            visible_cur = cur in samples[k][2]
            if all(w == cand for w in window) or not visible_cur:
                # Nur wechseln, wenn der Wechsel bei Sprechpause nicht nur Rauschen ist
                if energy[k] > speech_thr * 0.5 or not visible_cur:
                    cur = cand
        target.append(cur)

    # ---- Modus pro Sample
    labels: list[str] = []
    for k, (t, faces, ids) in enumerate(samples):
        if mode == "split" and len(faces) >= 2:
            labels.append("split")
        elif mode == "auto" and allow_split and ambiguous[k] and len(faces) >= 2 and not group[k]:
            labels.append("split")
        elif mode == "auto" and not faces and target[k] is None:
            labels.append("blur")
        else:
            labels.append("track")
    labels = _merge_short_runs(labels, max(1, int(MIN_RUN_SEC * analysis_fps)))

    # Speaker-Wechsel innerhalb von track = harter Schnitt -> eigenes Segment
    seg_bounds: list[tuple[int, int, str]] = []
    for a, b, lab in _runs(labels):
        if lab != "track":
            seg_bounds.append((a, b, lab))
            continue
        s0 = a
        for k in range(a + 1, b + 1):
            if target[k] != target[k - 1] and target[k] is not None and target[k - 1] is not None:
                seg_bounds.append((s0, k - 1, lab))
                s0 = k
        seg_bounds.append((s0, b, lab))

    segments: list[PlanSegment] = []
    for idx, (a, b, lab) in enumerate(seg_bounds):
        t0 = 0.0 if idx == 0 else float(times[a])
        t1 = duration if idx == len(seg_bounds) - 1 else float(times[seg_bounds[idx + 1][0]])
        ts = times[a:b + 1]
        seg = PlanSegment(t0, t1, lab, times=[float(x) for x in ts])
        if lab == "track":
            px, py = [], []
            for k in range(a, b + 1):
                faces, ids = samples[k][1], samples[k][2]
                if group[k] and len(faces) >= 2:
                    fx = np.mean([f.cx for f in faces[:2]])
                    fy = np.mean([f.cy for f in faces[:2]])
                    px.append(fx * sx)
                    py.append(fy * sy)
                elif target[k] in ids:
                    f = faces[ids.index(target[k])]
                    px.append(f.cx * sx)
                    py.append(f.cy * sy)
                else:
                    px.append(np.nan)
                    py.append(np.nan)
            px_a = np.array(px, dtype=float)
            py_a = np.array(py, dtype=float)
            if np.all(np.isnan(px_a)):
                px_a[:] = src_w / 2
                py_a[:] = src_h / 2
            # Gesicht im oberen Drittel platzieren (nur relevant, wenn auch vertikal gecroppt wird)
            py_a = py_a + ch * 0.12
            sm_x = smooth_path(ts, px_a, smoothing, src_w)
            sm_y = smooth_path(ts, py_a, smoothing, src_h)
            seg.cx = list(np.clip(sm_x, cw / 2, src_w - cw / 2))
            seg.cy = list(np.clip(sm_y, ch / 2, src_h - ch / 2))
        elif lab == "split":
            # Die zwei größten Tracks in diesem Abschnitt; links -> oben
            counts: dict[int, float] = {}
            for k in range(a, b + 1):
                for f, i in zip(samples[k][1], samples[k][2]):
                    counts[i] = counts.get(i, 0) + f.area
            top2 = sorted(counts, key=lambda i: -counts[i])[:2]
            if len(top2) < 2:
                seg.mode = "track"
                top2 = top2 * 2
            lists: dict[int, tuple[list, list, list]] = {i: ([], [], []) for i in top2}
            for k in range(a, b + 1):
                pos = {i: f for f, i in zip(samples[k][1], samples[k][2])}
                for i in top2:
                    f = pos.get(i)
                    lists[i][0].append(f.cx * sx if f else np.nan)
                    lists[i][1].append(f.cy * sy if f else np.nan)
                    if f:
                        lists[i][2].append(f.h * sy)
            ordered = sorted(top2, key=lambda i: np.nanmean(lists[i][0]) if not np.all(np.isnan(lists[i][0])) else 0)
            half_ratio = out_w / (out_h / 2)
            face_h = np.median([h for i in top2 for h in lists[i][2]] or [src_h / 4])
            zh = float(min(src_h, max(face_h * 3.2, src_h * 0.45)))
            zw = zh * half_ratio
            if zw > src_w:
                zw, zh = float(src_w), src_w / half_ratio
            seg.zoom_h = zh
            for which, i in enumerate(ordered):
                xs_ = np.array(lists[i][0], dtype=float)
                ys_ = np.array(lists[i][1], dtype=float) + zh * 0.1
                if np.all(np.isnan(xs_)):
                    xs_[:] = src_w * (0.25 if which == 0 else 0.75)
                    ys_[:] = src_h / 2
                smx = np.clip(smooth_path(ts, xs_, max(smoothing, 0.6), src_w), zw / 2, src_w - zw / 2)
                smy = np.clip(smooth_path(ts, ys_, max(smoothing, 0.6), src_h), zh / 2, src_h - zh / 2)
                if which == 0:
                    seg.cx, seg.cy = list(smx), list(smy)
                else:
                    seg.cx2, seg.cy2 = list(smx), list(smy)
        segments.append(seg)

    stats = {"coverage": round(coverage, 2), "multi_face": round(multi, 2), "tracks": len(tracks),
             "samples": n}
    plan = ReframePlan(**base, segments=segments, stats=stats)
    log.info("Reframe-Plan %.1f-%.1fs: %s (Gesichter %.0f %%, mehrere %.0f %%)", start, end,
             plan.modes_summary(), coverage * 100, multi * 100)
    if progress:
        progress(1.0, "Reframing geplant")
    return plan
