param([string]$AppName = 'XueJi-1.10')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:PYTHONPATH = Join-Path $PSScriptRoot '.build\packages'
# Local Tcl copies also allow development under restricted desktop sandboxes.
$localTcl = Join-Path $PSScriptRoot '.build\tcl\tcl8.6'
$localTk = Join-Path $PSScriptRoot '.build\tcl\tk8.6'
if (Test-Path -LiteralPath $localTcl) { $env:TCL_LIBRARY = $localTcl }
if (Test-Path -LiteralPath $localTk) { $env:TK_LIBRARY = $localTk }
python -m pip install --target .build/packages pymediainfo==7.0.1 send2trash==2.2.0 pywin32==312
if ($LASTEXITCODE -ne 0) { throw 'MediaInfo installation failed' }
python tools\make_icon.py
if ($LASTEXITCODE -ne 0) { throw 'Icon creation failed' }
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
$ffmpeg = Get-ChildItem '.build\media-packages\imageio_ffmpeg\binaries\ffmpeg*.exe' | Select-Object -First 1
if (-not $ffmpeg) { throw 'Install imageio-ffmpeg into .build/media-packages first' }
Copy-Item -LiteralPath $ffmpeg.FullName -Destination '.build\ffmpeg.exe' -Force
if (-not (Test-Path '.build\libmpv\libmpv-2.dll')) { throw 'Install libmpv into .build/libmpv first; see README' }
python -m PyInstaller --collect-all pymediainfo --clean --noconfirm --onefile --windowed --name $AppName --icon assets\app.ico --add-binary '.build\ffmpeg.exe;bin' --add-binary '.build\libmpv\libmpv-2.dll;bin' --add-data 'assets\app.ico;assets' --add-data 'third_party;third_party' main.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
Copy-Item 'third_party\*.txt' -Destination dist -Force
Write-Output "Built: dist\$AppName.exe"
