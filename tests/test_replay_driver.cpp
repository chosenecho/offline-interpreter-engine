// Exercise the same driver linked into the validation HAP. The optional
// directory argument contains two synthetic inputs and the models/ folder.
#include "replay_driver.h"

#include <cassert>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <thread>

namespace fs = std::filesystem;
using namespace replay_test;

int main(int argc, char** argv) {
    if (argc > 2) return 2;
    const auto dir = fs::temp_directory_path() /
        ("oi-driver-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    assert(fs::create_directory(dir));
    const auto output = (dir / "test.jsonl").string();
    std::atomic<bool> cancel{false};
    std::vector<float> clip;
    assert(run_soak("", clip, "60", output.c_str(), &cancel) == 3);
    assert(speaker_pair(dir.string(), output, cancel) == 3);
    clip.resize(80000);
    for (auto bad : {"", "0", "-1", "1.2", "100s", "86401"}) {
        assert(run_soak("", clip, bad, output.c_str(), &cancel) == 2);
    }
    cancel = true;
    assert(run_soak("", clip, "60", output.c_str(), &cancel) == cancelled);
    assert(!fs::exists(output));
    assert(fs::remove(dir));
    if (argc == 1) return 0;

    const std::string root = argv[1];
    const auto prefix = root + "/probe";
    const auto report = prefix + ".jsonl";
    if (fs::exists(report) || fs::exists(prefix + "-off.json") || fs::exists(prefix + "-on.json")) return 5;
    clip = load_pcm(root + "/02_two_speaker_dialog.pcm");
    assert(!clip.empty());
    assert(speaker_pair(root, prefix, cancel) == cancelled);
    cancel = false;
    // Cancel only after feeding has begun. A cancelled report must never end with "done".
    std::thread stop([&] {
        for (int i = 0; i < 1200 && !fs::exists(report); ++i)
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
        std::this_thread::sleep_for(std::chrono::seconds(2));
        cancel = true;
    });
    const auto status = run_soak((root + "/models").c_str(), clip, "60", report.c_str(), &cancel);
    stop.join();
    assert(status == cancelled);
    std::ifstream in(report);
    std::string line;
    assert(std::getline(in, line) && line.find("\"start\"") != line.npos);
    assert(std::getline(in, line) && line.find("\"cancelled\"") != line.npos);
    assert(!std::getline(in, line));
    cancel = false;
    return speaker_pair(root, prefix, cancel);
}
