#pragma once

// OHAudio declarations come from ohos_audio_io.h, or the host renderer double.
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <functional>
#include <mutex>
#include <utility>
#include <vector>

#include "offline_ai/core_session.h"
#include "offline_ai/platform_hooks.h"

namespace ohos_audio {

inline bool has_private_media_route() {
    OH_AudioRoutingManager* manager = nullptr;
    OH_AudioDeviceDescriptorArray* devices = nullptr;
    if (OH_AudioManager_GetAudioRoutingManager(&manager) != AUDIOCOMMON_RESULT_SUCCESS || !manager ||
        OH_AudioRoutingManager_GetPreferredOutputDevice(manager, AUDIOSTREAM_USAGE_MUSIC, &devices)
            != AUDIOCOMMON_RESULT_SUCCESS || !devices) return false;
    bool ok = devices->size > 0 && devices->descriptors;
    for (uint32_t i = 0; ok && i < devices->size; ++i) {
        OH_AudioDevice_Type type = AUDIO_DEVICE_TYPE_INVALID;
        ok = devices->descriptors[i] &&
            OH_AudioDeviceDescriptor_GetDeviceType(devices->descriptors[i], &type) == AUDIOCOMMON_RESULT_SUCCESS &&
            (type == AUDIO_DEVICE_TYPE_WIRED_HEADSET || type == AUDIO_DEVICE_TYPE_WIRED_HEADPHONES ||
             type == AUDIO_DEVICE_TYPE_BLUETOOTH_A2DP || type == AUDIO_DEVICE_TYPE_USB_HEADSET ||
             type == AUDIO_DEVICE_TYPE_HEARING_AID);
    }
    OH_AudioRoutingManager_ReleaseDevices(manager, devices);
    return ok;
}

// Drop a stream on any route change. Re-check the media route before a new stream.
class OhosAudioOutputAdapter final : public offline_ai::AudioOutputAdapter {
public:
    explicit OhosAudioOutputAdapter(std::function<void()> on_muted = {}) : on_muted_(std::move(on_muted)) {}
    ~OhosAudioOutputAdapter() override { abort_all(); }

    int64_t start_stream(int hz, float speed, bool manual) override {
        return open_stream(hz, speed, manual, {});
    }

    int64_t start_manual(int hz, const offline_ai::ManualRequest& request) override {
        return open_stream(hz, 1.0f, true, request);
    }

    int64_t open_stream(int sample_rate_hz, float speed, bool manual, const offline_ai::ManualRequest& request) {
        std::lock_guard<std::mutex> life_lk(lifecycle_mu_);
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (!manual && active_token_ > 0 && active_manual_ && !cancelled_) return 0;
        }
        release_locked(0, true);
        auto fail = [&](const char* reason, const offline_ai::PlaybackOutcome& outcome = offline_ai::playback::start) {
            if (request) request->finish(outcome);
            return muted(reason);
        };
        if (!has_private_media_route()) return fail("no_private_route", offline_ai::playback::route);
        const int sr = sample_rate_hz >= 44100 ? 44100 : sample_rate_hz >= 24000 ? 24000 : sample_rate_hz >= 22050 ? 22050 : 16000;
        const float spd = std::max(0.5f, std::min(2.0f, speed));

        OH_AudioStreamBuilder* b = nullptr;
        if (OH_AudioStreamBuilder_Create(&b, AUDIOSTREAM_TYPE_RENDERER) != AUDIOSTREAM_SUCCESS || !b)
            return fail("builder_failed");
        if (OH_AudioStreamBuilder_SetSamplingRate(b, sr) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetChannelCount(b, 1) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetSampleFormat(b, AUDIOSTREAM_SAMPLE_S16LE) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetEncodingType(b, AUDIOSTREAM_ENCODING_TYPE_RAW) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetRendererInfo(b, AUDIOSTREAM_USAGE_MUSIC) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetRendererOutputDeviceChangeCallback(b, &on_route_change, this) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetRendererWriteDataCallback(b, &on_write_data, this) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetRendererInterruptCallback(b, &on_interrupt, this) != AUDIOSTREAM_SUCCESS ||
            OH_AudioStreamBuilder_SetRendererErrorCallback(b, &on_error, this) != AUDIOSTREAM_SUCCESS) {
            OH_AudioStreamBuilder_Destroy(b);
            return fail("configuration_failed");
        }
        OH_AudioRenderer* rend = nullptr;
        const auto rc = OH_AudioStreamBuilder_GenerateRenderer(b, &rend);
        OH_AudioStreamBuilder_Destroy(b);
        if (rc != AUDIOSTREAM_SUCCESS || !rend) return fail("renderer_failed");
        (void)OH_AudioRenderer_SetSpeed(rend, spd);

        std::lock_guard<std::mutex> lk(mu_);
        request_ = request;
        renderer_ = rend;
        active_token_ = ++next_token_;
        active_manual_ = manual;
        sample_rate_hz_ = sr;
        playback_speed_ = spd;
        cancelled_ = started_ = input_ended_ = idle_draining_ = queue_drained_ = false;
        total_pushed_frames_ = total_audio_frames_ = first_write_ms_ = last_pcm_write_ms_ = underrun_count_ = underrun_ms_ = 0;
        if (pcm_ring_.size() < static_cast<size_t>(sr) * 16u) pcm_ring_.resize(static_cast<size_t>(sr) * 16u);
        ring_head_ = ring_size_ = 0;
        return active_token_;
    }

    void push_pcm_int16(int64_t token, const int16_t* pcm, size_t n) override {
        if (!pcm || n == 0) return;
        bool need_start = false;
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (token != active_token_ || cancelled_ || input_ended_ || !renderer_) return;
            idle_draining_ = queue_drained_ = false;
            ring_push_locked(pcm, n);
            total_pushed_frames_ += static_cast<int64_t>(n);
            need_start = !started_;
        }
        if (need_start) {
            const char* failure = nullptr;
            {
                std::lock_guard<std::mutex> life_lk(lifecycle_mu_);
                OH_AudioRenderer* r = nullptr;
                {
                    std::lock_guard<std::mutex> lk(mu_);
                    if (token == active_token_ && !cancelled_ && renderer_ && !started_) { started_ = true; r = renderer_; }
                }
                if (r && !has_private_media_route()) failure = "route_lost_before_start";
                else if (r && OH_AudioRenderer_Start(r) != AUDIOSTREAM_SUCCESS) failure = "start_failed";
                if (failure) {
                    if (request_) request_->finish(std::strcmp(failure, "start_failed") == 0
                        ? offline_ai::playback::start : offline_ai::playback::route);
                    release_locked(token, true);
                    muted(failure);
                }
            }
        }
    }

    void set_idle_draining(int64_t token, bool idle) override {
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (token != active_token_ || cancelled_) return;
            idle_draining_ = idle;
            if (!idle) queue_drained_ = false;
        }
        drain_cv_.notify_all();
    }

    void wake_waiters() override { drain_cv_.notify_all(); }

    offline_ai::AudioStreamStats query_stream_stats(int64_t token) const override {
        std::lock_guard<std::mutex> lk(mu_);
        if (token != active_token_ || cancelled_ || !renderer_) {
            return (token > 0 && token == last_completed_token_) ? last_completed_stats_ : offline_ai::AudioStreamStats{};
        }
        return {total_audio_frames_, total_pushed_frames_,
                sample_rate_hz_ > 0 ? static_cast<int64_t>((static_cast<uint64_t>(ring_size_) * 1000ULL) / sample_rate_hz_) : 0,
                first_write_ms_, underrun_count_, underrun_ms_, true};
    }

    bool wait_until_drained_or_event(int64_t token, std::function<bool()> should_wake_early) override {
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (token != active_token_ || !renderer_) return true;
            idle_draining_ = true;
            if (ring_size_ == 0) queue_drained_ = true;
        }
        auto wake_now = [&]() -> bool {
            if (!should_wake_early || !should_wake_early()) return false;
            std::lock_guard<std::mutex> lk(mu_);
            return token == active_token_ && !cancelled_ && renderer_ != nullptr;
        };

        // A lost renderer callback must not keep a session alive indefinitely.
        int64_t progress_at = now_ms(), played = -1;
        while (true) {
            if (wake_now()) return false;
            std::unique_lock<std::mutex> lk(mu_);
            if (cancelled_ || token != active_token_ || !renderer_ || !started_) {
                lk.unlock(); release_token(token); return true;
            }
            if (ring_size_ == 0) break;
            if (played != total_audio_frames_) {
                played = total_audio_frames_;
                progress_at = now_ms();
            } else if (now_ms() - progress_at >= 3000) {
                if (request_) request_->finish(offline_ai::playback::renderer);
                cancel_reason_ = "renderer_stalled";
                cancelled_ = true;
                lk.unlock(); release_token(token); return true;
            }
            drain_cv_.wait_for(lk, std::chrono::milliseconds(250));
        }

        // Phase 2: 2.2s warm hold for live streaming, 200-650ms HW drain for manual replay
        int64_t hw_target = 0, anchor_ms = 0;
        {
            std::unique_lock<std::mutex> lk(mu_);
            if (cancelled_ || token != active_token_ || !renderer_) {
                lk.unlock(); release_token(token); return true;
            }
            hw_target = total_audio_frames_;
            anchor_ms = last_pcm_write_ms_ > 0 ? last_pcm_write_ms_ : now_ms();
        }
        const bool warm_hold = static_cast<bool>(should_wake_early);
        const int64_t min_fin = anchor_ms + 200, max_fin = anchor_ms + (warm_hold ? 2200 : 650);
        int64_t last_pos = -1, last_ts = -1;
        int stalls = 0;

        while (hw_target > 0) {
            if (wake_now()) return false;
            {
                std::unique_lock<std::mutex> lk(mu_);
                if (cancelled_ || token != active_token_ || !renderer_) break;
                if (ring_size_ > 0) { idle_draining_ = queue_drained_ = false; return false; }
                drain_cv_.wait_for(lk, std::chrono::milliseconds(warm_hold ? 100 : 60));
                if (cancelled_ || token != active_token_ || !renderer_) break;
            }
            const int64_t now = now_ms();
            if (now >= max_fin) break;
            if (warm_hold) continue;
            int64_t fpos = 0, ts = 0;
            bool ts_ok = false, active_now = false;
            {
                std::lock_guard<std::mutex> life_lk(lifecycle_mu_);
                OH_AudioRenderer* r = nullptr;
                { std::lock_guard<std::mutex> lk(mu_); if (!cancelled_ && token == active_token_ && renderer_) { r = renderer_; active_now = true; } }
                if (r) ts_ok = OH_AudioRenderer_GetAudioTimestampInfo(r, &fpos, &ts) == AUDIOSTREAM_SUCCESS;
            }
            if (!active_now) break;
            if (ts_ok) {
                if (fpos >= hw_target && now >= min_fin) break;
                if (fpos == last_pos && ts == last_ts) { if (++stalls >= 2 && now >= min_fin) break; }
                else { last_pos = fpos; last_ts = ts; stalls = 0; }
            } else if (now >= min_fin) break;
        }
        if (wake_now()) return false;

        int64_t frames = 0, ur = 0, ur_ms = 0;
        bool ok = false;
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (token != active_token_) return true;
            ok = !cancelled_;
            frames = total_audio_frames_; ur = underrun_count_; ur_ms = underrun_ms_;
            input_ended_ = true;
        }
        release_token(token);
        if (ok) offline_ai::log_info("OhosAudio", "OHAudio drained (frames=%lld ur=%lld urMs=%lld)",
                                     static_cast<long long>(frames), static_cast<long long>(ur), static_cast<long long>(ur_ms));
        return true;
    }

    bool end_and_wait_drain(int64_t token) override {
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (token != active_token_ || !renderer_) return false;
            input_ended_ = idle_draining_ = true;
        }
        drain_cv_.notify_all();
        (void)wait_until_drained_or_event(token, nullptr);
        std::lock_guard<std::mutex> lk(mu_);
        return token == last_completed_token_ && last_completed_ok_;
    }

    void abort_all() override {
        std::lock_guard<std::mutex> life_lk(lifecycle_mu_);
        release_locked(0, true);
    }

private:
    static int64_t now_ms() {
        return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
    }

    void ring_push_locked(const int16_t* pcm, size_t n) {
        if (ring_size_ + n > pcm_ring_.size()) {
            std::vector<int16_t> grown(std::max<size_t>(pcm_ring_.size() * 2, ring_size_ + n + 24000u));
            if (ring_size_ > 0) {
                const size_t f = std::min(ring_size_, pcm_ring_.size() - ring_head_);
                std::memcpy(grown.data(), pcm_ring_.data() + ring_head_, f * sizeof(int16_t));
                if (ring_size_ > f) std::memcpy(grown.data() + f, pcm_ring_.data(), (ring_size_ - f) * sizeof(int16_t));
            }
            pcm_ring_.swap(grown);
            ring_head_ = 0;
        }
        const size_t cap = pcm_ring_.size(), tail = (ring_head_ + ring_size_) % cap, f = std::min(n, cap - tail);
        std::memcpy(pcm_ring_.data() + tail, pcm, f * sizeof(int16_t));
        if (n > f) std::memcpy(pcm_ring_.data(), pcm + f, (n - f) * sizeof(int16_t));
        ring_size_ += n;
    }

    size_t ring_pop_locked(int16_t* dst, size_t max_n) {
        const size_t take = std::min(max_n, ring_size_);
        if (take == 0) return 0;
        const size_t cap = pcm_ring_.size(), f = std::min(take, cap - ring_head_);
        std::memcpy(dst, pcm_ring_.data() + ring_head_, f * sizeof(int16_t));
        if (take > f) std::memcpy(dst + f, pcm_ring_.data(), (take - f) * sizeof(int16_t));
        ring_head_ = (ring_head_ + take) % cap;
        ring_size_ -= take;
        return take;
    }

    // Worker thread only. The notifier queues a non-blocking ArkTS event.
    int64_t muted(const char* reason) {
        offline_ai::log_info("OhosAudio", "output muted: %s", reason);
        if (on_muted_) on_muted_();
        return 0;
    }

    void release_token(int64_t token) {
        std::lock_guard<std::mutex> life_lk(lifecycle_mu_);
        release_locked(token, false);
    }

    void release_locked(int64_t token, bool force_abort) {
        const char* reason = nullptr;
        OH_AudioRenderer* r = nullptr;
        bool was_started = false;
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (!force_abort && token != active_token_) return;
            reason = cancel_reason_;
            cancel_reason_ = nullptr;
            if (!force_abort) {
                last_completed_ok_ = !cancelled_ && started_ && total_audio_frames_ > 0;
                last_completed_token_ = active_token_;
                last_completed_stats_ = {total_audio_frames_, total_pushed_frames_, 0, first_write_ms_, underrun_count_, underrun_ms_, false};
            }
            if (request_ && !force_abort)
                request_->finish(last_completed_ok_ ? offline_ai::playback::drained : offline_ai::playback::renderer);
            request_.reset();
            cancelled_ = true;
            active_token_ = 0; active_manual_ = false; ring_head_ = ring_size_ = 0;
            r = renderer_; was_started = started_; renderer_ = nullptr; started_ = false;
        }
        drain_cv_.notify_all();
        if (r) {
            if (was_started) { (void)OH_AudioRenderer_Stop(r); (void)OH_AudioRenderer_Flush(r); }
            (void)OH_AudioRenderer_Release(r);
        }
        if (reason && !force_abort) muted(reason);
    }

    void cancel_from_cb(OH_AudioRenderer* renderer, const char* reason) {
        {
            std::lock_guard<std::mutex> lk(mu_);
            if (!renderer || renderer_ != renderer || cancelled_) return;
            if (request_) {
                using namespace offline_ai::playback;
                request_->finish(std::strcmp(reason, "route_changed") == 0 ? changed :
                                 std::strcmp(reason, "interrupted") == 0 ? interrupted : offline_ai::playback::renderer);
            }
            cancel_reason_ = reason;
            cancelled_ = true;
            ring_head_ = ring_size_ = 0;
        }
        drain_cv_.notify_all();
    }

    static void on_route_change(OH_AudioRenderer* renderer, void* ud, OH_AudioStream_DeviceChangeReason) {
        if (auto* self = static_cast<OhosAudioOutputAdapter*>(ud)) self->cancel_from_cb(renderer, "route_changed");
    }

    static void on_interrupt(OH_AudioRenderer* renderer, void* ud, OH_AudioInterrupt_ForceType type, OH_AudioInterrupt_Hint hint) {
        auto* self = static_cast<OhosAudioOutputAdapter*>(ud);
        if (self && type == AUDIOSTREAM_INTERRUPT_FORCE &&
            (hint == AUDIOSTREAM_INTERRUPT_HINT_PAUSE || hint == AUDIOSTREAM_INTERRUPT_HINT_STOP)) self->cancel_from_cb(renderer, "interrupted");
    }

    static void on_error(OH_AudioRenderer* renderer, void* ud, OH_AudioStream_Result) {
        if (auto* self = static_cast<OhosAudioOutputAdapter*>(ud)) self->cancel_from_cb(renderer, "renderer_error");
    }

    static OH_AudioData_Callback_Result on_write_data(OH_AudioRenderer* renderer, void* ud, void* data, int32_t bytes) {
        auto* self = static_cast<OhosAudioOutputAdapter*>(ud);
        const size_t need = (data && bytes > 0) ? static_cast<size_t>(bytes) / sizeof(int16_t) : 0;
        if (!self || need == 0) return AUDIO_DATA_CALLBACK_RESULT_INVALID;
        auto* dst = static_cast<int16_t*>(data);
        bool notify = false;
        OH_AudioData_Callback_Result res = AUDIO_DATA_CALLBACK_RESULT_VALID;
        {
            std::lock_guard<std::mutex> lk(self->mu_);
            if (renderer != self->renderer_ || self->cancelled_ || self->active_token_ == 0) return AUDIO_DATA_CALLBACK_RESULT_INVALID;
            auto record_ur = [&](size_t missing) {
                ++self->underrun_count_;
                if (self->sample_rate_hz_ > 0) {
                    self->underrun_ms_ += static_cast<int64_t>((static_cast<uint64_t>(missing) * 1000ULL) / self->sample_rate_hz_);
                }
            };
            const size_t take = self->ring_pop_locked(dst, need);
            if (take == 0) {
                if (self->input_ended_) { self->queue_drained_ = notify = true; res = AUDIO_DATA_CALLBACK_RESULT_INVALID; }
                else {
                    std::memset(dst, 0, need * sizeof(int16_t));
                    if (self->idle_draining_) { if (!self->queue_drained_) { self->queue_drained_ = notify = true; } }
                    else if (self->total_audio_frames_ > 0) record_ur(need);
                }
            } else {
                const int64_t now = now_ms();
                if (self->first_write_ms_ == 0) self->first_write_ms_ = now;
                self->last_pcm_write_ms_ = now;
                self->total_audio_frames_ += static_cast<int64_t>(take);
                if (take < need) {
                    std::memset(dst + take, 0, (need - take) * sizeof(int16_t));
                    if (!self->idle_draining_ && !self->input_ended_) record_ur(need - take);
                }
                if ((self->input_ended_ || self->idle_draining_) && self->ring_size_ == 0) { self->queue_drained_ = notify = true; }
            }
        }
        if (notify) self->drain_cv_.notify_all();
        return res;
    }

    const std::function<void()> on_muted_;
    offline_ai::ManualRequest request_;
    const char* cancel_reason_ = nullptr;
    bool last_completed_ok_ = false;
    mutable std::mutex lifecycle_mu_, mu_;
    std::condition_variable drain_cv_;
    OH_AudioRenderer* renderer_ = nullptr;
    int64_t next_token_ = 10, active_token_ = 0, last_completed_token_ = 0;
    int64_t total_pushed_frames_ = 0, total_audio_frames_ = 0, first_write_ms_ = 0, last_pcm_write_ms_ = 0;
    int64_t underrun_count_ = 0, underrun_ms_ = 0;
    int sample_rate_hz_ = 24000;
    float playback_speed_ = 1.0f;
    bool active_manual_ = false, cancelled_ = false, started_ = false, input_ended_ = false, idle_draining_ = false, queue_drained_ = false;
    offline_ai::AudioStreamStats last_completed_stats_;
    std::vector<int16_t> pcm_ring_;
    size_t ring_head_ = 0, ring_size_ = 0;
};

}  // namespace ohos_audio
