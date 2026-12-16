# offline-interpreter-engine · v0.1.0-alpha 本地预览

此页随 SDK 预览包分发，仅说明归档内文件的用途。源码构建和日常开发从[中文首页](README.zh-CN.md)开始。

此版本供开发接入和设备验证。尚未通过双端真机验收，第三方分发核对仍在进行，请保留在本地。模型、词表、录音和签名材料均单独管理。

先读[版本说明与已知问题](CHANGELOG.md#中文概览)，再查[中文指南](README.zh-CN.md)和[测试与验收](docs/validation.md)。在二进制包中使用下列文件。

| 路径 | 用途 |
| --- | --- |
| source/ | 与 REVISION 对应的独立引擎源码。先读 source/README.zh-CN.md、source/docs/mobile.md 和 source/docs/validation.md |
| source.zip | 同一提交的 Git 源码归档 |
| offline-interpreter-engine-0.1.0-alpha.aar | Android ARM64 SDK。使用示例见 source/android/sample |
| offline-interpreter.har | HarmonyOS ARM64 和 x86_64 SDK。使用示例见 source/harmony/sample |
| kleidiai/offline-interpreter.har（可选） | 仅供已确认支持 dotprod、FP16、i8mm、BF16 的 ARM64 鸿蒙设备。同一应用只选一份 HAR，未知设备使用根目录通用版 |
| samples/ | 未签名的 Android Release APK 和 HarmonyOS HAP，均需本地签名。调试 APK 由 Android 构建脚本在开发机生成 |
| validation/ohos/arm64-v8a/ | 仅供测试的原生库。可生成独立鸿蒙测试工程，无需模型或麦克风权限 |
| android/arm64-v8a/、ohos/arm64-v8a/ | 对应平台的回放 CLI、PCM 示例、测试程序及 ONNX Runtime 动态库 |
| native-dependencies.json | SDK 与命令行程序的动态库依赖和哈希。鸿蒙回放需保留 libonnxruntime.so 同目录的 libc++_shared.so |
| SHA256SUMS | 包内文件 SHA-256 清单。检查时保留原始换行 |
| LICENSE、THIRD_PARTY_NOTICES.md、third_party/notices/ | 自研 MIT 许可、第三方清单和工具链声明。清单内源码链接从 source/ 打开 |

单独集成 SDK 时，保留 Android assets 或鸿蒙 rawfile 内的 `offline_interpreter_notices.txt`。可在[移动端指南](docs/mobile.md#单独核对移动端声明)查看应用打包后的检查方法。

在包根目录执行 `python -B source/tools/audit_preview.py .` 可核对完整文件清单，并检查嵌套包中的签名、私有文件和本地构建路径。也可以从受信任的源码仓库执行 `python -B tools/audit_preview.py <预览包.zip>`。包内哈希用于检查完整性，来源需另行确认。

单独的示例 ZIP 可用 `python -B tools/audit_preview.py --samples <示例包.zip>` 检查。解压后核对两个包中的 REVISION，按示例包的 README.md 构建。两端通用示例直接引用同一候选版的 AAR 与 HAR。

仅检查清单列出的文件时，在包根目录使用 PowerShell。建议先校验，再在工作副本中构建。

~~~powershell
Get-Content SHA256SUMS | ForEach-Object {
    $hash, $path = $_ -split '  ', 2
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $hash) { throw "校验失败 $path" }
}
~~~

按 source/models/README.md 准备模型，再从包根目录运行下列命令。将 DEVICE_ID 更换为已授权的调试设备。鸿蒙侧替换平台名和程序路径，两端的运行库不可混用。

~~~powershell
python source/tools/check_models.py out/models --tts
python source/tools/device_tests.py android android/arm64-v8a --serial DEVICE_ID
python source/tools/device_tests.py ohos ohos/arm64-v8a --serial DEVICE_ID
~~~

鸿蒙设备若提示 `Permission denied` 或退出码 126，可直接在包根目录运行 `python source/tools/prepare_harmony_tests.py validation/ohos/arm64-v8a out/harmony-tests`，按 source/docs/mobile.md 的步骤签名运行。此测试不依赖模型，也不需要变更系统执行权限。

需要在测试应用中验证真实模型时，使用新的输出目录。

~~~powershell
python -B source/tools/prepare_harmony_tests.py validation/ohos/arm64-v8a out/harmony-replay --replay-runtime ohos/arm64-v8a --ohos "$env:DEVECO_SDK_HOME/default/openharmony/native"
~~~

按[鸿蒙应用内静音回放](docs/mobile.md#鸿蒙应用内静音回放)配置调试签名、准备公开测试输入和取回报告。在包根目录调用脚本时，将文档中的 `tools/` 替换为 `source/tools/`。也可按[连续回放](docs/mobile.md#连续回放)检查外部 PCM 会话。

重新打包时，在干净的独立 Git 仓库中按移动端文档构建两个 SDK 和示例。将 tools/build.py 的双端 ARM64 Release 输出都放在 out 下，再运行 `python tools/package_preview.py --ndk ANDROID_NDK --ohos OHOS_NATIVE --native out --output out/preview`。输出目录须为新路径。

如需附带优化版，在独立构建目录生成 ARM64 KleidiAI HAR 和引用它的 HAP，将 `--kleidi-har PATH_TO_HAR --kleidi-hap PATH_TO_HAP` 加到打包命令。打包工具核对原生库和目标架构，优化版 HAP 仅参与比较，包内只保留通用版未签名示例。
