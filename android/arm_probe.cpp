#include <jni.h>
#include <sys/auxv.h>
#include "../harmony/sdk/src/main/cpp/arm_dispatch.h"

extern "C" JNIEXPORT jboolean JNICALL
Java_org_offlineinterpreter_ArmProbe_supported(JNIEnv*, jobject) {
    return offline_ai::supports_kleidi(getauxval(AT_HWCAP), getauxval(AT_HWCAP2));
}
