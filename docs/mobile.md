# 移动端构建与接入

在 Windows PowerShell 中从引擎根目录运行。先按 [README](../README.md) 准备锁定的 llama.cpp 检出。使用本地缓存时，可直接指定干净检出目录。模型和录音不随包分发。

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

Gradle 校验原始运行库 AAR 的 SHA-256。输出位于 `android/build/packages/<ABI>/`，包括仅含该 ABI 的 SDK 和引用该 SDK 构建的调试 APK。切换到模拟器时两次构建均使用 `x86_64`。如有缓存可加 `-Offline`。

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
try { devecocli build } finally { Pop-Location }
~~~

默认生成 ARM64 与 x86_64 包。两个脚本均可传 `-Targets arm64-v8a` 只打包 ARM64。可选 `-KleidiAI` 使用原 App 的 ARM 指令集优化，要求目标支持 dotprod、FP16、i8mm 和 BF16，未验证的设备请使用默认配置。x86_64 的鸿蒙音频包使用 AVX2。使用 `-CacheRoot` 可指定原生依赖缓存。

在模块的 oh-package.json5 加入依赖 `"offline-interpreter-engine": "file:./libs/offline-interpreter.har"`，移除重复的 .so 引用。使用 `import { Microphone, PcmInterpreter } from 'offline-interpreter-engine'`。麦克风模式需声明并申请 ohos.permission.MICROPHONE。参见[示例页面](../harmony/sample/entry/src/main/ets/pages/Index.ets)。未配置签名时构建产生未签名 HAP。

## 设备验证

分别使用 tools/build.py 的 Android 或鸿蒙目标生成测试程序。鸿蒙目标的 `--sdk` 指向 DevEco Studio 下的 `sdk/default/openharmony/native`。下面仅执行无需模型的原生测试，设备必须已授权调试并允许在临时目录执行程序。

~~~powershell
python tools/device_tests.py android out/android/arm64-v8a/Release --serial DEVICE_ID
python tools/device_tests.py ohos out/ohos/arm64-v8a/Release --serial DEVICE_ID
~~~

可用 `--tool` 指定 adb 或 hdc 路径。x86_64 设备需要对应构建和 `--abi x86_64`。推理测试另需模型和相同 ABI 的运行库。设备交付前检查权限拒绝、来电、断连、息屏、恢复和反复启停。不要把模拟器的延迟当作手机性能。

## 带模型设备回放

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
