package org.offlineinterpreter

internal fun selectNative(adaptive: Boolean, load: (String) -> Unit, supports: () -> Boolean): String {
    if (adaptive) {
        try {
            load("offline_arm_probe")
            if (supports()) {
                load("offline_interpreter_kleidi")
                return "kleidi"
            }
        } catch (_: UnsatisfiedLinkError) {
            // A missing probe or optional library must not disable the portable engine.
        }
    }
    load("offline_interpreter_jni")
    return "portable"
}
