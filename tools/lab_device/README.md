# OHOS 文件回放与跨端对照

从引擎仓库根目录执行。只用两份已知 SHA-256 的合成 PCM，16 kHz 单声道 PCM16LE。需要已授权的 Mate 80 Pro、OpenHarmony native SDK、锁定版本的 llama.cpp、本地模型和配套的 arm64-v8a OHOS 运行库。libonnxruntime.so 同目录需有 libc++_shared.so。

```powershell
python -B -m unittest discover -s tools/lab_device
python -B tools/build.py ohos --sdk "$sdk/native" --llama "$llama" --out out/lab_device
& "$sdk/toolchains/hdc.exe" list targets
python -B tools/lab_device/replay.py --hdc "$sdk/toolchains/hdc.exe" --serial "$serial" --runtime "$ort" --out out/lab_device/live01
python -B tools/lab_device/calibrate.py --device out/lab_device/live01 --suite "$suite" --out out/lab_device/live01.json
```

`$sdk` 指向 openharmony，`$ort` 为 libonnxruntime.so 文件，`$suite` 为 tools/lab_suite 拉回的任务目录。设备脚本检查机型、ELF、模型和输入，独立 UUID 目录内逐文件校验，实时投送，开启 OI_LAB_TRACE，显式 BALANCED，目标 zh，关闭 TTS，不安装应用、不开麦。清理后验证目录消失，成功时生成 cleanup.ok。若连接中断，stage.json 给出本次目录供恢复后核对。每次使用新输出目录。

## 历史数据

```powershell
python -B tools/lab_device/calibrate.py --device "$archive" --worker "$baseline" --out out/lab_device/history.json
python -B tools/lab_device/calibrate.py --device "$archive" --suite "$suite" --out out/lab_device/trace-all.json
```

历史目录每个子目录含 request.json、summary.json 与 metrics.json。检查请求中的 PCM 摘要、文件名、计数、目标语言和 TTS，历史 HAP 的预设取请求值，无法从旧报告独立证明生效配置。可重复传 --device。--worker 接受带 environment.txt 的旧基线，minusWorker 计算原始差，可能跨 TTS 配置。--suite 只比较原始 PCM、同预设同 TTS 的实时 CLI，无故障延迟注入。校验输入、参考、原始指标摘要，跳过仿真和加速投送。缺少对应配置时 minusSuite 为空。输出差值方向为设备减算力机。脚本成功表示完成比较，质量结论需看各项分数。

## 2026-12-16 实测记录

历史归档 ear-extra-1797315631435 共 9 份，HAP 摘要前缀 986d209d 和 ff3048cc。算力机追踪任务 20261216-125038-49b730，旧 TTS 基线 20261216-124702-ab6549。以下均按 tools/lab 重新计分。延迟从参考句尾算到匹配词所在译文全部完成，单位 ms。缺词或未完成译文的句子记 null。每份双人样本仅 6 句，P95 为最大值。

|双人输入，关闭 TTS|WER|说话人错词 / 对齐词|P50|P95|
|---|---:|---:|---:|---:|
|历史 HAP 986d209d BALANCED|0|4 / 81|3683|4387|
|历史 HAP ff3048cc BALANCED|0|4 / 81|3860|5483|
|算力机 base BALANCED|0|4 / 81|5963|6667|
|算力机 repeat BALANCED|0|4 / 81|5989|6695|

四份逐词错位均为第 26–29 词。两个历史 HAP 与两轮算力机两两逐句对照，设备记录短 561–2835 ms，同句重复比较有相关性。历史双人六份中仅 986d209d 的 LONG 一次全对，算力机 FAST 与 LONG 仍错相同四词。历史单人三份和算力机单人 base 均为 WER 0、说话人错误 0 / 65。单人 BALANCED 历史 P50/P95 为 3671/4803，算力机为 3825/6752。旧 TTS 基线双人 P50/P95 为 6062/6709，单人为 3354/3844，单独列出。

当前 OHOS arm64-v8a Release 构建成功，设备未连接，未获得当前探针在手机上的运行证据。历史 HAP 和工作树 CLI 的版本、运行环境与调度可能不同，不能从这些数据推出通用速度倍率或当前手机端内部切片原因。
