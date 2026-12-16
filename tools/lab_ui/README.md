# 同传实验室

直接双击 index.html，在 Chromium 或 Edge 中点“添加报告”，多选本机 tools/lab/run.py 生成的已评分 report.json。追加的实验只在本页存留，刷新后恢复内嵌结果。生成器使用 Python 3.10+ 标准库，在引擎根目录运行。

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
