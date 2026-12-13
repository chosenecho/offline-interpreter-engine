# Issue #1 修复方案 · HarmonyOS 手动重播与音色试听

2026-12-13 · 已实现，手动播放真机验收通过，见[验证记录](validation.md) · 设计基线 `9a91f47` · [GitHub Issue #1](https://github.com/chosenecho/offline-interpreter-engine/issues/1)

## 目标与范围

每次手动播放都能回答三个问题：哪次请求、如何结束、具体原因。用户连续点击字幕或切换试听时，最新请求立即取代旧请求。正常抢占静默结束，真实合成和输出故障可独立诊断。取消即使发生在最后一帧交给渲染器之后，也不能仅凭已经产生音频判定成功。

| 范围 | 本次决定 |
| --- | --- |
| 代码 | 仅修改引擎仓库。共享 C++ 核心提供平台无关的结果，HarmonyOS HAR 增加类型化接口。Android 保持现有接口和行为，执行编译回归 |
| 产品行为 | 保持整条重播、分句重播和音色试听共用抢占通道。保持现有暂停、温控、自动播报及私密输出保护策略 |
| 验收 | 重新构建 HAR，在引擎仓库的 HarmonyOS 示例应用集成并做真机验收。原应用如需兼容性构建，仅在临时副本替换 HAR，保持业务源码不变 |
| 不在本次范围 | 业务应用迁移、用户界面修改、Android 新接口、播放排队配置、远程发布和关闭 Issue |

示例验收覆盖 SDK 到应用的完整调用链。业务应用继续使用旧布尔接口时，无法获得新的细分原因。业务提示的实际改善需等该应用单独接入后确认。

## 已知事实与复现基线

- [NAPI 入口](../harmony/sdk/src/main/cpp/napi_bridge.cpp#L456) 先取消播放，再使用同一会话的 `manual_tts_<handle>` 调度。排队被替换和执行失败都可能返回 false。[调度器](../src/inference_scheduler.cpp) 对被移除任务仍调用取消回调，回调可能同步发生。
- [手动播放](../src/core_session.cpp#L2342) 开始执行时再次取消播放。[取消逻辑](../src/core_session.cpp#L2401) 会清空队列、重置播放权并中止输出。旧任务延迟执行或清理时，需要防止它影响新请求。
- [流式合成](../src/core_session.cpp#L2257) 内部能看到模型、取消、合成错误和 PCM 生成情况。当前缺少输出适配器时仍可能生成 PCM，手动播放需要单独检查是否有可用输出。
- [OHAudio](../harmony/sdk/src/main/cpp/ohos_audio_output.h#L232) 等待结束只返回布尔值，旧事件 `outputMuted` 只有 `true`。Issue 的模拟实验表明，渲染回调取走采样后，正常结束、取消和设备异常仍有不同结果。原始真机误报没有逐请求证据，具体诱因未定。

实施前先在基线运行 [输出模拟测试](../tests/test_ohos_output.cpp)，补入 Issue 中 3 个采样的复现用例，记录返回值、通知次数和回调顺序。先复现接口歧义，再用同一输入验证修复。渲染回调收到 PCM 不能证明扬声器或耳机已完整播出。

## 公开接口草案

保留 `coreSessionReplayTextAsync`、`coreSessionPreviewVoiceAsync` 的参数和 `Promise<boolean>` 返回类型。新增接口同步返回请求标识及完成 Promise，让调用方在异步错误先到达时也能关联请求。

```typescript
interface NativeManualPlaybackResult {
  requestId: string
  status: string
  reason: string
}

interface NativeManualPlaybackRequest {
  requestId: string
  result: Promise<NativeManualPlaybackResult>
}

declare function coreSessionReplayTextWithResult(
  handle: number, text: string, targetLang: string, recordId: number
): NativeManualPlaybackRequest

declare function coreSessionPreviewVoiceWithResult(
  handle: number, speakerKey: string, sampleLang: string, sampleText: string
): NativeManualPlaybackRequest
```

以上为调用形态草案。正式声明用 ArkTS 可编译的常量或枚举约束下表取值，避免宿主解析日志。请求编号使用进程内唯一递增值的十进制字符串，避免跨语言整数精度损失。字幕 recordId 只用于标识内容，同一字幕多次点击必须有不同的 requestId。

| status | reason 示例 | 宿主建议 |
| --- | --- | --- |
| COMPLETED | drained | 正常结束，无提示 |
| CANCELLED | user_stop、replaced、session_released | 静默结束，只有当前请求可以清除当前高亮 |
| BLOCKED | paused、thermal_hot | 按需提示恢复或稍后重试。保留试听允许暂停时执行的规则 |
| INVALID_REQUEST | empty_text、unsupported_language、invalid_session | 对应提示输入、语言或会话问题 |
| MODEL_UNAVAILABLE | not_ready、load_failed | 未就绪时提示等待或检查加载状态。仅在确认缺包时提示导入，加载失败时提示检查播报包 |
| SYNTHESIS_FAILED | engine_error、no_audio | 本次语音合成失败，请重试 |
| OUTPUT_UNAVAILABLE | no_sink、no_private_route、renderer_start_failed | 当前无法播放声音，请检查音频输出 |
| OUTPUT_INTERRUPTED | route_changed、renderer_error | 音频输出已中断。仅在确认路由变化时提示设备变化 |
| INTERNAL_ERROR | scheduler_unavailable、unexpected_error | 本次播放异常，请重试 |

只有已观测到的原因才能细分。例如仅能确认模型未就绪时返回 not_ready。没有证据时不推断文件损坏。旧接口由同一执行路径映射，只有 COMPLETED 返回 true。无输出却合成成功的旧行为属于需纠正的误判，要在兼容性记录中单列。

**事件约定。** 保持旧 `outputMuted` 的触发条件及原始载荷，继续承担全局输出保护。对可归属到手动请求的异步错误，增加 `manualPlaybackError`，沿用现有事件回调的 JSON 字符串载荷，包含 requestId、status、reason。只为已确认的故障发出一次，不将取消转成错误。自动播报与无归属的设备事件不得借用当前手动请求编号。请求 result 是唯一终态来源，错误事件供关联诊断，示例仅根据当前请求的 result 显示一次提示。旧全局事件不用于推断某次手动播放的结果。

## 实施步骤

### 1. 共享核心建立请求生命周期

1. 在 CoreSession 及相关内部头文件定义结果、原因和请求上下文。每个会话保存当前手动请求，排队、执行、等待输出结束共用同一上下文。分句共享请求编号，任一分句失败即结束整次请求，保留首个确定原因。
2. 在提交调度前登记新请求，原子替换旧请求并记录 replaced，再中止旧输出。显式停止标记 user_stop，会话释放标记 session_released，暂停和过热按实际触发点标记。旧、新接口混用也遵循相同规则。
3. 将现有两处取消整理成一次有明确归属的抢占。执行前校验请求仍有效，避免旧任务在新请求登记后再次全局取消。排队期间停止也要使请求失效。调度器取消回调优先读取已记录原因，无替换依据时不得猜测为 replaced。
4. 统一使用一次性终态写入。以请求同步点上最先确认的终态为准，输出故障在发现处登记，正常完成在确认输出结束且仍持有播放权时登记。后续取消、清理、迟到回调不能覆写结果。Promise 由单一出口结算，终态写入和 JS 回调投递分离。
5. 锁内只更新归属和结果，锁外完成调度、设备停止、等待及事件投递。输出清理按流 token 校验，旧请求不得清空新 token、停止新输出或撤销新高亮。会话释放且 JS 环境仍存活时，所有已返回的请求必须结算。

### 2. 保留合成与输出原因

- 在 [core_session.cpp](../src/core_session.cpp) 分开处理输入校验、模型状态、合成结果和输出结果。检查取消标记后再解释合成错误或空 PCM。手动请求要求存在有效输出路径。保留自动播报与外部 PCM 模式原有语义。
- 在共享输出抽象提供带原因的内部结果或兼容扩展，旧适配器沿用默认实现，避免 Android 被迫迁移。OHAudio 从建流前就关联请求，覆盖尚无 token 的启动失败。建流后按 token 保存输出状态，避免依赖全局最近一次失败。
- [OHAudio 适配器](../harmony/sdk/src/main/cpp/ohos_audio_output.h) 分别记录路由不可用、启动失败、运行中路由变化、渲染器报错和主动中止。音频实时回调只传递必要状态，避免直接调用 JS。保留时间戳不可用时现有正常结束路径，禁止因设备变化自动切到外放。
- 保持自动播报原有清队列规则。分别对比抢占前已有队列和手动播放期间新入队内容，不假设被清理的旧内容需要重播。

### 3. 接入 HarmonyOS HAR

- 在 [napi_bridge.cpp](../harmony/sdk/src/main/cpp/napi_bridge.cpp) 新增导出、请求包装和结果转换。复用调度通道，覆盖同步取消回调、无效句柄、调度失败和正常完成。检查 Promise 与线程安全回调资源的创建和释放，未能创建请求时同步报错，避免返回永不结束的 Promise。
- 同步更新 [Native 声明](../harmony/sdk/src/main/cpp/types/liboffline_ai_napi/Index.d.ts)、[HAR 入口](../harmony/sdk/Index.ets)、[API 文档](api.md) 和 [接入文档](mobile.md)。示例演示只处理最新 requestId、按原因提示和事件去重。
- [现有示例](../harmony/sample/entry/src/main/ets/pages/Index.ets) 使用 PcmInterpreter。增加独立 CoreSession 验证入口，直接消费构建出的 HAR，覆盖整条、分句、试听、停止和快速切换，避免仅凭 PCM 示例可构建判定新接口可用。

## 验收矩阵

| 层级 | 场景 | 通过条件 |
| --- | --- | --- |
| 主机输出模拟 | 3 个采样被取走后正常结束、时间戳出错、立即取消、等待中取消 | 前两项完成，后两项取消，均无故障通知 |
| 主机输出模拟 | 无私密路由、建流失败、路由变化、渲染器报错 | 启动前不可用与运行中中断分开，保留原有保护通知次数 |
| 核心测试 | 空文本、语言不支持、暂停、过热、模型未就绪、无输出适配器 | 原因准确，暂停时重播受限且试听遵守现有规则 |
| 核心测试 | 合成器报错、空 PCM、第二分句失败、部分输出后取消 | 已生成音频不能覆盖后续失败，取消不误报合成异常 |
| 调度与桥接 | 同字幕连点，A 重播 → B 试听 → C 重播，排队时停止、运行中释放、混用新旧接口 | A、B 被替换，C 可完成。停止与释放原因正确，每个请求仅结算一次，无悬挂 |
| 竞争测试 | 故障先于取消、取消先于故障、完成后再取消、旧事件晚到 | 用同步屏障控制顺序，分别核对首个终态和事件编号，新请求不受旧清理影响 |
| 实际模型 | 正常加载后触发真实合成后端错误 | 保留后端失败证据及请求结果。未加载模型、模拟错误均不能代替此项 |
| 回归 | 自动播报、私密路由、旧布尔接口、Android 构建 | 对照基线，无额外播报、外放、重复通知及接口破坏 |
| 真机 | 连播两句、重播与试听双向切换、主动停止后再播、耳机断开、无输出路由 | 对照实际听感、事件和终态。旧请求无误提示，新请求能正常完成，断开后无意外外放 |

## 执行与交付记录

1. 按 [主机指南](../README.md) 配置构建目录，运行 `ctest --test-dir <build-dir> --output-on-failure`。先运行输出模拟和核心单测，再跑完整回归。记录基线与修复后结果，竞争用例重复执行并设置超时。
2. 按 [移动端指南](mobile.md) 执行 `./harmony/build_native.ps1` 和 `./harmony/build_har.ps1`，校验双 ABI、类型导出与依赖。用生成的 HAR 构建示例 HAP，另编译旧接口调用样例和 Android 目标。
3. 在已授权的 HarmonyOS ARM64 真机安装签名测试 HAP，使用本地模型、生成的非敏感文本和耳机。记录系统版本、设备、HAR 哈希、模型版本、请求编号、操作顺序、事件、终态和实际听感。日志不包含用户字幕、音频或声纹。
4. 将各项证据写入 [验证记录](validation.md)，逐项标注通过、失败或待验证。真机、签名、模型或真实失败样本缺失时明确列出缺口。主机模拟、构建成功和真机验收分别报告，所有必验项通过后才标记修复验收完成。
