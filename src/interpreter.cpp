#include "offline_interpreter.h"
#include "offline_ai/model_paths.h"
#include "offline_ai/llama_shared.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>

namespace {
class Output final : public offline_ai::AudioOutputAdapter {
public:
    explicit Output(oi_callbacks callbacks) : cb_(callbacks) {}

    int64_t start_stream(int hz, float, bool) override {
        rate_ = hz;
        return ++token_;
    }
    void push_pcm_int16(int64_t token, const int16_t* pcm, size_t n) override {
        push_subtitle_pcm(token, -1, pcm, n);
    }
    void push_subtitle_pcm(int64_t token, int64_t id, const int16_t* pcm, size_t n) override {
        if (token_ == token && cb_.audio) cb_.audio(cb_.context, id, rate_, pcm, n);
    }
    bool end_and_wait_drain(int64_t token) override { return token == token_; }
    void abort_all() override { ++token_; }

private:
    oi_callbacks cb_;
    std::atomic<int64_t> token_{0};
    int rate_ = 0;
};

bool valid(const float* pcm, size_t n) {
    return pcm && n && std::all_of(pcm, pcm + n, [](float v) {
        return std::isfinite(v) && v >= -1 && v <= 1;
    });
}

template<class F>
oi_result call(oi_session* session, F action) noexcept {
    if (!session) return OI_INVALID_ARGUMENT;
    try { return action(); }
    catch (...) { return OI_INTERNAL_ERROR; }
}
}  // namespace

struct oi_session {
    explicit oi_session(oi_callbacks cb)
        : audio_enabled(cb.audio != nullptr), core(nullptr, std::make_shared<Output>(cb)) {
        if (cb.event) core.set_event_callback([cb](const offline_ai::SessionEvent& e) {
            cb.event(cb.context, e.type.c_str(), e.payload_json.c_str());
        });
    }

    const bool audio_enabled;
    bool loaded = false, tts = false;
    std::array<float, 640> frame{};
    size_t pending = 0;
    offline_ai::CoreSession core;
};

oi_session* oi_create(oi_callbacks callbacks) {
    try { return new oi_session(callbacks); }
    catch (...) { return nullptr; }
}

oi_result oi_load(oi_session* s, const char* dir, int tts) {
    return call(s, [&] {
        if (!dir || !*dir || (tts && !s->audio_enabled)) return OI_INVALID_ARGUMENT;
        if (s->core.is_running()) return OI_INVALID_STATE;
        s->loaded = false;
        auto st = s->core.init_core_models(offline_ai::core_models_at(dir));
        if (!st.vad_ready || !st.asr_ready || !st.translator_ready || !st.speaker_ready) return OI_MODEL_ERROR;
        if (tts) {
            auto cfg = offline_ai::tts_models_at(dir);
            if (!offline_ai::file_exists(cfg.kokoro_lexicon_zh_path) ||
                !offline_ai::file_exists(cfg.kokoro_lexicon_en_path) ||
                !s->core.init_tts_model(cfg).tts_ready) return OI_MODEL_ERROR;
        }
        s->tts = tts != 0;
        s->loaded = true;
        return OI_OK;
    });
}

oi_result oi_enroll(oi_session* s, const float* pcm, size_t samples) {
    return call(s, [&] {
        if (!s->loaded || s->core.is_running()) return OI_INVALID_STATE;
        if (samples < 16000 || samples > 16000 * 30 || !valid(pcm, samples)) return OI_INVALID_ARGUMENT;
        return s->core.enroll_voiceprint_pcm(pcm, samples).ok ? OI_OK : OI_ENROLLMENT_ERROR;
    });
}

oi_result oi_start(oi_session* s, const char* lang, int filter_self) {
    return call(s, [&] {
        if (!s->loaded || s->core.is_running()) return OI_INVALID_STATE;
        if (!lang || (std::strcmp(lang, "zh") && std::strcmp(lang, "en"))) return OI_INVALID_ARGUMENT;
        offline_ai::SessionConfig cfg;
        cfg.target_lang_code = lang;
        cfg.voiceprint_enabled = filter_self != 0;
        cfg.muted = !s->tts;
        s->core.load_session_records({}, {});
        s->core.update_config(cfg);
        return s->core.start_mic("external") ? OI_OK : OI_INTERNAL_ERROR;
    });
}

oi_result oi_pause(oi_session* s, int paused) {
    return call(s, [&] {
        if (!s->core.is_running()) return OI_INVALID_STATE;
        if (s->core.is_paused() == (paused != 0)) return OI_OK;
        if (!s->core.set_paused(paused != 0)) return OI_INTERNAL_ERROR;
        s->pending = 0;
        return OI_OK;
    });
}

oi_result oi_push(oi_session* s, const float* pcm, size_t samples) {
    return call(s, [&] {
        if (!s->core.is_running() || s->core.is_paused()) return OI_INVALID_STATE;
        if (samples > 16000 || !valid(pcm, samples)) return OI_INVALID_ARGUMENT;
        while (samples) {
            const size_t n = std::min(samples, s->frame.size() - s->pending);
            std::copy_n(pcm, n, s->frame.data() + s->pending);
            s->pending += n;
            pcm += n;
            samples -= n;
            if (s->pending == s->frame.size()) {
                s->core.push_audio(s->frame.data(), s->frame.size());
                s->pending = 0;
            }
        }
        return OI_OK;
    });
}

oi_result oi_finish(oi_session* s) {
    return call(s, [&] {
        if (!s->core.is_running() || s->core.is_paused()) return OI_INVALID_STATE;
        // Mirror the 2.4 s VAD tail used in file replay, including a partial last frame.
        std::fill(s->frame.begin() + s->pending, s->frame.end(), 0.0f);
        if (s->pending) s->core.push_audio(s->frame.data(), s->frame.size());
        s->frame.fill(0.0f);
        for (int i = 0; i < 60; ++i) s->core.push_audio(s->frame.data(), s->frame.size());
        s->core.wait_for_all_tasks_idle();
        s->core.flush_held_now();
        s->core.wait_for_all_tasks_idle();
        return oi_stop(s);
    });
}

oi_result oi_stop(oi_session* s) {
    return call(s, [&] {
        s->pending = 0;
        s->frame.fill(0.0f);
        if (s->core.is_running()) s->core.stop();
        s->core.wait_for_all_tasks_idle();
        return OI_OK;
    });
}

void oi_destroy(oi_session* session) { delete session; }
