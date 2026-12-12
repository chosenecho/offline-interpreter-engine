#pragma once

#include <atomic>
#include <string>
#include <string_view>
#include <vector>

namespace replay_test {
constexpr int cancelled = 12;

// Mono 16 kHz PCM16. Empty on malformed input or a clip shorter than five seconds.
std::vector<float> load_pcm(const std::string& path);
int run_soak(const char* models, std::vector<float>& fixture, std::string_view duration,
             const char* report, const std::atomic<bool>* cancel = nullptr);
int speaker_pair(const std::string& root, const std::string& prefix, const std::atomic<bool>& cancel);
}  // namespace replay_test
