# 离线同传引擎架构与接入设计

引擎将连续语音转成可增量更新的双语字幕、说话人信息和可选译音。一次会话拥有识别上下文和待处理任务。宿主选择外部 PCM 或托管音频，负责权限、模型交付、界面和数据持久化。

[会话与回调](#会话与回调) · [移动构建](docs/mobile.md) · [模型](models/README.md) · [无声仿真](docs/simulation.md) · [故障记录](docs/known-issues.md) · [验收](docs/validation.md) · [版本记录](CHANGELOG.md)

## 当前范围

2026-12-19 核对时，本地和远端 main 均为 `b4cae29`，耳边译本地候选锁定同一提交，核对时应用远端锁为 `befffe1`。SDK 为 `0.1.0-alpha` 源码预览，公开 C 会话目标语言限中英。鸿蒙应用通过 HAR 的 CoreSession 接口传递更多配置。应用的语言菜单、公开接口支持范围、模型能力与真机实测结论应分别记录。

| 接入方 | 入口 | 宿主需要决定的事 |
| --- | --- | --- |
| 已有采集链或离线文件 | [C 接口](include/offline_interpreter.h)、[示例](examples/pcm.cpp) | 输入节奏、播放队列、结束时排空还是取消 |
| Android | [Kotlin SDK](android/sdk/src/main/java/org/offlineinterpreter)、[JNI](android/jni.cpp) | 外部 Interpreter 或托管 Microphone、权限、路由恢复与生命周期 |
| HarmonyOS | [HAR 导出](harmony/sdk/Index.ets)、[原生绑定](harmony/sdk/src/main/cpp) | PcmInterpreter、Microphone 或应用级 CoreSession，异步事件归属与手动播放 |

## 处理链与修改入口

```mermaid
flowchart TD
  A[外部 PCM 或托管采集] --> B[CoreSession]
  B --> V[人声检测与端点]
  V --> R[流式识别]
  R --> P[原文预览]
  R --> C[断句与提交]
  B --> S[声纹特征与说话人归属]
  S --> T[字幕组装]
  C --> T
  T --> M[翻译]
  P --> H[宿主字幕]
  M --> H
  M --> Y[可选语音合成]
  Y --> O[宿主回调或托管输出]
```

图中箭头表示数据依赖。预览、译文和音频可以在不同时间到达。修改时从 [CoreSession](src/core_session.cpp) 的事件产生点回查，分清输入时间、提交时间和宿主收到回调的时间。

| 问题 | 查阅实现 | 判断方法 |
| --- | --- | --- |
| 音频开头或尾部缺失 | [PCM 适配](src/interpreter.cpp)、[语音端点](src/vad_endpoint.cpp)、[Silero](src/silero_vad_engine.cpp) | 核对采样率、最后一帧、暂停和结束操作，比较投送与实际识别范围 |
| 一次停顿没分句 | [Qwen3-ASR](src/qwen3asr_engine.cpp)、[断句](src/sentence_committer.cpp)、[静音探测](include/offline_ai/audio_dsp.h) | 分别检查候选标点、最近静音证据和模型返回时机。端点与句子提交各有独立条件 |
| 文字正确但归属错误 | [CAM++](src/campp_engine.cpp)、[聚类](src/speaker_clusterer.cpp)、[字幕组装](src/transcript_assembler.cpp) | 记录有效语音时长、候选相似度与领先幅度，对比提交前、提交时和最终归属 |
| 译文慢或积压 | [翻译](src/translator_engine.cpp)、[调度](src/inference_scheduler.cpp) | 同时查看排队时间、推理时间和未完成句数。记下语速、模型文件和后端 |
| 有字幕但听不到 | [合成](src/kokoro_tts_engine.cpp)、平台输出绑定 | 依次确认是否启用合成、模型就绪、是否产生音频、私密路由和实际播放结果 |

### 断句与短句换人

长段收尾由 VAD 确认音频归属。28 秒上限触发时会在最后 2.8 秒内回找低能量切点，流式预览最多消费当前 VAD 窗口的前 25.2 秒。任务入队和实际取音时都检查这个上限，计入滚动重置后保留的音频，扣除 VAD 已经释放的前缀。超出范围的待处理音频留给收尾步骤，切点之后的音频交给下一段。这样可以沿用已解码的上下文，避免在预览越过切点后按字幕估算时间重新取音，跳过尚未提交的词。代价是接近上限时临时字幕可能等待更久。验收时对同一长句分别正常回放和延迟最后一次预览，检查收尾时已解码长度不越过实际切点、未提交的从句完整、后续发言无重复。

[会话](src/core_session.cpp)按 VAD 给出的语音段收尾。声纹判断只参与说话人归属、字幕分卡和翻译路由，不得切走识别流中的音频。句界时间由文本估算，可能已经落在下一人开口之后。按这个时间截取残句重新识别，会漏掉开头几个词。正常收尾沿用原识别流，只补入尚未送入的采样，由 [SentenceCommitter](src/sentence_committer.cpp) 去除已提交的前缀。模型仍可修订未稳定的尾词。没有可用流或流式识别失败时才用 VAD 保留的音频兜底。

滚动重置时保留未提交预览的前两个词。新窗口以同样的两个词开头时，说明这段话在重置前已经出现，即使和上句末尾相同也保留。单个词加句末标点可以是独立回答，保留这类回答及其重复。继续处理多词重叠、预览前多出的逗号片段和标签。兜底识别可能增删已提交句子里的词。前缀不一致时按词计算编辑距离，取距离最小的前缀，同分选择较短者，以免截掉回答开头。验收覆盖独立短答、真实重复、回声和问句增减一词。

同一语音段内，逐句取音交给 CAM++。当两秒以内的问句后面还有发言，且取样中至少有 300 毫秒有声帧，接着出现 200 毫秒以上的安静和新的声音时，只用停顿前的声音判断提问者。这条规则只缩短声纹取样，保留字幕时间、原文和识别上下文。取样过短时按已有短句规则处理。没有可用句界的半句接话仍可能合在一张字幕卡里。

验收时重复回放问答，在最后一次流式识别仍在执行时结束输入。核对原流正常收尾、已提交问句只出现一次、回答首尾完整，再分别核对提问者、回答者和后续发言的归属。用词内短停顿、开头静音和同一人停顿后继续作为对照。长段另按上面的 28 秒边界验收。

滚动识别窗口会释放旧音频。后一句还有未提交文字时，先在估计的句界附近寻找低能量位置，再检查切点前后各 60 ms 内的每个 20 ms 音频块。切点晚于估计句界时，检查范围向前覆盖到估计句界，避免跳过下一句开头。只有各块均低于静音阈值才允许在这里重置。词内短暂的低音量也可能成为局部最低点，直接截断会让下一句丢失开头。证据不足时保留上下文，仍由 28 秒端点上限保护 30 秒模型窗口。验收时对照词内短谷和持续停顿，重复回放同一录音，分别核对尾句、漏词和重复词。

`recent_quiet_probe_16k` 在无遗留采样、静音标记至少为 3200 点且早于缓冲末尾时，接受距末尾最多 640 点的证据。16 kHz 下这段距离是 40 ms。这个限制影响提交判断，音频仍送识别。更改前先用 [逻辑用例](tests/test_core_logic.cpp) 覆盖临界点，再用相同音频检查漏切和误切。

常规质量门槛仍为 900 毫秒。对有效语音达到 750 毫秒、未满 900 毫秒的低质量短句，只在至少两名已知说话人中匹配到另一人、相似度不低于 0.66、领先不低于 0.25、报告的重叠比例小于 0.20 时切换。该分支沿用低质量标记，不新增或更新声纹。追踪原因为 `short_known_speaker`。重叠比例未提供时沿用引擎默认值 0，不能据此判定现场无人插话。

短句复核使用[双人样本](docs/simulation.md#核对双人短句)。离线重算只判断局部条件，改动聚类后必须观察后续句子是否受到影响。

一次识别可包含不同语言的回答。自动模式下，中英分句在本人判断和翻译前用现有文字检测核对语言，只有明确识别为另一种语言时才修正。混合或不确定的文字沿用原判断，手动语言锁优先。验收时以中文为目标语言，在同一段中先用中文提问再用英文回答，检查只有英文回答入翻译队列，并与手动锁定中文对照。

### 并发、取消与输出

[调度器](include/offline_ai/inference_scheduler.h)划分 Asr、Translate、Npu、Io、Tts、Control 六个执行队列，按优先级和替换键处理任务。存在 Npu 队列不代表设备已启用加速。排查延迟要记录队列深度、等待时间和取消次数。回调处理尽快返回，宿主按会话和卡片编号合并结果，释放时丢弃过期更新。

正常结束输入时，队列中已有的完整语音不能被最后的清理任务挤掉。无识别流的空尾段直接清理，仍有识别任务时交给原识别队列清理。允许最后一个有效尾段随已有任务一起排空。验收时先积压 6 段，再分别送入 40 毫秒和 400 毫秒的末段，检查保留的音频编号和顺序。

外部 PCM 正常读完时使用 `oi_finish`。暂停时该调用返回状态错误，需先恢复。实现会补齐残帧，主动提交剩余语音，等待任务、提交暂存内容、再次等待并停止。用户主动取消用 `oi_stop`，同时清空宿主侧输出。测试结束行为时分别覆盖正常读完、暂停中断和下一次启动。

## 依赖与版本管理

- 模型文件按[清单](models/manifest.json)核对路径、大小与摘要。记录实际解码器和量化配置。应用端有单独的资源目录，变更文件时一并确认下载、校验和旧文件迁移。
- 原生依赖查 [llama.cpp 版本](cmake/llama-revision.txt)和[移动运行库锁](third_party/mobile-runtime-lock.json)。通用包、指定指令集包、自适应包分开记录。自适应 ARM64 同时验证支持设备的选择结果和不支持设备的通用回退。
- 每次交付记录完整 Git 提交、SDK 版本、编译参数、ABI、模型清单和产物摘要。源码包由 [package_source.py](tools/package_source.py) 从干净的已提交工作树生成。预览包还需核对示例和 [第三方声明](THIRD_PARTY_NOTICES.md)。源码许可与权重、声线及移动二进制分发授权分别审查。
- 接口语义、模型或后端改变时同步更新本文、相应测试及 [CHANGELOG](CHANGELOG.md)。预览版本号可跨多个内部修订，下游按完整提交锁定，重建后由应用单独验收。引擎主线推进不会自动更新应用锁。

## 验收边界

先按[验收手册](docs/validation.md)跑无模型检查，再用固定输入比较识别、归属、译文完成和音频输出。主机回放、模拟器、真机文件回放和现场收音分别报告。当前尚未关闭的语音处理现象见[故障记录](docs/known-issues.md)。历史鸿蒙双人样本存在超时，手动中文重播、耳机断连、Android ARM64 真机与持续播放仍需按当前包复核。优先验证音频正确性，再测首音、内存和耗电。路线图中的版本均为提案。

## 会话与回调

[公开 C 头文件](include/offline_interpreter.h)仅依赖标准 C 类型。[示例](examples/pcm.cpp)演示调用顺序。应用以 `add_subdirectory` 引入引擎并链接 `offline_ai_core`，让 CMake 传递依赖，勿单独复制一个静态库。

### 外部 PCM

1. 调用 `oi_create` 注册事件、音频回调和上下文，句柄创建失败返回空指针。每个句柄使用一个串行控制线程。模型加载、收尾、停止和销毁都可能阻塞。
2. 调用 `oi_load` 配置模型目录。开启 TTS 需要音频回调。语音模型按需加载，文件检查通过仍需一次真实合成验证。
3. 如需过滤本人，启动前用 `oi_enroll` 传入 1～30 秒干净的本人语音，推荐 5 秒。声纹保留在会话内存。调用 `oi_start` 指定 zh 或 en 和过滤开关。
4. 按采集顺序和实际节奏调用 `oi_push`。传入 1～16000 个 16 kHz 单声道浮点采样，范围 [-1,1]，拒绝 NaN。建议每次 320 或 640 点，SDK 内部拼为 640 点。输入缓冲区在函数返回后可复用。时间基准为送入时刻，文件输入需自行控速。
5. `oi_pause` 切换暂停和恢复，暂停会丢弃尚未拼满一帧的输入。暂停期间拒绝推入音频。
6. 文件结束调用 `oi_finish`，补足最后一帧并主动提交剩余语音，等待推理和合成。直接调用 `oi_stop` 则取消待处理内容。之后可再次启动。最后调用 `oi_destroy` 释放句柄。

| 回调 | 数据与处理 |
| --- | --- |
| `engineStatus` | 各模型就绪状态和后端。模型异步就绪时会多次更新 |
| `subtitleUpsert` | 以 `card.id` 覆盖同一字幕。原文可先到，译文稍后更新，结合 `isStreamingAsr`、`isTranslating` 和 `sentences` 判断状态 |
| `subtitles`、`speakers` | 完整快照，按 `speakerId` 关联说话人 |
| `notice`、`backpressure` | 错误提示或处理积压。缩短回调工作，避免在采集线程中等待界面 |
| 音频 | 字幕 ID、采样率、单声道有符号 PCM16、采样点数。每句可有多段，按接收顺序播放 |

事件与音频可从不同线程到达，不保证跨线程全局顺序。回调中的指针只在调用期间有效。立即复制到有界队列，避免重入 SDK、阻塞或抛出异常。停止时清空宿主播放队列，异步界面消息用本次会话编号过滤。ArkTS 的线程安全回调排队后可能晚于原生操作返回。

`OI_INVALID_ARGUMENT` 表示参数或音频格式错误，`OI_INVALID_STATE` 表示调用阶段错误。模型加载失败返回 `OI_MODEL_ERROR`，排查路径、校验值和动态库。注册失败返回 `OI_ENROLLMENT_ERROR`，检查人声长度与音量。其他内部失败返回 `OI_INTERNAL_ERROR`。

### 托管模式

Android 使用 `Microphone`，HarmonyOS 使用 HAR 导出的 `Microphone`。宿主负责麦克风授权、前后台策略和生命周期。仅字幕模式禁用 TTS。托管播放检查耳机路由，路由不确定时停止输出。Android 路由丢失后需重新开始会话。上述路由行为仍需真机验证。

当播放无法启动或被路由变化、音频中断等原因取消时，托管适配器通过事件 `outputMuted` 传递 JSON 布尔值 `true`。宿主可以提示检查媒体输出并保留字幕。此事件只描述一次中断，不能用来判断当前耳机是否已连接，也不能作为实际播放成功的证明。鸿蒙手动字幕重播和音色试听走相同的输出检查。

Android 的 `Interpreter.Failure` 继承 `IllegalStateException`，其 `code` 对应 C 接口的 `oi_result`。示例根据错误码给出中文提示，接入时可自行本地化。

外部模式使用 Android `Interpreter` 或 HarmonyOS `PcmInterpreter`。两端示例只统计回调采样数，播放由宿主决定。

### HarmonyOS 手动播放结果

适用于 HAR 的原生 CoreSession 接口。整条、分句和音色试听共用同一会话的抢占通道。使用默认导出调用，参数与旧接口相同。

```typescript
import engine, { NativeManualPlaybackRequest } from 'offline-interpreter-engine';

class PlaybackView {
  private latest: string = '';

  async play(handle: number, preview: boolean): Promise<void> {
    const task: NativeManualPlaybackRequest = preview ?
      engine.coreSessionPreviewVoiceWithResult(handle, '', 'zh', '音色试听') :
      engine.coreSessionReplayTextWithResult(handle, '你好', 'zh', 1);
    this.latest = task.requestId;
    const result = await task.result;
    if (result.requestId !== this.latest) return;
    this.latest = '';
    if (result.status === 'CANCELLED' || result.status === 'COMPLETED') return;
    console.info(result.status + ' / ' + result.reason);
  }
}
```

请求发起时同步获得进程内唯一的字符串 requestId。同一字幕的多次请求使用不同编号。result 是唯一最终结果，含 requestId、status 和 reason。单次请求内部拆成多个片段时只返回一次结果。以最先确认的结束原因为准，后续清理和取消不会覆盖它。

| status | reason | 含义 |
| --- | --- | --- |
| COMPLETED | drained | 输出适配器按现有排空规则正常结束，无法据此确认听感 |
| CANCELLED | user_stop、replaced、session_released | 停止或会话操作取消、被新请求替换、会话释放 |
| BLOCKED | paused、thermal_hot | 暂停默认限制重播，过热限制重播和试听 |
| INVALID_REQUEST | empty_text、unsupported_language、invalid_session | 输入或句柄无效 |
| MODEL_UNAVAILABLE | not_ready、load_failed | 未就绪或按需加载失败 |
| SYNTHESIS_FAILED | engine_error、no_audio | 发音转换或推理报错，或未生成音频 |
| OUTPUT_UNAVAILABLE | no_sink、no_private_route、renderer_start_failed | 无输出适配器、无私密路由或渲染器启动失败 |
| OUTPUT_INTERRUPTED | route_changed、interrupted、renderer_error | 路由变化、系统中断或渲染器故障 |
| INTERNAL_ERROR | scheduler_unavailable、unexpected_error | 任务无法调度或内部错误 |

新接口发生模型、合成、输出或内部错误时，通过现有会话事件回调投递 `manualPlaybackError`。载荷为结果同形的 JSON 字符串。事件只用于诊断，可能晚于 Promise 到达或在会话释放时被丢弃。按 requestId 关联，不要重复提示。旧 `outputMuted` 和 `playbackModelPending` 仍是会话级通知，不可用于归因到某个请求。

鸿蒙宿主可以在每次更新 `NativeSessionConfig` 时传入 `allowReplayWhilePaused: true`，允许暂停收音后主动发起字幕重播。默认值为 false。暂停操作仍会中断当时的播放，之后的手动重播不会恢复麦克风或自动播报。温控和私密输出限制依然生效。

旧 `coreSessionReplayTextAsync` 和 `coreSessionPreviewVoiceAsync` 保留 Promise<boolean>，仅完成返回 true。没有输出适配器时手动播放返回 false。主动停止继续使用 `coreSessionCancelPlayback(handle)`。Android 和公开 C API 未新增入口。
