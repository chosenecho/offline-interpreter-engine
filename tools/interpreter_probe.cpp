#include <cstdio>
#include <fstream>
#include <iostream>
#include <string>

#include "offline_ai/model_paths.h"

namespace {
int usage(int code) {
    std::cerr << "interpreter_probe --models DIR --input FILE.pcm|FILE.wav "
                 "[--target zh|en] [--preset FAST|BALANCED|LONG] [--fast] [--tts] [--expect-silence] [--output FILE.json]\n";
    return code;
}

bool readable(const std::string& path) {
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    if (f && f.tellg() > 0) return true;
    std::cerr << "Missing, empty or unreadable file: " << path << '\n';
    return false;
}
}  // namespace

int main(int argc, char** argv) {
    std::string root, input, output, target = "zh", preset = "BALANCED";
    bool realtime = true, tts = false, silence = false;
    for (int i = 1; i < argc; ++i) {
        const std::string key(argv[i]);
        if (key == "--help") return usage(0);
        if (key == "--tts") tts = true;
        else if (key == "--fast") realtime = false;
        else if (key == "--expect-silence") silence = true;
        else if (i + 1 == argc || std::string(argv[i+1]).rfind("--", 0) == 0) return usage(2);
        else if (key == "--models") root = argv[++i];
        else if (key == "--preset") preset = argv[++i];
        else if (key == "--target") target = argv[++i];
        else if (key == "--input") input = argv[++i];
        else if (key == "--output") output = argv[++i];
        else return usage(2);
    }
    if (preset != "FAST" && preset != "BALANCED" && preset != "LONG") return usage(2);
    if (root.empty() || input.empty() || (target != "zh" && target != "en")) return usage(2);
    if (!readable(input)) return 4;
    const auto core = offline_ai::core_models_at(root);
    const auto speech = offline_ai::tts_models_at(root);
    for (const auto* path : {&core.vad_onnx_path, &core.asr_encoder_onnx_path, &core.asr_llm_gguf_path,
                             &core.campp_onnx_path, &core.translator_gguf_path})
        if (!readable(*path)) return 3;
    if (tts) {
        for (const auto* path : {&speech.kokoro_onnx_path, &speech.kokoro_voices_path, &speech.kokoro_tokens_path,
                                 &speech.kokoro_lexicon_zh_path, &speech.kokoro_lexicon_en_path})
            if (!readable(*path)) return 3;
    }
    offline_ai::CoreSession session;
    offline_ai::SessionConfig config;
    config.vad_preset_id = preset;
    config.target_lang_code = target;
    session.update_config(config);
    const auto status = session.init_core_models(core);
    std::cerr << session.serialize_engine_status_json(status) << '\n';
    if (!status.vad_ready || !status.asr_ready || !status.speaker_ready || !status.translator_ready) return 3;
    if (tts && !session.init_tts_model(speech).tts_ready) return 3;

    const auto name = input.substr(input.find_last_of("/\\") + 1);
    const auto replay = session.run_replay_file(input, name, target, realtime, tts);
    if (!replay.ok) {
        std::cerr << replay.error_message << '\n';
        return 4;
    }
    if (output.empty()) {
        std::cout << replay.metrics_json << std::endl;
        if (!std::cout) return 6;
    } else {
        // Refuse to overwrite an input, an existing report or a symlink.
        FILE* f = std::fopen(output.c_str(), "wbx");
        if (!f) { std::perror(output.c_str()); return 6; }
        const auto n = std::fwrite(replay.metrics_json.data(), 1, replay.metrics_json.size(), f);
        if (std::fclose(f) || n != replay.metrics_json.size()) return 6;
    }
    if (silence) return replay.turn_count == 0 ? 0 : 5;
    if (!replay.turn_count || !replay.translated_count || replay.prompt_leak_count) return 5;
    if (tts && !replay.tts_clause_count) return 7;
    return 0;
}
