# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller-Spec für ClipForge.

Standard: onedir (schneller Start) mit zwei Programmen im selben Ordner:
  ClipForge.exe      - GUI (ohne Konsolenfenster)
  clipforge-cli.exe  - Kommandozeile (process / check / setup)

onefile (eine einzelne, langsamer startende .exe):  set CLIPFORGE_ONEFILE=1
Whisper-/Ollama-/MediaPipe-Modelle werden NICHT eingepackt (Download beim ersten Start).
"""
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ONEFILE = os.environ.get("CLIPFORGE_ONEFILE") == "1"
WIN = sys.platform.startswith("win")
ICON = os.path.join(ROOT, "assets", "icon.ico")
FFMPEG_DIR = os.path.join(ROOT, "vendor", "ffmpeg")

datas = [(os.path.join(ROOT, "assets"), "assets")]
datas += collect_data_files("faster_whisper")  # Silero-VAD (onnx)
datas += collect_data_files("mediapipe", excludes=["**/*.py", "**/__pycache__"])
datas += collect_data_files("cv2", includes=["data/haarcascade_frontalface_default.xml"])

binaries = []
binaries += collect_dynamic_libs("ctranslate2")
binaries += collect_dynamic_libs("mediapipe")
binaries += collect_dynamic_libs("onnxruntime")
binaries += collect_dynamic_libs("av")

# Optionale CUDA-Bibliotheken (nur wenn requirements-cuda.txt installiert wurde)
try:
    import nvidia  # noqa: F401

    for pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_runtime", "nvidia.cuda_nvrtc"):
        try:
            binaries += [(src, "cuda") for src, _ in collect_dynamic_libs(pkg)]
        except Exception:
            pass
except ImportError:
    pass

# FFmpeg nur bei onefile ins Archiv (bei onedir kopiert build.bat es sichtbar nach dist\ClipForge\ffmpeg)
if ONEFILE and os.path.isdir(FFMPEG_DIR):
    for name in os.listdir(FFMPEG_DIR):
        if name.lower().startswith(("ffmpeg", "ffprobe")):
            binaries.append((os.path.join(FFMPEG_DIR, name), "ffmpeg"))

hiddenimports = []
hiddenimports += collect_submodules("clipforge")
hiddenimports += collect_submodules("mediapipe.tasks.python")
hiddenimports += collect_submodules("faster_whisper")
hiddenimports += ["ctranslate2", "onnxruntime", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
                  "PIL.ImageFont", "PIL.ImageDraw"]

# matplotlib NICHT ausschließen: mediapipe importiert es beim Laden
excludes = ["tkinter", "IPython", "jupyter", "notebook", "pandas", "scipy", "torch", "torchvision",
            "tensorflow", "jax", "PyQt5", "PyQt6", "pytest", "sphinx",
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
            "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtQuick3D", "PySide6.QtCharts",
            "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
            "PySide6.QtDesigner", "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning",
            "PySide6.QtLocation", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtRemoteObjects",
            "PySide6.QtScxml", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtWebSockets", "PySide6.QtHttpServer"]

a = Analysis(
    [os.path.join(ROOT, "packaging", "entry.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

common = dict(debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
              icon=ICON if WIN else None, target_arch=None, codesign_identity=None, entitlements_file=None)

if ONEFILE:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="ClipForge", console=False,
              runtime_tmpdir=None, **common)
else:
    exe_gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ClipForge", console=False, **common)
    exe_cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="clipforge-cli", console=True, **common)
    coll = COLLECT(exe_gui, exe_cli, a.binaries, a.datas, strip=False, upx=False, name="ClipForge")
