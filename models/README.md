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

准备 [Qwen/Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) 的完整本地快照，包括配置、词表和 model.safetensors。验证所用 model.safetensors 的 SHA-256 为 `79d6cbd4c98c7bbffe9db2edac07f56cd6637d0d5944b27f6c2b8353840323ea`。旧 App 中指向转换产物的两条地址曾返回 404。

使用 [README](../README.md) 指定的 llama.cpp 提交。在 Linux 的独立 Python 环境中安装依赖。验证使用 torch 2.14.1+cpu、transformers 5.18.0、safetensors 0.8.0、onnx 1.23.2、onnxruntime 1.32.0、numpy 2.5.3、sentencepiece 0.2.3、protobuf 7.36.2。转换器还可能需要 llama.cpp 的 Python 依赖。导出器会写入中间文件，使用单独的空目录。

~~~sh
python tools/export_qwen3_asr.py --model-dir out/Qwen3-ASR-0.6B \
  --llama-cpp-dir "$PWD/out/llama" --out-dir "$PWD/out/export"
mkdir -p out/models/qwen3-asr-0.6b
cp out/export/qwen3_asr_encoder.int8.onnx out/export/qwen3-asr-0.6b-q8_0.gguf out/models/qwen3-asr-0.6b/
python tools/check_models.py out/models
python tools/check_models.py out/models --tts
~~~

本次重新导出的 INT8 ONNX 与 Q8_0 GGUF 均与清单逐字节哈希一致。其余文件已从本地核验，尚未从所有远端地址重新下载比对。下载异常请检查是否拿到网页或 Git LFS 指针。校验失败时检查上游版本、量化方式及压缩包成员。

## 运行约束

将通过校验的文件复制到应用可读的私有目录。给图优化缓存预留空间。更换文件前停止并释放会话，使用新的模型目录以避免复用旧缓存。每次升级后先运行单人回放和静音测试，再进入托管模式。

首版只验证当前组合。宿主可提供兼容的本地导出，需自行验证词表、张量名、形状、量化格式、提示模板及采样率。清单严格检查官方测试基线，改名不能适配不同模型架构。
