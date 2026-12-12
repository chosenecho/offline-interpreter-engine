#pragma once

#include <dlfcn.h>
#include <ohaudio/native_audio_device_enhance_manager.h>
#include <ohaudio/native_audio_routing_manager.h>
#include <ohaudio/native_audio_stream_manager.h>
#include <ohaudio/native_audiocapturer.h>
#include <ohaudio/native_audiorenderer.h>
#include <ohaudio/native_audiostreambuilder.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <functional>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "offline_ai/core_session.h"
#include "offline_ai/mic_frontend.h"
#include "offline_ai/platform_hooks.h"

namespace ohos_audio {

struct EnhanceApi {
    using GetMgrFn = OH_AudioCommon_Result (*)(OH_AudioDeviceEnhanceManager**);
    using IsSupportedFn = OH_AudioCommon_Result (*)(OH_AudioDeviceEnhanceManager*, bool*);
    using SelectInputFn = OH_AudioCommon_Result (*)(OH_AudioDeviceEnhanceManager*, OH_AudioCapturer*, OH_AudioDeviceDescriptor*);
    GetMgrFn get_mgr = nullptr;
    IsSupportedFn is_supported = nullptr;
    SelectInputFn select_input = nullptr;
    bool loaded = false;

    static const EnhanceApi& get() {
        static EnhanceApi a = []() {
            EnhanceApi x;
            x.get_mgr = reinterpret_cast<GetMgrFn>(dlsym(RTLD_DEFAULT, "OH_AudioManager_GetAudioDeviceEnhanceManager"));
            x.is_supported = reinterpret_cast<IsSupportedFn>(dlsym(RTLD_DEFAULT, "OH_AudioDeviceEnhanceManager_IsEnhancedRoutingSupported"));
            x.select_input = reinterpret_cast<SelectInputFn>(dlsym(RTLD_DEFAULT, "OH_AudioDeviceEnhanceManager_SelectInputDeviceForAudioCapturer"));
            x.loaded = x.get_mgr && x.select_input;
            return x;
        }();
        return a;
    }
};

struct StreamMgrApi {
    using GetMgrFn = OH_AudioCommon_Result (*)(OH_AudioStreamManager**);
    using IsAecSupportedFn = OH_AudioCommon_Result (*)(OH_AudioStreamManager*, OH_AudioStream_SourceType, bool*);
    GetMgrFn get_mgr = nullptr;
    IsAecSupportedFn is_aec_supported = nullptr;
    bool loaded = false;

    static const StreamMgrApi& get() {
        static StreamMgrApi a = []() {
            StreamMgrApi x;
            x.get_mgr = reinterpret_cast<GetMgrFn>(dlsym(RTLD_DEFAULT, "OH_AudioManager_GetAudioStreamManager"));
            x.is_aec_supported = reinterpret_cast<IsAecSupportedFn>(dlsym(RTLD_DEFAULT, "OH_AudioStreamManager_IsAcousticEchoCancelerSupported"));
            x.loaded = x.get_mgr && x.is_aec_supported;
            return x;
        }();
        return a;
    }
};

// Visit the built-in MIC input descriptor if available.
inline bool with_builtin_mic_device(const std::function<void(OH_AudioDeviceDescriptor*)>& fn) {
    OH_AudioRoutingManager* rm = nullptr;
    OH_AudioDeviceDescriptorArray* devs = nullptr;
    if (OH_AudioManager_GetAudioRoutingManager(&rm) != AUDIOCOMMON_RESULT_SUCCESS || !rm ||
        OH_AudioRoutingManager_GetDevices(rm, AUDIO_DEVICE_FLAG_INPUT, &devs) != AUDIOCOMMON_RESULT_SUCCESS || !devs) {
        return false;
    }
    bool found = false;
    for (uint32_t i = 0; i < devs->size; ++i) {
        OH_AudioDeviceDescriptor* d = devs->descriptors[i];
        OH_AudioDevice_Type dt = AUDIO_DEVICE_TYPE_INVALID;
        if (d && OH_AudioDeviceDescriptor_GetDeviceType(d, &dt) == AUDIOCOMMON_RESULT_SUCCESS && dt == AUDIO_DEVICE_TYPE_MIC) {
            fn(d);
            found = true;
            break;
        }
    }
    OH_AudioRoutingManager_ReleaseDevices(rm, devs);
    return found;
}

class OhosAudioInputAdapter final : public offline_ai::AudioInputAdapter {
public:
    ~OhosAudioInputAdapter() override { stop_capture(); }

    offline_ai::AudioRouteStatus query_route_info() override {
        offline_ai::AudioRouteStatus st;
        st.is_built_in_mic_available = with_builtin_mic_device([&](OH_AudioDeviceDescriptor* d) {
            char* name = nullptr;
            st.built_in_mic_name = (OH_AudioDeviceDescriptor_GetDeviceName(d, &name) == AUDIOCOMMON_RESULT_SUCCESS && name && name[0])
                ? std::string(name) : "内置麦克风";
        });
        const auto& enh = EnhanceApi::get();
        if (st.is_built_in_mic_available && enh.loaded) {
            OH_AudioDeviceEnhanceManager* em = nullptr;
            if (enh.get_mgr(&em) == AUDIOCOMMON_RESULT_SUCCESS && em) {
                bool sup = true;
                if (enh.is_supported && enh.is_supported(em, &sup) != AUDIOCOMMON_RESULT_SUCCESS) sup = false;
                st.is_mic_locked = sup;
            }
        }
        return st;
    }

    bool start_capture(std::function<void(const float* pcm, size_t n)> on_frame) override {
        const uint64_t seq0 = cancel_seq_.load(std::memory_order_acquire);
        std::lock_guard<std::mutex> life_lk(lifecycle_mu_);
        if (!stop_existing_locked()) {
            offline_ai::log_error("OhosAudio", "Refusing start_capture while previous capturer is unreleased");
            return false;
        }
        if (cancel_seq_.load(std::memory_order_acquire) != seq0) return false;

        OH_AudioStream_SourceType src = AUDIOSTREAM_SOURCE_TYPE_MIC;
        bool live_aec = false;
        if (const auto& sm_api = StreamMgrApi::get(); sm_api.loaded) {
            OH_AudioStreamManager* sm = nullptr;
            bool sup = false;
            if (sm_api.get_mgr(&sm) == AUDIOCOMMON_RESULT_SUCCESS && sm &&
                sm_api.is_aec_supported(sm, AUDIOSTREAM_SOURCE_TYPE_LIVE, &sup) == AUDIOCOMMON_RESULT_SUCCESS && sup) {
                live_aec = true;
                src = AUDIOSTREAM_SOURCE_TYPE_LIVE;
            }
        }

        auto build = [&](OH_AudioStream_SourceType st, OH_AudioCapturer** out) -> OH_AudioStream_Result {
            OH_AudioStreamBuilder* b = nullptr;
            if (OH_AudioStreamBuilder_Create(&b, AUDIOSTREAM_TYPE_CAPTURER) != AUDIOSTREAM_SUCCESS || !b) return AUDIOSTREAM_ERROR_SYSTEM;
            OH_AudioStreamBuilder_SetSamplingRate(b, 16000);
            OH_AudioStreamBuilder_SetChannelCount(b, 1);
            OH_AudioStreamBuilder_SetSampleFormat(b, AUDIOSTREAM_SAMPLE_S16LE);
            OH_AudioStreamBuilder_SetEncodingType(b, AUDIOSTREAM_ENCODING_TYPE_RAW);
            OH_AudioStreamBuilder_SetCapturerInfo(b, st);
            OH_AudioStreamBuilder_SetCapturerReadDataCallback(b, &OhosAudioInputAdapter::on_read_data, this);
            const auto rc = OH_AudioStreamBuilder_GenerateCapturer(b, out);
            OH_AudioStreamBuilder_Destroy(b);
            return rc;
        };

        auto clear_cb = [&]() {
            std::lock_guard<std::mutex> lk(cb_mu_);
            active_.store(false, std::memory_order_release);
            on_frame_ = nullptr;
        };

        { std::lock_guard<std::mutex> lk(cb_mu_); on_frame_ = std::move(on_frame); active_.store(true, std::memory_order_release); }
        { std::lock_guard<std::mutex> lk(queue_mu_); capture_ring_.clear(); ingest_stop_ = false; dropped_samples_ = cb_calls_ = 0; max_cb_us_ = 0; }

        OH_AudioCapturer* cap = nullptr;
        auto rc = build(src, &cap);
        if ((rc != AUDIOSTREAM_SUCCESS || !cap) && src != AUDIOSTREAM_SOURCE_TYPE_MIC) {
            src = AUDIOSTREAM_SOURCE_TYPE_MIC; live_aec = false; cap = nullptr;
            rc = build(src, &cap);
        }
        if (rc != AUDIOSTREAM_SUCCESS || !cap) {
            clear_cb();
            offline_ai::log_error("OhosAudio", "GenerateCapturer failed rc=%d", static_cast<int>(rc));
            return false;
        }
        if (cancel_seq_.load(std::memory_order_acquire) != seq0) { clear_cb(); dispose_capturer_locked(cap, false); return false; }

        try_lock_builtin_mic(cap);
        ingest_thread_ = std::thread([this]() { run_ingest_loop(); });

        const auto start_rc = OH_AudioCapturer_Start(cap);
        if (start_rc != AUDIOSTREAM_SUCCESS || cancel_seq_.load(std::memory_order_acquire) != seq0) {
            clear_cb();
            dispose_capturer_locked(cap, start_rc == AUDIOSTREAM_SUCCESS);
            stop_ingest_thread_locked();
            return false;
        }
        capturer_ = cap;
        offline_ai::log_info("OhosAudio", "OHAudio capturer started (16kHz S16LE source=%d liveAec=%d)", static_cast<int>(src), live_aec ? 1 : 0);
        return true;
    }

    bool stop_capture() override {
        cancel_pending_capture();
        std::lock_guard<std::mutex> lk(lifecycle_mu_);
        return stop_existing_locked();
    }

    void cancel_pending_capture() override {
        cancel_seq_.fetch_add(1, std::memory_order_acq_rel);
        active_.store(false, std::memory_order_release);
        { std::lock_guard<std::mutex> lk(clip_mu_); clip_cancelled_ = true; }
        clip_cv_.notify_all();
        queue_cv_.notify_all();
    }

    bool record_clip(int duration_ms, std::function<void(float, float)> on_progress, std::vector<float>& out_pcm) override {
        out_pcm.clear();
        const size_t target = static_cast<size_t>(std::max(1600, (16000 * duration_ms) / 1000));
        out_pcm.reserve(target);
        bool done = false;
        const uint64_t seq = cancel_seq_.load(std::memory_order_acquire);
        { std::lock_guard<std::mutex> lk(clip_mu_); clip_cancelled_ = false; }

        if (!start_capture([&](const float* pcm, size_t n) {
            if (!pcm || n == 0) return;
            double sq = 0.0;
            for (size_t i = 0; i < n; ++i) sq += static_cast<double>(pcm[i]) * pcm[i];
            const float rms = static_cast<float>(std::sqrt(sq / n));
            float prog = 0.0f;
            bool fin = false;
            {
                std::lock_guard<std::mutex> lk(clip_mu_);
                if (done || clip_cancelled_) return;
                const size_t take = std::min(target > out_pcm.size() ? target - out_pcm.size() : 0, n);
                if (take > 0) out_pcm.insert(out_pcm.end(), pcm, pcm + take);
                prog = std::min(1.0f, static_cast<float>(out_pcm.size()) / target);
                if (out_pcm.size() >= target) { done = fin = true; }
            }
            if (on_progress) on_progress(prog, rms);
            if (fin) clip_cv_.notify_all();
        })) return false;

        bool cancelled = false;
        {
            std::unique_lock<std::mutex> lk(clip_mu_);
            clip_cv_.wait_for(lk, std::chrono::milliseconds(duration_ms + 600), [&]() {
                return done || clip_cancelled_ || cancel_seq_.load(std::memory_order_acquire) != seq || !active_.load(std::memory_order_acquire);
            });
            cancelled = !done && (clip_cancelled_ || cancel_seq_.load(std::memory_order_acquire) != seq);
        }
        stop_capture();
        if (cancelled) { out_pcm.clear(); return false; }
        return !out_pcm.empty();
    }

private:
    bool dispose_capturer_locked(OH_AudioCapturer* cap, bool may_started) {
        if (!cap) return true;
        bool running = may_started;
        if (may_started) {
            const auto rc = OH_AudioCapturer_Stop(cap);
            if (rc == AUDIOSTREAM_SUCCESS || rc == AUDIOSTREAM_ERROR_ILLEGAL_STATE) running = false;
        }
        if (OH_AudioCapturer_Release(cap) == AUDIOSTREAM_SUCCESS) {
            if (unreleased_capturer_ == cap) { unreleased_capturer_ = nullptr; unreleased_may_be_running_ = false; }
            return true;
        }
        unreleased_capturer_ = cap;
        unreleased_may_be_running_ = running;
        return false;
    }

    void stop_ingest_thread_locked() {
        { std::lock_guard<std::mutex> lk(queue_mu_); ingest_stop_ = true; capture_ring_.clear(); }
        queue_cv_.notify_all();
        if (ingest_thread_.joinable() && ingest_thread_.get_id() != std::this_thread::get_id()) ingest_thread_.join();
    }

    bool stop_existing_locked() {
        active_.store(false, std::memory_order_release);
        bool ok = true;
        if (capturer_) { auto* c = capturer_; capturer_ = nullptr; ok = dispose_capturer_locked(c, true) && ok; }
        if (unreleased_capturer_) ok = dispose_capturer_locked(unreleased_capturer_, unreleased_may_be_running_) && ok;
        stop_ingest_thread_locked();
        { std::lock_guard<std::mutex> lk(cb_mu_); on_frame_ = nullptr; }
        return ok && !unreleased_capturer_ && !unreleased_may_be_running_;
    }

    static void try_lock_builtin_mic(OH_AudioCapturer* cap) {
        const auto& enh = EnhanceApi::get();
        OH_AudioDeviceEnhanceManager* em = nullptr;
        if (!cap || !enh.loaded || enh.get_mgr(&em) != AUDIOCOMMON_RESULT_SUCCESS || !em) return;
        if (enh.is_supported) {
            bool sup = false;
            if (enh.is_supported(em, &sup) != AUDIOCOMMON_RESULT_SUCCESS || !sup) return;
        }
        with_builtin_mic_device([&](OH_AudioDeviceDescriptor* d) {
            if (enh.select_input(em, cap, d) == AUDIOCOMMON_RESULT_SUCCESS) {
                offline_ai::log_info("OhosAudio", "Locked OHAudio capturer to built-in MIC");
            }
        });
    }

    static void on_read_data(OH_AudioCapturer*, void* ud, void* data, int32_t bytes) {
        auto* self = static_cast<OhosAudioInputAdapter*>(ud);
        if (!self || !data || bytes < 2 || !self->active_.load(std::memory_order_acquire)) return;
        const auto t0 = std::chrono::steady_clock::now();
        bool notify = false;
        {
            std::lock_guard<std::mutex> lk(self->queue_mu_);
            if (self->ingest_stop_) return;
            self->dropped_samples_ += self->capture_ring_.push(static_cast<const int16_t*>(data), static_cast<size_t>(bytes) / 2);
            ++self->cb_calls_;
            notify = self->capture_ring_.size() >= 640;
            self->max_cb_us_ = std::max<int64_t>(self->max_cb_us_,
                static_cast<int64_t>(std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - t0).count()));
        }
        if (notify) self->queue_cv_.notify_one();
    }

    void run_ingest_loop() {
        offline_ai::PlatformHooks::instance().apply_thread_qos(offline_ai::ThreadQosClass::Utility);
        constexpr size_t kChunk = 640;
        int16_t raw[kChunk];
        float frame[kChunk];
        offline_ai::MicSignalProcessor proc;
        uint64_t frames = 0;
        double acc_raw = 0.0, acc_out = 0.0;
        float peak = 0.0f;
        while (true) {
            size_t qrem = 0;
            uint64_t drop = 0, cbs = 0;
            int64_t max_us = 0;
            {
                std::unique_lock<std::mutex> lk(queue_mu_);
                queue_cv_.wait(lk, [&]() { return ingest_stop_ || !active_.load(std::memory_order_acquire) || capture_ring_.size() >= kChunk; });
                if (ingest_stop_ || !active_.load(std::memory_order_acquire)) break;
                if (!capture_ring_.pop_exact(raw, kChunk)) continue;
                qrem = capture_ring_.size(); drop = dropped_samples_; cbs = cb_calls_; max_us = max_cb_us_;
            }
            if (!active_.load(std::memory_order_acquire)) break;
            const auto st = proc.process_i16_to_f32(raw, frame, kChunk);
            acc_raw += st.raw_rms; acc_out += st.out_rms; peak = std::max(peak, st.raw_peak);
            if (++frames % 125 == 0) {
                offline_ai::log_info("OhosAudio", "[MicStats] t=%llus raw=%.4f out=%.4f peak=%.3f agc=%.2fx q=%zu drop=%llu cb=%llu maxUs=%lld",
                    static_cast<unsigned long long>((frames * 40) / 1000), acc_raw / 125.0, acc_out / 125.0, peak, st.agc_gain,
                    qrem, static_cast<unsigned long long>(drop), static_cast<unsigned long long>(cbs), static_cast<long long>(max_us));
                acc_raw = acc_out = 0.0; peak = 0.0f;
            }
            std::function<void(const float*, size_t)> cb;
            { std::lock_guard<std::mutex> lk(cb_mu_); if (!active_.load(std::memory_order_acquire) || !on_frame_) break; cb = on_frame_; }
            cb(frame, kChunk);
        }
    }

    std::mutex lifecycle_mu_, cb_mu_, clip_mu_, queue_mu_;
    std::condition_variable clip_cv_, queue_cv_;
    bool clip_cancelled_ = false, ingest_stop_ = false, unreleased_may_be_running_ = false;
    offline_ai::BoundedInt16RingBuffer capture_ring_{128000};
    uint64_t dropped_samples_ = 0, cb_calls_ = 0;
    int64_t max_cb_us_ = 0;
    std::thread ingest_thread_;
    OH_AudioCapturer* capturer_ = nullptr;
    OH_AudioCapturer* unreleased_capturer_ = nullptr;
    std::function<void(const float*, size_t)> on_frame_;
    std::atomic<bool> active_{false};
    std::atomic<uint64_t> cancel_seq_{0};
};

}  // namespace ohos_audio

#include "ohos_audio_output.h"
