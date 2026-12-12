// Optional real-model test. Use an English PCM16 fixture. Keep all synthesized speech in memory.
#include "offline_interpreter.h"

#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace {
using Clock = std::chrono::steady_clock;
struct Delivery {
    size_t frames = 0;
    int64_t first_ms = -1;
    int64_t signal_ms = -1;
};

struct Capture {
    std::mutex mutex;
    std::vector<float> audio;
    bool translated = false;
    bool accepting = true;
    bool measure = false;
    Clock::time_point start;
    std::string cards = "[]";
    std::map<int64_t, Delivery> deliveries;
};

void event(void* ctx, const char* type, const char* json) {
    auto& c = *static_cast<Capture*>(ctx);
    std::lock_guard<std::mutex> lock(c.mutex);
    assert(c.accepting);
    if (c.measure) {
        if (std::string(type) == "subtitles") c.cards = json;
        return;
    }
    if (std::string(type) != "subtitleUpsert") return;
    const std::string body(json), key = "\"translatedText\":\"";
    auto pos = body.find(key);
    if (pos != std::string::npos && body.at(pos + key.size()) != '"') c.translated = true;
}

void audio(void* ctx, int64_t id, int hz, const int16_t* pcm, size_t n) {
    auto now = Clock::now();
    auto& c = *static_cast<Capture*>(ctx);
    std::lock_guard<std::mutex> lock(c.mutex);
    assert(c.accepting && hz == 16000 && id > 0 && pcm && n);
    if (c.measure) {
        auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(now - c.start).count();
        auto& d = c.deliveries[id];
        if (!d.frames) d.first_ms = ms;
        d.frames += n;
        if (d.signal_ms < 0 && std::any_of(pcm, pcm + n, [](int x){ return x > 327 || x < -327; }))
            d.signal_ms = ms;
        return;
    }
    for (size_t i = 0; i < n; ++i) c.audio.push_back(pcm[i] / 32768.0f);
}

void feed(oi_session* s, const std::vector<float>& data, Clock::time_point deadline = Clock::now()) {
    for (size_t offset = 0; offset < data.size(); offset += 320) {
        auto n = std::min<size_t>(320, data.size() - offset);
        assert(oi_push(s, data.data() + offset, n) == OI_OK);
        deadline += std::chrono::microseconds(n * 1000000 / 16000);
        std::this_thread::sleep_until(deadline);
    }
}

int speaker_run(oi_session* s, Capture& capture, const std::vector<float>& dialog,
                const char* enrollment, bool enabled, const char* output) {
    std::ifstream f(enrollment, std::ios::binary);
    std::vector<int16_t> pcm(80000);
    if (!f.read(reinterpret_cast<char*>(pcm.data()), pcm.size() * sizeof(int16_t))) return 3;
    std::vector<float> voice;
    for (auto x : pcm) voice.push_back(x / 32768.0f);
    assert(oi_enroll(s, voice.data(), voice.size()) == OI_OK);
    {
        std::lock_guard<std::mutex> lock(capture.mutex);
        capture.measure = true;
    }
    assert(oi_start(s, "zh", enabled) == OI_OK);
    auto start = Clock::now();
    {
        std::lock_guard<std::mutex> lock(capture.mutex);
        capture.start = start;
    }
    feed(s, dialog, start);
    assert(oi_finish(s) == OI_OK);
    std::lock_guard<std::mutex> lock(capture.mutex);
    capture.accepting = false;
    std::ofstream out(output);
    out << "{\"filter\":" << (enabled ? "true" : "false") << ",\"inputFrames\":" << dialog.size()
        << ",\"cards\":" << capture.cards << ",\"audio\":[";
    bool comma = false;
    for (const auto& [id, d] : capture.deliveries) {
        if (comma) out << ',';
        out << "{\"id\":" << id << ",\"frames\":" << d.frames << ",\"firstMs\":" << d.first_ms
            << ",\"signalMs\":" << d.signal_ms << '}';
        comma = true;
    }
    out << "]}\n";
    out.close();
    return out ? 0 : 4;
}
}  // namespace

int main(int argc, char** argv) {
    bool speaker = argc == 7 && std::string(argv[3]) == "--speaker" &&
                   (std::string(argv[5]) == "on" || std::string(argv[5]) == "off");
    if (argc != 3 && !speaker) {
        std::fprintf(stderr, "Usage: test_replay_sdk MODEL_DIR english.pcm [--speaker A.pcm on|off report.json]\n");
        return 2;
    }
    std::ifstream f(argv[2], std::ios::binary);
    std::vector<float> samples;
    int16_t v;
    while (f.read(reinterpret_cast<char*>(&v), sizeof(v))) samples.push_back(v / 32768.0f);
    if (!f.eof() || f.gcount() || samples.size() < 80000) return 3;

    Capture capture;
    std::unique_ptr<oi_session, decltype(&oi_destroy)> session(
        oi_create({&capture, event, audio}), oi_destroy);
    auto* s = session.get();
    assert(s && oi_load(s, argv[1], 1) == OI_OK);
    if (speaker) return speaker_run(s, capture, samples, argv[4], std::string(argv[5]) == "on", argv[6]);
    assert(oi_enroll(s, samples.data(), 80000) == OI_OK);
    for (int i = 0; i < 20; ++i) {
        assert(oi_start(s, "zh", 1) == OI_OK);
        assert(oi_start(s, "en", 0) == OI_INVALID_STATE);
        assert(oi_push(s, samples.data(), 319) == OI_OK);
        assert(oi_pause(s, 1) == OI_OK);
        assert(oi_push(s, samples.data(), 320) == OI_INVALID_STATE);
        assert(oi_pause(s, 0) == OI_OK);
        assert(oi_push(s, samples.data(), 640) == OI_OK);
        assert(oi_pause(s, 1) == OI_OK);
        assert(oi_stop(s) == OI_OK);
        { std::lock_guard<std::mutex> lock(capture.mutex); capture.accepting = false; }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
        { std::lock_guard<std::mutex> lock(capture.mutex); capture.accepting = true; }
    }
    std::puts("enrollment and 20 pause/resume/stop cycles passed");
    for (auto lang : {"zh", "en"}) {
        assert(oi_start(s, lang, 0) == OI_OK);
        feed(s, samples);
        assert(oi_finish(s) == OI_OK);
        std::lock_guard<std::mutex> lock(capture.mutex);
        std::printf("target=%s translated=%d synthesized=%zu\n", lang, capture.translated, capture.audio.size());
        assert(capture.translated && capture.audio.size() > 16000);
        assert(std::any_of(capture.audio.begin(), capture.audio.end(), [](float x){ return x > 0.01f; }));
        samples = std::move(capture.audio);
        capture.audio.clear();
        capture.translated = false;
    }
    session.reset();
}
