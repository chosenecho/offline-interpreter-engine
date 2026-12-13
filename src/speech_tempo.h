#pragma once

#include <algorithm>
#include <cmath>
#include <vector>

namespace offline_ai {

// Catch-up must never slow down a faster user preset.
inline float playback_rate(float selected, size_t pending, bool cjk) {
    if (pending >= (cjk ? 160u : 380u)) return std::max(selected, std::min(1.16f, selected + 0.10f));
    if (pending >= (cjk ? 85u : 200u)) return std::max(selected, std::min(1.11f, selected + 0.05f));
    return selected;
}

// Keep the previous standard articulation for faster playback. Apply
// only the remaining speedup to the mel frames, before PCM synthesis.
struct SpeechTempo {
    float length_scale;
    float compression;
};

inline SpeechTempo speech_tempo(float speed) {
    const float selected = std::clamp(speed, 0.7f, 1.5f);
    const float articulation = std::min(1.05f, selected);
    return {std::min(1.40f, 1.14f / articulation), selected / articulation};
}

// Stretching short Mandarin phrases in Matcha can repeat part of a syllable.
// Keep longer passages on the original cadence.
struct MatchaParams {
    float noise;
    float length;
};

inline MatchaParams matcha_params(const SpeechTempo& tempo, bool mandarin, size_t tokens) {
    // Includes the terminal punctuation token. Respect slower user presets.
    if (mandarin && tokens >= 2 && tokens <= 12 && tempo.length_scale <= 1.14f)
        return {0.5f, 1.0f};
    return {0.667f, tempo.length_scale};
}

// Matcha output is [1,80,T]. Compress time before vocoding so the pitch
// axis is unchanged. Area averaging includes even one-frame consonants.
inline void compress_mel_time(std::vector<float>& mel, int& frames, float rate) {
    if (rate <= 1.0f || frames < 2) return;
    const int count = std::max(2, static_cast<int>(std::lround(frames / rate)));
    if (count >= frames) return;
    const double step = static_cast<double>(frames) / count;
    for (int band = 0; band < 80; ++band) {
        const float* src = mel.data() + band * frames;
        float* dst = mel.data() + band * count;
        for (int i = 0; i < count; ++i) {
            const double begin = i * step, end = (i + 1) * step;
            double sum = 0;
            for (int j = static_cast<int>(begin); j < end && j < frames; ++j) {
                sum += src[j] * (std::min(end, j + 1.0) - std::max(begin, double(j)));
            }
            dst[i] = static_cast<float>(sum / step);
        }
    }
    frames = count;
    mel.resize(80u * count);
}

}  // namespace offline_ai
