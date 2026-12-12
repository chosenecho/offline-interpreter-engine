#pragma once
#ifdef NDEBUG
#error Native tests require assertions
#endif
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <unistd.h>

namespace oi_test {
// The HAP runner supplies its private cache directory on the worker thread.
// Other callers use TMPDIR, including device_tests.py on Android.
inline thread_local std::string cache_dir;

struct VocabFiles {
    std::string dir;
    VocabFiles() {
        const char* tmp = std::getenv("TMPDIR");
        dir = cache_dir.empty() ? (tmp && *tmp ? tmp : "/tmp") : cache_dir;
        dir += "/oi-vocab-XXXXXX";
        char* created = mkdtemp(dir.data());
        assert(created && "Cannot create temporary vocabulary in test directory");
    }
    VocabFiles(const VocabFiles&) = delete;
    VocabFiles& operator=(const VocabFiles&) = delete;
    ~VocabFiles() {
        for (const char* name : {"/tokens", "/zh", "/en"}) std::remove((dir + name).c_str());
        rmdir(dir.c_str());
    }
};
}
