package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.SpannableString
import android.text.Spanned
import android.text.TextUtils
import android.text.TextWatcher
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.util.Base64
import android.util.Log
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread
import kotlin.math.hypot

/**
 * Whole app in one file, no libraries: pair with the PC, see its screenshots in a fixed box in the middle,
 * tap the box to place a pointer, then send "move the PC mouse there" (as percentages of the screenshot) or click.
 * Landscape mode hides everything except the screenshot and a slim column of icon buttons; there, touching anywhere
 * summons a see-through floating joystick that drives the pointer, and one icon switches the pointer to a small dot.
 * Text: a tiny fixed strip shows the text the PC just copied (or text you typed); edit it full screen, copy it to this
 * phone, or paste it on the PC. Select-all, copy and double-click are one tap each. "Enter" presses Enter on the PC.
 * The full-screen text editor also has Templates / Save as template (Templates.kt): saved blocks of text whose (var)
 * blanks are filled in through a form before the text is put into the box.
 * A second tab, "Files" (see FilesScreen.kt), browses the PC's folders and file names.
 * v0.14: "Shortcuts" sends any keyboard shortcut (Shortcuts.kt); the screen box has two separate modes, Screenshot and
 * Live. Live view only runs while it is switched on: the PC streams small JPEG frames through Supabase and this app polls
 * the newest one (fetch_frame). Switching back shows the last screenshot again; neither mode touches the other.
 */
class MainActivity : Activity() {
    private class Item(val id: Long, val text: String, var received: Boolean = false, val shown: String = text)

    private val items = mutableListOf<Item>()          // touched on the UI thread only
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var pairStatus: TextView
    private lateinit var pairBox: LinearLayout
    private lateinit var logView: TextView
    private lateinit var input: EditText
    private lateinit var shotView: ScreenshotView
    private lateinit var shotInfo: TextView
    private lateinit var pointerInfo: TextView
    private lateinit var moveBtn: Button
    private lateinit var moveBtnL: Button                // the same "move" button inside landscape mode
    private lateinit var dragBtn: Button                 // Drag -> Drop -> Send drag
    private lateinit var dragBtnL: Button                // the same, as an icon in landscape mode
    private lateinit var dragBar: LinearLayout           // hint + options, only while a drag is in progress (portrait)
    private lateinit var dragHint: TextView
    private lateinit var dragPathChip: Button
    private lateinit var dragControlChip: Button
    private var dragFollow = false                       // path style, remembered (prefs "drag_follow")
    private var dragJoystick = false                     // joystick instead of finger while dragging (landscape starts with the joystick)
    private lateinit var dotBtnL: Button                 // landscape: big ring pointer <-> small dot pointer
    private var dotPref = false                          // remembered while the app runs; only applied in landscape

    // ---- the small text container: what the PC just copied, or text typed here, ready to paste on the PC ----
    private lateinit var clipPreview: TextView           // portrait: tiny fixed strip
    private lateinit var clipChip: TextView              // landscape: tiny one-line chip in the corner of the screenshot
    private lateinit var shotHolder: FrameLayout         // landscape: holds the screenshot view with the chip on top of it
    private lateinit var editorOverlay: LinearLayout     // full-screen editor, shown only while editing
    private lateinit var editorInput: EditText
    private lateinit var editorCount: TextView
    private val templateUi by lazy { TemplateUi(this, prefs, editorInput) }     // saved text templates with (var) blanks
    private var clipText = ""
    private var editorOpen = false
    @Volatile private var lastClipVer = 0L               // version of the PC's copied text that this phone has already seen
    private val clipBusy = AtomicBoolean(false)
    private var clipHintShown = false
    private lateinit var portraitRoot: LinearLayout
    private lateinit var appRoot: LinearLayout            // tab bar + (Remote | Files); hidden as a whole in landscape mode
    private lateinit var files: FilesScreen
    private lateinit var quickBar: QuickBar
    private lateinit var tools: ToolsScreen              // third tab: idle overlay, keep awake, zip upload (ToolsScreen.kt)
    private lateinit var tabTools: NavItem
    private lateinit var aiScreen: AiScreen             // fourth tab: chat with the AI that runs on the PC (AiScreen.kt)
    private lateinit var tabAi: NavItem
    private lateinit var statusChips: StatusChips        // small "PC online" / "charging" indicators under the app bar
    private lateinit var tabRemote: NavItem
    private lateinit var tabFiles: NavItem
    private lateinit var screenCard: FrameLayout          // the rounded box that holds the screenshot and its overlay chips
    private lateinit var activityLine: TextView           // portrait: last thing sent to the PC
    private lateinit var activityPanel: LinearLayout      // raw-message box + log, shown in a dialog
    private var currentTab = 0
    private lateinit var landscapeRoot: LinearLayout
    private lateinit var shotParams: LinearLayout.LayoutParams   // where the screenshot box sits in portrait
    private var shotIndex = 0
    private var landscapeMode = false
    private var baseUrl = ""
    private var apiKey = ""
    private var room = ""

    // Screenshot state. lastShotId is read by the background poller, so it is volatile.
    @Volatile private var lastShotId = 0L
    private var screenW = 0                              // real PC screen size reported with the screenshot
    private var screenH = 0
    private val shotBusy = AtomicBoolean(false)
    private var upgradeHintShown = false

    // Screenshot status dot: grey = idle / nothing yet, yellow = waiting, green = received, red = failed.
    private lateinit var dotPortrait: StatusDot
    private lateinit var dotLandscape: StatusDot
    private var shotState = SHOT_IDLE
    private var shotStateDetail = "No screenshot requested yet"
    private var shotReqSeq = 0                           // which request the timeout / failure belongs to
    private var shotReqItem: Item? = null                // the \"screenshot\" message, to see whether the PC picked it up
    @Volatile private var shotFetchError: String? = null // last download problem while waiting (set from the poller thread)
    private var lastUseMs = SystemClock.elapsedRealtime()  // last touch; 5 minutes without one turns the dot grey

    private val prefs by lazy { getSharedPreferences("pc_remote", MODE_PRIVATE) }
    private val shortcutsUi by lazy {
        ShortcutsUi(this, prefs) { keys, label -> send("keys:$keys", false, label = "keys: $label") { toastShort("$label sent") } }
    }

    // ---- live view: a separate mode from screenshots. Nothing runs (here or on the PC) unless it is switched on. ----
    private var liveMode = false
    @Volatile private var liveGen = 0                    // which polling thread is the current one
    @Volatile private var lastFrameSeq = 0L
    @Volatile private var lastFrameMs = 0L
    @Volatile private var liveStartCmdMs = 0L
    private var livePreset = "med"
    private val frameTimes = ArrayDeque<Long>()          // arrival times of recent frames, for the fps readout
    private var shotBmp: Bitmap? = null                  // the last screenshot: shown again when live view is switched off
    private var shotW = 0
    private var shotH = 0
    private var shotMs = 0L
    private lateinit var modeShot: TextView
    private lateinit var modeLive: TextView
    private lateinit var shotBtn: UiButton
    private lateinit var qualityBtn: UiButton
    private lateinit var liveBtnL: Button

    // ---- the Live connection (LiveLink.kt): optional fast road next to the 2-second database road ("Classic") ----
    private var link: LiveLink? = null
    @Volatile private var linkState = "closed"
    @Volatile private var linkWelcomed = false           // the PC answered our hello: commands and frames may use the link
    @Volatile private var linkLastPong = 0L
    @Volatile private var linkRtt = -1
    @Volatile private var linkDenied = ""
    private var linkFrames = false                       // the Live view is fed by the link (not by polling the database)
    private val linkSid = java.util.UUID.randomUUID().toString().take(12)
    private var linkCmdId = 0
    private val linkWaiting = HashMap<Int, Item>()       // commands sent over the link, until the PC answers
    private var liveWanted: Boolean
        get() = prefs.getBoolean("conn_live", true)
        set(v) { prefs.edit().putBoolean("conn_live", v).apply() }

    private val linkTick = object : Runnable {
        override fun run() {
            val l = link
            if (l != null && l.state == "joined") {
                val now = SystemClock.elapsedRealtime()
                if (!linkWelcomed) l.send("hello", JSONObject().put("s", linkSid).put("name", "Phone"))
                else {
                    l.send("ping", JSONObject().put("s", linkSid).put("t", System.currentTimeMillis() / 1000.0), "ping")
                    if (now - linkLastPong > 9000) linkLost("the PC stopped answering")
                }
            }
            ui.postDelayed(this, 2000)
        }
    }

    fun connDetailText(): String = when {
        room.isEmpty() -> "Pair with a PC first."
        !liveWanted -> "Classic: commands reach the PC within about 2 seconds."
        linkWelcomed -> "Live is connected" + (if (linkRtt >= 0) " ($linkRtt ms round trip)" else "") + ". Commands arrive at once."
        linkDenied.isNotEmpty() -> "The PC did not accept Live: $linkDenied. Using Classic meanwhile."
        linkState == "joined" -> "Live is up but the PC has not answered yet (is the PC app updated and running?). Using Classic meanwhile."
        else -> "Connecting to Live… Using Classic meanwhile."
    }

    private fun applyLiveWanted(on: Boolean) {
        liveWanted = on
        if (on) startLink() else { stopLink(); if (liveMode) startClassicLive() }
        tools.refreshConn()
    }

    private fun startLink() {
        if (link != null || room.isEmpty() || !liveWanted) return
        val l = LiveLink(LiveLink.urlFor(baseUrl, apiKey), LiveLink.topicFor(room), { event, p -> onLinkMessage(event, p) }) { s ->
            runOnUiThread {
                linkState = s
                if (s != "joined") linkLost(if (s == "closed") "" else "the live connection dropped") else ui.post(linkTick)
                tools.refreshConn()
            }
        }
        link = l
        linkWelcomed = false; linkDenied = ""
        l.start()
        ui.removeCallbacks(linkTick); ui.postDelayed(linkTick, 600)
    }

    private fun stopLink() {
        ui.removeCallbacks(linkTick)
        val l = link ?: return
        link = null
        if (linkWelcomed) l.send("bye", JSONObject().put("s", linkSid))
        thread { try { Thread.sleep(200) } catch (_: Exception) {}; l.stop() }
        linkWelcomed = false; linkState = "closed"; linkRtt = -1
        linkFrames = false
        linkWaiting.clear()
    }

    /** The PC stopped answering over the link: everything carries on through the database. */
    private fun linkLost(why: String) {
        if (!linkWelcomed && why.isEmpty()) return
        val was = linkWelcomed
        linkWelcomed = false; linkRtt = -1
        if (was && why.isNotEmpty()) toastShort("Live paused ($why) - using Classic")
        if (liveMode && linkFrames) { linkFrames = false; startClassicLive() }
        tools.refreshConn()
    }

    /** Network thread. */
    private fun onLinkMessage(event: String, p: JSONObject) {
        if (p.optString("s") != linkSid) return
        when (event) {
            "welcome" -> runOnUiThread {
                val first = !linkWelcomed
                linkWelcomed = true; linkLastPong = SystemClock.elapsedRealtime(); linkDenied = ""
                if (first) {
                    if (liveMode) { liveGen++; sendClassic("stream:off", "live view: moved to the Live connection"); startLiveStream() }
                    tools.refreshConn()
                }
            }
            "pong" -> {
                linkLastPong = SystemClock.elapsedRealtime()
                val t = p.optDouble("t", 0.0)
                if (t > 0) linkRtt = (System.currentTimeMillis() - (t * 1000)).toInt().coerceIn(0, 9999)
            }
            "fr" -> {
                linkLastPong = SystemClock.elapsedRealtime()
                if (!liveMode) return
                val bytes = try { Base64.decode(p.optString("jpg"), Base64.DEFAULT) } catch (e: Exception) { return }
                val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: return
                val w = p.optInt("sw", bmp.width); val h = p.optInt("sh", bmp.height)
                runOnUiThread { if (liveMode && linkFrames) showFrame(bmp, w, h) }
            }
            "deny" -> runOnUiThread { linkDenied = p.optString("why", "refused"); linkLost(""); linkWelcomed = false; tools.refreshConn() }
            "bye" -> runOnUiThread { linkLost(p.optString("why", "the PC ended the session")) }
            "res" -> runOnUiThread {
                val item = linkWaiting.remove(p.optInt("id"))
                if (item != null) { item.received = true; render() }
                if (!p.optBoolean("ok")) toast("The PC said: " + p.optString("text", "no"))
            }
        }
    }

    /** Ask for the live picture on whichever road is up. */
    private fun startLiveStream() {
        if (linkWelcomed && link != null) {
            linkFrames = true
            val (w, q, fps) = when (livePreset) { "low" -> Triple(720, 45, 10); "high" -> Triple(1440, 65, 8); else -> Triple(1024, 55, 10) }
            link?.send("start", JSONObject().put("s", linkSid).put("w", w).put("q", q).put("fps", fps))
            lastFrameMs = 0L; liveStartCmdMs = SystemClock.elapsedRealtime()
        } else startClassicLive()
    }

    private fun startClassicLive() {
        linkFrames = false
        liveStartCmdMs = SystemClock.elapsedRealtime()
        sendClassic("stream:on:$livePreset", "live view on ($livePreset)")
        startLiveLoop()
    }

    private fun stopLiveStream() {
        liveGen++
        if (linkFrames) link?.send("stop", JSONObject().put("s", linkSid))
        else sendClassic("stream:off", "live view off")
        linkFrames = false
    }

    private fun sendClassic(text: String, label: String) {
        if (room.isEmpty()) return
        val r = room
        thread {
            try {
                val id = rpc("send_message", JSONObject().put("p_room", r).put("p_body", text)).trim().toLong()
                runOnUiThread { items.add(0, Item(id, text, shown = label)); render() }
            } catch (e: Exception) { Log.w(TAG, "send failed: ${e.message}") }
        }
    }

    // Every 2 s: (1) ask whether the PC acknowledged our unconfirmed messages, (2) ask for a newer screenshot.
    private val poller = object : Runnable {
        override fun run() {
            val pending = items.filter { !it.received && it.id > 0 }.map { it.id }
            if (pending.isNotEmpty() && room.isNotEmpty()) thread { checkStatuses(pending) }
            if (room.isNotEmpty() && shotBusy.compareAndSet(false, true)) {
                thread { try { fetchScreenshot() } finally { shotBusy.set(false) } }
            }
            ui.postDelayed(this, if (linkWelcomed) 3000 else 2000)
        }
    }

    // Every second: did the PC copy something new? (a tiny request; the answer is normally empty)
    private val clipPoller = object : Runnable {
        override fun run() {
            if (room.isNotEmpty() && clipBusy.compareAndSet(false, true)) {
                thread { try { fetchClipboard() } finally { clipBusy.set(false) } }
            }
            ui.postDelayed(this, 1000)
        }
    }

    // Every 15 s: no touch for 5 minutes -> the status dot goes grey.
    private val idleCheck = object : Runnable {
        override fun run() { checkIdle(); ui.postDelayed(this, 15000) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Ui.init(this)
        val pad = dp(16)
        // Not scrollable on purpose: the screenshot box stays in the middle and takes whatever height the controls leave.
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, dp(4), pad, dp(8)) }
        files = FilesScreen(this, object : FilesHost {
            override fun roomId(): String = room
            override fun sendCommand(text: String, label: String, onDone: (String?) -> Unit) {
                send(text, false, label = label, onFail = { why -> onDone(why) }) { onDone(null) }
            }
            override fun fetchFs(req: String): String {
                val rows = JSONArray(rpc("fetch_fs", JSONObject().put("p_room", room).put("p_req", req), 30000))
                return if (rows.length() == 0) "" else rows.getJSONObject(0).getString("body")
            }
            override fun rpc(fn: String, body: JSONObject, timeoutMs: Int): String = this@MainActivity.rpc(fn, body, timeoutMs)
            override fun addQuickFolder(path: String) { quickBar.addFolder(path) }
        })

        tools = ToolsScreen(this, object : ToolsHost {
            override fun roomId(): String = room
            override fun sendCommand(text: String, label: String, onDone: (String?) -> Unit) {
                send(text, false, label = label, onFail = { why -> onDone(why) }) { onDone(null) }
            }
            override fun rpc(fn: String, body: JSONObject, timeoutMs: Int): String = this@MainActivity.rpc(fn, body, timeoutMs)
            override fun pickZip() {
                val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "*/*"
                    putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("application/zip", "application/x-zip-compressed", "application/x-zip", "multipart/x-zip", "application/octet-stream"))
                }
                try { startActivityForResult(pick, REQ_ZIP) } catch (e: Exception) { toast("No file picker found on this phone.") }
            }
            override fun quickShown(): Boolean = ::quickBar.isInitialized && quickBar.isOn()
            override fun setQuickShown(on: Boolean) { if (on) quickBar.show() else quickBar.hide() }
            override fun connLive(): Boolean = liveWanted
            override fun setConnLive(on: Boolean) { applyLiveWanted(on) }
            override fun connInfo(): String = connDetailText()
            override fun onStatus(status: PcStatus) {
                if (::statusChips.isInitialized) statusChips.update(status)
                if (::auBanner.isInitialized) showPending(status)
            }
        })

        aiScreen = AiScreen(this, object : AiHost {
            override fun roomId(): String = room
            override fun sendCommand(text: String, label: String, onDone: (String?) -> Unit) {
                send(text, false, label = label, onFail = { why -> onDone(why) }) { onDone(null) }
            }
            override fun fetchFs(req: String): String {
                val rows = JSONArray(rpc("fetch_fs", JSONObject().put("p_room", room).put("p_req", req), 20000))
                return if (rows.length() == 0) "" else rows.getJSONObject(0).getString("body")
            }
            override fun onPending(pending: Boolean) { if (::tabAi.isInitialized) tabAi.setBadge(pending) }
        })

        fun label(t: String, size: Float = 14f) = TextView(this).apply { text = t; textSize = size; setTextColor(Ui.text) }
        fun smallButton(t: String, onClick: () -> Unit) = UiButton(this, UiKind.TONAL, compact = true).apply {
            text = t; setOnClickListener { onClick() }
        }
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT

        // ---- app bar: title + pairing state on the left, Landscape and Pairing on the right ----
        val appBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val titles = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        titles.addView(label(BuildConfig.APP_NAME, 20f).apply { typeface = Typeface.create("sans-serif-medium", Typeface.BOLD) })
        pairStatus = label("", 12f).apply { setTextColor(Ui.muted) }
        titles.addView(pairStatus)
        appBar.addView(titles, LinearLayout.LayoutParams(0, wrap, 1f))
        appBar.addView(UiButton(this, UiKind.TEXT, compact = true).apply {
            text = "Landscape"; contentDescription = "Full-screen landscape mode"; setOnClickListener { enterLandscape() }
        })
        appBar.addView(UiButton(this, UiKind.TEXT, compact = true).apply {
            text = "Pairing"
            setOnClickListener {
                if (pairBox.visibility == View.VISIBLE) { pairBox.visibility = View.GONE; pairing.lock() }      // closing the section locks it
                else { pairing.checkTimeout(); pairBox.visibility = View.VISIBLE }
            }
        })
        root.addView(appBar, LinearLayout.LayoutParams(match, dp(52)))
        statusChips = StatusChips(this)
        root.addView(statusChips, LinearLayout.LayoutParams(match, wrap).apply { bottomMargin = dp(4); leftMargin = dp(2) })

        pairBox = Ui.card(this, radiusDp = 20, padDp = 14).apply { visibility = View.GONE }
        pairBox.addView(pairing.view)                       // sign in, then scan the PC's QR code (see Pairing.kt)
        root.addView(pairBox, LinearLayout.LayoutParams(match, wrap).apply { bottomMargin = dp(8) })

        // ---- the screen: a rounded box that takes all spare height. Status, pointer and the Screenshot button float on it. ----
        screenCard = FrameLayout(this)
        Ui.clipRounded(screenCard, Ui.dpf(this, 20))
        shotView = ScreenshotView(this).apply {
            minimumHeight = dp(160)
            onPointerChanged = { fx, fy -> updatePointerInfo(fx, fy) }
            onEmptyTap = { toast("Take a screenshot first (Screenshot button).") }
        }
        screenCard.addView(shotView, FrameLayout.LayoutParams(match, match))
        shotInfo = TextView(this).apply {
            text = "No screenshot yet"; textSize = 11.5f; setTextColor(Color.WHITE)
            maxLines = 1; ellipsize = TextUtils.TruncateAt.END; maxWidth = dp(200)
        }
        dotPortrait = StatusDot(this, dp(10))
        val statusChip = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 14))
            setPadding(dp(8), 0, dp(10), 0)
            minimumHeight = dp(30)
            setOnClickListener { toast("Screenshot status: $shotStateDetail") }   // tap for the details
        }
        statusChip.addView(dotPortrait, LinearLayout.LayoutParams(dp(10), dp(10)).apply { setMargins(0, 0, dp(6), 0) })
        statusChip.addView(shotInfo)
        screenCard.addView(statusChip, FrameLayout.LayoutParams(wrap, wrap, Gravity.TOP or Gravity.START).apply { setMargins(dp(12), dp(12), 0, 0) })
        pointerInfo = TextView(this).apply {
            text = "Tap the screen to place the pointer"; textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER_VERTICAL; minHeight = dp(30)
            maxLines = 1; ellipsize = TextUtils.TruncateAt.END; maxWidth = dp(190)
            background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 14))
            setPadding(dp(10), 0, dp(12), 0)
        }
        screenCard.addView(pointerInfo, FrameLayout.LayoutParams(wrap, wrap, Gravity.BOTTOM or Gravity.START).apply { setMargins(dp(12), 0, 0, dp(12)) })
        shotBtn = UiButton(this, UiKind.PRIMARY, radiusDp = 26).apply {
            text = "📷"; textSize = 20f; setPadding(0, 0, 0, 0)
            contentDescription = "Take a new screenshot"
            elevation = Ui.dpf(this@MainActivity, 3)
            setOnClickListener { requestScreenshot() }
        }
        screenCard.addView(shotBtn, FrameLayout.LayoutParams(dp(52), dp(52), Gravity.BOTTOM or Gravity.END).apply { setMargins(0, 0, dp(12), dp(12)) })
        qualityBtn = UiButton(this, UiKind.PRIMARY, compact = true, radiusDp = 18).apply {
            contentDescription = "Live view quality"
            elevation = Ui.dpf(this@MainActivity, 3)
            visibility = View.GONE
            setOnClickListener { pickQuality(this) }
        }
        screenCard.addView(qualityBtn, FrameLayout.LayoutParams(wrap, dp(36), Gravity.BOTTOM or Gravity.END).apply { setMargins(0, 0, dp(12), dp(16)) })
        // Screenshot | Live: two separate modes (top-right of the screen box)
        val modeSwitch = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 14))
            setPadding(dp(3), dp(3), dp(3), dp(3))
        }
        fun seg(t: String, desc: String, onClick: () -> Unit) = TextView(this).apply {
            text = t; textSize = 12f; setTextColor(Color.WHITE); contentDescription = desc
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), 0, dp(12), 0)
            setOnClickListener { onClick() }
        }
        modeShot = seg("📷 Shot", "Screenshot mode") { setLive(false) }
        modeLive = seg("🎥 Live", "Live view mode (streams the PC screen while it is on)") { setLive(true) }
        modeSwitch.addView(modeShot, LinearLayout.LayoutParams(wrap, dp(30)))
        modeSwitch.addView(modeLive, LinearLayout.LayoutParams(wrap, dp(30)).apply { leftMargin = dp(2) })
        screenCard.addView(modeSwitch, FrameLayout.LayoutParams(wrap, wrap, Gravity.TOP or Gravity.END).apply { setMargins(0, dp(12), dp(12), 0) })
        root.addView(screenCard, LinearLayout.LayoutParams(match, 0, 1f).apply { topMargin = dp(2) })

        // ---- main actions: put the pointer on the screenshot, then Move / Click ----
        val rowA = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        moveBtn = UiButton(this, UiKind.PRIMARY, radiusDp = 14).apply {
            text = "Move PC mouse here"; isEnabled = false; setOnClickListener { moveMouse() }
        }
        rowA.addView(moveBtn, LinearLayout.LayoutParams(0, dp(48), 2.1f))
        rowA.addView(UiButton(this, UiKind.TONAL, radiusDp = 14).apply { text = "Click"; setOnClickListener { clickMouse("left") } },
            LinearLayout.LayoutParams(0, dp(48), 1f).apply { setMargins(dp(8), 0, 0, 0) })
        dragBtn = UiButton(this, UiKind.TONAL, radiusDp = 14).apply {
            text = "Drag"; contentDescription = "Drag and drop: tap to pick up at the pointer, tap again to set the drop spot. Press and hold for options."
            setOnClickListener { dragButton() }
            setOnLongClickListener { dragOptions(); true }
        }
        rowA.addView(dragBtn, LinearLayout.LayoutParams(0, dp(48), 1.15f).apply { setMargins(dp(8), 0, 0, 0) })
        root.addView(rowA, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(10) })

        // while a drag is in progress: what it is doing + the choices (hidden otherwise)
        dragBar = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        dragHint = TextView(this).apply { textSize = 13f; setTextColor(Ui.text); setPadding(dp(4), dp(8), dp(4), dp(2)) }
        dragBar.addView(dragHint)
        val dragChips = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun dchip(onClick: () -> Unit) = UiButton(this, UiKind.CHIP, compact = true, radiusDp = 18).apply {
            textSize = 13f; setOnClickListener { onClick() }
        }.also { dragChips.addView(it, LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(0, 0, dp(8), 0) }) }
        dragPathChip = dchip { setDragFollow(!dragFollow) }
        dragControlChip = dchip { setDragJoystick(!dragJoystick) }
        dchip { cancelDrag() }.text = "✕ Cancel"
        dragBar.addView(HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false; addView(dragChips) },
            LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })
        root.addView(dragBar, LinearLayout.LayoutParams(match, wrap))

        // ---- everything else as a row of chips you can swipe sideways ----
        val chips = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun chip(t: String, description: String, onClick: () -> Unit) {
            chips.addView(UiButton(this, UiKind.CHIP, compact = true, radiusDp = 18).apply {
                text = t; textSize = 13f; contentDescription = description; setOnClickListener { onClick() }
            }, LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(0, 0, dp(8), 0) })
        }
        chip("⌨ Shortcuts", "Keyboard shortcuts for the PC (Ctrl+Z, Alt+Tab, your own…)") { shortcutsUi.open() }
        chip("⌨ Keyboard", "Open the full PC keyboard") { quickBar.openKeyboard() }
        chip("Right-click", "Right-click at the pointer") { clickMouse("right") }
        chip("Double-click", "Double-click at the pointer") { pcAction("click:double", "Double-click sent") }
        chip("Enter ⏎", "Press Enter on the PC") { pcAction("enter", "Enter sent") }
        chip("Select all", "Select all on the PC (Ctrl+A)") { pcAction("select:all", "Select all sent") }
        chip("Copy on PC", "Copy on the PC (Ctrl+C); the copied text appears in the clipboard box below") { pcAction("copy", "Copy sent") }
        chip("Volume", "Change the PC volume") { showVolume() }
        chip("Display info", "Ask the PC for its screen size") { send("display:info", false) }
        root.addView(HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false; addView(chips) },
            LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })

        // ---- clipboard: text copied on the PC (or typed here). Edit it, keep it on the phone, or paste it on the PC. ----
        val clipCard = Ui.card(this, radiusDp = 16, padDp = 8)
        clipPreview = TextView(this).apply {
            textSize = 13f
            maxLines = 2
            ellipsize = TextUtils.TruncateAt.END
            hint = "Text copied on the PC (or typed here) appears here"
            setHintTextColor(Ui.muted)
            setTextColor(Ui.text)
            gravity = Gravity.CENTER_VERTICAL
            minHeight = dp(38)
            setPadding(dp(6), dp(2), dp(6), dp(2))
            setOnClickListener { openEditor() }              // tapping the text also opens the editor
        }
        clipCard.addView(clipPreview, LinearLayout.LayoutParams(match, wrap))
        val clipBtns = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        clipBtns.addView(UiButton(this, UiKind.TONAL, compact = true, radiusDp = 12).apply { text = "✎ Edit"; setOnClickListener { openEditor() } },
            LinearLayout.LayoutParams(0, dp(36), 1f))
        clipBtns.addView(UiButton(this, UiKind.OUTLINE, compact = true).apply { text = "Copy to phone"; setOnClickListener { copyToPhone() } },
            LinearLayout.LayoutParams(0, dp(36), 1.3f).apply { setMargins(dp(6), 0, 0, 0) })
        clipBtns.addView(UiButton(this, UiKind.PRIMARY, compact = true).apply { text = "Paste on PC"; setOnClickListener { pasteOnPc(clipText) } },
            LinearLayout.LayoutParams(0, dp(36), 1.3f).apply { setMargins(dp(6), 0, 0, 0) })
        clipCard.addView(clipBtns, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })
        val typeBtns = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        typeBtns.addView(UiButton(this, UiKind.TONAL, compact = true, radiusDp = 12).apply { text = "⌨ Type on PC"; contentDescription = "Type this text on the PC key by key, in order"; setOnClickListener { typeOnPc(clipText) } },
            LinearLayout.LayoutParams(0, dp(36), 1.4f))
        typeBtns.addView(UiButton(this, UiKind.OUTLINE, compact = true).apply {
            text = typeSpeedName(); contentDescription = "Typing speed"
            setOnClickListener { cycleTypeSpeed(); text = typeSpeedName() }
        }, LinearLayout.LayoutParams(0, dp(36), 1f).apply { setMargins(dp(6), 0, 0, 0) })
        typeBtns.addView(UiButton(this, UiKind.TEXT, compact = true).apply {
            text = "Stop typing"; setOnClickListener { send("typing:stop", false, label = "stop typing") { toastShort("Stop sent") } }
        }, LinearLayout.LayoutParams(0, dp(36), 1.2f).apply { setMargins(dp(6), 0, 0, 0) })
        clipCard.addView(typeBtns, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })
        root.addView(clipCard, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })

        // ---- activity: one slim line with the last thing sent; tap for the raw message box and the full log ----
        input = EditText(this).apply {
            hint = "Type a message or command for the PC"
            maxLines = 3
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        Ui.styleField(input)
        logView = label("", 12f)
        activityPanel = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(8), dp(20), 0) }
        val sendRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        sendRow.addView(input, LinearLayout.LayoutParams(0, wrap, 1f))
        sendRow.addView(UiButton(this, UiKind.PRIMARY).apply { text = "Send"; setOnClickListener { send(input.text.toString(), true) } },
            LinearLayout.LayoutParams(wrap, wrap).apply { setMargins(dp(8), 0, 0, 0) })
        activityPanel.addView(sendRow, LinearLayout.LayoutParams(match, wrap))
        activityPanel.addView(ScrollView(this).apply { addView(logView) }, LinearLayout.LayoutParams(match, dp(220)).apply { topMargin = dp(12) })
        activityLine = TextView(this).apply {
            textSize = 12f; setTextColor(Ui.muted); maxLines = 1; ellipsize = TextUtils.TruncateAt.END
        }
        val activityStrip = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = Ui.ripple(Ui.shape(Ui.surface, Ui.dpf(this@MainActivity, 12), Ui.line, dp(1)), Ui.dpf(this@MainActivity, 12))
            setPadding(dp(12), dp(8), dp(12), dp(8))
            setOnClickListener { showActivity() }
        }
        activityStrip.addView(activityLine, LinearLayout.LayoutParams(0, wrap, 1f))
        activityStrip.addView(label("Activity ▸", 11f).apply { setTextColor(Ui.primary) })
        root.addView(activityStrip, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
        portraitRoot = root

        // ---- landscape mode: just the screenshot (inserted at index 0 when entered) + a slim icon column ----
        landscapeRoot = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.BLACK)
            visibility = View.GONE
        }
        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER }
        fun iconButton(glyph: String, description: String, textSz: Float = 18f, onClick: () -> Unit) = UiButton(this, UiKind.TONAL, radiusDp = 12).apply {
            text = glyph
            textSize = textSz
            contentDescription = description
            setPadding(0, 0, 0, 0)
            setOnClickListener { onClick() }
        }
        fun iconSize() = LinearLayout.LayoutParams(dp(44), dp(44)).apply { setMargins(dp(3), dp(3), dp(3), dp(3)) }
        column.addView(iconButton("✕", "Leave landscape mode") { exitLandscape() }, iconSize())
        column.addView(iconButton("📷", "Take screenshot") { if (liveMode) setLive(false); requestScreenshot() }, iconSize())
        liveBtnL = iconButton("🎥", "Live view on / off", 16f) { setLive(!liveMode) }
        column.addView(liveBtnL, iconSize())
        moveBtnL = iconButton("➤", "Move PC mouse to the pointer") { moveMouse() }.apply { isEnabled = false }
        column.addView(moveBtnL, iconSize())
        column.addView(iconButton("👆", "Click") { clickMouse("left") }, iconSize())
        column.addView(iconButton("R", "Right-click") { clickMouse("right") }, iconSize())
        dragBtnL = iconButton("✥", "Drag and drop: tap to pick up at the pointer, again to set the drop spot, again to send. Press and hold for options.", 18f) { dragButton() }
            .apply { setOnLongClickListener { dragOptions(); true } }
        column.addView(dragBtnL, iconSize())
        dotBtnL = iconButton("○", "Switch the pointer between the big ring and a small dot") { toggleDot() }
        column.addView(dotBtnL, iconSize())
        // the screenshot view is placed in shotHolder when landscape starts; the tiny text chip floats over its top-left corner
        shotHolder = FrameLayout(this)
        landscapeRoot.addView(shotHolder, LinearLayout.LayoutParams(0, match, 1f))
        clipChip = TextView(this).apply {
            textSize = CLIP_PREVIEW_SP
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            maxWidth = dp(220)
            setTextColor(Color.WHITE)
            alpha = 0.8f
            background = GradientDrawable().apply { setColor(Color.argb(170, 0, 0, 0)); cornerRadius = dp(6).toFloat() }
            setPadding(dp(6), dp(1), dp(6), dp(1))
            visibility = View.GONE
            setOnClickListener { openEditor() }
        }
        shotHolder.addView(clipChip, FrameLayout.LayoutParams(wrap, wrap, Gravity.TOP or Gravity.START).apply { setMargins(dp(6), dp(6), 0, 0) })
        dotLandscape = StatusDot(this, dp(10)).apply { isClickable = false; isFocusable = false }
        shotHolder.addView(dotLandscape, FrameLayout.LayoutParams(dp(10), dp(10), Gravity.TOP or Gravity.END).apply { setMargins(0, dp(8), dp(8), 0) })
        landscapeRoot.addView(ScrollView(this).apply { isVerticalScrollBarEnabled = false; isFillViewport = true; addView(column) },
            LinearLayout.LayoutParams(wrap, match))

        // second column: the text tools (same six-button height as the first, so nothing gets taller)
        val column2 = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER }
        fun smallSize() = LinearLayout.LayoutParams(dp(38), dp(38)).apply { setMargins(dp(3), dp(2), dp(3), dp(2)) }   // 7 buttons must fit a short landscape screen
        column2.addView(iconButton("⏎", "Enter key", 16f) { pcAction("enter", "Enter sent") }, smallSize())
        column2.addView(iconButton("×2", "Double-click", 14f) { pcAction("click:double", "Double-click sent") }, smallSize())
        column2.addView(iconButton("^A", "Select all on the PC (Ctrl+A)", 14f) { pcAction("select:all", "Select all sent") }, smallSize())
        column2.addView(iconButton("^C", "Copy on the PC (Ctrl+C)", 14f) { pcAction("copy", "Copy sent") }, smallSize())
        column2.addView(iconButton("⌨", "Keyboard shortcuts", 16f) { shortcutsUi.open() }, smallSize())
        column2.addView(iconButton("✎", "Edit the text full screen", 16f) { openEditor() }, smallSize())
        column2.addView(iconButton("Copy", "Copy this text to the phone clipboard", 11f) { copyToPhone() }, smallSize())
        column2.addView(iconButton("Paste", "Paste this text on the PC", 11f) { pasteOnPc(clipText) }, smallSize())
        landscapeRoot.addView(ScrollView(this).apply { isVerticalScrollBarEnabled = false; isFillViewport = true; addView(column2) },
            LinearLayout.LayoutParams(wrap, match))

        val container = FrameLayout(this)
        // ---- bottom navigation: Remote | Files (thumb reach). Landscape mode hides the whole appRoot. ----
        fun navItem(icon: String, name: String, onClick: () -> Unit) = NavItem(this, icon, name).apply { setOnClickListener { onClick() } }
        tabRemote = navItem("🖥", "Remote") { selectTab(0) }
        tabFiles = navItem("📁", "Files") { selectTab(1) }
        tabTools = navItem("🧰", "Tools") { selectTab(2) }
        tabAi = navItem("🤖", "AI") { selectTab(3) }
        val nav = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Ui.surface)
            setPadding(dp(16), dp(8), dp(16), dp(16))
        }
        nav.addView(tabRemote, LinearLayout.LayoutParams(0, match, 1f))
        nav.addView(tabFiles, LinearLayout.LayoutParams(0, match, 1f))
        nav.addView(tabTools, LinearLayout.LayoutParams(0, match, 1f))
        if (BuildConfig.AI) nav.addView(tabAi, LinearLayout.LayoutParams(0, match, 1f))      // the AI tab exists only in the PC Pilot build
        val body = FrameLayout(this)
        body.addView(portraitRoot, FrameLayout.LayoutParams(match, match))
        body.addView(files, FrameLayout.LayoutParams(match, match))
        body.addView(tools, FrameLayout.LayoutParams(match, match))
        if (BuildConfig.AI) body.addView(aiScreen, FrameLayout.LayoutParams(match, match))
        appRoot = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Ui.bg) }
        auBanner = TextView(this).apply {
            visibility = View.GONE; textSize = 14f; setTextColor(0xFF111827.toInt())
            background = Ui.shape(Ui.warn, dp(12).toFloat()); setPadding(dp(14), dp(12), dp(14), dp(12))
        }
        appRoot.addView(auBanner, LinearLayout.LayoutParams(match, LinearLayout.LayoutParams.WRAP_CONTENT).apply { setMargins(dp(10), dp(6), dp(10), dp(6)) })
        appRoot.addView(body, LinearLayout.LayoutParams(match, 0, 1f))
        appRoot.addView(View(this).apply { setBackgroundColor(Ui.line) }, LinearLayout.LayoutParams(match, dp(1)))
        appRoot.addView(nav, LinearLayout.LayoutParams(match, dp(84)))
        container.addView(appRoot, FrameLayout.LayoutParams(match, match))
        container.addView(landscapeRoot, FrameLayout.LayoutParams(match, match))

        quickBar = QuickBar(this, object : QuickHost {
            override fun roomId(): String = room
            override fun sendCommand(text: String, label: String, onDone: (String?) -> Unit) {
                send(text, false, label = label, onFail = { why -> onDone(why) }) { onDone(null) }
            }
            override fun rpc(fn: String, body: JSONObject, timeoutMs: Int): String = this@MainActivity.rpc(fn, body, timeoutMs)
        })
        container.addView(quickBar, FrameLayout.LayoutParams(match, match))

        // ---- full-screen text editor: hidden until you tap edit; covers everything so the whole text is visible ----
        editorOverlay = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Ui.bg)
            setPadding(dp(12), dp(40), dp(12), dp(12))
            isClickable = true                               // swallow touches so nothing underneath reacts
            visibility = View.GONE
        }
        val editorBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        editorBar.addView(UiButton(this, UiKind.TEXT).apply { text = "Done"; setOnClickListener { closeEditor() } })
        editorCount = label("", 12f).apply { gravity = Gravity.CENTER; setTextColor(Ui.muted) }
        editorBar.addView(editorCount, LinearLayout.LayoutParams(0, wrap, 1f))
        editorBar.addView(UiButton(this, UiKind.TONAL, radiusDp = 12).apply {
            text = "Type on PC"
            setOnClickListener { if (typeOnPc(editorInput.text.toString())) closeEditor() }
        }, LinearLayout.LayoutParams(wrap, wrap).apply { rightMargin = dp(6) })
        editorBar.addView(UiButton(this, UiKind.PRIMARY, radiusDp = 12).apply {
            text = "Paste on PC"
            setOnClickListener { if (pasteOnPc(editorInput.text.toString())) closeEditor() }
        })
        editorOverlay.addView(editorBar, LinearLayout.LayoutParams(match, wrap))
        val templateBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val barLp = { LinearLayout.LayoutParams(wrap, dp(36)).apply { setMargins(0, dp(6), dp(8), dp(6)) } }
        templateBar.addView(UiButton(this, UiKind.TONAL, compact = true).apply { text = "Templates"; setOnClickListener { templateUi.openList() } }, barLp())
        templateBar.addView(UiButton(this, UiKind.TONAL, compact = true).apply { text = "Save as template"; setOnClickListener { templateUi.saveCurrent() } }, barLp())
        templateBar.addView(UiButton(this, UiKind.TEXT, compact = true).apply { text = "Clear"; setOnClickListener { editorInput.setText("") } }, barLp())
        templateBar.addView(UiButton(this, UiKind.OUTLINE, compact = true).apply {
            text = "Typing: ${typeSpeedName()}"
            contentDescription = "How fast the PC types the text key by key"
            setOnClickListener { cycleTypeSpeed(); text = "Typing: ${typeSpeedName()}" }
        }, barLp())
        editorOverlay.addView(templateBar, LinearLayout.LayoutParams(match, wrap))
        editorInput = EditText(this).apply {
            gravity = Gravity.TOP or Gravity.START
            textSize = 16f
            hint = "Type or paste the text here"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            imeOptions = EditorInfo.IME_FLAG_NO_EXTRACT_UI    // in landscape, don't let the keyboard take over the whole screen
            filters = arrayOf<InputFilter>(InputFilter.LengthFilter(MAX_BODY))
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) {}
                override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
                override fun afterTextChanged(s: Editable?) { editorCount.text = "${s?.length ?: 0} / $MAX_PASTE" }
            })
        }
        Ui.styleField(editorInput)
        editorOverlay.addView(editorInput, LinearLayout.LayoutParams(match, 0, 1f))
        container.addView(editorOverlay, FrameLayout.LayoutParams(match, match))
        setContentView(container)

        dragFollow = prefs.getBoolean("drag_follow", false)
        shotView.dragFollow = dragFollow
        updateDragUi()
        prefs.getString("pairing", "")?.let { applyPairing(it) }
        livePreset = prefs.getString("live_preset", "med") ?: "med"
        refreshModeUi()
        updatePairStatus()
        if (room.isEmpty()) pairBox.visibility = View.VISIBLE   // first run: show the pairing form
        loadCachedShot()
        refreshClipViews()
        render()
        files.restore()
        selectTab(0)
        showSystemBars()
        if (savedInstanceState == null) handleIncoming(intent)
    }

    private lateinit var auBanner: TextView

    /** A project update waits for you: a banner on every tab and a dot on Tools. */
    private fun showPending(s: PcStatus) {
        val waiting = tools.waitingUpdates(s)
        tabTools.setBadge(waiting.isNotEmpty())
        auBanner.visibility = if (waiting.isEmpty()) View.GONE else View.VISIBLE
        val j = waiting.firstOrNull() ?: return
        val more = if (waiting.size > 1) "  (+${waiting.size - 1} more)" else ""
        auBanner.text = (if (j.needMsg) "✎  Commit message needed: " else "✎  Choose a project: ") + j.zip + more + "\nTap to answer"
        auBanner.setOnClickListener { askCommit(j) }
    }

    private fun askCommit(j: AuJob) {
        if (!j.needMsg) { selectTab(2); return }        // the project is chosen on the Tools card
        val input = EditText(this).apply {
            hint = "Commit message"; maxLines = 3
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        }
        Ui.styleField(input)
        val box = LinearLayout(this).apply { setPadding(dp(20), dp(8), dp(20), 0); addView(input, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)) }
        val d = AlertDialog.Builder(this).setTitle("${j.project}: commit message").setMessage(j.zip).setView(box)
            .setPositiveButton("Send", null).setNeutralButton("Use default") { _, _ -> tools.answerUpdate(j, null) }
            .setNegativeButton("Later", null).create()
        d.show()
        d.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val m = input.text.toString().trim()
            if (m.isEmpty()) input.error = "Type a message first" else { tools.answerUpdate(j, m); d.dismiss() }
        }
    }

    /** 0 = Remote, 1 = Files, 2 = Tools, 3 = AI. */
    private fun selectTab(i: Int) {
        currentTab = i
        currentFocus?.let {
            (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(it.windowToken, 0)
        }
        portraitRoot.visibility = if (i == 0) View.VISIBLE else View.GONE
        files.visibility = if (i == 1) View.VISIBLE else View.GONE
        files.onShown(i == 1)
        tools.visibility = if (i == 2) View.VISIBLE else View.GONE
        tools.onShown(i == 2)
        aiScreen.visibility = if (i == 3) View.VISIBLE else View.GONE
        aiScreen.onShown(i == 3)
        styleNav(tabRemote, i == 0)
        styleNav(tabFiles, i == 1)
        styleNav(tabTools, i == 2)
        styleNav(tabAi, i == 3)
    }

    private fun styleNav(v: NavItem, active: Boolean) = v.setActive(active)

    /** Volume slider: the PC changes when you let go. */
    private fun showVolume() {
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        var level = prefs.getInt("volume", 50)
        val value = TextView(this).apply { textSize = 28f; gravity = Gravity.CENTER; setTextColor(Ui.text); text = "$level%" }
        val bar = SeekBar(this).apply { max = 100; progress = level }
        bar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, p: Int, fromUser: Boolean) { level = p; value.text = "$p%" }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {
                prefs.edit().putInt("volume", level).apply()
                send("volume:$level", false)
            }
        })
        val panel = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(24), dp(8), dp(24), 0) }
        panel.addView(value, LinearLayout.LayoutParams(match, wrap))
        panel.addView(bar, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(12) })
        panel.addView(UiButton(this, UiKind.TONAL).apply { text = "Mute / unmute"; setOnClickListener { send("volume:mute", false) } },
            LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(16) })
        AlertDialog.Builder(this).setTitle("PC volume").setView(panel).setPositiveButton("Close", null).show()
    }

    /** The raw message box and the full log (rarely needed, so it lives in a dialog instead of taking screen space). */
    private fun showActivity() {
        (activityPanel.parent as? ViewGroup)?.removeView(activityPanel)
        AlertDialog.Builder(this).setTitle("Activity").setView(activityPanel).setPositiveButton("Close", null).show()
    }

    override fun onResume() {
        super.onResume()
        if (pairBox.visibility == View.VISIBLE) pairing.checkTimeout()          // the Pairing section locks itself after a while
        checkIdle()                                      // away for 5+ minutes? the dot goes grey first...
        lastUseMs = SystemClock.elapsedRealtime()        // ...then opening the app counts as use
        ui.post(poller); ui.post(clipPoller); ui.postDelayed(idleCheck, 15000)
        files.onResume()
        tools.onResume()
        if (BuildConfig.AI) aiScreen.onResume()
        quickBar.onResume()
        if (liveWanted) startLink()
        if (liveMode) startClassicLive()                 // back in the app with live view on; the link takes over by itself once the PC answers
    }
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        QrScan.onPermissionResult(this, requestCode, grantResults)       // the camera question from the QR scanner
    }

    override fun onPause() {
        QrScan.stop()                                    // never leave the camera open in the background
        super.onPause()
        ui.removeCallbacks(poller); ui.removeCallbacks(clipPoller); ui.removeCallbacks(idleCheck)
        files.onPause()
        tools.onPause()
        aiScreen.onPause()
        quickBar.onPause()
        liveGen++                                        // stop polling; the PC stops streaming by itself ~20 s after we stop looking
        if (liveMode && linkFrames) link?.send("stop", JSONObject().put("s", linkSid))
        stopLink()                                       // the live connection is only kept while the app is on screen
    }

    /** Any touch anywhere in the app counts as "the app is being used". */
    override fun dispatchTouchEvent(ev: MotionEvent): Boolean {
        lastUseMs = SystemClock.elapsedRealtime()
        return super.dispatchTouchEvent(ev)
    }

    /** Which build is installed, so you can tell at a glance whether an update really went in. */
    @Suppress("DEPRECATION")
    private fun versionName(): String = try {
        packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
    } catch (e: Exception) {
        "?"
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    /** The Pairing section: account password, QR scan, one-time pairing code (Pairing.kt). */
    private val pairing by lazy {
        PairingUi(this, prefs, object : PairingUi.Host {
            override fun room(): String = this@MainActivity.room
            override fun connect(url: String, key: String, room: String) { adopt(url, key, room); toastShort("Paired with the PC") }
            override fun unpair() { forgetPairing() }
            override fun version(): String = versionName()
        })
    }

    /** Start using this server and PC room. Everything cached from a different PC is dropped. */
    private fun adopt(url: String, key: String, newRoom: String) {
        val before = room
        baseUrl = url.trim().trimEnd('/'); apiKey = key.trim(); room = newRoom.trim()
        prefs.edit().putString("pairing", "$baseUrl|$apiKey|$room").apply()     // same stored format as before: start-up code is unchanged
        if (room != before) { setLive(false); stopLink(); startLink(); resetShot(); resetClip(); files.onRoomChanged(); tools.onRoomChanged(); aiScreen.onRoomChanged(); quickBar.onRoomChanged() }
        updatePairStatus()
        pairBox.visibility = View.GONE
    }

    private fun forgetPairing() {
        val had = room.isNotEmpty()
        baseUrl = ""; apiKey = ""; room = ""
        prefs.edit().remove("pairing").apply()
        if (had) { setLive(false); stopLink(); resetShot(); resetClip(); files.onRoomChanged(); tools.onRoomChanged(); aiScreen.onRoomChanged(); quickBar.onRoomChanged() }
        updatePairStatus()
    }

    private fun applyPairing(raw: String): Boolean {
        val p = raw.trim().split("|")
        if (p.size != 3 || !p[0].startsWith("https://") || p[1].isBlank() || p[2].length < 12) return false
        baseUrl = p[0].trimEnd('/'); apiKey = p[1]; room = p[2]
        return true
    }

    private fun updatePairStatus() {
        val paired = room.isNotEmpty()
        val s = SpannableString(if (paired) "●  Paired · …${room.takeLast(4)}" else "●  Not paired - tap Pairing")
        s.setSpan(ForegroundColorSpan(if (paired) Ui.ok else Ui.danger), 0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        pairStatus.text = s
    }

    // ---------------- screenshots ----------------

    /** Ask the PC to take a screenshot (same text command as before). It arrives through the poller. */
    private fun requestScreenshot() {
        val seq = ++shotReqSeq
        shotReqItem = null
        shotFetchError = null
        setShotStatus(SHOT_PENDING, "waiting for the PC to send the screenshot…")        // yellow
        send("screenshot", false, onFail = { why ->
            if (seq == shotReqSeq) setShotStatus(SHOT_FAILED, "the request was not sent ($why)")    // red
        }) {
            if (seq == shotReqSeq) shotReqItem = items.firstOrNull()
            shotInfo.text = "Waiting for the PC…"
            if (landscapeMode) toastShort("Screenshot requested")
        }
        ui.postDelayed({ shotTimeout(seq) }, SHOT_TIMEOUT_MS)
    }

    /** No screenshot arrived in time: red, with the most useful reason we can tell. */
    private fun shotTimeout(seq: Int) {
        if (seq != shotReqSeq || shotState != SHOT_PENDING) return
        val reason = shotFetchError ?: when {
            shotReqItem == null -> "the request may not have been sent"
            shotReqItem?.received != true -> "the PC has not picked up the request - is the PC app running and online?"
            else -> "the PC got the request but no screenshot came back"
        }
        setShotStatus(SHOT_FAILED, "no screenshot after ${SHOT_TIMEOUT_MS / 1000} s: $reason")
    }

    private fun setShotStatus(state: Int, detail: String) {
        shotState = state
        shotStateDetail = detail
        if (liveMode) return                             // the light shows the live view now; this is restored when it is switched off
        val c = when (state) {
            SHOT_PENDING -> Color.rgb(255, 193, 7)       // yellow
            SHOT_OK -> Color.rgb(46, 184, 92)            // green
            SHOT_FAILED -> Color.rgb(229, 57, 53)        // red
            else -> Color.rgb(158, 158, 158)             // grey
        }
        dotPortrait.color = c
        dotLandscape.color = c
        val d = "Screenshot status: $detail"
        dotPortrait.contentDescription = d
        dotLandscape.contentDescription = d
        if (state == SHOT_FAILED) shotInfo.text = "Failed - tap for details"
    }

    private fun checkIdle() {
        if (shotState != SHOT_IDLE && SystemClock.elapsedRealtime() - lastUseMs >= IDLE_MS)
            setShotStatus(SHOT_IDLE, "the app has not been used for 5 minutes")
    }

    /** Click where the PC pointer currently is ("left" or "right"). Use Move first to put it somewhere. */
    private fun clickMouse(kind: String) {
        send(if (kind == "left") "click" else "click:$kind", false) {
            if (landscapeMode) toastShort(if (kind == "left") "Click sent" else "Right-click sent")
        }
    }

    /** Send the pointer position as percentages of the screenshot: the PC maps them onto its real screen size. */
    private fun moveMouse() {
        val fx = shotView.pointerX
        val fy = shotView.pointerY
        if (fx < 0f || fy < 0f) { toast("Tap the screenshot to place the pointer first."); return }
        // Locale.US so the decimal separator is always "." whatever the phone's language is.
        send(String.format(Locale.US, "mouse:%.2f%%,%.2f%%", fx * 100f, fy * 100f), false) {
            if (landscapeMode) toastShort("Move sent")
        }
    }

    private fun updatePointerInfo(fx: Float, fy: Float) {
        moveBtn.isEnabled = true
        moveBtnL.isEnabled = true
        val px = if (screenW > 1 && screenH > 1)
            String.format(Locale.US, "  (≈ %d, %d px)", Math.round(fx * (screenW - 1)), Math.round(fy * (screenH - 1))) else ""
        pointerInfo.text = String.format(Locale.US, "Pointer: %.1f%%, %.1f%%", fx * 100f, fy * 100f) + px
    }

    /** Background thread: download the newest screenshot if there is one we have not seen yet. */
    private fun fetchScreenshot() {
        val r = room
        try {
            val body = JSONObject().put("p_room", r).put("p_after", lastShotId)
            val rows = JSONArray(rpc("fetch_screenshot", body, 60000))
            if (rows.length() == 0) return
            val o = rows.getJSONObject(0)
            val id = o.getLong("id")
            val w = o.getInt("screen_w")
            val h = o.getInt("screen_h")
            val bytes = Base64.decode(o.getString("image_b64"), Base64.DEFAULT)
            val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: throw IOException("image could not be decoded")
            File(filesDir, SHOT_FILE).writeBytes(bytes)       // remembered so the box is filled next time you open the app
            val now = System.currentTimeMillis()
            prefs.edit().putLong("shot_id", id).putInt("shot_w", w).putInt("shot_h", h)
                .putLong("shot_ms", now).putString("shot_room", r).apply()
            runOnUiThread {
                if (r != room) return@runOnUiThread            // re-paired while downloading: drop it
                lastShotId = id
                showShot(bmp, w, h, now)
                lastUseMs = SystemClock.elapsedRealtime()      // a screenshot arriving counts as activity
                setShotStatus(SHOT_OK, "received at " + SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(now)))   // green
            }
        } catch (e: Exception) {
            Log.w(TAG, "screenshot fetch failed: ${e.message}")   // retried on the next tick
            val msg = e.message ?: e.javaClass.simpleName
            shotFetchError = "download problem: ${msg.take(80)}"
            if (msg.contains("HTTP 404") || msg.contains("could not be decoded")) {   // retrying will not fix these: red right away
                runOnUiThread { if (shotState == SHOT_PENDING) setShotStatus(SHOT_FAILED, shotFetchError ?: "download failed") }
            }
            if (e.message?.contains("HTTP 404") == true && !upgradeHintShown) {
                upgradeHintShown = true
                runOnUiThread { shotInfo.text = "Needs upgrade_screenshots.sql" }
            }
        }
    }

    private fun showShot(bmp: Bitmap, w: Int, h: Int, ms: Long) {
        shotBmp = bmp; shotW = w; shotH = h; shotMs = ms
        if (liveMode) return                             // kept for when live view is switched off
        screenW = w; screenH = h
        shotView.setShot(bmp)
        shotInfo.text = "${w}×$h · " + SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(ms))
        if (shotView.pointerX >= 0f) updatePointerInfo(shotView.pointerX, shotView.pointerY)   // refresh the px readout
    }

    // ---------------- live view ----------------

    private fun refreshModeUi() {
        fun paint(v: TextView, on: Boolean) {
            v.background = if (on) Ui.shape(Color.WHITE, Ui.dpf(this, 11)) else null
            v.setTextColor(if (on) 0xFF111827.toInt() else Color.WHITE)
        }
        paint(modeShot, !liveMode)
        paint(modeLive, liveMode)
        shotBtn.visibility = if (liveMode) View.GONE else View.VISIBLE
        qualityBtn.visibility = if (liveMode) View.VISIBLE else View.GONE
        qualityBtn.text = "⚙ " + presetName(livePreset)
        liveBtnL.text = if (liveMode) "■" else "🎥"
        liveBtnL.contentDescription = if (liveMode) "Stop live view" else "Start live view"
    }

    private fun presetName(p: String) = when (p) { "low" -> "Low"; "high" -> "High"; else -> "Medium" }

    private fun setLiveStatus(color: Int, text: String) {
        dotPortrait.color = color
        dotLandscape.color = color
        shotInfo.text = text
    }

    /** Screenshot mode <-> Live mode. Live asks the PC to stream (stream:on) and polls the newest frame. */
    private fun setLive(on: Boolean) {
        if (on == liveMode) return
        if (on && room.isEmpty()) { toast("Pair with the PC first."); return }
        liveMode = on
        if (on) {
            frameTimes.clear()
            lastFrameSeq = 0L
            lastFrameMs = 0L
            liveStartCmdMs = SystemClock.elapsedRealtime()
            setLiveStatus(Color.rgb(255, 193, 7), "Starting live view…")
            if (liveWanted && link == null) startLink()
            startLiveStream()
            if (landscapeMode) toastShort("Live view on")
        } else {
            stopLiveStream()
            val b = shotBmp
            if (b != null) {
                screenW = shotW; screenH = shotH
                shotView.setShot(b)
                shotInfo.text = "${shotW}×$shotH · " + SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(shotMs))
            } else {
                shotView.setShot(null)
                shotInfo.text = "No screenshot yet"
            }
            setShotStatus(shotState, shotStateDetail)    // the screenshot light, as it was
            if (landscapeMode) toastShort("Live view off")
        }
        refreshModeUi()
    }

    private fun pickQuality(anchor: View) {
        val menu = PopupMenu(this, anchor)
        val options = listOf("low" to "Low - smallest, for slow connections", "med" to "Medium", "high" to "High - sharpest, uses the most data")
        options.forEachIndexed { i, (k, label) -> menu.menu.add(0, i, i, label).apply { isCheckable = true; isChecked = k == livePreset } }
        menu.menu.setGroupCheckable(0, true, true)
        menu.setOnMenuItemClickListener { item ->
            livePreset = options[item.itemId].first
            prefs.edit().putString("live_preset", livePreset).apply()
            refreshModeUi()
            if (liveMode) startLiveStream()
            true
        }
        menu.show()
    }

    private fun startLiveLoop() {
        val gen = ++liveGen
        val r = room
        thread(name = "live-view") { liveLoop(r, gen) }
    }

    /** Background thread: fetch the newest frame about 6 times a second while live view is on and the app is open. */
    private fun liveLoop(r: String, gen: Int) {
        while (liveGen == gen && r == room && !linkFrames) {
            val t0 = SystemClock.elapsedRealtime()
            try {
                val rows = JSONArray(rpc("fetch_frame", JSONObject().put("p_room", r).put("p_after", lastFrameSeq), 15000))
                if (rows.length() > 0) {
                    val o = rows.getJSONObject(0)
                    lastFrameSeq = o.getLong("seq")
                    if (o.optDouble("age_s", 0.0) <= LIVE_STALE_S) {          // an old frame from an earlier session is skipped
                        val bytes = Base64.decode(o.getString("image_b64"), Base64.DEFAULT)
                        val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                        val w = o.getInt("screen_w")
                        val h = o.getInt("screen_h")
                        if (bmp != null) runOnUiThread { if (liveGen == gen && liveMode) showFrame(bmp, w, h) }
                    }
                }
            } catch (e: Exception) {
                val msg = e.message ?: e.javaClass.simpleName
                if (msg.contains("HTTP 404")) {
                    runOnUiThread {
                        if (liveGen == gen) { toast("Live view needs supabase/upgrade_v014.sql (run it once in Supabase)."); setLive(false) }
                    }
                    return
                }
                runOnUiThread { if (liveGen == gen && liveMode) setLiveStatus(Color.rgb(229, 57, 53), "Live: connection problem - retrying") }
                try { Thread.sleep(1000) } catch (ie: InterruptedException) { return }
            }
            val now = SystemClock.elapsedRealtime()
            if (now - maxOf(lastFrameMs, liveStartCmdMs) > LIVE_RESTART_MS) {   // the PC stopped streaming (or never got the request)
                liveStartCmdMs = now
                runOnUiThread {
                    if (liveGen == gen && liveMode) {
                        setLiveStatus(Color.rgb(255, 193, 7), "Live: waiting for the PC…")
                        send("stream:on:$livePreset", false, label = "live view on ($livePreset)")
                    }
                }
            }
            val wait = LIVE_POLL_MS - (SystemClock.elapsedRealtime() - t0)
            if (wait > 0) try { Thread.sleep(wait) } catch (ie: InterruptedException) { return }
        }
    }

    private fun showFrame(bmp: Bitmap, w: Int, h: Int) {
        val now = SystemClock.elapsedRealtime()
        lastFrameMs = now
        frameTimes.addLast(now)
        while (frameTimes.isNotEmpty() && now - frameTimes.first() > 5000) frameTimes.removeFirst()
        screenW = w; screenH = h
        shotView.setShot(bmp)
        val fps = if (frameTimes.size < 2) 0f else (frameTimes.size - 1) * 1000f / maxOf(1L, now - frameTimes.first())
        setLiveStatus(Color.rgb(46, 184, 92), String.format(Locale.US, "LIVE%s · %s · %.1f fps", if (linkFrames) " ⚡" else "", presetName(livePreset), fps))
        if (shotView.pointerX >= 0f) updatePointerInfo(shotView.pointerX, shotView.pointerY)
    }

    /** Show the last screenshot received on this phone, if it was from the currently paired PC. */
    private fun loadCachedShot() {
        val f = File(filesDir, SHOT_FILE)
        if (room.isEmpty() || prefs.getString("shot_room", "") != room || !f.exists()) return
        val bmp = BitmapFactory.decodeFile(f.absolutePath) ?: return
        lastShotId = prefs.getLong("shot_id", 0L)
        showShot(bmp, prefs.getInt("shot_w", bmp.width), prefs.getInt("shot_h", bmp.height), prefs.getLong("shot_ms", 0L))
    }

    private fun resetShot() {
        lastShotId = 0L; screenW = 0; screenH = 0
        File(filesDir, SHOT_FILE).delete()
        prefs.edit().remove("shot_id").remove("shot_w").remove("shot_h").remove("shot_ms").remove("shot_room").apply()
        shotView.setShot(null)
        shotView.clearPointer()
        applyDragInput()
        updateDragUi()
        moveBtn.isEnabled = false
        moveBtnL.isEnabled = false
        shotInfo.text = "No screenshot yet"
        pointerInfo.text = "Tap the screenshot to place a pointer"
        setShotStatus(SHOT_IDLE, "No screenshot requested yet")
    }

    // ---------------- landscape mode ----------------

    /** Sideways, full screen, everything hidden except the screenshot (same view, moved) and the icon column. */
    private fun enterLandscape() {
        if (landscapeMode) return
        currentFocus?.let {
            (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(it.windowToken, 0)
        }
        landscapeMode = true
        (shotView.parent as? ViewGroup)?.removeView(shotView)
        shotHolder.addView(shotView, 0, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))   // index 0: the text chip stays on top
        dragJoystick = true                              // landscape starts with the joystick, also while dragging
        applyDragInput()                                 // touches now drive the floating joystick
        shotView.compactPointer = dotPref
        appRoot.visibility = View.GONE
        landscapeRoot.visibility = View.VISIBLE
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        hideSystemBars()
    }

    private fun exitLandscape() {
        if (!landscapeMode) return
        landscapeMode = false
        dragJoystick = false
        applyDragInput()                                 // portrait goes back to tap-to-place
        shotView.compactPointer = false
        shotHolder.removeView(shotView)
        screenCard.addView(shotView, 0, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        if (shotView.pointerX >= 0f) updatePointerInfo(shotView.pointerX, shotView.pointerY)   // pointer may have moved
        landscapeRoot.visibility = View.GONE
        appRoot.visibility = View.VISIBLE
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        showSystemBars()
    }

    // ---------------- drag and drop ----------------
    // Drag (pick up at the pointer: blue dot stays, pointer turns blue) -> Drop (drop spot chosen, can still be shifted,
    // nothing sent yet) -> Send drag. "Cancel" or the options menu (press and hold the button) leave at any time.

    /** Joystick or finger: normally only landscape uses the joystick; while dragging it is the person's choice. */
    private fun applyDragInput() {
        shotView.joystickEnabled = if (shotView.dragState != 0) dragJoystick else landscapeMode
    }

    private fun dragButton() {
        when (shotView.dragState) {
            0 -> {
                if (!shotView.startDrag()) { toast("Place the pointer on the screenshot first - that is where the drag starts."); return }
                shotView.dragFollow = dragFollow
                applyDragInput()
                if (landscapeMode) toastShort("Dragging: move to the drop spot, tap again")
            }
            1 -> { shotView.dropDrag(); if (landscapeMode) toastShort("Drop spot set - adjust it or tap again to send") }
            else -> { sendDrag(); return }
        }
        updateDragUi()
    }

    private fun sendDrag() {
        val pts = shotView.dragPoints()
        if (pts.size < 2) return
        val text = "drag:" + pts.joinToString(">") { String.format(Locale.US, "%.2f%%,%.2f%%", it.first * 100f, it.second * 100f) }
        send(text, false, label = "drag and drop") { toastShort("Drag sent") }
        shotView.cancelDrag()                           // done: the pointer stays where the drop was
        applyDragInput()
        updateDragUi()
    }

    private fun cancelDrag() {
        shotView.cancelDrag()
        applyDragInput()
        updateDragUi()
        if (landscapeMode) toastShort("Drag cancelled")
    }

    private fun setDragFollow(on: Boolean) {
        dragFollow = on
        prefs.edit().putBoolean("drag_follow", on).apply()
        shotView.dragFollow = on
        updateDragUi()
    }

    private fun setDragJoystick(on: Boolean) {
        dragJoystick = on
        applyDragInput()
        updateDragUi()
    }

    private fun updateDragUi() {
        val st = shotView.dragState
        val label = when (st) { 0 -> "Drag"; 1 -> "Drop"; else -> "Send drag" }
        dragBtn.text = label
        dragBtnL.text = when (st) { 0 -> "✥"; 1 -> "⤓"; else -> "➤" }
        dragBtnL.contentDescription = when (st) { 0 -> "Drag: pick up at the pointer"; 1 -> "Drop: set the drop spot"; else -> "Send the drag to the PC" }
        dragBar.visibility = if (st == 0) View.GONE else View.VISIBLE
        dragHint.text = if (st == 1) "Dragging - move the pointer to where it should be dropped, then tap Drop. Nothing is sent yet."
            else "Drop spot set. Move the pointer to shift it, then tap Send drag."
        dragPathChip.text = if (dragFollow) "Path: follows my pointer" else "Path: straight line"
        dragControlChip.text = if (dragJoystick) "Moving with: joystick" else "Moving with: finger"
    }

    private fun dragOptions() {
        val st = shotView.dragState
        val items = ArrayList<String>()
        items.add(if (dragFollow) "Path: follows my pointer  (tap for a straight line)" else "Path: straight line  (tap to follow my pointer)")
        if (st != 0) items.add(if (dragJoystick) "Moving with the joystick  (tap for finger)" else "Moving with a finger  (tap for the joystick)")
        if (st != 0) items.add("Cancel the drag")
        AlertDialog.Builder(this).setTitle("Drag and drop").setItems(items.toTypedArray()) { _, which ->
            when (which) {
                0 -> setDragFollow(!dragFollow)
                1 -> if (st != 0) setDragJoystick(!dragJoystick)
                2 -> cancelDrag()
            }
        }.setNegativeButton("Close", null).show()
    }

    private fun toggleDot() {
        dotPref = !dotPref
        shotView.compactPointer = dotPref
        dotBtnL.text = if (dotPref) "●" else "○"
        toastShort(if (dotPref) "Small dot pointer" else "Normal pointer")
    }

    @Suppress("DEPRECATION")
    private fun showSystemBars() {
        var flags = View.SYSTEM_UI_FLAG_VISIBLE
        if (!Ui.dark) flags = flags or View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR   // dark icons on the light bars
        window.decorView.systemUiVisibility = flags
    }

    @Suppress("DEPRECATION")
    private fun hideSystemBars() {
        window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_FULLSCREEN or
            View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or
            View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or
            View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
    }

    // The system can bring the bars back (keyboard, dialogs, swipe); hide them again when we regain focus.
    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus && landscapeMode && !editorOpen) hideSystemBars()
    }

    // Back leaves landscape mode first instead of closing the app.
    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onBackPressed() {
        if (editorOpen) closeEditor()
        else if (landscapeMode) exitLandscape()
        else if (currentTab == 2 || currentTab == 3) selectTab(0)
        else if (currentTab == 1) { if (!files.handleBack()) selectTab(0) }     // Files: close the newest column, then go back to Remote
        else super.onBackPressed()
    }

    // ---------------- zip upload: file picker result, and "Share to the app" from other apps ----------------

    @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == REQ_ZIP && resultCode == RESULT_OK) data?.data?.let { tools.startUpload(it) }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncoming(intent)
    }

    /** A zip shared to this app from a file manager / browser: open the Tools tab and upload it. */
    @Suppress("DEPRECATION")
    private fun handleIncoming(i: Intent?) {
        if (i == null || i.action != Intent.ACTION_SEND) return
        val uri = i.getParcelableExtra<Uri>(Intent.EXTRA_STREAM) ?: return
        i.action = null                                  // handle it once, not again when the activity is re-created
        selectTab(2)
        tools.startUpload(uri)
    }

    // ---------------- text: the small container, paste on PC, select all, copy ----------------

    /** One line, whitespace collapsed, shortened: what the tiny preview shows. */
    private fun previewOf(text: String, max: Int): String {
        val flat = text.take(max * 4).trim().replace(Regex("\\s+"), " ")
        return if (flat.length <= max && text.length <= max * 4) flat else flat.take(max - 1) + "…"
    }

    private fun refreshClipViews() {
        clipPreview.text = previewOf(clipText, 160)
        clipChip.text = previewOf(clipText, 70)
        clipChip.visibility = if (clipText.isEmpty()) View.GONE else View.VISIBLE
    }

    private fun setClipText(t: String) { clipText = t; refreshClipViews() }

    private fun resetClip() { lastClipVer = 0L; setClipText("") }

    /** A plain text command the PC understands (^A, ^C, double-click). In landscape nothing else is visible, so confirm briefly. */
    private fun pcAction(command: String, done: String) {
        send(command, false) { if (landscapeMode) toastShort(done) }
    }

    /** Paste on the PC: sent as the ordinary message "paste:<text>", exactly as typed (case, spaces, new lines). */
    private fun pasteOnPc(text: String): Boolean {
        if (text.isEmpty()) { toast("There is no text to paste. Tap ✎ to type some."); return false }
        if (text.length > MAX_PASTE) { toast("That text is too long to paste (max $MAX_PASTE characters)."); return false }
        if (room.isEmpty()) { toast("Pair with the PC first."); return false }
        setClipText(text)
        send("paste:$text", false, label = "paste (${text.length} characters): " + previewOf(text, 40)) { toastShort("Paste sent") }
        return true
    }

    // ---- typing key by key ("type on PC"): the PC presses the keys itself, one at a time and in order, instead of pasting
    private val typeSpeeds = listOf("Fast" to 4, "Normal" to 15, "Slow" to 50, "Very slow" to 150)
    private fun typeSpeedIndex() = prefs.getInt("type_speed", 1).coerceIn(0, typeSpeeds.size - 1)
    private fun typeSpeedName() = typeSpeeds[typeSpeedIndex()].first
    private fun cycleTypeSpeed() { prefs.edit().putInt("type_speed", (typeSpeedIndex() + 1) % typeSpeeds.size).apply(); toastShort("Typing: ${typeSpeedName()} (${typeSpeeds[typeSpeedIndex()].second} ms per key)") }

    /** Sent as the ordinary message "typeat:<ms>:<text>": the PC types it into whatever window has focus there. Long texts take a while; "Stop typing" ends it. */
    private fun typeOnPc(text: String): Boolean {
        if (text.isEmpty()) { toast("There is no text to type. Tap ✎ to type or paste some."); return false }
        if (text.length > MAX_TYPE) { toast("That text is too long to type (max $MAX_TYPE characters)."); return false }
        if (room.isEmpty()) { toast("Pair with the PC first."); return false }
        setClipText(text)
        val ms = typeSpeeds[typeSpeedIndex()].second
        send("typeat:$ms:$text", false, label = "type (${text.length} characters, ${typeSpeedName()}): " + previewOf(text, 40)) { toastShort("Typing started on the PC") }
        return true
    }

    private fun copyToPhone() {
        if (clipText.isEmpty()) { toast("There is no text to copy."); return }
        (getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText(BuildConfig.APP_NAME, clipText))
        toastShort("Copied to this phone")
    }

    private fun openEditor() {
        if (editorOpen) return
        editorOpen = true
        if (landscapeMode) showSystemBars()                  // so the keyboard can shrink the editor instead of covering it
        editorInput.setText(clipText)
        editorInput.setSelection(editorInput.text.length)
        editorOverlay.visibility = View.VISIBLE
        editorInput.requestFocus()
        editorInput.post {
            (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(editorInput, InputMethodManager.SHOW_IMPLICIT)
        }
    }

    private fun closeEditor() {
        if (!editorOpen) return
        setClipText(editorInput.text.toString())             // keep what you edited
        editorOpen = false
        editorOverlay.visibility = View.GONE
        (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(editorInput.windowToken, 0)
        if (landscapeMode) hideSystemBars()
    }

    /** Background thread: has the PC copied something new since the version we last saw? */
    private fun fetchClipboard() {
        val r = room
        if (r.isEmpty()) return
        try {
            val rows = JSONArray(rpc("fetch_clipboard", JSONObject().put("p_room", r).put("p_after", lastClipVer)))
            if (rows.length() == 0) return
            val row = rows.getJSONObject(0)
            val ver = row.getLong("ver")
            val body = row.getString("body")
            runOnUiThread {
                if (r != room) return@runOnUiThread
                lastClipVer = ver
                // While you are editing, a new PC copy is ignored so it can never wipe out what you are typing.
                if (!editorOpen) setClipText(body)
            }
        } catch (e: Exception) {
            Log.w(TAG, "clipboard fetch failed: ${e.message}")
            if (e.message?.contains("HTTP 404") == true && !clipHintShown) {
                clipHintShown = true
                runOnUiThread { toast("Copied-text sync needs supabase/upgrade_clipboard.sql (run it once in Supabase).") }
            }
        }
    }

    // ---------------- messages ----------------

    private fun send(text: String, clearOnSuccess: Boolean, label: String? = null, onFail: ((String) -> Unit)? = null, onSuccess: (() -> Unit)? = null) {
        if (text.isBlank()) { toast("Type something first."); onFail?.invoke("nothing to send"); return }
        if (text.length > MAX_BODY) { toast("That is too long (max $MAX_BODY characters)."); onFail?.invoke("too long"); return }
        if (room.isEmpty()) { toast("Pair with the PC first."); onFail?.invoke("not paired"); return }
        val r = room
        val l = link
        if (linkWelcomed && l != null && l.state == "joined") {         // fast road: straight to the PC
            val id = ++linkCmdId
            val it0 = Item(-id.toLong(), text, shown = label ?: text)
            if (l.send("cmd", JSONObject().put("s", linkSid).put("id", id).put("text", text))) {
                items.add(0, it0)
                linkWaiting[id] = it0
                if (clearOnSuccess) input.setText("")
                render()
                onSuccess?.invoke()
                return
            }
        }
        thread {
            try {
                val id = rpc("send_message", JSONObject().put("p_room", r).put("p_body", text)).trim().toLong()
                runOnUiThread {
                    items.add(0, Item(id, text, shown = label ?: text))
                    if (clearOnSuccess) input.setText("")
                    render()
                    onSuccess?.invoke()
                }
            } catch (e: Exception) {
                Log.w(TAG, "send failed", e)
                val oldLimit = e.message?.contains("HTTP 400") == true && text.length > 1000   // the 1000-character limit of the old database
                runOnUiThread {
                    onFail?.invoke(e.message?.take(60) ?: "network error")
                    toast(if (oldLimit) "Texts over 1000 characters need supabase/upgrade_clipboard.sql (run it once in Supabase)."
                          else "Send failed: ${e.message}")                  // message stays in the box so you can retry
                }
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
            (if (it.received) "✔✔ Received by PC" else "✔ Sent, waiting for PC") + "  " + (if (it.id > 0) "#${it.id}" else "live") + "\n" + it.shown
        }
        val last = items.firstOrNull()
        activityLine.text = if (last == null) "Nothing sent yet"
            else (if (last.received) "✔✔ " else "✔ ") + last.shown.replace("\n", " ")
    }

    /** POST to a Supabase SQL function. Call from a background thread only. */
    private fun rpc(fn: String, body: JSONObject, timeoutMs: Int = 10000): String {
        val conn = URL("$baseUrl/rest/v1/rpc/$fn").openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 10000
            conn.readTimeout = timeoutMs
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
    private fun toastShort(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()

    private companion object {
        const val TAG = "PCRemote"
        const val REQ_ZIP = 4711                          // request code of the zip file picker
        const val SHOT_FILE = "last_screenshot.png"
        const val MAX_BODY = 20000                        // longest message; must match supabase/setup.sql
        const val MAX_PASTE = MAX_BODY - 6                // minus the "paste:" prefix
        const val MAX_TYPE = MAX_BODY - 12                // minus the "typeat:1000:" prefix (the PC accepts 20000 characters)
        const val SHOT_IDLE = 0                           // screenshot status dot states
        const val SHOT_PENDING = 1
        const val SHOT_OK = 2
        const val SHOT_FAILED = 3
        const val SHOT_TIMEOUT_MS = 30_000L               // no screenshot after this long = failed (red)
        const val IDLE_MS = 5 * 60 * 1000L                // no touch for this long = grey
        const val CLIP_PREVIEW_SP = 8f                    // font size of the tiny text preview (sp)
        const val LIVE_POLL_MS = 160L                     // live view: how often the newest frame is asked for
        const val LIVE_RESTART_MS = 12_000L               // no frame for this long: ask the PC to (re)start streaming
        const val LIVE_STALE_S = 10.0                     // frames older than this (left from an earlier session) are not shown
    }

    /** A tiny round status light: a coloured disc inside a thin white ring, so it shows on light and dark backgrounds. */
    private class StatusDot(context: Context, private val sizePx: Int) : View(context) {
        private val ring = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.WHITE; alpha = 230 }
        private val edge = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE; strokeWidth = 1f; color = Color.argb(90, 0, 0, 0)
        }
        private val disc = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(158, 158, 158) }
        var color: Int
            get() = disc.color
            set(v) { disc.color = v; invalidate() }

        override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(sizePx, sizePx)

        override fun onDraw(canvas: Canvas) {
            val c = sizePx / 2f
            val r = c - 0.5f
            canvas.drawCircle(c, c, r, ring)
            canvas.drawCircle(c, c, r, edge)
            canvas.drawCircle(c, c, r * 0.72f, disc)
        }
    }

    /**
     * The fixed screenshot box. The screenshot is drawn as large as fits while keeping its shape; the
     * pointer position is stored as fractions (0..1) of the image itself, so it does not depend on screen size.
     * Taps outside the image are ignored; dragging a finger keeps the pointer inside the image.
     * In landscape ([joystickEnabled]) a touch anywhere instead summons a floating joystick under the finger.
     */
    private class ScreenshotView(context: Context) : View(context) {
        private val density = context.resources.displayMetrics.density
        private var bitmap: Bitmap? = null
        private var aspect = 16f / 9f                  // used for the empty placeholder until the first screenshot
        private val rect = RectF()                     // where the image is drawn inside this view
        var pointerX = -1f                             // fractions of the image; negative = no pointer yet
        var pointerY = -1f
        var onPointerChanged: ((Float, Float) -> Unit)? = null
        var onEmptyTap: (() -> Unit)? = null

        /** Landscape only: touches drive the floating joystick instead of placing the pointer directly. */
        var joystickEnabled = false
            set(value) { field = value; if (!value) hideJoystickNow() }

        // ---- drag and drop: 0 = off, 1 = pressed down and moving (blue pointer), 2 = drop spot chosen (can still be shifted) ----
        var dragState = 0
            private set
        var dragFollow = false                         // true: the path follows how the pointer was moved; false: straight line
            set(value) { field = value; invalidate() }
        private var dragStartX = 0f
        private var dragStartY = 0f
        private val dragTrail = ArrayList<Float>()      // x0,y0,x1,y1,... fractions recorded while moving (state 1)
        private val trailLine = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 3f * density; color = DRAG_BLUE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND }
        private val trailShadow = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 6f * density; color = Color.argb(120, 0, 0, 0); strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND }
        private val blueFill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = DRAG_BLUE }
        private val blueRing = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 2.5f * density; color = DRAG_BLUE }
        private val whiteRing = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 2f * density; color = Color.WHITE }
        private val path = android.graphics.Path()

        /** Press down at the pointer's current spot. Returns false when there is no pointer yet. */
        fun startDrag(): Boolean {
            if (pointerX < 0f || pointerY < 0f) return false
            dragStartX = pointerX; dragStartY = pointerY
            dragTrail.clear(); dragTrail.add(pointerX); dragTrail.add(pointerY)
            dragState = 1
            invalidate()
            return true
        }

        /** Fix the drop spot where the pointer is now. It can still be shifted afterwards (the pointer keeps moving it). */
        fun dropDrag() { if (dragState == 1) { dragState = 2; invalidate() } }

        fun cancelDrag() { dragState = 0; dragTrail.clear(); invalidate() }

        /** The path to send, as fractions: start, (the recorded route when it follows the pointer), end. */
        fun dragPoints(): List<Pair<Float, Float>> {
            val out = ArrayList<Pair<Float, Float>>()
            out.add(dragStartX to dragStartY)
            if (dragFollow) {
                var lx = dragStartX; var ly = dragStartY
                var i = 2
                while (i < dragTrail.size) {
                    val x = dragTrail[i]; val y = dragTrail[i + 1]
                    if (hypot(x - lx, y - ly) >= MIN_TRAIL_GAP) { out.add(x to y); lx = x; ly = y }
                    i += 2
                }
                while (out.size > MAX_SENT_POINTS - 1) {          // too many: keep every other point
                    val keep = out.filterIndexed { n, _ -> n % 2 == 0 }
                    out.clear(); out.addAll(keep)
                }
            }
            out.add(pointerX to pointerY)
            return out
        }

        private fun recordTrail() {
            if (dragState != 1) return
            val n = dragTrail.size
            if (hypot(pointerX - dragTrail[n - 2], pointerY - dragTrail[n - 1]) < 0.002f) return
            if (n < 2 * MAX_TRAIL) { dragTrail.add(pointerX); dragTrail.add(pointerY) }
        }

        private fun drawDrag(canvas: Canvas) {
            if (dragState == 0) return
            val sx = rect.left + dragStartX * rect.width()
            val sy = rect.top + dragStartY * rect.height()
            val ex = rect.left + pointerX * rect.width()
            val ey = rect.top + pointerY * rect.height()
            path.reset()
            path.moveTo(sx, sy)
            if (dragFollow) {
                var i = 2
                while (i < dragTrail.size) { path.lineTo(rect.left + dragTrail[i] * rect.width(), rect.top + dragTrail[i + 1] * rect.height()); i += 2 }
            }
            path.lineTo(ex, ey)
            canvas.drawPath(path, trailShadow)
            canvas.drawPath(path, trailLine)
            canvas.drawCircle(sx, sy, 8f * density, whiteRing)           // the blue dot left where the drag was picked up
            canvas.drawCircle(sx, sy, 6f * density, blueFill)
            if (dragState == 2) canvas.drawCircle(ex, ey, 14f * density, blueRing)   // the chosen drop spot
        }

        /** true = small dot (to aim at tiny icons); false = the big ring + crosshair. */
        var compactPointer = false
            set(value) { field = value; invalidate() }

        // joystick state (view coordinates, pixels)
        private var joyVisible = false
        private var joyDown = false                    // a finger is on the stick right now
        private var joyPointerId = -1
        private var joyX = 0f
        private var joyY = 0f                          // centre of the stick
        private var knobDX = 0f
        private var knobDY = 0f                        // knob offset from the centre, limited to the rim
        private var dirX = 0f
        private var dirY = 0f                          // unit vector the stick points in
        private var strength = 0f                      // 0..1 (after the dead zone)
        private var lastActiveMs = 0L
        private var lastFrameNs = 0L
        private var looping = false

        private val bg = Paint().apply { color = Color.rgb(32, 32, 32) }
        private val frame = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 1.5f * density; color = Color.GRAY }
        private val hint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.LTGRAY; textSize = 14f * density; textAlign = Paint.Align.CENTER }
        private val bmpPaint = Paint(Paint.FILTER_BITMAP_FLAG)
        private val ringDark = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 5f * density; color = Color.BLACK }
        private val ringRed = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 2.5f * density; color = Color.RED }
        private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.RED }
        private val ringBlue = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 2.5f * density; color = DRAG_BLUE }
        private val dotRing = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.WHITE }
        private val dotOuter = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.BLACK }
        private val stickFill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL; color = Color.WHITE }
        private val stickRing = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 2f * density; color = Color.WHITE }
        private val stickShadow = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 4f * density; color = Color.BLACK }
        private val knobFill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL; color = Color.WHITE }
        private val knobRing = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 1.5f * density; color = Color.WHITE }
        private val knobShadow = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 3.5f * density; color = Color.BLACK }

        fun setShot(b: Bitmap?) {
            bitmap = b
            if (b != null && b.height > 0) aspect = b.width.toFloat() / b.height
            invalidate()
        }

        fun clearPointer() { pointerX = -1f; pointerY = -1f; dragState = 0; dragTrail.clear(); invalidate() }

        private fun updateRect() {
            val aw = width.toFloat()
            val ah = height.toFloat()
            var w = aw
            var h = w / aspect
            if (h > ah) { h = ah; w = h * aspect }
            val l = (aw - w) / 2f
            val t = (ah - h) / 2f
            rect.set(l, t, l + w, t + h)
        }

        override fun onDraw(canvas: Canvas) {
            canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), bg)
            updateRect()
            val b = bitmap
            if (b != null) {
                canvas.drawBitmap(b, null, rect, bmpPaint)
            } else {
                canvas.drawText("No screenshot yet", rect.centerX(), rect.centerY() - 4f * density, hint)
                canvas.drawText("Tap Screenshot below to take one", rect.centerX(), rect.centerY() + 18f * density, hint)
            }
            canvas.drawRect(rect, frame)
            drawJoystick(canvas)                               // under the pointer, so the pointer is never hidden by it
            if (b != null && pointerX >= 0f && pointerY >= 0f) drawDrag(canvas)
            if (b != null && pointerX >= 0f && pointerY >= 0f) {
                val ringRed = if (dragState == 1) ringBlue else ringRed          // the pointer turns blue while something is being dragged
                val dot = if (dragState == 1) blueFill else dot
                val cx = rect.left + pointerX * rect.width()
                val cy = rect.top + pointerY * rect.height()
                if (compactPointer) {
                    canvas.drawCircle(cx, cy, DOT_OUTER_DP * density, dotOuter)
                    canvas.drawCircle(cx, cy, DOT_RING_DP * density, dotRing)
                    canvas.drawCircle(cx, cy, DOT_CORE_DP * density, dot)
                } else {
                    val r = 11f * density
                    canvas.drawCircle(cx, cy, r, ringDark)
                    canvas.drawCircle(cx, cy, r, ringRed)
                    canvas.drawLine(cx - r * 1.6f, cy, cx + r * 1.6f, cy, ringRed)
                    canvas.drawLine(cx, cy - r * 1.6f, cx, cy + r * 1.6f, ringRed)
                    canvas.drawCircle(cx, cy, 2f * density, dot)
                }
            }
        }

        override fun onTouchEvent(e: MotionEvent): Boolean {
            if (joystickEnabled) return joystickTouch(e)
            updateRect()
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    if (bitmap == null) { onEmptyTap?.invoke(); return true }
                    if (!rect.contains(e.x, e.y)) return false         // outside the screenshot: ignore
                    place(e.x, e.y)
                    parent?.requestDisallowInterceptTouchEvent(true)
                    return true
                }
                MotionEvent.ACTION_MOVE -> {
                    if (bitmap != null) place(e.x, e.y)
                    return true
                }
                MotionEvent.ACTION_UP -> { performClick(); return true }
            }
            return super.onTouchEvent(e)
        }

        override fun performClick(): Boolean { super.performClick(); return true }

        private fun place(x: Float, y: Float) {
            if (rect.width() <= 0f || rect.height() <= 0f) return
            pointerX = ((x - rect.left) / rect.width()).coerceIn(0f, 1f)
            pointerY = ((y - rect.top) / rect.height()).coerceIn(0f, 1f)
            recordTrail()
            invalidate()
            onPointerChanged?.invoke(pointerX, pointerY)
        }

        // ---- floating joystick (landscape only) ----

        private fun joystickTouch(e: MotionEvent): Boolean {
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    if (bitmap == null) { onEmptyTap?.invoke(); return true }
                    joyPointerId = e.getPointerId(0)         // follow this finger only; extra fingers are ignored
                    joyX = e.x; joyY = e.y                   // the stick appears exactly where you touched
                    knobDX = 0f; knobDY = 0f; strength = 0f
                    joyDown = true
                    joyVisible = true
                    lastActiveMs = SystemClock.uptimeMillis()
                    if (pointerX < 0f) {                     // no pointer yet: start in the middle of the screenshot
                        pointerX = 0.5f; pointerY = 0.5f
                        onPointerChanged?.invoke(pointerX, pointerY)
                    }
                    parent?.requestDisallowInterceptTouchEvent(true)
                    startFrameLoop()
                    invalidate()
                }
                MotionEvent.ACTION_MOVE -> if (joyDown) {
                    val i = e.findPointerIndex(joyPointerId)
                    if (i >= 0) aim(e.getX(i) - joyX, e.getY(i) - joyY)
                }
                MotionEvent.ACTION_POINTER_UP -> if (e.getPointerId(e.actionIndex) == joyPointerId) releaseStick()
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    releaseStick()
                    if (e.actionMasked == MotionEvent.ACTION_UP) performClick()
                }
            }
            return true
        }

        /** (ox, oy) = how far the finger is from the stick's centre. Sets the direction and the 0..1 strength. */
        private fun aim(ox: Float, oy: Float) {
            lastActiveMs = SystemClock.uptimeMillis()
            val travel = STICK_TRAVEL_DP * density
            val dist = hypot(ox, oy)
            if (dist < 0.5f) { knobDX = 0f; knobDY = 0f; strength = 0f; return }
            dirX = ox / dist
            dirY = oy / dist
            val shown = minOf(dist, travel)                  // the knob stops at the rim even if the finger goes further
            knobDX = dirX * shown
            knobDY = dirY * shown
            // Strength grows linearly with distance (0 at the dead zone edge, 1 at the rim).
            strength = (((dist / travel).coerceAtMost(1f) - DEAD_ZONE) / (1f - DEAD_ZONE)).coerceAtLeast(0f)
        }

        private fun releaseStick() {
            if (!joyDown) return
            joyDown = false
            joyPointerId = -1
            knobDX = 0f; knobDY = 0f; strength = 0f
            lastActiveMs = SystemClock.uptimeMillis()        // the ~3 s countdown starts when the finger lifts
            onPointerChanged?.invoke(pointerX, pointerY)     // final position, for the readout
            invalidate()
        }

        private fun hideJoystickNow() {
            joyDown = false; joyVisible = false; joyPointerId = -1
            knobDX = 0f; knobDY = 0f; strength = 0f
            removeCallbacks(frameLoop)
            looping = false
            invalidate()
        }

        private fun startFrameLoop() {
            if (looping) return
            looping = true
            lastFrameNs = System.nanoTime()
            postOnAnimation(frameLoop)
        }

        /** Runs once per screen frame while the stick is visible: moves the pointer, handles the fade-out. */
        private val frameLoop = object : Runnable {
            override fun run() {
                val nowNs = System.nanoTime()
                val dt = ((nowNs - lastFrameNs) / 1_000_000_000f).coerceIn(0f, 0.05f)   // capped so a hiccup can't make it jump
                lastFrameNs = nowNs
                if (joyDown && strength > 0f) movePointer(dt)
                if (joyVisible && !joyDown && SystemClock.uptimeMillis() - lastActiveMs >= HOLD_MS + FADE_MS) joyVisible = false
                invalidate()
                if (joyVisible) postOnAnimation(this) else looping = false
            }
        }

        /** Game-style movement: speed = strength x top speed, in the direction the stick is pushed. */
        private fun movePointer(dt: Float) {
            if (rect.width() <= 0f || rect.height() <= 0f) return
            val pixels = strength * MAX_SPEED_DP_PER_S * density * dt
            pointerX = (pointerX + dirX * pixels / rect.width()).coerceIn(0f, 1f)
            pointerY = (pointerY + dirY * pixels / rect.height()).coerceIn(0f, 1f)
            recordTrail()
        }

        private fun joystickAlpha(): Float {
            if (joyDown) return 1f
            val idle = SystemClock.uptimeMillis() - lastActiveMs
            return if (idle <= HOLD_MS) 1f else (1f - (idle - HOLD_MS) / FADE_MS.toFloat()).coerceIn(0f, 1f)
        }

        private fun drawJoystick(canvas: Canvas) {
            if (!joyVisible) return
            val a = joystickAlpha()
            if (a <= 0f) return
            val r = STICK_RADIUS_DP * density
            val kr = KNOB_RADIUS_DP * density
            val kx = joyX + knobDX
            val ky = joyY + knobDY
            // White and see-through. The faint dark rim only exists so it is still visible over white parts of the screenshot.
            stickShadow.alpha = (70 * a).toInt()
            stickFill.alpha = (45 * a).toInt()
            stickRing.alpha = (150 * a).toInt()
            canvas.drawCircle(joyX, joyY, r, stickShadow)
            canvas.drawCircle(joyX, joyY, r, stickFill)
            canvas.drawCircle(joyX, joyY, r, stickRing)
            knobShadow.alpha = (70 * a).toInt()
            knobFill.alpha = (115 * a).toInt()
            knobRing.alpha = (200 * a).toInt()
            canvas.drawCircle(kx, ky, kr, knobShadow)
            canvas.drawCircle(kx, ky, kr, knobFill)
            canvas.drawCircle(kx, ky, kr, knobRing)
        }

        override fun onDetachedFromWindow() {
            hideJoystickNow()                                // the view is moved between layouts; never leave a stale stick
            super.onDetachedFromWindow()
        }

        private companion object {
            // ---- joystick feel: tweak these ----
            const val STICK_RADIUS_DP = 54f         // size of the outer circle
            const val KNOB_RADIUS_DP = 22f          // size of the thumb knob
            const val STICK_TRAVEL_DP = 40f         // how far the finger must go from the centre for full speed
            const val DEAD_ZONE = 0.10f             // fraction of the travel ignored, so a resting thumb doesn't drift the pointer
            const val MAX_SPEED_DP_PER_S = 420f     // pointer speed at full push (on-screen dp per second)
            const val HOLD_MS = 2700L               // stick stays this long after the last touch...
            const val FADE_MS = 300L                // ...then fades out: about 3 s in total

            // ---- small "dot" pointer (radii, in dp): red core, white ring, dark outer ring ----
            const val DOT_CORE_DP = 2f
            const val DOT_RING_DP = 3f
            const val DOT_OUTER_DP = 3.9f

            // ---- drag and drop ----
            val DRAG_BLUE = Color.rgb(37, 99, 235)
            const val MIN_TRAIL_GAP = 0.006f        // recorded route points closer than this (fraction of the screen) are dropped when sending
            const val MAX_TRAIL = 1500              // recorded while moving
            const val MAX_SENT_POINTS = 90          // the PC accepts at most 120
        }
    }
}
