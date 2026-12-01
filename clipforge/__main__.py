"""Einstiegspunkt: ohne Argumente -> GUI, mit CLI-Befehl (process/check/setup) -> Kommandozeile."""
from __future__ import annotations

import os
import sys

# MediaPipe/TFLite-Logausgaben dämpfen (muss vor dem Import passieren)
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

CLI_COMMANDS = {"process", "check", "setup", "-h", "--help", "--version"}

# Fensterlose .exe (PyInstaller, console=False): stdout/stderr sind None -> Bibliotheken, die trotzdem
# schreiben (Fortschrittsbalken, print), würden abstürzen.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def main() -> int:
    args = sys.argv[1:]
    if args and (args[0] in CLI_COMMANDS or (args[0] in ("-v", "--verbose") and len(args) > 1)):
        from .cli import main as cli_main

        return cli_main(args)
    from .ui.app import run_gui

    return run_gui(args)


if __name__ == "__main__":
    sys.exit(main())
