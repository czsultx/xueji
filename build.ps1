param([string]$AppName = '', [switch]$SkipTests, [switch]$OneFile)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$venvPy = Join-Path $PSScriptRoot '.build\venv\Scripts\python.exe'
$py = if (Test-Path -LiteralPath $venvPy) { $venvPy } else { 'python' }

if (-not $AppName) {
    if ($OneFile) {
        $ver = (& $py -c "import xueji; print(xueji.__version__)").Trim()
        $shortVer = ($ver -split '\.')[0..1] -join '.'
        $AppName = "XueJi-$shortVer"
    } else {
        $AppName = 'XueJi'
    }
}

if (-not (Test-Path -LiteralPath $venvPy)) {
    $env:PYTHONPATH = Join-Path $PSScriptRoot '.build\packages'
    & $py -m pip install --target .build/packages pymediainfo==7.0.1 send2trash==2.2.0 pywin32==312
    if ($LASTEXITCODE -ne 0) { throw 'Desktop dependency installation failed' }
}

# Local Tcl copies also allow development under restricted desktop sandboxes.
$localTcl = Join-Path $PSScriptRoot '.build\tcl\tcl8.6'
$localTk = Join-Path $PSScriptRoot '.build\tcl\tk8.6'
if (Test-Path -LiteralPath $localTcl) { $env:TCL_LIBRARY = $localTcl }
if (Test-Path -LiteralPath $localTk) { $env:TK_LIBRARY = $localTk }

& $py tools\make_icon.py
if ($LASTEXITCODE -ne 0) { throw 'Icon creation failed' }

if (-not $SkipTests) {
    & $py -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
}

$ffmpeg = Get-ChildItem '.build\media-packages\imageio_ffmpeg\binaries\ffmpeg*.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $ffmpeg) {
    $ffmpegPath = (& $py -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())").Trim()
    if ($ffmpegPath -and (Test-Path -LiteralPath $ffmpegPath)) {
        $ffmpeg = Get-Item -LiteralPath $ffmpegPath
    }
}
if (-not $ffmpeg) { throw 'Install imageio-ffmpeg first' }
Copy-Item -LiteralPath $ffmpeg.FullName -Destination '.build\ffmpeg.exe' -Force

if (-not (Test-Path '.build\libmpv\libmpv-2.dll')) { throw 'Install libmpv into .build/libmpv first; see README' }

$specDir = Join-Path $PSScriptRoot '.build\spec'
New-Item -ItemType Directory -Force -Path $specDir | Out-Null

$icoPath = Join-Path $PSScriptRoot 'assets\app.ico'
$ffmpegBin = Join-Path $PSScriptRoot '.build\ffmpeg.exe'
$mpvBin = Join-Path $PSScriptRoot '.build\libmpv\libmpv-2.dll'
$desktopUiDir = Join-Path $PSScriptRoot 'xueji\desktop_ui'
$mobileDir = Join-Path $PSScriptRoot 'mobile'
$mobileLibHtml = Join-Path $mobileDir 'library.html'
$mobilePlayHtml = Join-Path $mobileDir 'player.html'
$thirdPartyDir = Join-Path $PSScriptRoot 'third_party'
$modeFlag = if ($OneFile) { '--onefile' } else { '--onedir' }

& $py -m PyInstaller --collect-all pymediainfo --collect-all webview --collect-all pythonnet --collect-all clr_loader --collect-all qrcode `
    --clean --noconfirm $modeFlag --windowed `
    --name $AppName --specpath $specDir --icon $icoPath `
    --paths $PSScriptRoot --paths $mobileDir `
    --hidden-import share --hidden-import catalog `
    --add-binary "$ffmpegBin;bin" `
    --add-binary "$mpvBin;bin" `
    --add-data "$icoPath;assets" `
    --add-data "$desktopUiDir;xueji\desktop_ui" `
    --add-data "$mobileLibHtml;mobile" `
    --add-data "$mobilePlayHtml;mobile" `
    --add-data "$thirdPartyDir;third_party" `
    (Join-Path $PSScriptRoot 'main.py')
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }

Copy-Item 'third_party\*.txt' -Destination dist -Force
if ($OneFile) {
    Write-Output "Built: dist\$AppName.exe"
} else {
    Copy-Item 'third_party\*.txt' -Destination "dist\$AppName" -Force
    Write-Output "Built: dist\$AppName\$AppName.exe"
}
