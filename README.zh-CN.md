# offline-interpreter-engine

[English](README.md) · [接口约定](docs/api.md) · [移动端构建](docs/mobile.md) · [验证记录](docs/validation.md)

面向 HarmonyOS 和 Android 的端侧离线同传引擎。C++17 核心负责断句、流式识别、声纹过滤、说话人区分、翻译和可选播报。应用可以交给 SDK 采集和播放，也可以传入单声道 PCM 并接收字幕和合成音频。

**当前为 0.1.0-alpha 开发构建。** 首批验收方向是中英听译。鸿蒙手机通过四组原生测试，原应用完成蓝牙耳机实听。Android 真机、断连保护、持续运行和分发核对仍待完成。SDK 不含权重。无需模型可先运行[鸿蒙签名测试应用](docs/mobile.md#鸿蒙签名测试应用)，再查看[真机延迟与限制](docs/validation.md)。

用[声纹过滤对照测试](docs/mobile.md#声纹过滤对照测试)核对有标注的双人对话。工具按参考句检查合成音频回调，无需打开麦克风或扬声器。

[连续回放](docs/mobile.md#连续回放)可检查单个会话的译文、音频回调和内存变化。鸿蒙设备若禁止执行临时文件，可生成[带回放功能的测试应用](docs/mobile.md#鸿蒙应用内静音回放)。

## 单独获取源码

独立源码 ZIP 包含引擎、两端接入代码、模型清单、示例、测试和依赖声明。解压前请用可信渠道取得的 SHA-256 核对文件。包中不含编译好的运行库、签名材料、音频或模型权重。自研代码使用 MIT 许可证，第三方内容见[依赖声明](THIRD_PARTY_NOTICES.md)。

维护者可以在干净的 Git 仓库中执行 `python -B tools/package_source.py --output out/source-release`，无需手机或移动端 SDK。用 `python -B tools/package_source.py --verify 源码包.zip` 对照当前提交检查归档内的提交号、文件清单及每个文件的内容。只需编译时，解压后进入 `offline-interpreter-engine` 目录即可。

## 直接接入 SDK

已取得独立示例 ZIP 时，可在本仓库执行 `python -B tools/audit_preview.py --samples 示例包.zip`，然后解压并按包内 README.md 构建。维护者可从同一提交[生成源码包、引擎包和独立示例包](docs/mobile.md#打包本地候选版)。

已有本地预览包时，运行 `python -B tools/prepare_samples.py 预览包.zip out/consumers`。生成的 [Android 和鸿蒙示例](docs/mobile.md#从预览包生成独立工程)只引用包内 AAR 和 HAR，编译无需引擎源码或模型。实际听译需另行准备模型。

## 从源码开始

1. 在引擎根目录按 [构建命令](README.md#build-a-replay-client)拉取并锁定 llama.cpp。原应用仓库中的引擎根目录为 `native-core/`。
2. 按[模型清单](models/README.md)准备权重。在 Linux 或 WSL 下，将 ONNX Runtime CPU 库以 `libonnxruntime.so` 文件名放入 `out/runtime/`。宿主验证用过 1.22.1，引擎请求 C API 16。
3. 在 Windows 运行 `python tools/generate_fixtures.py out/fixtures`，使用英语 SAPI 语音和 FFmpeg 生成单人、双人音频与参考标注。也可以提供自己的 16 kHz 单声道 PCM16 小端音频。
4. 运行 [CLI 和 PCM 示例](README.md#run-with-weights)。CLI 使用实时节奏回放并输出逐句 JSON，PCM 示例每 20 毫秒送入一帧，打印事件并统计合成采样点。
5. 选择[移动端打包路径](docs/mobile.md)，用全新应用引用本地 HAR 或 AAR。两个示例均支持听译、仅字幕和外部 PCM。

## 回放结果

`--input` 接收 PCM 或 WAV，`--target` 可选 zh 或 en，默认 zh。`--tts` 执行合成，不打开扬声器。`--fast` 跳过实时等待，仅用于功能检查。`--expect-silence` 要求无有效回合。省略 `--output` 时 JSON 写入标准输出，指定文件时拒绝覆盖。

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

自研代码采用 [MIT](LICENSE)。第三方运行库、源码和权重单独管理，详见[第三方说明](THIRD_PARTY_NOTICES.md)。请勿将含有私人发言、声纹或个人路径的日志及报告提交到仓库。
