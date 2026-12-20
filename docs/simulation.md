# 无声仿真与回归

`tools/simulate.py` 是最小开发闭环。它把合成音频按真实时间送入公开 C 接口，记录识别文本、译文、说话人、分段和延迟。整个过程不打开麦克风或扬声器，也不启用语音合成。

默认运行双人英语到中文样本。结果写入 `out/simulation/<编号>/result.json`，终端同时打印每段摘要。原始音频和报告留在本地，不要提交到仓库。

## 运行

在引擎仓库根目录执行：

```powershell
python tools/simulate.py
python tools/simulate.py --all
python tools/simulate.py --case single --noise 15 --seed 1
python tools/simulate.py --case dialogue --pause 160
python tools/simulate.py --input out/sample.wav
```

Windows 入口会自动调用默认 WSL。Linux 可直接运行，需要 Python 3.10+、CMake、Ninja、C++17、Git 和[锁定的 llama.cpp 源码](../README.md#build-a-replay-client)。默认读取 Linux 下的 `~/.cache/offline-interpreter-alpha/llama`，可在 Linux 中设置 `LLAMA_CPP_DIR`。

把 CPU 版 `libonnxruntime.so` 放到 `out/runtime/` 或上述缓存的 `runtime/` 子目录。按[模型说明](../models/README.md)把权重准备到 `out/models/`，也可以用 `--models` 指定。内置样本缺失时，在 Windows 执行 `python tools/generate_fixtures.py out/fixtures` 生成。

## 比较两次改动

每次调用会先增量编译 [simulate_pcm.cpp](../tools/simulate_pcm.cpp)，然后直接调用公开 C 接口。比较两次改动时分别传入新的输出目录：

```powershell
python tools/simulate.py --all --output out/simulation/before
python tools/simulate.py --all --output out/simulation/after
```

先核对输入摘要、参考文本、运行参数和实际模型，再比较错误率与分段。报告中的 `head` 只是检出提交，未提交改动要靠 `binarySha256` 区分。`availableWeights` 只表示发现了哪些文件及其大小，实际模型选择见 [model_paths.h](../include/offline_ai/model_paths.h)。

## 场景与判定

- `--case single|dialogue` 选择单人或双人样本，`--all` 依次运行两者。每 20 ms 送入 320 个采样，按真实时间投送。延迟从参考段结束算到覆盖该句的译文全部完成；漏词或未完成段不参与延迟统计。
- 输入为 16 kHz 单声道 PCM16 小端 WAV 或裸 PCM。自定义输入可用 `--reference` 提供同生成的 `.ref.json` 相同结构的参考文件，包括 `durationMs` 和逐段的 `text`、`speaker`、`start_ms`、`end_ms`。参考段必须有序且不重叠。没有参考时只检查是否产生译文，不计算准确率。目标语言可选 `zh` 或 `en`。
- `--pause` 替换标注段之间的间隔，单位是毫秒，并保留段内静音。`--speed` 用线性重采样改变速度和音高，`--noise` 按全段均方功率加入指定信噪比的白噪声，`--gain` 对混合结果施加线性增益。相同 `seed` 可以复现输入。
- 退出码 0 表示严格评分通过或无标注运行成功，1 表示质量失败，2 表示输入、构建或执行失败。标注样本要求英文 WER 或中文 CER、已识别词的说话人错误、明确的分段错误均为零，并且译文全部返回。完成率不代表译文语义正确。

这套仿真能快速暴露断句、漏词、说话人归属和尾句处理问题，不能证明现场重叠讲话可分开，也不能代替麦克风、扬声器或目标设备验收。尚未关闭的语音处理现象见[故障记录](known-issues.md)。

## 核对双人短句

内置双人样本有六轮发言。第三轮第 26 至 29 词 “That is great news.” 应归 A。参考按发言轮次标注；同一轮内句末标点后紧接大写新句的位置允许拆分，记入 `optionalSplits`，其他额外切分记入 `splitAt`，漏掉标注边界记入 `mergedAt`。位置表示前面已有多少词。自定义参考可在各段用 `optionalCuts` 明确允许的段内位置，说话人错误位置从 1 起算。判定逻辑见[引擎设计](../DESIGN.md#断句与短句换人)。
