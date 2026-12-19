# 移动端构建与接入

在 Windows PowerShell 中从引擎根目录运行。先按 [README](../README.md) 准备锁定的 llama.cpp 检出。使用本地缓存时，可直接指定干净检出目录。模型和录音不随包分发。下文构建脚本需要 Python 3.10 以上版本，默认使用 PATH 中的 `python`，也可以加 `-Python <解释器路径>`。

## 从预览包生成独立工程

使用可信的引擎 ZIP 和 Python 3.10 以上版本。请使用与预览包内 `REVISION` 对应的独立仓库工具，或从包内 `source/` 目录运行。工具校验文件集合和哈希，在新目录写入两个示例工程、SDK、模型准备工具和第三方声明。目标目录已存在时停止。请在构建前核对哈希，构建过程会增加本地文件。

~~~powershell
python -B tools/prepare_samples.py ./preview.zip out/consumers
python -B tools/audit_preview.py out/consumers
gradle -p out/consumers/android :sample:assembleDebug :sample:assembleRelease
Push-Location out/consumers/harmony
try {
    ohpm install
    devecocli build --modules entry
} finally { Pop-Location }
~~~

Android 工程只包含 sample 模块和本地 AAR。依赖已缓存时可加 `--offline`。鸿蒙工程用 `entry/libs/offline-interpreter.har`，默认选择通用版。在支持相关 ARM 扩展的设备上测试优化版，可在生成命令末尾加 `--kleidi` 并指定新的输出目录。要在设备安装鸿蒙示例，请先在本地配置调试签名。

若直接取得已生成的示例 ZIP，解压后从上面的构建命令开始，把路径替换为解压得到的目录。实际运行前阅读包内 README 和模型说明。

## Android

验证环境使用 NDK 30.0.16248370、SDK Platform 37、Gradle 9.9.3、AGP 9.5.3 和 Android Studio JBR。示例最低 API 31。先将 Gradle 和 Ninja 加入 PATH。以下命令下载运行库并构建 ARM64 版本。

~~~powershell
$env:ANDROID_HOME = "$env:LOCALAPPDATA/Android/Sdk"
$env:JAVA_HOME = 'C:/Program Files/Android/Android Studio/jbr'
$ndk = "$env:ANDROID_HOME/ndk/30.0.16248370"
$abi = 'arm64-v8a'
python tools/build.py android --sdk $ndk --llama out/llama --out out --abi $abi
$url = 'https://repo.maven.apache.org/maven2/com/microsoft/onnxruntime/onnxruntime-android/1.22.0/onnxruntime-android-1.22.0.aar'
Invoke-WebRequest -Uri $url -OutFile out/ort.aar
./android/build_sdk.ps1 -NativeDir "out/android/$abi/Release" -Ndk $ndk -OrtAar out/ort.aar -Abi $abi
~~~

默认构建继续生成通用 AAR。要生成自适应 ARM64 包，先执行上面的通用原生构建，再用同一个输出根目录运行以下命令。将环境变量 OI_KLEIDI_SOURCE 指向包含 kai/ 的本地源码目录，CMake 会核对源码摘要。

~~~powershell
python tools/build.py android --sdk $ndk --llama out/llama --out out --abi arm64-v8a --kleidi --kleidi-source $env:OI_KLEIDI_SOURCE
./android/build_sdk.ps1 -NativeDir out/android/arm64-v8a/Release -Ndk $ndk -OrtAar out/ort.aar -Abi arm64-v8a -AdaptiveArm
~~~

使用同一提交、NDK 和配置构建两套库。脚本从 Release 读取通用 JNI 与检测库，从 Release-kleidi 读取优化 JNI。自适应包写入 `android/build/packages/arm64-v8a-adaptive/`。独立运行 Release-kleidi 中的命令行工具仍要求支持对应指令。

SDK 首次初始化时根据系统报告的 ARM 指令能力选择 JNI。仅在检测通过时加载优化库，指令不足、检测库或优化库无法链接时加载通用库。通用库加载失败会向调用者报错。通过 `Interpreter.nativeVariant` 查看当前进程加载的是 `portable` 还是 `kleidi`。此值不代表每个算子均已加速。实际延迟和质量需在目标设备上测量。

可在主机上用 Kotlin 编译器验证选择逻辑。

~~~powershell
kotlinc android/sdk/src/main/java/org/offlineinterpreter/NativeSelection.kt tests/NativeSelectionTest.kt -include-runtime -d out/selection.jar
java -jar out/selection.jar
~~~

Gradle 校验原始运行库 AAR 和 Release 示例运行时两个 JAR 的 SHA-256。输出位于 `android/build/packages/<ABI>/`，包括仅含该 ABI 的 SDK、引用该 SDK 的本地调试 APK 和未签名 Release APK。预览包只收录未签名 APK。切换到模拟器时两次构建均使用 `x86_64`。如有缓存可加 `-Offline`。

将 AAR 放进应用模块的 libs 目录，在 Gradle 中加入 `implementation files('libs/offline-interpreter-engine-0.1.0-alpha.aar')`。使用 Kotlin，避免重复引入同名 ONNX Runtime 库。仅托管模式需要应用声明和动态申请 RECORD_AUDIO。

~~~kotlin
// 在工作线程执行。回调中将需要的结果交给宿主。
Interpreter(listener).use { sdk ->
    sdk.load(modelDirectory, tts = true)
    sdk.start("zh")
    for (frame in realTimeFrames) sdk.push(frame)
    sdk.finish()
}
~~~

参见 [示例 Activity](../android/sample/src/main/java/org/offlineinterpreter/demo/MainActivity.kt) 和 [托管音频](../android/sdk/src/main/java/org/offlineinterpreter/Microphone.kt)。调试应用包名为 `org.offlineinterpreter.demo`，数据放入应用私有的 `files/models` 和 `files/input.pcm`。

## HarmonyOS

工程目标为 26.0.0，验证所用 DevEco Native SDK 的组件版本为 26.0.1.130。脚本从锁定的修订号查找或拉取 llama.cpp，按 ABI 校验 ONNX Runtime 1.16.3 动态库并复制 SDK 所带的 C++ 运行库。HAR 的 ArkTS 入口为 [Index.ets](../harmony/sdk/Index.ets)。

~~~powershell
./harmony/build_native.ps1
./harmony/build_har.ps1
New-Item -Force -ItemType Directory harmony/sample/entry/libs
Copy-Item harmony/build/offline-interpreter.har harmony/sample/entry/libs/
Push-Location harmony/sample
try {
    ohpm install
    devecocli build --modules entry
} finally { Pop-Location }
~~~

默认生成 ARM64 与 x86_64 包。两个脚本均可传 `-Targets arm64-v8a` 只打包 ARM64。可选 `-KleidiAI` 使用原 App 的 ARM 指令集优化，要求目标支持 dotprod、FP16、i8mm 和 BF16，未验证的设备请使用默认配置。x86_64 的鸿蒙音频包使用 AVX2。使用 `-CacheRoot` 可指定原生依赖缓存。

在模块的 oh-package.json5 加入依赖 `"offline-interpreter-engine": "file:./libs/offline-interpreter.har"`，移除重复的 .so 引用。使用 `import { Microphone, PcmInterpreter } from 'offline-interpreter-engine'`。麦克风模式需声明并申请 ohos.permission.MICROPHONE。参见[示例页面](../harmony/sample/entry/src/main/ets/pages/Index.ets)。未配置签名时构建产生未签名 HAP。

### 核对鸿蒙运行库

原生构建从 `<CacheRoot>/ort-ohos-1.16.3/` 读取 `onnxruntime-ohos-<ABI>-1.16.3.zip`。首次联网时自动下载缺少的 ZIP。离线构建先放入[锁定清单](../third_party/mobile-runtime-lock.json)所列的原始 ZIP，旧版已解压的 .so 不能替代。构建前会比对原包 SHA-256、版本、提交号、C API 头、许可、声明和动态库，再提取所需文件。校验失败时保留原缓存，核实后将异常文件移出缓存目录再重试。

## 单独核对移动端声明

打包脚本将 UTF-8 文本 `offline_interpreter_notices.txt` 放进 SDK 和示例。Android 使用 assets，鸿蒙使用 rawfile。SDK 构建时会重新读取文件，打包时还会核对应用中保留的副本。可用打包时同一套 NDK 和鸿蒙原生 SDK 核对自己的应用。详情见[第三方清单](../THIRD_PARTY_NOTICES.md#mobile-notice-delivery-and-provenance)。

~~~powershell
python -B tools/mobile_notices.py android $ndk --verify android/build/packages/arm64-v8a/offline-interpreter-engine-0.1.0-alpha.aar android/build/packages/arm64-v8a/sample-release-unsigned.apk
python -B tools/mobile_notices.py ohos "$env:DEVECO_SDK_HOME/default/openharmony/native" --verify harmony/build/offline-interpreter.har harmony/sample/entry/build/default/outputs/default/entry-default-unsigned.hap
~~~

## 打包本地候选版

先在干净的引擎仓库内用同一提交构建上述 AAR、通用 HAR、两个未签名示例以及双端 ARM64 原生程序。Android 构建时的 `--out` 与下方的 `--native` 都指向 `out`。桌面上另有旧版产物时，先在新检出目录重新构建。工具可核对样例与库的内容一致，无法从已有二进制反推编译时的源码版本。

~~~powershell
$ohos = "$env:DEVECO_SDK_HOME/default/openharmony/native"
python -B tools/build.py ohos --sdk $ohos --llama out/llama --out out --abi arm64-v8a
python -B tools/package_preview.py --ndk $ndk --ohos $ohos --native out --output out/delivery --archives
python -B tools/audit_preview.py out/delivery/offline-interpreter-engine-v0.1.0-alpha.zip
python -B tools/audit_preview.py --samples out/delivery/offline-interpreter-samples-v0.1.0-alpha.zip
~~~

输出目录必须尚未创建。`--archives` 生成独立源码、引擎 SDK 和通用示例三个 ZIP，各有同名的 `.sha256` 文件。源码 ZIP 与 SDK 内的 `source.zip` 逐字节相同，按归档中的提交号与 Git 树逐文件比对。示例从已经封装的 SDK 提取。省略 `--archives` 可得到原来的展开目录。使用同一组输入文件时，外层 ZIP 文件顺序、时间和权限固定。完整重编译还会受工具链及内层产物影响。

只需导出源码时运行 `python -B tools/package_source.py --output out/source-release`。在对应提交运行 `python -B tools/package_source.py --verify out/source-release/offline-interpreter-engine-source-v0.1.0-alpha.zip`。这项核对只覆盖本次提交的文件，公开仓库之前还要审查历史和上游许可。

另有优化版时，在打包命令中同时提供 `--kleidi-har` 和 `--kleidi-hap`，指定单独构建的 ARM64 HAR 及使用它的 HAP。后者只用于比对。保留根目录通用版及对应示例。二进制分发范围、模型来源和真机验收仍须单独核对，见[第三方清单](../THIRD_PARTY_NOTICES.md)及[验证记录](validation.md)。

## 用示例核对音频行为

两端示例默认译成中文。选定目标语言后再启动，反向测试请选英语并提供中文输入。每张字幕显示说话人标识、原文和译文。

| 操作 | 预期行为 |
| --- | --- |
| 外部 PCM 回放 | 读取私有目录 `files/input.pcm`，按 40 毫秒送入 16 kHz 单声道小端 PCM16。回调统计合成采样点，不请求麦克风权限，不自动播放 |
| 本人过滤 | 默认关闭。开启前在同一目录准备 1 至 30 秒的 `self.pcm`，格式与输入相同，只含经授权的本人语音。SDK 在内存注册，示例不会录制或保存一份副本。宿主负责清理自己的输入文件 |
| 麦克风听译 | 授权后启动。切换暂停和恢复，检查暂停前的音频不会继续播出。拒绝权限后应可继续用外部 PCM |
| 仅字幕 | 需要麦克风权限，可以不提供 TTS 模型。没有播报和声卡输出 |
| 耳机断连或播放中断 | 检查 `outputMuted` 提示与字幕，监听手机是否外放。Android 需要重新启动听译。鸿蒙下次创建播放流时重新检查媒体输出 |
| 切后台 | 示例停止当前任务，返回后手动启动新会话。验证停止期间没有旧字幕和播报 |

鸿蒙 `Microphone.enrollPcm(samples)` 接收归一化浮点样本，在 `load` 成功后、`start` 之前等待其返回。Android 把相同样本传给 `Microphone.start` 的 `voiceprint` 参数。Android 的五参数重载还接收 `stillRequested`，模型加载后、启动采集前会复核请求是否仍有效。

遇到鸿蒙重播无声时，查看本应用 `OhosAudio` 日志中的 `output muted` 原因。若为 `no_private_route`，请检查耳机是否已选作媒体输出。仅有通话路由、扬声器或同时包含公开输出的组合均会拒绝播放。`route_changed`、`interrupted` 和 `renderer_stalled` 分别表示路由变化、系统强制中断和等待写入时连续 3 秒无进展。日志不包含语音、译文或设备名称。合成成功不代表听到了声音。

## 设备验证

分别使用 tools/build.py 的 Android 或鸿蒙目标生成测试程序。鸿蒙目标的 `--sdk` 指向 DevEco Studio 下的 `sdk/default/openharmony/native`。下面仅执行无需模型的原生测试，设备必须已授权调试并允许在临时目录执行程序。

~~~powershell
python tools/device_tests.py android out/android/arm64-v8a/Release --serial DEVICE_ID
python tools/device_tests.py ohos out/ohos/arm64-v8a/Release --serial DEVICE_ID
~~~

可用 `--tool` 指定 adb 或 hdc 路径。x86_64 设备需要对应构建和 `--abi x86_64`。推理测试另需模型和相同 ABI 的运行库。设备交付前检查权限拒绝、来电、断连、息屏、恢复和反复启停。不要把模拟器的延迟当作手机性能。

### 鸿蒙签名测试应用

如果设备禁止执行临时目录中的程序，命令行会返回 126。此时改用测试 HAP。它将相同的四个测试入口编入独立的 `liboi_tests.so`，使用工作线程和应用私有缓存目录，无需麦克风权限、模型或音频样本。源文件在关闭断言时会拒绝编译。请在单独的调试应用运行，断言失败会终止该进程。

从源码构建时，在引擎仓库根目录运行下列命令。使用本地预览包时，改用 [START_HERE](../START_HERE.md) 中的生成命令。

~~~powershell
python tools/build.py ohos --sdk "$env:DEVECO_SDK_HOME/default/openharmony/native" --llama out/llama --out out
python tools/prepare_harmony_tests.py out/ohos/arm64-v8a/Release out/harmony-tests
Push-Location out/harmony-tests
try { devecocli build --modules entry } finally { Pop-Location }
~~~

生成器要求全新目录。默认包名为 `org.offlineinterpreter.validation`，可用 `--bundle` 指定自己的测试包名。用 DevEco Studio 打开生成目录，为该包配置本地调试签名并在授权设备上运行。保持应用在前台，等到测试页显示 4 / 4 通过。签名文件和本地签名配置留在测试目录，勿提交。

用 `hdc -t DEVICE_ID shell "hilog -T OiValidation -z 100"` 获取日志。按本次页面启动时间戳分组，检查 `test_native_core`、`test_core_logic`、`test_property_suite`、`test_sdk` 都有 `END` 且返回码为 0，最后有 `DONE 4/4`。中途退出、只有 BEGIN 或缺少本次结果都不能视为通过。真实模型与音频需另行验收。

### 鸿蒙应用内静音回放

部分真机禁止执行临时目录中的 CLI。使用同一预览包中的测试库和生成器，可以在没有录音、联网权限的测试 HAP 内运行真实模型。它只处理应用私有目录中的合成 PCM。选择普通版时仍然只执行上述四组测试。

从干净源码构建时，先按照前文准备 `harmony/sdk/libs/arm64-v8a` 和 `out/ohos/arm64-v8a/Release`。从 SDK ZIP 构建时，改用 [START_HERE](../START_HERE.md) 中的路径。将包名改成测试签名对应的独立调试包名，参数在生成和传输时须保持一致。

~~~powershell
$sdk = "$env:DEVECO_SDK_HOME/default/openharmony/native"
$app = 'org.offlineinterpreter.validation'
python -B tools/prepare_harmony_tests.py out/ohos/arm64-v8a/Release out/harmony-replay --bundle $app --replay-runtime harmony/sdk/libs/arm64-v8a --ohos $sdk
Push-Location out/harmony-replay
try { devecocli build --modules entry } finally { Pop-Location }
~~~

生成器校验两份运行库和工具链声明，打包对应声明。按上节配置本地调试签名，安装并打开应用，等待四组测试通过。预先用 `tools/generate_fixtures.py` 生成两份合成语音和参考标注，准备含 TTS 的完整模型。只将允许传输的公开测试数据放到设备。

~~~powershell
python -B tools/harmony_replay.py --serial DEVICE_ID --bundle $app --fixtures out/fixtures stage --models out/models
~~~

脚本只访问指定调试应用的 files 目录。首次传输到新的临时目录，逐文件比对 SHA-256 后再改名为 `oi-validation`。如果目标已经存在，只核对内容，不替换文件。中断时可能保留脚本打印的 `oi-upload-...` 目录。测试 HAP 本身不含模型和样本。

在页面选择声纹对照、1 分钟短测或 30 分钟连续测试，保持前台。声纹对照会在两个独立会话中分别关闭和开启过滤，完整评分要求重复三对。连续回放会完成最后一轮样本，运行时间略长于所选时长。停止按钮会请求取消，模型加载或收尾时可能需要等待；取消或退出产生的未完成报告不能计入验收。仅当应用提示回放完成时，用页面显示的纯数字报告编号取回对应文件。每次使用新目录。

~~~powershell
python -B tools/harmony_replay.py --serial DEVICE_ID --bundle $app --fixtures out/fixtures collect --run-id RUN_ID --mode speaker --reports out/harmony-speaker-1
python -B tools/harmony_replay.py --serial DEVICE_ID --bundle $app --fixtures out/fixtures collect --run-id RUN_ID --mode short --reports out/harmony-short
python -B tools/harmony_replay.py --serial DEVICE_ID --bundle $app --fixtures out/fixtures collect --run-id RUN_ID --mode long --reports out/harmony-long
~~~

脚本在取回报告前后核对哈希，在本地写出 `summary.json`。声纹对照的原始报告包含合成样本字幕。回放输入、模型缓存和报告留在调试应用私有目录，检查完毕后由测试者按需清理。应用内回放走外部 PCM 路径，实际采集、耳机播报、断连及后台运行另行验收。

## 带模型设备回放

### 断句与延迟回归

整段词错误率为零时，词仍可能被分到错误的句子。对有逐句标注的固定样本，可以同时检查参考句界与延迟。

~~~powershell
python tools/score_replay.py --metrics-dir out/reports --fixtures-dir out/fixtures --gate --gate-require-ref-boundaries
~~~

此选项要求归一化后的完整词序一致，并且参考句子之间的每个词位置都出现分段。额外分段单独报告，允许长句拆分。无标注或词序不一致时无法按位置比较，严格检查会失败。普通 `--gate` 仍沿用原阈值。对每轮数据分别检查，保留超时轮次。

新版报告的 `partials` 数组记录每次成功的中间识别。用 `inputEndMs` 定位该步已处理的音频末尾，用 `startRelMs` 和 `doneRelMs` 定位推理起止时间，`committed` 是该步提交的句数。翻译完成时间取 `turns[].translationDoneRelMs`。前者是估算的音频时间，后者是相对回放开始的墙钟时间。只有按实时速度回放才适合对照。中间步骤不写入识别文本，最终报告仍含原文和译文。

### 设备命令行

鸿蒙的 libonnxruntime.so 依赖同架构的 libc++_shared.so。两者须放在同一目录，脚本在传输前检查并一起发送。Android 使用独立的运行库文件。请使用第三份或更新的本地预览包，旧版鸿蒙 CLI 目录缺少该依赖。

用 [device_replay.py](../tools/device_replay.py) 运行合成语音样本。它先校验本地模型和 ELF 架构，再向指定测试设备的独立临时目录传入权重、运行库、CLI 和音频。输入文件名限 ASCII 字母、数字、下划线和短横线。设备需留出权重、缓存和报告空间。只使用允许传到该设备的样本。正常结束或失败时会尝试清理本次目录，设备断连可能残留文件。本地报告包含原文和译文。

~~~powershell
$a = 'arm64-v8a'
$inputs = @('out/fixtures/01_single_speaker_talk.pcm','out/fixtures/02_two_speaker_dialog.pcm')
python tools/device_replay.py android "out/android/$a/Release" --serial ANDROID_ID --models out/models --tts --runtime "android/sdk/build/staged/jni/$a/libonnxruntime.so" --input $inputs --reports out/android-reports
python tools/device_replay.py ohos "out/ohos/$a/Release" --serial HARMONY_ID --models out/models --tts --runtime "harmony/sdk/libs/$a/libonnxruntime.so" --input $inputs --reports out/ohos-reports
python tools/score_replay.py --metrics-dir out/android-reports/run-1 --fixtures-dir out/fixtures --gate
~~~

每端默认重复 3 次。每次运行使用新的报告目录，按 run-1 到 run-3 分别评分。脚本的设备传输流程已用模拟命令测试，完整真机运行待验证。该 CLI 不会打开麦克风或扬声器。另在示例应用验证真实音频，按[验收记录](validation.md)测量首音、声纹与稳定性。

### 连续回放

使用同一会话连续送入双人英语 PCM。命令行工具和鸿蒙测试应用都调用公开 C API，目标语言为中文，使用合成音频回调，关闭本人过滤。只在模型就绪后计时。每 20 毫秒送入最多 320 个采样点，每轮后插入 1.5 秒静音，使相邻轮次可以正常断句。连续运行不重载模型、不重启会话，结束时排空任务并销毁会话。

在 Linux 主机按 README 配置运行库和模型后，可用独立网络命名空间运行。示例使用外部超时保护，以免卡死的进程无限等待。保留测试程序退出码。程序异常、超时、报告缺失或评分失败均不视为通过。

~~~sh
mkdir out/soak
timeout -k 20 2150 unshare -Urn out/host/test_replay_sdk out/models out/fixtures/02_two_speaker_dialog.pcm --soak 1800 out/soak/report.jsonl &&
python3 -B tools/score_soak.py out/soak/report.jsonl --seconds 1800 >out/soak/summary.json
~~~

允许执行临时文件的设备可使用以下命令。使用展开的 SDK 包时，程序目录和运行库均在对应平台的 ABI 目录下。默认只运行一次长测。可以用 `--soak 60` 先做短测。

~~~powershell
python -B tools/device_replay.py android out/android/arm64-v8a/Release --serial ANDROID_ID --models out/models --runtime android/sdk/build/staged/jni/arm64-v8a/libonnxruntime.so --input out/fixtures/02_two_speaker_dialog.pcm --soak 1800 --reports out/android-soak
~~~

报告每 10 秒记录累计输入和输出采样点、已完成的译文更新、含非静音采样的音频包、不同字幕卡数量和进程资源。只记数值，不保存音频或字幕正文。每张卡可含多句话，一次更新也可能对应多个音频包。以字幕编号核对回调是否匹配，在结束时检查尚未合成的卡和没有译文的音频。卡片匹配不能证明逐句完整性，另用标注样本核对。

评分检查输入采样数、实际送入时间、报告连续性、回调进度和最终匹配。默认 `--max-gap 60` 表示本组持续有语音的合成样本超过 60 秒没有译文更新或非静音输出时判为异常。它不是设备首音目标。进程内存为每 10 秒及阶段切换时采样的 RSS，系统未提供时显示 null。记录峰值和销毁前后的变化，不从单次差值推断泄漏。该测试不覆盖物理扬声器或耳机。

### 声纹过滤对照测试

仅用可公开的合成样本。用 `tools/generate_fixtures.py` 生成两个 PCM 和对应标注。先校验含 TTS 的完整模型，沿用 README 的 Linux 运行库路径。每次启动独立进程，用单人样本的前 5 秒注册 A，按实时速度送入双人对话，目标语言为中文。每组唯一变化是是否过滤本人。

~~~sh
mkdir out/speaker
for i in 1 2 3; do
  for mode in off on; do
    out/host/test_replay_sdk out/models out/fixtures/02_two_speaker_dialog.pcm \
      --speaker out/fixtures/01_single_speaker_talk.pcm "$mode" "out/speaker/$i-$mode.json" || exit 1
  done
done
python3 tools/score_speaker.py out/fixtures/02_two_speaker_dialog.ref.json \
  --pair out/speaker/1-off.json out/speaker/1-on.json \
  --pair out/speaker/2-off.json out/speaker/2-on.json \
  --pair out/speaker/3-off.json out/speaker/3-on.json >out/speaker/summary.json
~~~

允许从临时目录执行程序的测试设备可在上面的 `device_replay.py` 命令中增加 `--speaker`，指定新报告目录。按单人注册样本、双人对话的顺序传入两个 PCM，保留双人样本旁的同名 `.ref.json`。脚本自动要求 TTS 模型，默认执行三对测试并生成 `speaker.json`。部分鸿蒙手机禁止执行临时文件，遇到退出码 126 时此项为未测。原生测试 HAP 的四组无模型测试不覆盖这条路径。

原始报告含字幕，供本地核查。汇总只保留参考角色、句尾、字幕编号、回调时刻、采样点数和统计值。按归一化原文逐词对齐，不依赖引擎预测的角色。关闭过滤时检查所有卡片，开启时检查 A 没有任何 PCM 回调、B 每张卡都有绝对幅值超过 327 的 PCM16 包。完全漏发和部分漏发分开计数。跨句合并卡不计入逐句延迟，开启过滤后遇到这种卡、原文不匹配或未知音频编号均拒绝评分。评分脚本退出码 0 表示回调检查通过，1 表示回调异常，2 表示无法评分。

`firstSignalDeltaMs` 从标注句尾算到包含信号的第一个回调到达时刻，多卡取最早值。分位数按升序向上取整，提前到达保留负值。该值不含实际设备出声测量，不能证明播报内容、完整性或耳机路由正确。

## HarmonyOS 手动重播与试听验证

按上文构建 HAR 和示例应用。在示例沙箱 files/models/matcha-zh-en 下准备清单中的声学模型、声码器、tokens.txt 和两份词典。只需播报包和耳机，手动播放无需启动麦克风。点击“准备手动播放”，再分别点击“整条”“分句”“试听”“停止播放”。

1. 先单次播放至结束，再快速连续点击整条、分句、试听。检查旧请求为 replaced，新请求可完成。反向切换再测一次。
2. 播放中点击停止，检查 user_stop。再次播放应可完成。
3. 播放时断开耳机，检查输出中断与无意外外放。无私密输出时再播放，检查 no_private_route。重新连接后重试。
4. 用 `hdc shell "hilog -T OiManual -z 100"` 按请求编号核对 result 和 error。每次操作只结算一次，迟到的诊断事件不应覆盖新状态。用 [API 结果表](../DESIGN.md#harmonyos-手动播放结果) 对照。
