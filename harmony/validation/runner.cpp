#include "tests/test_vocab_files.h"
#include "tests/replay_driver.h"
#include <napi/native_api.h>
#include <atomic>
#include <memory>

int oi_test_native_core();
int oi_test_core_logic();
int oi_test_property_suite();
extern "C" int oi_test_sdk(void);

namespace {
using Suite = int (*)();
constexpr Suite suites[] = {
    oi_test_native_core, oi_test_core_logic, oi_test_property_suite, oi_test_sdk
};
std::atomic<bool> busy{false};
std::atomic<bool> cancel{false};

struct Job {
    napi_async_work work = nullptr;
    napi_deferred promise = nullptr;
    Suite suite = nullptr;
    std::string cache;
    std::string run_id;
    uint32_t index = 0;
    int status = -1;
};

void Execute(napi_env, void* data) {
    auto& job = *static_cast<Job*>(data);
    oi_test::cache_dir = job.cache;
    try {
        if (job.suite) {
            job.status = job.suite();
        } else {
            const auto root = job.cache + "/oi-validation";
            const auto prefix = root + "/run-" + job.run_id;
            if (job.index == 4) {
                job.status = replay_test::speaker_pair(root, prefix, cancel);
            } else {
                auto pcm = replay_test::load_pcm(root + "/02_two_speaker_dialog.pcm");
                job.status = replay_test::run_soak((root + "/models").c_str(), pcm,
                    job.index == 5 ? "60" : "1800", (prefix + ".jsonl").c_str(), &cancel);
            }
        }
    } catch (...) {
        job.status = -2;
    }
    oi_test::cache_dir.clear();
}

void Complete(napi_env env, napi_status status, void* data) {
    std::unique_ptr<Job> job(static_cast<Job*>(data));
    napi_value result;
    napi_create_int32(env, status == napi_ok ? job->status : -3, &result);
    napi_delete_async_work(env, job->work);
    busy = false;
    napi_resolve_deferred(env, job->promise, result);
}

napi_value Run(napi_env env, napi_callback_info info) {
    napi_value args[3], promise, label;
    size_t count = 3, length = 0;
    uint32_t index = 0;
    char cache[4096];
    if (napi_get_cb_info(env, info, &count, args, nullptr, nullptr) != napi_ok || count < 2 ||
        napi_get_value_uint32(env, args[0], &index) != napi_ok || index > 6 ||
        napi_get_value_string_utf8(env, args[1], cache, sizeof(cache), &length) != napi_ok ||
        length == 0 || length >= sizeof(cache) - 1 || cache[0] != '/') {
        napi_throw_type_error(env, nullptr, "Expected suite index and private cache directory");
        return nullptr;
    }
    std::string run_id;
    if (index >= std::size(suites)) {
        char value[24];
        size_t used = 0;
        if (count != 3 || napi_get_value_string_utf8(env, args[2], value, sizeof(value), &used) != napi_ok ||
            used == 0 || used >= sizeof(value) - 1 ||
            std::string(value, used).find_first_not_of("0123456789") != std::string::npos) {
            napi_throw_type_error(env, nullptr, "Expected numeric replay identifier");
            return nullptr;
        }
        run_id.assign(value, used);
    }
    if (busy.exchange(true)) {
        napi_throw_error(env, nullptr, "A test is already running");
        return nullptr;
    }
    auto job = std::make_unique<Job>();
    job->cache.assign(cache, length);
    cancel = false;
    job->index = index;
    job->run_id = run_id;
    if (index < std::size(suites)) job->suite = suites[index];
    if (napi_create_string_utf8(env, "oi_tests", NAPI_AUTO_LENGTH, &label) != napi_ok ||
        napi_create_promise(env, &job->promise, &promise) != napi_ok ||
        napi_create_async_work(env, nullptr, label, Execute, Complete, job.get(), &job->work) != napi_ok ||
        napi_queue_async_work(env, job->work) != napi_ok) {
        if (job->work) napi_delete_async_work(env, job->work);
        busy = false;
        napi_throw_error(env, nullptr, "Could not schedule native tests");
        return nullptr;
    }
    job.release();
    return promise;
}

napi_value Cancel(napi_env env, napi_callback_info) {
    cancel = true;
    napi_value result;
    napi_get_undefined(env, &result);
    return result;
}

napi_value Init(napi_env env, napi_value exports) {
    napi_property_descriptor methods[] = {
        {"run", nullptr, Run, nullptr, nullptr, nullptr, napi_default, nullptr},
        {"cancel", nullptr, Cancel, nullptr, nullptr, nullptr, napi_default, nullptr}
    };
    napi_define_properties(env, exports, std::size(methods), methods);
    return exports;
}
napi_module module = {1, 0, nullptr, Init, "oi_tests", nullptr, {0}};
}

extern "C" __attribute__((constructor)) void RegisterValidationModule() {
    napi_module_register(&module);
}
