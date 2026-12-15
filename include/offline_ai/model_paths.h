#pragma once

#include <fstream>
#include "offline_ai/core_session.h"

namespace offline_ai {

// File names shared by CLI and SDK consumers. The model directory stays outside the SDK.
inline CoreModelConfig core_models_at(const std::string& root) {
    CoreModelConfig c;
    c.vad_onnx_path = root + "/silero-vad-v5/silero_vad.onnx";
    c.asr_encoder_onnx_path = root + "/qwen3-asr-0.6b/qwen3_asr_encoder.int8.onnx";
    const auto q4_path = root + "/qwen3-asr-0.6b/qwen3-asr-0.6b-q4_k_m.gguf";
    std::ifstream q4(q4_path, std::ios::binary | std::ios::ate);
    c.asr_llm_gguf_path = q4 && q4.tellg() == 396701184 ? q4_path
        : root + "/qwen3-asr-0.6b/qwen3-asr-0.6b-q8_0.gguf";
    c.campp_onnx_path = root + "/campp/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx";
    c.translator_gguf_path = root + "/hy-mt3-1.8b/Hy-MT3-1.8B-Q4_K_M.gguf";
    return c;
}

inline TtsModelConfig tts_models_at(const std::string& root) {
    const auto base = root + "/matcha-zh-en/";
    TtsModelConfig c;
    c.kokoro_onnx_path = base + "model-steps-3.onnx";
    c.kokoro_voices_path = base + "vocos-16khz-univ.onnx";
    c.kokoro_tokens_path = base + "tokens.txt";
    c.kokoro_lexicon_zh_path = base + "lexicon.txt";
    c.kokoro_lexicon_en_path = base + "lexicon-us-en.txt";
    return c;
}

}  // namespace offline_ai
