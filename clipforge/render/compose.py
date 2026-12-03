"""Frame-Komposition gemäß Reframe-Plan: Track-Crop, Split-Screen, Blur-Hintergrund, Fit + Emojis."""
from __future__ import annotations

import logging
from functools import lru_cache

import cv2
import numpy as np

from ..captions.ass import EmojiEvent
from ..captions.fonts import emoji_font_path
from ..reframe.planner import PlanSegment, ReframePlan

log = logging.getLogger(__name__)


def decode_scale(plan: ReframePlan, out_scale: float = 1.0, zoom: float = 1.0) -> float:
    """Wie stark die Quelle beim Dekodieren verkleinert werden kann, ohne Qualität zu verlieren."""
    k = out_scale * zoom
    needs = [plan.out_w * k / plan.src_w, plan.out_h * k / plan.src_h]
    for seg in plan.segments:
        if seg.mode in ("track", "center"):
            needs += [plan.out_w * k / plan.crop_w, plan.out_h * k / plan.crop_h]
        elif seg.mode == "split" and seg.zoom_h:
            needs.append((plan.out_h * out_scale / 2) / seg.zoom_h)
    return float(min(1.0, max(needs)))


def _crop_resize(img: np.ndarray, cx: float, cy: float, cw: float, ch: float, ow: int, oh: int) -> np.ndarray:
    H, W = img.shape[:2]
    cw, ch = min(cw, W), min(ch, H)
    x0 = int(round(min(max(cx - cw / 2, 0), W - cw)))
    y0 = int(round(min(max(cy - ch / 2, 0), H - ch)))
    crop = img[y0:y0 + int(round(ch)), x0:x0 + int(round(cw))]
    interp = cv2.INTER_AREA if crop.shape[1] > ow else cv2.INTER_CUBIC
    return cv2.resize(crop, (ow, oh), interpolation=interp)


def _cover(img: np.ndarray, ow: int, oh: int) -> np.ndarray:
    H, W = img.shape[:2]
    s = max(ow / W, oh / H)
    return _crop_resize(img, W / 2, H / 2, ow / s, oh / s, ow, oh)


class EmojiRenderer:
    def __init__(self):
        self.font_path = emoji_font_path()
        if not self.font_path:
            log.info("Kein Emoji-Font gefunden - Emojis werden übersprungen.")

    @lru_cache(maxsize=64)
    def image(self, emoji: str, size: int) -> np.ndarray | None:
        if not self.font_path:
            return None
        try:
            from PIL import Image, ImageDraw, ImageFont

            try:
                font = ImageFont.truetype(self.font_path, size)
                native = size
            except OSError:
                font = ImageFont.truetype(self.font_path, 109)  # Bitmap-Emoji-Fonts (CBDT) nur in 109
                native = 109
            canvas = Image.new("RGBA", (native * 2, native * 2), (0, 0, 0, 0))
            ImageDraw.Draw(canvas).text((native // 2, native // 3), emoji, font=font, embedded_color=True)
            bbox = canvas.getbbox()
            if not bbox:
                return None
            canvas = canvas.crop(bbox)
            if native != size:
                s = size / max(canvas.size)
                canvas = canvas.resize((max(1, int(canvas.width * s)), max(1, int(canvas.height * s))),
                                       Image.LANCZOS)
            arr = np.array(canvas)  # RGBA
            return cv2.cvtColor(arr, cv2.COLOR_RGBA2BGRA)
        except Exception as exc:
            log.debug("Emoji-Rendering fehlgeschlagen: %s", exc)
            return None


def _blend(dst: np.ndarray, src_bgra: np.ndarray, cx: int, cy: int) -> None:
    h, w = src_bgra.shape[:2]
    x0, y0 = cx - w // 2, cy - h // 2
    X0, Y0 = max(0, x0), max(0, y0)
    X1, Y1 = min(dst.shape[1], x0 + w), min(dst.shape[0], y0 + h)
    if X1 <= X0 or Y1 <= Y0:
        return
    s = src_bgra[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0]
    a = s[:, :, 3:4].astype(np.float32) / 255.0
    region = dst[Y0:Y1, X0:X1]
    region[:] = (s[:, :, :3] * a + region * (1 - a)).astype(np.uint8)


class Compositor:
    def __init__(self, plan: ReframePlan, scale: float, emojis: list[EmojiEvent] | None = None,
                 out_size: tuple[int, int] | None = None):
        self.plan = plan
        self.s = scale
        self.ow, self.oh = out_size or (plan.out_w, plan.out_h)
        self.emojis = emojis or []
        self.emoji_renderer = EmojiRenderer() if self.emojis else None

    def _track(self, img: np.ndarray, seg: PlanSegment, t: float, zoom: float = 1.0) -> np.ndarray:
        cx, cy = self.plan.center_at(seg, t)
        cw, ch = self.plan.crop_w / zoom, self.plan.crop_h / zoom
        if zoom != 1.0:
            cy -= (self.plan.crop_h - ch) * 0.25  # beim Reinzoomen Gesicht (oberes Drittel) im Bild halten
        return _crop_resize(img, cx * self.s, cy * self.s, cw * self.s, ch * self.s, self.ow, self.oh)

    def _blur(self, img: np.ndarray) -> np.ndarray:
        H, W = img.shape[:2]
        s = max(self.ow / W, self.oh / H)
        # Hintergrund klein rechnen -> Blur ist billig und sehr weich
        tiny = cv2.resize(img, (max(8, int(W * s / 10)), max(8, int(H * s / 10))), interpolation=cv2.INTER_AREA)
        bg = _cover(tiny, self.ow // 10, self.oh // 10)
        bg = cv2.GaussianBlur(bg, (0, 0), 3)
        bg = cv2.resize(bg, (self.ow, self.oh), interpolation=cv2.INTER_LINEAR)
        bg = (bg.astype(np.float32) * 0.55).astype(np.uint8)
        fs = min(self.ow / W, self.oh / H)
        fw, fh = int(W * fs) // 2 * 2, int(H * fs) // 2 * 2
        fg = cv2.resize(img, (fw, fh), interpolation=cv2.INTER_AREA if fs < 1 else cv2.INTER_CUBIC)
        x0 = (self.ow - fw) // 2
        y0 = int((self.oh - fh) * 0.42)
        bg[y0:y0 + fh, x0:x0 + fw] = fg
        return bg

    def _split(self, img: np.ndarray, seg: PlanSegment, t: float) -> np.ndarray:
        half = self.oh // 2
        zh = seg.zoom_h or self.plan.src_h
        zw = zh * self.ow / half
        out = np.empty((self.oh, self.ow, 3), np.uint8)
        c1 = self.plan.center_at(seg, t)
        c2 = self.plan.center_at(seg, t, second=True)
        out[:half] = _crop_resize(img, c1[0] * self.s, c1[1] * self.s, zw * self.s, zh * self.s, self.ow, half)
        out[half:] = _crop_resize(img, c2[0] * self.s, c2[1] * self.s, zw * self.s, zh * self.s, self.ow,
                                  self.oh - half)
        cv2.rectangle(out, (0, half - 3), (self.ow, half + 3), (20, 20, 20), -1)
        return out

    def frame(self, img: np.ndarray, t: float, t_out: float | None = None, zoom: float = 1.0) -> np.ndarray:
        """t = Zeit im Reframe-Plan (Quelle relativ zum Clip-Start), t_out = Zeit im fertigen Clip."""
        t_out = t if t_out is None else t_out
        seg = self.plan.segment_at(t)
        if seg.mode == "fit":
            out = _cover(img, self.ow, self.oh)
        elif seg.mode == "blur":
            out = self._blur(img)
            if zoom != 1.0:
                out = _crop_resize(out, self.ow / 2, self.oh * 0.42, self.ow / zoom, self.oh / zoom, self.ow, self.oh)
        elif seg.mode == "split":
            out = self._split(img, seg, t)
        else:
            out = self._track(img, seg, t, zoom)
        if self.emoji_renderer:
            for ev in self.emojis:
                if ev.start <= t_out < ev.end:
                    pic = self.emoji_renderer.image(ev.emoji, ev.size)
                    if pic is None:
                        continue
                    age = t_out - ev.start
                    k = 0.55 + 0.45 * min(1.0, age / 0.15) + 0.08 * np.sin(min(1.0, age / 0.3) * np.pi)
                    if abs(k - 1.0) > 0.01:
                        pic = cv2.resize(pic, (max(1, int(pic.shape[1] * k)), max(1, int(pic.shape[0] * k))))
                    _blend(out, pic, self.ow // 2, int(ev.y))
        return np.ascontiguousarray(out)
