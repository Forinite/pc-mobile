package com.example.pcremote

import android.app.Activity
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
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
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
 * The phone side of PC Remote, design v2.
 *
 * Remote tab (portrait): a top bar (which PC, is it online, Live or Classic), the PC screen as one big rounded picture with its
 * controls floating on it (Shot | Live, status, pointer readout, camera button, landscape), and underneath a control dock:
 * four big buttons (Move, Click, Drag, Keyboard), a row of quick actions you can swipe, and the clipboard strip.
 * Files and Tools are the other two tabs; Settings (theme, accent, connection, pairing) is a page that slides over everything.
 * Landscape: the picture fills the whole screen and a thin rail of buttons floats over it (a "more" button opens a second rail,
 * and a small handle folds the rails away). Touching the picture summons the see-through joystick as before.
 *
 * Two ways to reach the PC, switchable in Settings:
 *  - Live: an open Supabase Realtime connection (LiveLink.kt). Commands go at once, the Live view arrives as a stream.
 *  - Classic: commands wait in the database and the PC polls them about every 2 s; Live view polls frames. Always available,
 *    and what the app falls back to whenever Live is not up.
 */
class MainActivity : Activity() {
    private class Item(val id: Long, val text: String, var received: Boolean = false, val shown: String = text)

    private val items = mutableListOf<Item>()          // touched on the UI thread only
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var container: FrameLayout
    private lateinit var snack: Snack
    private lateinit var settings: SettingsScreen
    private lateinit var topTitle: TextView
    private lateinit var topSub: TextView
    private lateinit var connPill: Pill
    private lateinit var shotHint: LinearLayout          // "tap the camera" / "pair your PC" in the middle of the empty screen box
    private lateinit var shotHintText: TextView
    private lateinit var shotHintBtn: UiButton
    private lateinit var logView: TextView
    private lateinit var input: EditText
    private lateinit var shotView: ScreenshotView
    private lateinit var pointerInfo: TextView
    private lateinit var moveBtn: ActionTile             // Move the PC mouse to the pointer
    private lateinit var moveBtnL: IconButton            // the same inside landscape mode
    private lateinit var dragBtn: ActionTile             // Drag -> Drop -> Send drag
    private lateinit var dragBtnL: IconButton
    private lateinit var dragBar: LinearLayout           // hint + options, only while a drag is in progress (portrait)
    private lateinit var dragHint: TextView
    private lateinit var dragPathChip: UiButton
    private lateinit var dragControlChip: UiButton
    private var dragFollow = false                       // path style, remembered (prefs "drag_follow")
    private var dragJoystick = false                     // joystick instead of finger while dragging (landscape starts with the joystick)
    private lateinit var dotBtnL: IconButton             // landscape: big ring pointer <-> small dot pointer
    private var dotPref = false                          // remembered while the app runs; only applied in landscape

    // ---- the small text container: what the PC just copied, or text typed here, ready to paste on the PC ----
    private lateinit var clipPreview: TextView           // portrait: the clipboard strip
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
    private lateinit var appRoot: LinearLayout            // body (Remote | Files | Tools) + bottom bar; hidden as a whole in landscape mode
    private lateinit var files: FilesScreen
    private lateinit var quickBar: QuickBar
    private lateinit var tools: ToolsScreen              // third tab: idle overlay, keep awake, lock, zip upload (ToolsScreen.kt)
    private lateinit var tabRemote: NavItem
    private lateinit var tabFiles: NavItem
    private lateinit var tabTools: NavItem
    private lateinit var screenCard: FrameLayout          // the rounded box that holds the screenshot and its overlay chips
    private lateinit var activityPanel: LinearLayout      // raw-message box + log, shown in a sheet
    private var currentTab = 0
    private lateinit var landscapeRoot: FrameLayout
    private lateinit var railGroup: LinearLayout
    private lateinit var railMore: ScrollView
    private lateinit var railTab: IconButton
    private var railOpenMore = false
    private var railFolded = false
    private var landscapeMode = false
    private var baseUrl = ""
    private var apiKey = ""
    private var room = ""
    private var pcStatus = PcStatus.UNKNOWN

    // Screenshot state. lastShotId is read by the background poller, so it is volatile.
    @Volatile private var lastShotId = 0L
    private var screenW = 0                              // real PC screen size reported with the screenshot
    private var screenH = 0
    private val shotBusy = AtomicBoolean(false)
    private var upgradeHintShown = false

    // Screenshot status: grey = idle / nothing yet, yellow = waiting, green = received, red = failed. One pill per layout.
    private lateinit var pillPortrait: Pill
    private lateinit var pillLandscape: Pill
    private var pillColor = Color.rgb(158, 158, 158)
    private var pillText = "No screenshot yet"
    private var pillPulse = false
    private val dotPortrait = DotProxy()
    private val dotLandscape = DotProxy()
    private val shotInfo = InfoProxy()
    private inner class DotProxy {
        var color: Int
            get() = pillColor
            set(v) { pillColor = v; paintPills() }
        var contentDescription: CharSequence = ""
    }
    private inner class InfoProxy {
        var text: CharSequence
            get() = pillText
            set(v) { pillText = v.toString(); paintPills() }
    }
    private var shotState = SHOT_IDLE
    private var shotStateDetail = "No screenshot requested yet"
    private var shotReqSeq = 0                           // which request the timeout / failure belongs to
    private var shotReqItem: Item? = null                // the "screenshot" message, to see whether the PC picked it up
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
    private lateinit var modeSeg: Segmented
    private lateinit var shotBtn: IconButton
    private lateinit var qualityBtn: UiButton
    private lateinit var modeBtnL: IconButton

    // ---- the Live connection (LiveLink.kt) ----
    private var link: LiveLink? = null
    @Volatile private var linkState = "closed"
    @Volatile private var linkWelcomed = false           // the PC answered our hello: commands and frames may use the link
    @Volatile private var linkLastPong = 0L
    @Volatile private var linkRtt = -1
    @Volatile private var linkDenied = ""                // why the PC said no (shown in Settings)
    private var linkFrames = false                       // the Live view is currently fed by the link (not by polling the database)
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

    private fun paintPills() {
        if (!::pillPortrait.isInitialized) return
        pillPortrait.set(pillColor, pillText, pillPulse, onScreen = true)
        pillLandscape.set(pillColor, pillText, pillPulse, onScreen = true)
        refreshHint()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        Ui.init(this)
        val themeId = resources.getIdentifier(Ui.themeName(), "style", packageName)
        if (themeId != 0) setTheme(themeId)
        super.onCreate(savedInstanceState)
        val match = ViewGroup.LayoutParams.MATCH_PARENT
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        fun label(t: String, size: Float = 14f) = TextView(this).apply { text = t; textSize = size; setTextColor(Ui.text) }
        fun lp(w: Int, h: Int, weight: Float = 0f) = LinearLayout.LayoutParams(w, h, weight)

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
            override fun say(msg: String) { toast(msg) }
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
            override fun onStatus(status: PcStatus) { pcStatus = status; refreshTop() }
            override fun say(msg: String) { toast(msg) }
        })

        // ================= Remote tab =================
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(14), 0, dp(14), dp(8)) }

        // ---- top bar: which PC + whether it is reachable (left), how we are connected + settings (right) ----
        val topBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(4), dp(10), 0, dp(8)) }
        val titles = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        topTitle = label("PC Remote", 20f).apply { typeface = Typeface.create("sans-serif-medium", Typeface.BOLD); maxLines = 1; ellipsize = TextUtils.TruncateAt.END }
        topSub = label("", 12.5f).apply { setTextColor(Ui.muted); maxLines = 1; ellipsize = TextUtils.TruncateAt.END }
        titles.addView(topTitle); titles.addView(topSub)
        topBar.addView(titles, lp(0, wrap, 1f))
        connPill = Pill(this).apply { setOnClickListener { settings.open() } }
        topBar.addView(connPill, lp(wrap, dp(32)).apply { rightMargin = dp(6) })
        topBar.addView(IconButton(this, Icon.GEAR, UiKind.TEXT, 20, 22).apply { contentDescription = "Settings"; setOnClickListener { settings.open() } }, lp(dp(44), dp(44)))
        root.addView(topBar, lp(match, wrap))

        // ---- the screen: a rounded box that takes all spare height. Status, pointer and the camera button float on it. ----
        screenCard = FrameLayout(this)
        Ui.clipRounded(screenCard, Ui.dpf(this, 24))
        shotView = ScreenshotView(this).apply {
            minimumHeight = dp(160)
            onPointerChanged = { fx, fy -> updatePointerInfo(fx, fy) }
            onEmptyTap = { toast("Take a screenshot first (camera button).") }
        }
        screenCard.addView(shotView, FrameLayout.LayoutParams(match, match))
        pillPortrait = Pill(this).apply { setOnClickListener { toast("Screen status: $shotStateDetail") } }
        screenCard.addView(pillPortrait, FrameLayout.LayoutParams(wrap, dp(30), Gravity.TOP or Gravity.START).apply { setMargins(dp(10), dp(10), 0, 0) })
        modeSeg = Segmented(this, listOf("Shot", "Live"), 0, true) { setLive(it == 1) }
        screenCard.addView(modeSeg, FrameLayout.LayoutParams(wrap, wrap, Gravity.TOP or Gravity.END).apply { setMargins(0, dp(8), dp(10), 0) })
        pointerInfo = TextView(this).apply {
            text = "Tap the screen to place the pointer"; textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER_VERTICAL; minHeight = dp(30)
            maxLines = 1; ellipsize = TextUtils.TruncateAt.END; maxWidth = dp(200)
            background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 15))
            setPadding(dp(12), 0, dp(12), 0)
            visibility = View.GONE
        }
        screenCard.addView(pointerInfo, FrameLayout.LayoutParams(wrap, wrap, Gravity.BOTTOM or Gravity.START).apply { setMargins(dp(10), 0, 0, dp(10)) })
        shotBtn = IconButton(this, Icon.CAMERA, UiKind.PRIMARY, 26, 24).apply {
            contentDescription = "Take a new screenshot"; elevation = Ui.dpf(this@MainActivity, 4)
            setOnClickListener { requestScreenshot() }
        }
        val screenTools = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.END }
        screenTools.addView(IconButton(this, Icon.LANDSCAPE, UiKind.TEXT, 18, 20).apply {
            contentDescription = "Full-screen landscape mode"; background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 18))
            (getChildAt(0) as IconView).tint = Color.WHITE
            setOnClickListener { enterLandscape() }
        }, lp(dp(36), dp(36)).apply { bottomMargin = dp(10) })
        qualityBtn = UiButton(this, UiKind.PRIMARY, compact = true, radiusDp = 18).apply {
            contentDescription = "Live view quality"; elevation = Ui.dpf(this@MainActivity, 3); visibility = View.GONE
            setOnClickListener { pickQuality() }
        }
        screenTools.addView(qualityBtn, lp(wrap, dp(36)))
        screenTools.addView(shotBtn, lp(dp(52), dp(52)))
        screenCard.addView(screenTools, FrameLayout.LayoutParams(wrap, wrap, Gravity.BOTTOM or Gravity.END).apply { setMargins(0, 0, dp(10), dp(10)) })
        // the empty-state: tells what to do next (pair first, then take a screenshot)
        shotHintText = TextView(this).apply { textSize = 15f; setTextColor(Color.WHITE); gravity = Gravity.CENTER; setLineSpacing(0f, 1.15f) }
        shotHintBtn = UiButton(this, UiKind.PRIMARY, radiusDp = 14).apply { text = "Pair with your PC"; setOnClickListener { settings.open(showPairing = true) } }
        shotHint = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER; isClickable = false
            addView(IconView(this@MainActivity, Icon.MONITOR, Color.argb(200, 255, 255, 255), 44), lp(dp(52), dp(52)))
            addView(shotHintText, lp(wrap, wrap).apply { topMargin = dp(10) })
            addView(shotHintBtn, lp(wrap, dp(44)).apply { topMargin = dp(14) })
        }
        screenCard.addView(shotHint, FrameLayout.LayoutParams(wrap, wrap, Gravity.CENTER))
        root.addView(screenCard, lp(match, 0, 1f))

        // ---- the control dock: four big buttons ----
        val dock = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        moveBtn = ActionTile(this, Icon.TARGET, "Move here", UiKind.PRIMARY).apply {
            isEnabled = false; contentDescription = "Move the PC mouse to the pointer"; setOnClickListener { moveMouse() }
        }
        val clickTile = ActionTile(this, Icon.TAP, "Click").apply { setOnClickListener { clickMouse("left") } }
        dragBtn = ActionTile(this, Icon.MOVE, "Drag").apply {
            contentDescription = "Drag and drop: tap to pick up at the pointer, tap again to set the drop spot. Press and hold for options."
            setOnClickListener { dragButton() }
            setOnLongClickListener { dragOptions(); true }
        }
        val keysTile = ActionTile(this, Icon.KEYBOARD, "Keyboard").apply { setOnClickListener { quickBar.openKeyboard() } }
        dock.addView(moveBtn, lp(0, dp(62), 1.25f))
        for (t in listOf(clickTile, dragBtn, keysTile)) dock.addView(t, lp(0, dp(62), 1f).apply { leftMargin = dp(8) })
        root.addView(dock, lp(match, wrap).apply { topMargin = dp(10) })

        // while a drag is in progress: what it is doing + the choices (hidden otherwise)
        dragBar = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        dragHint = TextView(this).apply { textSize = 13f; setTextColor(Ui.text); setPadding(dp(4), dp(8), dp(4), dp(2)) }
        dragBar.addView(dragHint)
        val dragChips = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun dchip(onClick: () -> Unit) = UiButton(this, UiKind.CHIP, compact = true, radiusDp = 18).apply {
            textSize = 13f; setOnClickListener { onClick() }
        }.also { dragChips.addView(it, lp(wrap, dp(36)).apply { setMargins(0, 0, dp(8), 0) }) }
        dragPathChip = dchip { setDragFollow(!dragFollow) }
        dragControlChip = dchip { setDragJoystick(!dragJoystick) }
        dchip { cancelDrag() }.text = "Cancel drag"
        dragBar.addView(chipScroller(this, dragChips), lp(match, wrap).apply { topMargin = dp(4) })
        root.addView(dragBar, lp(match, wrap))

        // ---- quick actions: swipe sideways ----
        val chips = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun chip(icon: Icon, t: String, description: String, onClick: () -> Unit) {
            val c = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; contentDescription = description
                setPadding(dp(12), 0, dp(14), 0)
                background = Ui.ripple(Ui.shape(Ui.surface, Ui.dpf(this@MainActivity, 18), Ui.line, if (Ui.dark) 0 else dp(1)), Ui.dpf(this@MainActivity, 18))
                setOnClickListener { Ui.haptic(this); onClick() }
            }
            c.addView(IconView(this, icon, Ui.muted, 16), lp(dp(18), dp(18)).apply { rightMargin = dp(7) })
            c.addView(TextView(this).apply { text = t; textSize = 13f; setTextColor(Ui.text); maxLines = 1 })
            chips.addView(c, lp(wrap, dp(38)).apply { setMargins(0, 0, dp(8), 0) })
        }
        chip(Icon.KEYS, "Shortcuts", "Keyboard shortcuts for the PC (Ctrl+Z, Alt+Tab, your own…)") { shortcutsUi.open() }
        chip(Icon.TAP, "Right-click", "Right-click at the pointer") { clickMouse("right") }
        chip(Icon.TAP, "Double-click", "Double-click at the pointer") { pcAction("click:double", "Double-click sent") }
        chip(Icon.ENTER, "Enter", "Press Enter on the PC") { pcAction("enter", "Enter sent") }
        chip(Icon.SELECT_ALL, "Select all", "Select all on the PC (Ctrl+A)") { pcAction("select:all", "Select all sent") }
        chip(Icon.COPY, "Copy on PC", "Copy on the PC (Ctrl+C); the copied text appears in the clipboard strip") { pcAction("copy", "Copy sent") }
        chip(Icon.VOLUME, "Volume", "Change the PC volume") { showVolume() }
        chip(Icon.INFO, "Screen info", "Ask the PC for its screen size") { send("display:info", false) }
        root.addView(chipScroller(this, chips), lp(match, wrap).apply { topMargin = dp(8) })

        // ---- clipboard strip: text copied on the PC (or typed here). Tap to edit; copy it to the phone; paste it on the PC. ----
        val clipCard = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            background = Ui.shape(Ui.surface, Ui.dpf(this@MainActivity, 18), Ui.line, if (Ui.dark) 0 else dp(1))
            setPadding(dp(14), dp(6), dp(8), dp(6))
        }
        clipPreview = TextView(this).apply {
            textSize = 13f; maxLines = 2; ellipsize = TextUtils.TruncateAt.END
            hint = "Text copied on the PC (or typed here) appears here"
            setHintTextColor(Ui.muted); setTextColor(Ui.text)
            gravity = Gravity.CENTER_VERTICAL; minHeight = dp(40)
            setOnClickListener { openEditor() }
        }
        clipCard.addView(clipPreview, lp(0, wrap, 1f))
        clipCard.addView(IconButton(this, Icon.EDIT, UiKind.TEXT, 12, 20).apply { contentDescription = "Edit the text full screen"; setOnClickListener { openEditor() } }, lp(dp(40), dp(40)))
        clipCard.addView(IconButton(this, Icon.COPY, UiKind.TEXT, 12, 20).apply { contentDescription = "Copy this text to the phone"; setOnClickListener { copyToPhone() } }, lp(dp(40), dp(40)))
        clipCard.addView(IconButton(this, Icon.PASTE, UiKind.PRIMARY, 14, 20).apply { contentDescription = "Paste this text on the PC"; setOnClickListener { pasteOnPc(clipText) } },
            lp(dp(44), dp(40)).apply { leftMargin = dp(4) })
        root.addView(clipCard, lp(match, wrap).apply { topMargin = dp(8) })

        // ---- activity (opened from Settings or the top bar): the raw message box and the full log ----
        input = EditText(this).apply {
            hint = "Type a message or command for the PC"
            maxLines = 3
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        Ui.styleField(input)
        logView = label("", 12f)
        activityPanel = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val sendRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        sendRow.addView(input, lp(0, wrap, 1f))
        sendRow.addView(UiButton(this, UiKind.PRIMARY).apply { text = "Send"; setOnClickListener { send(input.text.toString(), true) } }, lp(wrap, dp(48)).apply { leftMargin = dp(8) })
        activityPanel.addView(sendRow, lp(match, wrap))
        activityPanel.addView(ScrollView(this).apply { addView(logView) }, lp(match, dp(240)).apply { topMargin = dp(12) })
        portraitRoot = root

        // ================= landscape: the picture fills the screen, rails float over it =================
        landscapeRoot = FrameLayout(this).apply { setBackgroundColor(Color.BLACK); visibility = View.GONE }
        shotHolder = FrameLayout(this)
        landscapeRoot.addView(shotHolder, FrameLayout.LayoutParams(match, match))
        pillLandscape = Pill(this)
        landscapeRoot.addView(pillLandscape, FrameLayout.LayoutParams(wrap, dp(30), Gravity.TOP or Gravity.START).apply { setMargins(dp(12), dp(10), 0, 0) })
        clipChip = TextView(this).apply {
            textSize = CLIP_PREVIEW_SP; maxLines = 1; ellipsize = TextUtils.TruncateAt.END; maxWidth = dp(220)
            setTextColor(Color.WHITE); alpha = 0.85f
            background = GradientDrawable().apply { setColor(Color.argb(170, 0, 0, 0)); cornerRadius = dp(6).toFloat() }
            setPadding(dp(6), dp(1), dp(6), dp(1)); visibility = View.GONE
            setOnClickListener { openEditor() }
        }
        landscapeRoot.addView(clipChip, FrameLayout.LayoutParams(wrap, wrap, Gravity.TOP or Gravity.START).apply { setMargins(dp(12), dp(46), 0, 0) })

        fun rbtn(icon: Icon, description: String, kind: UiKind = UiKind.TONAL, onClick: () -> Unit) = IconButton(this, icon, kind, 14, 22).apply {
            contentDescription = description; setOnClickListener { onClick() }
        }
        val rail = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 26)); setPadding(dp(5), dp(6), dp(5), dp(6))
        }
        fun rsize() = lp(dp(44), dp(44)).apply { setMargins(0, dp(3), 0, dp(3)) }
        rail.addView(rbtn(Icon.CLOSE, "Leave landscape mode") { exitLandscape() }, rsize())
        modeBtnL = rbtn(Icon.LIVE, "Switch between screenshot and live view") { setLive(!liveMode) }
        rail.addView(modeBtnL, rsize())
        rail.addView(rbtn(Icon.CAMERA, "Take screenshot") { if (liveMode) setLive(false); requestScreenshot() }, rsize())
        moveBtnL = rbtn(Icon.TARGET, "Move PC mouse to the pointer", UiKind.PRIMARY) { moveMouse() }.apply { isEnabled = false }
        rail.addView(moveBtnL, rsize())
        rail.addView(rbtn(Icon.TAP, "Click") { clickMouse("left") }, rsize())
        dragBtnL = rbtn(Icon.MOVE, "Drag and drop: tap to pick up at the pointer, again to set the drop spot, again to send. Press and hold for options.") { dragButton() }
            .apply { setOnLongClickListener { dragOptions(); true } }
        rail.addView(dragBtnL, rsize())
        rail.addView(rbtn(Icon.MORE, "More buttons") { toggleRailMore() }, rsize())

        val more = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 26)); setPadding(dp(5), dp(6), dp(5), dp(6))
        }
        fun msize() = lp(dp(40), dp(40)).apply { setMargins(0, dp(2), 0, dp(2)) }
        more.addView(rbtn(Icon.TAP, "Right-click") { clickMouse("right") }.also { it.contentDescription = "Right-click" }, msize())
        more.addView(rbtn(Icon.ENTER, "Enter key") { pcAction("enter", "Enter sent") }, msize())
        more.addView(rbtn(Icon.SELECT_ALL, "Select all on the PC (Ctrl+A)") { pcAction("select:all", "Select all sent") }, msize())
        more.addView(rbtn(Icon.COPY, "Copy on the PC (Ctrl+C)") { pcAction("copy", "Copy sent") }, msize())
        more.addView(rbtn(Icon.KEYS, "Keyboard shortcuts") { shortcutsUi.open() }, msize())
        more.addView(rbtn(Icon.KEYBOARD, "PC keyboard") { quickBar.openKeyboard() }, msize())
        more.addView(rbtn(Icon.EDIT, "Edit the text full screen") { openEditor() }, msize())
        more.addView(rbtn(Icon.PASTE, "Paste this text on the PC") { pasteOnPc(clipText) }, msize())
        dotBtnL = rbtn(Icon.CIRCLE, "Switch the pointer between the big ring and a small dot") { toggleDot() }
        more.addView(dotBtnL, msize())
        railMore = ScrollView(this).apply { isVerticalScrollBarEnabled = false; addView(more); visibility = View.GONE }
        railGroup = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        railGroup.addView(railMore, lp(wrap, match).apply { rightMargin = dp(6); topMargin = dp(8); bottomMargin = dp(8) })
        railGroup.addView(rail, lp(wrap, wrap))
        railGroup.addView(IconButton(this, Icon.CHEVRON, UiKind.TEXT, 12, 18).apply {
            contentDescription = "Fold the buttons away"; background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 14))
            (getChildAt(0) as IconView).tint = Color.WHITE
            setOnClickListener { foldRails(true) }
        }, lp(dp(22), dp(60)).apply { leftMargin = dp(4) })
        landscapeRoot.addView(railGroup, FrameLayout.LayoutParams(wrap, match, Gravity.END).apply { setMargins(0, dp(6), dp(6), dp(6)) })
        railTab = IconButton(this, Icon.BACK, UiKind.TEXT, 14, 18).apply {
            contentDescription = "Show the buttons"; background = Ui.shape(Ui.scrim, Ui.dpf(this@MainActivity, 14))
            (getChildAt(0) as IconView).tint = Color.WHITE
            visibility = View.GONE; setOnClickListener { foldRails(false) }
        }
        landscapeRoot.addView(railTab, FrameLayout.LayoutParams(dp(26), dp(64), Gravity.END or Gravity.CENTER_VERTICAL))

        // ================= navigation + tabs =================
        container = FrameLayout(this)
        fun navItem(icon: Icon, name: String, onClick: () -> Unit) = NavItem(this, icon, name).apply { setOnClickListener { onClick() } }
        tabRemote = navItem(Icon.MONITOR, "Remote") { selectTab(0) }
        tabFiles = navItem(Icon.FOLDER, "Files") { selectTab(1) }
        tabTools = navItem(Icon.SLIDERS, "Tools") { selectTab(2) }
        val nav = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Ui.surface)
            setPadding(dp(16), dp(8), dp(16), dp(10))
        }
        nav.addView(tabRemote, lp(0, match, 1f)); nav.addView(tabFiles, lp(0, match, 1f)); nav.addView(tabTools, lp(0, match, 1f))
        val body = FrameLayout(this)
        body.addView(portraitRoot, FrameLayout.LayoutParams(match, match))
        body.addView(files, FrameLayout.LayoutParams(match, match))
        body.addView(tools, FrameLayout.LayoutParams(match, match))
        appRoot = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Ui.bg) }
        appRoot.addView(body, lp(match, 0, 1f))
        appRoot.addView(View(this).apply { setBackgroundColor(Ui.line) }, lp(match, if (Ui.dark) 0 else 1))
        appRoot.addView(nav, lp(match, dp(72)))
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
        editorBar.addView(editorCount, lp(0, wrap, 1f))
        editorBar.addView(UiButton(this, UiKind.PRIMARY, radiusDp = 12).apply {
            text = "Paste on PC"
            setOnClickListener { if (pasteOnPc(editorInput.text.toString())) closeEditor() }
        })
        editorOverlay.addView(editorBar, lp(match, wrap))
        val templateBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val barLp = { lp(wrap, dp(36)).apply { setMargins(0, dp(6), dp(8), dp(6)) } }
        templateBar.addView(UiButton(this, UiKind.TONAL, compact = true).apply { text = "Templates"; setOnClickListener { templateUi.openList() } }, barLp())
        templateBar.addView(UiButton(this, UiKind.TONAL, compact = true).apply { text = "Save as template"; setOnClickListener { templateUi.saveCurrent() } }, barLp())
        templateBar.addView(UiButton(this, UiKind.TEXT, compact = true).apply { text = "Clear"; setOnClickListener { editorInput.setText("") } }, barLp())
        editorOverlay.addView(templateBar, lp(match, wrap))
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
        editorOverlay.addView(editorInput, lp(match, 0, 1f))
        container.addView(editorOverlay, FrameLayout.LayoutParams(match, match))

        settings = SettingsScreen(this, object : SettingsHost {
            override fun pairingView(): View = pairing.view
            override fun isPaired(): Boolean = room.isNotEmpty()
            override fun pairedLabel(): String = if (room.isEmpty()) "" else "your PC (…${room.takeLast(4)})"
            override fun liveEnabled(): Boolean = liveWanted
            override fun setLiveEnabled(on: Boolean) { applyLiveWanted(on) }
            override fun connDetail(): String = connDetailText()
            override fun livePreset(): String = this@MainActivity.livePreset
            override fun setLivePreset(p: String) { changePreset(p) }
            override fun keepScreenOn(): Boolean = prefs.getBoolean("keep_on", true)
            override fun setKeepScreenOn(on: Boolean) { prefs.edit().putBoolean("keep_on", on).apply(); applyKeepOn() }
            override fun themeChanged() { ui.postDelayed({ recreate() }, 160) }
            override fun showActivity() { this@MainActivity.showActivity() }
            override fun unpair() { forgetPairing() }
            override fun version(): String = versionName()
        })
        container.addView(settings, FrameLayout.LayoutParams(match, match))
        snack = Snack(container)
        setContentView(container)

        dragFollow = prefs.getBoolean("drag_follow", false)
        shotView.dragFollow = dragFollow
        updateDragUi()
        prefs.getString("pairing", "")?.let { applyPairing(it) }
        livePreset = prefs.getString("live_preset", "med") ?: "med"
        refreshModeUi()
        updatePairStatus()
        loadCachedShot()
        refreshClipViews()
        render()
        files.restore()
        selectTab(0, animate = false)
        showSystemBars()
        paintPills()
        if (savedInstanceState == null) handleIncoming(intent)
        if (room.isEmpty()) container.post { settings.open(showPairing = true) }       // first run: straight to pairing
    }

    /** 0 = Remote, 1 = Files, 2 = Tools. */
    private fun selectTab(i: Int, animate: Boolean = true) {
        val changed = i != currentTab
        currentTab = i
        currentFocus?.let {
            (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(it.windowToken, 0)
        }
        val views = listOf<View>(portraitRoot, files, tools)
        views.forEachIndexed { k, v ->
            if (k == i) {
                if (animate && changed) Ui.fadeIn(v, Ui.NORMAL, Ui.dpf(this, 10)) else v.visibility = View.VISIBLE
            } else v.visibility = View.GONE
        }
        files.onShown(i == 1)
        tools.onShown(i == 2)
        tabRemote.setActive(i == 0, animate)
        tabFiles.setActive(i == 1, animate)
        tabTools.setActive(i == 2, animate)
    }

    // ---------------- status in the top bar ----------------

    private fun refreshTop() {
        if (!::topSub.isInitialized) return
        val paired = room.isNotEmpty()
        topTitle.text = if (paired) "My PC" else "PC Remote"
        val sub: String
        val dotColor: Int
        if (!paired) { sub = "Not paired"; dotColor = Ui.danger }
        else if (!pcStatus.known) { sub = "Checking…"; dotColor = Ui.muted }
        else if (!pcStatus.online) { sub = "Offline"; dotColor = Ui.danger }
        else {
            val bits = ArrayList<String>()
            bits.add("Online")
            if (pcStatus.lockEngaged) bits.add("locked")
            if (pcStatus.hasBattery != false && pcStatus.percent != null) bits.add((if (pcStatus.charging || pcStatus.ac == true) "⚡ " else "") + pcStatus.percent + "%")
            sub = bits.joinToString(" · "); dotColor = Ui.ok
        }
        val s = SpannableString("●  $sub")
        s.setSpan(ForegroundColorSpan(dotColor), 0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        topSub.text = s
        refreshConnPill()
        refreshHint()
    }

    private fun refreshConnPill() {
        if (!::connPill.isInitialized) return
        when {
            room.isEmpty() -> connPill.set(Ui.muted, "No PC")
            linkWelcomed -> connPill.set(Ui.ok, if (linkRtt >= 0) "Live · $linkRtt ms" else "Live")
            liveWanted && linkState == "joined" -> connPill.set(Ui.warn, "Live · waiting", pulsing = true)
            liveWanted -> connPill.set(Ui.warn, "Live · connecting", pulsing = true)
            else -> connPill.set(Ui.muted, "Classic")
        }
    }

    private fun connDetailText(): String = when {
        room.isEmpty() -> "Pair with a PC first."
        !liveWanted -> "Classic: commands reach the PC within about 2 seconds."
        linkWelcomed -> "Live is connected" + (if (linkRtt >= 0) " ($linkRtt ms round trip)" else "") + ". Commands arrive at once."
        linkDenied.isNotEmpty() -> "The PC did not accept Live: $linkDenied. Using Classic meanwhile."
        linkState == "joined" -> "Live is up but the PC has not answered yet (is the PC app updated and running?). Using Classic meanwhile."
        else -> "Connecting to Live… Using Classic meanwhile."
    }

    /** The big "what to do next" message in the middle of an empty screen box. */
    private fun refreshHint() {
        if (!::shotHint.isInitialized) return
        val paired = room.isNotEmpty()
        val empty = shotBmp == null && !liveMode
        val show = !paired || empty
        if (!paired) { shotHintText.text = "Pair this phone with your PC\nto see and control it"; shotHintBtn.visibility = View.VISIBLE }
        else { shotHintText.text = "Tap the camera to see your PC\nor switch to Live"; shotHintBtn.visibility = View.GONE }
        if (show && shotHint.visibility != View.VISIBLE) Ui.fadeIn(shotHint)
        else if (!show && shotHint.visibility == View.VISIBLE) Ui.fadeOut(shotHint)
        pointerInfo.visibility = if (show) View.GONE else View.VISIBLE
    }

    private fun applyKeepOn() {
        val on = prefs.getBoolean("keep_on", true) && liveMode
        if (on) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    // ---------------- landscape rails ----------------

    private fun toggleRailMore() {
        railOpenMore = !railOpenMore
        if (railOpenMore) { railMore.alpha = 0f; railMore.translationX = dp(24).toFloat(); railMore.visibility = View.VISIBLE
            railMore.animate().alpha(1f).translationX(0f).setDuration(Ui.NORMAL).start() }
        else railMore.animate().alpha(0f).translationX(dp(24).toFloat()).setDuration(Ui.FAST).withEndAction { railMore.visibility = View.GONE }.start()
    }

    private fun foldRails(fold: Boolean) {
        railFolded = fold
        if (fold) {
            railGroup.animate().translationX(railGroup.width.toFloat() + dp(12)).alpha(0f).setDuration(Ui.NORMAL).withEndAction { railGroup.visibility = View.GONE }.start()
            railTab.visibility = View.VISIBLE; Ui.fadeIn(railTab)
        } else {
            railTab.visibility = View.GONE
            railGroup.visibility = View.VISIBLE
            railGroup.animate().translationX(0f).alpha(1f).setDuration(Ui.NORMAL).start()
        }
    }

    // ---------------- sheets: volume, quality, activity ----------------

    /** Volume slider: the PC changes when you let go. */
    private fun showVolume() {
        var level = prefs.getInt("volume", 50)
        val value = TextView(this).apply { textSize = 34f; gravity = Gravity.CENTER; setTextColor(Ui.text); text = "$level%"; typeface = Typeface.create("sans-serif-medium", Typeface.BOLD) }
        val bar = SeekBar(this).apply {
            max = 100; progress = level
            progressTintList = android.content.res.ColorStateList.valueOf(Ui.primary)
            thumbTintList = android.content.res.ColorStateList.valueOf(Ui.primary)
        }
        bar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, p: Int, fromUser: Boolean) { level = p; value.text = "$p%" }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {
                prefs.edit().putInt("volume", level).apply()
                send("volume:$level", false)
            }
        })
        val sheet = Sheet(this, "PC volume")
        sheet.add(value)
        sheet.add(bar, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(10) })
        sheet.add(UiButton(this, UiKind.TONAL).apply { text = "Mute / unmute"; setOnClickListener { send("volume:mute", false) } },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(48)).apply { topMargin = dp(16) })
        sheet.show()
    }

    /** The raw message box and the full log (rarely needed, so it lives in a sheet instead of taking screen space). */
    private fun showActivity() {
        (activityPanel.parent as? ViewGroup)?.removeView(activityPanel)
        Sheet(this, "Activity").add(activityPanel).show()
    }

    private fun pickQuality() {
        val sheet = Sheet(this, "Live view quality")
        listOf(Triple("low", "Low", "Smallest, for slow connections"), Triple("med", "Medium", "Good for most"), Triple("high", "High", "Sharpest, uses the most data"))
            .forEach { (k, name, d) -> sheet.item(Icon.MONITOR, name, d, checked = k == livePreset) { changePreset(k) } }
        sheet.show()
    }

    private fun changePreset(p: String) {
        livePreset = p
        prefs.edit().putString("live_preset", p).apply()
        refreshModeUi()
        if (liveMode) startLiveStream()
    }

    // ---------------- Live connection ----------------

    private fun applyLiveWanted(on: Boolean) {
        liveWanted = on
        if (on) startLink() else { stopLink(); if (liveMode && linkFrames) { linkFrames = false; startClassicLive() } }
        refreshConnPill()
        settings.refresh()
    }

    private fun startLink() {
        if (link != null || room.isEmpty() || !liveWanted) return
        val l = LiveLink(LiveLink.urlFor(baseUrl, apiKey), LiveLink.topicFor(room), { event, p -> onLinkMessage(event, p) }) { s ->
            runOnUiThread {
                linkState = s
                if (s != "joined") linkLost(if (s == "closed") "" else "the live connection dropped")
                else ui.post(linkTick)
                refreshConnPill(); settings.refresh()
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
        if (liveMode && linkFrames) { linkFrames = false; startClassicLive() }
        linkWaiting.clear()
    }

    /** The PC stopped answering over the link: everything carries on through the database. */
    private fun linkLost(why: String) {
        if (!linkWelcomed && why.isEmpty()) return
        val was = linkWelcomed
        linkWelcomed = false; linkRtt = -1
        if (was && why.isNotEmpty()) snack.show("Live paused ($why) - using Classic")
        if (liveMode && linkFrames) { linkFrames = false; startClassicLive() }
        refreshConnPill(); settings.refresh()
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
                    refreshConnPill(); settings.refresh()
                }
            }
            "pong" -> {
                linkLastPong = SystemClock.elapsedRealtime()
                val t = p.optDouble("t", 0.0)
                if (t > 0) linkRtt = (System.currentTimeMillis() - (t * 1000)).toInt().coerceIn(0, 9999)
                runOnUiThread { refreshConnPill() }
            }
            "fr" -> {
                linkLastPong = SystemClock.elapsedRealtime()
                if (!liveMode) return
                val bytes = try { Base64.decode(p.optString("jpg"), Base64.DEFAULT) } catch (e: Exception) { return }
                val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size) ?: return
                val w = p.optInt("sw", bmp.width); val h = p.optInt("sh", bmp.height)
                runOnUiThread { if (liveMode && linkFrames) showFrame(bmp, w, h) }
            }
            "deny" -> runOnUiThread { linkDenied = p.optString("why", "refused"); linkLost(""); linkWelcomed = false; refreshConnPill(); settings.refresh() }
            "bye" -> runOnUiThread { linkLost(p.optString("why", "the PC ended the session")) }
            "res" -> runOnUiThread {
                val id = p.optInt("id")
                val item = linkWaiting.remove(id)
                if (item != null) { item.received = true; render() }
                if (!p.optBoolean("ok")) snack.show("The PC said: " + p.optString("text", "no"))
            }
        }
    }

    /** Ask for the live picture on whichever road is up. */
    private fun startLiveStream() {
        if (linkWelcomed && link != null) {
            linkFrames = true
            val (w, q, fps) = when (livePreset) { "low" -> Triple(720, 45, 10); "high" -> Triple(1440, 65, 8); else -> Triple(1024, 55, 10) }
            link?.send("start", JSONObject().put("s", linkSid).put("w", w).put("q", q).put("fps", fps))
            setLiveStatus(Color.rgb(255, 193, 7), "Starting live view…", true)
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

    override fun onResume() {
        super.onResume()
        checkIdle()
        lastUseMs = SystemClock.elapsedRealtime()
        ui.post(poller); ui.post(clipPoller); ui.postDelayed(idleCheck, 15000)
        files.onResume()
        tools.onResume()
        quickBar.onResume()
        if (liveWanted) startLink()
        if (liveMode) {                                  // back in the app with live view on: ask the PC again and keep watching
            liveStartCmdMs = SystemClock.elapsedRealtime()
            startClassicLive()                           // the link takes over by itself once the PC answers
        }
        applyKeepOn()
        refreshTop()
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
        quickBar.onPause()
        liveGen++                                        // stop polling; the PC stops streaming by itself ~20 s after we stop looking
        if (liveMode && linkFrames) link?.send("stop", JSONObject().put("s", linkSid))
        stopLink()                                       // the live connection is only kept while the app is on screen
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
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
        if (room != before) { setLive(false); resetShot(); resetClip(); files.onRoomChanged(); tools.onRoomChanged(); quickBar.onRoomChanged() }
        updatePairStatus()
        if (room != before) { stopLink(); startLink() }
        settings.pairingDone()
    }

    private fun forgetPairing() {
        val had = room.isNotEmpty()
        baseUrl = ""; apiKey = ""; room = ""
        prefs.edit().remove("pairing").apply()
        if (had) { setLive(false); stopLink(); resetShot(); resetClip(); files.onRoomChanged(); tools.onRoomChanged(); quickBar.onRoomChanged() }
        pcStatus = PcStatus.UNKNOWN
        updatePairStatus()
    }

    private fun applyPairing(raw: String): Boolean {
        val p = raw.trim().split("|")
        if (p.size != 3 || !p[0].startsWith("https://") || p[1].isBlank() || p[2].length < 12) return false
        baseUrl = p[0].trimEnd('/'); apiKey = p[1]; room = p[2]
        return true
    }

    private fun updatePairStatus() {
        refreshTop()
        if (::settings.isInitialized) settings.refresh()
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
            toastShort("Screenshot requested")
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
        pillPulse = state == SHOT_PENDING
        dotPortrait.color = c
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
        refreshHint()
        if (shotView.pointerX >= 0f) updatePointerInfo(shotView.pointerX, shotView.pointerY)   // refresh the px readout
    }

    // ---------------- live view ----------------

    private fun refreshModeUi() {
        if (modeSeg.index != (if (liveMode) 1 else 0)) modeSeg.select(if (liveMode) 1 else 0)
        shotBtn.visibility = if (liveMode) View.GONE else View.VISIBLE
        qualityBtn.visibility = if (liveMode) View.VISIBLE else View.GONE
        qualityBtn.text = presetName(livePreset)
        modeBtnL.setIcon(if (liveMode) Icon.STOP else Icon.LIVE)
        modeBtnL.contentDescription = if (liveMode) "Stop live view" else "Start live view"
        applyKeepOn()
        refreshHint()
    }

    private fun presetName(p: String) = when (p) { "low" -> "Low"; "high" -> "High"; else -> "Medium" }

    private fun setLiveStatus(color: Int, text: String, pulsing: Boolean = false) {
        pillPulse = pulsing
        pillColor = color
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
            setLiveStatus(Color.rgb(255, 193, 7), "Starting live view…", true)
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
            pillPulse = false
            setShotStatus(shotState, shotStateDetail)    // the screenshot light, as it was
            if (landscapeMode) toastShort("Live view off")
        }
        refreshModeUi()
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
        if (shotHint.visibility == View.VISIBLE) refreshHint()
        val fps = if (frameTimes.size < 2) 0f else (frameTimes.size - 1) * 1000f / maxOf(1L, now - frameTimes.first())
        setLiveStatus(Color.rgb(46, 184, 92), String.format(Locale.US, "LIVE · %s · %.1f fps", presetName(livePreset), fps))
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
        pointerInfo.text = "Tap the screen to place the pointer"
        shotBmp = null
        refreshHint()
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
        landscapeRoot.alpha = 0f; landscapeRoot.animate().alpha(1f).setDuration(Ui.NORMAL).start()
        updateDragUi()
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
        updateDragUi()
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
        dragBtn.setLabel(label)
        dragBtn.setActiveIcon(when (st) { 0 -> Icon.MOVE; 1 -> Icon.DOWNLOAD; else -> Icon.SEND })
        dragBtnL.setIcon(when (st) { 0 -> Icon.MOVE; 1 -> Icon.DOWNLOAD; else -> Icon.SEND })
        dragBtnL.contentDescription = when (st) { 0 -> "Drag: pick up at the pointer"; 1 -> "Drop: set the drop spot"; else -> "Send the drag to the PC" }
        val showBar = st != 0 && !landscapeMode
        if (showBar && dragBar.visibility != View.VISIBLE) Ui.fadeIn(dragBar, Ui.NORMAL, Ui.dpf(this, 8))
        else if (!showBar) dragBar.visibility = View.GONE
        dragHint.text = if (st == 1) "Dragging - move the pointer to where it should be dropped, then tap Drop. Nothing is sent yet."
            else "Drop spot set. Move the pointer to shift it, then tap Send drag."
        dragPathChip.text = if (dragFollow) "Path: follows my pointer" else "Path: straight line"
        dragControlChip.text = if (dragJoystick) "Moving with: joystick" else "Moving with: finger"
    }

    private fun dragOptions() {
        val st = shotView.dragState
        val sheet = Sheet(this, "Drag and drop")
        sheet.item(Icon.MOVE, "Path of the drag", if (dragFollow) "Follows how I move the pointer - tap for a straight line" else "A straight line - tap to follow how I move the pointer") { setDragFollow(!dragFollow) }
        if (st != 0) sheet.item(Icon.TARGET, "Move the pointer with", if (dragJoystick) "The joystick - tap to use my finger" else "My finger - tap to use the joystick") { setDragJoystick(!dragJoystick) }
        if (st != 0) sheet.item(Icon.CLOSE, "Cancel the drag", danger = true) { cancelDrag() }
        sheet.show()
    }

    private fun toggleDot() {
        dotPref = !dotPref
        shotView.compactPointer = dotPref
        dotBtnL.setIcon(if (dotPref) Icon.DOT else Icon.CIRCLE)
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
        else if (settings.isOpen) settings.close()
        else if (landscapeMode) exitLandscape()
        else if (currentTab == 2) selectTab(0)
        else if (currentTab == 1) { if (!files.handleBack()) selectTab(0) }     // Files: close the newest column, then go back to Remote
        else super.onBackPressed()
    }

    // ---------------- zip upload: file picker result, and "Share to PC Remote" from other apps ----------------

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

    private fun copyToPhone() {
        if (clipText.isEmpty()) { toast("There is no text to copy."); return }
        (getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("PC Remote", clipText))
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

    private fun send(text: String, clearOnSuccess: Boolean, label: String? = null, onFail: ((String) -> Unit)? = null, onSuccess: (() -> Unit)? = null) {
        if (text.isBlank()) { toast("Type something first."); onFail?.invoke("nothing to send"); return }
        if (text.length > MAX_BODY) { toast("That is too long (max $MAX_BODY characters)."); onFail?.invoke("too long"); return }
        if (room.isEmpty()) { toast("Pair with the PC first."); onFail?.invoke("not paired"); return }
        val r = room
        val l = link
        if (linkWelcomed && l != null && l.state == "joined") {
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
            (if (it.received) "✔✔ Received by PC" else "✔ Sent, waiting for PC") + "  #${it.id}\n" + it.shown
        }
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

    private fun toast(msg: String) { if (::snack.isInitialized) snack.show(msg, 4200) else Toast.makeText(this, msg, Toast.LENGTH_LONG).show() }
    private fun toastShort(msg: String) { if (::snack.isInitialized) snack.show(msg) else Toast.makeText(this, msg, Toast.LENGTH_SHORT).show() }

    private companion object {
        const val TAG = "PCRemote"
        const val REQ_ZIP = 4711                          // request code of the zip file picker
        const val SHOT_FILE = "last_screenshot.png"
        const val MAX_BODY = 20000                        // longest message; must match supabase/setup.sql
        const val MAX_PASTE = MAX_BODY - 6                // minus the "paste:" prefix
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
