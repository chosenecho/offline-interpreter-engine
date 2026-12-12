// Optional real-model test. Use an English PCM16 fixture. Keep all synthesized speech in memory.
#include "offline_interpreter.h"
#include "replay_driver.h"

#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <string_view>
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

bool feed(oi_session* s, const std::vector<float>& data, Clock::time_point deadline = Clock::now(),
          const std::atomic<bool>* cancel = nullptr) {
    for (size_t offset = 0; offset < data.size(); offset += 320) {
        if (cancel && cancel->load()) return false;
        auto n = std::min<size_t>(320, data.size() - offset);
        if (oi_push(s, data.data() + offset, n) != OI_OK) return false;
        deadline += std::chrono::microseconds(n * 1000000 / 16000);
        std::this_thread::sleep_until(deadline);
    }
    return true;
}

int speaker_run(oi_session* s, Capture& capture, const std::vector<float>& dialog,
                const char* enrollment, bool enabled, const char* output,
                const std::atomic<bool>* cancel = nullptr) {
    std::ifstream f(enrollment, std::ios::binary);
    std::vector<int16_t> pcm(80000);
    if (!f.read(reinterpret_cast<char*>(pcm.data()), pcm.size() * sizeof(int16_t))) return 3;
    std::vector<float> voice;
    for (auto x : pcm) voice.push_back(x / 32768.0f);
    if (oi_enroll(s, voice.data(), voice.size()) != OI_OK) return 13;
    {
        std::lock_guard<std::mutex> lock(capture.mutex);
        capture.measure = true;
    }
    if (oi_start(s, "zh", enabled) != OI_OK) return 6;
    auto start = Clock::now();
    {
        std::lock_guard<std::mutex> lock(capture.mutex);
        capture.start = start;
    }
    if (!feed(s, dialog, start, cancel)) {
        oi_stop(s);
        return cancel && cancel->load() ? replay_test::cancelled : 7;
    }
    if (oi_finish(s) != OI_OK) return 9;
    if (cancel && cancel->load()) return replay_test::cancelled;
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
    return out ? 0 : 5;
}
}  // namespace

std::vector<float> replay_test::load_pcm(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    std::vector<float> samples;
    int16_t v;
    while (f.read(reinterpret_cast<char*>(&v), sizeof(v))) samples.push_back(v / 32768.0f);
    if (!f.eof() || f.gcount() || samples.size() < 80000) return {};
    return samples;
}

int replay_test::speaker_pair(const std::string& root, const std::string& prefix, const std::atomic<bool>& cancel) {
    const auto dialog = load_pcm(root + "/02_two_speaker_dialog.pcm");
    const auto enrollment = root + "/01_single_speaker_talk.pcm";
    if (dialog.empty() || !std::ifstream(enrollment, std::ios::binary)) return 3;
    for (bool enabled : {false, true}) {
        if (cancel.load()) return cancelled;
        Capture capture;
        std::unique_ptr<oi_session, decltype(&oi_destroy)> s(oi_create({&capture, event, audio}), oi_destroy);
        if (!s || oi_load(s.get(), (root + "/models").c_str(), 1) != OI_OK) return 4;
        if (cancel.load()) return cancelled;
        const auto path = prefix + (enabled ? "-on.json" : "-off.json");
        int result = speaker_run(s.get(), capture, dialog, enrollment.c_str(), enabled, path.c_str(), &cancel);
        if (result != 0) return result;
    }
    return 0;
}

#ifndef OI_REPLAY_EMBEDDED
int main(int argc, char** argv) {
    const bool soak = argc == 6 && std::string_view(argv[3]) == "--soak";
    bool speaker = argc == 7 && std::string(argv[3]) == "--speaker" &&
                   (std::string(argv[5]) == "on" || std::string(argv[5]) == "off");
    if (argc != 3 && !speaker && !soak) {
        std::fprintf(stderr, "Usage: test_replay_sdk MODEL_DIR english.pcm "
                     "[--speaker A.pcm on|off report.json | --soak seconds report.jsonl]\n");
        return 2;
    }
    auto samples = replay_test::load_pcm(argv[2]);
    if (samples.empty()) return 3;
    if (soak) return replay_test::run_soak(argv[1], samples, argv[4], argv[5]);

    Capture capture;
    std::unique_ptr<oi_session, decltype(&oi_destroy)> session(
        oi_create({&capture, event, audio}), oi_destroy);
    auto* s = session.get();
    if (!s || oi_load(s, argv[1], 1) != OI_OK) return 4;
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
        assert(feed(s, samples));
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
#endif
