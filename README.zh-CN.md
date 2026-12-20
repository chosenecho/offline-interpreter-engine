<img src="harmony/sample/AppScope/resources/base/media/icon.svg" width="54" alt="">

# offline-interpreter-engine

[English](README.md) · [版本说明与路线图](CHANGELOG.md#中文概览) · [架构与接入设计](DESIGN.md) · [移动端构建](docs/mobile.md) · [无声仿真](docs/simulation.md) · [故障记录](docs/known-issues.md) · [测试与验收](docs/validation.md)

开发回归在仓库根目录运行 `python tools/simulate.py --all`，环境和结果格式见[仿真说明](docs/simulation.md)。

在 HarmonyOS 和 Android 上进行中英双向听译。应用可实时显示双语字幕，也可播放译音。模型准备好后，识别、说话人区分、翻译和合成都在设备上运行。

[离线同传 App](https://github.com/chosenecho/offline-interpreter) 是完整的鸿蒙接入示例。应用按锁定的引擎提交构建 HAR，也支持指定本地引擎目录联调。

**v0.1.0-alpha · 源码预览。** 两端 SDK 与示例已构建。鸿蒙有一台手机完成部分验证，Android 真机、双端持续播放及耳机断连仍待验证。重叠讲话也还不能可靠分开。试用前请阅读[故障记录](docs/known-issues.md)。

## 选择接入方式

| 想先验证什么 | 从这里开始 |
| --- | --- |
| 不接手机、不准备模型，先跑通核心逻辑 | 在 Linux 或 WSL 中执行下方三条命令 |
| 已有自己的采集或音频文件 | 参考 [C++ 示例](examples/pcm.cpp)和[会话约定](DESIGN.md#会话与回调) |
| 让 SDK 管理麦克风和播放 | 参考 [Android AAR 示例](android/sample)或[鸿蒙 HAR 示例](harmony/sample) |
| 用一段录音生成译文 | [构建回放程序](README.md#build-a-replay-client)，再[准备模型](models/README.md) |

在独立仓库根目录运行。需要 CMake 3.20 以上版本、C++17 编译器和本机构建工具。此配置关闭解码和翻译，只验证逻辑。

~~~sh
cmake -S . -B out/logic -DENABLE_LLAMA_CPP=OFF -DOFFLINE_AI_BUILD_TESTS=ON
cmake --build out/logic --parallel 3
ctest --test-dir out/logic --output-on-failure --timeout 180
~~~

## 音频如何变成译文

Kotlin 和 ArkTS SDK 共用 C++17 核心。引擎检测语音边界，使用 Qwen3-ASR 识别语音、CAM++ 区分说话人。注册本人声纹后可开启过滤。Hy-MT3 生成译文，按需由 Matcha 和 Vocos 合成语音。应用通过字幕卡 ID 将译音与文字对应起来。

外部音频模式下，C 接口接收 16 kHz 单声道、范围为 −1 到 1 的浮点采样。文件示例会将 PCM16 小端音频转换为浮点。托管模式下，应用负责权限和生命周期，SDK 负责采集及播放。当前只验证[一套模型](models/manifest.json)，字幕模式约需 2.22 GB，含语音合成约需 2.36 GB，另需缓存空间。

## 单独获取源码

独立源码 ZIP 包含引擎、两端接入代码、模型清单、示例、测试和依赖声明。解压前请用可信渠道取得的 SHA-256 核对文件。包中不含编译好的运行库、签名材料、音频或模型权重。自研代码使用 MIT 许可证，第三方内容见[依赖声明](THIRD_PARTY_NOTICES.md)。

维护者可以在干净的 Git 仓库中执行 `python -B tools/package_source.py --output out/source-release`，无需手机或移动端 SDK。用 `python -B tools/package_source.py --verify 源码包.zip` 对照当前提交检查归档内的提交号、文件清单及每个文件的内容。只需编译时，解压后进入 `offline-interpreter-engine` 目录即可。

## 直接接入 SDK

已取得独立示例 ZIP 时，可在本仓库执行 `python -B tools/audit_preview.py --samples 示例包.zip`，然后解压并按包内 README.md 构建。维护者可从同一提交[生成源码包、引擎包和独立示例包](docs/mobile.md#打包本地候选版)。

已有本地预览包时，运行 `python -B tools/prepare_samples.py 预览包.zip out/consumers`。生成的 [Android 和鸿蒙示例](docs/mobile.md#从预览包生成独立工程)只引用包内 AAR 和 HAR，编译无需引擎源码或模型。实际听译需另行准备模型。

## 从源码开始

1. 在独立仓库根目录按[构建命令](README.md#build-a-replay-client)获取指定版本的 llama.cpp 并构建回放程序。
2. 按[模型清单](models/README.md)准备权重。在 Linux 或 WSL 下，将 ONNX Runtime CPU 库以 `libonnxruntime.so` 文件名放入 `out/runtime/`。宿主验证用过 1.22.1，引擎请求 C API 16。
3. 在 Windows 运行 `python tools/generate_fixtures.py out/fixtures`，使用英语 SAPI 语音和 FFmpeg 生成单人、双人音频与参考标注。也可以提供自己的 16 kHz 单声道 PCM16 小端音频。
4. 运行 [CLI 和 PCM 示例](README.md#run-with-weights)。CLI 使用实时节奏回放并输出逐句 JSON，PCM 示例每 20 毫秒送入一帧，打印事件并统计合成采样点。
5. 选择[移动端打包路径](docs/mobile.md)，用全新应用引用本地 HAR 或 AAR。两个示例均支持听译、仅字幕和外部 PCM。

## 回放结果

`--input` 接收 PCM 或 WAV，`--target` 可选 zh 或 en，默认 zh。`--tts` 执行合成，不打开扬声器。音频按实时节奏输入。`--expect-silence` 要求无有效回合。省略 `--output` 时 JSON 写入标准输出，指定文件时拒绝覆盖。

| 退出码 | 含义 |
| --- | --- |
| 0 | 满足本次回放的基本条件，仍需检查译文和质量报告 |
| 2 | 参数错误 |
| 3 | 必需模型文件或运行库未就绪 |
| 4 | 音频文件不可读或解码失败 |
| 5 | 语音样本无有效回合、完全没有译文、检测到提示词泄漏，或静音样本出现回合 |
| 6 | 报告写入失败，检查目标目录及同名文件 |
| 7 | 要求合成但未产生成功的语音片段 |

评分工具读取 `*.metrics.json` 和同名 `*.ref.json`。使用 `--save-baseline BASE.json` 保存基线，后续用 `--baseline BASE.json` 比较。只有 `--gate` 会按指定阈值设置失败退出码。没有参考标注时，识别和说话人错误率显示为未测。

可用[声纹对照](docs/mobile.md#声纹过滤对照测试)和[连续回放](docs/mobile.md#连续回放)检查音频回调。限制命令行程序执行的鸿蒙手机可使用[回放测试应用](docs/mobile.md#鸿蒙应用内静音回放)。

自研代码采用 [MIT](LICENSE)。第三方运行库、源码和权重单独管理，详见[第三方说明](THIRD_PARTY_NOTICES.md)。请勿将含有私人发言、声纹或个人路径的日志及报告提交到仓库。
