@echo off
cd /d "%~dp0"
if exist ".build\venv\Scripts\python.exe" (
    ".build\venv\Scripts\python.exe" tools\find_video_versions.py --output "%~dp0video-versions.html" --open %*
) else (
    python tools\find_video_versions.py --output "%~dp0video-versions.html" --open %*
)
if errorlevel 1 pause
