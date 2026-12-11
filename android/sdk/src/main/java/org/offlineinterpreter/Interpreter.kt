package org.offlineinterpreter

/** Serialize operations on a worker thread. Listeners run on native threads and must return promptly. */
class Interpreter(private val listener: Listener) : AutoCloseable {
    interface Listener {
        fun onEvent(type: String, json: String)
        fun onAudio(subtitleId: Long, sampleRate: Int, pcm: ShortArray)
    }

    companion object {
        init {
            System.loadLibrary("onnxruntime")
            System.loadLibrary("offline_interpreter_jni")
        }
    }

    private external fun create(): Long
    private external fun feed(handle: Long, samples: FloatArray, enroll: Boolean): Int
    private external fun control(handle: Long, op: Int, text: ByteArray?, flag: Boolean): Int
    private var handle = create().also { check(it != 0L) }

    private fun onNativeEvent(type: String, data: ByteArray) = listener.onEvent(type, data.decodeToString())
    private fun onNativeAudio(id: Long, hz: Int, pcm: ShortArray) = listener.onAudio(id, hz, pcm)

    private fun result(code: Int) = check(code == 0) { "Offline Interpreter error $code" }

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
