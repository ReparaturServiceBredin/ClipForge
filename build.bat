@echo off
REM ==========================================================================
REM  ClipForge - Build in einem Rutsch:
REM    venv -> Abhaengigkeiten -> FFmpeg holen -> Tests -> PyInstaller -> Installer
REM
REM  Aufruf:  build.bat [onefile] [cuda] [noinstaller] [notest] [clean]
REM    onefile      eine einzelne ClipForge.exe statt Ordner (startet langsamer)
REM    cuda         NVIDIA-CUDA-Bibliotheken mit einpacken (+~1 GB, optional)
REM    noinstaller  kein Inno-Setup-Installer bauen
REM    notest       Tests ueberspringen
REM    clean        Build-venv und vorherige Ausgaben loeschen
REM ==========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "ONEFILE=0"
set "CUDA=0"
set "INSTALLER=1"
set "TESTS=1"
set "CLEAN=0"
for %%A in (%*) do (
    if /i "%%~A"=="onefile" set "ONEFILE=1"
    if /i "%%~A"=="cuda" set "CUDA=1"
    if /i "%%~A"=="noinstaller" set "INSTALLER=0"
    if /i "%%~A"=="notest" set "TESTS=0"
    if /i "%%~A"=="clean" set "CLEAN=1"
)

set "VENV=.venv-build"
set "FFMPEG_URL=https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"

echo.
echo === ClipForge Build ===  onefile=%ONEFILE%  cuda=%CUDA%  installer=%INSTALLER%  tests=%TESTS%
echo.

if "%CLEAN%"=="1" (
    echo [0/6] Raeume auf ...
    if exist "%VENV%" rmdir /s /q "%VENV%"
    if exist build rmdir /s /q build
    if exist dist rmdir /s /q dist
    if exist installer_output rmdir /s /q installer_output
)

REM ---------------------------------------------------------------- 1. Python
echo [1/6] Suche Python 3.11 ...
set "PY="
py -3.11 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=py -3.11"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,11) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo FEHLER: Python 3.11 wurde nicht gefunden.
    echo Installiere es von https://www.python.org/downloads/release/python-3119/
    echo ^(Haken bei "Add python.exe to PATH" bzw. den Python Launcher "py" mitinstallieren^)
    goto :fail
)
echo       gefunden: %PY%

REM ---------------------------------------------------------------- 2. venv + Pakete
echo [2/6] Erstelle Build-Umgebung und installiere Abhaengigkeiten ...
if not exist "%VENV%\Scripts\python.exe" (
    %PY% -m venv "%VENV%"
    if errorlevel 1 goto :fail
)
call "%VENV%\Scripts\activate.bat"
python -m pip install --upgrade pip wheel >nul
if errorlevel 1 goto :fail
python -m pip install -r requirements.txt -r requirements-dev.txt
if errorlevel 1 goto :fail
if "%CUDA%"=="1" (
    echo       installiere optionale CUDA-Bibliotheken ...
    python -m pip install -r requirements-cuda.txt
    if errorlevel 1 goto :fail
)

REM ---------------------------------------------------------------- 3. FFmpeg
echo [3/6] FFmpeg bereitstellen ...
if exist "vendor\ffmpeg\ffmpeg.exe" (
    echo       vorhanden: vendor\ffmpeg\ffmpeg.exe
) else (
    if not exist vendor mkdir vendor
    echo       lade %FFMPEG_URL% ...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue';" ^
      "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;" ^
      "Invoke-WebRequest -Uri '%FFMPEG_URL%' -OutFile 'vendor\ffmpeg.zip';" ^
      "if (Test-Path 'vendor\ffmpeg_tmp') { Remove-Item -Recurse -Force 'vendor\ffmpeg_tmp' };" ^
      "Expand-Archive -Force 'vendor\ffmpeg.zip' 'vendor\ffmpeg_tmp';" ^
      "$exe = Get-ChildItem -Recurse 'vendor\ffmpeg_tmp' -Filter ffmpeg.exe | Select-Object -First 1;" ^
      "New-Item -ItemType Directory -Force 'vendor\ffmpeg' | Out-Null;" ^
      "Copy-Item (Join-Path $exe.DirectoryName 'ffmpeg.exe') 'vendor\ffmpeg\';" ^
      "Copy-Item (Join-Path $exe.DirectoryName 'ffprobe.exe') 'vendor\ffmpeg\';" ^
      "$lic = Get-ChildItem -Recurse 'vendor\ffmpeg_tmp' -Filter 'LICENSE*' | Select-Object -First 1;" ^
      "if ($lic) { Copy-Item $lic.FullName 'vendor\ffmpeg\LICENSE.txt' };" ^
      "Remove-Item -Recurse -Force 'vendor\ffmpeg_tmp','vendor\ffmpeg.zip'"
    if errorlevel 1 (
        echo FEHLER: FFmpeg-Download fehlgeschlagen. Lege ffmpeg.exe und ffprobe.exe manuell nach vendor\ffmpeg\
        goto :fail
    )
)
"vendor\ffmpeg\ffmpeg.exe" -hide_banner -version | findstr /b "ffmpeg version"

REM ---------------------------------------------------------------- 4. Tests
if "%TESTS%"=="1" (
    echo [4/6] Tests ...
    set "PATH=%CD%\vendor\ffmpeg;%PATH%"
    python -m pytest -q tests
    if errorlevel 1 (
        echo FEHLER: Tests fehlgeschlagen. Mit "build.bat notest" ueberspringen.
        goto :fail
    )
) else (
    echo [4/6] Tests uebersprungen
)

REM ---------------------------------------------------------------- 5. PyInstaller
echo [5/6] PyInstaller ...
set "CLIPFORGE_ONEFILE=%ONEFILE%"
pyinstaller packaging\clipforge.spec --noconfirm --clean
if errorlevel 1 goto :fail
if "%ONEFILE%"=="0" (
    xcopy /e /i /y /q "vendor\ffmpeg" "dist\ClipForge\ffmpeg" >nul
    if errorlevel 1 goto :fail
    copy /y README.md "dist\ClipForge\README.md" >nul
    "dist\ClipForge\clipforge-cli.exe" check
)

REM ---------------------------------------------------------------- 6. Installer
if "%INSTALLER%"=="0" goto :done
if "%ONEFILE%"=="1" (
    echo [6/6] Installer wird nur fuer den onedir-Build erstellt - uebersprungen.
    goto :done
)
echo [6/6] Inno-Setup-Installer ...
set "ISCC="
for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
    if exist %%P set "ISCC=%%~P"
)
if not defined ISCC (
    where iscc >nul 2>nul && set "ISCC=iscc"
)
if not defined ISCC (
    echo HINWEIS: Inno Setup 6 nicht gefunden - Installer wird uebersprungen.
    echo          Installation:  winget install JRSoftware.InnoSetup   ^(oder https://jrsoftware.org/isdl.php^)
    goto :done
)
for /f "delims=" %%V in ('python -c "import clipforge; print(clipforge.__version__)"') do set "APPVER=%%V"
"%ISCC%" /Q /DMyAppVersion=%APPVER% packaging\installer.iss
if errorlevel 1 goto :fail
echo       Installer: installer_output\ClipForge-Setup-%APPVER%.exe

:done
echo.
echo === Fertig ===
if "%ONEFILE%"=="1" (echo Programm: dist\ClipForge.exe) else (echo Programm: dist\ClipForge\ClipForge.exe)
endlocal
exit /b 0

:fail
echo.
echo === Build fehlgeschlagen ===
endlocal
exit /b 1
