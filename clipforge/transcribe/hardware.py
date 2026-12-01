"""Hardware-Erkennung: CUDA (optional), VRAM, RAM, CPU-Kerne -> Whisper-Modellwahl."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..config import paths

log = logging.getLogger(__name__)
_dll_dirs_registered = False


def register_cuda_dlls() -> None:
    """Unter Windows: cuBLAS/cuDNN-DLLs aus pip-Paketen (nvidia-*) oder <App>/cuda finden.

    So bleibt CUDA optional: Fehlen die DLLs, läuft alles auf der CPU.
    """
    global _dll_dirs_registered
    if _dll_dirs_registered or not paths.IS_WINDOWS:
        return
    _dll_dirs_registered = True
    candidates: list[Path] = [paths.install_dir() / "cuda", paths.resource_dir() / "cuda"]
    for sp in map(Path, sys.path):
        nv = sp / "nvidia"
        if nv.is_dir():
            candidates += [d / "bin" for d in nv.iterdir() if (d / "bin").is_dir()]
    for d in candidates:
        if d.is_dir():
            try:
                os.add_dll_directory(str(d))  # type: ignore[attr-defined]
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
                log.debug("CUDA-DLL-Pfad registriert: %s", d)
            except OSError:
                pass


@dataclass
class Hardware:
    cuda_devices: int
    vram_gb: float
    ram_gb: float
    cpu_cores: int
    gpu_name: str = ""

    @property
    def has_cuda(self) -> bool:
        return self.cuda_devices > 0

    def summary(self) -> str:
        gpu = f"{self.gpu_name} ({self.vram_gb:.0f} GB VRAM)" if self.has_cuda else "keine CUDA-GPU"
        return f"CPU: {self.cpu_cores} Kerne, RAM: {self.ram_gb:.0f} GB, GPU: {gpu}"


def _ram_gb() -> float:
    try:
        if paths.IS_WINDOWS:
            import ctypes

            class MEMSTATUS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = MEMSTATUS()
            st.dwLength = ctypes.sizeof(MEMSTATUS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))  # type: ignore[attr-defined]
            return st.ullTotalPhys / 1024 ** 3
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except Exception:
        return 8.0


def _nvidia_smi() -> tuple[str, float]:
    exe = shutil.which("nvidia-smi")
    if not exe and paths.IS_WINDOWS:
        p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        exe = str(p) if p.exists() else None
    if not exe:
        return "", 0.0
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, **paths.subprocess_flags())
        line = out.stdout.strip().splitlines()[0]
        name, mem = [x.strip() for x in line.split(",")]
        return name, float(mem) / 1024
    except Exception:
        return "", 0.0


CUDA_LIBS_WIN = (("cublas64_12.dll",), ("cudnn_ops64_9.dll", "cudnn64_9.dll"))
CUDA_LIBS_LINUX = (("libcublas.so.12",), ("libcudnn_ops.so.9", "libcudnn.so.9"))


def _cuda_libs_ok() -> bool:
    """cuBLAS + cuDNN müssen ladbar sein. Fehlen sie, würde CTranslate2 den Prozess hart beenden
    (nicht abfangbar) - deshalb vorher prüfen und dann lieber die CPU nutzen."""
    import ctypes

    groups = CUDA_LIBS_WIN if paths.IS_WINDOWS else CUDA_LIBS_LINUX
    loader = getattr(ctypes, "WinDLL", ctypes.CDLL) if paths.IS_WINDOWS else ctypes.CDLL
    for alternatives in groups:
        ok = False
        for name in alternatives:
            try:
                loader(name)
                ok = True
                break
            except OSError:
                continue
        if not ok:
            log.warning("NVIDIA-GPU gefunden, aber %s fehlt - Transkription läuft auf der CPU. "
                        "Für GPU-Beschleunigung CUDA 12 + cuDNN 9 installieren oder den CUDA-Build nutzen.",
                        alternatives[0])
            return False
    return True


@lru_cache(maxsize=1)
def detect() -> Hardware:
    register_cuda_dlls()
    count = 0
    try:
        import ctranslate2

        count = ctranslate2.get_cuda_device_count()
        if count and not _cuda_libs_ok():
            count = 0
    except Exception as exc:
        log.debug("CUDA-Erkennung fehlgeschlagen: %s", exc)
    name, vram = _nvidia_smi() if count else ("", 0.0)
    hw = Hardware(cuda_devices=count, vram_gb=vram, ram_gb=_ram_gb(), cpu_cores=os.cpu_count() or 4,
                  gpu_name=name)
    log.info("Hardware: %s", hw.summary())
    return hw


def choose_model(setting: str, device_setting: str = "auto") -> tuple[str, str, str]:
    """Gibt (modell, device, compute_type) zurück."""
    hw = detect()
    use_cuda = hw.has_cuda and device_setting in ("auto", "cuda")
    if device_setting == "cuda" and not hw.has_cuda:
        log.warning("CUDA angefordert, aber keine nutzbare NVIDIA-GPU gefunden - nutze CPU.")
    if use_cuda:
        device, compute = "cuda", "float16"
        if setting == "auto":
            vram = hw.vram_gb or 6
            model = "large-v3" if vram >= 7.5 else "medium" if vram >= 4.5 else "small"
            if vram < 4.5:
                compute = "int8_float16"
        else:
            model = setting
    else:
        device, compute = "cpu", "int8"
        if setting == "auto":
            if hw.cpu_cores >= 12 and hw.ram_gb >= 16:
                model = "medium"
            elif hw.cpu_cores >= 4 and hw.ram_gb >= 6:
                model = "small"
            else:
                model = "base"
        else:
            model = setting
    return model, device, compute
