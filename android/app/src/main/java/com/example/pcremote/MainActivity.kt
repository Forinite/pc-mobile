package com.example.pcremote

import android.app.Activity
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.util.Log
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/** Whole app in one file, no libraries: paste the pairing string from the PC app, type text, send. */
class MainActivity : Activity() {
    private class Item(val id: Long, val text: String, var received: Boolean = false)

    private val items = mutableListOf<Item>()          // touched on the UI thread only
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var pairStatus: TextView
    private lateinit var logView: TextView
    private lateinit var input: EditText
    private var baseUrl = ""
    private var apiKey = ""
    private var room = ""

    // Every 2 s, ask the server whether the PC has acknowledged our unconfirmed messages.
    private val statusPoller = object : Runnable {
        override fun run() {
            val pending = items.filter { !it.received }.map { it.id }
            if (pending.isNotEmpty() && room.isNotEmpty()) thread { checkStatuses(pending) }
            ui.postDelayed(this, 2000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (16 * resources.displayMetrics.density).toInt()
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad, pad, pad) }

        fun label(t: String, size: Float = 14f) = TextView(this).apply { text = t; textSize = size }

        root.addView(label("PC Remote", 24f))
        pairStatus = label("")
        root.addView(pairStatus)

        val pairInput = EditText(this).apply {
            hint = "Paste the pairing string from the PC app"
            minLines = 2
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        root.addView(pairInput)
        root.addView(Button(this).apply {
            text = "Save pairing"
            setOnClickListener {
                if (applyPairing(pairInput.text.toString())) {
                    getSharedPreferences("pc_remote", MODE_PRIVATE).edit()
                        .putString("pairing", pairInput.text.toString().trim()).apply()
                    pairInput.setText("")
                    updatePairStatus()
                } else toast("That is not a valid pairing string.")
            }
        })

        root.addView(label("Message to send", 16f))
        input = EditText(this).apply {
            hint = "Type any text"
            minLines = 3
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        root.addView(input)
        root.addView(Button(this).apply { text = "Send"; setOnClickListener { send(input.text.toString(), true) } })

        val quick = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        for (preset in listOf("screenshot", "volume:50", "display:info")) {
            quick.addView(Button(this).apply {
                text = preset
                isAllCaps = false
                setOnClickListener { send(preset, false) }
            }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        root.addView(quick)
        root.addView(label("These only send text. The PC does not act on it yet.", 12f))

        root.addView(label("Sent messages", 16f))
        logView = label("")
        root.addView(logView)
        setContentView(ScrollView(this).apply { addView(root) })

        getSharedPreferences("pc_remote", MODE_PRIVATE).getString("pairing", "")?.let { applyPairing(it) }
        updatePairStatus()
        render()
    }

    override fun onResume() { super.onResume(); ui.post(statusPoller) }
    override fun onPause() { super.onPause(); ui.removeCallbacks(statusPoller) }

    private fun applyPairing(raw: String): Boolean {
        val p = raw.trim().split("|")
        if (p.size != 3 || !p[0].startsWith("https://") || p[1].isBlank() || p[2].length < 12) return false
        baseUrl = p[0].trimEnd('/'); apiKey = p[1]; room = p[2]
        return true
    }

    private fun updatePairStatus() {
        pairStatus.text = if (room.isEmpty()) "Not paired" else "Paired (code ending ${room.takeLast(4)})"
    }

    private fun send(text: String, clearOnSuccess: Boolean) {
        if (text.isBlank()) { toast("Type something first."); return }
        if (room.isEmpty()) { toast("Pair with the PC first."); return }
        val r = room
        thread {
            try {
                val id = rpc("send_message", JSONObject().put("p_room", r).put("p_body", text)).trim().toLong()
                runOnUiThread {
                    items.add(0, Item(id, text))
                    if (clearOnSuccess) input.setText("")
                    render()
                }
            } catch (e: Exception) {
                Log.w(TAG, "send failed", e)
                runOnUiThread { toast("Send failed: ${e.message}") }   // message stays in the box so you can retry
            }
        }
    }

    private fun checkStatuses(ids: List<Long>) {
        val r = room
        for (id in ids) {
            try {
                val done = rpc("message_status", JSONObject().put("p_room", r).put("p_id", id)).trim() == "true"
                if (done) runOnUiThread { items.firstOrNull { it.id == id }?.received = true; render() }
            } catch (e: Exception) {
                Log.w(TAG, "status check failed: ${e.message}")        // retried on the next tick
                break
            }
        }
    }

    private fun render() {
        logView.text = if (items.isEmpty()) "Nothing sent yet." else items.take(30).joinToString("\n\n") {
            (if (it.received) "✔✔ Received by PC" else "✔ Sent, waiting for PC") + "  #${it.id}\n" + it.text
        }
    }

    /** POST to a Supabase SQL function. Call from a background thread only. */
    private fun rpc(fn: String, body: JSONObject): String {
        val conn = URL("$baseUrl/rest/v1/rpc/$fn").openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 10000
            conn.readTimeout = 10000
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("apikey", apiKey)
            if (apiKey.startsWith("eyJ")) conn.setRequestProperty("Authorization", "Bearer $apiKey")
            conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
            if (code !in 200..299) throw IOException("HTTP $code: ${text.take(150)}")
            return text
        } finally {
            conn.disconnect()
        }
    }

    private fun toast(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_LONG).show()

    private companion object { const val TAG = "PCRemote" }
}
