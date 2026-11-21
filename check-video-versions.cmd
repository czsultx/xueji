@echo off
cd /d "%~dp0"
".build\venv\Scripts\python.exe" tools\find_video_versions.py --output "%~dp0video-versions.html" --open
if errorlevel 1 pause
