package org.offlineinterpreter.demo

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import org.offlineinterpreter.Interpreter
import org.offlineinterpreter.Microphone
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicLong

class MainActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private var microphone: Microphone? = null
    private var pendingSpeech: Boolean? = null
    @Volatile private var generation = 0
    private lateinit var text: TextView
    private val models get() = File(filesDir, "models").absolutePath

    private fun display(message: String, token: Int) {
        runOnUiThread { if (generation == token) text.text = message }
    }

    private fun event(token: Int, name: String, json: String) {
        when (name) {
            "subtitleUpsert" -> {
                val card = JSONObject(json).getJSONObject("card")
                display(card.optString("originalText") + "\n" + card.optString("translatedText", ""), token)
            }
            "outputMuted" -> display("耳机不可用，已静音", token)
            "captureError", "notice" -> display(json, token)
        }
    }

    private fun begin(mic: Boolean, speak: Boolean) {
        if (mic && checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingSpeech = speak
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
            return
        }
        pendingSpeech = null
        val token = ++generation
        display("加载模型中", token)
        worker.execute {
            releaseMic()
            if (token != generation) return@execute
            try {
                if (mic) {
                    val session = Microphone(this) { type, data -> event(token, type, data) }
                    microphone = session
                    session.start(models, "zh", speak)
                } else replay(token)
            } catch (error: Exception) {
                releaseMic()
                display(error.message ?: "加载失败", token)
            }
        }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code != 1) return
        val speak = pendingSpeech ?: return
        pendingSpeech = null
        if (results.firstOrNull() == PackageManager.PERMISSION_GRANTED) begin(true, speak)
        else text.text = "需要麦克风权限。仍可使用外部 PCM 回放。"
    }

    private fun replay(token: Int) {
        val received = AtomicLong()
        val listener = object : Interpreter.Listener {
            override fun onEvent(type: String, json: String) = event(token, type, json)
            override fun onAudio(subtitleId: Long, sampleRate: Int, pcm: ShortArray) { received.addAndGet(pcm.size.toLong()) }
        }
        Interpreter(listener).use { sdk ->
            sdk.load(models)
            sdk.start("zh")
            File(filesDir, "input.pcm").inputStream().buffered().use { stream ->
                while (token == generation) {
                    val buffer = ByteArray(1280)
                    val count = stream.read(buffer)
                    if (count < 0) break
                    val data = buffer.copyOf(count)
                    if (data.isEmpty()) break
                    require(data.size % 2 == 0)
                    val shorts = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
                    sdk.push(FloatArray(shorts.remaining()) { shorts.get() / 32768f })
                    Thread.sleep(40)
                }
            }
            if (token == generation) {
                sdk.finish()
                display("收到合成音频 $received 个采样点", token)
            }
        }
    }

    private fun releaseMic() {
        microphone?.close()
        microphone = null
    }

    private fun stop() {
        pendingSpeech = null
        generation++
        worker.execute { releaseMic() }
        text.text = "已停止"
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val layout = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun action(label: String, run: () -> Unit) {
            layout.addView(Button(this).apply { text = label; setOnClickListener { run() } })
        }
        action("麦克风听译") { begin(true, true) }
        action("仅字幕") { begin(true, false) }
        action("外部 PCM 回放") { begin(false, true) }
        action("停止") { stop() }
        text = TextView(this).apply { text = "请准备 files/models 和 files/input.pcm" }
        layout.addView(text)
        setContentView(layout)
    }

    override fun onStop() { stop(); super.onStop() }
    override fun onDestroy() { worker.shutdown(); super.onDestroy() }
}
