#ifndef OFFLINE_INTERPRETER_H
#define OFFLINE_INTERPRETER_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct oi_session oi_session;
typedef enum {
    OI_OK = 0, OI_INVALID_ARGUMENT = 1, OI_INVALID_STATE = 2,
    OI_MODEL_ERROR = 3, OI_ENROLLMENT_ERROR = 4, OI_INTERNAL_ERROR = 5
} oi_result;

/* Callback memory is borrowed until return. Copy to a bounded queue if needed.
 * Callbacks may run concurrently. Do not call the SDK from a callback. */
typedef void (*oi_event_fn)(void* context, const char* type, const char* json_utf8);
typedef void (*oi_audio_fn)(void* context, int64_t subtitle_id, int sample_rate_hz,
                            const int16_t* mono_pcm, size_t samples);
typedef struct {
    void* context;
    oi_event_fn event;
    oi_audio_fn audio;
} oi_callbacks;

/* Serialize all calls on one control thread per handle. Keep context alive
 * through destroy. Call start after successful load. An audio callback is
 * required only for speech output. No audio device is opened. */
oi_session* oi_create(oi_callbacks callbacks);
oi_result oi_load(oi_session* session, const char* model_dir, int enable_tts);
oi_result oi_enroll(oi_session* session, const float* pcm, size_t samples);
oi_result oi_start(oi_session* session, const char* target_lang, int filter_self);
oi_result oi_pause(oi_session* session, int paused);
/* 16 kHz mono, finite samples in [-1, 1], in capture order and at capture pace. */
oi_result oi_push(oi_session* session, const float* pcm, size_t samples);
/* finish flushes pending speech and waits for audio. stop cancels pending work.
 * No callbacks from this run after either function returns. */
oi_result oi_finish(oi_session* session);
oi_result oi_stop(oi_session* session);
void oi_destroy(oi_session* session);

#ifdef __cplusplus
}
#endif
#endif
