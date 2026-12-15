# Run from any directory with JAVA_HOME, ANDROID_HOME and Gradle configured.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$NativeDir,
    [Parameter(Mandatory)][string]$Ndk,
    [Parameter(Mandatory)][string]$OrtAar,
    [ValidateSet('arm64-v8a','x86_64')][string]$Abi = 'arm64-v8a',
    [string]$Gradle = 'gradle',
    [string]$Python = 'python',
    [switch]$AdaptiveArm,
    [switch]$Offline
)
$ErrorActionPreference = 'Stop'
$runtime = (Resolve-Path -LiteralPath $OrtAar).Path
$jni = (Resolve-Path -LiteralPath (Join-Path $NativeDir 'liboffline_interpreter_jni.so')).Path
if ($AdaptiveArm -and $Abi -ne 'arm64-v8a') { throw 'AdaptiveArm requires arm64-v8a' }
$packageDir = if ($AdaptiveArm) { "$Abi-adaptive" } else { $Abi }
$out = Join-Path $PSScriptRoot "build/packages/$packageDir"
New-Item -ItemType Directory -Force $out | Out-Null
$noticeTool = Join-Path $PSScriptRoot '../tools/mobile_notices.py'
& $Python -B $noticeTool android $Ndk --output-dir "$out/assets"
if ($LASTEXITCODE) { throw 'Failed to generate Android notices' }
& "$Ndk/toolchains/llvm/prebuilt/windows-x86_64/bin/llvm-strip.exe" --strip-unneeded -o "$out/liboffline_interpreter_jni.so" $jni
if ($LASTEXITCODE) { throw 'Failed to strip JNI library' }
$libs = @('liboffline_interpreter_jni.so', 'libonnxruntime.so')
if ($AdaptiveArm) {
    $base = Split-Path $jni
    foreach ($lib in @('liboffline_arm_probe.so','liboffline_interpreter_kleidi.so')) {
        $dir = if ($lib -eq 'liboffline_arm_probe.so') { $base } else { "$base-kleidi" }
        & "$Ndk/toolchains/llvm/prebuilt/windows-x86_64/bin/llvm-strip.exe" --strip-unneeded -o "$out/$lib" "$dir/$lib"
        if ($LASTEXITCODE) { throw "Failed to strip $lib" }
        $libs += $lib
    }
}
$options = @("-PadaptiveArm=$($AdaptiveArm.IsPresent)", '-p', $PSScriptRoot, '--console=plain', '--max-workers=4', "-PnativeDir=$out", "-Pabi=$Abi", "-PortAar=$runtime")
if ($Offline) { $options += '--offline' }
& $Gradle @options ':sdk:assembleRelease'
if ($LASTEXITCODE) { throw 'AAR build failed' }
$aar = Join-Path $out 'offline-interpreter-engine-0.1.0-alpha.aar'
Copy-Item -LiteralPath "$PSScriptRoot/sdk/build/outputs/aar/sdk-release.aar" -Destination $aar -Force
$runtimeLock = (Resolve-Path "$PSScriptRoot/../third_party/mobile-runtime-lock.json").Path
& $Gradle @options "-PsdkAar=$aar" "-PruntimeLock=$runtimeLock" ':sample:assembleDebug' ':sample:assembleRelease'
if ($LASTEXITCODE) { throw 'Sample APK build failed' }
$apk = Join-Path $out 'sample-debug.apk'
Copy-Item -LiteralPath "$PSScriptRoot/sample/build/outputs/apk/debug/sample-debug.apk" -Destination $apk -Force
$unsigned = Join-Path $out 'sample-release-unsigned.apk'
Copy-Item -LiteralPath "$PSScriptRoot/sample/build/outputs/apk/release/sample-release-unsigned.apk" -Destination $unsigned -Force
& $Python -B $noticeTool android $Ndk --verify $aar $apk $unsigned
if ($LASTEXITCODE) { throw 'Missing or inconsistent notices in Android artifacts' }
foreach ($file in @($aar, $apk, $unsigned)) {
    $archive = [IO.Compression.ZipFile]::OpenRead($file)
    try {
        $root = if ($file -eq $aar) { 'jni' } else { 'lib' }
        foreach ($entry in $archive.Entries) {
            if ($entry.FullName -like "$root/$Abi/*.so" -and $entry.Name -notin $libs) {
                throw "Unexpected $($entry.FullName) in $file"
            }
        }
        foreach ($lib in $libs) {
            if ($archive.GetEntry("$root/$Abi/$lib").Length -le 0) { throw "Missing $Abi/$lib in $file" }
        }
    } finally { $archive.Dispose() }
    Get-FileHash -LiteralPath $file -Algorithm SHA256
}
