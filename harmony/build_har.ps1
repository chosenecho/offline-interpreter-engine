[CmdletBinding()]
param(
    [ValidateSet('arm64-v8a','x86_64')][string[]]$Targets = @('arm64-v8a','x86_64'),
    [string]$DevEcoRoot = 'C:\Program Files\Huawei\DevEco Studio',
    [switch]$AdaptiveArm,
    [string]$Python = 'python',
    [string]$Destination = (Join-Path $PSScriptRoot 'build/offline-interpreter.har')
)
$ErrorActionPreference = 'Stop'
$env:DEVECO_SDK_HOME = Join-Path $DevEcoRoot 'sdk'
$env:JAVA_HOME = Join-Path $DevEcoRoot 'jbr'
$env:PATH = "$DevEcoRoot/tools/node;$DevEcoRoot/tools/ohpm/bin;$DevEcoRoot/tools/hvigor/bin;$env:PATH"
$stage = Join-Path $PSScriptRoot ('build/har-project-' + ($Targets -join '_'))
New-Item -ItemType Directory -Force "$stage/sdk" | Out-Null
foreach ($item in @('AppScope','hvigor','hvigorfile.ts','build-profile.json5','oh-package.json5')) {
    Copy-Item -LiteralPath "$PSScriptRoot/$item" -Destination $stage -Recurse -Force
}
foreach ($item in @('src','hvigorfile.ts','Index.ets','build-profile.json5','oh-package.json5')) {
    Copy-Item -LiteralPath "$PSScriptRoot/sdk/$item" -Destination "$stage/sdk" -Recurse -Force
}
foreach ($abi in $Targets) {
    $libs = "$stage/sdk/libs/$abi"
    New-Item -ItemType Directory -Force $libs | Out-Null
    $plugin = "$libs/liboffline_ai_kleidi.so"
    if (Test-Path -LiteralPath $plugin) { Remove-Item -LiteralPath $plugin -Force }
    if ($AdaptiveArm -and $abi -eq 'arm64-v8a') {
        Copy-Item -LiteralPath "$PSScriptRoot/sdk/libs/$abi/liboffline_ai_kleidi.so" -Destination $plugin -Force
    }
    foreach ($lib in @('liboffline_ai_napi.so','libonnxruntime.so','libc++_shared.so')) {
        Copy-Item -LiteralPath "$PSScriptRoot/sdk/libs/$abi/$lib" -Destination $libs -Force
    }
}
$noticeTool = (Resolve-Path "$PSScriptRoot/../tools/mobile_notices.py").Path
$native = Join-Path $DevEcoRoot 'sdk/default/openharmony/native'
& $Python -B $noticeTool ohos $native --output-dir "$stage/sdk/src/main/resources/rawfile"
if ($LASTEXITCODE) { throw 'Failed to generate HarmonyOS notices' }
Push-Location $stage
try {
    & ohpm install
    if ($LASTEXITCODE) { throw 'ohpm install failed' }
    & "$DevEcoRoot/tools/node/node.exe" "$DevEcoRoot/tools/hvigor/bin/hvigorw.js" assembleHar --mode module -p module=sdk@default -p buildMode=release --no-daemon
    if ($LASTEXITCODE) { throw 'assembleHar failed' }
    $har = Get-ChildItem 'sdk/build/default/outputs/default' -Filter '*.har' -File
    if (@($har).Count -ne 1) { throw 'Expected one HAR output' }
    & $Python -B $noticeTool ohos $native --verify $har.FullName
    if ($LASTEXITCODE) { throw 'Missing or inconsistent notices in HAR' }
    $contents = & tar -tf $har.FullName
    foreach ($abi in $Targets) {
        foreach ($lib in @('liboffline_ai_napi.so','libonnxruntime.so','libc++_shared.so')) {
            if (-not ($contents -like "*/libs/$abi/$lib")) { throw "Missing $abi/$lib in HAR" }
        }
    }
    if ($AdaptiveArm -and $Targets -contains 'arm64-v8a' -and !($contents -like '*/libs/arm64-v8a/liboffline_ai_kleidi.so')) {
        throw 'Missing KleidiAI runtime in adaptive HAR'
    }
    if (!$AdaptiveArm -and ($contents -like '*/libs/arm64-v8a/liboffline_ai_kleidi.so')) {
        throw 'Unexpected KleidiAI runtime in portable HAR'
    }
    New-Item -ItemType Directory -Force (Split-Path $Destination -Parent) | Out-Null
    Copy-Item -LiteralPath $har.FullName -Destination $Destination -Force
    Write-Output $Destination
} finally { Pop-Location }
