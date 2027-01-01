package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.graphics.drawable.ColorDrawable
import android.util.TypedValue
import android.view.Window
import android.view.WindowManager
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.TextPaint
import android.text.TextUtils
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.util.Log
import android.view.Gravity
import android.view.View
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.PopupMenu
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Calendar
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
    /** Save a folder of the PC in the Quick bar. */
    fun addQuickFolder(path: String)
    /** POST to a Supabase SQL function. Background thread only; throws on errors. */
    fun rpc(fn: String, body: JSONObject, timeoutMs: Int): String
}

class FsFile(val name: String, val size: Long, val mtime: Long)   // mtime = unix seconds, 0 = unknown

/** One folder. children == null means "never read"; files == null means "file names never requested". */
class FsNode(val name: String) {
    var children: MutableList<FsNode>? = null
    var files: MutableList<FsFile>? = null
    var filesMs = 0L
    var unreadable = false
    var mtime = 0L                                   // when the folder was last modified (unix seconds), 0 = unknown
}

/**
 * The "Files" screen: browse the PC's folders in side-by-side columns (like a file manager's column view).
 *  - On the PC, "Choose folder & send" shares one folder: the PC pushes the folder tree below it (2 levels) and
 *    this screen picks it up by itself. Nothing above that folder is ever requested, and nothing is typed on the phone.
 *  - Tap a folder to open it as the next column. With 3 columns the last one takes the rest of the screen;
 *    older columns shrink to thin vertical strips (tap a strip to go back to it).
 *  - The refresh button at the top of a column asks the PC for the files (names, sizes, dates) and folders of that one folder.
 *  - Newest first everywhere (by modified date). The drop-down at the top filters the files shown (PDF, ZIP, videos, images, other).
 *  - Tap a .zip file, pick one of the folders the PC has saved, tap Extract: the PC unzips it there (see act_extract on the PC).
 *    The "Into" drop-down at the bottom is always there; it can also add the folder you have open to the PC's saved folders.
 *  - Tap any file, then "Get": the PC sends it to this phone (Downloads/PC Remote or PC Pilot). See FileReceiver in Transfers.kt.
 *  - Press and hold a folder (or a column's title) to copy its path, copy a "cd" command, or run that cd on the PC.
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
    private var showHidden = false                                       // copied from what the PC sent ("Include hidden" on the PC)
    private var shown = false                                             // the Files tab is on screen -> look for folders pushed by the PC
    private var filterIdx = prefs.getInt("fs_filter", 0)                  // index into FILTERS
    private var selFile = ""                                              // full PC path of the file tapped (for Extract)
    private var dests = listOf<Pair<String, String>>()                    // folders saved on the PC: (name, path)
    private var destPick = prefs.getString("fs_dest_pick", "") ?: ""
    private val colScrolls = LinkedHashMap<String, ScrollView>()          // folder path -> its list, to keep scroll positions
    private val scrollMemo = HashMap<String, Int>()
    private lateinit var statusView: TextView
    private lateinit var extractBar: LinearLayout                         // bottom card: saved folders drop-down (always), Extract / Get
    private lateinit var extractLabel: TextView                           // the file that is selected
    private lateinit var destChip: UiButton                               // shows the chosen saved folder; tap for the drop-down
    private lateinit var filterChip: UiButton                             // shows the file filter; tap for the drop-down menu
    private lateinit var extractRow: LinearLayout                         // Get on phone / Extract buttons (only while a file is selected)
    private lateinit var extractBtn: UiButton                             // only while a .zip is selected
    private lateinit var getBtn: UiButton                                 // only while a file is selected: the PC sends it to this phone
    private lateinit var transferLine: TextView                           // progress of files coming from the PC
    private lateinit var columnsHost: LinearLayout
    private val receiver = FileReceiver(activity, { host.roomId() }, { fn, body, t -> host.rpc(fn, body, t) })

    init { buildUi() }

    // ---------------- layout ----------------

    private fun buildUi() {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16), dp(4), dp(16), dp(8))
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        fun btn(t: String, kind: UiKind = UiKind.CHIP, onClick: () -> Unit) = UiButton(activity, kind, compact = true, radiusDp = 18).apply {
            textSize = 13f
            text = t
            setOnClickListener { onClick() }
        }

        // top row: what is happening (left), then the file filter and the list of received folders
        val row1 = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        statusView = TextView(activity).apply { textSize = 11f; setTextColor(Ui.muted); maxLines = 2 }
        row1.addView(statusView, LinearLayout.LayoutParams(0, wrap, 1f))
        filterChip = btn(FILTERS[filterIdx] + " ▾") { pickFilter() }
        row1.addView(filterChip, LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(dp(8), 0, 0, 0) })
        row1.addView(btn("Folders ▾", UiKind.TONAL) { pickRoot() }, LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(dp(8), 0, 0, 0) })
        addView(row1, LinearLayout.LayoutParams(match, wrap))

        columnsHost = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        addView(columnsHost, LinearLayout.LayoutParams(match, 0, 1f).apply { topMargin = dp(8) })

        // bottom card: the PC's saved extract folders (always, once a folder is shared), Extract for a .zip, Get for any file
        extractBar = Ui.card(activity, radiusDp = 20, padDp = 14).apply { visibility = View.GONE }
        extractLabel = TextView(activity).apply {
            textSize = 14f; setTextColor(Ui.text); maxLines = 1; ellipsize = TextUtils.TruncateAt.MIDDLE
            typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
        }
        extractBar.addView(extractLabel, LinearLayout.LayoutParams(match, wrap).apply { bottomMargin = dp(12) })
        destChip = UiButton(activity, UiKind.OUTLINE, compact = true, radiusDp = 14).apply {
            background = Ui.ripple(Ui.shape(Ui.chip, Ui.dpf(activity, 14)), Ui.dpf(activity, 14))
            setPadding(dp(14), 0, dp(14), 0)
            textSize = 13f
            gravity = Gravity.CENTER_VERTICAL or Gravity.START
            ellipsize = TextUtils.TruncateAt.END
            setOnClickListener { pickDest() }
        }
        extractBar.addView(destChip, LinearLayout.LayoutParams(match, dp(46)))
        extractRow = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        getBtn = UiButton(activity, UiKind.OUTLINE, radiusDp = 14).apply {
            text = "⬇ Get on phone"; contentDescription = "Have the PC send this file to the phone"; setOnClickListener { askFetch(selFile) }
        }
        extractBtn = UiButton(activity, UiKind.PRIMARY, radiusDp = 14).apply { text = "Extract"; setOnClickListener { confirmExtract() } }
        extractRow.addView(getBtn, LinearLayout.LayoutParams(0, dp(48), 1f))
        extractRow.addView(extractBtn, LinearLayout.LayoutParams(0, dp(48), 1f).apply { setMargins(dp(8), 0, 0, 0) })
        extractBar.addView(extractRow, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(12) })
        transferLine = TextView(activity).apply {
            textSize = 12f; setTextColor(Ui.muted); maxLines = 2; ellipsize = TextUtils.TruncateAt.END; visibility = View.GONE
            setPadding(dp(2), dp(8), 0, 0)
        }
        extractBar.addView(transferLine, LinearLayout.LayoutParams(match, wrap))
        addView(extractBar, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
        rebuild()
    }

    private fun dp(v: Int) = (v * activity.resources.displayMetrics.density).toInt()
    private fun say(msg: String) { statusView.text = msg }
    private fun toast(msg: String) = Toast.makeText(activity, msg, Toast.LENGTH_LONG).show()

    // ---------------- lifecycle hooks (called by MainActivity) ----------------

    fun onResume() { if (pending.isNotEmpty() || shown) ensurePolling() }

    /** MainActivity tells us when the Files tab is visible: only then do we look for folders the PC pushed. */
    fun onShown(visible: Boolean) {
        shown = visible
        if (visible) ensurePolling()
    }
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
        try {
            dests = parseDests(JSONArray(prefs.getString("fs_dests", "[]") ?: "[]"))
        } catch (e: Exception) {
            Log.w(TAG, "could not read the saved folders list: ${e.message}")
        }
        val last = prefs.getString("fs_last", "") ?: ""
        if (roots.containsKey(last)) switchRoot(last) else rebuild()
    }

    /** Paired with a different PC: its folders are not this PC's, so forget everything. */
    fun onRoomChanged() {
        pending.clear()
        roots.clear(); openByRoot.clear(); rootPath = ""; openNames = mutableListOf()
        prefs.edit().remove("fs_last").remove("fs_open").remove("fs_push_stamp").remove("fs_dests").remove("fs_dests_stamp").remove("fs_dest_pick").apply()
        dests = listOf(); selFile = ""; destPick = ""
        transferLine.visibility = View.GONE
        writer.execute { File(activity.filesDir, FILE).delete() }
        say("")
        rebuild()
    }

    // ---------------- actions ----------------

    private fun switchRoot(p: String) {
        rootPath = p
        openNames = openByRoot.getOrPut(p) { mutableListOf() }
        prefs.edit().putString("fs_last", p).apply()
        persistOpen()
        rebuild()
    }

    /** The filter as a small drop-down menu, so it does not take screen space. */
    private fun pickFilter() {
        val menu = PopupMenu(activity, filterChip)
        FILTERS.forEachIndexed { i, name -> menu.menu.add(0, i, i, name).apply { isCheckable = true; isChecked = i == filterIdx } }
        menu.menu.setGroupCheckable(0, true, true)
        menu.setOnMenuItemClickListener { item ->
            filterIdx = item.itemId
            prefs.edit().putInt("fs_filter", filterIdx).apply()
            filterChip.text = FILTERS[filterIdx] + " ▾"
            rebuild()
            true
        }
        menu.show()
    }

    private fun destName(d: Pair<String, String>) = if (dests.count { it.first == d.first } > 1) d.second else d.first

    /** The folder whose column is the newest one on screen ("the active folder"). */
    private fun activePath(): String = if (rootPath.isEmpty()) "" else pathOf(openNames)
    private fun activeName(): String = if (openNames.isEmpty()) displayName(rootPath) else openNames.last()

    /** The saved folders, plus "Add <the open folder>" and "Remove <the chosen one>". */
    private fun pickDest() {
        val menu = PopupMenu(activity, destChip)
        dests.forEachIndexed { i, d -> menu.menu.add(0, i, i, destName(d)).apply { isCheckable = true; isChecked = d.second == destPick } }
        menu.menu.setGroupCheckable(0, true, true)
        val active = activePath()
        if (active.isNotEmpty()) {
            val already = dests.any { it.second.equals(active, ignoreCase = true) }
            menu.menu.add(1, ADD_ID, 1000, if (already) "✓ \"${activeName()}\" is saved" else "＋ Add \"${activeName()}\"").isEnabled = !already
        }
        val cur = dests.firstOrNull { it.second == destPick }
        if (cur != null) menu.menu.add(1, REMOVE_ID, 1001, "－ Remove \"${destName(cur)}\" from the list")
        menu.setOnMenuItemClickListener { item ->
            when (item.itemId) {
                ADD_ID -> askDest("add", active)
                REMOVE_ID -> if (cur != null) AlertDialog.Builder(activity)
                    .setTitle("Remove this saved folder?")
                    .setMessage("${cur.second}\n\nThe folder itself is not touched; it is only taken off the PC's list of extract folders.")
                    .setPositiveButton("Remove") { _, _ -> askDest("remove", cur.second) }
                    .setNegativeButton("Cancel", null).show()
                else -> {
                    destPick = dests[item.itemId].second
                    prefs.edit().putString("fs_dest_pick", destPick).apply()
                    refreshExtractBar()
                }
            }
            true
        }
        menu.show()
    }

    /** Sends: dest:add|remove:<request id>|<folder>   The PC answers, and then re-sends its list of saved folders. */
    private fun askDest(op: String, path: String) {
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        if (path.isEmpty()) return
        val req = UUID.randomUUID().toString().replace("-", "").take(10)
        pending[req] = Pending(req, "dest", rootPath, emptyList(), SystemClock.elapsedRealtime())
        if (op == "add") { destPick = path; prefs.edit().putString("fs_dest_pick", destPick).apply() }
        say(if (op == "add") "Asking the PC to save ${displayName(path)} as an extract folder…" else "Asking the PC to remove ${displayName(path)}…")
        host.sendCommand("dest:$op:$req|$path", "$op extract folder: $path") { err ->
            if (err != null && pending.remove(req) != null) say("Not sent: $err")
        }
        ensurePolling()
    }

    // ---------------- copy a path / cd, and files from the PC ----------------

    private fun copyText(text: String, what: String) {
        (activity.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("PC path", text))
        Toast.makeText(activity, "Copied $what", Toast.LENGTH_SHORT).show()
    }

    /** Press and hold a folder: copy its path / a cd command, run the cd on the PC, or save it as an extract folder. */
    private val git by lazy { GitUi(activity, host) }

    /** Sends: quick:open:folder:<path> (Explorer) or quick:open:terminal:<path> (a terminal in that folder). The PC opens it on its own screen. */
    private fun openOnPc(path: String, kind: String) {
        if (path.isEmpty()) return
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        val what = if (kind == "folder") "Explorer" else "a terminal"
        host.sendCommand("quick:open:$kind:$path", (if (kind == "folder") "Open in Explorer: " else "Terminal in: ") + path) { err ->
            toast(if (err == null) "Asked the PC to open $what for ${displayName(path)}" else "Not sent: $err")
        }
    }

    /** Long press on a folder: a bottom sheet with the actions in groups. */
    private fun folderMenu(path: String) {
        val cmdCd = "cd /d \"$path\""
        val psCd = "cd \"$path\""
        val sheet = Dialog(activity)
        sheet.requestWindowFeature(Window.FEATURE_NO_TITLE)
        val list = LinearLayout(activity).apply { orientation = VERTICAL; setPadding(dp(16), dp(10), dp(16), dp(20)) }
        fun text(t: String, size: Float, color: Int) = TextView(activity).apply { text = t; textSize = size; setTextColor(color) }
        list.addView(View(activity).apply { background = Ui.shape(Ui.muted, dp(2).toFloat()) },
            LayoutParams(dp(36), dp(4)).apply { gravity = Gravity.CENTER_HORIZONTAL; bottomMargin = dp(12) })
        list.addView(text("📁  " + path.trimEnd('\\').substringAfterLast('\\'), 18f, Ui.text).apply { typeface = Typeface.DEFAULT_BOLD })
        list.addView(text(path, 12f, Ui.muted).apply { setPadding(0, dp(2), 0, 0) })
        fun group(title: String, vararg rows: Triple<String, String, () -> Unit>) {
            list.addView(text(title, 12f, Ui.muted).apply { setPadding(dp(4), dp(14), 0, dp(6)) })
            val card = LinearLayout(activity).apply { orientation = VERTICAL; background = Ui.shape(Ui.chip, dp(16).toFloat()) }
            for ((icon, name, action) in rows) card.addView(text("$icon    $name", 15f, Ui.text).apply {
                gravity = Gravity.CENTER_VERTICAL; setPadding(dp(16), 0, dp(12), 0); minHeight = dp(48)
                isClickable = true
                val press = TypedValue()
                activity.theme.resolveAttribute(android.R.attr.selectableItemBackground, press, true)
                setBackgroundResource(press.resourceId)
                setOnClickListener { sheet.dismiss(); action() }
            }, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
            list.addView(card, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        }
        group("Project",
            Triple("➕", "Add as a project (automatic updates)", { addAsProject(path) }),
            Triple("⬆", "Git: add, commit & push…", { git.open(path) }))
        group("On the PC",
            Triple("🗂", "Open in Explorer", { openOnPc(path, "folder") }),
            Triple("⌨", "Open a terminal here", { openOnPc(path, "terminal") }),
            Triple("▶", "Run cd in the focused window", {
                host.sendCommand("paste:$cmdCd", "paste: $cmdCd") { err ->
                    if (err != null) toast("Not sent: $err")
                    else host.sendCommand("enter", "Enter") { e2 -> toast(if (e2 == null) "cd sent to the PC" else "Not sent: $e2") }
                }
            }))
        group("Save",
            Triple("📦", "Saved extract folder", { askDest("add", path) }),
            Triple("⚡", "Quick bar", { host.addQuickFolder(path) }))
        group("Copy",
            Triple("📋", "Path", { copyText(path, "the path") }),
            Triple("📋", "cd command (Command Prompt)", { copyText(cmdCd, "the cd command") }),
            Triple("📋", "cd command (PowerShell)", { copyText(psCd, "the cd command") }))
        sheet.setContentView(ScrollView(activity).apply { background = Ui.shape(Ui.surface, dp(20).toFloat()); addView(list) })
        sheet.show()
        sheet.window?.apply {
            setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            setGravity(Gravity.BOTTOM)
            setLayout(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT)
        }
    }

    private fun addAsProject(path: String) {
        AlertDialog.Builder(activity).setTitle("Add as a project?")
            .setMessage("$path\n\nIt must be a git repository. Zips whose first folder has its name will update it.")
            .setPositiveButton("Add") { _, _ ->
                host.sendCommand("autoupdate:add:$path", "add project $path") { err ->
                    toast(if (err == null) "Sent. It appears under Tools > Project updates once the PC accepts it." else "Not sent: $err")
                }
            }.setNegativeButton("Cancel", null).show()
    }

    private fun fileMenu(path: String) {
        AlertDialog.Builder(activity).setTitle(path.substringAfterLast('\\'))
            .setItems(arrayOf("Get this file on the phone", "Copy path")) { _, which ->
                if (which == 0) askFetch(path) else copyText(path, "the path")
            }.setNegativeButton("Cancel", null).show()
    }

    /** Sends: fetch:<request id>|<file>   The PC checks it, answers, then uploads it in pieces; FileReceiver downloads them. */
    private fun askFetch(path: String) {
        if (path.isEmpty()) return
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        val name = path.substringAfterLast('\\').substringAfterLast('/')
        val req = UUID.randomUUID().toString().replace("-", "").take(10)
        pending[req] = Pending(req, "fetch", rootPath, listOf(name), SystemClock.elapsedRealtime())
        showTransfer("⏳ Asking the PC for $name…")
        host.sendCommand("fetch:$req|$path", "get file: $name") { err ->
            if (err != null && pending.remove(req) != null) showTransfer("✖ Not sent: $err")
        }
        ensurePolling()
    }

    private fun showTransfer(text: String) {
        transferLine.text = text
        transferLine.visibility = View.VISIBLE
        refreshExtractBar()
    }

    private val receiveListener = object : FileReceiver.Listener {
        override fun progress(req: String, text: String) = showTransfer(text)
        override fun done(req: String, name: String, where: String, open: Intent?) {
            showTransfer("✔ $name saved in $where")
            val b = AlertDialog.Builder(activity).setTitle("File received").setMessage("$name\n\nSaved in $where").setNegativeButton("OK", null)
            if (open != null) b.setPositiveButton("Open") { _, _ ->
                try { activity.startActivity(open) } catch (e: Exception) { toast("No app on this phone can open that file.") }
            }
            b.show()
        }
        override fun failed(req: String, why: String) {
            showTransfer("✖ $why")
            toast("Could not get the file: $why")
        }
    }

    private fun pickRoot() {
        val paths = roots.keys.toList()
        if (paths.isEmpty()) { toast("The PC has not sent a folder yet."); return }
        AlertDialog.Builder(activity)
            .setTitle("Folders received from the PC")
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
            if (pending.isEmpty() && !shown) return
            if (busy.compareAndSet(false, true)) {
                val reqs = pending.keys.toMutableList()
                if (shown) { reqs.add(PUSH); reqs.add(DESTS) }             // things the PC sends on its own: a folder, the saved folders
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
        ui.postDelayed(pollTick, if (pending.isEmpty()) 2500L else 1200L)
    }

    private fun expire() {
        val now = SystemClock.elapsedRealtime()
        val dead = pending.values.filter { now - it.startMs > (if (it.op == "extract") EXTRACT_TIMEOUT_MS else TIMEOUT_MS) }.map { it.req }
        if (dead.isEmpty()) return
        val wasExtract = dead.any { pending[it]?.op == "extract" }
        if (dead.any { pending[it]?.op == "fetch" }) showTransfer("✖ No answer from the PC - is the PC app running and online?")
        dead.forEach { pending.remove(it) }
        say(if (wasExtract) "No answer about the extraction - check the PC's log (it may still be working)."
            else "No answer from the PC after ${TIMEOUT_MS / 1000} s - is the PC app running and online?")
        rebuild()
    }

    private fun onAnswer(body: String) {
        val o = try { JSONObject(body) } catch (e: Exception) { say("The PC sent an answer that could not be read."); return }
        val reqId = o.optString("req")
        if (reqId == DESTS) { applyDests(o); return }
        val p: Pending
        if (reqId == PUSH) {                                        // the PC pressed "Choose folder & send"
            if (!o.optBoolean("ok", false)) return
            val stamp = o.optLong("stamp", 0L)
            if (stamp == prefs.getLong("fs_push_stamp", -1L)) return   // already received
            val path = o.optString("path")
            if (path.isEmpty()) return
            prefs.edit().putLong("fs_push_stamp", stamp).putBoolean("fs_hidden", o.optInt("hid", 0) == 1).apply()
            showHidden = o.optInt("hid", 0) == 1
            switchRoot(path)
            p = Pending(PUSH, "tree", path, emptyList(), 0L)
        } else {
            p = pending.remove(reqId) ?: return
        }
        if (!o.optBoolean("ok", false)) {
            val why = "PC: " + o.optString("err", "request failed")
            say(why)
            if (p.op == "extract" || p.op == "dest") toast(why)
            if (p.op == "fetch") showTransfer("✖ $why")
            rebuild()
            return
        }
        if (p.op == "extract") {                                    // the PC finished unzipping
            val done = o.optString("text", "Extracted.")
            say(done)
            toast(done)
            return
        }
        if (p.op == "dest") {                                       // a saved folder was added / removed (its new list follows)
            val done = o.optString("text", "Done.")
            say(done)
            Toast.makeText(activity, done, Toast.LENGTH_SHORT).show()
            ensurePolling()
            return
        }
        if (p.op == "fetch") {                                      // the PC accepted: now follow the upload
            val name = o.optString("name", p.names.firstOrNull() ?: "file")
            showTransfer("⏳ The PC is sending $name…")
            receiver.start(reqId, name, receiveListener)
            return
        }
        val now = System.currentTimeMillis()
        val clock = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(now))
        val cut = if (o.optBoolean("cut", false)) " (cut: too many items)" else ""
        if (p.op == "tree") {
            val tree = o.optJSONObject("tree") ?: return
            val rootNode = roots.getOrPut(p.rootPath) { FsNode(displayName(p.rootPath)) }
            val node = nodeUnder(rootNode, p.names) ?: run { say("That folder is no longer in the list."); rebuild(); return }
            node.children = mergeChildren(node.children, tree.optJSONArray("c"))
            node.unreadable = false
            say((if (reqId == PUSH) "Folders received from the PC " else "Folders updated ") + clock + cut)
        } else {
            val node = nodeAt(p.rootPath, p.names) ?: run { say("That folder is no longer in the list."); rebuild(); return }
            val folders = o.optJSONArray("folders") ?: JSONArray()
            val old = node.children?.associateBy { it.name } ?: emptyMap()
            node.children = MutableList(folders.length()) { i ->
                val r = folders.getJSONArray(i)                    // [name, modified]
                val nm = r.getString(0)
                val n = old[nm] ?: FsNode(nm)                      // known folders keep what the phone already knows about them
                n.mtime = r.optLong(1, 0L)
                n
            }
            val fa = o.optJSONArray("files") ?: JSONArray()
            val fl = MutableList(fa.length()) { i ->
                val r = fa.getJSONArray(i)
                FsFile(r.getString(0), r.optLong(1, -1L), r.optLong(2, 0L))      // [name, size, modified]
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
            n.mtime = j.optLong("m", n.mtime)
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
        if (n.mtime != 0L) o.put("m", n.mtime)
        val kids = n.children
        if (kids != null) {
            val a = JSONArray()
            for (k in kids) a.put(nodeToJson(k))
            o.put("c", a)
        }
        val fl = n.files
        if (fl != null) {
            val a = JSONArray()
            for (f in fl) a.put(JSONArray().put(f.name).put(f.size).put(f.mtime))
            o.put("f", a)
            o.put("t", n.filesMs)
        }
        if (n.unreadable) o.put("e", 1)
        return o
    }

    private fun nodeFromJson(o: JSONObject): FsNode {
        val n = FsNode(o.getString("n"))
        n.mtime = o.optLong("m", 0L)
        val c = o.optJSONArray("c")
        if (c != null) n.children = MutableList(c.length()) { nodeFromJson(c.getJSONObject(it)) }
        val f = o.optJSONArray("f")
        if (f != null) {
            n.files = MutableList(f.length()) { val r = f.getJSONArray(it); FsFile(r.getString(0), r.optLong(1, -1L), r.optLong(2, 0L)) }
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
        refreshExtractBar()
        for ((p, sv) in colScrolls) scrollMemo[p] = sv.scrollY
        colScrolls.clear()
        columnsHost.removeAllViews()
        val rootNode = roots[rootPath]
        if (rootNode == null) {
            val msg = if (pending.isNotEmpty()) "Waiting for the PC…"
                else "📂\n\nNo folder yet\n\nOn the PC open the Files tab, click \"Choose folder & send to phone\" and pick a folder. It shows up here by itself, and the phone remembers it."
            columnsHost.addView(TextView(activity).apply {
                text = msg; textSize = 14f; setTextColor(Ui.muted); gravity = Gravity.CENTER_HORIZONTAL
                setPadding(dp(24), dp(48), dp(24), 0); setLineSpacing(0f, 1.15f)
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
        strip.background = Ui.ripple(Ui.shape(Ui.chip, Ui.dpf(activity, 10), Ui.line, dp(1)), Ui.dpf(activity, 10))
        strip.contentDescription = "Go back to $label"
        strip.setOnClickListener { jumpTo(i) }
        columnsHost.addView(strip, LinearLayout.LayoutParams(dp(26), LinearLayout.LayoutParams.MATCH_PARENT).apply { setMargins(0, 0, dp(3), 0) })
    }

    private fun addColumn(i: Int, total: Int, names: List<String>, node: FsNode, label: String) {
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        val path = pathOf(names)
        val loading = pending.values.any { (it.op == "tree" || it.op == "list") && it.rootPath == rootPath && it.names == names }

        val col = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            background = Ui.shape(Ui.surface, Ui.dpf(activity, 20), Ui.line, dp(1))
        }
        Ui.clipRounded(col, Ui.dpf(activity, 20))
        val newest = i == total - 1
        val head = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Ui.chip)
        }
        head.addView(TextView(activity).apply {
            text = label; textSize = 12f; setTypeface(typeface, Typeface.BOLD)
            maxLines = 1; ellipsize = TextUtils.TruncateAt.MIDDLE
            setPadding(dp(6), 0, dp(2), 0)
            setOnLongClickListener { folderMenu(path); true }        // copy path / cd for the folder of this column
        }, LinearLayout.LayoutParams(0, wrap, 1f))
        head.addView(TextView(activity).apply {
            text = "📂"; textSize = 15f; gravity = Gravity.CENTER
            contentDescription = "Open $label in Explorer on the PC"
            setOnClickListener { openOnPc(path, "folder") }
        }, LinearLayout.LayoutParams(dp(30), dp(30)))
        head.addView(TextView(activity).apply {
            text = ">_"; textSize = 13f; gravity = Gravity.CENTER; setTextColor(Ui.primary); setTypeface(Typeface.MONOSPACE, Typeface.BOLD)
            contentDescription = "Open a terminal in $label on the PC"
            setOnClickListener { openOnPc(path, "terminal") }
        }, LinearLayout.LayoutParams(dp(30), dp(30)))
        head.addView(TextView(activity).apply {
            text = "↻"; textSize = 18f; gravity = Gravity.CENTER; setTextColor(Ui.primary)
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
        node.children?.sortedByDescending { it.mtime }?.forEach { c ->
            val selected = i < openNames.size && openNames[i] == c.name
            val count = if (c.children != null) (c.children?.size ?: 0) + (c.files?.size ?: 0) else -1
            val sub = if (count < 0) "" else if (count == 1) "1 item" else "$count items"
            val folderRow = if (newest) bigRow("📁", c.name, sub, selected, true) { openFolder(i, c.name) }
                else row("📁 ${c.name}", selected) { openFolder(i, c.name) }
            list.addView(folderRow.apply {
                setOnLongClickListener { folderMenu(join(path, c.name)); true }
            })
            rows++
        }
        val allFiles = node.files
        allFiles?.filter { matchesFilter(it.name) }?.sortedByDescending { it.mtime }?.forEach { f ->
            val full = join(path, f.name)
            list.addView(fileRow(f, full == selFile, newest) {
                selFile = if (selFile == full) "" else full         // tap again to un-select
                rebuild()
            }.apply { setOnLongClickListener { fileMenu(full); true } })
            rows++
        }
        if (rows == 0) {
            list.addView(note(
                if (allFiles != null && allFiles.isNotEmpty()) "No ${FILTERS[filterIdx]} here"
                else if (allFiles != null) "Empty"
                else if (node.children == null) "Not read yet. Tap ↻"
                else "No folders. Tap ↻ for files"
            ))
        }
        // the newest column takes the rest of the screen, the older ones are narrower "sidebars"
        columnsHost.addView(col, LinearLayout.LayoutParams(0, match, if (i == total - 1) 1.8f else 1f))
    }

    private fun note(t: String) = TextView(activity).apply {
        text = t; textSize = 12f; setTextColor(Ui.muted); setPadding(dp(6), dp(8), dp(4), dp(8))
    }

    private fun row(t: String, selected: Boolean, onClick: () -> Unit) = TextView(activity).apply {
        text = t; textSize = 13f; maxLines = 2; ellipsize = TextUtils.TruncateAt.END
        setTextColor(Ui.text)
        setPadding(dp(6), dp(9), dp(4), dp(9))
        if (selected) setBackgroundColor(Ui.soft)
        setOnClickListener { onClick() }
    }

    /** The newest column's row, as in the design: icon tile, name, small detail line, and an arrow for folders. */
    private fun bigRow(icon: String, title: String, sub: String, selected: Boolean, chevron: Boolean, onClick: () -> Unit): View {
        val row = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(60)
            setPadding(dp(12), dp(6), dp(12), dp(6))
            if (selected) setBackgroundColor(Ui.soft)
            setOnClickListener { onClick() }
        }
        val tile = TextView(activity).apply {
            text = icon; textSize = 16f; gravity = Gravity.CENTER
            background = Ui.shape(if (selected) Ui.surface else Ui.chip, Ui.dpf(activity, 10))
        }
        row.addView(tile, LinearLayout.LayoutParams(dp(38), dp(38)))
        val texts = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        texts.addView(TextView(activity).apply {
            text = title; textSize = 15f; maxLines = 1; ellipsize = TextUtils.TruncateAt.MIDDLE
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setTextColor(if (selected) Ui.onSoft else Ui.text)
        })
        if (sub.isNotEmpty()) texts.addView(TextView(activity).apply {
            text = sub; textSize = 12f; maxLines = 1; setTextColor(Ui.muted)
        })
        row.addView(texts, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { leftMargin = dp(12) })
        if (chevron) row.addView(TextView(activity).apply { text = "›"; textSize = 22f; setTextColor(Ui.muted) })
        return row
    }

    private fun fileRow(f: FsFile, selected: Boolean, newest: Boolean, onClick: () -> Unit): View {
        if (newest) {
            val info = listOf(fmtSize(f.size), fmtDate(f.mtime)).filter { it.isNotEmpty() }.joinToString("  ·  ")
            return bigRow(fileIcon(f.name), f.name, info, selected, false, onClick)
        }
        val sb = SpannableStringBuilder(fileIcon(f.name) + " " + f.name)
        val info = listOf(fmtSize(f.size), fmtDate(f.mtime)).filter { it.isNotEmpty() }.joinToString("  ·  ")
        if (info.isNotEmpty()) {
            val start = sb.length
            sb.append("\n").append(info)
            sb.setSpan(RelativeSizeSpan(0.8f), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            sb.setSpan(ForegroundColorSpan(Ui.muted), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        return TextView(activity).apply {
            text = sb; textSize = 13f; maxLines = 3; ellipsize = TextUtils.TruncateAt.END
            setTextColor(Ui.text)
            setPadding(dp(6), dp(7), dp(4), dp(7))
            if (selected) setBackgroundColor(Ui.soft)
            setOnClickListener { onClick() }
        }
    }

    private fun fmtDate(t: Long): String {
        if (t <= 0L) return ""
        val year = Calendar.getInstance().get(Calendar.YEAR)
        val fileYear = Calendar.getInstance().apply { timeInMillis = t * 1000 }.get(Calendar.YEAR)
        val pattern = if (year == fileYear) "d MMM HH:mm" else "d MMM yyyy"
        return SimpleDateFormat(pattern, Locale.getDefault()).format(Date(t * 1000))
    }

    /** 1 PDF, 2 ZIP, 3 video, 4 image, 5 anything else (matches the order of FILTERS). */
    private fun category(name: String): Int = when (name.substringAfterLast('.', "").lowercase(Locale.ROOT)) {
        "pdf" -> 1
        "zip" -> 2
        "mp4", "mkv", "avi", "mov", "wmv", "webm", "flv", "m4v", "3gp" -> 3
        "png", "jpg", "jpeg", "gif", "bmp", "webp", "heic", "tif", "tiff", "svg" -> 4
        else -> 5
    }

    private fun matchesFilter(name: String) = filterIdx == 0 || category(name) == filterIdx

    // ---------------- extract a zip on the PC ----------------

    private fun parseDests(a: JSONArray): List<Pair<String, String>> =
        (0 until a.length()).map { i ->
            val d = a.getJSONObject(i)
            Pair(d.optString("n"), d.optString("p"))
        }.filter { it.second.isNotEmpty() }

    /** The PC tells us which folders it has saved (sent whenever they change). */
    private fun applyDests(o: JSONObject) {
        if (!o.optBoolean("ok", false)) return
        val stamp = o.optLong("stamp", 0L)
        if (stamp == prefs.getLong("fs_dests_stamp", -1L)) return
        val arr = o.optJSONArray("dests") ?: JSONArray()
        dests = parseDests(arr)
        prefs.edit().putLong("fs_dests_stamp", stamp).putString("fs_dests", arr.toString()).apply()
        refreshExtractBar()
    }

    private fun zipName() = selFile.substringAfterLast('\\').substringAfterLast('/')

    /** The bottom card is there whenever a folder is shared, so saved folders can be managed any time. Extract only
     *  shows for a selected .zip, Get for any selected file. */
    private fun refreshExtractBar() {
        if (rootPath.isEmpty() && transferLine.visibility != View.VISIBLE) { extractBar.visibility = View.GONE; return }
        extractBar.visibility = View.VISIBLE
        val isZip = selFile.lowercase(Locale.ROOT).endsWith(".zip")
        extractLabel.visibility = if (selFile.isEmpty()) View.GONE else View.VISIBLE
        extractLabel.text = (if (isZip) "📦 " else fileIcon(zipName()) + " ") + zipName()
        extractRow.visibility = if (selFile.isEmpty()) View.GONE else View.VISIBLE
        getBtn.visibility = if (selFile.isEmpty()) View.GONE else View.VISIBLE
        extractBtn.visibility = if (isZip) View.VISIBLE else View.GONE
        if (dests.isEmpty()) {
            destChip.text = "Extract folders: none yet  ▾"
            extractBtn.isEnabled = false
            return
        }
        extractBtn.isEnabled = true
        val d = dests.firstOrNull { it.second == destPick } ?: dests[0]
        destPick = d.second
        destChip.text = "Into: " + destName(d) + "  ▾"
    }

    private fun confirmExtract() {
        val d = dests.firstOrNull { it.second == destPick } ?: dests.firstOrNull() ?: return
        val zip = selFile
        AlertDialog.Builder(activity)
            .setTitle("Extract on the PC?")
            .setMessage("${zipName()}\n\ninto\n${d.second}\n\nFiles that already exist there will be overwritten.")
            .setPositiveButton("Extract") { _, _ -> askExtract(d.second, zip) }
            .setNegativeButton("Cancel", null)
            .show()
    }

    /** Sends: extract:<request id>|<saved folder>|<zip file>   The PC answers when it has finished unzipping. */
    private fun askExtract(dest: String, zip: String) {
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        val req = UUID.randomUUID().toString().replace("-", "").take(10)
        val cmd = "extract:$req|$dest|$zip"
        pending[req] = Pending(req, "extract", rootPath, emptyList(), SystemClock.elapsedRealtime())
        say("Asking the PC to extract… it answers when it is finished.")
        host.sendCommand(cmd, "extract " + zip.substringAfterLast('\\').substringAfterLast('/')) { err ->
            if (err != null && pending.remove(req) != null) say("Not sent: $err")
        }
        ensurePolling()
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
        private val paint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = Ui.text; textSize = textPx }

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
        const val DESTS = "dests"                               // request id the PC uses for the list of saved folders
        const val EXTRACT_TIMEOUT_MS = 15 * 60_000L             // a big zip can take a while
        val FILTERS = listOf("All files", "PDF", "ZIP", "Videos", "Images", "Other")
        const val PUSH = "push"                                 // request id the PC uses for folders it sends unasked
        const val FILE = "fs_tree.json"
        const val TIMEOUT_MS = 60_000L                          // no answer after this long = failed
        const val ADD_ID = 9001                                 // drop-down entries after the saved folders
        const val REMOVE_ID = 9002
    }
}
