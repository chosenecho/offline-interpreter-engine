# 会话与回调

[公开 C 头文件](../include/offline_interpreter.h)仅依赖标准 C 类型。[示例](../examples/pcm.cpp)演示调用顺序。应用以 `add_subdirectory` 引入引擎并链接 `offline_ai_core`，让 CMake 传递依赖，勿单独复制一个静态库。

## 外部 PCM

1. 调用 `oi_create` 注册事件、音频回调和上下文，句柄创建失败返回空指针。每个句柄使用一个串行控制线程。模型加载、收尾、停止和销毁都可能阻塞。
2. 调用 `oi_load` 配置模型目录。开启 TTS 需要音频回调。语音模型按需加载，文件检查通过仍需一次真实合成验证。
3. 如需过滤本人，启动前用 `oi_enroll` 传入 1～30 秒干净的本人语音，推荐 5 秒。声纹保留在会话内存。调用 `oi_start` 指定 zh 或 en 和过滤开关。
4. 按采集顺序和实际节奏调用 `oi_push`。传入 1～16000 个 16 kHz 单声道浮点采样，范围 [-1,1]，拒绝 NaN。建议每次 320 或 640 点，SDK 内部拼为 640 点。输入缓冲区在函数返回后可复用。时间基准为送入时刻，文件输入需自行控速。
5. `oi_pause` 切换暂停和恢复，暂停会丢弃尚未拼满一帧的输入。暂停期间拒绝推入音频。
6. 文件结束调用 `oi_finish`，补足最后一帧并送入 2.4 秒静音触发断句，等待推理和合成。直接调用 `oi_stop` 则取消待处理内容。之后可再次启动。最后调用 `oi_destroy` 释放句柄。

| 回调 | 数据与处理 |
| --- | --- |
| `engineStatus` | 各模型就绪状态和后端。模型异步就绪时会多次更新 |
| `subtitleUpsert` | 以 `card.id` 覆盖同一字幕。原文可先到，译文稍后更新，结合 `isStreamingAsr`、`isTranslating` 和 `sentences` 判断状态 |
| `subtitles`、`speakers` | 完整快照，按 `speakerId` 关联说话人 |
| `notice`、`backpressure` | 错误提示或处理积压。缩短回调工作，避免在采集线程中等待界面 |
| 音频 | 字幕 ID、采样率、单声道有符号 PCM16、采样点数。每句可有多段，按接收顺序播放 |

事件与音频可从不同线程到达，不保证跨线程全局顺序。回调中的指针只在调用期间有效。立即复制到有界队列，避免重入 SDK、阻塞或抛出异常。停止时清空宿主播放队列，异步界面消息用本次会话编号过滤。ArkTS 的线程安全回调排队后可能晚于原生操作返回。

`OI_INVALID_ARGUMENT` 表示参数或音频格式错误，`OI_INVALID_STATE` 表示调用阶段错误。模型加载失败返回 `OI_MODEL_ERROR`，排查路径、校验值和动态库。注册失败返回 `OI_ENROLLMENT_ERROR`，检查人声长度与音量。其他内部失败返回 `OI_INTERNAL_ERROR`。

## 托管模式

Android 使用 `Microphone`，HarmonyOS 使用 HAR 导出的 `Microphone`。宿主负责麦克风授权、前后台策略和生命周期。仅字幕模式禁用 TTS。托管播放检查耳机路由，路由不确定时停止输出。Android 路由丢失后需重新开始会话。上述路由行为仍需真机验证。

当播放无法启动或被路由变化、音频中断等原因取消时，托管适配器通过事件 `outputMuted` 传递 JSON 布尔值 `true`。宿主可以提示检查媒体输出并保留字幕。此事件只描述一次中断，不能用来判断当前耳机是否已连接，也不能作为实际播放成功的证明。鸿蒙手动字幕重播和音色试听走相同的输出检查。

Android 的 `Interpreter.Failure` 继承 `IllegalStateException`，其 `code` 对应 C 接口的 `oi_result`。示例根据错误码给出中文提示，接入时可自行本地化。

外部模式使用 Android `Interpreter` 或 HarmonyOS `PcmInterpreter`。两端示例只统计回调采样数，播放由宿主决定。

## HarmonyOS 手动播放结果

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
