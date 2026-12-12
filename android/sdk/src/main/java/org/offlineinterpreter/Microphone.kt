package org.offlineinterpreter

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.*
import android.os.Handler
import android.os.Looper
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Owns capture and optional media playback. Caller owns permission and foreground lifecycle. */
class Microphone(context: Context, private val event: (String, String) -> Unit) : AutoCloseable {
    private val app = context.applicationContext
    private val manager = app.getSystemService(AudioManager::class.java)
    private data class AudioBlock(val epoch: Long, val pcm: ShortArray)
    private val queue = ArrayBlockingQueue<AudioBlock>(32)
    @Volatile private var epoch = 0L
    private val interpreter = Interpreter(object : Interpreter.Listener {
        override fun onEvent(type: String, json: String) = event(type, json)
        override fun onAudio(subtitleId: Long, sampleRate: Int, pcm: ShortArray) {
            val block = AudioBlock(epoch, pcm)
            if (playing && !paused && sampleRate == 16000 && !queue.offer(block)) event("backpressure", "true")
        }
    })
    @Volatile private var active = false
    @Volatile private var playing = false
    @Volatile private var paused = false
    private var closed = false
    private var recorder: AudioRecord? = null
    private var capture: Thread? = null
    private var playback: Thread? = null
    private var track: AudioTrack? = null
    private var routeId = -1
    private var focus: AudioFocusRequest? = null
    private val outputLock = Any()
    private val routes = object : AudioDeviceCallback() {
        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) {
            synchronized(outputLock) {
                if (removed.any { it.id == routeId }) muteLocked()
            }
        }
    }

    private fun AudioDeviceInfo.privateOutput() = type in setOf(
        AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
        AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLE_HEADSET,
        AudioDeviceInfo.TYPE_USB_HEADSET
    )

    private fun muteLocked(notify: Boolean = true) {
        if (!playing) return
        playing = false
        queue.clear()
        track?.pause()
        track?.flush()
        if (notify) event("outputMuted", "true")
    }

    private fun openOutput(): Boolean = synchronized(outputLock) {
        val device = manager.getDevices(AudioManager.GET_DEVICES_OUTPUTS).firstOrNull { it.privateOutput() }
            ?: return false
        val attrs = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN).setAudioAttributes(attrs)
            .setOnAudioFocusChangeListener { change ->
                if (change < 0) synchronized(outputLock) { muteLocked() }
            }.build()
        if (manager.requestAudioFocus(request) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) return false
        focus = request
        val format = AudioFormat.Builder().setSampleRate(16000).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build()
        val output = AudioTrack.Builder().setAudioAttributes(attrs).setAudioFormat(format)
            .setTransferMode(AudioTrack.MODE_STREAM).build()
        track = output
        if (!output.setPreferredDevice(device)) return false
        routeId = device.id
        manager.registerAudioDeviceCallback(routes, Handler(Looper.getMainLooper()))
        output.addOnRoutingChangedListener(AudioRouting.OnRoutingChangedListener {
            synchronized(outputLock) {
                if (track === output && output.routedDevice?.id != routeId) muteLocked()
            }
        }, Handler(Looper.getMainLooper()))
        output.play()
        playing = true
        playback = thread(name = "oi-playback") {
            while (playing) {
                val block = queue.poll(50, TimeUnit.MILLISECONDS) ?: continue
                val data = block.pcm
                var offset = 0
                while (playing && !paused && epoch == block.epoch && offset < data.size) {
                    val n = synchronized(outputLock) write@{
                        if (!playing) return@thread
                        if (paused || epoch != block.epoch) return@write 0
                        if (output.routedDevice?.id != routeId) {
                            muteLocked()
                            return@thread
                        }
                        output.write(data, offset, data.size - offset, AudioTrack.WRITE_NON_BLOCKING)
                    }
                    if (n < 0) { synchronized(outputLock) { muteLocked() }; break }
                    if (n == 0) Thread.sleep(5)
                    offset += n
                }
            }
        }
        true
    }

    fun start(directory: String, target: String = "zh", speak: Boolean = true,
              voiceprint: FloatArray? = null) = start(directory, target, speak, voiceprint) { true }

    /** Recheck the caller's foreground request after blocking model loads and before capture. */
    @Synchronized fun start(directory: String, target: String, speak: Boolean,
                            voiceprint: FloatArray?, stillRequested: () -> Boolean) {
        check(!closed && recorder == null)
        check(app.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
        try {
            check(stillRequested()) { "Capture cancelled" }
            val outputReady = speak && openOutput()
            if (speak && !outputReady) event("outputMuted", "true")
            interpreter.load(directory, outputReady)
            check(stillRequested()) { "Capture cancelled" }
            if (voiceprint != null) interpreter.enroll(voiceprint)
            val format = AudioFormat.Builder().setSampleRate(16000).setEncoding(AudioFormat.ENCODING_PCM_FLOAT)
                .setChannelMask(AudioFormat.CHANNEL_IN_MONO).build()
            val input = AudioRecord.Builder().setAudioSource(MediaRecorder.AudioSource.MIC)
                .setAudioFormat(format).setBufferSizeInBytes(16000).build()
            recorder = input
            val mic = manager.getDevices(AudioManager.GET_DEVICES_INPUTS)
                .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_MIC }
            if (mic != null) input.setPreferredDevice(mic)
            interpreter.start(target, voiceprint != null)
            check(stillRequested()) { "Capture cancelled" }
            input.startRecording()
            check(input.recordingState == AudioRecord.RECORDSTATE_RECORDING)
            paused = false
            active = true
            capture = thread(name = "oi-capture") {
                val buf = FloatArray(640)
                while (active) {
                    val beforeRead = epoch
                    val n = input.read(buf, 0, buf.size, AudioRecord.READ_BLOCKING)
                    if (!active) break
                    if (n <= 0) { event("captureError", n.toString()); break }
                    synchronized(interpreter) {
                        if (active && !paused && beforeRead == epoch)
                            interpreter.push(if (n == buf.size) buf else buf.copyOf(n))
                    }
                }
            }
        } catch (failure: Exception) {
            stop()
            throw failure
        }
    }

    @Synchronized fun pause(value: Boolean) {
        check(active)
        synchronized(interpreter) {
            if (paused == value) return
            interpreter.pause(value)
            epoch++
            paused = value
        }
        synchronized(outputLock) {
            if (!playing) return
            if (value) {
                track?.pause()
                track?.flush()
                queue.clear()
            } else track?.play()
        }
    }

    @Synchronized fun stop() {
        if (closed) return
        active = false
        synchronized(outputLock) { muteLocked(notify = false) }
        recorder?.let { if (it.recordingState == AudioRecord.RECORDSTATE_RECORDING) it.stop() }
        capture?.join()
        playback?.join()
        capture = null
        playback = null
        recorder?.release()
        recorder = null
        synchronized(outputLock) {
            if (routeId >= 0) manager.unregisterAudioDeviceCallback(routes)
            routeId = -1
            track?.release()
            track = null
            focus?.let { manager.abandonAudioFocusRequest(it) }
            focus = null
            queue.clear()
        }
        interpreter.stop()
    }

    @Synchronized override fun close() {
        if (closed) return
        stop()
        interpreter.close()
        closed = true
    }
}
