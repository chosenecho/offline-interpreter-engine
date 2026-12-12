// Single-session real-time test. No physical audio devices or stored transcript.
#include "offline_interpreter.h"
#include "offline_ai/platform_hooks.h"
#include "replay_driver.h"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <memory>
#include <mutex>
#include <set>
#include <string_view>
#include <thread>
#include <vector>

namespace {
using Clock = std::chrono::steady_clock;
using Ms = std::chrono::milliseconds;
constexpr size_t rate = 16000;

struct Monitor {
    std::mutex lock;
    std::set<int64_t> translated, voiced;
    size_t frames = 0, translation_updates = 0, signal_packets = 0;
    bool invalid = false;
    Clock::time_point start;
    int64_t last_translation = 0, last_signal = 0;
    int64_t translation_gap = 0, signal_gap = 0;

    int64_t elapsed() const {
        return std::chrono::duration_cast<Ms>(Clock::now() - start).count();
    }

    void progress(int64_t& last, int64_t& gap) {
        const auto now = elapsed();
        gap = std::max(gap, now - last);
        last = now;
    }

    bool sample(std::ofstream& out, const char* phase, size_t sent, int64_t lag) {
        auto perf = offline_ai::read_process_perf_snapshot();
        std::lock_guard<std::mutex> guard(lock);
        const auto now = elapsed();
        size_t missing = 0;
        for (auto id : translated) missing += !voiced.count(id);
        out << "{\"phase\":\"" << phase << "\",\"elapsedMs\":" << now
            << ",\"inputFrames\":" << sent << ",\"audioFrames\":" << frames
            << ",\"translationUpdates\":" << translation_updates << ",\"signalPackets\":" << signal_packets
            << ",\"translated\":" << translated.size() << ",\"voiced\":" << voiced.size()
            << ",\"missing\":" << missing << ",\"unmatched\":" << voiced.size() + missing - translated.size()
            << ",\"translationGapMs\":" << std::max(translation_gap, now - last_translation)
            << ",\"signalGapMs\":" << std::max(signal_gap, now - last_signal)
            << ",\"maxFeedLagMs\":" << lag << ",\"rssKiB\":" << perf.rss_kb
            << ",\"cpuMs\":" << perf.proc_cpu_ms << "}" << std::endl;
        return out.good() && !invalid;
    }
};

void event(void* ctx, const char* type, const char* json) {
    if (std::string_view(type) != "subtitleUpsert") return;
    constexpr std::string_view prefix = "{\"persist\":true,\"card\":{\"id\":";
    constexpr std::string_view key = "\"translatedText\":\"";
    const std::string_view body(json);
    if (body.substr(0, prefix.size()) != prefix) return;
    const auto pos = body.find(key);
    if (pos == body.npos || pos + key.size() >= body.size() || body[pos + key.size()] == '"') return;
    int64_t id = 0;
    const auto parsed = std::from_chars(json + prefix.size(), json + body.size(), id);
    auto& c = *static_cast<Monitor*>(ctx);
    std::lock_guard<std::mutex> guard(c.lock);
    if (parsed.ec != std::errc{} || id <= 0) c.invalid = true;
    else {
        // A single speaker can append many sentences to one subtitle card.
        c.translated.insert(id);
        ++c.translation_updates;
        c.progress(c.last_translation, c.translation_gap);
    }
}

void audio(void* ctx, int64_t id, int hz, const int16_t* pcm, size_t n) {
    auto& c = *static_cast<Monitor*>(ctx);
    std::lock_guard<std::mutex> guard(c.lock);
    if (id <= 0 || hz != rate || !pcm || !n) {
        c.invalid = true;
        return;
    }
    c.frames += n;
    if (std::any_of(pcm, pcm + n, [](int x) { return x > 327 || x < -327; })) {
        ++c.signal_packets;
        c.voiced.insert(id);
        c.progress(c.last_signal, c.signal_gap);
    }
}
}  // namespace

int replay_test::run_soak(const char* models, std::vector<float>& fixture, std::string_view duration,
                          const char* report, const std::atomic<bool>* cancel) {
    if (fixture.size() < 5 * rate) return 3;
    int seconds = 0;
    auto parsed = std::from_chars(duration.data(), duration.data() + duration.size(), seconds);
    if (parsed.ec != std::errc{} || parsed.ptr != duration.data() + duration.size() ||
        seconds < 1 || seconds > 86400) return 2;
    // Use complete fixture repetitions with a VAD break. Never stop between laps.
    fixture.resize(fixture.size() + rate * 3 / 2, 0.0f);
    Monitor c;
    std::unique_ptr<oi_session, decltype(&oi_destroy)> session(
        oi_create({&c, event, audio}), oi_destroy);
    auto* s = session.get();
    if (cancel && cancel->load()) return cancelled;
    if (!s || oi_load(s, models, 1) != OI_OK) return 4;
    if (cancel && cancel->load()) return cancelled;
    std::ofstream out(report);
    if (!out) return 5;
    {
        std::lock_guard<std::mutex> guard(c.lock);
        c.start = Clock::now();
    }
    if (oi_start(s, "zh", 0) != OI_OK || !c.sample(out, "start", 0, 0)) return 6;
    const size_t requested = static_cast<size_t>(seconds) * rate;
    size_t sent = 0, next = 10 * rate;
    int64_t lag = 0;
    do {
        for (size_t offset = 0; offset < fixture.size(); offset += 320) {
            if (cancel && cancel->load()) {
                oi_stop(s);
                c.sample(out, "cancelled", sent, lag);
                return cancelled;
            }
            const auto n = std::min<size_t>(320, fixture.size() - offset);
            if (oi_push(s, fixture.data() + offset, n) != OI_OK) return 7;
            lag = std::max<int64_t>(lag, c.elapsed() - static_cast<int64_t>(sent * 1000 / rate));
            sent += n;
            std::this_thread::sleep_until(c.start + std::chrono::microseconds(sent * 1000000 / rate));
            if (sent >= next) {
                if (!c.sample(out, "feed", sent, lag)) return 8;
                next += 10 * rate;
            }
        }
    } while (sent < requested);
    if (!c.sample(out, "drain", sent, lag) || oi_finish(s) != OI_OK) return 9;
    session.reset();
    if (cancel && cancel->load()) return cancelled;
    if (!c.sample(out, "done", sent, lag)) return 10;
    return !c.translated.empty() && c.translated == c.voiced ? 0 : 11;
}
