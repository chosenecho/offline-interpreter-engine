# 引擎测试与发布验收

[中文接入指南](../README.zh-CN.md) · [移动端构建](mobile.md) · [无声仿真](simulation.md) · [故障记录](known-issues.md) · [接口约定](../DESIGN.md#会话与回调)

在引擎仓库根目录执行。按所改的模块选择下面的检查。记录源码提交、构建参数、设备和系统、实际后端、模型摘要、样本与参考文件摘要。分开报告执行失败、质量未达标和未测场景。

## 无模型检查

Linux 或 WSL 需要 Python、CMake、C++17 编译器和 Git。以下命令不采集音频。

```sh
python3 -B -m unittest discover -s tests
python3 -B -m unittest discover -s tools/lab
python3 -B -m unittest discover -s tools/lab_device
cmake -S . -B out/logic -DENABLE_LLAMA_CPP=OFF -DOFFLINE_AI_BUILD_TESTS=ON
cmake --build out/logic --parallel 3
ctest --test-dir out/logic --output-on-failure --timeout 180
```

另在装有 DevEco 和 ARM64 SDK 库的 Windows 环境中设置 `OI_TEST_HAR=1`，单独运行 `python -B -m unittest discover -s tests -p test_har_build.py`，检查通用与自适应 HAR 的来回切换。

## 真实模型与离线运行

按[主机构建步骤](../README.md#build-a-replay-client)准备可执行文件、[模型](../models/README.md)、合成样本和独立运行库。在支持用户与网络命名空间、已安装 `unshare` 和 `strace` 的 Linux 环境执行隔离检查。

```sh
python3 -B tools/check_models.py out/models --tts
python3 -B tools/offline_smoke.py out/host out/models out/fixtures/01_single_speaker_talk.pcm out/runtime
```

分别记录首次加载和复用缓存的耗时。检查模型不完整、文件损坏、清除缓存后重建及离线重启。比较 Q4 与 Q8 时固定输入、线程、设备和计时模式，确认实际加载的解码器。文件体积不能证明推理速度。

## 回归场景

| 改动 | 必查行为 |
| --- | --- |
| 分段、识别和说话人 | 跑[无声仿真](simulation.md)及与改动对应的逻辑用例。对照归属、换人边界和译文完整性，检查短句、连续发言、句首句尾和尾句排空。当前不能把仿真通过解释为重叠讲话已经可分开，未关闭现象见[故障记录](known-issues.md) |
| 翻译与调度 | 实时投送和快放分别跑。检查积压、漏译、重复提交、切换语言时的旧任务、结束时的尾句与长时间内存占用 |
| 手动重播与试听 | 分别验证自动播报开关、暂停时宿主授权、停止、连续点击、音色切换、合成失败和输出中断。核对完成回调与实际听感 |
| 移动端打包 | 在干净应用中接入 HAR 或 AAR，核对 ABI、共享运行库、许可证、加速后端及通用回退。检查升级安装保留原有会话和模型 |
| 设备音频 | 区分注入 PCM、实际输入和播放。单独验证耳机连接、断连、重连、后台恢复、首音、吞字、重复与语速。断连时关注是否意外外放 |

文件回放不能证明麦克风、蓝牙路由、扬声器、发热或后台保活正常。真机采集需提前获得授权。示例、主机和模拟器结果按各自环境记录，不能替代目标发行包的真机验收。

## 分发前

在干净、已提交的源码上运行 `python3 -B tools/package_source.py --output out/source-release`，核对源码归档与提交。按[第三方声明](../THIRD_PARTY_NOTICES.md)复核运行库与模型的分发条件。发行说明列出测试范围、已知限制和未覆盖设备，不打包个人数据和本地实验结果。
