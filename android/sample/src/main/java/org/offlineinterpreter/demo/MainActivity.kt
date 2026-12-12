package org.offlineinterpreter.demo

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Bundle
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.widget.Button
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.ScrollView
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
    private lateinit var output: TextView
    private lateinit var english: CheckBox
    private lateinit var filter: CheckBox
    private lateinit var pauseButton: Button
    private var paused = false
    private val models get() = File(filesDir, "models").absolutePath

    private fun display(message: String, token: Int) {
        runOnUiThread { if (generation == token) text.text = message }
    }

    private fun event(token: Int, name: String, json: String) {
        when (name) {
            "subtitleUpsert" -> {
                val card = JSONObject(json).getJSONObject("card")
                val speaker = if (card.isNull("speakerId")) "" else "说话人 ${card.getString("speakerId")}\n"
                display(speaker + card.optString("originalText") + "\n" + card.optString("translatedText", ""), token)
            }
            "outputMuted" -> runOnUiThread {
                if (generation == token) output.text = "播报中断，请检查耳机和媒体输出"
            }
            "captureError", "notice" -> display(json, token)
        }
    }

    private fun enrollment(): FloatArray {
        val file = File(filesDir, "self.pcm")
        val length = file.length()
        require(length in 32000L..960000L && length % 2 == 0L) {
            "files/self.pcm 需要 1 至 30 秒的单声道 16 kHz PCM16"
        }
        val bytes = ByteArray(length.toInt())
        java.io.DataInputStream(file.inputStream()).use { it.readFully(bytes) }
        val samples = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
        return FloatArray(samples.remaining()) { samples.get() / 32768f }
    }

    private fun begin(mic: Boolean, speak: Boolean) {
        if (mic && checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingSpeech = speak
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
            return
        }
        pendingSpeech = null
        val token = ++generation
        val target = if (english.isChecked) "en" else "zh"
        val filterSelf = filter.isChecked
        output.text = ""
        pauseButton.isEnabled = false
        pauseButton.text = "暂停听译"
        display("加载模型中", token)
        worker.execute {
            releaseMic()
            if (token != generation) return@execute
            try {
                val profile = if (filterSelf) enrollment() else null
                if (mic) {
                    val session = Microphone(this) { type, data -> event(token, type, data) }
                    microphone = session
                    session.start(models, target, speak, profile) { generation == token }
                    if (generation != token) { releaseMic(); return@execute }
                    paused = false
                    runOnUiThread {
                        if (generation == token) {
                            pauseButton.isEnabled = true
                            text.text = "正在听译"
                        }
                    }
                } else replay(token, target, profile)
            } catch (error: Exception) {
                releaseMic()
                display(when ((error as? Interpreter.Failure)?.code) {
                    1 -> "请检查输入音频和目标语言"
                    2 -> "当前会话状态不支持此操作，请停止后重试"
                    3 -> "模型加载失败，请检查 files/models 目录和模型文件校验值"
                    4 -> "声纹注册失败，请使用清晰的单人语音"
                    else -> error.message ?: "加载失败"
                }, token)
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

    private fun replay(token: Int, target: String, profile: FloatArray?) {
        val received = AtomicLong()
        val listener = object : Interpreter.Listener {
            override fun onEvent(type: String, json: String) = event(token, type, json)
            override fun onAudio(subtitleId: Long, sampleRate: Int, pcm: ShortArray) { received.addAndGet(pcm.size.toLong()) }
        }
        Interpreter(listener).use { sdk ->
            sdk.load(models)
            if (generation != token) return
            if (profile != null) sdk.enroll(profile)
            sdk.start(target, profile != null)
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

    private fun togglePause() {
        val token = generation
        pauseButton.isEnabled = false
        worker.execute {
            if (token != generation) return@execute
            val session = microphone ?: return@execute
            try {
                session.pause(!paused)
                paused = !paused
                val label = if (paused) "恢复听译" else "暂停听译"
                runOnUiThread {
                    if (generation == token) {
                        pauseButton.text = label
                        pauseButton.isEnabled = true
                    }
                }
            } catch (error: Exception) {
                releaseMic()
                display(error.message ?: "切换暂停状态失败", token)
            }
        }
    }

    private fun stop() {
        pendingSpeech = null
        generation++
        pauseButton.isEnabled = false
        output.text = ""
        worker.execute { releaseMic() }
        text.text = "已停止"
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val margin = (20 * resources.displayMetrics.density).toInt()
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(margin, margin, margin, margin)
        }
        fun heading(label: String, size: Float) {
            layout.addView(TextView(this).apply {
                text = label
                textSize = size
                setTextColor(0xff18344a.toInt())
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setPadding(0, margin / 2, 0, margin / 3)
            })
        }
        heading("离线同传", 26f)
        fun action(label: String, run: () -> Unit) {
            layout.addView(Button(this).apply { text = label; setOnClickListener { run() } })
        }
        english = CheckBox(this).apply { text = "译成英语（默认中文）" }
        filter = CheckBox(this).apply { text = "本人过滤（需要 files/self.pcm）" }
        layout.addView(english)
        layout.addView(filter)
        heading("开始会话", 17f)
        action("麦克风听译") { begin(true, true) }
        action("仅字幕") { begin(true, false) }
        action("外部 PCM 回放") { begin(false, true) }
        pauseButton = Button(this).apply {
            text = "暂停听译"
            isEnabled = false
            setOnClickListener { togglePause() }
        }
        layout.addView(pauseButton)
        action("停止") { stop() }
        heading("字幕与状态", 17f)
        output = TextView(this)
        layout.addView(output)
        text = TextView(this).apply {
            textSize = 16f
            text = "请将模型放入 files/models。外部回放还需要 files/input.pcm。"
        }
        layout.addView(text)
        val content = ScrollView(this).apply {
            setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
            addView(layout)
        }
        setContentView(content)
        val lightBars = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
            WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
        window.insetsController?.setSystemBarsAppearance(lightBars, lightBars)
    }

    override fun onStop() { stop(); super.onStop() }
    override fun onDestroy() { worker.shutdown(); super.onDestroy() }
}
