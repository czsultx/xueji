@echo off
cd /d "%~dp0"
if exist ".build\tcl\tcl8.6\init.tcl" set "TCL_LIBRARY=%~dp0.build\tcl\tcl8.6"
if exist ".build\tcl\tk8.6\tk.tcl" set "TK_LIBRARY=%~dp0.build\tcl\tk8.6"
if exist "dist\XueJi\XueJi.exe" (
    start "" "dist\XueJi\XueJi.exe" %*
    exit /b
)
if exist "dist\XueJi-2.0.exe" (
    start "" "dist\XueJi-2.0.exe" %*
    exit /b
)
if exist "dist\XueJi.exe" (
    start "" "dist\XueJi.exe" %*
    exit /b
)
if exist ".build\venv\Scripts\pythonw.exe" (
    start "" ".build\venv\Scripts\pythonw.exe" main.py %*
    exit /b
)
python main.py %*
