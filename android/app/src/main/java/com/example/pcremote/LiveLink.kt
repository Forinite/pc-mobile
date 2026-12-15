package com.example.pcremote

import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.IOException
import java.io.OutputStream
import java.net.Socket
import java.net.URI
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.LinkedBlockingDeque
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLSocketFactory
import kotlin.concurrent.thread

/**
 * The fast "live" connection to the PC: Supabase Realtime (Phoenix channels over a WebSocket), no library needed.
 * Both ends join the same private-looking topic ([topicFor]: a hash of the secret room code), and everything is a small
 * broadcast message. Used for the live picture and for commands that arrive at once instead of within ~2 seconds.
 * The older database path ("Classic") is untouched and is what the app falls back to whenever this one is not up.
 *
 * Protocol (same as the PC's rtws.py / rcproto.py): join `realtime:<topic>`, heartbeat on topic "phoenix" every 25 s,
 * outgoing `{"event":"broadcast","payload":{"type":"broadcast","event":X,"payload":{...}}}`.
 */
class LiveLink(
    private val wsUrl: String,
    private val topicName: String,
    private val onMessage: (event: String, payload: JSONObject) -> Unit,
    private val onState: (state: String) -> Unit,
) {
    @Volatile var state = "closed"                       // closed | connecting | joined
        private set
    @Volatile private var stopped = true
    @Volatile private var socket: Socket? = null
    private var worker: Thread? = null
    private var writer: Thread? = null
    private val outbox = LinkedBlockingDeque<Pair<String?, String>>()      // (latest-wins key, frame text)
    private var ref = 0

    fun start() {
        if (!stopped) return
        stopped = false
        worker = thread(name = "live-link", isDaemon = true) { runLoop() }
    }

    fun stop() {
        stopped = true
        outbox.clear()
        try { socket?.close() } catch (_: Exception) {}
        worker?.interrupt()
        setState("closed")
    }

    /** Queue a broadcast. [latestKey]: a newer message with the same key replaces an older one that has not left yet (mouse moves, pings). */
    fun send(event: String, payload: JSONObject, latestKey: String? = null): Boolean {
        if (state != "joined") return false
        val msg = envelope("realtime:$topicName", "broadcast", JSONObject().put("type", "broadcast").put("event", event).put("payload", payload))
        if (latestKey != null) outbox.removeIf { it.first == latestKey }
        while (outbox.size > MAX_QUEUE) outbox.pollFirst()
        outbox.addLast(Pair(latestKey, msg))
        return true
    }

    private fun setState(s: String) {
        if (state == s) return
        state = s
        try { onState(s) } catch (_: Exception) {}
    }

    private fun envelope(topic: String, event: String, payload: JSONObject): String {
        ref++
        return JSONObject().put("topic", topic).put("event", event).put("payload", payload).put("ref", ref.toString()).toString()
    }

    // ------------------------------------------------------------------ connection loop (reconnects by itself)
    private fun runLoop() {
        var wait = 1000L
        while (!stopped) {
            val opened = System.currentTimeMillis()
            try {
                setState("connecting")
                session()
            } catch (e: Exception) {
                // fall through to the retry below
            }
            try { socket?.close() } catch (_: Exception) {}
            if (stopped) break
            setState("connecting")
            if (System.currentTimeMillis() - opened > 20_000) wait = 1000L           // it had been working: retry quickly
            try { Thread.sleep(wait) } catch (_: InterruptedException) { break }
            wait = minOf(15_000L, wait * 2)
        }
        setState("closed")
    }

    private fun session() {
        val uri = URI(wsUrl)
        val secure = uri.scheme == "wss"
        val port = if (uri.port > 0) uri.port else if (secure) 443 else 80
        val sock: Socket = if (secure) SSLSocketFactory.getDefault().createSocket(uri.host, port) else Socket(uri.host, port)
        sock.tcpNoDelay = true
        sock.soTimeout = 40_000
        socket = sock
        val out = sock.getOutputStream()
        val inp = BufferedInputStream(sock.getInputStream())
        handshake(uri, out, inp)
        // the writer thread: the only one that writes frames after the handshake
        writer = thread(name = "live-link-write", isDaemon = true) {
            try {
                var nextBeat = System.currentTimeMillis() + HEARTBEAT_MS
                while (!stopped && !sock.isClosed) {
                    val item = outbox.pollFirst(500, TimeUnit.MILLISECONDS)
                    if (item != null) writeFrame(out, 0x1, item.second.toByteArray(Charsets.UTF_8))
                    val now = System.currentTimeMillis()
                    if (now >= nextBeat) {
                        nextBeat = now + HEARTBEAT_MS
                        writeFrame(out, 0x1, envelope("phoenix", "heartbeat", JSONObject()).toByteArray(Charsets.UTF_8))
                    }
                }
            } catch (_: Exception) {
                try { sock.close() } catch (_: Exception) {}
            }
        }
        // join the channel
        writeFrame(out, 0x1, envelope("realtime:$topicName", "phx_join", JSONObject()
            .put("config", JSONObject()
                .put("broadcast", JSONObject().put("self", false).put("ack", false))
                .put("presence", JSONObject().put("key", ""))
                .put("private", false))).toByteArray(Charsets.UTF_8))
        while (!stopped) {
            val (op, data) = readFrame(inp, out) ?: break
            if (op != 0x1) continue
            val msg = try { JSONObject(String(data, Charsets.UTF_8)) } catch (_: Exception) { continue }
            when (msg.optString("event")) {
                "phx_reply" -> {
                    val topic = msg.optString("topic")
                    val status = msg.optJSONObject("payload")?.optString("status") ?: ""
                    if (topic == "realtime:$topicName") {
                        if (status == "ok") setState("joined") else throw IOException("join refused: $status")
                    }
                }
                "phx_error", "phx_close" -> throw IOException("channel closed by the server")
                "broadcast" -> {
                    val p = msg.optJSONObject("payload") ?: continue
                    val ev = p.optString("event")
                    val inner = p.optJSONObject("payload") ?: JSONObject()
                    if (ev.isNotEmpty()) try { onMessage(ev, inner) } catch (_: Exception) {}
                }
            }
        }
    }

    // ------------------------------------------------------------------ minimal RFC 6455 client
    private fun handshake(uri: URI, out: OutputStream, inp: BufferedInputStream) {
        val keyBytes = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val key = b64(keyBytes)
        val path = (if (uri.rawPath.isNullOrEmpty()) "/" else uri.rawPath) + (if (uri.rawQuery != null) "?" + uri.rawQuery else "")
        val host = uri.host + (if (uri.port > 0) ":" + uri.port else "")
        val req = "GET $path HTTP/1.1\r\nHost: $host\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
            "Sec-WebSocket-Key: $key\r\nSec-WebSocket-Version: 13\r\n\r\n"
        out.write(req.toByteArray(Charsets.US_ASCII)); out.flush()
        val head = StringBuilder()
        while (!head.endsWith("\r\n\r\n")) {
            val b = inp.read()
            if (b < 0) throw IOException("closed during the handshake")
            head.append(b.toChar())
            if (head.length > 8192) throw IOException("handshake answer too long")
        }
        if (!head.startsWith("HTTP/1.1 101")) throw IOException("server refused the upgrade: " + head.lineSequence().first())
        val expect = b64(MessageDigest.getInstance("SHA-1").digest((key + GUID).toByteArray(Charsets.US_ASCII)))
        if (!head.contains(expect)) throw IOException("bad Sec-WebSocket-Accept")
    }

    private val writeLock = Any()

    private fun writeFrame(out: OutputStream, opcode: Int, data: ByteArray) {
        val mask = ByteArray(4).also { rnd.nextBytes(it) }
        val n = data.size
        val head = java.io.ByteArrayOutputStream(14)
        head.write(0x80 or opcode)
        when {
            n < 126 -> head.write(0x80 or n)
            n < 65536 -> { head.write(0x80 or 126); head.write(n shr 8); head.write(n and 0xFF) }
            else -> { head.write(0x80 or 127); for (i in 7 downTo 0) head.write(((n.toLong() shr (8 * i)) and 0xFF).toInt()) }
        }
        head.write(mask)
        val body = ByteArray(n) { (data[it].toInt() xor mask[it and 3].toInt()).toByte() }
        synchronized(writeLock) { out.write(head.toByteArray()); out.write(body); out.flush() }
    }

    private fun readExact(inp: BufferedInputStream, n: Int): ByteArray {
        val buf = ByteArray(n)
        var got = 0
        while (got < n) {
            val r = inp.read(buf, got, n - got)
            if (r < 0) throw IOException("connection closed")
            got += r
        }
        return buf
    }

    /** Next complete text/binary message, or null when the server closed. Answers pings itself. */
    private fun readFrame(inp: BufferedInputStream, out: OutputStream): Pair<Int, ByteArray>? {
        var message: java.io.ByteArrayOutputStream? = null
        var first = 0
        while (true) {
            val h = readExact(inp, 2)
            val fin = (h[0].toInt() and 0x80) != 0
            val op = h[0].toInt() and 0x0F
            var len = (h[1].toInt() and 0x7F).toLong()
            if (len == 126L) { val e = readExact(inp, 2); len = ((e[0].toInt() and 0xFF) shl 8 or (e[1].toInt() and 0xFF)).toLong() }
            else if (len == 127L) { val e = readExact(inp, 8); len = 0; for (b in e) len = (len shl 8) or (b.toLong() and 0xFF) }
            if (len > MAX_FRAME) throw IOException("frame too large")
            val mask = if ((h[1].toInt() and 0x80) != 0) readExact(inp, 4) else null
            val data = readExact(inp, len.toInt())
            if (mask != null) for (i in data.indices) data[i] = (data[i].toInt() xor mask[i and 3].toInt()).toByte()
            when (op) {
                0x8 -> return null
                0x9 -> { writeFrame(out, 0xA, data); continue }
                0xA -> continue
            }
            if (op != 0x0) { message = java.io.ByteArrayOutputStream(); first = op }
            message?.write(data)
            if (fin) return Pair(first, message!!.toByteArray())
        }
    }

    companion object {
        private const val GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        private const val HEARTBEAT_MS = 25_000L
        private const val MAX_QUEUE = 300
        private const val MAX_FRAME = 4L * 1024 * 1024
        private val rnd = SecureRandom()

        /** Base64 without java.util.Base64 (that needs Android 8; this app supports Android 7). */
        private fun b64(data: ByteArray): String {
            val abc = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
            val sb = StringBuilder()
            var i = 0
            while (i < data.size) {
                val b0 = data[i].toInt() and 0xFF
                val b1 = if (i + 1 < data.size) data[i + 1].toInt() and 0xFF else 0
                val b2 = if (i + 2 < data.size) data[i + 2].toInt() and 0xFF else 0
                sb.append(abc[b0 shr 2]).append(abc[((b0 and 3) shl 4) or (b1 shr 4)])
                sb.append(if (i + 1 < data.size) abc[((b1 and 15) shl 2) or (b2 shr 6)] else '=')
                sb.append(if (i + 2 < data.size) abc[b2 and 63] else '=')
                i += 3
            }
            return sb.toString()
        }

        /** `https://xyz.supabase.co` + key -> the Realtime WebSocket address. */
        fun urlFor(projectUrl: String, key: String): String {
            val base = projectUrl.trim().trimEnd('/')
            val ws = if (base.startsWith("https://")) "wss://" + base.removePrefix("https://") else if (base.startsWith("http://")) "ws://" + base.removePrefix("http://") else base
            return "$ws/realtime/v1/websocket?apikey=${java.net.URLEncoder.encode(key, "UTF-8")}&vsn=1.0.0"
        }

        /** Same name the PC computes (rcproto.topic): "rc-" + first 40 hex digits of sha256("pcr-rc|" + room). */
        fun topicFor(room: String): String {
            val d = MessageDigest.getInstance("SHA-256").digest(("pcr-rc|$room").toByteArray(Charsets.UTF_8))
            return "rc-" + d.joinToString("") { "%02x".format(it) }.take(40)
        }
    }
}
