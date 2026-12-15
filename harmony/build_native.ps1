# Build from pinned sources in an isolated ASCII staging tree. Publish only after all selected ABIs succeed.
[CmdletBinding()]
param(
    [ValidateSet('arm64-v8a','x86_64')][string[]]$Targets = @('arm64-v8a','x86_64'),
    [switch]$EnableVulkan,
    [switch]$KleidiAI,
    [switch]$AdaptiveArm,
    [string]$KleidiSource = $env:OI_KLEIDI_SOURCE,
    [ValidateRange(1,64)][int]$Jobs = 6,
    [string]$Python = 'python',
    [string]$DevEcoRoot = 'C:\Program Files\Huawei\DevEco Studio',
    [string]$CacheRoot = (Join-Path $env:USERPROFILE '.cache/offline-interpreter-native')
)
$ErrorActionPreference = 'Stop'
if ($AdaptiveArm -and $KleidiAI) { throw 'Use AdaptiveArm or KleidiAI, not both.' }
if ($EnableVulkan) { throw 'This build uses the CPU llama backend. Vulkan is not implemented.' }
if (-not $Targets -or ($Targets | Select-Object -Unique).Count -ne $Targets.Count) {
    throw 'Specify at least one ABI, with no duplicates.'
}
$native = Join-Path $DevEcoRoot 'sdk/default/openharmony/native'
$cmake = Join-Path $native 'build-tools/cmake/bin/cmake.exe'
$ninja = Join-Path $native 'build-tools/cmake/bin/ninja.exe'
$strip = Join-Path $native 'llvm/bin/llvm-strip.exe'
$toolchain = Join-Path $native 'build/cmake/ohos.toolchain.cmake'
foreach ($p in @($cmake,$ninja,$strip,$toolchain)) {
    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { throw "Missing OHOS build tool: $p" }
}
$pin = (Get-Content -LiteralPath (Join-Path $PSScriptRoot '../cmake/llama-revision.txt') -Raw).Trim()
if ($pin -notmatch '^[0-9a-f]{40}$') { throw 'Invalid ../cmake/llama-revision.txt' }
$llama = Join-Path $CacheRoot "llama-$pin"
New-Item -ItemType Directory -Force $CacheRoot | Out-Null
$work = Join-Path $CacheRoot ("build-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed ($LASTEXITCODE): $($Arguments -join ' ')" }
}
try {
    if (-not (Test-Path -LiteralPath $llama)) {
        $fetch = Join-Path $work 'llama-fetch'
        Invoke-Checked git @('init','-q',$fetch)
        Invoke-Checked git @('-C',$fetch,'fetch','--depth=1','--no-tags','https://github.com/ggml-org/llama.cpp.git',$pin)
        Invoke-Checked git @('-C',$fetch,'checkout','--detach','FETCH_HEAD')
        [IO.Directory]::Move($fetch, $llama)
    }
    if (-not (Test-Path -LiteralPath (Join-Path $llama 'include/llama.h') -PathType Leaf)) {
        throw "Incomplete pinned llama.cpp cache: $llama. Correct or move it aside, then retry."
    }
    $headSha = & git -C $llama rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $headSha -ne $pin) { throw "Wrong pinned llama.cpp checkout: $llama" }
    $dirty = & git -C $llama status --porcelain --untracked-files=all
    if ($LASTEXITCODE -ne 0 -or $dirty) { throw "Modified/unreadable pinned llama.cpp checkout: $llama" }

    # Stage native sources only. Do not copy build trees, libraries or local weights.
    $src = Join-Path $work 'native-core'
    $platform = Join-Path $src 'harmony/sdk/src/main'
    New-Item -ItemType Directory -Force $platform | Out-Null
    foreach ($part in @('CMakeLists.txt','cmake','include','src','third_party')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot "../$part") -Destination $src -Recurse
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'CMakeLists.txt') -Destination (Join-Path $src 'harmony')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'sdk/src/main/cpp') -Destination $platform -Recurse
    $outputs = @()
    $ortVer = '1.16.3'
    $ortCacheRoot = Join-Path $CacheRoot "ort-ohos-$ortVer"
    $stlTriples = @{ 'arm64-v8a' = 'aarch64-linux-ohos'; 'x86_64' = 'x86_64-linux-ohos' }
    foreach ($abi in $Targets) {
        $runtime = Join-Path $work "runtime-$abi/libonnxruntime.so"
        Invoke-Checked $Python @('-B', "$PSScriptRoot/../tools/prepare_ohos_runtime.py", $ortCacheRoot, $abi, $runtime)
        $cppShared = Join-Path $native ("llvm/lib/" + $stlTriples[$abi] + "/libc++_shared.so")
        if (-not (Test-Path -LiteralPath $cppShared -PathType Leaf)) { throw "Missing $cppShared" }
        $outputs += @{ Path=$runtime; Dest=(Join-Path $PSScriptRoot "sdk/libs/$abi/libonnxruntime.so") }
        $outputs += @{ Path=$cppShared; Dest=(Join-Path $PSScriptRoot "sdk/libs/$abi/libc++_shared.so") }
    }
    foreach ($abi in $Targets) {
        $variants = @('base')
        if ($AdaptiveArm -and $abi -eq 'arm64-v8a') { $variants += 'kleidi' }
        foreach ($variant in $variants) {
            $plugin = $variant -eq 'kleidi'
            $argsAbi = if ($abi -eq 'arm64-v8a' -and ($KleidiAI -or $plugin)) {
                @('-DGGML_CPU_KLEIDIAI=ON', '-DCMAKE_C_FLAGS=-O3 -march=armv8.2-a+dotprod+fp16+i8mm+bf16 -D_GNU_SOURCE',
                  '-DCMAKE_CXX_FLAGS=-O3 -march=armv8.2-a+dotprod+fp16+i8mm+bf16 -D_GNU_SOURCE')
            } elseif ($abi -eq 'arm64-v8a') {
                @('-DGGML_CPU_KLEIDIAI=OFF','-DCMAKE_C_FLAGS=-O3 -D_GNU_SOURCE','-DCMAKE_CXX_FLAGS=-O3 -D_GNU_SOURCE')
            } else {
                @('-DGGML_CPU_KLEIDIAI=OFF','-DGGML_AVX=ON','-DGGML_AVX2=ON','-DGGML_FMA=ON','-DGGML_F16C=ON',
                  '-DCMAKE_C_FLAGS=-mavx2 -mfma -mf16c -D_GNU_SOURCE','-DCMAKE_CXX_FLAGS=-mavx2 -mfma -mf16c -D_GNU_SOURCE')
            }
            if ($plugin) { $argsAbi += '-DOI_ARM_PLUGIN=ON' }
            elseif ($AdaptiveArm -and $abi -eq 'arm64-v8a') { $argsAbi += '-DOI_ARM_DISPATCH=ON' }
            if (($plugin -or $KleidiAI) -and $KleidiSource) { $argsAbi += "-DFETCHCONTENT_SOURCE_DIR_KLEIDIAI=$KleidiSource" }
            $dir = Join-Path $work "out-$abi-$variant"
            Invoke-Checked $cmake (@('-G','Ninja',"-DCMAKE_MAKE_PROGRAM=$ninja",'-S',$src,'-B',$dir,
                "-DCMAKE_TOOLCHAIN_FILE=$toolchain","-DOHOS_ARCH=$abi",'-DOHOS_STL=c++_static',
                '-DCMAKE_BUILD_TYPE=Release','-DOFFLINE_AI_BUILD_HARMONY=ON','-DENABLE_LLAMA_CPP=ON',"-DLLAMA_CPP_DIR=$llama") + $argsAbi)
            Invoke-Checked $cmake @('--build',$dir,'--parallel',[string]$Jobs,'--target','offline_ai_napi')
            $lib = if ($plugin) { 'liboffline_ai_kleidi.so' } else { 'liboffline_ai_napi.so' }
            $p = Join-Path $dir $lib
            if (-not (Test-Path -LiteralPath $p -PathType Leaf) -or (Get-Item $p).Length -le 0) {
                throw "Missing or empty $abi output: $p"
            }
            Invoke-Checked $strip @('--strip-unneeded',$p)
            $outputs += @{ Path=$p; Dest=(Join-Path $PSScriptRoot "sdk/libs/$abi/$lib") }
        }
    }
    foreach ($f in $outputs) {
        New-Item -ItemType Directory -Force (Split-Path $f.Dest) | Out-Null
        Copy-Item -LiteralPath $f.Path -Destination $f.Dest -Force
    }

    Write-Output "Built native targets at llama.cpp $pin + standalone ORT $ortVer : $($outputs.Dest -join ', ')"
} finally {
    # Only this invocation's generated scratch directory, not the pinned cache or old artifacts.
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
}
