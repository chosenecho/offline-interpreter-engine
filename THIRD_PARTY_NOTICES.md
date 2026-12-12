# Third-party inventory

The [MIT license](LICENSE) covers the original engine code. Keep upstream notices with their corresponding materials. This inventory describes the local development builds. Redistribution review of transitive dependencies, toolchain runtimes and model sources remains open.

| Component | Source and use | Notices |
| --- | --- | --- |
| llama.cpp and GGML | [Pinned checkout](cmake/llama-revision.txt) from [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp), linked for decoding and translation | [MIT](third_party/notices/llama.cpp.txt), [JSON header](third_party/notices/jsonhpp.txt), [ggllm BPE adaptation](third_party/notices/ggllm.txt), [YaRN](third_party/notices/yarn.txt) |
| ONNX Runtime | C API header in third_party, dynamic loading via API 16 | [Microsoft license](third_party/notices/onnxruntime.txt) |
| ONNX Runtime Android | com.microsoft.onnxruntime:onnxruntime-android:1.22.0, CPU shared object extracted after verifying the [AAR hash](android/sdk/build.gradle) | [v1.22.0 third-party notices](third_party/notices/ort-android-1.22.0.txt) |
| ONNX Runtime HarmonyOS | [csukuangfj/onnxruntime-libs v1.16.3](https://github.com/csukuangfj/onnxruntime-libs/releases/tag/v1.16.3), checked per ABI in [the build script](harmony/build_native.ps1) | [Archive notices](third_party/notices/ort-ohos-1.16.3.txt) |
| C++ runtime | HarmonyOS SDK libc++_shared.so, Android NDK static libc++. Keep SDK native/NOTICE.txt and NDK NOTICE and NOTICE.toolchain with local binaries | Check against the actual toolchain used for each build |
| Android sample runtime | [Kotlin stdlib 2.2.10](https://repo.maven.apache.org/maven2/org/jetbrains/kotlin/kotlin-stdlib/2.2.10/kotlin-stdlib-2.2.10.pom) and [JetBrains annotations 13.0](https://repo.maven.apache.org/maven2/org/jetbrains/annotations/13.0/annotations-13.0.pom) resolved by Gradle for the release sample. The AAR consumer provides Kotlin | [Apache-2.0](third_party/notices/kotlin-2.2.10-LICENSE.txt), [Kotlin distribution notice](third_party/notices/kotlin-2.2.10-NOTICE.txt), [annotation source credits](third_party/notices/annotations-13.0.txt) |
| Arm KleidiAI v1.32.0 | Optional optimized HarmonyOS build only. Copyright 2024–2026 Arm Limited and/or its affiliates, copyright 2026 Fujitsu Limited, copyright 2026 Meta Platforms, Inc. and affiliates. See per-file SPDX headers in the kai directory | [Apache-2.0](third_party/notices/kleidiai-Apache-2.0.txt), [upstream BSD template](third_party/notices/kleidiai-BSD-3-Clause.txt) |

The binary preview carries the NDK and DevEco native notices in third_party/notices and a native-dependencies.json inventory. It records SHA-256 and ELF DT_NEEDED entries for SDK libraries, command-line tools and the separate HarmonyOS validation library. The packaging check compares native libraries byte-for-byte with the sample applications. Runtime loading via dlopen and static dependencies require separate source review. ONNX Runtime is loaded dynamically by name. On HarmonyOS its shared C++ runtime must accompany it.

The portable packages use the CPU configuration. The Linux CPU test runtime (1.22.1), build tools, Python export dependencies, model weights, tokenizers, dictionaries, and input audio are provisioned separately. See [model provenance](models/README.md) and the [file manifest](models/manifest.json). Do not infer permission to redistribute any model or generated voice from the engine license. The fixture generator depends on locally installed voices and FFmpeg. No audio samples are included.

## Source archive

The only vendored file under `third_party/` other than notices and the dependency lock is [onnxruntime_c_api.h](third_party/onnxruntime_c_api.h). Its Git blob contents match the [Microsoft v1.16.3 header](https://raw.githubusercontent.com/microsoft/onnxruntime/v1.16.3/include/onnxruntime/core/session/onnxruntime_c_api.h) byte for byte. SHA-256 is `3dec2d05c0fdddc02b131d207c30e8dc0dd9aa8a640f30249d32a52898c687c5`. The [local license](third_party/notices/onnxruntime.txt) matches the [v1.16.3](https://raw.githubusercontent.com/microsoft/onnxruntime/v1.16.3/LICENSE) and [v1.22.0](https://raw.githubusercontent.com/microsoft/onnxruntime/v1.22.0/LICENSE) license files. Compare Git content before checkout newline conversion.

The source ZIP omits compiled libraries, model weights, audio and toolchains. Building the SDKs adds dependencies described below. The sample ZIP contains copies of those SDKs and needs the same binary review.

## Binary build evidence

The [mobile runtime lock](third_party/mobile-runtime-lock.json) identifies the reviewed inputs for this local candidate. The packager compares the native runtime hashes, compiler notices, SDK metadata and llama.cpp revision. The Android build checks the ONNX Runtime AAR and verifies both release classpath JARs. For KleidiAI, the 616 files under kai/ were compared byte for byte against the recorded release archive. Their SPDX headers identify Apache-2.0. CMake checks the SHA-256 of sorted SHA256SUMS lines relative to kai/ when configuring the optimized backend. The upstream BSD template is retained for reference.

The packaging tool compares the complete set of 12 tracked notices and three toolchain notices against the SHA-256 values in [the runtime lock](third_party/mobile-runtime-lock.json). Hashes for tracked notices refer to Git archive bytes before any working-tree line ending conversion.

These checks identify specific files. They cannot establish the full set of code linked into a third-party prebuilt library. Retain this inventory, all notice files and the runtime lock with the preview. Treat the samples as unsigned build outputs and sign them locally for testing. Before publication, review the redistribution scope of both toolchains and the prebuilt libraries. Keep models and fixtures separate.

## Mobile notice delivery and provenance

The mobile build embeds the project license, attribution and relevant upstream texts in each SDK. Android AAR and APK files carry `assets/offline_interpreter_notices.txt`. HarmonyOS HAR files carry `package/src/main/resources/rawfile/offline_interpreter_notices.txt`, which becomes `resources/rawfile/offline_interpreter_notices.txt` in the HAP. Preserve the asset when repackaging. The Android text also covers dependencies provided by the sample. The HarmonyOS text identifies optional KleidiAI components. Toolchain notices cover components beyond those linked into a particular app.

| Input | Check against this candidate | Remaining scope |
| --- | --- | --- |
| ONNX Runtime Android 1.22.0 | Downloaded the tagged [MIT license](https://raw.githubusercontent.com/microsoft/onnxruntime/v1.22.0/LICENSE) and [third-party notices](https://raw.githubusercontent.com/microsoft/onnxruntime/v1.22.0/ThirdPartyNotices.txt). Both match the tracked files. Checked the [Maven AAR](https://repo.maven.apache.org/maven2/com/microsoft/onnxruntime/onnxruntime-android/1.22.0/onnxruntime-android-1.22.0.aar) and its ARM64 runtime against the lock. | The source tag supplies the attribution texts. The AAR itself lacks a matching notice file. Verify coverage of the exact native build and any additional provider before redistribution. |
| ONNX Runtime HarmonyOS 1.16.3 | Both upstream [ARM64](https://github.com/csukuangfj/onnxruntime-libs/releases/download/v1.16.3/onnxruntime-ohos-arm64-v8a-1.16.3.zip) and [x86_64](https://github.com/csukuangfj/onnxruntime-libs/releases/download/v1.16.3/onnxruntime-ohos-x86_64-1.16.3.zip) ZIPs identify commit `2ac381c55397dffff327cc6efecf6f95a70f90a1`. Verified each ZIP, native library, C API header, version, license and notice. | This is a third-party build. The commit identifier comes from the ZIP. No independent reproduction of the build or its complete link inputs has been established. |
| Android NDK 30.0.16248370 | Retained NOTICE and NOTICE.toolchain. Sections 3.4 and 3.5 of the [NDK download terms](https://developer.android.com/ndk/downloads) distinguish SDK restrictions from components governed by open source licenses. | Review the linked static components under their respective terms. The SDK installer and tools are excluded. |
| OpenHarmony native 26.0.1.130 | The supplied native NOTICE covers the Windows LLVM library directory and includes libc++ texts. The [Huawei developer agreement](https://developer.huawei.com/consumer/cn/doc/app/hdc-agreement-service-0000002765328539/) addresses Huawei content and open source components separately in sections 4.3–4.5. | Confirm the terms of the installed SDK for redistribution of the exact standalone shared object in a developer SDK. The [LLVM policy](https://llvm.org/docs/DeveloperPolicy.html) describes an exception for embedded compiler output. This review does not apply that exception to a separately copied library. |

These records describe evidence for local builds. They do not grant permission to redistribute third-party binaries. Keep the public binary release pending the remaining checks.

## Separate model sources

These records describe the upstream labels checked for this build. They do not extend the repository license to downloaded files.

| Model | Source evidence and limits |
| --- | --- |
| Qwen3-ASR | [Qwen model card](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) lists Apache-2.0. See the pinned original snapshot in the manifest. The two runtime files are local conversions. |
| Hy-MT3 | [Tencent model card](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) lists Apache-2.0. The manifest SHA-256 matches the Q4_K_M file in [revision 0296962](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/tree/02969629feae5b30a9c084179517a5de188f8862). |
| Silero VAD | [Upstream project license](https://github.com/snakers4/silero-vad/blob/master/LICENSE) is MIT. The [ONNX mirror](https://www.modelscope.cn/models/manyeyes/silero-vad-v5-onnx) lists Apache-2.0. Retain both provenance records and verify conversion terms before any redistribution. |
| CAM++ | The model metadata points to [3D-Speaker on ModelScope](https://www.modelscope.cn/models/iic/speech_campplus_sv_zh_en_16k-common_advanced), labeled Apache-2.0. The exact mirror has no clear license field. The [sherpa-onnx release](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) contains a different export. Keep the pinned hash. |
| Matcha and Vocos | [Matcha conversion](https://huggingface.co/csukuangfj/matcha-icefall-zh-en) and [sherpa-onnx archives](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models). The [Vocos mirror](https://www.modelscope.cn/models/dengcunqin/matcha_tts_zh_en_20251010) lists Apache-2.0. Confirm voice data, model and dictionary terms separately. |
| English lexicon | Only lexicon-us-en.txt is used from the [Kokoro conversion](https://huggingface.co/csukuangfj/kokoro-int8-multi-lang-v1_1). The repository includes an Apache-2.0 license file. Independent dictionary attribution remains unconfirmed. |
