# 文件回放实验

在引擎仓库根目录执行。只读取本地文件，不接入麦克风。计划包含可执行文件路径，只运行自己信任的计划。用 Python 3.10+ 标准库。以下计划保存为 `out/experiment.json`，路径均相对于计划所在目录，示例使用已有的合成双人样本。按实际构建位置调整 probe 和模型目录。

```json
{
  "pcm": "fixtures/02_two_speaker_dialog.pcm",
  "reference": "fixtures/02_two_speaker_dialog.ref.json",
  "probe": "build/interpreter_probe",
  "models": "models",
  "runs": [
    {"id":"variants","mode":"prepare","grid":{"pauseMs":[0,200],"speed":[0.9,1.1],"noise":[0,100]}},
    {"id":"base","mode":"cli","params":{"preset":"BALANCED"}},
    {"id":"stress","mode":"cli","params":{"jitterMs":15,"dropEvery":100,"mtMs":350}},
    {"id":"fixed","mode":"simulate","from":"base"},
    {"id":"queue","mode":"simulate","from":"base","baseline":"fixed",
     "grid":{"mtMs":[100,1000,3000]},"tolerance":{"latencyP95Ms":250,"latencyP50Ms":150}}
  ]
}
```

```sh
python -B tools/lab/run.py out/experiment.json --out out/lab/trial-001
python -B -m unittest discover -s tools/lab -v
```

每轮使用新目录。计划和报告保存为 plan.json、report.json。各子目录含 input.pcm、reference.json；有评分时保留 metrics.json，真实执行另存 invocation.json 和 stderr.log。报告记录 Git HEAD 和跟踪文件差异哈希、脚本、输入、输出、探针及模型文件哈希。非 Git 环境 revision 为空。复制计划到别处重跑需同步调整相对路径。中断时先检查原始文件和日志，只有完整成功才写入顶层 passed=true。退出码 1 可表示指标不达标，详见每项 regressions。报告含字幕和本地路径，按本地实验数据保管。

- prepare 只生成输入，不计算质量。cli 启用 OI_LAB_TRACE，需用当前源码构建的 interpreter_probe。可选 target 为 zh 或 en，preset 为 FAST、BALANCED 或 LONG。fast=true 取消实时投送，此时不应将时间指标解释为用户延迟。默认超时 900 秒，计划顶层可设 timeoutSec。
- prepare 和 cli 接收 16 kHz 单声道 PCM16LE。按 speed 线性重采样（0.25–4，音高随之改变）、shiftMs 前置静音、pauseMs 非末句后插入静音并重映射参考时间。重叠句不支持加停顿。gain 放大后加均匀整数噪声 ±noise（PCM 振幅，seed 默认 1），饱和裁剪。dropEvery=N 将每第 N 个 40 ms 帧置零，保持时间轴。grid 做笛卡尔积，覆盖 params 同名字段。
- import 使用原始输入和参考，例如 `{"id":"old","mode":"import","metrics":"archive/metrics.json"}`。请确认录音与参考对应，旧 JSON 仅能校验时长、schemaVersion 2 和段数。可将 prepare 的 input.pcm、reference.json 作为下一计划输入。
- simulate 的 from 指向前一项 id，固定转写、说话人、端点与服务耗时，用虚拟时钟模拟 ASR（含说话人）、翻译、TTS 三个串行工作队列。首帧立即投送，按音频端点所在帧触发，未模拟 VAD 尾静音、实际线程调度、模型抢占或识别变化。TTS 仅模拟指定服务耗时。与 cli 共用 jitterMs（奇数帧额外延迟 0–39 ms）、asrMs、mtMs、ttsMs（真实 CLI 各最多 5000 ms，ttsMs 需 tts=true）。排队等待见 labTrace 的 waitMs。
- 参考 sentences 每项含 speaker、text、start_ms、end_ms（也支持 startMs、endMs），顶层含 durationMs。英语词与汉字按编辑距离对齐，重复词有多解时优先对角线。仅在完全匹配的词上求最优一对一说话人映射（最多 12 个标签），空标签计错。speakerErrorWords 从 1 开始，observedChanges 与 referenceChanges 各自按本词流的累计词数计。WER、unmatchedWords 和 missingSentenceIds 分列，整句无匹配才标为缺句。翻译完成延迟取覆盖该参考句的最晚完成时间减参考句尾时间，漏词或未译句记 null，不进分位数，另计 incompleteSentences。
- 默认 limits 要求 wer、speakerErrors、incompleteSentences、promptLeaks 为 0。可在计划或单项覆盖，如 `"limits":{"latencyP95Ms":3500}`。baseline 指向此前可比运行，自动比较 scoring.py 中的 GATES，tolerance 指定允许的绝对增量。建议同一输入、同一计时模式对比。

## 单独重放换人判断

```sh
g++ -std=c++17 -Iinclude tools/lab/speaker_probe.cpp src/speaker_clusterer.cpp -o out/lab/speaker_probe.exe
python -B tools/lab/isolate.py out/lab/trial-001/base/metrics.json --binary out/lab/speaker_probe.exe --threshold 13600 14400 16000 --out out/lab/sweep.json
```

读取已缓存的 sentence 事件，保持当前标签、候选关系、相似度、差距、簇数及有效样本数不变。按阈值（样本数，默认 14400）重算低质量标记并调用生产 split_from_probe。结果按 eventIndex 指回原记录。缺失候选证据且新阈值要求进入分类时标记 missing_classifier_probe，全跳过返回 1。该实验不重新提取向量，不传播改判到后续簇状态，也不修改线上参数。
