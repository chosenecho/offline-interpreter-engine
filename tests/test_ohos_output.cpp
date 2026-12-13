// Exercise the actual HarmonyOS output adapter without access to an audio device.
#include <cassert>
#include <cstdint>
#include <future>
#include <chrono>
#include <atomic>
#include <thread>

using OH_AudioStream_DeviceChangeReason = int;
using OH_AudioInterrupt_ForceType = int;
using OH_AudioInterrupt_Hint = int;
using OH_AudioStream_Result = int;
using OH_AudioData_Callback_Result = int;
enum { AUDIOSTREAM_SUCCESS = 0, AUDIOCOMMON_RESULT_SUCCESS = 0,
       AUDIOSTREAM_TYPE_RENDERER, AUDIOSTREAM_SAMPLE_S16LE, AUDIOSTREAM_ENCODING_TYPE_RAW,
       AUDIOSTREAM_USAGE_MUSIC, AUDIOSTREAM_INTERRUPT_FORCE, AUDIOSTREAM_INTERRUPT_HINT_PAUSE,
       AUDIOSTREAM_INTERRUPT_HINT_STOP, AUDIO_DATA_CALLBACK_RESULT_INVALID, AUDIO_DATA_CALLBACK_RESULT_VALID };
enum OH_AudioDevice_Type { AUDIO_DEVICE_TYPE_INVALID, AUDIO_DEVICE_TYPE_WIRED_HEADSET,
    AUDIO_DEVICE_TYPE_WIRED_HEADPHONES, AUDIO_DEVICE_TYPE_BLUETOOTH_A2DP,
    AUDIO_DEVICE_TYPE_USB_HEADSET, AUDIO_DEVICE_TYPE_HEARING_AID, SCO, SPEAKER };

struct OH_AudioDeviceDescriptorArray { unsigned size; OH_AudioDevice_Type** descriptors; };
struct OH_AudioRoutingManager {} manager;
struct OH_AudioRenderer {} renderers[128];
struct OH_AudioStreamBuilder {
    void* user = nullptr;
    void (*changed)(OH_AudioRenderer*, void*, int) = nullptr;
    void (*error)(OH_AudioRenderer*, void*, int) = nullptr;
    void (*interrupt)(OH_AudioRenderer*, void*, int, int) = nullptr;
    int (*write)(OH_AudioRenderer*, void*, void*, int32_t) = nullptr;
} builder;
OH_AudioDevice_Type route = SCO, speaker = SPEAKER;
OH_AudioDevice_Type* devices[] = {&route, &speaker};
OH_AudioDeviceDescriptorArray outputs{1, devices};
int created = 0, released = 0, started = 0;
int config_error = 0, start_error = 0;

int OH_AudioManager_GetAudioRoutingManager(OH_AudioRoutingManager** out) { *out = &manager; return 0; }
int OH_AudioRoutingManager_GetPreferredOutputDevice(OH_AudioRoutingManager*, int usage, OH_AudioDeviceDescriptorArray** out) {
    assert(usage == AUDIOSTREAM_USAGE_MUSIC); *out = &outputs; return 0;
}
int OH_AudioDeviceDescriptor_GetDeviceType(OH_AudioDevice_Type* dev, OH_AudioDevice_Type* out) { *out = *dev; return 0; }
void OH_AudioRoutingManager_ReleaseDevices(OH_AudioRoutingManager*, OH_AudioDeviceDescriptorArray*) {}
int OH_AudioStreamBuilder_Create(OH_AudioStreamBuilder** out, int) { builder = {}; *out = &builder; return 0; }
void OH_AudioStreamBuilder_Destroy(OH_AudioStreamBuilder*) {}
int OH_AudioStreamBuilder_SetSamplingRate(OH_AudioStreamBuilder*, int hz) { assert(hz == 16000); return 0; }
int OH_AudioStreamBuilder_SetChannelCount(OH_AudioStreamBuilder*, int n) { assert(n == 1); return 0; }
int OH_AudioStreamBuilder_SetSampleFormat(OH_AudioStreamBuilder*, int fmt) { assert(fmt == AUDIOSTREAM_SAMPLE_S16LE); return 0; }
int OH_AudioStreamBuilder_SetEncodingType(OH_AudioStreamBuilder*, int) { return 0; }
int OH_AudioStreamBuilder_SetRendererInfo(OH_AudioStreamBuilder*, int) { return 0; }
int OH_AudioStreamBuilder_SetRendererOutputDeviceChangeCallback(OH_AudioStreamBuilder* b, decltype(builder.changed) cb, void* u) {
    b->user = u; b->changed = cb; return 0;
}
int OH_AudioStreamBuilder_SetRendererWriteDataCallback(OH_AudioStreamBuilder* b, decltype(builder.write) cb, void*) {
    b->write = cb; return config_error;
}
int OH_AudioStreamBuilder_SetRendererInterruptCallback(OH_AudioStreamBuilder* b, decltype(builder.interrupt) cb, void*) {
    b->interrupt = cb; return 0;
}
int OH_AudioStreamBuilder_SetRendererErrorCallback(OH_AudioStreamBuilder* b, decltype(builder.error) cb, void*) {
    b->error = cb; return 0;
}
int OH_AudioStreamBuilder_GenerateRenderer(OH_AudioStreamBuilder*, OH_AudioRenderer** out) {
    assert(created < 128); *out = &renderers[created++]; return 0;
}
int OH_AudioRenderer_SetSpeed(OH_AudioRenderer*, float) { return 0; }
int OH_AudioRenderer_Start(OH_AudioRenderer*) { ++started; return start_error; }
static bool timestamp_error = false;
int OH_AudioRenderer_GetAudioTimestampInfo(OH_AudioRenderer*, int64_t* pos, int64_t* ts) {
    *pos = 100; *ts = 1; return timestamp_error ? -1 : 0;
}
void OH_AudioRenderer_Stop(OH_AudioRenderer*) {}
void OH_AudioRenderer_Flush(OH_AudioRenderer*) {}
void OH_AudioRenderer_Release(OH_AudioRenderer*) { ++released; }

#include "../harmony/sdk/src/main/cpp/ohos_audio_output.h"

int main() {
    using namespace std::chrono_literals;
    std::atomic<int> notices{0};
    ohos_audio::OhosAudioOutputAdapter sink([&] { ++notices; });
    auto manual = [&] { return sink.start_stream(16000, 1, true); };
    const int16_t pcm[] = {31, -32, 100};
    int16_t buffer[4]{};
    auto send = [&](int64_t token) { sink.push_pcm_int16(token, pcm, 3); };
    auto pull = [&](OH_AudioRenderer* r) { return builder.write(r, builder.user, buffer, sizeof(buffer)); };
    assert(!manual()); // SCO
    route = SPEAKER;
    assert(!manual());
    route = AUDIO_DEVICE_TYPE_BLUETOOTH_A2DP;
    outputs.size = 2;
    assert(!manual()); // one private sink and one speaker
    outputs.size = 1;
    config_error = -1;
    assert(!manual());
    config_error = 0;
    assert(notices == 4 && created == 0);

    auto token = manual();
    assert(token && !sink.start_stream(16000, 1, false)); // manual takes priority
    route = SPEAKER;
    send(token);
    assert(!sink.end_and_wait_drain(token) && started == 0 && created == released && notices == 5);
    route = AUDIO_DEVICE_TYPE_WIRED_HEADSET;
    start_error = -1;
    token = manual(); send(token);
    assert(!sink.end_and_wait_drain(token) && created == released && notices == 6);
    start_error = 0;

    for (int i = 0; i < 20; ++i) {
        token = manual(); send(token);
        auto* r = &renderers[created - 1];
        if (i % 3 == 0) builder.changed(r, builder.user, 0);
        if (i % 3 == 1) builder.interrupt(r, builder.user, AUDIOSTREAM_INTERRUPT_FORCE, AUDIOSTREAM_INTERRUPT_HINT_PAUSE);
        if (i % 3 == 2) builder.error(r, builder.user, -1);
        assert(pull(r) == AUDIO_DATA_CALLBACK_RESULT_INVALID);
        assert(!sink.end_and_wait_drain(token));
        assert(created == released && notices == 7 + i);
    }

    // A delayed notification from a released renderer cannot cancel or consume new audio.
    auto* old = &renderers[created - 1];
    token = manual(); send(token);
    auto* r = &renderers[created - 1];
    builder.changed(old, builder.user, 0);
    assert(pull(old) == AUDIO_DATA_CALLBACK_RESULT_INVALID);
    assert(pull(r) == AUDIO_DATA_CALLBACK_RESULT_VALID);
    assert(buffer[0] == 31 && buffer[1] == -32 && buffer[2] == 100 && buffer[3] == 0);
    assert(sink.end_and_wait_drain(token));
    assert(notices == 26 && created == released);

    token = manual(); send(token);
    assert(pull(&renderers[created - 1]) == AUDIO_DATA_CALLBACK_RESULT_VALID);
    assert(buffer[0] == 31 && buffer[1] == -32 && buffer[2] == 100);
    sink.abort_all();
    assert(!sink.end_and_wait_drain(token) && notices == 26);

    // Wake a worker draining the live queue, and another in the hardware drain phase.
    for (bool hardware : {false, true}) {
        token = sink.start_stream(16000, 1, false); send(token);
        r = &renderers[created - 1];
        if (hardware) assert(pull(r) == AUDIO_DATA_CALLBACK_RESULT_VALID);
        std::promise<void> ready;
        auto started_waiting = ready.get_future();
        auto drain = std::async(std::launch::async, [&] {
            bool first = true;
            return sink.wait_until_drained_or_event(token, [&] {
                if (first) { first = false; ready.set_value(); }
                return false;
            });
        });
        assert(started_waiting.wait_for(1s) == std::future_status::ready);
        std::this_thread::sleep_for(10ms);
        builder.changed(r, builder.user, 0);
        assert(drain.wait_for(1s) == std::future_status::ready && drain.get());
        assert(created == released);
    }
    assert(notices == 28);
    token = manual(); send(token);
    sink.abort_all();
    assert(!sink.end_and_wait_drain(token) && notices == 28 && created == released);
    token = manual(); send(token);
    assert(!sink.end_and_wait_drain(token)); // renderer never calls back
    assert(notices == 29 && created == released);

    using namespace offline_ai;
    auto request = std::make_shared<ManualPlayback>();
    route = SPEAKER;
    assert(!sink.start_manual(16000, request) && request->outcome == &playback::route);
    route = AUDIO_DEVICE_TYPE_WIRED_HEADSET;
    for (int scenario = 0; scenario < 4; ++scenario) {
        request = std::make_shared<ManualPlayback>();
        token = sink.start_manual(16000, request);
        send(token);
        auto* current = &renderers[created - 1];
        assert(pull(current) == AUDIO_DATA_CALLBACK_RESULT_VALID);
        if (scenario == 1) {
            request->finish(playback::replaced);
            sink.abort_all();
        }
        if (scenario == 2) builder.changed(current, builder.user, 0);
        if (scenario == 3) builder.error(current, builder.user, -1);
        assert(sink.end_and_wait_drain(token) == (scenario == 0));
        assert(!request->finish(playback::stopped));
        assert(request->outcome == (scenario == 0 ? &playback::drained : scenario == 1 ?
               &playback::replaced : scenario == 2 ? &playback::changed : &playback::renderer));
    }
    timestamp_error = true;
    request = std::make_shared<ManualPlayback>();
    token = sink.start_manual(16000, request);
    send(token);
    assert(pull(&renderers[created - 1]) == AUDIO_DATA_CALLBACK_RESULT_VALID);
    assert(sink.end_and_wait_drain(token) && request->outcome == &playback::drained);
    assert(notices == 32 && created == released);
    start_error = -1;
    request = std::make_shared<ManualPlayback>();
    token = sink.start_manual(16000, request);
    send(token);
    assert(request->outcome == &playback::start && notices == 33 && created == released);
}
