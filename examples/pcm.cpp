// Feed mono 16 kHz signed little-endian PCM, consume subtitles and synthesized PCM.
#include "offline_interpreter.h"

#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <memory>
#include <thread>

struct Stats {
    std::atomic<size_t> samples{0};
    std::atomic<bool> valid{true};
};

static void on_event(void*, const char* type, const char* json) {
    std::printf("%s %s\n", type, json);
}

static void on_audio(void* ctx, int64_t id, int hz, const int16_t* pcm, size_t n) {
    auto& stats = *static_cast<Stats*>(ctx);
    if (!pcm || !n || hz != 16000 || id <= 0) stats.valid = false;
    stats.samples += n;
}

int main(int argc, char** argv) {
    if (argc != 4) {
        std::fprintf(stderr, "Usage: pcm_example MODEL_DIR input.pcm zh|en\n");
        return 2;
    }
    std::ifstream input(argv[2], std::ios::binary);
    if (!input) return 3;
    Stats stats;
    std::unique_ptr<oi_session, decltype(&oi_destroy)> session(
        oi_create({&stats, on_event, on_audio}), oi_destroy);
    auto* s = session.get();
    if (!s || oi_load(s, argv[1], 1) != OI_OK || oi_start(s, argv[3], 0) != OI_OK) return 4;

    std::array<int16_t, 320> frame;
    std::array<float, 320> normalized;
    auto deadline = std::chrono::steady_clock::now();
    while (input.read(reinterpret_cast<char*>(frame.data()), sizeof(frame)) || input.gcount()) {
        if (input.gcount() % 2) return 5;
        size_t n = input.gcount() / 2;
        for (size_t i = 0; i < n; ++i) normalized[i] = frame[i] / 32768.0f;
        if (oi_push(s, normalized.data(), n) != OI_OK) return 6;
        deadline += std::chrono::microseconds(n * 1000000 / 16000);
        std::this_thread::sleep_until(deadline);
    }
    if (!input.eof() || oi_finish(s) != OI_OK) return 7;
    std::fprintf(stderr, "Received %zu synthesized samples\n", stats.samples.load());
    return stats.valid && stats.samples ? 0 : 8;
}
