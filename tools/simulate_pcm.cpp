// Feed the public SDK directly. No platform audio devices or replay harness.
#include "offline_interpreter.h"
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <mutex>
#include <thread>

using Clock = std::chrono::steady_clock;
struct Stream {
    std::mutex lock;
    Clock::time_point zero = Clock::now();
    static void event(void* ctx, const char* type, const char* payload) {
        auto& s = *static_cast<Stream*>(ctx);
        std::lock_guard<std::mutex> guard(s.lock);
        auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now()-s.zero);
        std::printf("%lld\t%s\t%s\n", static_cast<long long>(ms.count()), type, payload);
    }
};

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    Stream events;
    std::unique_ptr<oi_session, decltype(&oi_destroy)> session(
        oi_create({&events, Stream::event, nullptr}), oi_destroy);
    auto* s = session.get();
    if (!s || oi_load(s, argv[1], 0) != OI_OK) return 3;
    if (oi_start(s, argv[2], 0) != OI_OK) return 4;
    auto start = Clock::now();
    {
        std::lock_guard<std::mutex> guard(events.lock);
        events.zero = start;
    }
    std::array<int16_t, 320> pcm{};
    std::array<float, 320> frame{};
    int64_t sent = 0;
    while (auto n = std::fread(pcm.data(), sizeof(int16_t), pcm.size(), stdin)) {
        for (size_t i = 0; i < n; ++i) frame[i] = pcm[i] / 32768.f;
        sent += n;
        std::this_thread::sleep_until(start + std::chrono::microseconds(sent * 1000 / 16));
        if (oi_push(s, frame.data(), n) != OI_OK) return 5;
    }
    if (!sent || std::ferror(stdin)) return 6;
    return oi_finish(s) == OI_OK ? 0 : 7;
}
