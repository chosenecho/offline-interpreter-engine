// Included inside the bridge namespace. External PCM sessions use the same C SDK as Android.
struct AudioChunk {
    int64_t id;
    int hz;
    std::vector<int16_t> pcm;
};

void deliver_chunk(napi_env env, napi_value fn, void*, void* raw) {
    std::unique_ptr<AudioChunk> chunk(static_cast<AudioChunk*>(raw));
    if (!env || !fn || !chunk) return;
    napi_value args[3], ab, ret;
    void* data = nullptr;
    size_t bytes = chunk->pcm.size() * sizeof(int16_t);
    napi_create_int64(env, chunk->id, &args[0]);
    napi_create_int32(env, chunk->hz, &args[1]);
    if (napi_create_arraybuffer(env, bytes, &data, &ab) != napi_ok) return;
    std::memcpy(data, chunk->pcm.data(), bytes);
    napi_create_typedarray(env, napi_int16_array, chunk->pcm.size(), ab, 0, &args[2]);
    napi_call_function(env, js_undef(env), fn, 3, args, &ret);
}

struct PcmHandle {
    std::mutex control;
    napi_threadsafe_function events = nullptr, audio = nullptr;
    oi_session* sdk = nullptr;
    ~PcmHandle() {
        oi_destroy(sdk);
        if (events) napi_release_threadsafe_function(events, napi_tsfn_abort);
        if (audio) napi_release_threadsafe_function(audio, napi_tsfn_abort);
    }
};

HandleRegistry<PcmHandle> pcm_handles;

void forward_event(void* ptr, const char* type, const char* json) {
    auto* h = static_cast<PcmHandle*>(ptr);
    auto* copy = new offline_ai::SessionEvent{type, json};
    if (napi_call_threadsafe_function(h->events, copy, napi_tsfn_nonblocking) != napi_ok) delete copy;
}

void forward_chunk(void* ptr, int64_t id, int hz, const int16_t* pcm, size_t n) {
    auto* h = static_cast<PcmHandle*>(ptr);
    auto* chunk = new AudioChunk{id, hz, std::vector<int16_t>(pcm, pcm + n)};
    if (napi_call_threadsafe_function(h->audio, chunk, napi_tsfn_nonblocking) != napi_ok) {
        delete chunk;
        forward_event(ptr, "backpressure", "true");
    }
}

napi_value PcmCreate(napi_env e, napi_callback_info info) {
    size_t n = 2;
    napi_value a[2] = {}, result;
    napi_get_cb_info(e, info, &n, a, nullptr, nullptr);
    auto h = std::make_shared<PcmHandle>();
    h->events = make_tsfn(e, a[0], "PcmEvent", call_js_session_event_cb);
    h->audio = make_tsfn(e, a[1], "PcmAudio", deliver_chunk, 32);
    if (h->events && h->audio) h->sdk = oi_create({h.get(), forward_event, forward_chunk});
    napi_create_int64(e, h->sdk ? pcm_handles.insert(h) : 0, &result);
    return result;
}

napi_value PcmControl(napi_env e, napi_callback_info info) {
    size_t n = 0;
    napi_value a[4] = {};
    auto h = pcm_handles.get(read_handle(e, info, 4, a, n));
    std::string op = n >= 2 ? read_str(e, a[1]) : "";
    std::string text = n >= 3 ? read_str(e, a[2]) : "";
    bool flag = false;
    if (n >= 4) napi_get_value_bool(e, a[3], &flag);
    return submit_scheduled<bool>(e, InferenceScheduler::Lane::Io, InferenceScheduler::Priority::Normal,
        "PcmControl", nullptr, [h, op, text, flag](const InferenceScheduler::TaskContext& ctx, napi_threadsafe_function) {
            if (!h || ctx.cancelled) return false;
            std::lock_guard<std::mutex> lock(h->control);
            if (op == "load") return oi_load(h->sdk, text.c_str(), flag) == OI_OK;
            if (op == "start") return oi_start(h->sdk, text.c_str(), flag) == OI_OK;
            if (op == "pause") return oi_pause(h->sdk, flag) == OI_OK;
            if (op == "finish") return oi_finish(h->sdk) == OI_OK;
            if (op == "stop") return oi_stop(h->sdk) == OI_OK;
            return false;
        }, js_bool);
}

napi_value PcmPush(napi_env e, napi_callback_info info) {
    size_t n = 0;
    napi_value a[3] = {};
    auto h = pcm_handles.get(read_handle(e, info, 3, a, n));
    std::vector<float> pcm;
    if (!h || n < 2 || !read_typedarray<float>(e, a[1], napi_float32_array, pcm)) return js_bool(e, false);
    bool enroll = false;
    if (n >= 3) napi_get_value_bool(e, a[2], &enroll);
    std::unique_lock<std::mutex> lock(h->control, std::try_to_lock);
    if (!lock) return js_bool(e, false);
    return js_bool(e, (enroll ? oi_enroll : oi_push)(h->sdk, pcm.data(), pcm.size()) == OI_OK);
}

napi_value PcmRelease(napi_env e, napi_callback_info info) {
    size_t n = 0;
    napi_value a[1] = {};
    pcm_handles.erase(read_handle(e, info, 1, a, n));
    return js_undef(e);
}
