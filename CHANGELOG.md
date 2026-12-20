# Changelog

## v0.1.0-alpha · Unreleased developer preview

Stream English and Mandarin through one offline session. Use the C interface for external PCM, or integrate the Kotlin AAR or ArkTS HAR for managed audio. The session returns bilingual subtitles, speaker information and optional translated audio. The first preview supports one [pinned model set](models/README.md).

| Artifact | Use | Contents |
| --- | --- | --- |
| Source ZIP | Build or audit the engine | C++17 core, bindings, samples, tests, model manifest and notices |
| SDK ZIP | Integrate local builds | Android ARM64 AAR, HarmonyOS ARM64 and x86_64 HAR, source, CLI and unsigned examples |
| Samples ZIP | Try both mobile projects | Separate Android and HarmonyOS projects with their SDKs included |

**Source available on GitHub.** No public binaries are available. The two binary bundles still require [distribution review](THIRD_PARTY_NOTICES.md#mobile-notice-delivery-and-provenance). Weights and voice data are separate. The preview API and package layout may change.

### Streaming recognition

- Preserve short replies after a streaming reset and align revised fallback transcripts with earlier sentences.
- Drain queued speech at end of input even when the last fragment is too short to transcribe.
- Check each sentence for a clear change between English and Chinese before routing it for translation in automatic mode.
- Keep the end of long speech buffered until VAD selects a cut. This prevents delayed previews from skipping uncommitted words when the engine splits a long recording.
- Finish each VAD segment on the original recognition stream. Speaker changes can update subtitle grouping without discarding words that have already been transcribed.
- Exclude a following voice from short question embeddings when a pause separates the speakers.
- Keep pending speech in the recognition window when a proposed cut falls in a brief dip within a word. This reduces the risk of losing the start of the next sentence.

### Known issues

- **Overlapping speech** · Simultaneous speech and rapid speaker changes are not separated reliably. A short interruption can disappear in ASR, or two speakers can be merged into one sentence before speaker attribution. See the [fault record](docs/known-issues.md) for reproduced cases and the remaining limits.
- **HarmonyOS** · A phone passed four native suites and three single-speaker subtitle runs. Two of three dialogue runs passed the 5.4 s P90 subtitle limit. One measured 5.619 s. A later segmentation fix awaits a device retest. The phone's ASR decoder differs from the pinned file.
- **Audio** · Automatic Chinese playback was clear in a Bluetooth headset. A report of foreign-sounding Chinese during manual replay remains unresolved. Speaker fallback on disconnect has yet to be ruled out. Use subtitles only when private playback is essential.
- **Android** · An x86_64 emulator passed the native suites. Full inference there did not complete. ARM64 phone validation is pending.
- **Performance** · A development build completed 30 minutes of host PCM replay with audio callbacks for all 342 translated card IDs. A separate 127-second run used the source included in the SDK bundle. Neither measures audible latency or sustained mobile playback. See [validation details](docs/validation.md).

### 中文概览

本版提供中英离线同传、说话人区分、本人声纹过滤和可选译音。自研代码采用 [MIT](LICENSE)。[源码包](README.zh-CN.md#单独获取源码)可独立构建，SDK 和示例包均含第三方二进制，分发范围仍待核对。模型与音频单独准备。源码已在 GitHub 公开，三个打包产物仍为本地候选。

| 已知问题 | 试用建议 |
| --- | --- |
| 重叠讲话和快速接话仍不能可靠分开；插话可能被识别模型省略，或被并入同一句 | 不要依赖当前版本完整保留多人同时讲话；已复现样例和解码边界见[故障记录](docs/known-issues.md) |
| 鸿蒙手机单人字幕 3/3 通过，双人 2/3 通过，一轮 P90 为 5619 毫秒，超过 5400 毫秒目标。手机解码器与清单有差异 | 记录模型哈希和应用版本。断句修正仍需真机复测 |
| 蓝牙自动播报已实听。手动重播中文听似外语的反馈尚未定位，断连后是否外放仍待确认 | 需要确保隐私时请使用仅字幕模式 |
| Android 模拟器通过四组原生测试，完整推理未跑完，缺 ARM64 真机结果 | 优先验证模型加载、音频路由和长时间运行 |
| 主机开发构建连续回放 30 分钟，342 张译文卡均收到音频回调。SDK 包内源码另测 127 秒 | [主机结果](docs/validation.md)无法证明手机首音延迟和持续播放表现 |

### Roadmap / 后续计划

These are proposed priorities. Dates and API stability are open.

| Target | Focus | 重点 |
| --- | --- | --- |
| v0.2.0 | Physical devices and audio correctness | 双端真机验证、中文重播、耳机断连和持续播放 |
| v0.3.0 | Measured mobile performance | 测量并优化首音延迟、内存和耗电 |
| v1.0.0 | Stable integration contract | 稳定 API、兼容性约定和升级指南 |

### Unreleased source changes / 未发布源码变更

- 保留滚动重置后的独立短回答，兜底识别按词对齐已提交内容，减少截掉回答首词或重复问句的情况。
- 文件收尾时保留队列中的完整语音。自动语言模式下逐句核对中英文，避免英文回答沿用中文问句的语言标签而漏翻。
- 流式转录按语音端点收尾，换人判断不再截取音频重新识别。短问句遇到明确停顿时，提问者的声纹取样排除停顿后的回答。
- 新增 `python tools/simulate.py`，使用公开 C 接口进行无声推理与评分。移除旧实验计划、虚拟队列、批量套件和 HTML 工作台，保留设备校准、单独换人探针和远程主机工具。
- 将当前仿真用法独立为[仿真说明](docs/simulation.md)，新增[故障记录](docs/known-issues.md)，删除引用旧工作台和回归套件的实验手册。
- `ab4ca45` · Android 自适应 ARM64 AAR 根据设备指令能力选择 KleidiAI，保留通用回退。
- `befffe1` · 修正已知说话人的短句归属，引入合成回放实验室与跨端回归工具。
- `4e4a91e` 至 `b4cae29` · 更新接入、设备验收和预览包说明。SDK 版本未变。
- 将会话约定并入[架构与接入设计](DESIGN.md)；旧实验操作手册已由[仿真说明](docs/simulation.md)和[故障记录](docs/known-issues.md)取代。

<details>
<summary>Development history / 内部构建记录</summary>

### Local revision 12

- Add a continuous external PCM test with periodic callback and memory counters. Check the final report for interrupted runs, stalls and missing audio by subtitle ID.
- Offer file-based speaker and continuous replay in a separate HarmonyOS validation app with no microphone or network permissions. The default four-suite app remains independent of model files.

### Local revision 11

- Release a repeated long English sentence when subsequent speech has crossed another sentence boundary. Preserve the revisable words for the next update. Device testing is pending.
- Export a separate source ZIP with Git and Python. Verify it against committed blobs, and include the identical archive in the local SDK delivery.

### Local revision 10

- Avoid skipping an encoder block after a reset with substantial retained audio. Replay metrics now include the retained duration in `carryMs`. HarmonyOS device retesting is pending.
- Test the public PCM interface with an enrolled synthetic voice. Compare filter-off and filter-on callbacks against labelled dialogue, including partial delivery and ambiguous boundaries. No physical playback is involved.

### Local revision 9

- Embed platform-specific notices and the MIT license in AAR and HAR files. Check the copies in the consuming APK and HAP during packaging.
- Verify the original HarmonyOS ONNX Runtime ZIPs, headers, attribution, version, revision and library before staging either ABI. Offline builds need the pinned ZIPs in the runtime cache.
- Document the evidence for each mobile runtime and outstanding distribution checks. No changes to the inference code or models.

### Local revision 8

- Preserve a measured pause for one 40 ms frame when confirming punctuation. Filter exact repeated prefixes ending in a colon after a streaming reset. Device retesting is pending.
- Generate independent Android and HarmonyOS consumers from a verified preview. Package both ZIPs and their SHA-256 sidecars with `tools/package_preview.py --archives`.
- Check the complete set of 12 tracked notices and three toolchain notices during packaging. Distribution review remains open.

### Local revision 7

- Remapped local paths in mobile Release builds. The archive now includes unsigned APK and HAP samples. Local Android development builds still produce a debug APK.
- Pinned mobile prebuilt runtime hashes, toolchain notices, sample runtime JARs and the optional KleidiAI source tree.
- Added a recursive package audit for unexpected files, signatures, local paths and checksum mismatches.

### Local revision 6

- Fixed a recursive lock and unreleased renderers during interrupted HarmonyOS playback. Report muted output to the host and bound stalled buffer drains.
- Added a host-side renderer simulation for route loss, stale callbacks, interruptions and recovery.
- Both mobile samples can now choose English or Chinese, enroll an optional in-memory speaker profile from a local PCM file, show the speaker ID, and pause or resume microphone sessions.
- Android checks for cancelled startup after loading models and discards blocks held across a pause.

### Local revision 5

- Keep a confirmed sentence boundary when a phrase ending at a quiet gap is repeated with a revised comma. Adjust partial recognition timing and limit redundant re-encoding of overlapping audio.
- Added per-step replay timings and an opt-in reference-boundary check for correctly recognized words that moved between sentences.
- The local archive can include a separate ARM64 KleidiAI HAR. The packager checks its native libraries against a consuming HAP and excludes that HAP from the archive.

### Local revision 4

- Added an isolated HarmonyOS test project for devices that prohibit shell executables. The four suites use private temporary files and require enabled assertions.
- Corrected reported CPU backends to distinguish generic ARM64 builds from KleidiAI builds. Recorded on-device subtitle, headset and native test results.

### Local revision 3

- Included the shared C++ library required by the HarmonyOS CLI runtime. Check and transfer it before model replay.
- Added an ELF dependency inventory, checks for discrepancies between packaged SDKs and samples, and additional third-party attribution.

### Local revision 2

- Verified the upstream CPU model files, the archive members and the ASR snapshot metadata. Added a cache-based provisioning tool with optional downloads.
- Replayed both directions without external network access on Linux, with checks for file creation and network calls. Added tests for invalid sources and unexpected system calls.

### Initial preview

- Extracted the C++17 inference pipeline with a pinned llama.cpp build and a C session API.
- Added Android JNI and Kotlin bindings, a HarmonyOS N-API and ArkTS package, and sample consumers for both platforms.
- Added a replay CLI, a PCM callback example, model verification, ASR export, fixture generation and regression scoring.
- Added native tests, device runners and independent build checks. See [validation results and outstanding release checks](docs/validation.md).

The public API and package layout may change during the preview. Model weights are provisioned separately.

</details>
