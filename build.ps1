param([string]$AppName = 'XueJi-1.5')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:PYTHONPATH = Join-Path $PSScriptRoot '.build\packages'
# Local Tcl copies also allow development under restricted desktop sandboxes.
$localTcl = Join-Path $PSScriptRoot '.build\tcl\tcl8.6'
$localTk = Join-Path $PSScriptRoot '.build\tcl\tk8.6'
if (Test-Path -LiteralPath $localTcl) { $env:TCL_LIBRARY = $localTcl }
if (Test-Path -LiteralPath $localTk) { $env:TK_LIBRARY = $localTk }
python tools\make_icon.py
if ($LASTEXITCODE -ne 0) { throw 'Icon creation failed' }
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
$ffmpeg = Get-ChildItem '.build\media-packages\imageio_ffmpeg\binaries\ffmpeg*.exe' | Select-Object -First 1
if (-not $ffmpeg) { throw 'Install imageio-ffmpeg into .build/media-packages first' }
Copy-Item -LiteralPath $ffmpeg.FullName -Destination '.build\ffmpeg.exe' -Force
python -m PyInstaller --clean --noconfirm --onefile --windowed --name $AppName --icon assets\app.ico --add-binary '.build\ffmpeg.exe;bin' --add-data 'assets\app.ico;assets' main.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Copy-Item 'third_party\*.txt' -Destination dist -Force
Write-Output "Built: dist\$AppName.exe"
