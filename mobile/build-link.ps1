param(
    [string]$Name = 'XueJi-Android-Link-2.0.0'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.build\venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }

$work = Join-Path $root '.build\pack-link'
$spec = Join-Path $root '.build\spec-link'
New-Item -ItemType Directory -Force -Path $work, $spec | Out-Null

& $py -m PyInstaller --clean --noconfirm --onefile --windowed `
    --name $Name `
    --icon (Join-Path $root 'assets\app.ico') `
    --paths $root `
    --paths $PSScriptRoot `
    --add-data "$(Join-Path $PSScriptRoot 'library.html');." `
    --add-data "$(Join-Path $PSScriptRoot 'player.html');." `
    --distpath $PSScriptRoot `
    --workpath $work `
    --specpath $spec `
    (Join-Path $PSScriptRoot 'share.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }

$built = Join-Path $PSScriptRoot "$Name.exe"
Copy-Item -LiteralPath $built -Destination (Join-Path $PSScriptRoot 'XueJi-Android-Link.exe') -Force
Write-Output "Built: $built (and updated XueJi-Android-Link.exe)"
