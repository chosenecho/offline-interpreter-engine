# 同传实验室

用单人演讲和双人对话两段合成英语音频，检查识别、换人和中文译文完成时间。全程读文件，不开麦。默认套件在算力机上用 CPU 推理，关闭语音合成（TTS）。

## 短句换人规则

常规质量门槛仍为 900 毫秒。对有效语音达到 750 毫秒、未满 900 毫秒的低质量短句，只在至少两名已知说话人中匹配到另一人、相似度不低于 0.66、领先不低于 0.25、报告的重叠比例小于 0.20 时切换。该分支沿用低质量标记，不新增或更新声纹。追踪原因为 `short_known_speaker`。重叠比例未提供时沿用引擎默认值 0，不能据此判定现场无人插话。

## 运行与复核

从引擎仓库根目录运行。首次使用先按[算力机准备](../tools/lab_worker/README.md)部署依赖、模型、样本和探针。套件复用已部署版本。源码或探针有更新时，先运行 `python -B tools/lab_worker/deploy.py`，用 `pc state 作业号` 确认编译成功。

```powershell
pc status
pc jobs
python -B tools/lab_suite/worker.py --html
```

游戏优先。确认空闲再提交，运行中需要让出机器时用 `pc stop 作业号` 停止自己的任务。脚本会等待并取回结果，打开 `out/lab_suite/results/作业号/index.html` 查看报告、回听原始样本。连接中断后可用 `--fetch 作业号` 恢复。已有结果可在本地重新评分和生成页面，无需重新推理。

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
| 初始化算力机、部署源码或重建基线 | [工作节点](../tools/lab_worker/README.md) |
| 创建实验计划、变换音频、注入延迟和重算换人 | [运行器](../tools/lab/README.md) |
| 批量执行、断线恢复、复核报告 | [回归套件](../tools/lab_suite/README.md) |
| 查看时间轴、加载多份报告和验证离线页面 | [可视化工作台](../tools/lab_ui/README.md) |
| 对照相同输入下的 CPU 与 GPU 翻译请求 | [GPU 对照](../tools/lab_gpu/README.md) |
| 在 HarmonyOS 实机回放合成文件并比较两端 | [真机校准](../tools/lab_device/README.md) |

报告可能包含音频、字幕和本地路径，原件留在受控环境。GPU 单模块结果不代表整条同传链路，主机结果也不能代替[移动端验收](validation.md)。
