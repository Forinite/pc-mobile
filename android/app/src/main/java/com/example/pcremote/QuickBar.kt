package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.util.Log
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID
import kotlin.concurrent.thread

interface QuickHost {
    fun roomId(): String
    /** Send a text command to the PC. onDone(null) = sent, otherwise the reason. UI thread. */
    fun sendCommand(text: String, label: String, onDone: (String?) -> Unit)
    /** POST to a Supabase SQL function. Background thread only; throws on errors. */
    fun rpc(fn: String, body: JSONObject, timeoutMs: Int): String
}

/**
 * The phone's Quick bar: a floating round button on top of the app. Tap it and the groups drop down in a column (one icon per
 * website, plus Folders and Terminal); tap a group and its shortcuts open sideways. The shortcuts live on the server, the PC has the
 * same bar, and both work out groups and names with the same code (QuickNames.kt / quick.py).
 * The switch at the top chooses what a tap does: "PC" tells the PC to open it, "Phone" opens links on this phone instead.
 */
class QuickBar(private val activity: Activity, private val host: QuickHost) : FrameLayout(activity) {
    private val ui = Handler(Looper.getMainLooper())
    private val prefs = activity.getSharedPreferences("pc_remote", Context.MODE_PRIVATE)
    private fun dp(v: Int) = Ui.dp(activity, v)

    private var items: List<QuickItem> = emptyList()
    private var rev = -1L
    private var phoneMode = prefs.getBoolean("quick_phone", false)
    private var open = false
    private var group: String? = null
    private var lastQo = -1
    private var resumed = false
    private val busy = java.util.concurrent.atomic.AtomicBoolean(false)

    private val circle = TextView(activity)
    private val panel = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
    private var cx = 0f
    private var cy = 0f

    init {
        items = loadLocal()
        rev = prefs.getLong("quick_rev", -1L)
        val size = dp(CIRCLE_DP)
        circle.apply {
            text = "⚡"; textSize = 22f; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
            background = Ui.shape(Ui.primary, size / 2f)
            elevation = dp(6).toFloat()
            contentDescription = "Quick bar"
        }
        addView(panel, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        addView(circle, LayoutParams(size, size))
        cx = prefs.getFloat("quick_x", dp(12).toFloat()); cy = prefs.getFloat("quick_y", dp(220).toFloat())
        circle.setOnTouchListener(DragTap())
        panel.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> placePanel() }
        visibility = if (prefs.getBoolean("quick_on", true)) View.VISIBLE else View.GONE
        post { clampCircle(); render() }
    }

    // ---------------------------------------------------------------------- showing and hiding
    fun isOn(): Boolean = visibility == View.VISIBLE

    fun show() {
        prefs.edit().putBoolean("quick_on", true).apply()
        visibility = View.VISIBLE
        bringToFront()
        clampCircle(); render()
        refresh(true)
    }

    fun hide() {
        prefs.edit().putBoolean("quick_on", false).apply()
        open = false; group = null
        visibility = View.GONE
    }

    fun onResume() { resumed = true; ui.removeCallbacks(tick); ui.post(tick) }
    fun onPause() { resumed = false; ui.removeCallbacks(tick) }
    fun onRoomChanged() { lastQo = -1; rev = -1; items = emptyList(); group = null; saveLocal(); render(); refresh(true) }

    private val tick = object : Runnable {
        override fun run() { refresh(false); if (resumed) ui.postDelayed(this, SYNC_MS) }
    }

    // ---------------------------------------------------------------------- server sync
    /** Look for changes (and for "the PC wants the bar open") in the background. */
    private fun refresh(force: Boolean) {
        val room = host.roomId()
        if (room.isEmpty() || !busy.compareAndSet(false, true)) return
        thread {
            try {
                val r = JSONObject().put("p_room", room)
                val serverRev = host.rpc("quick_rev", r, 10000).trim().toLong()
                if (force || serverRev != rev) {
                    val rows = JSONArray(host.rpc("quick_list", JSONObject().put("p_room", room), 10000))
                    val list = (0 until rows.length()).map { i ->
                        val o = rows.getJSONObject(i)
                        QuickItem(o.getString("id"), o.getString("kind"), o.getString("target"), if (o.isNull("name")) "" else o.getString("name"))
                    }
                    activity.runOnUiThread { if (room == host.roomId()) { items = list; rev = serverRev; saveLocal(); render() } }
                }
                val st = JSONArray(host.rpc("fetch_status", r, 10000))
                if (st.length() > 0) {
                    val o = JSONObject(st.getJSONObject(0).optString("body", "{}"))
                    val qo = o.optInt("qo", 0)
                    activity.runOnUiThread {
                        if (lastQo >= 0 && qo > lastQo) show()          // the PC's "open the Quick bar" button
                        lastQo = qo
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "quick sync failed: ${e.message}")
                val sql = e.message?.contains("HTTP 404") == true
                if (sql) activity.runOnUiThread { Log.w(TAG, "run supabase/upgrade_v016.sql") }
            } finally {
                busy.set(false)
            }
        }
    }

    private fun loadLocal(): List<QuickItem> = try {
        val a = JSONArray(prefs.getString("quick_items", "[]"))
        (0 until a.length()).map { val o = a.getJSONObject(it); QuickItem(o.getString("id"), o.getString("kind"), o.getString("target"), o.optString("name", "")) }
    } catch (e: Exception) { emptyList() }

    private fun saveLocal() {
        val a = JSONArray()
        items.forEach { a.put(JSONObject().put("id", it.id).put("kind", it.kind).put("target", it.target).put("name", it.name)) }
        prefs.edit().putString("quick_items", a.toString()).putLong("quick_rev", rev).apply()
    }

    private fun push(fn: String, body: JSONObject) {
        val room = host.roomId()
        if (room.isEmpty()) return
        thread {
            try { rev = host.rpc(fn, body.put("p_room", room), 10000).trim().toLongOrNull() ?: rev; saveLocal() }
            catch (e: Exception) { Log.w(TAG, "quick change not saved: ${e.message}"); activity.runOnUiThread { toast("Could not save to the server: ${e.message?.take(60)}") } }
        }
    }

    // ---------------------------------------------------------------------- editing
    fun add(kind: String, targetIn: String, name: String = ""): Boolean {
        val target = if (kind == "url") QuickNames.normalizeUrl(targetIn) ?: return false else targetIn.trim()
        if (kind == "folder" && target.isEmpty()) return false
        if (items.any { it.kind == kind && it.target.trimEnd('/', '\\').equals(target.trimEnd('/', '\\'), true) }) { toast("Already in the Quick bar"); return false }
        val item = QuickItem(UUID.randomUUID().toString().replace("-", "").take(12), kind, target, name.trim())
        items = items + item
        saveLocal(); render()
        push("quick_put", JSONObject().put("p_id", item.id).put("p_kind", kind).put("p_target", target).put("p_name", if (item.name.isEmpty()) JSONObject.NULL else item.name))
        return true
    }

    /** Called by the Files screen: remember a folder on the PC. */
    fun addFolder(path: String) { if (add("folder", path)) toast("Added to the Quick bar") }

    private fun rename(item: QuickItem, name: String) {
        val n = name.trim()
        items = items.map { if (it.id == item.id) it.copy(name = n) else it }
        saveLocal(); render()
        push("quick_put", JSONObject().put("p_id", item.id).put("p_kind", item.kind).put("p_target", item.target).put("p_name", if (n.isEmpty()) JSONObject.NULL else n))
    }

    private fun remove(item: QuickItem) {
        items = items.filter { it.id != item.id }
        saveLocal(); render()
        push("quick_delete", JSONObject().put("p_id", item.id))
    }

    private fun QuickItem.copy(name: String) = QuickItem(id, kind, target, name)

    // ---------------------------------------------------------------------- acting on a shortcut
    private fun act(row: QuickRow) {
        if (phoneMode && row.kind == "url") {
            try { activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(row.target))) } catch (e: Exception) { toast("No app can open this link") }
            return
        }
        host.sendCommand("quick:run:${row.id}", "Quick bar: ${row.name}") { err -> if (err != null) toast("Not sent: $err") }
    }

    private fun rowMenu(row: QuickRow) {
        val opts = ArrayList<String>()
        opts.add("Open on the PC")
        if (row.kind == "url") opts.add("Open on this phone")
        opts.add("Rename…")
        if (row.custom) opts.add("Use the automatic name again")
        opts.add("Remove")
        AlertDialog.Builder(activity).setTitle(row.name).setItems(opts.toTypedArray()) { _, which ->
            when (opts[which]) {
                "Open on the PC" -> host.sendCommand("quick:run:${row.id}", "Quick bar: ${row.name}") { e -> if (e != null) toast("Not sent: $e") }
                "Open on this phone" -> try { activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(row.target))) } catch (e: Exception) { toast("No app can open this link") }
                "Rename…" -> ask("Rename shortcut", "Name", row.name) { rename(items.first { it.id == row.id }, it) }
                "Use the automatic name again" -> rename(items.first { it.id == row.id }, "")
                "Remove" -> remove(items.first { it.id == row.id })
            }
        }.setNegativeButton("Cancel", null).show()
    }

    private fun plusMenu() {
        AlertDialog.Builder(activity).setTitle("Add to the Quick bar")
            .setItems(arrayOf("A web link", "A folder on the PC", "A terminal on the PC")) { _, which ->
                when (which) {
                    0 -> {
                        val clip = try {
                            (activity.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).primaryClip?.getItemAt(0)?.text?.toString() ?: ""
                        } catch (e: Exception) { "" }
                        ask("Add a web link", "https://…", if (QuickNames.normalizeUrl(clip) != null) clip.trim() else "") {
                            if (!add("url", it)) toast("That is not a web address")
                        }
                    }
                    1 -> ask("Folder on the PC", "C:\\Users\\you\\Desktop\\project", "") { if (!add("folder", it)) toast("Type the folder's path (you can also long-press a folder in the Files tab)") }
                    else -> ask("Terminal on the PC", "Folder to open it in (empty = home folder)", "") { add("terminal", it) }
                }
            }.setNegativeButton("Cancel", null).show()
    }

    private fun ask(title: String, hint: String, initial: String, onOk: (String) -> Unit) {
        val input = EditText(activity).apply { setText(initial); this.hint = hint; inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI; setSingleLine() }
        Ui.styleField(input)
        val box = FrameLayout(activity).apply { setPadding(dp(20), dp(8), dp(20), 0); addView(input) }
        AlertDialog.Builder(activity).setTitle(title).setView(box)
            .setPositiveButton("OK") { _, _ -> onOk(input.text.toString()) }.setNegativeButton("Cancel", null).show()
    }

    private fun toast(msg: String) = android.widget.Toast.makeText(activity, msg, android.widget.Toast.LENGTH_SHORT).show()

    // ---------------------------------------------------------------------- drawing
    private fun badge(g: QuickGroup, selected: Boolean) = TextView(activity).apply {
        text = when (g.icon) { "folder" -> "📁"; "terminal" -> ">_"; else -> g.letter }
        textSize = if (g.icon == "letter") 18f else 15f
        typeface = Typeface.DEFAULT_BOLD; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
        background = Ui.shape(Color.parseColor(g.color), dp(14).toFloat(), if (selected) Color.WHITE else 0, if (selected) dp(2) else 0)
        contentDescription = g.title
        elevation = dp(3).toFloat()
    }

    private fun chip(label: String, onClick: () -> Unit, onLong: () -> Unit) = TextView(activity).apply {
        text = label; textSize = 13f; setTextColor(Color.WHITE); gravity = Gravity.CENTER; maxLines = 2
        setPadding(dp(14), 0, dp(14), 0)
        background = Ui.shape(BAR_BG, dp(14).toFloat())
        elevation = dp(3).toFloat()
        setOnClickListener { onClick() }
        setOnLongClickListener { onLong(); true }
    }

    private fun small(label: String, fill: Int, onClick: () -> Unit) = TextView(activity).apply {
        text = label; textSize = 13f; typeface = Typeface.DEFAULT_BOLD; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
        background = Ui.shape(fill, dp(14).toFloat()); setPadding(dp(12), 0, dp(12), 0)
        setOnClickListener { onClick() }
    }

    private fun visibleGroups(): List<QuickGroup> {
        val all = QuickNames.buildView(items)
        return if (phoneMode) all.filter { it.key.startsWith("u:") } else all
    }

    private fun onRight() = cx + dp(CIRCLE_DP) / 2f > width / 2f

    fun render() {
        panel.removeAllViews()
        if (!open) { panel.visibility = View.GONE; return }
        panel.visibility = View.VISIBLE
        val cell = dp(CELL_DP)
        val gap = dp(6)
        val right = onRight()
        panel.gravity = if (right) Gravity.END else Gravity.START

        // top: which bar this is (PC actions / phone shortcuts) and the close button
        val top = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val pcBtn = small("PC", if (!phoneMode) Ui.primary else BAR_BG) { setMode(false) }
        val phoneBtn = small("Phone", if (phoneMode) Ui.primary else BAR_BG) { setMode(true) }
        val close = small("✕", Ui.danger) { hide() }
        top.addView(pcBtn, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(34)))
        top.addView(phoneBtn, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(34)).apply { leftMargin = dp(4) })
        top.addView(close, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(34)).apply { leftMargin = dp(10) })
        panel.addView(top, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = gap })

        val col = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        val groups = visibleGroups()
        val maxPx = minOf((height * 0.55f).toInt(), dp(MAX_ROWS * (CELL_DP + 6)))
        for (g in groups) {
            val selected = g.key == group
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            val icon = badge(g, selected).apply { setOnClickListener { group = if (group == g.key) null else g.key; render() } }
            val chips = if (selected) HorizontalCap(activity, width - dp(CELL_DP + 40) - 0).apply {
                isHorizontalScrollBarEnabled = false
                val strip = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
                for (r in g.items) strip.addView(chip(r.name, { act(r) }, { rowMenu(r) }), LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, cell).apply { setMargins(gap / 2, 0, gap / 2, 0) })
                addView(strip)
            } else null
            if (right && chips != null) row.addView(chips, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, cell))
            row.addView(icon, LinearLayout.LayoutParams(cell, cell))
            if (!right && chips != null) row.addView(chips, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, cell))
            col.addView(row, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = gap })
        }
        if (groups.isEmpty()) {
            col.addView(TextView(activity).apply {
                text = if (phoneMode) "No links yet.\nTap + to add one." else "Nothing saved yet.\nTap + to add a link,\nfolder or terminal."
                textSize = 12f; setTextColor(Color.WHITE); setPadding(dp(12), dp(8), dp(12), dp(8)); background = Ui.shape(BAR_BG, dp(12).toFloat())
            })
        }
        panel.addView(VCap(activity, maxPx).apply { isVerticalScrollBarEnabled = false; addView(col) },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val plus = TextView(activity).apply {
            text = "+"; textSize = 22f; typeface = Typeface.DEFAULT_BOLD; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
            background = Ui.shape(BAR_BG, dp(14).toFloat()); contentDescription = "Add to the Quick bar"; setOnClickListener { plusMenu() }
        }
        panel.addView(plus, LinearLayout.LayoutParams(cell, cell).apply { gravity = if (right) Gravity.END else Gravity.START })
    }

    private fun setMode(phone: Boolean) {
        phoneMode = phone
        prefs.edit().putBoolean("quick_phone", phone).apply()
        if (group != null && visibleGroups().none { it.key == group }) group = null
        render()
    }

    // ---------------------------------------------------------------------- placing things on the screen
    private fun clampCircle() {
        val s = dp(CIRCLE_DP)
        if (width > 0) cx = cx.coerceIn(0f, (width - s).toFloat())
        if (height > 0) cy = cy.coerceIn(0f, (height - s).toFloat())
        circle.x = cx; circle.y = cy
        placePanel()
    }

    private fun placePanel() {
        if (panel.visibility != View.VISIBLE || width == 0) return
        val s = dp(CIRCLE_DP)
        val pw = panel.width
        val ph = panel.height
        panel.x = if (onRight()) (cx + s - pw).coerceAtLeast(0f) else cx.coerceAtMost((width - pw).coerceAtLeast(0).toFloat())
        val below = cy + s + dp(6)
        panel.y = if (below + ph <= height || cy < height / 2f) below else (cy - ph - dp(6)).coerceAtLeast(0f)
    }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) { super.onSizeChanged(w, h, ow, oh); clampCircle(); render() }

    /** The round button: a short tap opens / closes the bar, dragging moves it. */
    private inner class DragTap : OnTouchListener {
        private var dx = 0f; private var dy = 0f; private var sx = 0f; private var sy = 0f; private var moved = false
        override fun onTouch(v: View, e: MotionEvent): Boolean {
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> { sx = e.rawX; sy = e.rawY; dx = cx - e.rawX; dy = cy - e.rawY; moved = false }
                MotionEvent.ACTION_MOVE -> {
                    if (!moved && Math.abs(e.rawX - sx) + Math.abs(e.rawY - sy) > dp(8)) moved = true
                    if (moved) { cx = e.rawX + dx; cy = e.rawY + dy; clampCircle(); if (open) { open = false; group = null; render() } }
                }
                MotionEvent.ACTION_UP -> {
                    if (moved) prefs.edit().putFloat("quick_x", cx).putFloat("quick_y", cy).apply()
                    else { open = !open; if (!open) group = null; render(); if (open) refresh(false) }
                }
            }
            return true
        }
    }

    private class HorizontalCap(c: Context, private val maxPx: Int) : HorizontalScrollView(c) {
        override fun onMeasure(w: Int, h: Int) = super.onMeasure(MeasureSpec.makeMeasureSpec(maxPx.coerceAtLeast(0), MeasureSpec.AT_MOST), h)
    }

    private class VCap(c: Context, private val maxPx: Int) : ScrollView(c) {
        override fun onMeasure(w: Int, h: Int) = super.onMeasure(w, MeasureSpec.makeMeasureSpec(maxPx, MeasureSpec.AT_MOST))
    }

    private companion object {
        const val TAG = "PCRemote"
        const val CIRCLE_DP = 52
        const val CELL_DP = 46
        const val MAX_ROWS = 6
        const val SYNC_MS = 8000L
        val BAR_BG = 0xFF1F2937.toInt()
    }
}
