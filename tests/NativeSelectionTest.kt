package org.offlineinterpreter

// Host JVM smoke test. No model, native library or Android runtime required.
fun main() {
    val base = "offline_interpreter_jni"
    val probe = "offline_arm_probe"
    val fast = "offline_interpreter_kleidi"
    fun verify(adaptive: Boolean, capable: Boolean, missing: String?, vararg expected: String) {
        val calls = mutableListOf<String>()
        val variant = selectNative(adaptive, {
            calls.add(it)
            if (missing == it) throw UnsatisfiedLinkError(it)
        }) {
            check(calls == listOf(probe))
            capable
        }
        check(calls == expected.toList())
        check(variant == if (expected.last() == fast) "kleidi" else "portable")
    }
    verify(false, true, null, base)
    verify(true, false, null, probe, base)
    verify(true, true, null, probe, fast)
    verify(true, true, probe, probe, base)
    verify(true, true, fast, probe, fast, base)
    check(runCatching { verify(true, false, base, probe, base) }.exceptionOrNull() is UnsatisfiedLinkError)
}
