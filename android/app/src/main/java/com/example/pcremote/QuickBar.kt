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
import android.text.TextUtils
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
    private val kbSheet = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
    private val held = linkedSetOf<String>()                  // modifiers tapped on the keyboard, used by the next key
    private var kbFull = prefs.getBoolean("kb_full", false)   // false = the simple keyboard (default), true = every key
    private var keysOpen = false                              // the Keys tab is showing instead of a group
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
        addView(kbSheet, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM))
        addView(circle, LayoutParams(size, size))
        cx = prefs.getFloat("quick_x", dp(12).toFloat()); cy = prefs.getFloat("quick_y", dp(220).toFloat())
        circle.setOnTouchListener(DragTap())
        panel.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> placePanel() }
        visibility = if (prefs.getBoolean("quick_on", true)) View.VISIBLE else View.GONE
        post { clampCircle(); render() }
    }

    // ---------------------------------------------------------------------- showing and hiding
    /** The Quick bar button is switched on (the keyboard can show on its own even when it is off). */
    fun isOn(): Boolean = prefs.getBoolean("quick_on", true)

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
        closeKeyboard()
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
        background = Ui.shape(Color.parseColor(g.color), dp(14).toFloat(), if (selected) Ui.primary else 0, if (selected) dp(3) else 0)
        contentDescription = g.title
    }

    private fun visibleGroups(): List<QuickGroup> {
        val all = QuickNames.buildView(items)
        return if (phoneMode) all.filter { it.key.startsWith("u:") } else all
    }

    private fun onRight() = cx + dp(CIRCLE_DP) / 2f > width / 2f

    fun render() {
        panel.removeAllViews()
        circle.text = if (open) "✕" else "⚡"
        if (!open) { panel.visibility = View.GONE; return }
        panel.visibility = View.VISIBLE
        val match = ViewGroup.LayoutParams.MATCH_PARENT
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        val pw = minOf(dp(PANEL_DP), (width - dp(24)).coerceAtLeast(dp(220)))
        panel.layoutParams = LayoutParams(pw, wrap)
        panel.background = Ui.shape(Ui.surface, dp(20).toFloat(), Ui.line, dp(1))
        panel.elevation = dp(10).toFloat()
        panel.setPadding(dp(12), dp(12), dp(12), dp(12))
        val groups = visibleGroups()
        val keysOk = !phoneMode                                        // keys only make sense for the PC
        val showKeys = keysOpen && keysOk
        val selKey = if (showKeys) null else (groups.firstOrNull { it.key == group } ?: groups.firstOrNull())?.key

        // ---- header: PC / Phone switch and close
        val head = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val seg = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            background = Ui.shape(Ui.chip, dp(14).toFloat())
            setPadding(dp(3), dp(3), dp(3), dp(3))
        }
        fun segBtn(t: String, on: Boolean, onClick: () -> Unit) = TextView(activity).apply {
            text = t; textSize = 12.5f; gravity = Gravity.CENTER
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setTextColor(if (on) Color.WHITE else Ui.muted)
            background = if (on) Ui.shape(Ui.primary, dp(11).toFloat()) else null
            setPadding(dp(16), 0, dp(16), 0)
            setOnClickListener { onClick() }
        }
        seg.addView(segBtn("PC", !phoneMode) { setMode(false) }, LinearLayout.LayoutParams(wrap, dp(30)))
        seg.addView(segBtn("Phone", phoneMode) { setMode(true) }, LinearLayout.LayoutParams(wrap, dp(30)).apply { leftMargin = dp(2) })
        head.addView(seg)
        head.addView(View(activity), LinearLayout.LayoutParams(0, 1, 1f))
        head.addView(TextView(activity).apply {
            text = "✕"; textSize = 14f; gravity = Gravity.CENTER; setTextColor(Ui.muted); contentDescription = "Close the Quick bar"
            background = Ui.shape(Ui.chip, dp(17).toFloat())
            setOnClickListener { hide() }
        }, LinearLayout.LayoutParams(dp(34), dp(34)))
        panel.addView(head, LinearLayout.LayoutParams(match, wrap))

        // ---- tabs: one tile per group, plus the Keys tab (PC only)
        val tabs = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        for (g in groups) {
            tabs.addView(badge(g, g.key == selKey).apply { setOnClickListener { group = g.key; keysOpen = false; render() } },
                LinearLayout.LayoutParams(dp(CELL_DP), dp(CELL_DP)).apply { rightMargin = dp(8) })
        }
        if (keysOk) {
            tabs.addView(TextView(activity).apply {
                text = "⌨"; textSize = 20f; gravity = Gravity.CENTER; setTextColor(Ui.text); contentDescription = "Remote keys"
                background = Ui.shape(Ui.chip, dp(14).toFloat(), if (showKeys) Ui.primary else 0, if (showKeys) dp(2) else 0)
                setOnClickListener { keysOpen = true; render() }
            }, LinearLayout.LayoutParams(dp(CELL_DP), dp(CELL_DP)))
        }
        panel.addView(HorizontalScrollView(activity).apply { isHorizontalScrollBarEnabled = false; addView(tabs) },
            LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(12) })

        // ---- content: the group's shortcuts, or the keypad
        val body = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        if (showKeys) buildKeypad(body, pw - dp(24))
        else buildRows(body, groups.firstOrNull { it.key == selKey })
        val maxPx = minOf((height * 0.5f).toInt(), dp(340))
        panel.addView(VCap(activity, maxPx).apply { isVerticalScrollBarEnabled = false; addView(body) },
            LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(10) })

        // ---- footer: add something
        if (!showKeys) {
            panel.addView(UiButton(activity, UiKind.TONAL, radiusDp = 14).apply {
                text = "+  Add"; contentDescription = "Add to the Quick bar"; setOnClickListener { plusMenu() }
            }, LinearLayout.LayoutParams(match, dp(44)).apply { topMargin = dp(10) })
        }
    }

    /** The selected group's shortcuts as a list: name, a small detail line, tap to run, press and hold for more. */
    private fun buildRows(body: LinearLayout, g: QuickGroup?) {
        val match = ViewGroup.LayoutParams.MATCH_PARENT
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        if (g == null || g.items.isEmpty()) {
            body.addView(TextView(activity).apply {
                text = if (phoneMode) "No links yet.\nTap + Add to save one." else "Nothing saved yet.\nTap + Add for a link, folder or terminal."
                textSize = 13f; setTextColor(Ui.muted); setPadding(dp(4), dp(8), dp(4), dp(8))
            })
            return
        }
        body.addView(TextView(activity).apply {
            text = g.title; textSize = 13f; setTextColor(Ui.muted); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setPadding(dp(4), 0, 0, dp(4))
        })
        for (r in g.items) {
            val detail = when (r.kind) {
                "url" -> try { Uri.parse(r.target).host ?: r.target } catch (e: Exception) { r.target }
                "terminal" -> if (r.target.isBlank()) "Home folder" else r.target
                else -> r.target
            }
            val row = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                background = Ui.ripple(Ui.shape(Ui.chip, dp(12).toFloat()), dp(12).toFloat())
                setPadding(dp(12), dp(8), dp(12), dp(8))
                setOnClickListener { act(r) }
                setOnLongClickListener { rowMenu(r); true }
            }
            row.addView(TextView(activity).apply {
                text = r.name; textSize = 14f; setTextColor(Ui.text); maxLines = 1; ellipsize = TextUtils.TruncateAt.END
                typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            })
            row.addView(TextView(activity).apply {
                text = detail; textSize = 12f; setTextColor(Ui.muted); maxLines = 1; ellipsize = TextUtils.TruncateAt.MIDDLE
            })
            body.addView(row, LinearLayout.LayoutParams(match, wrap).apply { bottomMargin = dp(6) })
        }
    }

    /** Remote keys: a small keypad for the PC. Each press sends "keys:<key>" exactly like the Keyboard shortcuts sheet; press and hold repeats it 5 times ("up*5"). */
    private fun buildKeypad(body: LinearLayout, widthPx: Int) {
        val match = ViewGroup.LayoutParams.MATCH_PARENT
        fun key(label: String, keys: String, h: Int, size: Float = 15f) = TextView(activity).apply {
            text = label; textSize = size; gravity = Gravity.CENTER; setTextColor(Ui.text)
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            background = Ui.ripple(Ui.shape(Ui.chip, dp(12).toFloat()), dp(12).toFloat())
            contentDescription = "Key $label"
            setOnClickListener { performHapticFeedback(android.view.HapticFeedbackConstants.KEYBOARD_TAP); sendKey(keys, label) }
            setOnLongClickListener { sendKey("$keys*5", "$label x5"); true }
        }
        fun rowOf(items: List<Pair<String, String>>, h: Int, size: Float = 15f, top: Int = 6) {
            val r = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
            items.forEachIndexed { i, (l, k) ->
                r.addView(key(l, k, h, size), LinearLayout.LayoutParams(0, dp(h), 1f).apply { if (i > 0) leftMargin = dp(6) })
            }
            body.addView(r, LinearLayout.LayoutParams(match, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(top) })
        }
        rowOf(listOf("Esc" to "esc", "↑" to "up", "⌫" to "backspace"), 50, top = 0)
        rowOf(listOf("←" to "left", "⏎" to "enter", "→" to "right"), 50)
        rowOf(listOf("Tab" to "tab", "↓" to "down", "Space" to "space"), 50)
        rowOf(listOf("Del" to "delete", "Home" to "home", "End" to "end", "PgUp" to "pageup", "PgDn" to "pagedown"), 40, 12f, 10)
        rowOf(listOf("⏮" to "prevtrack", "⏯" to "playpause", "⏭" to "nexttrack", "🔉" to "volumedown", "🔊" to "volumeup", "🔇" to "volumemute"), 40, 14f)
        body.addView(UiButton(activity, UiKind.TONAL, radiusDp = 14).apply {
            text = "⌨  Full keyboard"; contentDescription = "Open the full PC keyboard"
            setOnClickListener { openKeyboard() }
        }, LinearLayout.LayoutParams(match, dp(44)).apply { topMargin = dp(10) })
        body.addView(TextView(activity).apply {
            text = "Press and hold a key to repeat it 5 times."
            textSize = 11f; setTextColor(Ui.muted); setPadding(dp(2), dp(8), 0, 0)
        })
    }

    // ---------------------------------------------------------------------- full keyboard
    fun openKeyboard() {
        open = false; group = null; render()
        buildKeyboard()
        circle.visibility = if (isOn()) View.VISIBLE else View.GONE     // keyboard only: no floating button when the Quick bar is off
        visibility = View.VISIBLE
        kbSheet.visibility = View.VISIBLE
        bringToFront()
    }

    private fun closeKeyboard() {
        kbSheet.visibility = View.GONE; held.clear()
        circle.visibility = View.VISIBLE
        if (!isOn()) visibility = View.GONE
    }

    /** A bottom sheet with a whole PC keyboard. Tap Ctrl / Shift / Alt / Win to hold it for the next key (Ctrl, then C = Ctrl+C). */
    private fun buildKeyboard() {
        val match = ViewGroup.LayoutParams.MATCH_PARENT
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        val r = dp(20).toFloat()
        kbSheet.removeAllViews()
        kbSheet.background = android.graphics.drawable.GradientDrawable().apply {
            setColor(Ui.surface); setStroke(dp(1), Ui.line); cornerRadii = floatArrayOf(r, r, r, r, 0f, 0f, 0f, 0f)
        }
        kbSheet.elevation = dp(12).toFloat()
        kbSheet.isClickable = true                                  // taps on the sheet's gaps must not fall through to the app
        kbSheet.setPadding(dp(8), dp(10), dp(8), dp(14))

        val head = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        head.addView(TextView(activity).apply {
            text = if (held.isEmpty()) "PC keyboard" else held.joinToString(" + ") { it.replaceFirstChar { c -> c.uppercase() } } + " + …"
            textSize = 14f; setTextColor(if (held.isEmpty()) Ui.text else Ui.primary); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setPadding(dp(6), 0, 0, 0)
        }, LinearLayout.LayoutParams(0, wrap, 1f))
        val seg = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            background = Ui.shape(Ui.chip, dp(13).toFloat())
            setPadding(dp(2), dp(2), dp(2), dp(2))
        }
        fun segBtn(t: String, on: Boolean, full: Boolean) = TextView(activity).apply {
            text = t; textSize = 12f; gravity = Gravity.CENTER
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setTextColor(if (on) Color.WHITE else Ui.muted)
            background = if (on) Ui.shape(Ui.primary, dp(11).toFloat()) else null
            setPadding(dp(12), 0, dp(12), 0)
            setOnClickListener { kbFull = full; prefs.edit().putBoolean("kb_full", full).apply(); buildKeyboard() }
        }
        seg.addView(segBtn("Simple", !kbFull, false), LinearLayout.LayoutParams(wrap, dp(28)))
        seg.addView(segBtn("Full", kbFull, true), LinearLayout.LayoutParams(wrap, dp(28)))
        head.addView(seg)
        head.addView(TextView(activity).apply {
            text = "✕"; textSize = 14f; gravity = Gravity.CENTER; setTextColor(Ui.muted); contentDescription = "Close the keyboard"
            background = Ui.shape(Ui.chip, dp(17).toFloat())
            setOnClickListener { closeKeyboard() }
        }, LinearLayout.LayoutParams(dp(34), dp(34)).apply { leftMargin = dp(8) })
        kbSheet.addView(head, LinearLayout.LayoutParams(match, wrap).apply { bottomMargin = dp(6) })

        data class K(val label: String, val name: String, val w: Float = 1f)
        fun letters(chars: String) = chars.map { K(it.toString(), it.toString()) }
        val mods = listOf("ctrl", "shift", "alt", "win")
        fun row(keys: List<K>, h: Int, size: Float = 14f) {
            val lay = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
            keys.forEachIndexed { i, k ->
                val isMod = k.name in mods
                val on = isMod && k.name in held
                val v = TextView(activity).apply {
                    text = k.label; textSize = size; gravity = Gravity.CENTER; maxLines = 1
                    typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
                    setTextColor(if (on) Ui.onSoft else Ui.text)
                    background = Ui.ripple(Ui.shape(if (on) Ui.soft else Ui.chip, dp(8).toFloat(), if (on) Ui.primary else 0, if (on) dp(2) else 0), dp(8).toFloat())
                    contentDescription = "Key ${k.label}"
                    setOnClickListener {
                        performHapticFeedback(android.view.HapticFeedbackConstants.KEYBOARD_TAP)
                        if (isMod) { if (!held.remove(k.name)) held.add(k.name) }
                        else {
                            val combo = (mods.filter { it in held } + k.name).joinToString("+")
                            sendKey(combo, if (held.isEmpty()) k.label else held.joinToString("+") { it.replaceFirstChar { c -> c.uppercase() } } + "+" + k.label)
                            held.clear()
                        }
                        buildKeyboard()
                    }
                    if (!isMod) setOnLongClickListener { sendKey("${k.name}*5", "${k.label} x5"); true }
                }
                lay.addView(v, LinearLayout.LayoutParams(0, dp(h), k.w).apply { if (i > 0) leftMargin = dp(3) })
            }
            kbSheet.addView(lay, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(3) })
        }
        if (kbFull) {
            row((1..12).map { K("F$it", "f$it") }, 32, 11f)
            row(listOf(K("Esc", "esc", 1.5f)) + letters("1234567890") + listOf(K("⌫", "backspace", 1.5f)), 42)
            row(listOf(K("Tab", "tab", 1.5f)) + letters("qwertyuiop") + listOf(K("Del", "delete", 1.5f)), 42)
            row(letters("asdfghjkl") + listOf(K("⏎", "enter", 1.8f)), 42)
            row(listOf(K("Shift", "shift", 1.6f)) + letters("zxcvbnm") + listOf(K(",", "comma"), K(".", "period")), 42)
            row(listOf(K("Ctrl", "ctrl", 1.3f), K("Win", "win", 1.2f), K("Alt", "alt", 1.2f), K("Space", "space", 4f),
                K("←", "left"), K("↑", "up"), K("↓", "down"), K("→", "right")), 42)
        } else {
            // simple: letters, Shift, Backspace, Space, Enter and the two basic modifiers; everything else is in Full or the Keys tab
            row(letters("qwertyuiop"), 44, 15f)
            row(letters("asdfghjkl"), 44, 15f)
            row(listOf(K("Shift", "shift", 1.5f)) + letters("zxcvbnm") + listOf(K("⌫", "backspace", 1.5f)), 44, 15f)
            row(listOf(K("Ctrl", "ctrl", 1.4f), K("Alt", "alt", 1.2f), K("Space", "space", 4f), K("⏎", "enter", 1.6f)), 44, 15f)
        }
    }

    private fun sendKey(keys: String, label: String) {
        host.sendCommand("keys:$keys", "key: $label") { err -> if (err != null) toast("Not sent: $err") }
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
        const val PANEL_DP = 300
        const val MAX_ROWS = 6
        const val SYNC_MS = 8000L
    }
}
