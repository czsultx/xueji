param(
    [string]$AppName = '',
    [switch]$SkipTests,
    [switch]$OneFile,
    [switch]$Clean
)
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
    & $py -m pip install --target .build\packages -r requirements.txt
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
if (-not $ffmpeg) { throw 'Install imageio-ffmpeg first (see BUILD_ENV.md)' }

$ffmpegBin = Join-Path $PSScriptRoot '.build\ffmpeg.exe'
$needFfmpegCopy = $true
if (Test-Path -LiteralPath $ffmpegBin) {
    $existingFf = Get-Item -LiteralPath $ffmpegBin
    if ($existingFf.Length -eq $ffmpeg.Length -and $existingFf.LastWriteTimeUtc -eq $ffmpeg.LastWriteTimeUtc) {
        $needFfmpegCopy = $false
    }
}
if ($needFfmpegCopy) {
    Copy-Item -LiteralPath $ffmpeg.FullName -Destination $ffmpegBin -Force
}

$mpvBin = Join-Path $PSScriptRoot '.build\libmpv\libmpv-2.dll'
if (-not (Test-Path -LiteralPath $mpvBin)) {
    throw 'Install libmpv into .build\libmpv\libmpv-2.dll first; see BUILD_ENV.md'
}

$specDir = Join-Path $PSScriptRoot '.build\spec'
$workDir = Join-Path $PSScriptRoot '.build\work'
New-Item -ItemType Directory -Force -Path $specDir, $workDir | Out-Null

$icoPath = Join-Path $PSScriptRoot 'assets\app.ico'
$desktopUiDir = Join-Path $PSScriptRoot 'xueji\desktop_ui'
$mobileDir = Join-Path $PSScriptRoot 'mobile'
$mobileLibHtml = Join-Path $mobileDir 'library.html'
$mobilePlayHtml = Join-Path $mobileDir 'player.html'
$thirdPartyDir = Join-Path $PSScriptRoot 'third_party'
$modeFlag = if ($OneFile) { '--onefile' } else { '--onedir' }

$pyiArgs = @(
    '-m', 'PyInstaller',
    '--collect-all', 'pymediainfo',
    '--collect-all', 'webview',
    '--collect-all', 'pythonnet',
    '--collect-all', 'clr_loader',
    '--hidden-import', 'qrcode',
    '--hidden-import', 'qrcode.image.svg',
    '--hidden-import', 'share',
    '--hidden-import', 'catalog',
    '--exclude-module', 'pydoc',
    '--exclude-module', 'pydoc_data',
    '--exclude-module', 'doctest',
    '--exclude-module', 'win32ui',
    '--exclude-module', 'webview.platforms.cocoa',
    '--exclude-module', 'webview.platforms.gtk',
    '--exclude-module', 'webview.platforms.qt',
    '--exclude-module', 'webview.platforms.android',
    '--noconfirm', $modeFlag, '--windowed',
    '--name', $AppName,
    '--specpath', $specDir,
    '--workpath', $workDir,
    '--icon', $icoPath,
    '--paths', $PSScriptRoot,
    '--paths', $mobileDir,
    '--add-binary', "$ffmpegBin;bin",
    '--add-binary', "$mpvBin;bin",
    '--add-data', "$icoPath;assets",
    '--add-data', "$desktopUiDir;xueji\desktop_ui",
    '--add-data', "$mobileLibHtml;mobile",
    '--add-data', "$mobilePlayHtml;mobile",
    '--add-data', "$thirdPartyDir;third_party"
)
if ($Clean) { $pyiArgs += '--clean' }
$pyiArgs += (Join-Path $PSScriptRoot 'main.py')

& $py @pyiArgs
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }

if ($OneFile) {
    Copy-Item 'third_party\*.txt' -Destination dist -Force
    Write-Output "Built: dist\$AppName.exe"
} else {
    $appDist = Join-Path $PSScriptRoot "dist\$AppName"
    $internalDir = Join-Path $appDist '_internal'
    if (Test-Path -LiteralPath $internalDir) {
        # Strip debug symbols and unused non-x64 WebView2 loaders to trim bundle size.
        Get-ChildItem -LiteralPath $internalDir -Recurse -Filter '*.pdb' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
        foreach ($unusedArch in @('win-x86', 'win-arm64')) {
            Get-ChildItem -LiteralPath $internalDir -Recurse -Directory -Filter $unusedArch -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    Copy-Item 'third_party\*.txt' -Destination $appDist -Force
    Write-Output "Built: dist\$AppName\$AppName.exe"
}
