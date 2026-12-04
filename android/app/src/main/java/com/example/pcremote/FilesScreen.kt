package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.InputType
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.TextPaint
import android.text.TextUtils
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

/** What the Files screen needs from the rest of the app. */
interface FilesHost {
    fun roomId(): String
    /** Send a text command to the PC. onDone(null) = sent, onDone("reason") = not sent. Called on the UI thread. */
    fun sendCommand(text: String, label: String, onDone: (String?) -> Unit)
    /** Download the PC's answer to a request id; "" = not there yet. Background thread only; throws on network errors. */
    fun fetchFs(req: String): String
}

class FsFile(val name: String, val size: Long)

/** One folder. children == null means "never read"; files == null means "file names never requested". */
class FsNode(val name: String) {
    var children: MutableList<FsNode>? = null
    var files: MutableList<FsFile>? = null
    var filesMs = 0L
    var unreadable = false
}

/**
 * The "Files" screen: browse the PC's folders in side-by-side columns (like a file manager's column view).
 *  - Type a starting folder and tap Load: the PC sends the folder tree below it (2 levels), nothing above it.
 *  - Tap a folder to open it as the next column. With 3 columns the last one takes the rest of the screen;
 *    older columns shrink to thin vertical strips (tap a strip to go back to it).
 *  - The refresh button at the top of a column asks the PC for the files (names + sizes) and folders of that one folder.
 *  - Everything received is kept on the phone (a file in the app's private storage) and survives restarting the app.
 * Requests go to the PC as ordinary messages ("fs:..."), answers come back through the server and are polled for.
 */
class FilesScreen(private val activity: Activity, private val host: FilesHost) : LinearLayout(activity) {
    private class Pending(val req: String, val op: String, val rootPath: String, val names: List<String>, val startMs: Long)

    private val ui = Handler(Looper.getMainLooper())
    private val prefs = activity.getSharedPreferences("pc_remote", Context.MODE_PRIVATE)
    private val writer = Executors.newSingleThreadExecutor()              // saves the folder file, always in order
    private val roots = LinkedHashMap<String, FsNode>()                   // every starting folder ever loaded -> its tree
    private val openByRoot = HashMap<String, MutableList<String>>()       // per starting folder: which folders are open
    private var rootPath = ""
    private var openNames = mutableListOf<String>()                       // folder names opened below the root, in order
    private val pending = LinkedHashMap<String, Pending>()                // requests waiting for the PC's answer (UI thread only)
    private val busy = AtomicBoolean(false)
    private var polling = false
    private var showHidden = false
    private val colScrolls = LinkedHashMap<String, ScrollView>()          // folder path -> its list, to keep scroll positions
    private val scrollMemo = HashMap<String, Int>()
    private lateinit var pathInput: EditText
    private lateinit var hiddenBox: CheckBox
    private lateinit var statusView: TextView
    private lateinit var columnsHost: LinearLayout

    init { buildUi() }

    // ---------------- layout ----------------

    private fun buildUi() {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(8), dp(8), dp(8), dp(8))
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        fun btn(t: String, onClick: () -> Unit) = Button(activity).apply {
            text = t; isAllCaps = false; minWidth = 0; minimumWidth = 0
            setOnClickListener { onClick() }
        }

        val row1 = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        pathInput = EditText(activity).apply {
            hint = "Folder on the PC, e.g. C:\\Users\\Name"
            textSize = 14f
            setSingleLine(true)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            imeOptions = EditorInfo.IME_ACTION_GO
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_GO) { loadRoot(); true } else false
            }
        }
        row1.addView(pathInput, LinearLayout.LayoutParams(0, wrap, 1f))
        row1.addView(btn("▾") { pickRoot() })
        row1.addView(btn("Load") { loadRoot() })
        addView(row1, LinearLayout.LayoutParams(match, wrap))

        val row2 = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        hiddenBox = CheckBox(activity).apply {
            text = "Hidden"; textSize = 12f
            setOnCheckedChangeListener { _, checked ->
                showHidden = checked
                prefs.edit().putBoolean("fs_hidden", checked).apply()
            }
        }
        row2.addView(hiddenBox)
        statusView = TextView(activity).apply { textSize = 11f; setTextColor(Color.GRAY); maxLines = 2 }
        row2.addView(statusView, LinearLayout.LayoutParams(0, wrap, 1f))
        addView(row2, LinearLayout.LayoutParams(match, wrap))

        columnsHost = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        addView(columnsHost, LinearLayout.LayoutParams(match, 0, 1f).apply { topMargin = dp(4) })
        rebuild()
    }

    private fun dp(v: Int) = (v * activity.resources.displayMetrics.density).toInt()
    private fun say(msg: String) { statusView.text = msg }
    private fun toast(msg: String) = Toast.makeText(activity, msg, Toast.LENGTH_LONG).show()

    // ---------------- lifecycle hooks (called by MainActivity) ----------------

    fun onResume() { if (pending.isNotEmpty()) ensurePolling() }
    fun onPause() { ui.removeCallbacks(pollTick); polling = false }

    /** Back button: close the newest column first. Returns true if it did something. */
    fun handleBack(): Boolean {
        if (openNames.isEmpty()) return false
        setOpen(openNames.dropLast(1).toMutableList())
        persistOpen()
        rebuild()
        return true
    }

    /** Called once the pairing is known: bring back everything saved earlier. */
    fun restore() {
        roots.clear(); openByRoot.clear(); rootPath = ""; openNames = mutableListOf()
        showHidden = prefs.getBoolean("fs_hidden", false)
        hiddenBox.isChecked = showHidden
        val room = host.roomId()
        val f = File(activity.filesDir, FILE)
        if (room.isNotEmpty() && f.exists()) {
            try {
                val o = JSONObject(f.readText())
                if (o.optString("room") == room) {
                    val arr = o.getJSONArray("roots")
                    for (i in 0 until arr.length()) {
                        val r = arr.getJSONObject(i)
                        roots[r.getString("p")] = nodeFromJson(r.getJSONObject("node"))
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "could not read the saved folders: ${e.message}")
            }
        }
        try {
            val o = JSONObject(prefs.getString("fs_open", "{}") ?: "{}")
            for (k in o.keys()) {
                val a = o.getJSONArray(k)
                openByRoot[k] = MutableList(a.length()) { a.getString(it) }
            }
        } catch (e: Exception) {
            Log.w(TAG, "could not read the open folders: ${e.message}")
        }
        val last = prefs.getString("fs_last", "") ?: ""
        if (roots.containsKey(last)) switchRoot(last) else { pathInput.setText(last); rebuild() }
    }

    /** Paired with a different PC: its folders are not this PC's, so forget everything. */
    fun onRoomChanged() {
        pending.clear()
        roots.clear(); openByRoot.clear(); rootPath = ""; openNames = mutableListOf()
        prefs.edit().remove("fs_last").remove("fs_open").apply()
        writer.execute { File(activity.filesDir, FILE).delete() }
        pathInput.setText("")
        say("")
        rebuild()
    }

    // ---------------- actions ----------------

    private fun loadRoot() {
        val p = pathInput.text.toString().trim().trim('"')      // "Copy as path" in Explorer adds quotes
        if (p.isEmpty()) { toast("Type a folder path first."); return }
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        switchRoot(p)
        askPc("tree", emptyList(), 2)
    }

    private fun switchRoot(p: String) {
        rootPath = p
        openNames = openByRoot.getOrPut(p) { mutableListOf() }
        pathInput.setText(p)
        prefs.edit().putString("fs_last", p).apply()
        persistOpen()
        rebuild()
    }

    private fun pickRoot() {
        val paths = roots.keys.toList()
        if (paths.isEmpty()) { toast("No folder has been loaded yet."); return }
        AlertDialog.Builder(activity)
            .setTitle("Loaded folders")
            .setItems(paths.toTypedArray()) { _, i -> switchRoot(paths[i]) }
            .show()
    }

    private fun setOpen(list: MutableList<String>) {
        openNames = list
        if (rootPath.isNotEmpty()) openByRoot[rootPath] = list
    }

    private fun openFolder(col: Int, name: String) {
        val list = openNames.take(col).toMutableList()
        list.add(name)
        setOpen(list)
        persistOpen()
        val node = nodeAt(rootPath, list)
        if (node != null && node.children == null && !node.unreadable) askPc("tree", list, 2) else rebuild()
    }

    private fun jumpTo(col: Int) {
        setOpen(openNames.take(col).toMutableList())
        persistOpen()
        rebuild()
    }

    /** Ask the PC: op "tree" = folders below the folder (levels deep), op "list" = folders + files of just that folder. */
    private fun askPc(op: String, names: List<String>, levels: Int) {
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        if (rootPath.isEmpty()) return
        val path = pathOf(names)
        val req = UUID.randomUUID().toString().replace("-", "").take(10)
        val cmd = "fs:$op:$req:$levels:${if (showHidden) 1 else 0}:$path"
        pending[req] = Pending(req, op, rootPath, names.toList(), SystemClock.elapsedRealtime())
        say("Asking the PC…")
        rebuild()
        host.sendCommand(cmd, "folders: $path") { err ->
            if (err != null && pending.remove(req) != null) { say("Not sent: $err"); rebuild() }
        }
        ensurePolling()
    }

    // ---------------- waiting for answers ----------------

    private val pollTick = object : Runnable {
        override fun run() {
            polling = false
            expire()
            if (pending.isEmpty()) return
            if (busy.compareAndSet(false, true)) {
                val reqs = pending.keys.toList()
                thread {
                    try {
                        for (req in reqs) {
                            val body = host.fetchFs(req)
                            if (body.isNotEmpty()) activity.runOnUiThread { onAnswer(body) }
                        }
                    } catch (e: Exception) {
                        Log.w(TAG, "folder fetch failed: ${e.message}")
                        if (e.message?.contains("HTTP 404") == true) {
                            activity.runOnUiThread {
                                pending.clear()
                                say("The server needs supabase/upgrade_fs.sql (run it once in Supabase).")
                                rebuild()
                            }
                        }
                    } finally {
                        busy.set(false)
                    }
                }
            }
            ensurePolling()
        }
    }

    private fun ensurePolling() {
        if (polling) return
        polling = true
        ui.postDelayed(pollTick, 1200)
    }

    private fun expire() {
        val now = SystemClock.elapsedRealtime()
        val dead = pending.values.filter { now - it.startMs > TIMEOUT_MS }.map { it.req }
        if (dead.isEmpty()) return
        dead.forEach { pending.remove(it) }
        say("No answer from the PC after ${TIMEOUT_MS / 1000} s - is the PC app running and online?")
        rebuild()
    }

    private fun onAnswer(body: String) {
        val o = try { JSONObject(body) } catch (e: Exception) { say("The PC sent an answer that could not be read."); return }
        val p = pending.remove(o.optString("req")) ?: return
        if (!o.optBoolean("ok", false)) { say("PC: " + o.optString("err", "request failed")); rebuild(); return }
        val now = System.currentTimeMillis()
        val clock = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(now))
        val cut = if (o.optBoolean("cut", false)) " (cut: too many items)" else ""
        if (p.op == "tree") {
            val tree = o.optJSONObject("tree") ?: return
            val rootNode = roots.getOrPut(p.rootPath) { FsNode(displayName(p.rootPath)) }
            val node = nodeUnder(rootNode, p.names) ?: run { say("That folder is no longer in the list."); rebuild(); return }
            node.children = mergeChildren(node.children, tree.optJSONArray("c"))
            node.unreadable = false
            say("Folders updated $clock$cut")
        } else {
            val node = nodeAt(p.rootPath, p.names) ?: run { say("That folder is no longer in the list."); rebuild(); return }
            val folders = o.optJSONArray("folders") ?: JSONArray()
            val old = node.children?.associateBy { it.name } ?: emptyMap()
            node.children = MutableList(folders.length()) { i ->
                val nm = folders.getString(i)
                old[nm] ?: FsNode(nm)                              // known folders keep what the phone already knows about them
            }
            val fa = o.optJSONArray("files") ?: JSONArray()
            val fl = MutableList(fa.length()) { i ->
                val r = fa.getJSONArray(i)
                FsFile(r.getString(0), r.optLong(1, -1L))
            }
            node.files = fl
            node.filesMs = now
            node.unreadable = false
            say("Files updated $clock: ${fl.size} file(s)$cut")
        }
        persistData()
        rebuild()
    }

    /** Fold a fresh folder list into what we already know: unchanged folders keep their sub-folders and file lists. */
    private fun mergeChildren(old: List<FsNode>?, arr: JSONArray?): MutableList<FsNode>? {
        if (arr == null) return old?.toMutableList()
        val byName = old?.associateBy { it.name } ?: emptyMap()
        val out = ArrayList<FsNode>(arr.length())
        for (i in 0 until arr.length()) {
            val j = arr.getJSONObject(i)
            val name = j.getString("n")
            val n = byName[name] ?: FsNode(name)
            if (j.has("c")) {
                n.children = mergeChildren(n.children, j.optJSONArray("c"))
                n.unreadable = false
            } else if (j.optInt("e", 0) == 1) {
                n.unreadable = true
            }
            out.add(n)
        }
        return out
    }

    // ---------------- tree helpers ----------------

    private fun nodeUnder(start: FsNode, names: List<String>): FsNode? {
        var cur = start
        for (nm in names) cur = cur.children?.firstOrNull { it.name == nm } ?: return null
        return cur
    }

    private fun nodeAt(rootP: String, names: List<String>): FsNode? {
        val r = roots[rootP] ?: return null
        return nodeUnder(r, names)
    }

    private fun join(parent: String, name: String) =
        if (parent.endsWith("\\") || parent.endsWith("/")) parent + name else "$parent\\$name"

    private fun pathOf(names: List<String>) = names.fold(rootPath) { acc, n -> join(acc, n) }

    private fun displayName(p: String): String {
        val s = p.trimEnd('\\', '/').substringAfterLast('\\').substringAfterLast('/')
        return if (s.isEmpty()) p else s
    }

    // ---------------- saving ----------------

    private fun nodeToJson(n: FsNode): JSONObject {
        val o = JSONObject().put("n", n.name)
        val kids = n.children
        if (kids != null) {
            val a = JSONArray()
            for (k in kids) a.put(nodeToJson(k))
            o.put("c", a)
        }
        val fl = n.files
        if (fl != null) {
            val a = JSONArray()
            for (f in fl) a.put(JSONArray().put(f.name).put(f.size))
            o.put("f", a)
            o.put("t", n.filesMs)
        }
        if (n.unreadable) o.put("e", 1)
        return o
    }

    private fun nodeFromJson(o: JSONObject): FsNode {
        val n = FsNode(o.getString("n"))
        val c = o.optJSONArray("c")
        if (c != null) n.children = MutableList(c.length()) { nodeFromJson(c.getJSONObject(it)) }
        val f = o.optJSONArray("f")
        if (f != null) {
            n.files = MutableList(f.length()) { val r = f.getJSONArray(it); FsFile(r.getString(0), r.optLong(1, -1L)) }
            n.filesMs = o.optLong("t", 0L)
        }
        n.unreadable = o.optInt("e", 0) == 1
        return n
    }

    /** The whole structure, to a private file in the app (survives restarts). Written in the background, in order. */
    private fun persistData() {
        val arr = JSONArray()
        for ((p, n) in roots) arr.put(JSONObject().put("p", p).put("node", nodeToJson(n)))
        val text = JSONObject().put("room", host.roomId()).put("roots", arr).toString()
        writer.execute {
            try {
                val dir = activity.filesDir
                val tmp = File(dir, "$FILE.tmp")
                tmp.writeText(text)
                tmp.renameTo(File(dir, FILE))
            } catch (e: Exception) {
                Log.w(TAG, "could not save the folders: ${e.message}")
            }
        }
    }

    /** Which folders are open (cheap, so it is saved on every tap). */
    private fun persistOpen() {
        val o = JSONObject()
        for ((k, v) in openByRoot) o.put(k, JSONArray(v))
        prefs.edit().putString("fs_open", o.toString()).apply()
    }

    // ---------------- drawing the columns ----------------

    private fun rebuild() {
        for ((p, sv) in colScrolls) scrollMemo[p] = sv.scrollY
        colScrolls.clear()
        columnsHost.removeAllViews()
        val rootNode = roots[rootPath]
        if (rootNode == null) {
            val msg = if (pending.isNotEmpty()) "Waiting for the PC…"
                else "Type a folder path above and tap Load.\n\nExample: C:\\Users\\Name\n\nThe phone remembers everything it receives."
            columnsHost.addView(TextView(activity).apply {
                text = msg; textSize = 13f; setTextColor(Color.GRAY); setPadding(dp(8), dp(16), dp(8), 0)
            }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT))
            return
        }
        // forget open folders that no longer exist on the PC
        val valid = mutableListOf<String>()
        var cur: FsNode = rootNode
        for (nm in openNames) {
            cur = cur.children?.firstOrNull { it.name == nm } ?: break
            valid.add(nm)
        }
        if (valid.size != openNames.size) { setOpen(valid); persistOpen() }

        val total = openNames.size + 1                          // one column per open folder, plus the root's own
        val firstFull = maxOf(0, total - 3)                     // at most 3 full columns; older ones become thin strips
        for (i in 0 until total) {
            val names = openNames.take(i)
            val node = nodeAt(rootPath, names) ?: break
            val label = if (i == 0) displayName(rootPath) else openNames[i - 1]
            if (i < firstFull) addStrip(i, label) else addColumn(i, total, names, node, label)
        }
    }

    private fun addStrip(i: Int, label: String) {
        val strip = VerticalLabel(activity, label, 11f * activity.resources.displayMetrics.density, dp(6).toFloat())
        strip.background = GradientDrawable().apply { setColor(Color.rgb(236, 239, 244)); setStroke(dp(1), Color.LTGRAY) }
        strip.contentDescription = "Go back to $label"
        strip.setOnClickListener { jumpTo(i) }
        columnsHost.addView(strip, LinearLayout.LayoutParams(dp(26), LinearLayout.LayoutParams.MATCH_PARENT).apply { setMargins(0, 0, dp(3), 0) })
    }

    private fun addColumn(i: Int, total: Int, names: List<String>, node: FsNode, label: String) {
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        val path = pathOf(names)
        val loading = pending.values.any { it.rootPath == rootPath && it.names == names }

        val col = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply { setColor(Color.WHITE); setStroke(dp(1), Color.LTGRAY) }
        }
        val head = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.rgb(236, 239, 244))
        }
        head.addView(TextView(activity).apply {
            text = label; textSize = 12f; setTypeface(typeface, Typeface.BOLD)
            maxLines = 1; ellipsize = TextUtils.TruncateAt.MIDDLE
            setPadding(dp(6), 0, dp(2), 0)
        }, LinearLayout.LayoutParams(0, wrap, 1f))
        head.addView(TextView(activity).apply {
            text = "↻"; textSize = 17f; gravity = Gravity.CENTER; setTextColor(Color.rgb(30, 90, 190))
            contentDescription = "Refresh: ask the PC for the folders and files in $label"
            setOnClickListener { askPc("list", names, 1) }
        }, LinearLayout.LayoutParams(dp(30), dp(30)))
        col.addView(head, LinearLayout.LayoutParams(match, dp(30)))

        val list = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        val sv = ScrollView(activity).apply { addView(list) }
        col.addView(sv, LinearLayout.LayoutParams(match, 0, 1f))
        colScrolls[path] = sv
        val y = scrollMemo[path] ?: 0
        sv.post { sv.scrollTo(0, y) }

        var rows = 0
        if (loading) { list.addView(note("Loading…")); rows++ }
        if (node.unreadable) { list.addView(note("Not readable (access denied)")); rows++ }
        node.children?.forEach { c ->
            val selected = i < openNames.size && openNames[i] == c.name
            list.addView(row("📁 ${c.name}", selected) { openFolder(i, c.name) })
            rows++
        }
        node.files?.forEach { f -> list.addView(fileRow(f)); rows++ }
        if (rows == 0) {
            list.addView(note(
                if (node.files != null) "Empty"
                else if (node.children == null) "Not read yet. Tap ↻"
                else "No folders. Tap ↻ for files"
            ))
        }
        // the newest column takes the rest of the screen, the older ones are narrower "sidebars"
        columnsHost.addView(col, LinearLayout.LayoutParams(0, match, if (i == total - 1) 1.8f else 1f))
    }

    private fun note(t: String) = TextView(activity).apply {
        text = t; textSize = 12f; setTextColor(Color.GRAY); setPadding(dp(6), dp(8), dp(4), dp(8))
    }

    private fun row(t: String, selected: Boolean, onClick: () -> Unit) = TextView(activity).apply {
        text = t; textSize = 13f; maxLines = 2; ellipsize = TextUtils.TruncateAt.END
        setTextColor(Color.BLACK)
        setPadding(dp(6), dp(8), dp(4), dp(8))
        if (selected) setBackgroundColor(Color.rgb(207, 226, 255))
        setOnClickListener { onClick() }
    }

    private fun fileRow(f: FsFile): View {
        val sb = SpannableStringBuilder(fileIcon(f.name) + " " + f.name)
        val size = fmtSize(f.size)
        if (size.isNotEmpty()) {
            val start = sb.length
            sb.append("\n").append(size)
            sb.setSpan(RelativeSizeSpan(0.8f), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            sb.setSpan(ForegroundColorSpan(Color.GRAY), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        return TextView(activity).apply {
            text = sb; textSize = 13f; maxLines = 3; ellipsize = TextUtils.TruncateAt.END
            setTextColor(Color.rgb(40, 40, 40))
            setPadding(dp(6), dp(6), dp(4), dp(6))
        }
    }

    private fun fileIcon(name: String): String = when (name.substringAfterLast('.', "").lowercase(Locale.ROOT)) {
        "zip", "rar", "7z", "tar", "gz", "bz2", "xz" -> "📦"
        "png", "jpg", "jpeg", "gif", "bmp", "webp" -> "🖼"
        "exe", "msi", "bat", "cmd" -> "⚙"
        else -> "📄"
    }

    private fun fmtSize(b: Long): String = when {
        b < 0 -> ""
        b < 1024 -> "$b B"
        b < 1024L * 1024 -> String.format(Locale.US, "%.1f KB", b / 1024.0)
        b < 1024L * 1024 * 1024 -> String.format(Locale.US, "%.1f MB", b / 1048576.0)
        else -> String.format(Locale.US, "%.2f GB", b / 1073741824.0)
    }

    /** A thin strip with the folder name written upwards: what an older column shrinks to. */
    private class VerticalLabel(context: Context, private val label: String, textPx: Float, private val padPx: Float) : View(context) {
        private val paint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(60, 60, 60); textSize = textPx }

        override fun onDraw(canvas: Canvas) {
            val avail = (height - 2 * padPx).coerceAtLeast(1f)
            val shown = TextUtils.ellipsize(label, paint, avail, TextUtils.TruncateAt.END).toString()
            canvas.save()
            canvas.translate(width / 2f + paint.textSize * 0.35f, height - padPx)
            canvas.rotate(-90f)
            canvas.drawText(shown, 0f, 0f, paint)
            canvas.restore()
        }
    }

    private companion object {
        const val TAG = "PCRemote"
        const val FILE = "fs_tree.json"
        const val TIMEOUT_MS = 60_000L                          // no answer after this long = failed
    }
}
