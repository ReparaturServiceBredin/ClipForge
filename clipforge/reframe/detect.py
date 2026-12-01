"""Gesichtserkennung: MediaPipe (Standard), YOLO (optional, ultralytics) oder OpenCV-Haar (Fallback).

Zusätzlich: Mundöffnung pro Gesicht via MediaPipe FaceLandmarker (für Active-Speaker-Erkennung).
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ..config import paths
from ..core.download import download_file
from ..core.jobs import CancelToken, ProgressFn

log = logging.getLogger(__name__)

MP_MODELS = {
    "face_detector": ("blaze_face_short_range.tflite",
                      "https://storage.googleapis.com/mediapipe-models/face_detector/"
                      "blaze_face_short_range/float16/latest/blaze_face_short_range.tflite"),
    "face_landmarker": ("face_landmarker.task",
                        "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                        "face_landmarker/float16/latest/face_landmarker.task"),
}


@dataclass
class Face:
    x: float  # Pixel im Analyse-Frame
    y: float
    w: float
    h: float
    score: float
    mouth: float = -1.0  # Mundöffnung relativ zur Gesichtshöhe, -1 = unbekannt

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def area(self) -> float:
        return self.w * self.h


def mediapipe_model_path(key: str) -> Path:
    return paths.models_dir() / "mediapipe" / MP_MODELS[key][0]


def ensure_mediapipe_models(progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> None:
    for key, (fname, url) in MP_MODELS.items():
        dst = mediapipe_model_path(key)
        if not dst.is_file():
            bundled = paths.assets_dir() / "models" / fname
            if bundled.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(bundled.read_bytes())
                continue
            log.info("Lade MediaPipe-Modell %s ...", fname)
            download_file(url, dst, progress, cancel, label=fname)


def nms(faces: list[Face], iou_thr: float = 0.3) -> list[Face]:
    faces = sorted(faces, key=lambda f: -f.score)
    keep: list[Face] = []
    for f in faces:
        ok = True
        for k in keep:
            ix = max(0.0, min(f.x + f.w, k.x + k.w) - max(f.x, k.x))
            iy = max(0.0, min(f.y + f.h, k.y + k.h) - max(f.y, k.y))
            inter = ix * iy
            if inter / (min(f.area, k.area) + 1e-6) > iou_thr:
                ok = False
                break
        if ok:
            keep.append(f)
    return keep


class Detector:
    name = "base"

    def detect(self, bgr: np.ndarray) -> list[Face]:
        raise NotImplementedError

    def close(self) -> None:
        pass


class MediaPipeDetector(Detector):
    name = "mediapipe"

    def __init__(self, min_conf: float = 0.5):
        import mediapipe as mp
        from mediapipe.tasks import python as mp_tasks
        from mediapipe.tasks.python import vision

        ensure_mediapipe_models()
        self._mp = mp
        # Modell als Buffer laden (robust bei Umlauten im Windows-Pfad)
        buf = mediapipe_model_path("face_detector").read_bytes()
        opts = vision.FaceDetectorOptions(
            base_options=mp_tasks.BaseOptions(model_asset_buffer=buf),
            running_mode=vision.RunningMode.IMAGE, min_detection_confidence=min_conf)
        self._det = vision.FaceDetector.create_from_options(opts)

    def _run(self, rgb: np.ndarray, ox: int, oy: int) -> list[Face]:
        img = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        res = self._det.detect(img)
        out = []
        for d in res.detections:
            b = d.bounding_box
            sc = d.categories[0].score if d.categories else 0.5
            out.append(Face(b.origin_x + ox, b.origin_y + oy, b.width, b.height, float(sc)))
        return out

    def detect(self, bgr: np.ndarray) -> list[Face]:
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        faces = self._run(rgb, 0, 0)
        # Das Short-Range-Modell arbeitet quadratisch -> bei Breitbild zusätzlich Quadrate links/rechts,
        # damit kleinere Gesichter in Totalen nicht verloren gehen.
        if w > h * 1.25:
            faces += self._run(rgb[:, :h], 0, 0)
            faces += self._run(rgb[:, w - h:], w - h, 0)
            if w > h * 1.9:
                mid = (w - h) // 2
                faces += self._run(rgb[:, mid:mid + h], mid, 0)
        elif h > w * 1.25:
            faces += self._run(rgb[:w], 0, 0)
            faces += self._run(rgb[h - w:], 0, h - w)
        return nms(faces)

    def close(self) -> None:
        try:
            self._det.close()
        except Exception:
            pass


class OpenCVDetector(Detector):
    name = "opencv"

    def __init__(self):
        cascade = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        self._cc = cv2.CascadeClassifier(str(cascade))
        if self._cc.empty():
            raise RuntimeError("Haar-Cascade nicht gefunden")

    def detect(self, bgr: np.ndarray) -> list[Face]:
        gray = cv2.equalizeHist(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
        min_side = max(24, int(min(gray.shape) * 0.06))
        rects, _, weights = self._cc.detectMultiScale3(gray, 1.1, 6, minSize=(min_side, min_side),
                                                       outputRejectLevels=True)
        faces = [Face(float(x), float(y), float(w), float(h), float(min(1.0, max(0.3, wt / 10))))
                 for (x, y, w, h), wt in zip(rects, np.ravel(weights) if len(rects) else [])]
        return nms(faces)


class YoloDetector(Detector):
    """Personen-Erkennung mit YOLO (ultralytics). Der Kopf wird im oberen Teil der Box geschätzt."""

    name = "yolo"

    def __init__(self, model: str = "yolov8n.pt"):
        from ultralytics import YOLO  # optionale Abhängigkeit

        weights = paths.models_dir() / "yolo" / model
        weights.parent.mkdir(parents=True, exist_ok=True)
        if not weights.is_file():
            download_file(f"https://github.com/ultralytics/assets/releases/download/v8.2.0/{model}", weights,
                          label=model)
        self._model = YOLO(str(weights))

    def detect(self, bgr: np.ndarray) -> list[Face]:
        res = self._model.predict(bgr, classes=[0], conf=0.4, verbose=False)[0]
        faces = []
        for (x1, y1, x2, y2), conf in zip(res.boxes.xyxy.cpu().numpy(), res.boxes.conf.cpu().numpy()):
            bw, bh = x2 - x1, y2 - y1
            hw = bw * 0.45
            hh = min(bh * 0.25, hw * 1.3)
            cx = (x1 + x2) / 2
            faces.append(Face(float(cx - hw / 2), float(y1 + bh * 0.02), float(hw), float(hh), float(conf)))
        return nms(faces)


class MouthAnalyzer:
    """Misst die Mundöffnung pro Gesicht (FaceLandmarker auf dem Gesichtsausschnitt)."""

    def __init__(self):
        import mediapipe as mp
        from mediapipe.tasks import python as mp_tasks
        from mediapipe.tasks.python import vision

        ensure_mediapipe_models()
        self._mp = mp
        buf = mediapipe_model_path("face_landmarker").read_bytes()
        opts = vision.FaceLandmarkerOptions(
            base_options=mp_tasks.BaseOptions(model_asset_buffer=buf),
            running_mode=vision.RunningMode.IMAGE, num_faces=1,
            min_face_detection_confidence=0.3, min_face_presence_confidence=0.3,
            output_face_blendshapes=True)
        self._lm = vision.FaceLandmarker.create_from_options(opts)

    def measure(self, bgr: np.ndarray, face: Face) -> float:
        H, W = bgr.shape[:2]
        pad = 0.45
        x0 = int(max(0, face.x - face.w * pad))
        y0 = int(max(0, face.y - face.h * pad))
        x1 = int(min(W, face.x + face.w * (1 + pad)))
        y1 = int(min(H, face.y + face.h * (1 + pad)))
        if x1 - x0 < 16 or y1 - y0 < 16:
            return -1.0
        crop = cv2.cvtColor(bgr[y0:y1, x0:x1], cv2.COLOR_BGR2RGB)
        if crop.shape[0] < 160:
            s = 160 / crop.shape[0]
            crop = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        res = self._lm.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB,
                                             data=np.ascontiguousarray(crop)))
        if not res.face_landmarks:
            return -1.0
        if res.face_blendshapes:
            bs = {c.category_name: c.score for c in res.face_blendshapes[0]}
            if "jawOpen" in bs:
                return float(bs["jawOpen"] + 0.5 * bs.get("mouthFunnel", 0.0))
        lm = res.face_landmarks[0]
        face_h = abs(lm[152].y - lm[10].y) + 1e-6
        return float(abs(lm[14].y - lm[13].y) / face_h)

    def close(self) -> None:
        try:
            self._lm.close()
        except Exception:
            pass


_detector_lock = threading.Lock()


def create_detector(kind: str) -> Detector:
    """Erzeugt den gewünschten Detektor, mit Fallback-Kette yolo -> mediapipe -> opencv."""
    order = {"yolo": ["yolo", "mediapipe", "opencv"], "opencv": ["opencv"],
             "mediapipe": ["mediapipe", "opencv"]}.get(kind, ["mediapipe", "opencv"])
    last_exc: Exception | None = None
    with _detector_lock:
        for k in order:
            try:
                det = {"mediapipe": MediaPipeDetector, "opencv": OpenCVDetector, "yolo": YoloDetector}[k]()
                if k != kind:
                    log.warning("Gesichtserkennung '%s' nicht verfügbar - nutze '%s'.", kind, k)
                return det
            except Exception as exc:
                log.info("Detektor %s nicht verfügbar: %s", k, exc)
                last_exc = exc
    raise RuntimeError(f"Keine Gesichtserkennung verfügbar: {last_exc}")


def create_mouth_analyzer() -> MouthAnalyzer | None:
    try:
        return MouthAnalyzer()
    except Exception as exc:
        log.info("Lippen-Analyse nicht verfügbar: %s", exc)
        return None
