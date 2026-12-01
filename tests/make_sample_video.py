"""Erzeugt ein Testvideo für die Pipeline.

Mit Foto (--face) und Piper-Stimme (--voice) entsteht ein realistisches Video:
Das Gesicht wandert durchs 16:9-Bild (testet das Tracking), in der Mitte gibt es eine
Passage mit zwei Personen (testet Split/Active-Speaker). Ohne diese Assets wird ein
Testbild mit Sinuston erzeugt (reicht für Render-/Untertitel-Tests).

    python tests/make_sample_video.py out.mp4 --face portrait.jpg --voice de_DE-thorsten-medium.onnx --lang de
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np

TEXT_DE = [
    "Hallo und herzlich willkommen zu dieser Folge. Heute geht es um eine Frage, die mir fast jeden Tag gestellt wird.",
    "Wie schafft man es eigentlich, jeden Morgen motiviert aufzustehen?",
    "Die ehrliche Antwort wird dich überraschen. Motivation ist völlig überbewertet.",
    "Ich habe drei Jahre lang jeden Tag auf Motivation gewartet. Und weißt du, was passiert ist? Gar nichts.",
    "Erst als ich angefangen habe, feste Gewohnheiten aufzubauen, hat sich mein Leben verändert.",
    "Der wichtigste Trick ist ganz einfach. Mach die erste Aufgabe des Tages so klein, dass du gar nicht scheitern kannst.",
    "Zwei Minuten. Mehr nicht. Ein Glas Wasser trinken, das Bett machen, eine Seite lesen.",
    "Das klingt lächerlich, aber genau das ist der Punkt. Dein Gehirn liebt kleine Erfolge.",
    "Kommen wir zum zweiten Thema. Geld. Die meisten Menschen sparen falsch.",
    "Sie sparen das, was am Ende des Monats übrig bleibt. Und am Ende des Monats bleibt nie etwas übrig.",
    "Dreh es um. Zahl dich zuerst selbst. Zehn Prozent gehen am Monatsanfang automatisch auf ein separates Konto.",
    "Nach einem Jahr wirst du nicht glauben, wie viel sich angesammelt hat. Das ist kein Geheimnis, das ist Mathematik.",
    "Und jetzt der wichtigste Punkt von allen. Hör auf, dich mit anderen zu vergleichen.",
    "Social Media zeigt dir nur die Highlights der anderen. Du vergleichst dein ganzes Leben mit ihren besten zehn Sekunden.",
    "Das ist der schnellste Weg, unglücklich zu werden. Vergleiche dich nur mit der Person, die du gestern warst.",
    "Wenn du nur eine Sache aus diesem Video mitnimmst, dann diese. Kleine Schritte jeden Tag schlagen große Pläne, die nie umgesetzt werden.",
    "Danke fürs Zuschauen. Schreib mir in die Kommentare, welcher Tipp für dich der wichtigste war.",
]
TEXT_EN = [
    "Here is the one thing nobody tells you about starting a business.",
    "You will fail. Probably more than once. And that is exactly what you want.",
    "Every failure is data. The founders who win are not the smartest ones, they are the ones who keep collecting data.",
    "So stop waiting for the perfect idea. Launch something small this week and see what happens.",
]


def tts(lines: list[str], voice: str, out_wav: Path) -> None:
    from piper import PiperVoice
    from piper.config import SynthesisConfig

    v = PiperVoice.load(voice)
    sr = v.config.sample_rate
    pause = np.zeros(int(sr * 0.6), np.int16)
    chunks = []
    for line in lines:
        audio = b"".join(c.audio_int16_bytes for c in v.synthesize(line, syn_config=SynthesisConfig(length_scale=1.0)))
        chunks += [np.frombuffer(audio, np.int16), pause]
    data = np.concatenate(chunks)
    with wave.open(str(out_wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data.tobytes())


def wav_duration(p: Path) -> float:
    with wave.open(str(p)) as w:
        return w.getnframes() / w.getframerate()


def _paste(canvas: np.ndarray, img: np.ndarray, cx: int, cy: int) -> None:
    h, w = img.shape[:2]
    x0, y0 = cx - w // 2, cy - h // 2
    x1, y1 = max(0, x0), max(0, y0)
    x2, y2 = min(canvas.shape[1], x0 + w), min(canvas.shape[0], y0 + h)
    if x2 > x1 and y2 > y1:
        canvas[y1:y2, x1:x2] = img[y1 - y0:y2 - y0, x1 - x0:x2 - x0]


def render(out: Path, audio: Path | None, duration: float, face: Path | None, fps: int = 30) -> None:
    W, H = 1920, 1080
    portrait = None
    if face:
        img = cv2.imread(str(face))
        scale = 900 / img.shape[0]
        portrait = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    bg = np.zeros((H, W, 3), np.uint8)
    bg[:] = (60, 45, 35)
    cv2.rectangle(bg, (0, 900), (W, H), (40, 30, 25), -1)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
           "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
    if audio:
        cmd += ["-i", str(audio)]
    else:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=220:duration={duration}"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest", str(out)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(duration * fps)
    for i in range(n):
        t = i / fps
        frame = bg.copy()
        if portrait is not None:
            ph, pw = portrait.shape[:2]
            phase = t / duration
            if 0.45 < phase < 0.6:  # zwei Personen nebeneinander
                small = cv2.resize(portrait, None, fx=0.75, fy=0.75)
                _paste(frame, small, int(W * 0.25), H - small.shape[0] // 2)
                _paste(frame, cv2.flip(small, 1), int(W * 0.75), H - small.shape[0] // 2)
            else:
                # Sprecher läuft langsam von links nach rechts und wieder zurück
                cx = int(W * (0.3 + 0.4 * (0.5 - 0.5 * np.cos(2 * np.pi * phase))))
                bob = int(10 * np.sin(t * 1.3))
                _paste(frame, portrait, cx, H - ph // 2 + 40 + bob)
        else:
            cv2.putText(frame, f"ClipForge Test {t:6.2f}s", (500, 540), cv2.FONT_HERSHEY_SIMPLEX, 3,
                        (255, 255, 255), 6)
        p.stdin.write(frame.tobytes())
    p.stdin.close()
    if p.wait() != 0:
        sys.exit("ffmpeg fehlgeschlagen")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--face", type=Path)
    ap.add_argument("--voice", type=Path)
    ap.add_argument("--lang", default="de", choices=["de", "en"])
    ap.add_argument("--duration", type=float, default=20.0, help="nur ohne --voice")
    a = ap.parse_args()
    audio = None
    duration = a.duration
    with tempfile.TemporaryDirectory() as td:
        if a.voice:
            audio = Path(td) / "speech.wav"
            tts(TEXT_DE if a.lang == "de" else TEXT_EN, str(a.voice), audio)
            duration = wav_duration(audio)
        render(a.out, audio, duration, a.face)
    print(f"{a.out}  ({duration:.1f}s)")


if __name__ == "__main__":
    main()
