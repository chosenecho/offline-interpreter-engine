package org.offlineinterpreter

internal object ArmProbe {
    external fun supported(): Boolean
}

/** Serialize operations on a worker thread. Listeners run on native threads and must return promptly. */
class Interpreter(private val listener: Listener) : AutoCloseable {
    interface Listener {
        fun onEvent(type: String, json: String)
        fun onAudio(subtitleId: Long, sampleRate: Int, pcm: ShortArray)
    }

    companion object {
        /** The JNI library loaded for this process. Does not imply every op uses a fast kernel. */
        val nativeVariant: String

        init {
            System.loadLibrary("onnxruntime")
            nativeVariant = selectNative(BuildConfig.ADAPTIVE_ARM, System::loadLibrary) { ArmProbe.supported() }
        }
    }

    private external fun create(): Long
    private external fun feed(handle: Long, samples: FloatArray, enroll: Boolean): Int
    private external fun control(handle: Long, op: Int, text: ByteArray?, flag: Boolean): Int
    private var handle = create().also { check(it != 0L) }

    private fun onNativeEvent(type: String, data: ByteArray) = listener.onEvent(type, data.decodeToString())
    private fun onNativeAudio(id: Long, hz: Int, pcm: ShortArray) = listener.onAudio(id, hz, pcm)

    class Failure(val code: Int) : IllegalStateException(when (code) {
        1 -> "Invalid audio samples or interpreter configuration"
        2 -> "Operation unavailable in the current session state"
        3 -> "Cannot load local models. Check the model directory and manifest checksums."
        4 -> "Speaker enrollment failed. Use clear speech from one person."
        else -> "Offline Interpreter internal error ($code)"
    })

    private fun result(code: Int) {
        if (code != 0) throw Failure(code)
    }

    @Synchronized fun load(directory: String, tts: Boolean = true) =
        result(control(handle, 0, directory.encodeToByteArray(), tts))
    @Synchronized fun enroll(pcm: FloatArray) = result(feed(handle, pcm, true))
    @Synchronized fun start(target: String, filterSelf: Boolean = true) =
        result(control(handle, 1, target.encodeToByteArray(), filterSelf))
    @Synchronized fun pause(paused: Boolean) = result(control(handle, 2, null, paused))
    @Synchronized fun push(pcm: FloatArray) = result(feed(handle, pcm, false))
    @Synchronized fun finish() = result(control(handle, 3, null, false))
    @Synchronized fun stop() = result(control(handle, 4, null, false))
    @Synchronized override fun close() {
        if (handle == 0L) return
        result(control(handle, 5, null, false))
        handle = 0
    }
}
