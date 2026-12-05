package com.example.pcremote

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.pm.ActivityInfo
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextUtils
import android.text.TextWatcher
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
import android.widget.LinearLayout
import android.widget.ScrollView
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
    private lateinit var tabRemote: Button
    private lateinit var tabFiles: Button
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

    // Every 2 s: (1) ask whether the PC acknowledged our unconfirmed messages, (2) ask for a newer screenshot.
    private val poller = object : Runnable {
        override fun run() {
            val pending = items.filter { !it.received }.map { it.id }
            if (pending.isNotEmpty() && room.isNotEmpty()) thread { checkStatuses(pending) }
            if (room.isNotEmpty() && shotBusy.compareAndSet(false, true)) {
                thread { try { fetchScreenshot() } finally { shotBusy.set(false) } }
            }
            ui.postDelayed(this, 2000)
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
        val pad = dp(12)
        // Not scrollable on purpose: the screenshot box stays fixed in the middle and always visible.
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad, pad, pad) }
        files = FilesScreen(this, object : FilesHost {
            override fun roomId(): String = room
            override fun sendCommand(text: String, label: String, onDone: (String?) -> Unit) {
                send(text, false, label = label, onFail = { why -> onDone(why) }) { onDone(null) }
            }
            override fun fetchFs(req: String): String {
                val rows = JSONArray(rpc("fetch_fs", JSONObject().put("p_room", room).put("p_req", req), 30000))
                return if (rows.length() == 0) "" else rows.getJSONObject(0).getString("body")
            }
        })

        fun label(t: String, size: Float = 14f) = TextView(this).apply { text = t; textSize = size }
        fun smallButton(t: String, onClick: () -> Unit) = Button(this).apply {
            text = t; isAllCaps = false; setOnClickListener { onClick() }
        }
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT

        // ---- header: title, pairing status, and a button that shows/hides the pairing form ----
        val header = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        header.addView(label("PC Remote", 20f), LinearLayout.LayoutParams(0, wrap, 1f))
        pairStatus = label("", 12f)
        header.addView(pairStatus)
        header.addView(smallButton("Landscape") { enterLandscape() })
        header.addView(smallButton("Pair") {
            pairBox.visibility = if (pairBox.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        })
        root.addView(header)
        root.addView(label("Version ${versionName()}", 11f).apply { setTextColor(Color.GRAY) })

        pairBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        val pairInput = EditText(this).apply {
            hint = "Paste the pairing string from the PC app"
            minLines = 2
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        pairBox.addView(pairInput)
        pairBox.addView(smallButton("Save pairing") {
            val before = room
            if (applyPairing(pairInput.text.toString())) {
                prefs.edit().putString("pairing", pairInput.text.toString().trim()).apply()
                pairInput.setText("")
                if (room != before) { resetShot(); resetClip(); files.onRoomChanged() }   // a different PC: its screenshots/text are not this PC's
                updatePairStatus()
                pairBox.visibility = View.GONE
            } else toast("That is not a valid pairing string.")
        })
        root.addView(pairBox)

        // ---- the screenshot box: fixed, takes all spare height, always visible ----
        shotView = ScreenshotView(this).apply {
            minimumHeight = dp(160)
            onPointerChanged = { fx, fy -> updatePointerInfo(fx, fy) }
            onEmptyTap = { toast("Take a screenshot first (Screenshot button).") }
        }
        shotParams = LinearLayout.LayoutParams(match, 0, 1f).apply { topMargin = dp(6) }
        root.addView(shotView, shotParams)
        shotIndex = root.indexOfChild(shotView)
        shotInfo = label("No screenshot yet", 12f)
        dotPortrait = StatusDot(this, dp(10))
        val shotInfoRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setOnClickListener { toast("Screenshot status: $shotStateDetail") }   // tap the dot or the line for the details
        }
        shotInfoRow.addView(dotPortrait, LinearLayout.LayoutParams(dp(10), dp(10)).apply { setMargins(0, 0, dp(6), 0) })
        shotInfoRow.addView(shotInfo, LinearLayout.LayoutParams(0, wrap, 1f))
        root.addView(shotInfoRow)

        // ---- pointer readout + the two main buttons ----
        pointerInfo = label("Tap the screenshot to place a pointer", 12f)
        root.addView(pointerInfo)
        val main = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        main.addView(smallButton("Screenshot") { requestScreenshot() }, LinearLayout.LayoutParams(0, wrap, 1f))
        moveBtn = smallButton("Move PC mouse here") { moveMouse() }.apply { isEnabled = false }
        main.addView(moveBtn, LinearLayout.LayoutParams(0, wrap, 1.4f))
        main.addView(smallButton("Click") { clickMouse("left") }, LinearLayout.LayoutParams(0, wrap, 0.8f))
        root.addView(main)

        // ---- quick presets ----
        val quick = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        for ((name, command) in listOf("vol 50" to "volume:50", "mute" to "volume:mute",
                "display" to "display:info", "right-click" to "click:right", "Enter" to "enter")) {
            quick.addView(smallButton(name) { send(command, false) }, LinearLayout.LayoutParams(0, wrap, 1f))
        }
        root.addView(quick)

        // ---- text row, one slim line: [^A][^C][x2] [tiny preview of the copied text] [edit][Copy][Paste] ----
        fun tiny(t: String, description: String, widthDp: Int, onClick: () -> Unit) = Button(this).apply {
            text = t; textSize = 11f; isAllCaps = false; contentDescription = description
            minWidth = 0; minHeight = 0; minimumWidth = 0; minimumHeight = 0
            setPadding(0, 0, 0, 0)
            setOnClickListener { onClick() }
        }.let { b -> b to LinearLayout.LayoutParams(dp(widthDp), dp(36)) }
        val clipRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        for ((b, lp) in listOf(
            tiny("^A", "Select all on the PC (Ctrl+A)", 34) { pcAction("select:all", "Select all sent") },
            tiny("^C", "Copy on the PC (Ctrl+C); the copied text appears here", 34) { pcAction("copy", "Copy sent") },
            tiny("×2", "Double-click", 34) { pcAction("click:double", "Double-click sent") },
        )) clipRow.addView(b, lp)
        clipPreview = TextView(this).apply {
            textSize = CLIP_PREVIEW_SP                       // deliberately tiny so it barely takes any room
            maxLines = 2
            ellipsize = TextUtils.TruncateAt.END
            hint = "Copied or typed text shows here"
            setHintTextColor(Color.GRAY)
            setTextColor(Color.DKGRAY)
            background = GradientDrawable().apply { setColor(Color.rgb(238, 238, 238)); cornerRadius = dp(6).toFloat() }
            setPadding(dp(6), dp(2), dp(6), dp(2))
            setOnClickListener { openEditor() }              // tapping the text also opens the editor
        }
        clipRow.addView(clipPreview, LinearLayout.LayoutParams(0, dp(36), 1f).apply { setMargins(dp(4), 0, dp(4), 0) })
        for ((b, lp) in listOf(
            tiny("✎", "Edit the text full screen", 34) { openEditor() },
            tiny("Copy", "Copy this text to the phone clipboard", 42) { copyToPhone() },
            tiny("Paste", "Paste this text on the PC", 46) { pasteOnPc(clipText) },
        )) clipRow.addView(b, lp)
        root.addView(clipRow, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(2) })

        // ---- message box ----
        val sendRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        input = EditText(this).apply {
            hint = "Type any text"
            maxLines = 3
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        sendRow.addView(input, LinearLayout.LayoutParams(0, wrap, 1f))
        sendRow.addView(smallButton("Send") { send(input.text.toString(), true) })
        root.addView(sendRow)

        // ---- small fixed-height log ----
        logView = label("")
        root.addView(ScrollView(this).apply { addView(logView) }, LinearLayout.LayoutParams(match, dp(80)))
        portraitRoot = root

        // ---- landscape mode: just the screenshot (inserted at index 0 when entered) + a slim icon column ----
        landscapeRoot = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.BLACK)
            visibility = View.GONE
        }
        val column = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER }
        fun iconButton(glyph: String, description: String, textSz: Float = 18f, onClick: () -> Unit) = Button(this).apply {
            text = glyph
            textSize = textSz
            contentDescription = description
            isAllCaps = false
            minWidth = 0; minHeight = 0; minimumWidth = 0; minimumHeight = 0
            setPadding(0, 0, 0, 0)
            setOnClickListener { onClick() }
        }
        fun iconSize() = LinearLayout.LayoutParams(dp(44), dp(44)).apply { setMargins(dp(3), dp(3), dp(3), dp(3)) }
        column.addView(iconButton("✕", "Leave landscape mode") { exitLandscape() }, iconSize())
        column.addView(iconButton("📷", "Take screenshot") { requestScreenshot() }, iconSize())
        moveBtnL = iconButton("➤", "Move PC mouse to the pointer") { moveMouse() }.apply { isEnabled = false }
        column.addView(moveBtnL, iconSize())
        column.addView(iconButton("👆", "Click") { clickMouse("left") }, iconSize())
        column.addView(iconButton("R", "Right-click") { clickMouse("right") }, iconSize())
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
        landscapeRoot.addView(column, LinearLayout.LayoutParams(wrap, match))

        // second column: the text tools (same six-button height as the first, so nothing gets taller)
        val column2 = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER }
        fun smallSize() = LinearLayout.LayoutParams(dp(38), dp(38)).apply { setMargins(dp(3), dp(2), dp(3), dp(2)) }   // 7 buttons must fit a short landscape screen
        column2.addView(iconButton("⏎", "Enter key", 16f) { pcAction("enter", "Enter sent") }, smallSize())
        column2.addView(iconButton("×2", "Double-click", 14f) { pcAction("click:double", "Double-click sent") }, smallSize())
        column2.addView(iconButton("^A", "Select all on the PC (Ctrl+A)", 14f) { pcAction("select:all", "Select all sent") }, smallSize())
        column2.addView(iconButton("^C", "Copy on the PC (Ctrl+C)", 14f) { pcAction("copy", "Copy sent") }, smallSize())
        column2.addView(iconButton("✎", "Edit the text full screen", 16f) { openEditor() }, smallSize())
        column2.addView(iconButton("Copy", "Copy this text to the phone clipboard", 11f) { copyToPhone() }, smallSize())
        column2.addView(iconButton("Paste", "Paste this text on the PC", 11f) { pasteOnPc(clipText) }, smallSize())
        landscapeRoot.addView(column2, LinearLayout.LayoutParams(wrap, match))

        val container = FrameLayout(this)
        // ---- tab bar: Remote (everything above) | Files (browse the PC's folders). Landscape mode hides the whole appRoot. ----
        tabRemote = smallButton("Remote") { selectTab(0) }
        tabFiles = smallButton("Files") { selectTab(1) }
        val tabs = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        tabs.addView(tabRemote, LinearLayout.LayoutParams(0, wrap, 1f))
        tabs.addView(tabFiles, LinearLayout.LayoutParams(0, wrap, 1f))
        val body = FrameLayout(this)
        body.addView(portraitRoot, FrameLayout.LayoutParams(match, match))
        body.addView(files, FrameLayout.LayoutParams(match, match))
        appRoot = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        appRoot.addView(tabs, LinearLayout.LayoutParams(match, wrap))
        appRoot.addView(body, LinearLayout.LayoutParams(match, 0, 1f))
        container.addView(appRoot, FrameLayout.LayoutParams(match, match))
        container.addView(landscapeRoot, FrameLayout.LayoutParams(match, match))

        // ---- full-screen text editor: hidden until you tap edit; covers everything so the whole text is visible ----
        editorOverlay = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(8), dp(8), dp(8), dp(8))
            isClickable = true                               // swallow touches so nothing underneath reacts
            visibility = View.GONE
        }
        val editorBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        editorBar.addView(smallButton("Done") { closeEditor() })
        editorBar.addView(smallButton("Clear") { editorInput.setText("") })
        editorCount = label("", 12f).apply { gravity = Gravity.CENTER }
        editorBar.addView(editorCount, LinearLayout.LayoutParams(0, wrap, 1f))
        editorBar.addView(smallButton("Paste on PC") { if (pasteOnPc(editorInput.text.toString())) closeEditor() })
        editorOverlay.addView(editorBar, LinearLayout.LayoutParams(match, wrap))
        val templateBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        templateBar.addView(smallButton("Templates") { templateUi.openList() })
        templateBar.addView(smallButton("Save as template") { templateUi.saveCurrent() })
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
        editorOverlay.addView(editorInput, LinearLayout.LayoutParams(match, 0, 1f))
        container.addView(editorOverlay, FrameLayout.LayoutParams(match, match))
        setContentView(container)

        prefs.getString("pairing", "")?.let { applyPairing(it) }
        updatePairStatus()
        if (room.isEmpty()) pairBox.visibility = View.VISIBLE   // first run: show the pairing form
        loadCachedShot()
        refreshClipViews()
        render()
        files.restore()
        selectTab(0)
    }

    /** 0 = Remote, 1 = Files. */
    private fun selectTab(i: Int) {
        currentTab = i
        currentFocus?.let {
            (getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(it.windowToken, 0)
        }
        portraitRoot.visibility = if (i == 0) View.VISIBLE else View.GONE
        files.visibility = if (i == 1) View.VISIBLE else View.GONE
        files.onShown(i == 1)
        tabRemote.alpha = if (i == 0) 1f else 0.5f
        tabFiles.alpha = if (i == 1) 1f else 0.5f
    }

    override fun onResume() {
        super.onResume()
        checkIdle()                                      // away for 5+ minutes? the dot goes grey first...
        lastUseMs = SystemClock.elapsedRealtime()        // ...then opening the app counts as use
        ui.post(poller); ui.post(clipPoller); ui.postDelayed(idleCheck, 15000)
        files.onResume()
    }
    override fun onPause() {
        super.onPause()
        ui.removeCallbacks(poller); ui.removeCallbacks(clipPoller); ui.removeCallbacks(idleCheck)
        files.onPause()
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

    private fun applyPairing(raw: String): Boolean {
        val p = raw.trim().split("|")
        if (p.size != 3 || !p[0].startsWith("https://") || p[1].isBlank() || p[2].length < 12) return false
        baseUrl = p[0].trimEnd('/'); apiKey = p[1]; room = p[2]
        return true
    }

    private fun updatePairStatus() {
        pairStatus.text = if (room.isEmpty()) "Not paired" else "Paired (…${room.takeLast(4)})  "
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
            shotInfo.text = "Screenshot requested, waiting for the PC…"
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
        if (state == SHOT_FAILED) shotInfo.text = "Screenshot failed - tap here for details"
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
                runOnUiThread { shotInfo.text = "Server needs supabase/upgrade_screenshots.sql (see README)" }
            }
        }
    }

    private fun showShot(bmp: Bitmap, w: Int, h: Int, ms: Long) {
        screenW = w; screenH = h
        shotView.setShot(bmp)
        shotInfo.text = "Screenshot ${w}x$h, received " + SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(ms))
        if (shotView.pointerX >= 0f) updatePointerInfo(shotView.pointerX, shotView.pointerY)   // refresh the px readout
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
        shotView.joystickEnabled = true                  // touches now drive the floating joystick
        shotView.compactPointer = dotPref
        appRoot.visibility = View.GONE
        landscapeRoot.visibility = View.VISIBLE
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        hideSystemBars()
    }

    private fun exitLandscape() {
        if (!landscapeMode) return
        landscapeMode = false
        shotView.joystickEnabled = false                 // portrait goes back to tap-to-place
        shotView.compactPointer = false
        shotHolder.removeView(shotView)
        portraitRoot.addView(shotView, shotIndex, shotParams)
        if (shotView.pointerX >= 0f) updatePointerInfo(shotView.pointerX, shotView.pointerY)   // pointer may have moved
        landscapeRoot.visibility = View.GONE
        appRoot.visibility = View.VISIBLE
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        showSystemBars()
    }

    private fun toggleDot() {
        dotPref = !dotPref
        shotView.compactPointer = dotPref
        dotBtnL.text = if (dotPref) "●" else "○"
        toastShort(if (dotPref) "Small dot pointer" else "Normal pointer")
    }

    @Suppress("DEPRECATION")
    private fun showSystemBars() {
        window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_VISIBLE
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
        else if (currentTab == 1) { if (!files.handleBack()) selectTab(0) }     // Files: close the newest column, then go back to Remote
        else super.onBackPressed()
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

    private fun send(text: String, clearOnSuccess: Boolean, label: String? = null, onFail: ((String) -> Unit)? = null, onSuccess: (() -> Unit)? = null) {
        if (text.isBlank()) { toast("Type something first."); onFail?.invoke("nothing to send"); return }
        if (text.length > MAX_BODY) { toast("That is too long (max $MAX_BODY characters)."); onFail?.invoke("too long"); return }
        if (room.isEmpty()) { toast("Pair with the PC first."); onFail?.invoke("not paired"); return }
        val r = room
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

    private fun toast(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
    private fun toastShort(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()

    private companion object {
        const val TAG = "PCRemote"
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

        fun clearPointer() { pointerX = -1f; pointerY = -1f; invalidate() }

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
            if (b != null && pointerX >= 0f && pointerY >= 0f) {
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
        }
    }
}
