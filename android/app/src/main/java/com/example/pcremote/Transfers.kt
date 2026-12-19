package com.example.pcremote

import android.app.Activity
import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import android.util.Base64
import android.util.Log
import android.webkit.MimeTypeMap
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.security.MessageDigest
import java.util.Locale
import kotlin.concurrent.thread

/**
 * Receives a file the PC sends on request (fetch:<request id>|<path>, see act_fetch on the PC).
 * The PC uploads it in 512 KB pieces to Supabase; this downloads each piece as soon as it is there (so both happen at
 * the same time), checks the SHA-256, and saves it in Downloads/PC Remote or PC Pilot (Android 10+) or in the app's own
 * Downloads folder on older phones. The stored pieces are deleted from the server afterwards.
 */
class FileReceiver(
    private val activity: Activity,
    private val roomId: () -> String,
    private val rpc: (fn: String, body: JSONObject, timeoutMs: Int) -> String,
) {
    /** Everything is reported on the UI thread. */
    interface Listener {
        fun progress(req: String, text: String)
        fun done(req: String, name: String, where: String, open: Intent?)
        fun failed(req: String, why: String)
    }

    private val active = HashSet<String>()                 // request ids being received (UI thread only)

    fun busy() = active.isNotEmpty()

    fun start(req: String, nameHint: String, listener: Listener) {
        if (!active.add(req)) return
        val room = roomId()
        thread {
            var fileId = -1L
            val tmp = File(activity.cacheDir, "incoming_$req.part")
            try {
                val (id, name, where, open) = receive(room, req, nameHint, tmp, listener) { fileId = it }
                activity.runOnUiThread { active.remove(req); listener.done(req, name, where, open) }
                fileId = id
            } catch (e: Exception) {
                Log.w(TAG, "receive failed", e)
                val msg = e.message ?: e.javaClass.simpleName
                val hint = if (msg.contains("HTTP 404")) " - run supabase/upgrade_v014.sql once in Supabase" else ""
                activity.runOnUiThread { active.remove(req); listener.failed(req, msg.take(160) + hint) }
            } finally {
                tmp.delete()
                if (fileId >= 0) {
                    try { rpc("received_pc_file", JSONObject().put("p_room", room).put("p_id", fileId), 15000) } catch (ignored: Exception) { }
                }
            }
        }
    }

    private data class Got(val id: Long, val name: String, val where: String, val open: Intent?)

    private fun receive(room: String, req: String, nameHint: String, tmp: File, l: Listener, gotId: (Long) -> Unit): Got {
        val md = MessageDigest.getInstance("SHA-256")
        var next = 0
        var written = 0L
        var lastProgressMs = SystemClock.elapsedRealtime()
        val startMs = lastProgressMs
        var name = nameHint
        var fid = -1L
        FileOutputStream(tmp).use { out ->
            while (true) {
                val rows = JSONArray(rpc("pc_file_status", JSONObject().put("p_room", room).put("p_req", req), 15000))
                val now = SystemClock.elapsedRealtime()
                if (rows.length() == 0) {
                    // the PC accepted the request but may have failed before the upload started: it then answers under the same id
                    val fs = JSONArray(rpc("fetch_fs", JSONObject().put("p_room", room).put("p_req", req), 15000))
                    if (fs.length() > 0) {
                        val b = try { JSONObject(fs.getJSONObject(0).getString("body")) } catch (e: Exception) { JSONObject() }
                        if (!b.optBoolean("ok", true)) throw IOException("the PC could not send it: " + b.optString("err", "unknown reason"))
                    }
                    if (now - startMs > START_TIMEOUT_MS) throw IOException("the PC did not start sending (is the PC app running and online?)")
                    Thread.sleep(800)
                    continue
                }
                val o = rows.getJSONObject(0)
                val id = o.getLong("id")
                fid = id
                gotId(id)
                name = o.optString("name", nameHint)
                val size = o.optLong("size", 0L)
                val chunks = o.optInt("chunks", 1)
                val sent = o.optInt("sent", 0)
                when (o.optString("status")) {
                    "failed" -> throw IOException("the PC could not send it: " + (if (o.isNull("note")) "unknown reason" else o.optString("note")))
                    "received" -> throw IOException("this file was already received")
                }
                var moved = false
                while (next < sent && next < chunks) {
                    val b64 = fetchChunk(room, id, next)
                    val raw = Base64.decode(b64, Base64.DEFAULT)
                    out.write(raw)
                    md.update(raw)
                    written += raw.size
                    next++
                    moved = true
                    val pct = if (size > 0) (written * 100 / size).toInt().coerceIn(0, 100) else 100
                    val shown = name
                    activity.runOnUiThread { l.progress(req, "⬇ $shown  $pct%  (${fmtSize(written)} of ${fmtSize(size)})") }
                }
                if (moved) lastProgressMs = now
                if (o.optString("status") == "ready" && next >= chunks) {
                    out.flush()
                    if (written != size) throw IOException("size does not match ($written of $size bytes arrived)")
                    val want = if (o.isNull("sha256")) "" else o.optString("sha256")
                    val have = md.digest().joinToString("") { "%02x".format(it) }
                    if (want.isNotEmpty() && want != have) throw IOException("the file arrived damaged (checksum mismatch)")
                    break
                }
                if (now - lastProgressMs > STALL_TIMEOUT_MS) throw IOException("the transfer stopped (no progress for ${STALL_TIMEOUT_MS / 1000} s)")
                if (!moved) Thread.sleep(600)
            }
        }
        val (where, open) = save(tmp, name)
        return Got(fid, name, where, open)
    }

    private fun fetchChunk(room: String, id: Long, idx: Int): String {
        var last: Exception? = null
        for (attempt in 1..3) {
            try {
                val text = rpc("fetch_pc_file_chunk", JSONObject().put("p_room", room).put("p_id", id).put("p_idx", idx), 60000).trim()
                // the function returns one JSON string: "...base64..."
                if (text.length >= 2 && text != "null") return JSONArray("[$text]").getString(0)
                last = IOException("piece ${idx + 1} is missing on the server")
            } catch (e: Exception) {
                last = e
            }
            Thread.sleep(800L * attempt)
        }
        throw last ?: IOException("download failed")
    }

    /** Puts the finished file where the user can find it. Returns (a description of where, an intent that opens it). */
    private fun save(tmp: File, rawName: String): Pair<String, Intent?> {
        val name = safeName(rawName)
        val ext = name.substringAfterLast('.', "").lowercase(Locale.ROOT)
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "application/octet-stream"
        if (Build.VERSION.SDK_INT >= 29) {
            val resolver = activity.contentResolver
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                put(MediaStore.MediaColumns.MIME_TYPE, mime)
                put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + BuildConfig.APP_NAME)
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            }
            val uri: Uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IOException("could not create the file in Downloads")
            try {
                resolver.openOutputStream(uri)?.use { out -> tmp.inputStream().use { it.copyTo(out, 256 * 1024) } }
                    ?: throw IOException("could not write to Downloads")
                values.clear()
                values.put(MediaStore.MediaColumns.IS_PENDING, 0)
                resolver.update(uri, values, null, null)
            } catch (e: Exception) {
                resolver.delete(uri, null, null)
                throw e
            }
            val open = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            return Pair("Downloads/" + BuildConfig.APP_NAME, open)
        }
        val dir = activity.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: File(activity.filesDir, "downloads")
        dir.mkdirs()
        var target = File(dir, name)
        var n = 1
        while (target.exists()) {
            n++
            target = File(dir, name.substringBeforeLast('.', name) + " ($n)" + (if (ext.isNotEmpty()) ".$ext" else ""))
        }
        tmp.copyTo(target)
        return Pair(target.parent ?: "the app's Downloads folder", null)       // older Android: no safe way to open it from here
    }

    private fun safeName(n: String): String =
        n.replace(Regex("[\\\\/:*?\"<>|\\x00-\\x1f]"), "_").trim().trim('.').ifEmpty { "file" }.take(120)

    private fun fmtSize(b: Long): String = when {
        b < 1024 -> "$b B"
        b < 1024L * 1024 -> String.format(Locale.US, "%.1f KB", b / 1024.0)
        else -> String.format(Locale.US, "%.1f MB", b / 1048576.0)
    }

    private companion object {
        const val TAG = "PCRemote"
        const val START_TIMEOUT_MS = 60_000L
        const val STALL_TIMEOUT_MS = 90_000L
    }
}
