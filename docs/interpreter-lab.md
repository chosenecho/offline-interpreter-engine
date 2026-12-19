# 同传实验室

用单人演讲和双人对话两段合成英语音频，检查识别、换人和中文译文完成时间。全程读文件，不开麦。默认套件在算力机上用 CPU 推理，关闭语音合成（TTS）。

短句门槛与实现见[断句与短句换人](../DESIGN.md#断句与短句换人)。

## 运行与复核

从引擎仓库根目录运行。首次使用先按[算力机准备](#工作节点)部署依赖、模型、样本和探针。套件复用已部署版本。源码或探针有更新时，先运行 `python -B tools/lab_worker/deploy.py`，用 `pc state 作业号` 确认编译成功。

```powershell
pc status
pc jobs
python -B tools/lab_suite/worker.py --html
```

游戏优先。确认空闲再提交，运行中需要让出机器时用 `pc stop 作业号` 停止自己的任务。脚本会等待并取回结果，打开 `out/lab_suite/results/作业号/index.html` 查看报告、回听原始样本。连接中断后可用 `python -B tools/lab_suite/worker.py --fetch 作业号` 恢复。已有结果可在本地重新评分和生成页面，无需重新推理。

```powershell
$job = Read-Host '输入已有作业号'
python -B tools/lab_suite/worker.py --html --verify "out/lab_suite/results/$job"
```

## 怎样判断是否通过

1. 先找 `Evidence verified`。没有这一行时先查异常和作业 `log`，确认文件完整、指标可复算。
2. 再看 `summary.json` 的 `passed`。证据复核成功后，PASS 退出 0，FAIL 退出 1。各组 `report.json` 中的 `runs[].regressions` 列出超限项。默认要求词错误率（WER）、说话人错词、未完整翻译句数和提示词泄漏均为零。压力场景和相对基线的延迟回归也计入总结果。
3. 用相同输入、预设、TTS 和投送方式比较。实时延迟从参考句尾算到覆盖该句的译文全部完成。漏词或未译完的句子记为 `null`，不参与分位数，须同时查看未完成句数。快放和虚拟队列不能代表用户等待时间。

## 核对双人短句

在工作台选择双人 `base`，过滤到 `sentence`，检查第三次提交。参考第 26–29 词 “That is great news.” 属于 A，预期换人位置为 11、25、40、54、67。检查 `beforeSpeaker`、`commitSpeaker`、`finalSpeaker`，区分提交时判断与后续回填。词错误率为零也可能归错人。

用 `cleanSamples / 16` 得到有效语音毫秒数。查看 `bestSim`、`margin` 和 `reason`。标记为 `shadowProbe` 的分数只供旁路分析。六档隔离重算不会把局部改判传播到后续聚类，修改规则后需重新跑完整实时套件。

## 按任务查工具

| 任务 | 入口 |
| --- | --- |
| 初始化算力机、部署源码或重建基线 | [工作节点](#工作节点) |
| 创建实验计划、变换音频、注入延迟和重算换人 | [运行器](#文件回放实验) |
| 批量执行、断线恢复、复核报告 | [回归套件](#回归套件) |
| 查看时间轴、加载多份报告和验证离线页面 | [可视化工作台](#可视化工作台) |
| 对照相同输入下的 CPU 与 GPU 翻译请求 | [GPU 对照](#gpu-对照) |
| 在 HarmonyOS 实机回放合成文件并比较两端 | [真机校准](#真机校准) |

报告可能包含音频、字幕和本地路径，原件留在受控环境。GPU 单模块结果不代表整条同传链路，主机结果也不能代替[移动端验收](validation.md)。

## 工作节点

从引擎仓库根目录用 PowerShell 操作已有的 pc-gpu 节点。先检查 pc status 和 pc jobs。游戏优先，正在运行的作业不会在游戏启动时自动退出。只用生成的两段 SAPI 示例，保持 out/fixtures 下同名文件为合成样本。不要把个人录音、密钥或私有报告放在同步的源码目录中。

### 日常运行

~~~powershell
python tools/lab_worker/deploy.py --baseline --replay
python tools/lab_worker/deploy.py --replay
~~~

第一条复用固定版本，第二条上传工作树的宿主源码、增量构建并回放。按需选择一条。仅更新脚本时用 --sync-only，C++ 有改动时必须重新构建。无参数会同步并编译。脚本返回 pc 作业号，使用 pc state ID、pc logs ID 查看执行结果，进入 out/lab_worker 后用 pc fetch ID 取回环境、两个 metrics.json 和 scores.json。提交成功不代表执行通过。默认按原速输入并启用中文合成，按仓库默认门槛和 --gate-require-speech 评分。

工作目录 /opt/interpreter-lab 包含 baseline、build、current、build-current、llama、runtime、models 和 fixtures。current 指向最近发布的源码快照，只有对应编译作业成功才可以把 build-current 的结果归于此版本。脚本会传送 Git 已跟踪的宿主源码和 tools/lab、lab_worker、lab_ui、lab_device、lab_gpu、lab_suite 目录支持的脚本及静态资源。同步任务在 pc 队列中串行发布。保留每轮快照与报告，按项目自行管理磁盘用量。

### 空目录初始化

下例从相邻的耳边译应用仓库读取锁定提交。目录布局不同时调整锁文件路径。工作节点上已安装的 baseline 保持初始化时的版本，更新应用锁文件不会自动更新它。

需要本机 WSL 的干净、浅克隆、detached HEAD 的 llama.cpp 缓存及 Linux x86_64 CPU 版 libonnxruntime.so 1.22.1。只对新的独立目录执行。模型缓存和示例的准备方法见仓库 README。

~~~powershell
New-Item -ItemType Directory -Force out/lab_worker
$revision = (Get-Content ../offline-interpreter/engine.lock.json -Raw | ConvertFrom-Json).revision
if ($revision -notmatch '^[0-9a-f]{40}$') { throw 'Invalid engine revision' }
git archive --format=tar -o out/lab_worker/oi-baseline.tar $revision
if ($LASTEXITCODE) { throw 'Pinned engine commit unavailable' }
wsl -e bash -ec 'dest="$PWD/out/lab_worker"; cd ~/.cache/offline-interpreter-alpha; tar -chf "$dest/oi-deps.tar" llama/.git/objects llama/.git/HEAD llama/.git/shallow llama/.git/refs runtime/libonnxruntime.so'
scp out/lab_worker/oi-deps.tar out/lab_worker/oi-baseline.tar pc-gpu:D:/Compute/work/
pc run 'set -e; mkdir /opt/interpreter-lab; cd /opt/interpreter-lab; mkdir baseline; tar -xf /mnt/d/Compute/work/oi-deps.tar; git -C llama init; git -C llama checkout --detach 0a59041a37667478c8dd35f5b37ed264455372ef; tar -xf /mnt/d/Compute/work/oi-baseline.tar -C baseline; cmake -S baseline -B build -DCMAKE_BUILD_TYPE=Release -DLLAMA_CPP_DIR=/opt/interpreter-lab/llama -DOFFLINE_AI_BUILD_TESTS=ON -DOFFLINE_AI_BUILD_CLI=ON; cmake --build build --parallel 6 --target interpreter_probe'
~~~

确认编译作业退出码为 0 后，执行 python tools/lab_worker/deploy.py --inputs --baseline --replay。该命令只上传清单中的主模型及两段示例，并在节点上校验模型。上传完成后若要重新从暂存目录复制，可以用 --stage 替代 --inputs。默认命令不会重复上传模型。

## 文件回放实验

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

### 单独重放换人判断

```sh
g++ -std=c++17 -Iinclude tools/lab/speaker_probe.cpp src/speaker_clusterer.cpp -o out/lab/speaker_probe.exe
python -B tools/lab/isolate.py out/lab/trial-001/base/metrics.json --binary out/lab/speaker_probe.exe --threshold 13600 14400 16000 --out out/lab/sweep.json
```

读取已缓存的 sentence 事件，保持当前标签、候选关系、相似度、差距、簇数及有效样本数不变。按阈值（样本数，默认 14400）重算低质量标记并调用生产 split_from_probe。结果按 eventIndex 指回原记录。缺失候选证据且新阈值要求进入分类时标记 missing_classifier_probe，全跳过返回 1。该实验不重新提取向量，不传播改判到后续簇状态，也不修改线上参数。

## 回归套件

`--html` 会在本次作业目录中生成或更新 index.html，内嵌两份报告和两段原始合成音频。质量门槛未通过也可生成，省略此参数则只复核数据。

每组的 report.json 可独立打开。02 包含实时 BALANCED 两轮、FAST、LONG、取消实时投送的 burst、故障组合和音频变换。fault 每 100 帧置零一帧，叠加投送抖动与 ASR、翻译延迟。transformed 使用快放，包含重采样、句间停顿、前置静音、增益与噪声。virtual 和 backlog 从首轮固定识别结果模拟排队，后者每次翻译增加 3000 毫秒。另编译生产判定函数并对首轮句子事件扫描门槛，结果见 isolate.json。01 只跑实时 BALANCED。全部关闭 TTS，不采集麦克风。语音合成验收另见[工作节点](#工作节点)。

本地复核会检查输入和指标哈希、重新评分并检查门槛、重放虚拟时钟、核对隔离探针证据。看到 Evidence verified 后，PASS 退出 0，FAIL 退出 1。保留默认零错误门槛，压力场景和回归比较也计入整体结果，因此即使所有步骤顺利完成仍可能 FAIL。若没有这行输出，应检查异常信息及作业 log。快放和虚拟时钟的时间不可当作实时用户延迟。
本地复核需要 PATH 中的 g++ 和 C++17 支持。工具在临时目录编译本地生产判定函数，对每个句子事件逐行核对 12000、12480、12800、13600、14400、16000 样本六档结果，含跳过原因。旧版无 thresholds 且无 shadowProbe 字段的报告按原四档复核。下载的探针只核验哈希。旁路分类仅用于离线分析，不改变实时发言人。

## 可视化工作台

直接双击 tools/lab_ui/index.html，在 Chromium 或 Edge 中点“添加报告”，多选本机 tools/lab/run.py 生成的已评分 report.json。追加的实验只在本页存留，刷新后恢复内嵌结果。生成器使用 Python 3.10+ 标准库，在引擎根目录运行。

```powershell
$id = Read-Host '输入已有作业号'
$job = "out/lab_suite/results/$id"
python -B tools/lab_ui/build.py "$job/02_two_speaker_dialog/report.json" "$job/01_single_speaker_talk/report.json" --demo-pcm out/fixtures/02_two_speaker_dialog.pcm --demo-pcm out/fixtures/01_single_speaker_talk.pcm --out out/lab_ui/index.html
python -B tools/lab_ui/test_ui.py out/lab_ui/index.html --fixed
```

也可传包含报告的目录，会递归查找 report.json。页面无网络依赖，不访问麦克风。可选音频只允许这两份已知 SHA-256 的合成 PCM，且仅在实验输入哈希匹配时手动启用。生成文件包含原报告的文本、路径与来源信息，请按实验数据保管。

- 当前实验的达标状态和历史回归来自原报告。选择对照后，Δ 为当前减对照，WER 显示百分比之差。切换对照不重算门限。跨输入、跨模式要结合参数查看，import 的投送条件需自行核实。
- 点击时间轴条、参考句或事件定位，单步按事件类型切换，播放按录音时间同步可选原声。加速、抖动等投送可能使录音与运行时钟错开。隐藏的 frame 可在事件菜单单独查看。
- 点高亮词或下一处异常查看关联片段。参考词按 scoring.py 规则对齐，展示规范化词号。共用 recordId 时按最接近 ASR 提交时间的 sentence 关联。词级时间未知时从参考句首回听。参考与识别词数乘积超过 1600 万时按时间重叠展示片段。纯插词看计数和识别文本，缺少内部事件时只能查看已有报告数据。
- 上述验收依赖 Python Playwright 和 Chromium，`--fixed` 检查双人样本无错词且第三次提交正确换人。复核带 4 个错分词的旧基线时省略该参数。两者都检查 780 / 900 ms 事件。覆盖断网打开、单步、合成音频、切换全部实验、对照、追加报告、转义和拒绝未知音频。

## GPU 对照

Run from the engine checkout after tools/lab_worker stages the verified models and
two synthetic SAPI fixtures. Check the worker is idle or coordinate the queue.
Games take priority. Stop your own job with `pc stop ID` if needed.

~~~powershell
pc status
pc jobs
pc sync tools/lab_gpu
pc run 'mkdir -p /opt/interpreter-lab/gpu && cp /mnt/d/Compute/work/lab_gpu/compare.py /opt/interpreter-lab/gpu/ && /usr/bin/python3 /opt/interpreter-lab/gpu/compare.py'
pc state ID
pc logs ID
New-Item -ItemType Directory -Force out/lab_gpu | Out-Null
Push-Location out/lab_gpu
pc fetch ID
Pop-Location
~~~

The worker needs Python 3.11+ and its ROCm llama-server on PATH. Both runs use
the same binary, raw tokens of the direct Chinese translation prompt from
text_processing.cpp and translator_engine.cpp, greedy decoding, one slot and
disabled prompt caching. CPU disables devices. GPU requests 99 layers.
The script closes each loopback server before proceeding. Review cpu.log and
gpu.log to confirm model buffers and offloaded layers.

comparison.json includes both server commands without ephemeral credentials,
model SHA-256, source sentences, tokens, translations, timings and a summary.
Each backend first warms up with one discarded request, then translates the
same 11 reference sentences three times in order. Speedup divides total CPU
wall time by total GPU wall time across the 33 completion requests. Wall time
includes local HTTP and response decoding, excludes tokenization, startup and
warmup. Exact compares decoded strings including whitespace. Stable sources
counts sentences with identical outputs over the three repetitions.

This isolates translation on synthetic reference text. It does not measure
ASR, TTS, full pipeline latency, translation quality or device performance.
The standalone worker binary is separate from the pinned SDK build.

## 真机校准

从引擎仓库根目录执行。只用两份已知 SHA-256 的合成 PCM，16 kHz 单声道 PCM16LE。需要已授权的 Mate 80 Pro、OpenHarmony native SDK、锁定版本的 llama.cpp、本地模型和配套的 arm64-v8a OHOS 运行库。libonnxruntime.so 同目录需有 libc++_shared.so。

```powershell
python -B -m unittest discover -s tools/lab_device
python -B tools/build.py ohos --sdk "$sdk/native" --llama "$llama" --out out/lab_device
& "$sdk/toolchains/hdc.exe" list targets
python -B tools/lab_device/replay.py --hdc "$sdk/toolchains/hdc.exe" --serial "$serial" --runtime "$ort" --out out/lab_device/live01
python -B tools/lab_device/calibrate.py --device out/lab_device/live01 --suite "$suite" --out out/lab_device/live01.json
```

`$sdk` 指向 openharmony，`$ort` 为 libonnxruntime.so 文件，`$suite` 为 tools/lab_suite 拉回的任务目录。设备脚本检查机型、ELF、模型和输入，独立 UUID 目录内逐文件校验，实时投送，开启 OI_LAB_TRACE，显式 BALANCED，目标 zh，关闭 TTS，不安装应用、不开麦。清理后验证目录消失，成功时生成 cleanup.ok。若连接中断，stage.json 给出本次目录供恢复后核对。每次使用新输出目录。

### 对照已有报告

```powershell
python -B tools/lab_device/calibrate.py --device "$archive" --worker "$baseline" --out out/lab_device/history.json
python -B tools/lab_device/calibrate.py --device "$archive" --suite "$suite" --out out/lab_device/trace-all.json
```

历史目录每个子目录含 request.json、summary.json 与 metrics.json。检查请求中的 PCM 摘要、文件名、计数、目标语言和 TTS，历史 HAP 的预设取请求值，无法从旧报告独立证明生效配置。可重复传 --device。--worker 接受带 environment.txt 的旧基线，minusWorker 计算原始差，可能跨 TTS 配置。--suite 只比较原始 PCM、同预设同 TTS 的实时 CLI，无故障延迟注入。校验输入、参考、原始指标摘要，跳过仿真和加速投送。缺少对应配置时 minusSuite 为空。输出差值方向为设备减算力机。脚本成功表示完成比较，质量结论需看各项分数。
