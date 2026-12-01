"""LLM-Backends: Ollama (lokal, Standard), optional OpenAI oder Anthropic per API-Key."""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

import requests

from ..config import paths
from ..config.settings import Settings
from ..core.jobs import CancelToken, Cancelled, ProgressFn, UserError

log = logging.getLogger(__name__)

OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"


class LLMError(Exception):
    pass


class LLMClient:
    name = "llm"

    def chat(self, system: str, user: str, cancel: CancelToken | None = None) -> str:
        raise NotImplementedError

    def describe(self) -> str:
        return self.name


# --------------------------------------------------------------------------- Ollama
class OllamaClient(LLMClient):
    name = "ollama"

    def __init__(self, url: str, model: str, timeout: float = 600):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def describe(self) -> str:
        return f"Ollama ({self.model})"

    def chat(self, system: str, user: str, cancel: CancelToken | None = None) -> str:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": "json",
            "stream": True,
            "options": {"temperature": 0.3, "num_ctx": 8192},
        }
        try:
            with requests.post(f"{self.url}/api/chat", json=payload, stream=True,
                               timeout=(10, self.timeout)) as r:
                if r.status_code == 404:
                    raise LLMError(f"Ollama-Modell '{self.model}' ist nicht installiert.")
                r.raise_for_status()
                parts = []
                for line in r.iter_lines():
                    if cancel and cancel.cancelled:
                        raise Cancelled("Analyse abgebrochen")
                    if not line:
                        continue
                    msg = json.loads(line)
                    if "error" in msg:
                        raise LLMError(msg["error"])
                    parts.append(msg.get("message", {}).get("content", ""))
                    if msg.get("done"):
                        break
                return "".join(parts)
        except requests.ConnectionError as exc:
            raise LLMError("Ollama ist nicht erreichbar. Läuft die Ollama-App?") from exc
        except requests.RequestException as exc:
            raise LLMError(f"Ollama-Fehler: {exc}") from exc


def ollama_executable() -> str | None:
    exe = shutil.which("ollama")
    if exe:
        return exe
    if paths.IS_WINDOWS:
        p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        if p.is_file():
            return str(p)
    return None


def ollama_status(url: str) -> dict:
    """{'installed': bool, 'running': bool, 'models': [..], 'version': str}"""
    st = {"installed": ollama_executable() is not None, "running": False, "models": [], "version": ""}
    try:
        r = requests.get(f"{url.rstrip('/')}/api/tags", timeout=3)
        r.raise_for_status()
        st["running"] = True
        st["installed"] = True
        st["models"] = [m.get("name", "") for m in r.json().get("models", [])]
        v = requests.get(f"{url.rstrip('/')}/api/version", timeout=3)
        st["version"] = v.json().get("version", "") if v.ok else ""
    except requests.RequestException:
        pass
    return st


def ollama_has_model(models: list[str], wanted: str) -> bool:
    w = wanted if ":" in wanted else wanted + ":latest"
    return any(m == w or m == wanted for m in models)


def start_ollama_server(url: str = "http://127.0.0.1:11434") -> bool:
    """Versucht 'ollama serve' im Hintergrund zu starten (falls installiert, aber nicht aktiv)."""
    exe = ollama_executable()
    if not exe:
        return False
    import subprocess
    import time

    try:
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         **paths.subprocess_flags())
    except OSError:
        return False
    for _ in range(20):
        time.sleep(0.5)
        if ollama_status(url)["running"]:
            return True
    return False


def pull_ollama_model(url: str, model: str, progress: ProgressFn | None = None,
                      cancel: CancelToken | None = None) -> None:
    log.info("Lade Ollama-Modell %s ...", model)
    try:
        with requests.post(f"{url.rstrip('/')}/api/pull", json={"model": model, "stream": True},
                           stream=True, timeout=(10, 3600)) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if cancel and cancel.cancelled:
                    raise Cancelled("Download abgebrochen")
                if not line:
                    continue
                msg = json.loads(line)
                if "error" in msg:
                    raise UserError(f"Ollama-Modell '{model}' konnte nicht geladen werden.", msg["error"])
                total, done = msg.get("total"), msg.get("completed")
                status = msg.get("status", "")
                if progress:
                    if total and done is not None:
                        progress(done / total, f"{model}: {done / 1e9:.2f} / {total / 1e9:.2f} GB")
                    else:
                        progress(-1, f"{model}: {status}")
                if status == "success":
                    break
    except requests.ConnectionError as exc:
        raise UserError("Ollama läuft nicht.", f"Starte Ollama oder installiere es: {OLLAMA_DOWNLOAD_URL}") from exc


# --------------------------------------------------------------------------- OpenAI
class OpenAIClient(LLMClient):
    name = "openai"

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1"):
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")

    def describe(self) -> str:
        return f"OpenAI ({self.model})"

    def chat(self, system: str, user: str, cancel: CancelToken | None = None) -> str:
        try:
            r = requests.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "temperature": 0.3,
                      "response_format": {"type": "json_object"},
                      "messages": [{"role": "system", "content": system},
                                   {"role": "user", "content": user}]},
                timeout=(10, 300),
            )
        except requests.RequestException as exc:
            raise LLMError(f"OpenAI nicht erreichbar: {exc}") from exc
        if r.status_code == 401:
            raise LLMError("OpenAI-API-Key ungültig.")
        if not r.ok:
            raise LLMError(f"OpenAI-Fehler {r.status_code}: {r.text[:300]}")
        return r.json()["choices"][0]["message"]["content"]


# --------------------------------------------------------------------------- Anthropic
class AnthropicClient(LLMClient):
    name = "anthropic"

    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model

    def describe(self) -> str:
        return f"Anthropic ({self.model})"

    def chat(self, system: str, user: str, cancel: CancelToken | None = None) -> str:
        try:
            r = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                         "content-type": "application/json"},
                json={"model": self.model, "max_tokens": 4096, "temperature": 0.3, "system": system,
                      "messages": [{"role": "user", "content": user}]},
                timeout=(10, 300),
            )
        except requests.RequestException as exc:
            raise LLMError(f"Anthropic nicht erreichbar: {exc}") from exc
        if r.status_code == 401:
            raise LLMError("Anthropic-API-Key ungültig.")
        if not r.ok:
            raise LLMError(f"Anthropic-Fehler {r.status_code}: {r.text[:300]}")
        return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")


def make_client(settings: Settings) -> LLMClient | None:
    """None bedeutet: heuristische Analyse ohne LLM."""
    p = settings.llm_provider
    if p == "openai":
        if not settings.openai_api_key:
            raise UserError("Kein OpenAI-API-Key hinterlegt.", "Trage ihn in den Einstellungen ein oder wähle Ollama.")
        return OpenAIClient(settings.openai_api_key, settings.openai_model, settings.openai_base_url)
    if p == "anthropic":
        if not settings.anthropic_api_key:
            raise UserError("Kein Anthropic-API-Key hinterlegt.", "Trage ihn in den Einstellungen ein oder wähle Ollama.")
        return AnthropicClient(settings.anthropic_api_key, settings.anthropic_model)
    if p == "heuristic":
        return None
    st = ollama_status(settings.ollama_url)
    if not st["running"] and st["installed"]:
        log.info("Ollama ist installiert, aber nicht gestartet - starte 'ollama serve' ...")
        start_ollama_server(settings.ollama_url)
        st = ollama_status(settings.ollama_url)
    if not st["running"]:
        raise UserError(
            "Ollama ist nicht installiert oder läuft nicht.",
            f"ClipForge nutzt Ollama für die lokale KI-Analyse.\nDownload: {OLLAMA_DOWNLOAD_URL}\n"
            "Alternativ in den Einstellungen 'Heuristik (ohne KI)' oder einen API-Key wählen.",
        )
    if not ollama_has_model(st["models"], settings.ollama_model):
        raise UserError(
            f"Das Ollama-Modell '{settings.ollama_model}' ist noch nicht heruntergeladen.",
            "Lade es in den Einstellungen (KI -> Modell laden) oder per 'ollama pull "
            f"{settings.ollama_model}'.",
        )
    return OllamaClient(settings.ollama_url, settings.ollama_model)
