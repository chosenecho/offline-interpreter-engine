<img src="harmony/sample/AppScope/resources/base/media/icon.svg" width="54" alt="">

# offline-interpreter-engine

[中文](README.zh-CN.md) · [Architecture](DESIGN.md) · [Release notes and roadmap](CHANGELOG.md) · [C API](include/offline_interpreter.h) · [Integration guide](docs/mobile.md) · [Simulation](docs/simulation.md) · [Known issues](docs/known-issues.md) · [Validation](docs/validation.md)

Stream English or Mandarin speech into bilingual subtitles and optional translated audio on HarmonyOS and Android. Recognition, speaker attribution, translation and synthesis run on the device once you supply the model files.

For a complete HarmonyOS consumer, see [Offline Interpreter](https://github.com/chosenecho/offline-interpreter). The app builds its HAR from a pinned engine commit and also supports local SDK development.

**v0.1.0-alpha · source preview.** The SDKs and samples build on both platforms. One HarmonyOS phone has partial coverage. Android hardware, sustained mobile playback and headset disconnection still need testing. Overlapping speech is also not separated reliably. See [known issues](docs/known-issues.md) before trying live audio.

## Choose a starting point

| What you want to try | Start here |
| --- | --- |
| Compile the core without models or a phone | Run the three commands below on Linux or WSL |
| Feed audio from your own recorder | Follow the [C++ example](examples/pcm.cpp) and [session contract](DESIGN.md#会话与回调) |
| Use microphone capture and playback | Build the [Android AAR sample](android/sample) or [HarmonyOS HAR sample](harmony/sample) |
| Translate a recording | [Build the replay client](#build-a-replay-client), then [prepare the models](models/README.md) |

From the engine root, use CMake 3.20+, a C++17 compiler and a native build tool. This checks session logic without downloading weights or compiling the decoder.

~~~sh
cmake -S . -B out/logic -DENABLE_LLAMA_CPP=OFF -DOFFLINE_AI_BUILD_TESTS=ON
cmake --build out/logic --parallel 3
ctest --test-dir out/logic --output-on-failure --timeout 180
~~~

## How audio moves through the engine

The Kotlin and ArkTS SDKs wrap a shared C++17 core. Voice activity detection segments speech, Qwen3-ASR transcribes it and CAM++ associates speakers. The session can suppress an enrolled speaker. Hy-MT3 produces translated text. Optional Matcha and Vocos synthesis returns audio associated with the subtitle ID.

For external audio, the C API accepts 16 kHz mono float samples in the range −1 to 1. The file example converts PCM16 little-endian input for you. For managed audio, the host handles permissions and app lifecycle. The SDK manages capture and playback. The pinned [model set](models/manifest.json) takes about 2.22 GB for subtitles or 2.36 GB with speech synthesis, plus cache space.

## Get the source

The source ZIP contains the complete committed tree, including both mobile integrations, the model manifest, tests and notices. It contains no compiled runtimes, credentials, audio or model weights. Check its SHA-256 against a trusted copy before extracting. The original code is MIT licensed. The [third-party inventory](THIRD_PARTY_NOTICES.md) identifies upstream components.

From a clean Git checkout, run `python3 -B tools/package_source.py --output out/source-release` to export the tree without mobile toolchains. Use `python3 -B tools/package_source.py --verify path/to/source.zip` in a checkout at the release commit to compare the ZIP comment and every file with Git. For a local build, extract the source ZIP and follow the host instructions below.

## Try a packaged SDK

Maintainers can [package the source, SDK and consumer projects](docs/mobile.md#打包本地候选版) with `tools/package_preview.py --archives` after building both platforms. Check the engine ZIP with `python -B tools/audit_preview.py engine.zip` and the separate sample ZIP with `python -B tools/audit_preview.py --samples samples.zip`. Compare their SHA-256 values with a trusted copy before use.

With a trusted local preview ZIP, run `python -B tools/prepare_samples.py path/to/preview.zip out/consumers`. The [consumer projects](docs/mobile.md#从预览包生成独立工程) use the packaged AAR and HAR directly. No native checkout or model files are needed for compilation. See the [model guide](models/README.md) before running inference.

## Build a replay client

Use Linux or WSL, CMake 3.20+, Ninja, Git, Python 3.10+ and a C++17 compiler. Run from the engine root. The build checks the pinned, clean llama.cpp checkout. Place build directories outside it.

~~~sh
pin=$(cat cmake/llama-revision.txt)
git init out/llama
git -C out/llama fetch --depth=1 https://github.com/ggml-org/llama.cpp.git "$pin"
git -C out/llama checkout --detach FETCH_HEAD
cmake -S . -B out/host -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DLLAMA_CPP_DIR="$PWD/out/llama" -DOFFLINE_AI_BUILD_TESTS=ON -DOFFLINE_AI_BUILD_CLI=ON
cmake --build out/host --parallel 4
ctest --test-dir out/host --output-on-failure --timeout 180
python3 -m unittest discover -s tests -p 'test_*.py'
~~~

## Run with weights

Prepare the [model files](models/README.md). Make a compatible CPU runtime available as `libonnxruntime.so` on the library search path. The loader requests C API 16. The Linux test used ONNX Runtime 1.22.1. Supply 16 kHz mono PCM16 little-endian audio. Use a fresh output path.

After exporting Qwen3-ASR into `out/export`, run `python3 tools/prepare_models.py out/models --asr-dir out/export --tts --download` to fetch missing sources and verify the complete set. Omit `--download` for an offline cache. Use a new destination. See [offline validation](docs/validation.md) for the Linux network isolation and cache checks.

On Windows, `python tools/generate_fixtures.py out/fixtures` uses Windows PowerShell, an English SAPI voice and FFmpeg to generate the example inputs and references. The second voice uses a pitch shift. These are repeatability checks, not a representative voiceprint dataset. For your own recording, replace the input path in both commands. Skip the scorer if you have no reference annotations.

~~~sh
export LD_LIBRARY_PATH="$PWD/out/runtime${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
python3 tools/check_models.py out/models --tts
mkdir -p out/reports
out/host/interpreter_probe --models out/models --input out/fixtures/01_single_speaker_talk.pcm \
  --target zh --tts --output out/reports/01_single_speaker_talk.metrics.json
python3 tools/score_replay.py --metrics-dir out/reports --fixtures-dir out/fixtures
out/host/pcm_example out/models out/fixtures/01_single_speaker_talk.pcm zh
~~~

For a [paired speaker filter test](docs/mobile.md#声纹过滤对照测试), enroll the first five seconds of the single-speaker fixture and replay the labelled dialogue with filtering off and on. The scorer checks synthesized PCM callbacks without opening a microphone or speaker.

Use [continuous replay](docs/mobile.md#连续回放) to exercise one session for 30 minutes. The report records progress and memory samples without saving speech or text. The optional [HarmonyOS validation app](docs/mobile.md#鸿蒙应用内静音回放) runs these checks on devices that disallow CLI execution from temporary storage.

The CLI accepts PCM or WAV and paces input in real time. `--expect-silence` requires zero turns. Without `--output`, metrics go to stdout. Reports contain speech content. The CLI does not play audio. For an actual PCM callback see [examples/pcm.cpp](examples/pcm.cpp).

## Mobile integration

- [Build and package the SDKs](docs/mobile.md) with the NDK or DevEco SDK.
- [Android example](android/sample) consumes an AAR. [HarmonyOS example](harmony/sample) consumes a HAR. Each exposes microphone, subtitles-only and external PCM modes.
- [API contract](DESIGN.md#会话与回调) covers lifecycle, callbacks, buffering and failure handling.

The app supplies local files, permission prompts, foreground operation and storage policies. Model loading may create optimized graph caches next to the source files. Never transfer optimized caches between devices. Treat transcripts, logs and voiceprints as private.

See the [contribution guide](CONTRIBUTING.md). The original engine is [MIT licensed](LICENSE). [Third-party components and models](THIRD_PARTY_NOTICES.md) have separate terms.
