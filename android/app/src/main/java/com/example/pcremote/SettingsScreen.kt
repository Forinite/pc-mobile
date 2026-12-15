package com.example.pcremote

import android.app.Activity
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.animation.DecelerateInterpolator
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** What the Settings page needs from the rest of the app. */
interface SettingsHost {
    fun pairingView(): View
    fun isPaired(): Boolean
    fun pairedLabel(): String
    fun liveEnabled(): Boolean
    fun setLiveEnabled(on: Boolean)
    fun connDetail(): String
    fun livePreset(): String
    fun setLivePreset(p: String)
    fun keepScreenOn(): Boolean
    fun setKeepScreenOn(on: Boolean)
    fun themeChanged()
    fun showActivity()
    fun unpair()
    fun version(): String
}

/** One round colour choice. */
private class Swatch(context: android.content.Context, private val accent: Ui.Accent, private var selected: Boolean) : View(context) {
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    init { isClickable = true; contentDescription = accent.label + " accent" }
    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(Ui.dp(context, 44), Ui.dp(context, 44))
    fun select(on: Boolean) { selected = on; invalidate() }
    override fun onDraw(c: Canvas) {
        val cx = width / 2f; val cy = height / 2f
        val col = (if (Ui.dark) accent.dark else accent.light).toInt()
        if (selected) { p.style = Paint.Style.STROKE; p.strokeWidth = Ui.dpf(context, 2.5f); p.color = col; c.drawCircle(cx, cy, Ui.dpf(context, 19), p) }
        p.style = Paint.Style.FILL; p.color = col
        c.drawCircle(cx, cy, Ui.dpf(context, if (selected) 13 else 16), p)
        if (selected) Icons.draw(c, Icon.CHECK, cx - Ui.dpf(context, 8), cy - Ui.dpf(context, 8), Ui.dpf(context, 16), if (Ui.dark) 0xFF0B0E14.toInt() else android.graphics.Color.WHITE)
    }
}

/**
 * Settings, as a full-screen page that slides in from the right: how the app looks (theme, accent, touch feedback), how it
 * talks to the PC (Live or Classic, picture quality), which PC it is paired with, and the activity log.
 */
class SettingsScreen(private val activity: Activity, private val host: SettingsHost) : FrameLayout(activity) {
    private val content = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private lateinit var connLine: TextView
    private lateinit var pairLine: TextView
    private lateinit var pairCard: LinearLayout
    private var pairShown = false
    var isOpen = false
        private set

    init {
        setBackgroundColor(Ui.bg)
        isClickable = true
        visibility = View.GONE
        build()
    }

    private fun dp(v: Int) = Ui.dp(activity, v)

    private fun build() {
        val match = ViewGroup.LayoutParams.MATCH_PARENT
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        val page = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        val bar = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(8), dp(10), dp(16), dp(6)) }
        bar.addView(IconButton(activity, Icon.BACK, UiKind.TEXT, 20).apply { contentDescription = "Back"; setOnClickListener { close() } }, LinearLayout.LayoutParams(dp(48), dp(48)))
        bar.addView(TextView(activity).apply {
            text = "Settings"; textSize = 22f; setTextColor(Ui.text); typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
        }, LinearLayout.LayoutParams(0, wrap, 1f).apply { leftMargin = dp(6) })
        page.addView(bar, LinearLayout.LayoutParams(match, wrap))
        content.setPadding(dp(16), dp(4), dp(16), dp(32))
        page.addView(ScrollView(activity).apply { isVerticalScrollBarEnabled = false; addView(content) }, LinearLayout.LayoutParams(match, 0, 1f))
        addView(page, LayoutParams(match, match))

        // ---------------- connection ----------------
        group("Connection") { card ->
            card.addView(label("How the phone talks to the PC"))
            card.addView(Segmented(activity, listOf("Live (fast)", "Classic"), if (host.liveEnabled()) 0 else 1) { host.setLiveEnabled(it == 0); refresh() },
                LinearLayout.LayoutParams(wrap, dp(40)).apply { topMargin = dp(8) })
            connLine = TextView(activity).apply { textSize = 13f; setTextColor(Ui.muted); setPadding(0, dp(10), 0, dp(2)); setLineSpacing(0f, 1.1f) }
            card.addView(connLine)
            card.addView(FoldNote(activity, "Live keeps one open connection to the PC: commands arrive at once and the screen picture is a real video-like stream. " +
                "Classic is the original way: commands wait in the database and the PC picks them up about every 2 seconds. " +
                "If the PC is not ready for Live (older PC app, Live switched off, PC offline) the phone quietly uses Classic.", "What is the difference?"))
            card.addView(divider(activity), LinearLayout.LayoutParams(match, 1).apply { topMargin = dp(6); bottomMargin = dp(10) })
            card.addView(label("Live view picture quality"))
            val presets = listOf("low", "med", "high")
            card.addView(Segmented(activity, listOf("Low", "Medium", "High"), presets.indexOf(host.livePreset()).coerceAtLeast(0)) { host.setLivePreset(presets[it]) },
                LinearLayout.LayoutParams(wrap, dp(40)).apply { topMargin = dp(8) })
            card.addView(SwitchRow(activity, "Keep this screen on during Live view", "Stops the phone dimming while you watch").apply {
                isChecked = host.keepScreenOn(); setOnCheckedChangeListener { _, on -> host.setKeepScreenOn(on) }
            }, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(6) })
        }

        // ---------------- this PC ----------------
        group("This PC") { card ->
            pairLine = TextView(activity).apply { textSize = 15f; setTextColor(Ui.text) }
            card.addView(pairLine)
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
            row.addView(UiButton(activity, UiKind.PRIMARY, radiusDp = 14).apply {
                text = "Pair with a PC"; setOnClickListener { togglePairing() }
            }, LinearLayout.LayoutParams(0, dp(46), 1f))
            row.addView(UiButton(activity, UiKind.DANGER, radiusDp = 14).apply {
                text = "Forget this PC"; setOnClickListener { confirmUnpair() }
            }, LinearLayout.LayoutParams(0, dp(46), 1f).apply { leftMargin = dp(8) })
            card.addView(row, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(12) })
            pairCard = Ui.card(activity, 16, 12).apply { visibility = View.GONE; background = Ui.shape(Ui.chip, Ui.dpf(activity, 16)) }
            card.addView(pairCard, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(12) })
        }

        // ---------------- appearance ----------------
        group("Appearance") { card ->
            card.addView(label("Theme"))
            val themes = listOf("system", "light", "dark", "black")
            card.addView(Segmented(activity, listOf("Auto", "Light", "Dark", "Black"), themes.indexOf(Ui.themePref).coerceAtLeast(0)) {
                Ui.save(activity, theme = themes[it]); host.themeChanged()
            }, LinearLayout.LayoutParams(wrap, dp(40)).apply { topMargin = dp(8) })
            card.addView(FoldNote(activity, "Auto follows the phone's light / dark setting. Black is pure black, which saves battery on OLED screens.", "Auto, Light, Dark or Black"))
            card.addView(label("Accent colour").apply { setPadding(0, dp(10), 0, 0) })
            val swatches = ArrayList<Swatch>()
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
            Ui.ACCENTS.forEach { a ->
                val s = Swatch(activity, a, a.key == Ui.accentKey)
                s.setOnClickListener { Ui.haptic(s); swatches.forEach { it.select(false) }; s.select(true); Ui.save(activity, accent = a.key); host.themeChanged() }
                swatches.add(s)
                row.addView(s, LinearLayout.LayoutParams(0, dp(44), 1f))
            }
            card.addView(row, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(6) })
            card.addView(SwitchRow(activity, "Touch feedback", "A tiny tick when you tap a button").apply {
                isChecked = Ui.haptics; setOnCheckedChangeListener { _, on -> Ui.haptics = on; Ui.save(activity, hapticsOn = on) }
            }, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })
        }

        // ---------------- more ----------------
        group("More") { card ->
            card.addView(linkRow(Icon.ACTIVITY, "Activity log", "Everything this phone sent, and a box for raw commands") { host.showActivity() })
            card.addView(divider(activity))
            card.addView(TextView(activity).apply { text = "PC Remote ${host.version()}"; textSize = 12.5f; setTextColor(Ui.muted); setPadding(dp(4), dp(12), 0, 0) })
        }
        refresh()
    }

    private fun label(t: String) = TextView(activity).apply { text = t; textSize = 14f; setTextColor(Ui.text); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL) }

    private fun group(title: String, fill: (LinearLayout) -> Unit) {
        content.addView(sectionTitle(activity, title), LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(20); bottomMargin = dp(8) })
        val card = Ui.card(activity, 20, 16)
        fill(card)
        content.addView(card, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }

    private fun linkRow(icon: Icon, title: String, sub: String, onClick: () -> Unit): View = LinearLayout(activity).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(56)
        background = Ui.ripple(Ui.shape(android.graphics.Color.TRANSPARENT, Ui.dpf(activity, 12)), Ui.dpf(activity, 12))
        setOnClickListener { Ui.haptic(this); onClick() }
        addView(IconView(activity, icon, Ui.muted, 22), LinearLayout.LayoutParams(dp(26), dp(26)).apply { rightMargin = dp(14); leftMargin = dp(4) })
        val t = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        t.addView(TextView(activity).apply { text = title; textSize = 15f; setTextColor(Ui.text) })
        t.addView(TextView(activity).apply { text = sub; textSize = 12.5f; setTextColor(Ui.muted) })
        addView(t, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        addView(IconView(activity, Icon.CHEVRON, Ui.muted, 18), LinearLayout.LayoutParams(dp(20), dp(20)))
    }

    private fun togglePairing() {
        pairShown = !pairShown
        if (pairShown) {
            val v = host.pairingView()
            (v.parent as? ViewGroup)?.removeView(v)
            pairCard.removeAllViews(); pairCard.addView(v)
            Ui.fadeIn(pairCard, Ui.NORMAL, Ui.dpf(activity, 8))
        } else Ui.fadeOut(pairCard)
    }

    private fun confirmUnpair() {
        if (!host.isPaired()) return
        Sheet(activity, "Forget this PC?").also { s ->
            s.add(TextView(activity).apply { text = "This phone stops controlling it. To use it again you pair once more."; textSize = 14f; setTextColor(Ui.muted); setPadding(dp(4), 0, dp(4), dp(10)) })
            s.item(Icon.TRASH, "Forget this PC", danger = true) { host.unpair(); refresh() }
            s.item(Icon.CLOSE, "Cancel") {}
        }.show()
    }

    /** Update the lines that describe the current state (connection, pairing). */
    fun refresh() {
        if (!::connLine.isInitialized) return
        connLine.text = host.connDetail()
        pairLine.text = if (host.isPaired()) "Paired with ${host.pairedLabel()}" else "Not paired yet"
    }

    fun open(showPairing: Boolean = false) {
        if (isOpen) return
        isOpen = true
        refresh()
        visibility = View.VISIBLE
        translationX = width.toFloat().coerceAtLeast(Ui.dpf(activity, 360))
        animate().translationX(0f).setDuration(Ui.SLOW).setInterpolator(DecelerateInterpolator(1.8f)).start()
        if (showPairing && !pairShown) togglePairing()
    }

    fun close() {
        if (!isOpen) return
        isOpen = false
        animate().translationX(width.toFloat()).setDuration(Ui.NORMAL).withEndAction { visibility = View.GONE }.start()
    }

    fun pairingDone() { if (pairShown) togglePairing() ; refresh() }
}
