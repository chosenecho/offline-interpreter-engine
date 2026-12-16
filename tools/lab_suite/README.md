# 合成回放套件

先按 [算力机准备](../lab_worker/README.md) 部署 current、build-current、runtime、models 和两组合成 fixtures。源码或探针有更新时先重新部署并确认编译作业成功。以下命令在引擎仓库根目录执行。

~~~powershell
pc status
pc jobs
python -B tools/lab_suite/worker.py --html
~~~

默认只提交一次已部署的 CPU 套件，打印作业号，等待并取回到 out/lab_suite/results/作业号。执行期间避免启动游戏，必要时用 pc stop 作业号。连接中断后用同一作业号恢复。只在本地复核已有结果时使用 --verify。

~~~powershell
$id = Read-Host '输入已有作业号'
# 中断后继续等待并取回
python -B tools/lab_suite/worker.py --fetch $id
# 已取回时直接本地复核
python -B tools/lab_suite/worker.py --html --verify "out/lab_suite/results/$id"
~~~

--html 会在本次作业目录中生成或更新 index.html，内嵌两份报告和两段原始合成音频。质量门槛未通过也可生成，省略此参数则只复核数据。

每组的 report.json 可独立打开。02 包含实时 BALANCED 两轮、FAST、LONG、取消实时投送的 burst、故障组合和音频变换。fault 每 100 帧置零一帧，叠加投送抖动与 ASR、翻译延迟。transformed 使用快放，包含重采样、句间停顿、前置静音、增益与噪声。virtual 和 backlog 从首轮固定识别结果模拟排队，后者每次翻译增加 3000 毫秒。另编译生产判定函数并对首轮句子事件扫描门槛，结果见 isolate.json。01 只跑实时 BALANCED。全部关闭 TTS，不采集麦克风。语音合成验收另见 lab_worker。

本地复核会检查输入和指标哈希、重新评分并检查门槛、重放虚拟时钟、核对隔离探针证据。看到 Evidence verified 后，PASS 退出 0，FAIL 退出 1。保留默认零错误门槛，压力场景和回归比较也计入整体结果，因此即使所有步骤顺利完成仍可能 FAIL。若没有这行输出，应检查异常信息及作业 log。快放和虚拟时钟的时间不可当作实时用户延迟。
本地复核需要 PATH 中的 g++ 和 C++17 支持。工具在临时目录编译本地生产判定函数，对每个句子事件逐行核对 12000、12480、12800、13600、14400、16000 样本六档结果，含跳过原因。旧版无 thresholds 且无 shadowProbe 字段的报告按原四档复核。下载的探针只核验哈希。旁路分类仅用于离线分析，不改变实时发言人。
