param(
    [string]$OutApk = (Join-Path $PSScriptRoot 'XueJi-Android.apk'),
    [string[]]$Abis = @('arm64-v8a'),
    [switch]$AllAbis
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$sdk = Join-Path $root '.build\android'
$out = Join-Path $sdk 'out'

if ($AllAbis) {
    $Abis = @('arm64-v8a', 'armeabi-v7a')
}

if (-not $env:JAVA_HOME -or -not (Test-Path (Join-Path $env:JAVA_HOME 'bin\javac.exe'))) {
    $localJdk = Join-Path $root '.build\jdk'
    if (Test-Path (Join-Path $localJdk 'bin\javac.exe')) {
        $env:JAVA_HOME = $localJdk
    }
}
$javac = if ($env:JAVA_HOME) { Join-Path $env:JAVA_HOME 'bin\javac.exe' } else { '' }
$jar = if ($env:JAVA_HOME) { Join-Path $env:JAVA_HOME 'bin\jar.exe' } else { '' }
$keytool = if ($env:JAVA_HOME) { Join-Path $env:JAVA_HOME 'bin\keytool.exe' } else { '' }
if (-not $javac -or -not (Test-Path $javac)) {
    throw 'JDK not found. Set JAVA_HOME or install portable JDK to .build\jdk (see BUILD_ENV.md).'
}
$env:PATH = "$(Join-Path $env:JAVA_HOME 'bin');$env:PATH"

$androidJar = Join-Path $sdk 'platform\android-35\android.jar'
$btRoot = Join-Path $sdk 'build-tools'
if (-not (Test-Path -LiteralPath $btRoot)) {
    throw "Android build-tools directory missing: $btRoot (see BUILD_ENV.md)"
}
$btDir = Get-ChildItem -LiteralPath $btRoot -Directory | Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
if (-not $btDir) {
    throw "No Android build-tools version found under: $btRoot (see BUILD_ENV.md)"
}
$aapt2 = Join-Path $btDir 'aapt2.exe'
$d8 = Join-Path $btDir 'd8.bat'
$zipalign = Join-Path $btDir 'zipalign.exe'
$apksigner = Join-Path $btDir 'apksigner.bat'
$vlcDir = Join-Path $sdk 'libvlc'
$vlcJar = Join-Path $vlcDir 'classes.jar'

foreach ($req in @($androidJar, $aapt2, $d8, $zipalign, $apksigner, $vlcJar)) {
    if (-not (Test-Path $req)) { throw "Missing build tool or dependency: $req" }
}

$versionName = '2.0.0'
$initPy = Join-Path $root 'xueji\__init__.py'
if (Test-Path -LiteralPath $initPy) {
    $m = [regex]::Match((Get-Content -LiteralPath $initPy -Raw), "__version__\s*=\s*['""]([^'""]+)['""]")
    if ($m.Success) { $versionName = $m.Groups[1].Value }
}

if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Force -Path "$out\classes", "$out\dex", "$out\gen" | Out-Null

Write-Output "1/6 Compiling resources (version $versionName)..."
& $aapt2 compile --dir (Join-Path $vlcDir 'res') -o (Join-Path $out 'vlc-res.zip')
if ($LASTEXITCODE -ne 0) { throw 'aapt2 compile libvlc res failed' }
$resInputs = @((Join-Path $out 'vlc-res.zip'))
$appRes = Join-Path $PSScriptRoot 'res'
if (Test-Path $appRes) {
    & $aapt2 compile --dir $appRes -o (Join-Path $out 'app-res.zip')
    if ($LASTEXITCODE -ne 0) { throw 'aapt2 compile app res failed' }
    $resInputs += (Join-Path $out 'app-res.zip')
}

& $aapt2 link -I $androidJar --manifest (Join-Path $PSScriptRoot 'AndroidManifest.xml') `
    --version-name $versionName `
    -A (Join-Path $vlcDir 'assets') --auto-add-overlay `
    --extra-packages org.videolan --java (Join-Path $out 'gen') `
    -o (Join-Path $out 'base.apk') @resInputs
if ($LASTEXITCODE -ne 0) { throw 'aapt2 link failed' }

Write-Output '2/6 Compiling Java sources...'
$sources = @(Get-ChildItem $PSScriptRoot -Filter '*.java' | Select-Object -ExpandProperty FullName)
$genSources = @(Get-ChildItem (Join-Path $out 'gen') -Recurse -Filter '*.java' | Select-Object -ExpandProperty FullName)
& $javac --release 11 -encoding UTF-8 -cp "$androidJar;$vlcJar" -d (Join-Path $out 'classes') @sources @genSources
if ($LASTEXITCODE -ne 0) { throw 'javac failed' }

& $jar cf (Join-Path $out 'app.jar') -C (Join-Path $out 'classes') .
if ($LASTEXITCODE -ne 0) { throw 'jar failed' }

Write-Output '3/6 Converting bytecode to DEX (d8)...'
& $d8 --release --min-api 29 --lib $androidJar --output (Join-Path $out 'dex') (Join-Path $out 'app.jar') $vlcJar
if ($LASTEXITCODE -ne 0) { throw 'd8 failed' }

Write-Output "4/6 Assembling APK with classes.dex and libvlc native libs ($($Abis -join ', '))..."
$py = if (Test-Path (Join-Path $root '.build\venv\Scripts\python.exe')) { Join-Path $root '.build\venv\Scripts\python.exe' } else { 'python' }
$abiArg = ($Abis -join ',')
$mergeScript = @'
import sys, zipfile
from pathlib import Path

base_apk, dex_dir, jni_dir, out_apk = map(Path, sys.argv[1:5])
abis = {a.strip() for a in sys.argv[5].split(',') if a.strip()}
include_all = 'all' in abis or not abis

with zipfile.ZipFile(base_apk, 'r') as zin, zipfile.ZipFile(out_apk, 'w') as zout:
    for info in zin.infolist():
        data = zin.read(info.filename)
        zout.writestr(info.filename, data, compress_type=info.compress_type)
    for dex in sorted(dex_dir.glob('*.dex')):
        zout.write(dex, dex.name, compress_type=zipfile.ZIP_DEFLATED)
    for so in sorted(jni_dir.rglob('*.so')):
        rel = so.relative_to(jni_dir).as_posix()
        abi = rel.split('/', 1)[0]
        if include_all or abi in abis:
            zout.write(so, f'lib/{rel}', compress_type=zipfile.ZIP_DEFLATED)
'@
$mergeFile = Join-Path $out 'merge_apk.py'
Set-Content -Path $mergeFile -Value $mergeScript -Encoding UTF8
& $py $mergeFile (Join-Path $out 'base.apk') (Join-Path $out 'dex') (Join-Path $vlcDir 'jni') (Join-Path $out 'unsigned.apk') $abiArg
if ($LASTEXITCODE -ne 0) { throw 'APK assembly failed' }

Write-Output '5/6 Aligning and signing APK...'
& $zipalign -f -p 4 (Join-Path $out 'unsigned.apk') (Join-Path $out 'aligned.apk')
if ($LASTEXITCODE -ne 0) { throw 'zipalign failed' }

$ks = Join-Path $sdk 'xueji-mobile.jks'
$passFile = Join-Path $sdk 'keystore.pass'
$ksPass = $env:XUEJI_APK_KEYSTORE_PASS
if (-not $ksPass) {
    if (Test-Path -LiteralPath $passFile) {
        $ksPass = (Get-Content -LiteralPath $passFile -Raw).Trim()
    } elseif (Test-Path -LiteralPath $ks) {
        throw "Keystore exists at $ks, but neither XUEJI_APK_KEYSTORE_PASS nor $passFile is configured (see BUILD_ENV.md)."
    } else {
        $ksPass = [Guid]::NewGuid().ToString('N')
        Set-Content -Path $passFile -Value $ksPass -Encoding ASCII -NoNewline
    }
}
if (-not (Test-Path $ks)) {
    & $keytool -genkeypair -keystore $ks -alias mobile -keyalg RSA -keysize 2048 -validity 10000 `
        -storepass $ksPass -keypass $ksPass -dname 'CN=XueJi Mobile, OU=XueJi, O=XueJi, L=Local, ST=Local, C=CN'
    if ($LASTEXITCODE -ne 0) { throw 'keytool failed' }
}

& $apksigner sign --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true --v4-signing-enabled false `
    --ks $ks --ks-key-alias mobile --ks-pass "pass:$ksPass" --key-pass "pass:$ksPass" `
    --out $OutApk (Join-Path $out 'aligned.apk')
if ($LASTEXITCODE -ne 0) { throw 'apksigner sign failed' }

Write-Output '6/6 Verifying APK signature and metadata...'
& $apksigner verify --verbose $OutApk
if ($LASTEXITCODE -ne 0) { throw 'apksigner verify failed' }
& $aapt2 dump badging $OutApk | Select-Object -First 10
$apkMb = [math]::Round((Get-Item -LiteralPath $OutApk).Length / 1MB, 2)
Write-Output "Built successfully: $OutApk ($apkMb MB)"
