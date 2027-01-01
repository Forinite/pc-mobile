package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.graphics.Typeface
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.text.InputFilter
import android.text.InputType
import android.text.SpannableString
import android.text.Spanned
import android.text.TextUtils
import android.text.style.ForegroundColorSpan
import android.util.Base64
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

/** One project update on the PC (a zip being extracted into a project, then committed and pushed). */
data class AuJob(val id: Int, val zip: String, val project: String, val needMsg: Boolean, val state: String, val status: String)

/** What the PC last reported about itself (it reports every 5 seconds). */
data class PcStatus(
    val known: Boolean,              // the PC has reported at least once
    val online: Boolean,             // ...and the last report is recent
    val hasBattery: Boolean?,        // null = the PC does not know
    val ac: Boolean?,                // plugged in?
    val charging: Boolean,
    val percent: Int?,
    val overlayOn: Boolean,
    val overlaySecs: Int,
    val overlayVisible: Boolean,     // the wallpaper is covering the PC screen right now
    val awakeOn: Boolean,
    val awakeScreen: Boolean,
    val lidKeep: Boolean = false,
    val lockArmed: Boolean = false,  // v0.14: lock the PC's own keyboard/mouse while the phone is in control
    val lockEngaged: Boolean = false,
    val lockIdle: Int = 120,
    val streaming: Boolean = false,  // live view running on the PC
    val cursorOn: Boolean = true,    // remote cursor with a name tag
    val name: String = "",
    val quickBar: Boolean = false,   // the Quick bar is showing on the PC
    val auProjects: List<Pair<String, Boolean>> = emptyList(),   // registered projects and whether each updates automatically
    val auJobs: List<AuJob> = emptyList(),                        // project updates that are not finished
) {
    companion object {
        val UNKNOWN = PcStatus(false, false, null, null, false, null, false, 15, false, false, false)
    }
}

/** What the Tools screen needs from the rest of the app. */
interface ToolsHost {
    fun roomId(): String
    /** Send a text command to the PC. onDone(null) = sent, onDone("reason") = not sent. Called on the UI thread. */
    fun sendCommand(text: String, label: String, onDone: (String?) -> Unit)
    /** POST to a Supabase SQL function. Background thread only; throws on errors. */
    fun rpc(fn: String, body: JSONObject, timeoutMs: Int): String
    /** Open the phone's file picker; the chosen file comes back through ToolsScreen.startUpload(). */
    fun pickZip()
    /** The phone's own Quick bar (QuickBar.kt). */
    fun quickShown(): Boolean
    fun setQuickShown(on: Boolean)
    /** Called (UI thread) whenever a new status arrived, so other screens can show the small indicators too. */
    fun onStatus(status: PcStatus)
    /** Live (fast open connection) or Classic (the 2-second database way). */
    fun connLive(): Boolean
    fun setConnLive(on: Boolean)
    fun connInfo(): String
}

/** Two small indicators: is the PC online, is it charging. */
class StatusChips(context: Context) : LinearLayout(context) {
    private val online = chip()
    private val power = chip()

    init {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        addView(online)
        addView(power, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { setMargins(Ui.dp(context, 14), 0, 0, 0) })
        update(PcStatus.UNKNOWN)
    }

    private fun chip() = TextView(context).apply { textSize = 11f; maxLines = 1; setTextColor(Ui.muted) }

    private fun show(v: TextView, text: String, color: Int, colourFirst: Int) {
        val s = SpannableString(text)
        s.setSpan(ForegroundColorSpan(color), 0, colourFirst.coerceAtMost(text.length), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        v.text = s
        v.setTextColor(Ui.muted)
        v.contentDescription = text
    }

    fun update(s: PcStatus) {
        when {
            !s.known -> show(online, "●  PC: no report yet", Ui.muted, 1)
            s.online && s.lockEngaged -> show(online, "●  PC online  ·  🔒 its keyboard/mouse locked", Ui.ok, 1)
            s.online -> show(online, "●  PC online", Ui.ok, 1)
            else -> show(online, "●  PC offline", Ui.danger, 1)
        }
        val pct = if (s.percent != null) " ${s.percent}%" else ""
        val (text, color) = when {
            !s.known || !s.online -> Pair("⚡ Charging: unknown", Ui.muted)
            s.hasBattery == false -> Pair("🔌 No battery", Ui.muted)
            s.charging -> Pair("⚡ Charging$pct", Ui.ok)
            s.ac == true -> Pair("🔌 Plugged in$pct", Ui.ok)
            else -> Pair("🔋 On battery$pct", Ui.warn)
        }
        power.text = text
        power.setTextColor(color)
        power.contentDescription = text
    }
}

private data class ZipRow(val id: Long, val name: String, val size: Long, val status: String, val note: String, val created: String)

/**
 * The "Tools" screen:
 *  - Idle overlay: switch it on/off on the PC, set after how many seconds it appears, show / clear it right now.
 *  - Keep awake: stop the PC from going to sleep (and optionally keep its screen on).
 *  - Zip files: send a .zip from this phone to the PC, see the list of uploads and what happened to each one.
 * All of it is plain text commands to the PC (overlay:..., awake:..., zip:download:...), like everything else in the app.
 * The PC reports its state (online, charging, overlay and keep-awake settings) to the server every 5 seconds; this screen polls it.
 * A zip is uploaded in 512 KB pieces (base64) through Supabase; the PC downloads and re-assembles it and checks its SHA-256.
 */
class ToolsScreen(private val activity: Activity, private val host: ToolsHost) : ScrollView(activity) {
    private val ui = Handler(Looper.getMainLooper())
    private val content = LinearLayout(activity)
    val chips = StatusChips(activity)
    private var status = PcStatus.UNKNOWN
    private var resumed = false
    private var visibleNow = false
    private var zipTick = 0
    private var lastLocalChange = 0L                  // right after the user flips a switch, the PC's older report must not flip it back
    private var updating = false                      // true while switches are set from code, so their listeners stay quiet
    private val statusBusy = AtomicBoolean(false)
    private val zipBusy = AtomicBoolean(false)
    private val uploading = AtomicBoolean(false)
    private var hintShown = false
    private var zips = listOf<ZipRow>()
    private var lastZipStatus = HashMap<Long, String>()
    private var zipBaseline = false                   // false until the first list arrived: what is already there is not news

    private lateinit var stateLine: TextView
    private lateinit var offlineNote: TextView
    private lateinit var overlaySwitch: Switch
    private lateinit var delayInput: EditText
    private lateinit var awakeSwitch: Switch
    private lateinit var puHost: LinearLayout
    private var puSig = "\u0000"
    private val puTyped = HashMap<Int, String>()      // what was typed for each waiting update, kept while the list redraws
    private val puSent = HashMap<String, Long>()      // waiting updates answered from this phone -> when
    private lateinit var connSwitch: Switch
    private lateinit var connLine: TextView
    private lateinit var lidSwitch: Switch
    private lateinit var quickPcSwitch: Switch
    private lateinit var quickPhoneSwitch: Switch
    private lateinit var screenSwitch: Switch
    private lateinit var lockSwitch: Switch
    private lateinit var lockIdleInput: EditText
    private lateinit var lockLine: TextView
    private lateinit var cursorSwitch: Switch
    private lateinit var nameInput: EditText
    private lateinit var progressText: TextView
    private lateinit var progressBar: ProgressBar
    private lateinit var zipList: LinearLayout
    private lateinit var sendBtn: UiButton

    private val tick = object : Runnable {
        override fun run() {
            if (!resumed) return
            val room = host.roomId()
            if (room.isNotEmpty()) {
                if (statusBusy.compareAndSet(false, true)) thread { try { fetchStatus(room) } finally { statusBusy.set(false) } }
                zipTick++
                if ((visibleNow || zipTick % 2 == 0) && zipBusy.compareAndSet(false, true)) {      // the list is looked at every 3 s while shown, every 6 s otherwise
                    thread { try { fetchZips(room) } finally { zipBusy.set(false) } }
                }
            }
            ui.postDelayed(this, 3000)
        }
    }

    init { build() }

    // ---------------- lifecycle (called by MainActivity) ----------------

    fun onResume() { resumed = true; ui.removeCallbacks(tick); ui.post(tick) }
    fun onPause() { resumed = false; ui.removeCallbacks(tick) }
    fun onShown(visible: Boolean) { visibleNow = visible; if (visible) { refreshNow(); refreshConn() } }

    /** Update the Connection card (Live or Classic, and how it is going). */
    fun refreshConn() {
        if (!::connLine.isInitialized) return
        connLine.text = host.connInfo()
        if (connSwitch.isChecked != host.connLive()) { updating = true; connSwitch.isChecked = host.connLive(); updating = false }
    }

    /** Paired with a different PC: forget everything about the old one. */
    fun onRoomChanged() {
        zips = listOf(); lastZipStatus.clear(); zipBaseline = false
        puSent.clear()
        applyStatus(PcStatus.UNKNOWN)
        rebuildZipList()
        refreshNow()
    }

    private fun refreshNow() { if (resumed) { ui.removeCallbacks(tick); ui.post(tick) } }

    // ---------------- layout ----------------

    private fun dp(v: Int) = (v * activity.resources.displayMetrics.density).toInt()
    private fun toast(msg: String) = Toast.makeText(activity, msg, Toast.LENGTH_LONG).show()

    private fun label(t: String, size: Float = 14f, color: Int = Ui.text) = TextView(activity).apply { text = t; textSize = size; setTextColor(color) }

    /** A bold heading with a muted hint, then a rounded card; the rows added to the card are separated by hairlines. */
    private fun section(title: String, hint: String): LinearLayout {
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        val head = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(4), 0, dp(4), 0) }
        head.addView(label(title, 15f).apply { typeface = Typeface.create("sans-serif-medium", Typeface.BOLD) })
        head.addView(label(hint, 12f, Ui.muted).apply { setPadding(0, dp(2), 0, 0) })
        content.addView(head, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(18) })
        val card = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            background = Ui.shape(Ui.surface, Ui.dpf(activity, 18), Ui.line, dp(1))
            setPadding(dp(16), dp(4), dp(16), dp(12))
            showDividers = LinearLayout.SHOW_DIVIDER_MIDDLE
            dividerDrawable = GradientDrawable().apply { setColor(Ui.line); setSize(0, dp(1)) }
        }
        content.addView(card, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
        return card
    }

    private fun switchRow(text: String): Switch = Switch(activity).apply {
        this.text = text
        textSize = 14f
        setTextColor(Ui.text)
        setPadding(0, dp(12), 0, dp(12))
        val states = arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf())
        val off = if (Ui.dark) 0xFF3A4350.toInt() else 0xFFCBD5E1.toInt()
        thumbTintList = ColorStateList(states, intArrayOf(Color.WHITE, Color.WHITE))
        trackTintList = ColorStateList(states, intArrayOf(Ui.primary, off))
    }

    private fun build() {
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        isFillViewport = false
        content.orientation = LinearLayout.VERTICAL
        content.setPadding(dp(16), dp(8), dp(16), dp(16))
        addView(content, FrameLayout.LayoutParams(match, wrap))

        // header: the two small indicators and what the PC says about itself
        content.addView(chips, LinearLayout.LayoutParams(match, wrap))
        stateLine = label("", 12f, Ui.muted).apply { setPadding(0, dp(4), 0, 0) }
        content.addView(stateLine, LinearLayout.LayoutParams(match, wrap))
        offlineNote = label("The PC app is not reporting (is it running and online?). Changes made here only reach it when it is.", 12f, Ui.warn).apply {
            setPadding(0, dp(4), 0, 0); visibility = View.GONE
        }
        content.addView(offlineNote, LinearLayout.LayoutParams(match, wrap))

        // ---- connection ----
        val cn = section("Connection",
            "Live keeps one open connection to the PC while this app is on screen: buttons act at once and the Live view is a real stream. Classic is the original way: commands wait in the database and the PC picks them up about every 2 seconds. If Live is not available (older PC app, PC offline) the app quietly uses Classic. Switch whenever you like.")
        connSwitch = switchRow("Fast Live connection")
        connSwitch.isChecked = host.connLive()
        connSwitch.setOnCheckedChangeListener { _, on -> if (!updating) host.setConnLive(on) }
        cn.addView(connSwitch)
        connLine = label(host.connInfo(), 12f, Ui.muted).apply { setPadding(0, dp(4), 0, 0) }
        cn.addView(connLine)

        // ---- idle overlay ----
        val ov = section("Idle overlay",
            "Covers the whole PC screen with a wallpaper when nobody is using it. Any command you send from the Remote screen clears it first, so screenshots show the real screen. It comes back after the idle time.")
        overlaySwitch = switchRow("Overlay active")
        overlaySwitch.setOnCheckedChangeListener { _, on ->
            if (!updating) send(if (on) "overlay:on" else "overlay:off", "overlay " + if (on) "on" else "off")
        }
        ov.addView(overlaySwitch)
        val delayRow = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        delayRow.addView(label("Appears after", 14f))
        delayInput = EditText(activity).apply {
            inputType = InputType.TYPE_CLASS_NUMBER
            setText("15")
            gravity = Gravity.CENTER
            maxLines = 1
            filters = arrayOf<InputFilter>(InputFilter.LengthFilter(4))
        }
        Ui.styleField(delayInput); delayInput.minHeight = dp(40)
        delayRow.addView(delayInput, LinearLayout.LayoutParams(dp(76), wrap).apply { setMargins(dp(8), 0, dp(8), 0) })
        delayRow.addView(label("seconds", 14f))
        delayRow.addView(UiButton(activity, UiKind.TONAL, compact = true).apply {
            text = "Set"
            setOnClickListener { setDelay() }
        }, LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(dp(10), 0, 0, 0) })
        ov.addView(delayRow, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })
        val ovBtns = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        ovBtns.addView(UiButton(activity, UiKind.TONAL, radiusDp = 14).apply {
            text = "Show now"; setOnClickListener { send("overlay:show", "overlay: show now") }
        }, LinearLayout.LayoutParams(0, dp(48), 1f))
        ovBtns.addView(UiButton(activity, UiKind.OUTLINE, radiusDp = 14).apply {
            text = "Clear now"; setOnClickListener { send("overlay:hide", "overlay: clear now") }
        }, LinearLayout.LayoutParams(0, dp(48), 1f).apply { setMargins(dp(8), 0, 0, 0) })
        ov.addView(ovBtns, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(10) })

        // ---- remote control: lock the PC's own keyboard / mouse, remote cursor with your name ----
        val rc = section("Remote control",
            "Lock: while you control the PC from here, its own keyboard and mouse do nothing (your commands still work). It ends by itself after the time below without commands. At the PC, the secret unlock keys set in the PC app give it back, and Ctrl+Alt+Del always works.")
        lockSwitch = switchRow("Lock the PC's keyboard and mouse while I control it")
        lockSwitch.setOnCheckedChangeListener { _, on ->
            if (!updating) send(if (on) "lock:on" else "lock:off", "input lock " + if (on) "on" else "off")
        }
        rc.addView(lockSwitch)
        val idleRow = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        idleRow.addView(label("Unlock after", 14f))
        lockIdleInput = EditText(activity).apply {
            inputType = InputType.TYPE_CLASS_NUMBER; setText("120"); gravity = Gravity.CENTER; maxLines = 1
            filters = arrayOf<InputFilter>(InputFilter.LengthFilter(5))
        }
        Ui.styleField(lockIdleInput); lockIdleInput.minHeight = dp(40)
        idleRow.addView(lockIdleInput, LinearLayout.LayoutParams(dp(76), wrap).apply { setMargins(dp(8), 0, dp(8), 0) })
        idleRow.addView(label("s idle", 14f))
        idleRow.addView(UiButton(activity, UiKind.TONAL, compact = true).apply {
            text = "Set"; setOnClickListener { setLockIdle() }
        }, LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(dp(10), 0, 0, 0) })
        rc.addView(idleRow, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })
        lockLine = label("", 12f, Ui.muted).apply { setPadding(0, dp(6), 0, dp(4)) }
        rc.addView(lockLine)
        cursorSwitch = switchRow("Show my cursor and name on the PC")
        cursorSwitch.setOnCheckedChangeListener { _, on ->
            if (!updating) send(if (on) "cursor:on" else "cursor:off", "remote cursor " + if (on) "on" else "off")
        }
        rc.addView(cursorSwitch)
        val nameRow = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        nameInput = EditText(activity).apply {
            hint = "Name on the cursor"; maxLines = 1; inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS
            filters = arrayOf<InputFilter>(InputFilter.LengthFilter(24))
            setText(activity.getSharedPreferences("pc_remote", Context.MODE_PRIVATE).getString("cursor_name", "") ?: "")
        }
        Ui.styleField(nameInput); nameInput.minHeight = dp(40)
        nameRow.addView(nameInput, LinearLayout.LayoutParams(0, wrap, 1f))
        nameRow.addView(UiButton(activity, UiKind.TONAL, compact = true).apply {
            text = "Save"; setOnClickListener { saveName() }
        }, LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(dp(10), 0, 0, 0) })
        rc.addView(nameRow, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })

        // ---- keep awake ----
        val aw = section("Keep the PC awake",
            "Stops Windows from going to sleep by itself. Nothing extra runs on the PC; closing the PC app ends it. (It cannot stop a sleep you ask for, like the power button.)")
        awakeSwitch = switchRow("Prevent sleep")
        awakeSwitch.setOnCheckedChangeListener { _, on ->
            if (!updating) send(if (on) "awake:on" else "awake:off", "keep awake " + if (on) "on" else "off")
        }
        aw.addView(awakeSwitch)
        screenSwitch = switchRow("Keep the screen on too")
        screenSwitch.setOnCheckedChangeListener { _, on ->
            if (!updating) send(if (on) "awake:screen:on" else "awake:screen:off", "keep screen on " + if (on) "on" else "off")
        }
        aw.addView(screenSwitch)
        lidSwitch = switchRow("Keep running with the laptop lid closed")
        lidSwitch.setOnCheckedChangeListener { _, on ->
            if (!updating) send(if (on) "lid:on" else "lid:off", "lid closed: " + if (on) "keep running" else "sleep as normal")
        }
        aw.addView(lidSwitch)

        // ---- project updates: projects, where each new zip goes, and the commit message - all from here ----
        val pu = section("Project updates",
            "Projects are set up on the PC (Projects tab) or added here from a shared folder. An Automatic project is updated from any new zip whose first folder has its name: the PC extracts it, asks for a commit message and pushes. While an update waits you can choose its project and type the message here instead of at the PC.")
        puHost = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        pu.addView(puHost, LinearLayout.LayoutParams(match, wrap))
        pu.addView(UiButton(activity, UiKind.OUTLINE, radiusDp = 14).apply { text = "Add a project from a shared folder…"; setOnClickListener { addProjectDialog() } },
            LinearLayout.LayoutParams(match, dp(44)).apply { topMargin = dp(10) })
        renderProjects(PcStatus.UNKNOWN)

        // ---- quick bar ----
        val qb = section("Quick bar",
            "A floating button with your saved links, folders and terminals. Each side (phone, PC) can be hidden on its own; the button below brings both back.")
        quickPhoneSwitch = switchRow("Show the Quick bar on this phone")
        quickPhoneSwitch.isChecked = host.quickShown()
        quickPhoneSwitch.setOnCheckedChangeListener { _, on -> if (!updating) host.setQuickShown(on) }
        qb.addView(quickPhoneSwitch)
        quickPcSwitch = switchRow("Show the Quick bar on the PC")
        quickPcSwitch.setOnCheckedChangeListener { _, on ->
            if (!updating) send(if (on) "quickbar:on" else "quickbar:off", "quick bar on the PC: " + if (on) "shown" else "hidden")
        }
        qb.addView(quickPcSwitch)
        qb.addView(UiButton(activity, UiKind.TONAL, radiusDp = 14).apply {
            text = "Open the Quick bar on both"
            setOnClickListener {
                host.setQuickShown(true); quickPhoneSwitch.isChecked = true
                send("quickbar:on", "quick bar on the PC: shown")
            }
        }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(44)).apply { topMargin = dp(8) })

        // ---- zip upload ----
        val zp = section("Send zip files to the PC",
            "Pick a .zip (up to ${fmtSize(MAX_ZIP_BYTES)}). The PC app shows it in its Zips tab, where you click Download - or tap a file below to make the PC download it. Keep this app open while it uploads.")
        val zipBtns = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        sendBtn = UiButton(activity, UiKind.PRIMARY, radiusDp = 14).apply { text = "📦  Send a zip…"; setOnClickListener { pick() } }
        zipBtns.addView(sendBtn, LinearLayout.LayoutParams(0, dp(48), 1.2f))
        zipBtns.addView(UiButton(activity, UiKind.TONAL, radiusDp = 14).apply { text = "Download all waiting"; setOnClickListener { downloadAll() } },
            LinearLayout.LayoutParams(0, dp(48), 1f).apply { setMargins(dp(8), 0, 0, 0) })
        zp.addView(zipBtns, LinearLayout.LayoutParams(match, wrap))
        progressText = label("", 12f, Ui.muted).apply { setPadding(0, dp(8), 0, dp(2)); visibility = View.GONE }
        zp.addView(progressText, LinearLayout.LayoutParams(match, wrap))
        progressBar = ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal).apply { max = 100; visibility = View.GONE }
        zp.addView(progressBar, LinearLayout.LayoutParams(match, dp(8)))
        zipList = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        zp.addView(zipList, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(10) })
        rebuildZipList()
        applyStatus(PcStatus.UNKNOWN)
    }

    // ---------------- commands ----------------

    /** Send one command; if it could not be sent, put the switches back to what the PC reported. */
    private fun send(command: String, label: String) {
        lastLocalChange = System.currentTimeMillis()
        host.sendCommand(command, label) { err ->
            if (err != null) {
                lastLocalChange = 0L
                applyStatus(status)
            }
        }
    }

    private fun setDelay() {
        val n = delayInput.text.toString().trim().toIntOrNull()
        if (n == null || n < MIN_DELAY || n > MAX_DELAY) { toast("Enter a time between $MIN_DELAY and $MAX_DELAY seconds."); return }
        (activity.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(delayInput.windowToken, 0)
        delayInput.clearFocus()
        send("overlay:delay:$n", "overlay after $n s")
        toast("Overlay will appear after $n seconds of inactivity.")
    }

    private fun setLockIdle() {
        val n = lockIdleInput.text.toString().trim().toIntOrNull()
        if (n == null || n < 10 || n > 14400) { toast("Enter a time between 10 and 14400 seconds (4 hours)."); return }
        (activity.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(lockIdleInput.windowToken, 0)
        lockIdleInput.clearFocus()
        send("lock:idle:$n", "input lock ends after $n s")
        toast("The lock will end $n seconds after your last command.")
    }

    private fun saveName() {
        val n = nameInput.text.toString().replace(Regex("[\\x00-\\x1f]"), "").trim().take(24)
        (activity.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(nameInput.windowToken, 0)
        nameInput.clearFocus()
        activity.getSharedPreferences("pc_remote", Context.MODE_PRIVATE).edit().putString("cursor_name", n).apply()
        send("name:$n", "cursor name: $n")
        toast(if (n.isEmpty()) "The cursor on the PC shows no name." else "The cursor on the PC now shows \"$n\".")
    }

    // ---------------- status ----------------

    private fun parseStatus(row: JSONObject): PcStatus {
        val age = row.optDouble("age_s", 9999.0)
        val o = try { JSONObject(row.optString("body", "{}")) } catch (e: Exception) { JSONObject() }
        fun flag(k: String): Boolean? = if (o.isNull(k)) null else o.optBoolean(k)
        return PcStatus(
            known = true, online = age <= ONLINE_MAX_AGE_S,
            hasBattery = flag("hb"), ac = flag("ac"), charging = flag("chg") == true,
            percent = if (o.isNull("bat")) null else o.optInt("bat"),
            overlayOn = o.optBoolean("ov"), overlaySecs = o.optInt("ovs", 15), overlayVisible = o.optBoolean("ovv"),
            awakeOn = o.optBoolean("aw"), awakeScreen = o.optBoolean("awd"), lidKeep = o.optBoolean("lid"),
            lockArmed = o.optBoolean("lk"), lockEngaged = o.optBoolean("lke"), lockIdle = o.optInt("lki", 120),
            streaming = o.optBoolean("st"), cursorOn = o.optBoolean("cu", true), name = o.optString("nm", ""),
            quickBar = o.optBoolean("qb"),
            auProjects = o.optJSONArray("aup")?.let { a -> (0 until a.length()).mapNotNull { i -> a.optJSONArray(i)?.let { r -> Pair(r.optString(0), r.optInt(1) == 1) } } } ?: emptyList(),
            auJobs = o.optJSONArray("auj")?.let { a -> (0 until a.length()).mapNotNull { i -> a.optJSONArray(i)?.let { r -> AuJob(r.optInt(0), r.optString(1), r.optString(2), r.optInt(3) == 1, r.optString(4), r.optString(5)) } } } ?: emptyList(),
        )
    }

    private fun fetchStatus(room: String) {
        try {
            val rows = JSONArray(host.rpc("fetch_status", JSONObject().put("p_room", room), 10000))
            val st = if (rows.length() == 0) PcStatus.UNKNOWN else parseStatus(rows.getJSONObject(0))
            activity.runOnUiThread { if (room == host.roomId()) applyStatus(st) }
        } catch (e: Exception) {
            Log.w(TAG, "status fetch failed: ${e.message}")
            val needsSql = e.message?.contains("HTTP 404") == true
            activity.runOnUiThread {
                if (room != host.roomId()) return@runOnUiThread
                applyStatus(status.copy(online = false))              // cannot reach the server: we cannot claim the PC is online
                if (needsSql && !hintShown) { hintShown = true; toast("PC status and zip upload need supabase/upgrade_features.sql (run it once in Supabase).") }
            }
        }
    }

    private fun addProjectDialog() {
        val box = EditText(activity).apply { hint = "Full folder path on the PC, e.g. C:\\Users\\me\\projects\\my-app"; inputType = android.text.InputType.TYPE_CLASS_TEXT }
        Ui.styleField(box)
        AlertDialog.Builder(activity).setTitle("Add a project").setMessage("The folder must be a git repository inside a folder shared from the PC.")
            .setView(box).setPositiveButton("Add") { _, _ ->
                val p = box.text.toString().trim()
                if (p.isNotEmpty()) send("autoupdate:add:$p", "add project $p")
            }.setNegativeButton("Cancel", null).show()
    }

    /** Answered a moment ago (or, with no project yet, at all: the PC keeps the message)? Then do not ask again. */
    private fun answered(j: AuJob): Boolean {
        val at = puSent["${j.id}:${j.zip}"] ?: return false
        return !j.needMsg || System.currentTimeMillis() - at < 20000
    }

    fun waitingUpdates(s: PcStatus): List<AuJob> =
        if (!s.online) emptyList() else s.auJobs.filter { (it.needMsg || it.state == "unmatched") && !answered(it) }

    /** msg == null: use the default commit message. */
    fun answerUpdate(j: AuJob, msg: String?) {
        val key = "${j.id}:${j.zip}"
        if (answered(j)) return
        puSent[key] = System.currentTimeMillis()
        puTyped.remove(j.id)
        val cmd = if (msg == null) "autoupdate:jskip:${j.id}" else "autoupdate:jmsg:${j.id}:$msg"
        host.sendCommand(cmd, if (msg == null) "default commit message" else "commit message: $msg") { err ->
            if (err != null) { puSent.remove(key); if (msg != null) puTyped[j.id] = msg; toast("Not sent: $err") }
            puSig = ""; applyStatus(status)
        }
        puSig = ""; applyStatus(status)
    }

    /** Redraw the projects and the waiting updates (only when something changed, so typing is not interrupted). */
    private fun renderProjects(s: PcStatus) {
        val sig = s.auProjects.joinToString("|") { "${it.first}:${it.second}" } + "#" + s.auJobs.joinToString("|") { "${it.id}:${it.project}:${it.needMsg}:${it.state}:${it.status}:${answered(it)}" }
        if (sig == puSig) return
        puSig = sig
        puHost.removeAllViews()
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        if (s.auProjects.isEmpty()) puHost.addView(label(if (s.known) "No projects yet." else "Waiting for the PC to report.", 13f, Ui.muted))
        for ((name, auto) in s.auProjects) {
            val sw = switchRow("$name  -  automatic")
            updating = true; sw.isChecked = auto; updating = false
            sw.setOnCheckedChangeListener { _, on -> if (!updating) send("autoupdate:auto:$name:${if (on) "on" else "off"}", "$name automatic ${if (on) "on" else "off"}") }
            puHost.addView(sw)
        }
        for (j in s.auJobs) {
            val card = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(10), dp(12), dp(10))
                background = Ui.shape(Ui.chip, Ui.dpf(activity, 14))
            }
            card.addView(label(j.zip, 14f).apply { typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL) })
            card.addView(label(j.status, 12f, Ui.muted))
            val choose = UiButton(activity, UiKind.TONAL, compact = true, radiusDp = 12).apply {
                text = if (j.project.isEmpty()) "Choose the project…" else "Project: ${j.project}  ▾"
                setOnClickListener {
                    val names = s.auProjects.map { it.first }
                    if (names.isEmpty()) toast("No projects yet.")
                    else AlertDialog.Builder(activity).setTitle("Update which project?").setItems(names.toTypedArray()) { _, k ->
                        send("autoupdate:target:${j.id}:${names[k]}", "${j.zip} -> ${names[k]}")
                    }.show()
                }
            }
            card.addView(choose, LinearLayout.LayoutParams(wrap, dp(40)).apply { topMargin = dp(8) })
            val askMsg = (j.needMsg || j.state == "unmatched" || j.project.isEmpty()) && !answered(j)
            val input = EditText(activity).apply {
                hint = "Commit message"; maxLines = 3
                inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
                setText(puTyped[j.id] ?: "")
                addTextChangedListener(object : android.text.TextWatcher {
                    override fun beforeTextChanged(a: CharSequence?, b: Int, c: Int, d: Int) {}
                    override fun onTextChanged(a: CharSequence?, b: Int, c: Int, d: Int) {}
                    override fun afterTextChanged(e: android.text.Editable?) { puTyped[j.id] = e.toString() }
                })
            }
            Ui.styleField(input); input.minHeight = dp(44)
            if (askMsg) card.addView(input, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
            if (askMsg) {
                row.addView(UiButton(activity, UiKind.PRIMARY, compact = true, radiusDp = 12).apply {
                    text = "Send message"
                    setOnClickListener {
                        val m = input.text.toString().trim()
                        if (m.isEmpty()) toast("Type a commit message first.")
                        else answerUpdate(j, m)
                    }
                }, LinearLayout.LayoutParams(0, dp(40), 1f))
                row.addView(UiButton(activity, UiKind.OUTLINE, compact = true, radiusDp = 12).apply {
                    text = "Default"; setOnClickListener { answerUpdate(j, null) }
                }, LinearLayout.LayoutParams(0, dp(40), 1f).apply { leftMargin = dp(8) })
            }
            row.addView(UiButton(activity, UiKind.TEXT, compact = true, radiusDp = 12).apply {
                text = "Cancel"; setOnClickListener { send("autoupdate:cancel:${j.id}", "cancel update ${j.zip}") }
            }, LinearLayout.LayoutParams(0, dp(40), 1f).apply { leftMargin = dp(8) })
            card.addView(row, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
            puHost.addView(card, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(10) })
        }
    }

    private fun applyStatus(s: PcStatus) {
        status = s
        renderProjects(s)
        chips.update(s)
        host.onStatus(s)
        offlineNote.visibility = if (s.online) View.GONE else View.VISIBLE
        stateLine.text = if (!s.known) "Nothing reported by the PC yet." else {
            "PC reports: overlay " + (if (s.overlayOn) "ON after ${s.overlaySecs} s" else "off") + (if (s.overlayVisible) " (showing now)" else "") +
                "  ·  keep awake " + (if (s.awakeOn) "ON" else "off") + (if (s.streaming) "  ·  live view running" else "")
        }
        lockLine.text = when {
            !s.known -> ""
            s.lockEngaged -> "🔒 Locked right now: the PC's own keyboard and mouse do nothing."
            s.lockArmed -> "Armed: it locks with your next command (mouse, click, keys, paste…)."
            else -> "Off: the PC can be used normally while you control it."
        }
        lockLine.setTextColor(if (s.lockEngaged) Ui.danger else Ui.muted)
        if (System.currentTimeMillis() - lastLocalChange > 6000) {     // not while a change you just made is still on its way
            updating = true
            overlaySwitch.isChecked = s.overlayOn
            awakeSwitch.isChecked = s.awakeOn
            screenSwitch.isChecked = s.awakeScreen
            lidSwitch.isChecked = s.lidKeep
            quickPcSwitch.isChecked = s.quickBar
            quickPhoneSwitch.isChecked = host.quickShown()
            if (s.known && !delayInput.hasFocus()) delayInput.setText(s.overlaySecs.toString())
            lockSwitch.isChecked = s.lockArmed
            cursorSwitch.isChecked = s.cursorOn
            if (s.known && !lockIdleInput.hasFocus()) lockIdleInput.setText(s.lockIdle.toString())
            updating = false
        }
    }

    // ---------------- zip list ----------------

    private fun fetchZips(room: String) {
        try {
            val arr = JSONArray(host.rpc("list_zips", JSONObject().put("p_room", room), 15000))
            val rows = ArrayList<ZipRow>()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                rows.add(ZipRow(o.getLong("id"), o.optString("name"), o.optLong("size"), o.optString("status"),
                    if (o.isNull("note")) "" else o.optString("note"), o.optString("created_at")))
            }
            activity.runOnUiThread { if (room == host.roomId()) applyZips(rows) }
        } catch (e: Exception) {
            Log.w(TAG, "zip list failed: ${e.message}")
        }
    }

    private fun applyZips(rows: List<ZipRow>) {
        if (zipBaseline) {                              // feedback: a file we were waiting for changed state
            for (r in rows) {
                val before = lastZipStatus[r.id] ?: continue
                if (before == r.status) continue
                if (r.status == "downloaded") toast("✔ ${r.name} was downloaded on the PC")
                else if (r.status == "failed") toast("✖ The PC could not download ${r.name}: ${r.note}")
            }
        }
        lastZipStatus = HashMap(rows.associate { it.id to it.status })
        zipBaseline = true
        zips = rows
        rebuildZipList()
    }

    private fun statusOf(r: ZipRow): Pair<String, Int> = when (r.status) {
        "uploading" -> Pair("Uploading…", Ui.muted)
        "ready" -> Pair("⏳ Waiting on the PC", Ui.warn)
        "downloading" -> Pair("⬇ The PC is downloading it…", Ui.primary)
        "downloaded" -> {
            val saved = r.note.substringAfterLast('\\').substringAfterLast('/')
            Pair("✔ Downloaded on the PC" + if (saved.isNotEmpty()) " as $saved" else "", Ui.ok)
        }
        else -> Pair("✖ Failed" + if (r.note.isNotEmpty()) ": ${r.note}" else "", Ui.danger)
    }

    private fun whenText(iso: String): String = try {
        val utc = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }
        SimpleDateFormat("d MMM HH:mm", Locale.getDefault()).format(utc.parse(iso.take(19)) ?: Date())
    } catch (e: Exception) { "" }

    private fun rebuildZipList() {
        zipList.removeAllViews()
        if (zips.isEmpty()) {
            zipList.addView(label("No zip files sent yet.", 12f, Ui.muted))
            return
        }
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        for (r in zips) {
            val row = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                background = Ui.ripple(Ui.shape(Ui.chip, Ui.dpf(activity, 14)), Ui.dpf(activity, 14))
                setPadding(dp(14), dp(10), dp(14), dp(10))
                setOnClickListener { zipMenu(r) }
            }
            row.addView(label(r.name, 14f).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.MIDDLE })
            val (text, color) = statusOf(r)
            row.addView(label(text, 12f, color).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END })
            val meta = listOf(fmtSize(r.size), whenText(r.created)).filter { it.isNotEmpty() }.joinToString("  ·  ")
            if (meta.isNotEmpty()) row.addView(label(meta, 11f, Ui.muted))
            zipList.addView(row, LinearLayout.LayoutParams(match, wrap).apply { bottomMargin = dp(6) })
        }
    }

    private fun zipMenu(r: ZipRow) {
        val canDownload = r.status == "ready" || r.status == "failed" || r.status == "downloading"
        val items = if (canDownload) arrayOf("Download on the PC now", "Remove from the list") else arrayOf("Remove from the list")
        AlertDialog.Builder(activity).setTitle(r.name).setItems(items) { _, which ->
            if (canDownload && which == 0) {
                host.sendCommand("zip:download:${r.id}", "download zip: ${r.name}") { err ->
                    toast(if (err == null) "Asked the PC to download ${r.name}. You will get a message when it is done." else "Not sent: $err")
                }
            } else removeZip(r)
        }.setNegativeButton("Cancel", null).show()
    }

    private fun removeZip(r: ZipRow) {
        val room = host.roomId()
        thread {
            try {
                host.rpc("delete_zip", JSONObject().put("p_room", room).put("p_id", r.id), 15000)
                activity.runOnUiThread { toast("Removed ${r.name}"); refreshNow() }
            } catch (e: Exception) {
                activity.runOnUiThread { toast("Could not remove it: ${e.message?.take(80)}") }
            }
        }
    }

    private fun downloadAll() {
        if (zips.none { it.status == "ready" }) { toast("No zip file is waiting for the PC."); return }
        host.sendCommand("zip:download:all", "download all waiting zips") { err ->
            toast(if (err == null) "Asked the PC to download everything that is waiting." else "Not sent: $err")
        }
    }

    // ---------------- uploading ----------------

    private fun pick() {
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        if (uploading.get()) { toast("An upload is already running."); return }
        host.pickZip()
    }

    /** The file the user picked (or shared to this app). Reads it in pieces and uploads them on a background thread. */
    fun startUpload(uri: Uri) {
        val room = host.roomId()
        if (room.isEmpty()) { toast("Pair with the PC first."); return }
        if (!uploading.compareAndSet(false, true)) { toast("An upload is already running."); return }
        var name = "upload.zip"
        var size = -1L
        try {
            activity.contentResolver.query(uri, null, null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    val ni = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val si = c.getColumnIndex(OpenableColumns.SIZE)
                    if (ni >= 0 && !c.isNull(ni)) name = c.getString(ni)
                    if (si >= 0 && !c.isNull(si)) size = c.getLong(si)
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "could not read the file name: ${e.message}")
        }
        if (!name.lowercase(Locale.ROOT).endsWith(".zip")) { uploading.set(false); toast("Only .zip files can be sent (this one is called \"$name\")."); return }
        if (size > MAX_ZIP_BYTES) { uploading.set(false); toast("That file is ${fmtSize(size)}; the limit is ${fmtSize(MAX_ZIP_BYTES)}."); return }
        sendBtn.isEnabled = false
        showProgress("Uploading $name…", 0, size)
        thread { doUpload(room, uri, name, size) }
    }

    private fun showProgress(text: String, done: Long, total: Long) {
        progressText.text = text
        progressText.visibility = View.VISIBLE
        progressBar.visibility = View.VISIBLE
        if (total > 0) { progressBar.isIndeterminate = false; progressBar.progress = (done * 100 / total).toInt().coerceIn(0, 100) }
        else progressBar.isIndeterminate = true
    }

    private fun endProgress() {
        uploading.set(false)
        sendBtn.isEnabled = true
        progressText.visibility = View.GONE
        progressBar.visibility = View.GONE
    }

    private fun putChunk(room: String, id: Long, idx: Int, b64: String) {
        var last: Exception? = null
        for (attempt in 1..3) {
            try {
                host.rpc("put_zip_chunk", JSONObject().put("p_room", room).put("p_id", id).put("p_idx", idx).put("p_data", b64), 90000)
                return
            } catch (e: Exception) {
                last = e
                if (e.message?.contains("HTTP 4") == true) break          // the server said no: trying again will not change that
                Thread.sleep(1000L * attempt)
            }
        }
        throw last ?: IOException("upload failed")
    }

    private fun doUpload(room: String, uri: Uri, name: String, size: Long) {
        var id = -1L
        try {
            id = host.rpc("begin_zip", JSONObject().put("p_room", room).put("p_name", name), 20000).trim().toLong()
            val md = MessageDigest.getInstance("SHA-256")
            val buf = ByteArray(CHUNK_BYTES)
            var idx = 0
            var total = 0L
            val input = activity.contentResolver.openInputStream(uri) ?: throw IOException("the file could not be opened")
            input.use { ins ->
                while (true) {
                    var n = 0
                    while (n < buf.size) {
                        val r = ins.read(buf, n, buf.size - n)
                        if (r < 0) break
                        n += r
                    }
                    if (n == 0) break
                    total += n
                    if (total > MAX_ZIP_BYTES || idx >= MAX_CHUNKS) throw IOException("the file is larger than ${fmtSize(MAX_ZIP_BYTES)}")
                    md.update(buf, 0, n)
                    putChunk(room, id, idx, Base64.encodeToString(buf, 0, n, Base64.NO_WRAP))
                    idx++
                    val sent = total
                    activity.runOnUiThread { showProgress("Uploading $name… ${fmtSize(sent)}" + if (size > 0) " of ${fmtSize(size)}" else "", sent, size) }
                    if (n < buf.size) break                                // short read = end of file
                }
            }
            if (idx == 0) throw IOException("the file is empty")
            val sha = md.digest().joinToString("") { "%02x".format(it) }
            val ok = host.rpc("finish_zip", JSONObject().put("p_room", room).put("p_id", id).put("p_chunks", idx).put("p_size", total).put("p_sha256", sha), 30000)
                .trim() == "true"
            if (!ok) throw IOException("the server is missing some parts - please try again")
            activity.runOnUiThread {
                endProgress()
                toast("✔ $name uploaded. The PC app now lists it in its Zips tab.")
                refreshNow()
            }
        } catch (e: Exception) {
            Log.w(TAG, "upload failed", e)
            if (id >= 0) {
                try { host.rpc("delete_zip", JSONObject().put("p_room", room).put("p_id", id), 15000) } catch (ignored: Exception) { }
            }
            val msg = e.message ?: e.javaClass.simpleName
            val hint = if (msg.contains("HTTP 404")) " - run supabase/upgrade_features.sql once in Supabase" else ""
            activity.runOnUiThread {
                endProgress()
                toast("✖ Upload failed: ${msg.take(120)}$hint")
            }
        }
    }

    private fun fmtSize(b: Long): String = when {
        b < 0 -> ""
        b < 1024 -> "$b B"
        b < 1024 * 1024 -> String.format(Locale.US, "%.1f KB", b / 1024.0)
        else -> String.format(Locale.US, "%.1f MB", b / (1024.0 * 1024.0))
    }

    private companion object {
        const val TAG = "PCRemote"
        const val CHUNK_BYTES = 512 * 1024                 // must stay under the 1,000,000-character limit per piece in supabase/upgrade_features.sql (base64)
        const val MAX_ZIP_BYTES = 50L * 1024 * 1024        // the database allows up to 64 MB / 130 pieces
        const val MAX_CHUNKS = 130
        const val ONLINE_MAX_AGE_S = 20.0                  // the PC reports every 5 s; older than this = offline
        const val MIN_DELAY = 5                            // must match OVERLAY_MIN_S / OVERLAY_MAX_S in the PC app
        const val MAX_DELAY = 3600
    }
}
