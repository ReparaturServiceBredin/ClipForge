# ClipForge

**Lokale KI-Clip-Fabrik für Windows:** ClipForge macht aus langen Videos automatisch kurze, virale Clips im
Hochformat (9:16), mit Auto-Reframing auf die sprechende Person und animierten Wort-für-Wort-Untertiteln.
Alles läuft lokal und offline. Es gibt keinen Cloud-Zwang und kein Abo.

```
Video / YouTube-Link ─► Transkription (Whisper) ─► KI-Highlights (Ollama) ─► Reframing (MediaPipe) ─► Untertitel (ASS) ─► MP4 + TXT
```

## Funktionen

| Bereich | Was ClipForge macht |
|---|---|
| **Import** | MP4, MOV, MKV, WEBM (auch M4V/AVI) per Drag & Drop oder Dateidialog; YouTube- und andere Links über yt-dlp |
| **Transkription** | faster-whisper lokal mit Zeitstempeln pro Wort und automatischer Spracherkennung (Deutsch und Englisch getestet). Das Modell (small/medium/large-v3) wird nach Hardware gewählt; CUDA wird genutzt, wenn vorhanden, sonst CPU int8 |
| **Highlights** | Ollama (Standard `qwen2.5:7b`, alternativ `llama3.1:8b`) analysiert das Transkript in 10-Minuten-Abschnitten und findet 5–15 Clips von 15–90 s (einstellbar) mit Titel, Hook, Begründung, Viral Score 0–100 und Hashtags. Die Ausgabe ist striktes JSON mit Schema-Validierung; bei kaputtem JSON wird mit Fehlerrückmeldung erneut gefragt. Clip-Grenzen werden auf Satzgrenzen gesnappt, es wird nie mitten im Wort geschnitten. Optional lassen sich OpenAI- oder Anthropic-API-Keys nutzen, ohne KI arbeitet eine Heuristik |
| **Reframing** | MediaPipe-Gesichtserkennung (alternativ YOLO oder OpenCV). Der Kamerapfad wird mit Kalman-Filter, RTS-Smoother und Totzone geglättet, damit nichts ruckelt. Bei mehreren Personen erkennt ClipForge den aktiven Sprecher über Lippenbewegung (FaceLandmarker), Stereo-Audio-Balance und Hysterese. Fallbacks: Split-Screen bei zwei Personen, Gruppen-Crop, wenn beide ins Bild passen, und Blur-Hintergrund, wenn kein Gesicht erkannt wird. Formate 9:16, 1:1 und 16:9 |
| **Untertitel** | Wort-für-Wort-Highlighting per ASS und libass, in FFmpeg eingebrannt. 6 Presets (Hormozi, OpusClip-Box, Beast, Karaoke, Neon, Minimal); Font, Position, Wörter pro Einblendung und Großschreibung einstellbar; eigene Fonts; optional farbige Emojis |
| **Schnitt** | Sprechpausen (Standard: länger als 0,4 s) und Füllwörter („äh“, „ähm“, „uh“, „um“) werden automatisch herausgeschnitten (Jump-Cuts). Bild, Ton und Untertitel springen synchron, an jedem Schnitt gibt es Mini-Audioblenden gegen Knackser. Abwechselnde Zoom-Sprünge (Punch-in, 12 %) kaschieren die Schnitte, wie bei TikTok und Reels üblich |
| **Overlays** | Der Clip-Titel erscheint in den ersten Sekunden als große Hook-Textbox mit Pop-Animation. Eine dezente Quellenangabe („Quelle: YouTube · Kanalname“) steht über den ganzen Clip oben im Bild und in der `.txt`. Bei Links wird sie aus den yt-dlp-Metadaten ausgefüllt und lässt sich pro Projekt ändern |
| **Editor** | Sortierbare Clip-Liste mit Thumbnail, Score, Titel und Dauer. Beim Anklicken eines Clips rendert ClipForge automatisch den fertigen Clip (9:16, halbe Auflösung, gecacht) und zeigt ihn im Hochkant-Player. Umschalten auf das Original zum Anpassen von Start und Ende; Timeline mit zwei Griffen (snappen auf Wörter), editierbare Untertitel mit Suchen und Ersetzen über alle Clips, manuelle Clips |
| **Export** | Einzeln oder als Batch; H.264 + AAC, 1080×1920 (bzw. 1080×1080 oder 1920×1080), 30 oder 60 fps. Hardware-Encoding (NVENC, QSV, AMF) wird automatisch erkannt, sonst libx264 `-preset veryfast`. Pro Clip entsteht eine `.txt` mit Titel, Alternativtiteln, Hashtags, Beschreibung und Transkript |

## Architektur

```
ClipForge/
├── clipforge/
│   ├── __main__.py          Einstieg: ohne Argumente GUI, mit process/check/setup die CLI
│   ├── cli.py               Kommandozeile (Video rein → Clips raus)
│   ├── pipeline.py          Orchestrierung aller Stufen inkl. Cache
│   ├── config/              paths.py (AppData, FFmpeg-Suche), settings.py (settings.json), logging_setup.py
│   ├── core/                types.py (Word/Segment/Transcript/Clip), jobs.py (CancelToken, Fortschritt,
│   │                        UserError), proc.py (FFmpeg-Prozesse), download.py
│   ├── ingest/              media.py (ffprobe, Audio, Thumbnails, FrameReader), youtube.py (yt-dlp)
│   ├── transcribe/          hardware.py (CUDA/VRAM/RAM → Modellwahl), models.py (Download mit Fortschritt),
│   │                        whisper.py (faster-whisper, CUDA→CPU-Fallback)
│   ├── analyze/             llm.py (Ollama/OpenAI/Anthropic), highlights.py (Chunking, JSON-Validierung,
│   │                        Retry, Dedupe), sentences.py (Satz-Snapping), heuristic.py, hashtags.py
│   ├── reframe/             detect.py (MediaPipe/YOLO/OpenCV, Lippen-Analyse), smooth.py (Kalman+RTS),
│   │                        planner.py (Tracking, Active Speaker, Split/Blur-Segmente)
│   ├── edit/                cuts.py (Jump-Cuts: Pausen/Füllwörter entfernen, TimeMap Quelle ↔ Ausgabe)
│   ├── captions/            presets.py, ass.py (ASS-Generator, Hook-Titel, Quellenangabe, Retiming), fonts.py,
│   │                        emojis.py
│   ├── render/              encoders.py (NVENC/QSV/AMF/x264), compose.py (Frame-Komposition), exporter.py
│   ├── project/             store.py (Projekt-JSON + Cache pro Quelldatei)
│   └── ui/                  PySide6: main_window, clip_list, player, timeline, caption_editor,
│                            settings_dialog, setup_wizard, workers (QThread), log_panel, theme
├── assets/                  icon.ico/png, fonts/ (Inter, OFL)
├── packaging/               clipforge.spec (PyInstaller), installer.iss (Inno Setup), entry.py
├── tests/                   pytest (Unit + Render-Integration), gui_smoke.py, make_sample_video.py
└── build.bat                venv → Pakete → FFmpeg → Tests → PyInstaller → Installer
```

**Rendering in einem Durchgang:** FFmpeg dekodiert den Clip-Zeitraum (skaliert, falls die Quelle größer als
nötig ist). Python überspringt die herausgeschnittenen Frames, berechnet pro Frame den Crop gemäß Reframe-Plan
(Track, Split, Blur oder Fit, ggf. mit Punch-in-Zoom) und legt Emojis darüber. Die Frames gehen per Pipe an einen
zweiten FFmpeg-Prozess, der die ASS-Untertitel samt Hook-Titel und Quellenangabe einbrennt, die behaltenen
Audio-Abschnitte per `atrim`/`concat` (mit Mikro-Fades gegen Knackser) zusammensetzt und codiert. Schlägt ein Hardware-Encoder fehl, folgt automatisch ein
zweiter Versuch mit libx264.

**Nichts wird doppelt berechnet:** Der Cache liegt pro Quelldatei unter
`%APPDATA%\ClipForge\cache\<Fingerabdruck>\`. Der Fingerabdruck wird aus Dateigröße, Anfang und Ende der Datei
berechnet. Dort liegen Audio, Transkript (pro Modell und Sprache), Analyse (pro LLM und Längen-Einstellungen),
Reframe-Pläne (pro Clip-Zeitraum und Reframe-Einstellungen) und Thumbnails. Projekte (`project.json` mit allen
Clip-Bearbeitungen) liegen unter `%APPDATA%\ClipForge\projects\`. Importierst du dasselbe Video erneut, öffnet sich
automatisch das vorhandene Projekt.

**UI-Threading:** Lange Jobs (Import, Transkription, Analyse, Vorschau, Export, Downloads) laufen in QThreads mit
Fortschrittsbalken und Abbrechen-Button. Kurze Aufgaben wie Thumbnails oder Statusabfragen laufen im Thread-Pool.
Alle Rückmeldungen erreichen die UI per Queued Connection, damit die Oberfläche nie einfriert.

## Systemanforderungen

| | Minimum | Empfohlen |
|---|---|---|
| Betriebssystem | Windows 10 64-bit (1809+) | Windows 11 64-bit |
| CPU | 4 Kerne mit AVX2 (ab ca. 2015) | 8+ Kerne |
| RAM | 8 GB (dann LLM `qwen2.5:3b` wählen) | 16–32 GB |
| GPU | keine nötig | NVIDIA RTX mit ≥ 8 GB VRAM (aktueller Treiber mit CUDA-12-Unterstützung) für `large-v3` und schnelles NVENC |
| Speicherplatz | ca. 8 GB (App ~1,2 GB, Whisper small 0,5 GB, Ollama 7B 4,7 GB) | 20 GB SSD |
| Sonstiges | [Ollama](https://ollama.com/download) für die KI-Analyse (optional, es gibt einen Fallback) | |

Gemessen auf einer 4-Kern-CPU ohne GPU (Testvideo 1:41 min, Deutsch): Die Transkription mit `small` dauerte
27 s (etwa 0,27× Echtzeit), die Analyse mit `qwen2.5:7b` auf der CPU 136 s, das Reframing plus Rendern eines
20-s-Clips (1080×1920, libx264) etwa 20 s. Mit einer NVIDIA-GPU sind Transkription und LLM um ein Vielfaches
schneller.

## Installation (Endnutzer)

1. `ClipForge-Setup-1.0.0.exe` ausführen. Es sind keine Adminrechte nötig; die Installation erfolgt pro Benutzer
   und lässt sich im Dialog auf „für alle Benutzer“ umstellen. Startmenü-Eintrag und optional ein Desktop-Icon
   werden angelegt. FFmpeg ist bereits enthalten.
2. Optional, aber empfohlen: [Ollama installieren](https://ollama.com/download). Der Installer weist darauf hin,
   falls Ollama fehlt.
3. ClipForge starten. Der **Einrichtungsassistent** prüft die Hardware und lädt das passende Whisper-Modell und
   die Gesichtserkennungsmodelle mit Fortschrittsanzeige herunter. Über „Ollama-Modell laden“ holst du
   `qwen2.5:7b` (~4,7 GB). Danach arbeitet ClipForge komplett offline.
4. Ein Video ins Fenster ziehen. ClipForge transkribiert, findet Highlights und zeigt die Clips. Anschließend
   auswählen, anpassen und **„Ausgewählte exportieren“** klicken. Die Clips landen in `Videos\ClipForge\<Projekt>\`.

Ohne Installer geht es mit dem Ordner `dist\ClipForge\` aus dem Build: einfach `ClipForge.exe` starten (portabel).

### Kommandozeile

```bat
clipforge-cli check
```

```bat
clipforge-cli setup --whisper small --ollama-model qwen2.5:7b
```

```bat
clipforge-cli process "C:\Videos\podcast.mp4" --limit 5 --preset Hormozi --emojis
```

```bat
clipforge-cli process "https://www.youtube.com/watch?v=..." --aspect 1:1 --min 20 --max 60
```

```bat
clipforge-cli process talk.mkv --llm heuristic --model medium --lang de --fps 60 --out D:\Clips
```

```bat
clipforge-cli process talk.mp4 --credit "YouTube · Kanalname" --max-pause 0.3
```

`clipforge-cli process --help` zeigt alle Optionen (Modell, Gerät, Sprache, LLM, Cliplängen und -anzahl,
Format, Reframe-Modus, Detektor, Preset, Encoder, Qualität, `--no-cuts`, `--max-pause`, `--no-zoom`, `--no-hook`,
`--credit`, `--analyze-only`, `--force`).

## Build-Anleitung (Entwickler)

Voraussetzungen auf dem Build-Rechner (Windows 10/11 x64):

- [Python 3.11](https://www.python.org/downloads/release/python-3119/) mit dem Python Launcher `py`
- Internetzugang, damit `build.bat` FFmpeg (gyan.dev, „release essentials“) und die Python-Pakete laden kann
- Optional für den Installer: [Inno Setup 6](https://jrsoftware.org/isdl.php), z. B. über
  `winget install JRSoftware.InnoSetup`

```bat
build.bat
```

Das Skript erledigt alles in einem Rutsch: Es legt die venv `.venv-build` an, installiert die Abhängigkeiten,
lädt FFmpeg nach `vendor\ffmpeg\`, führt die Tests aus, baut mit PyInstaller (onedir) nach `dist\ClipForge\`
(inklusive `ffmpeg\`) und erzeugt den Installer `installer_output\ClipForge-Setup-<Version>.exe`.

Optionen, kombinierbar (z. B. `build.bat cuda notest`):

| Option | Wirkung |
|---|---|
| `onefile` | eine einzelne `dist\ClipForge.exe` statt Ordner (FFmpeg ist eingebettet, Start langsamer, kein Installer) |
| `cuda` | packt cuBLAS und cuDNN (CUDA 12) für GPU-Transkription mit ein (+~1 GB). Ohne diese Option läuft die exe trotzdem auf jedem Rechner; die GPU wird dann nur genutzt, wenn CUDA 12 und cuDNN 9 systemweit installiert sind, sonst die CPU. ClipForge prüft vorab, ob die Bibliotheken ladbar sind |
| `noinstaller` | nur PyInstaller, kein Inno Setup |
| `notest` | Tests überspringen |
| `clean` | Build-venv und alte Ausgaben vorher löschen |

Entwicklung ohne Build:

```bat
py -3.11 -m venv .venv
```

```bat
.venv\Scripts\pip install -r requirements-dev.txt
```

```bat
.venv\Scripts\python -m clipforge
```

```bat
.venv\Scripts\python -m pytest -q tests
```

FFmpeg muss dafür im `PATH` liegen oder unter `vendor\ffmpeg\` bzw. `ffmpeg\` im Projektordner. Ein Testvideo mit
echter Sprache lässt sich mit `tests\make_sample_video.py` erzeugen (Piper-TTS-Stimme plus Porträtfoto); den
GUI-Durchlauf testet `tests\gui_smoke.py`.

YOLO als Detektor ist optional (`pip install -r requirements-yolo.txt`; zieht PyTorch nach und wird deshalb nicht
standardmäßig in die exe gepackt).

### Updates

ClipForge prüft beim Start (abschaltbar unter *Einstellungen → Export*) und über *Hilfe → Nach Updates suchen*
die neueste Version auf der GitHub-Release-Seite. Bei der installierten Version lädt „Jetzt aktualisieren“ das neue
Setup herunter, installiert es still und startet ClipForge neu. Projekte, Modelle und Einstellungen bleiben erhalten.
Die portable Version öffnet stattdessen die Download-Seite.

Ein neues Release entsteht, wenn ein Tag `vX.Y.Z` gepusht wird. Der Build übernimmt die Versionsnummer aus dem Tag
und hängt Setup und Portable-ZIP an das Release.

## Einstellungen

Gespeichert in `%APPDATA%\ClipForge\settings.json` und in der App unter *Bearbeiten → Einstellungen* änderbar:
Whisper-Modell, Gerät und Sprache; KI-Anbieter, Ollama-URL und -Modell, API-Keys, Cliplängen und -anzahl; Format,
Reframe-Modus, Detektor, Active Speaker, Split-Screen, Glättung; Untertitel-Preset, Font, eigene Fonts, Position,
Wörter, Emojis; Jump-Cuts, Pausenlänge, Füllwörter, Zoom-Sprünge, Hook-Titel und -Dauer, Quellenangabe; FPS, Encoder, Qualität, Audio-Bitrate, TXT-Export. Eigene Untertitel-Presets lassen sich als JSON in
`%APPDATA%\ClipForge\caption_presets.json` ablegen (Felder wie in `clipforge/captions/presets.py`).

Logs liegen in `%APPDATA%\ClipForge\logs\clipforge.log` (rotierend, 5 MB × 4). In der App erreichst du sie über
*Werkzeuge → Log-Fenster* (Strg+L).

## Bekannte Einschränkungen

- **Getestete Plattform:** Pipeline, GUI (offscreen) und PyInstaller-Build wurden unter Linux mit Python 3.11
  vollständig getestet. `build.bat` und `installer.iss` sind für Windows geschrieben, konnten in der
  Build-Umgebung aber nicht auf echtem Windows ausgeführt werden. Beim ersten Windows-Build bitte das
  Build-Log prüfen.
- **Active-Speaker-Erkennung** ist heuristisch (Lippenbewegung plus Stereo-Balance). Sie funktioniert gut bei
  frontalen Gesichtern; bei Profilansichten, Masken, sehr kleinen Gesichtern in Totalen (< ca. 5 % der Bildhöhe)
  oder mehr als zwei gleichzeitig sprechenden Personen fällt ClipForge auf Split-Screen, Gruppen-Crop oder
  Blur-Hintergrund zurück.
- **LLM-Qualität** hängt vom Modell ab. Modelle unter 7B liefern oft generische Titel; die JSON-Validierung mit
  Retry fängt kaputte Ausgaben ab, macht schwache Vorschläge aber nicht besser. Auf reiner CPU dauert die
  Analyse eines einstündigen Videos mit 7B-Modell etwa 20–40 Minuten.
- **Whisper** kann bei Musik oder langer Stille halluzinieren (VAD-Filter und `condition_on_previous_text=False`
  reduzieren das). Fehler lassen sich im Untertitel-Editor korrigieren.
- **Emojis** rendert ClipForge farbig über den Windows-Font „Segoe UI Emoji“ (Pillow), nicht über libass. Fehlt
  der Font, werden Emojis übersprungen.
- **Jump-Cuts** richten sich nach den Wort-Zeitstempeln von Whisper. Whisper schreibt Füllwörter oft gar nicht
  erst ins Transkript; sie fallen dann als Pause heraus, sofern sie länger als die eingestellte Pausenlänge sind.
  Musik- oder Geräuschpassagen ohne Sprache werden ebenfalls als Pause gekürzt. Wer das nicht will, schaltet den
  Schnitt in den Einstellungen ab. Es wird nur innerhalb eines Clips geschnitten; getrennte Stellen werden nicht
  zu einem Clip montiert.
- **Quellenangabe:** ClipForge blendet die Quelle ein, ersetzt aber keine Erlaubnis des Rechteinhabers.
- **Vorschau-Player:** QtMultimedia nutzt intern FFmpeg. Exotische Codecs (z. B. HEVC 10 Bit ohne passende
  Hardware) werden eventuell nicht abgespielt, der Export funktioniert trotzdem.
- **YouTube:** Downloads hängen von der yt-dlp-Version ab. Plattformänderungen erfordern ein Update bzw. einen
  Neu-Build. Bitte Urheberrecht und Nutzungsbedingungen beachten.
- **Hardware-Encoder** werden per Test-Encode erkannt. Veraltete Treiber können NVENC, QSV oder AMF verhindern;
  dann wird libx264 genutzt.
- **Unsignierte exe:** Windows SmartScreen zeigt beim ersten Start eine Warnung („Weitere Informationen →
  Trotzdem ausführen“). Für die Verteilung sollte die exe signiert werden.
- **Projekt ↔ Quelldatei:** Projekte verweisen auf den Pfad der Quelldatei. Wird sie verschoben, findet ein
  erneuter Import das Projekt über den Fingerabdruck wieder.

## Lizenzen von Drittkomponenten

- **FFmpeg** (gyan.dev „essentials“-Build) steht unter der GPLv3 (enthält libx264). Bei Weitergabe der exe bzw.
  des Installers gelten die GPL-Pflichten, unter anderem Lizenztext und Bezugsquelle des Quellcodes
  (<https://ffmpeg.org>, <https://www.gyan.dev/ffmpeg/builds/>). `build.bat` kopiert die Lizenz nach
  `ffmpeg\LICENSE.txt`.
- **Inter** (Untertitel-Font): SIL Open Font License 1.1, siehe `assets/fonts/OFL-Inter.txt`.
- faster-whisper/CTranslate2: MIT. Whisper-Modelle: MIT. MediaPipe: Apache 2.0. PySide6/Qt: LGPLv3. yt-dlp:
  Unlicense. Ollama: MIT. Die LLM-Modelle haben eigene Lizenzen (Qwen2.5: Apache 2.0 bzw. Qwen License;
  Llama 3.1: Llama Community License).
