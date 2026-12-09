param(
    [string]$Name = '',
    [string]$DistDir = '',
    [switch]$CopyLegacyName
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.build\venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

if (-not $Name) {
    $ver = (& $py -c "import xueji; print(xueji.__version__)").Trim()
    $Name = "XueJi-Android-Link-$ver"
}
if (-not $DistDir) {
    $DistDir = Join-Path $root 'dist'
}

$work = Join-Path $root '.build\pack-link'
$spec = Join-Path $root '.build\spec-link'
New-Item -ItemType Directory -Force -Path $work, $spec, $DistDir | Out-Null

& $py -m PyInstaller --clean --noconfirm --onefile --windowed `
    --name $Name `
    --icon (Join-Path $root 'assets\app.ico') `
    --paths $root `
    --paths $PSScriptRoot `
    --add-data "$(Join-Path $PSScriptRoot 'library.html');." `
    --add-data "$(Join-Path $PSScriptRoot 'player.html');." `
    --distpath $DistDir `
    --workpath $work `
    --specpath $spec `
    (Join-Path $PSScriptRoot 'share.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }

$built = Join-Path $DistDir "$Name.exe"
if ($CopyLegacyName) {
    Copy-Item -LiteralPath $built -Destination (Join-Path $DistDir 'XueJi-Android-Link.exe') -Force
    Write-Output "Built: $built (and copied XueJi-Android-Link.exe)"
} else {
    Write-Output "Built: $built"
}
