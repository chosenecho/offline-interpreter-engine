# Changelog

## 0.1.0-alpha · Local preview, unreleased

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
