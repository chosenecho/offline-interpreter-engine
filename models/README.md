# 本地模型

[manifest.json](manifest.json) 列出本版实测的 10 个文件，包含相对路径、字节数、SHA-256 与来源。共 2,355,374,774 字节，另需缓存和导出空间。前 5 个文件用于字幕，后 5 个文件供 TTS 使用。权重、词表、录音和编译缓存均需单独准备。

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
