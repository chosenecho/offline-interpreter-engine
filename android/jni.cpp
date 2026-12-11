#include <jni.h>
#include <memory>
#include <string>
#include <vector>
#include "offline_interpreter.h"

namespace {
struct Bridge {
    JavaVM* vm = nullptr;
    jobject listener = nullptr;
    jmethodID event = nullptr;
    jmethodID audio = nullptr;
    oi_session* session = nullptr;

    template<typename F> void deliver(F fn) {
        JNIEnv* env = nullptr;
        const bool detach = vm->GetEnv(reinterpret_cast<void**>(&env), JNI_VERSION_1_6) == JNI_EDETACHED;
        if (detach && vm->AttachCurrentThread(&env, nullptr) != JNI_OK) return;
        if (!env) return;
        if (env->PushLocalFrame(8) == JNI_OK) {
            fn(env);
            env->PopLocalFrame(nullptr);
        }
        // A Java exception cannot propagate through a native scheduler worker.
        if (env->ExceptionCheck()) env->ExceptionClear();
        if (detach) vm->DetachCurrentThread();
    }
};

void event(void* ctx, const char* name, const char* json) {
    auto* b = static_cast<Bridge*>(ctx);
    b->deliver([&](JNIEnv* env) {
        // JSON is standard UTF-8. NewStringUTF expects modified UTF-8.
        const auto n = static_cast<jsize>(std::char_traits<char>::length(json));
        auto data = env->NewByteArray(n);
        if (!data) return;
        env->SetByteArrayRegion(data, 0, n, reinterpret_cast<const jbyte*>(json));
        env->CallVoidMethod(b->listener, b->event, env->NewStringUTF(name), data);
    });
}

void audio(void* ctx, int64_t id, int hz, const int16_t* pcm, size_t n) {
    auto* b = static_cast<Bridge*>(ctx);
    b->deliver([&](JNIEnv* env) {
        auto data = env->NewShortArray(static_cast<jsize>(n));
        if (!data) return;
        env->SetShortArrayRegion(data, 0, static_cast<jsize>(n), pcm);
        env->CallVoidMethod(b->listener, b->audio, static_cast<jlong>(id), hz, data);
    });
}
} // namespace

extern "C" JNIEXPORT jlong JNICALL Java_org_offlineinterpreter_Interpreter_create(JNIEnv* e, jobject self) {
    auto b = std::make_unique<Bridge>();
    auto klass = e->GetObjectClass(self);
    b->event = e->GetMethodID(klass, "onNativeEvent", "(Ljava/lang/String;[B)V");
    b->audio = e->GetMethodID(klass, "onNativeAudio", "(JI[S)V");
    if (!b->event || !b->audio || e->GetJavaVM(&b->vm) != JNI_OK) return 0;
    b->listener = e->NewGlobalRef(self);
    if (!b->listener) return 0;
    b->session = oi_create({b.get(), event, audio});
    if (!b->session) { e->DeleteGlobalRef(b->listener); return 0; }
    return reinterpret_cast<jlong>(b.release());
}

extern "C" JNIEXPORT jint JNICALL Java_org_offlineinterpreter_Interpreter_control(
    JNIEnv* e, jobject, jlong handle, jint op, jbyteArray arg, jboolean flag) {
    auto* b = reinterpret_cast<Bridge*>(handle);
    if (!b) return OI_INVALID_STATE;
    std::string text;
    if (arg) {
        text.resize(e->GetArrayLength(arg));
        e->GetByteArrayRegion(arg, 0, text.size(), reinterpret_cast<jbyte*>(text.data()));
    }
    switch (op) {
        case 0: return oi_load(b->session, text.c_str(), flag);
        case 1: return oi_start(b->session, text.c_str(), flag);
        case 2: return oi_pause(b->session, flag);
        case 3: return oi_finish(b->session);
        case 4: return oi_stop(b->session);
        case 5:
            oi_destroy(b->session);
            e->DeleteGlobalRef(b->listener);
            delete b;
            return OI_OK;
        default: return OI_INVALID_ARGUMENT;
    }
}

extern "C" JNIEXPORT jint JNICALL Java_org_offlineinterpreter_Interpreter_feed(
    JNIEnv* e, jobject, jlong handle, jfloatArray input, jboolean enroll) {
    auto* b = reinterpret_cast<Bridge*>(handle);
    if (!b || !input) return OI_INVALID_ARGUMENT;
    const jsize n = e->GetArrayLength(input);
    if (n <= 0 || n > (enroll ? 480000 : 16000)) return OI_INVALID_ARGUMENT;
    std::vector<float> samples(n);
    e->GetFloatArrayRegion(input, 0, n, samples.data());
    return enroll ? oi_enroll(b->session, samples.data(), n) : oi_push(b->session, samples.data(), n);
}
