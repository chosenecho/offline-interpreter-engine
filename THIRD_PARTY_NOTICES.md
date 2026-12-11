# Third-party inventory

The [MIT license](LICENSE) covers the original engine code. Keep upstream notices with their corresponding materials. This inventory describes the local development builds. Redistribution review of transitive dependencies, toolchain runtimes and model sources remains open.

| Component | Source and use | Notices |
| --- | --- | --- |
| llama.cpp and GGML | [Pinned checkout](cmake/llama-revision.txt) from [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp), linked for decoding and translation | [MIT](third_party/notices/llama.cpp.txt), [JSON header](third_party/notices/jsonhpp.txt) |
| ONNX Runtime | C API header in third_party, dynamic loading via API 16 | [Microsoft license](third_party/notices/onnxruntime.txt) |
| ONNX Runtime Android | com.microsoft.onnxruntime:onnxruntime-android:1.22.0, CPU shared object extracted after verifying the [AAR hash](android/sdk/build.gradle) | [v1.22.0 third-party notices](third_party/notices/ort-android-1.22.0.txt) |
| ONNX Runtime HarmonyOS | [csukuangfj/onnxruntime-libs v1.16.3](https://github.com/csukuangfj/onnxruntime-libs/releases/tag/v1.16.3), checked per ABI in [the build script](harmony/build_native.ps1) | [Archive notices](third_party/notices/ort-ohos-1.16.3.txt) |
| C++ runtime | HarmonyOS SDK libc++_shared.so, Android NDK static libc++. Keep SDK native/NOTICE.txt and NDK NOTICE and NOTICE.toolchain with local binaries | Check against the actual toolchain used for each build |
| Arm KleidiAI v1.32.0 | Optional optimized HarmonyOS build only. Copyright 2024–2026 Arm Limited and/or its affiliates. See upstream per-file SPDX headers | [Apache-2.0](third_party/notices/kleidiai-Apache-2.0.txt), [upstream BSD template](third_party/notices/kleidiai-BSD-3-Clause.txt) |

The portable packages use the CPU configuration. The Linux CPU test runtime (1.22.1), build tools, Python export dependencies, model weights, tokenizers, dictionaries, and input audio are provisioned separately. See [model provenance](models/README.md) and the [file manifest](models/manifest.json). Do not infer permission to redistribute any model or generated voice from the engine license. The fixture generator depends on locally installed voices and FFmpeg. No audio samples are included.
