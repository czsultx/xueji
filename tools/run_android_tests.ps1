$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$javac = Join-Path $root '.build\jdk\bin\javac.exe'
$java = Join-Path $root '.build\jdk\bin\java.exe'
$androidJar = Join-Path $root '.build\android\platform\android-35\android.jar'
$libvlcJar = Join-Path $root '.build\android\libvlc\classes.jar'
$outDir = Join-Path $root '.build\test-classes'

foreach ($req in @($javac, $java, $androidJar, $libvlcJar)) {
    if (-not (Test-Path $req)) {
        throw "Missing required Android build tool/dependency: $req"
    }
}

if (Test-Path $outDir) {
    Remove-Item -Recurse -Force $outDir
}
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$javaFiles = @(Get-ChildItem -Path (Join-Path $root 'mobile') -Filter '*.java' | ForEach-Object { $_.FullName })
$javaFiles += (Join-Path $root 'tests\java\AndroidUnitTests.java')

& $javac --release 11 -encoding UTF-8 -cp "$androidJar;$libvlcJar" -d $outDir @javaFiles
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

& $java -cp "$outDir;$androidJar;$libvlcJar" cn.xueji.mobile.AndroidUnitTests
exit $LASTEXITCODE
