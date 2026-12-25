package com.example.pcremote

import android.app.Activity
import android.graphics.BitmapFactory
import android.graphics.Typeface
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.util.Base64
import android.util.Log
import android.view.Gravity
import android.view.View
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

/** What the AI tab needs from the rest of the app. */
interface AiHost {
    fun roomId(): String
    /** Send a text command to the PC (it is the same road every other command takes). onDone(null) = sent. UI thread. */
    fun sendCommand(text: String, label: String, onDone: (String?) -> Unit)
    /** The PC's latest answer stored under this request name, or "" when there is none. Background thread only. */
    fun fetchFs(req: String): String
    /** The AI is waiting for an OK (true) or not (false): the tab bar shows a dot. UI thread. */
    fun onPending(pending: Boolean)
}

/**
 * The AI tab: a chat with the assistant that runs on the PC.
 *  - What you type is sent as the ordinary text command "ai:ask:<your text>"; Allow / Deny / Stop are "ai:ok", "ai:no", "ai:stop".
 *  - The PC runs the AI and keeps the whole chat up to date on the server ("aichat"); this screen only reads and shows it.
 *    The newest screenshot the AI looked at ("aishot") is shown under the chat. Nothing secret ever travels here: the model key stays on the PC.
 */
class AiScreen(private val activity: Activity, private val host: AiHost) : LinearLayout(activity) {
    private val ui = Handler(Looper.getMainLooper())
    private val busyFetch = AtomicBoolean(false)
    private var visibleNow = false
    private var resumed = false
    private var lastVer = Long.MIN_VALUE
    private var lastShot = -1
    private var busy = false
    private var off = false                               // the PC says the AI assistant is switched off (PC: Settings > AI assistant)
    private var pending = false
    private var gotAny = false
    private var sentAtMs = 0L

    private val list = LinearLayout(activity).apply { orientation = VERTICAL; setPadding(0, 0, 0, Ui.dp(activity, 8)) }
    private val scroll = ScrollView(activity).apply { isVerticalScrollBarEnabled = false }
    private val state = TextView(activity).apply { textSize = 12f; setTextColor(Ui.muted) }
    private val shotView = ImageView(activity).apply { adjustViewBounds = true; scaleType = ImageView.ScaleType.FIT_CENTER; visibility = View.GONE }
    private val shotCap = TextView(activity).apply { textSize = 11f; setTextColor(Ui.muted); text = "The last screenshot the AI looked at"; visibility = View.GONE }
    private val approveCard = Ui.card(activity, radiusDp = 14, padDp = 12).apply { visibility = View.GONE }
    private val approveText = TextView(activity).apply { textSize = 14f; setTextColor(Ui.text) }
    private val input = EditText(activity).apply {
        hint = "Tell the AI what to do on your PC"
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        maxLines = 4
        textSize = 15f
    }
    private val sendBtn = UiButton(activity, UiKind.PRIMARY)
    private val stopBtn = UiButton(activity, UiKind.OUTLINE, compact = true)
    private val newBtn = UiButton(activity, UiKind.TEXT, compact = true)

    private val tick = object : Runnable {
        override fun run() {
            if (!resumed) return
            if (host.roomId().isNotEmpty() && busyFetch.compareAndSet(false, true)) {
                thread { try { fetchChat() } finally { busyFetch.set(false) } }
            }
            // fast while something is going on or the tab is open; slow in the background (still notices "waiting for your OK")
            val wait = if (visibleNow) (if (busy || pending || System.currentTimeMillis() - sentAtMs < 15000) 900L else 2500L) else (if (busy || pending) 3000L else 8000L)
            ui.postDelayed(this, wait)
        }
    }

    init {
        orientation = VERTICAL
        val pad = Ui.dp(activity, 16)
        setPadding(pad, Ui.dp(activity, 4), pad, Ui.dp(activity, 8))
        val head = LinearLayout(activity).apply { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val titles = LinearLayout(activity).apply { orientation = VERTICAL }
        titles.addView(TextView(activity).apply { text = "AI assistant"; textSize = 20f; setTextColor(Ui.text); typeface = Typeface.create("sans-serif-medium", Typeface.BOLD) })
        titles.addView(state)
        head.addView(titles, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        stopBtn.text = "Stop"; stopBtn.setOnClickListener { act("ai:stop", "Stop the AI") }
        newBtn.text = "New chat"; newBtn.setOnClickListener { act("ai:new", "New AI chat") }
        head.addView(newBtn)
        head.addView(stopBtn)
        addView(head, LayoutParams(LayoutParams.MATCH_PARENT, Ui.dp(activity, 52)))

        list.addView(emptyHint())
        list.addView(shotCap, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(activity, 8) })
        list.addView(shotView, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(activity, 4) })
        scroll.addView(list)
        addView(scroll, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))

        approveCard.addView(TextView(activity).apply { text = "The AI wants to run this on your PC:"; textSize = 12f; setTextColor(Ui.muted) })
        approveCard.addView(approveText.apply { typeface = Typeface.MONOSPACE; setPadding(0, Ui.dp(activity, 4), 0, Ui.dp(activity, 8)) })
        val row = LinearLayout(activity).apply { orientation = HORIZONTAL }
        row.addView(UiButton(activity, UiKind.OUTLINE).apply { text = "Deny"; setOnClickListener { act("ai:no", "Deny the AI command") } },
            LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = Ui.dp(activity, 8) })
        row.addView(UiButton(activity, UiKind.PRIMARY).apply { text = "Allow"; setOnClickListener { act("ai:ok", "Allow the AI command") } },
            LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        approveCard.addView(row)
        addView(approveCard, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(activity, 6) })

        Ui.styleField(input)
        val bar = LinearLayout(activity).apply { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        bar.addView(input, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        sendBtn.text = "Send"; sendBtn.setOnClickListener { sendText() }
        bar.addView(sendBtn, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { leftMargin = Ui.dp(activity, 8) })
        addView(bar, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(activity, 6) })
        showState()
    }

    private fun emptyHint() = TextView(activity).apply {
        tag = "hint"
        text = "Ask for something in plain words, for example:\n\n• Take a screenshot and tell me what is open\n• Turn the volume down to 20\n• Open the Downloads folder and tell me the newest file\n\n" +
            "The AI works on your PC one command at a time and shows every step. Risky steps wait for your Allow."
        textSize = 14f; setTextColor(Ui.muted); setPadding(0, Ui.dp(activity, 12), 0, 0)
    }

    fun onResume() { resumed = true; ui.removeCallbacks(tick); ui.post(tick) }
    fun onPause() { resumed = false; ui.removeCallbacks(tick) }
    fun onShown(visible: Boolean) { visibleNow = visible; if (resumed) { ui.removeCallbacks(tick); ui.post(tick) } }
    fun onRoomChanged() { lastVer = Long.MIN_VALUE; lastShot = -1; gotAny = false; busy = false; pending = false; list.removeAllViews(); list.addView(emptyHint()); list.addView(shotCap); list.addView(shotView); showState(); host.onPending(false) }

    private fun toast(t: String) = android.widget.Toast.makeText(activity, t, android.widget.Toast.LENGTH_SHORT).show()

    private fun act(cmd: String, label: String) {
        host.sendCommand(cmd, label) { why ->
            if (why != null) toast(why) else { sentAtMs = System.currentTimeMillis(); ui.removeCallbacks(tick); ui.post(tick) }
        }
    }

    private fun sendText() {
        val t = input.text.toString().trim()
        if (t.isEmpty()) { toast("Type what the AI should do first."); return }
        host.sendCommand("ai:ask:$t", "AI: " + t.take(60)) { why ->
            if (why != null) toast(why) else {
                input.setText("")
                sentAtMs = System.currentTimeMillis()
                state.text = "Sent. Waiting for the PC..."
                ui.removeCallbacks(tick); ui.post(tick)
            }
        }
    }

    private fun showState() {
        stopBtn.isEnabled = busy
        sendBtn.isEnabled = true
        state.text = when {
            off -> "The AI is switched off on the PC (PC app: Settings > Turn the AI assistant on)"
            pending -> "Waiting for your Allow"
            busy -> "Working..."
            gotAny -> "Ready"
            else -> "Ready. The PC shows the chat here once you start."
        }
        state.setTextColor(if (pending || off) Ui.warn else Ui.muted)
    }

    private fun fetchChat() {
        try {
            val body = host.fetchFs("aichat")
            if (body.isEmpty()) return
            val o = JSONObject(body)
            val ver = o.optLong("v", -1)
            var png: ByteArray? = null
            val shot = o.optInt("shot", 0)
            if (shot != lastShot && shot > 0) {
                val b = host.fetchFs("aishot")
                if (b.isNotEmpty()) png = Base64.decode(b, Base64.DEFAULT)
            }
            if (ver == lastVer && png == null) return
            val bmp = png?.let { p ->
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(p, 0, p.size, bounds)
                val sample = Integer.highestOneBit(maxOf(1, maxOf(bounds.outWidth, bounds.outHeight) / 1400))
                BitmapFactory.decodeByteArray(p, 0, p.size, BitmapFactory.Options().apply { inSampleSize = sample })
            }
            activity.runOnUiThread {
                if (ver != lastVer) { lastVer = ver; render(o) }
                if (bmp != null) { shotView.setImageBitmap(bmp); shotView.visibility = View.VISIBLE; shotCap.visibility = View.VISIBLE; lastShot = shot }
            }
        } catch (e: Exception) {
            Log.w("PCRemote", "ai chat fetch failed: ${e.message}")
        }
    }

    private fun bubble(role: String, text: String): View {
        val c = activity
        val tv = TextView(c).apply { this.text = text; textSize = 14f; setTextColor(Ui.text) }
        val lp = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(c, 6) }
        return when (role) {
            "u" -> { tv.setTextColor(android.graphics.Color.WHITE); tv.setPadding(Ui.dp(c, 12), Ui.dp(c, 8), Ui.dp(c, 12), Ui.dp(c, 8))
                tv.background = Ui.shape(Ui.primary, Ui.dpf(c, 16)); lp.gravity = Gravity.END; lp.leftMargin = Ui.dp(c, 48); tv.layoutParams = lp; tv }
            "a" -> { tv.setPadding(Ui.dp(c, 12), Ui.dp(c, 8), Ui.dp(c, 12), Ui.dp(c, 8))
                tv.background = Ui.shape(Ui.surface, Ui.dpf(c, 16), Ui.line, Ui.dp(c, 1)); lp.gravity = Gravity.START; lp.rightMargin = Ui.dp(c, 48); tv.layoutParams = lp; tv }
            "c" -> { tv.text = "▶ $text"; tv.textSize = 12.5f; tv.typeface = Typeface.MONOSPACE; tv.setTextColor(Ui.muted); lp.topMargin = Ui.dp(c, 4); lp.leftMargin = Ui.dp(c, 8); tv.layoutParams = lp; tv }
            "o" -> { tv.text = "✔ $text"; tv.textSize = 12f; tv.setTextColor(Ui.ok); lp.leftMargin = Ui.dp(c, 20); tv.layoutParams = lp; tv }
            "t" -> { tv.text = "💭 $text"; tv.textSize = 12.5f; tv.setTypeface(null, Typeface.ITALIC); tv.setTextColor(Ui.muted); lp.leftMargin = Ui.dp(c, 12); tv.layoutParams = lp; tv }
            "x" -> { tv.text = "✖ $text"; tv.textSize = 12f; tv.setTextColor(Ui.danger); lp.leftMargin = Ui.dp(c, 20); tv.layoutParams = lp; tv }
            else -> { tv.textSize = 12.5f; tv.setTextColor(Ui.warn); tv.layoutParams = lp; tv }
        }
    }

    private fun render(o: JSONObject) {
        val atBottom = scroll.getChildAt(0)?.let { scroll.scrollY + scroll.height >= it.height - Ui.dp(activity, 60) } ?: true
        // keep the screenshot views, rebuild the messages above them
        list.removeAllViews()
        val m = o.optJSONArray("m")
        if (m == null || m.length() == 0) list.addView(emptyHint())
        else for (i in 0 until m.length()) {
            val r = m.getJSONObject(i)
            list.addView(bubble(r.optString("r"), r.optString("t")))
        }
        list.addView(shotCap, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(activity, 8) })
        list.addView(shotView, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(activity, 4) })
        gotAny = true
        busy = o.optBoolean("busy")
        off = o.optBoolean("off")
        val pend = o.optJSONObject("pend")
        val nowPending = pend != null
        if (pend != null) { approveText.text = pend.optString("cmd"); approveCard.visibility = View.VISIBLE } else approveCard.visibility = View.GONE
        if (nowPending != pending) { pending = nowPending; host.onPending(pending) }
        showState()
        if (atBottom || nowPending) scroll.post { scroll.fullScroll(View.FOCUS_DOWN) }
    }
}
