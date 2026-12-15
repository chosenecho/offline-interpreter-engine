# 本地模型

[manifest.json](manifest.json) 列出本版实测的 10 个文件，包含相对路径、字节数、SHA-256 与来源。Q4 合计 2,112,632,502 字节，Q8 合计 2,355,374,774 字节，另需缓存和导出空间。前 5 个文件用于字幕，后 5 个文件供 TTS 使用。权重、词表、录音和编译缓存均需单独准备。

## Q4 优先与 Q8 回退

ASR 解码器使用独立文件名 `qwen3-asr-0.6b-q4_k_m.gguf` 或 `qwen3-asr-0.6b-q8_0.gguf`。清单的主条目为 Q4，`fallback` 为 Q8。校验器在只有 Q8 时兼容旧目录。已存在损坏的 Q4 时会报告错误，避免错误地把它当成通过验证的输入。指定 `--decoder q8_0` 可单独核对 Q8。直接调用 C/C++ SDK 前应先运行完整性检查，路径选择函数只检查文件长度。

使用锁定 llama.cpp 的 llama-quantize，可以从已验证的 Q8 转换得到 Q4。工具对输入及输出均核对清单摘要，不覆盖已有文件。

~~~sh
python tools/check_models.py out/models --quantize /path/to/llama-quantize --tts
python tools/check_models.py out/models --decoder q4_k_m --tts --paths
~~~

准备新目录时可以为下方 prepare_models.py 命令追加同样的 `--quantize` 参数，仅在新目录中保留 Q4。原始导出文件不变。Q4 下载镜像尚未发布。

## 准备文件

在引擎根目录操作。下载前查阅各模型原作者及转换者的使用条件。按清单的 path 存放到 out/models 下，保留大小写、文件名和原始换行。清单记录的是已验证的本地文件。远程分支和第三方镜像可能变化，下载后必须重新校验。

| 目录 | 准备方式 |
| --- | --- |
| silero-vad-v5 | 清单中的 Silero VAD v5 ONNX |
| qwen3-asr-0.6b | 按下方步骤从原始 Qwen3-ASR-0.6B 导出两份文件 |
| campp | 清单中的 CAM++ 中英 16 kHz ONNX |
| hy-mt3-1.8b | 清单中的 Hy-MT3-1.8B Q4_K_M GGUF |
| matcha-zh-en | 从 matcha-icefall-zh-en.tar.bz2 提取 model-steps-3.onnx、tokens.txt、lexicon.txt。从 kokoro-int8-multi-lang-v1_1.tar.bz2 提取 lexicon-us-en.txt。另下载 vocos-16khz-univ.onnx |

## 导出 ASR

将 [Qwen/Qwen3-ASR-0.6B 固定快照](https://huggingface.co/Qwen/Qwen3-ASR-0.6B/tree/5eb144179a02acc5e5ba31e748d22b0cf3e303b0) 放入 out/Qwen3-ASR-0.6B，保留配置和词表。原始 model.safetensors 的 SHA-256 为 `79d6cbd4c98c7bbffe9db2edac07f56cd6637d0d5944b27f6c2b8353840323ea`。旧 App 中指向转换产物的两条地址曾返回 404。

使用 [README](../README.md) 指定的 llama.cpp 提交。在 Linux 的独立 Python 环境中安装依赖。验证使用 torch 2.14.1+cpu、transformers 5.18.0、safetensors 0.8.0、onnx 1.23.2、onnxruntime 1.32.0、numpy 2.5.3、sentencepiece 0.2.3、protobuf 7.36.2。转换器还可能需要 llama.cpp 的 Python 依赖。导出器会写入中间文件，使用单独的空目录。

~~~sh
python tools/export_qwen3_asr.py --model-dir out/Qwen3-ASR-0.6B \
  --llama-cpp-dir "$PWD/out/llama" --out-dir "$PWD/out/export"
~~~

## 组装运行目录

在取得所需模型的使用许可后运行以下命令。下载工具单独运行，SDK 不会调用它。需要 Python 3.10+ 和 curl。完整运行目录约 2.36 GB，另需约 1.66 GB 下载缓存和 ASR 导出空间。

~~~sh
python tools/prepare_models.py out/models --asr-dir out/export --download --tts
python tools/check_models.py out/models --tts
~~~

仅需字幕时，两条命令均省略 `--tts`。离线组装时，预先按来源 URL 的原始文件名把下载文件放在同一目录，传入 `--cache 目录` 并省略 `--download`。默认缓存为 out/downloads，缓存与目标目录应分开。已经组装好的目录直接用 check_models.py 检查。

[准备工具](../tools/prepare_models.py) 校验下载文件与压缩包的字节数、SHA-256，仅提取指定的普通文件，再逐项校验最终内容。工具拒绝覆盖已有目标目录，缓存损坏时会报错并保留原文件。检查版本、量化方式、Git LFS 指针和上游内容后，换用新的缓存目录重试。

2026-12-12 从清单所列来源重新下载了 4 个直接文件和 2 个压缩包。提取后的 8 个文件均与本地基线匹配。另从本地原始快照重新导出的 INT8 ONNX 与 Q8_0 GGUF 哈希均一致。原始 ASR 权重与配置文件已和上游提交元数据比对，未重新下载整套原始快照。

## 运行约束

各文件的授权来源和未决事项见[第三方清单](../THIRD_PARTY_NOTICES.md)。CAM++ 的同名文件存在不同导出。本版清单锁定 28,281,164 字节的版本。另一个 sherpa-onnx 发布文件为 28,281,165 字节，SHA-256 为 `53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b`。两者的 617 个 ONNX 初始化张量逐项一致，但导出器版本和 52 个节点的序列化内容不同。不能仅按文件名替换。

将通过校验的文件复制到应用可读的私有目录。给图优化缓存预留空间。更换文件前停止并释放会话，使用新的模型目录以避免复用旧缓存。每次升级后先运行单人回放和静音测试，再进入托管模式。

首版只验证当前组合。宿主可提供兼容的本地导出，需自行验证词表、张量名、形状、量化格式、提示模板及采样率。清单严格检查官方测试基线，改名不能适配不同模型架构。

## HarmonyOS 独立回放对照

使用专门的 SDK 示例工程副本与合成数据。不要替换个人应用。将 `tools/MatrixReplay.ets` 复制到示例的 `entry/src/main/ets/pages/Index.ets`，从示例 module.json5 去掉麦克风权限。每次启动会依次加载 Q4、Q8，按实时节奏分别运行单人、双人 PCM，禁用播报。基准的上下文长度 512，解码线程 2，预填充线程 4。保持屏幕点亮，完成后页面显示 Done。

~~~powershell
.\harmony\build_native.ps1 -Targets arm64-v8a -AdaptiveArm
.\harmony\build_har.ps1 -Targets arm64-v8a -AdaptiveArm -Destination out/adaptive.har
.\harmony\build_har.ps1 -Targets arm64-v8a -Destination out/portable.har
~~~

将待测 HAR 放到示例副本 entry/libs/offline-interpreter.har，使用本地开发签名编译安装。通用对照使用同一个基础库，省略 KleidiAI 插件，用于验证加载回退。脚本的 stage 仅补充缺少的数据并核对 SHA-256，目录为测试应用 files/q4accept。要求两个解码器都在本地。首次启动前运行 stage，完成后运行 collect，通用组改用 `--backend cpu`。每轮使用全新的报告目录，重复前清理测试目录内上轮报告和 done.txt、failed.txt。避免在同一个测试目录并发运行多组。

~~~powershell
python tools/benchmark_matrix.py --serial DEVICE --models out/models --fixtures out/fixtures stage
python tools/benchmark_matrix.py --serial DEVICE --models out/models --fixtures out/fixtures collect --reports out/run1 --backend kleidiai
~~~

评分沿用 score_replay.py 的严格参考断句和延迟限制。检查两组 gate.log 及 result.json，保留失败轮次。WER 和说话人匹配不评估翻译语义或 TTS 音质。

对同一设备、构建、模型、线程配置和样本的三轮或更多独立回放，分别运行以下命令。脚本校验目录后缀、后端、设备端生成的 runId、样本完整性和各轮原有评分门槛。保留原始目录名，记录构建和输入哈希，避免混用不同实验。脚本不自动修改发布配置。

~~~powershell
python tools/qualify_replay.py --backend kleidiai out/run1/q4_k_m out/run2/q4_k_m out/run3/q4_k_m
python tools/qualify_replay.py --backend kleidiai out/run1/q8_0 out/run2/q8_0 out/run3/q8_0
~~~

每次启动新版 MatrixReplay 时生成一个 UUID，写入状态、指标和最后生成的 done.txt。收集按完成标记中的实际运行模式评分，重复收集或重新评分沿用原 runId。savedAtMs 仅记录主机保存时间。历史报告可继续用于基线对比，缺少设备标识或验收配置时须重新运行才能参与正式复核。

验证播报时，在启动前放置 speech.flag，并在上述复核命令中加上 `--require-speech`。这会拒绝整批未开启播报检查的结果。即使省略此参数，复核也会重检原有播报要求。各轮验收选项及阈值必须一致，且每轮都须通过原有检查和默认矩阵门槛。仅评分、单轮失败或规则版本不匹配的结果不能通过复核。

### 首次预览与播报回归

默认双模型回放关闭播报。使用全新的独立测试目录，可在 `files/q4accept` 下预先创建空文件 `six.flag`（预填充 6 线程）、`q4only.flag`（仅测试 Q4）或 `speech.flag`（开启 1.4 倍语音，须准备同目录下的 matcha-zh-en 模型并连接耳机）。每轮保留相同标记直到 collect 结束，切换配置前清理这些标记和上轮结果。stage 仍要求两个解码器，语音模型需单独按清单核验。collect 检测到 speech.flag 时自动启用播报验收。

`tools/score_replay.py --gate-require-speech` 会拒绝空音频、缺少覆盖数据、合成文本与译文非空白字符数量不一致的结果。字符数相等不能证明发音、顺序或硬件输出正确。另行回听数字、否定词、句尾和跨段交界，确认播放设备不发生切换。

没有私密输出时，将 `tools/PcmSpeechCheck.ets` 作为同一独立示例的 Index.ets，在测试目录内提供两个合成 PCM、必需模型及 matcha-zh-en。此入口走 PcmInterpreter 默认设置，不启用麦克风或扬声器。输出 `*.speech.pcm` 为 16 kHz 单声道 S16LE，`*.ids.json` 为分块对应的字幕卡 ID。字幕卡可能承载多句。该回调验证合成链路，不能替代耳机、1.4 倍速度或主应用实时播放验收。

耳机专项检查可在测试目录创建 `manual.flag`。它优先于实时回放，使用当前私密音频路由，以常速和 1.4 倍依次播放八条合成文本（最后两条分别独立合成“那真是好消息。”）。包括“是”“不”、真实叠词、百分数、缓存命中率及句尾。collect 要求每条均返回 COMPLETED / drained，保存耗时。该结果表示系统渲染流程完成，不能测量耳机声学输出。完成后移除 manual.flag 再运行实时回放。
