package com.example.pcremote

import android.content.Context
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Outline
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewOutlineProvider
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout

/**
 * The look of the whole app in one place: colours (light and dark), spacing helpers, and the few widgets everything
 * is built from (buttons, cards, text fields). Call [init] once in onCreate; the activity is re-created when the phone
 * switches between light and dark, so the colours are always the right ones.
 */
object Ui {
    var dark = false
        private set

    fun init(context: Context) {
        dark = (context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
    }

    private fun pick(light: Long, night: Long): Int = (if (dark) night else light).toInt()

    val bg: Int get() = pick(0xFFF4F5F7, 0xFF0E1116)          // page background
    val surface: Int get() = pick(0xFFFFFFFF, 0xFF171B22)     // cards
    val chip: Int get() = pick(0xFFEEF0F4, 0xFF222833)        // text fields, column headers, quiet fills
    val text: Int get() = pick(0xFF111827, 0xFFE5E7EB)
    val muted: Int get() = pick(0xFF6B7280, 0xFF9CA3AF)
    val line: Int get() = pick(0xFFE2E5EA, 0xFF2A313C)
    val primary: Int get() = pick(0xFF2563EB, 0xFF3B82F6)
    val soft: Int get() = pick(0xFFDBEAFE, 0xFF1E2D4D)        // tonal buttons, selected rows
    val onSoft: Int get() = pick(0xFF1E40AF, 0xFFBFDBFE)
    val ok: Int get() = pick(0xFF16A34A, 0xFF22C55E)
    val warn: Int get() = pick(0xFFD97706, 0xFFF59E0B)
    val danger: Int get() = pick(0xFFDC2626, 0xFFF87171)
    val scrim: Int get() = Color.argb(150, 0, 0, 0)           // text chips drawn over the screenshot

    fun dp(c: Context, v: Int): Int = (v * c.resources.displayMetrics.density).toInt()
    fun dpf(c: Context, v: Int): Float = v * c.resources.displayMetrics.density

    fun shape(fill: Int, radiusPx: Float, strokeColor: Int = 0, strokePx: Int = 0): GradientDrawable =
        GradientDrawable().apply {
            setColor(fill)
            cornerRadius = radiusPx
            if (strokePx > 0) setStroke(strokePx, strokeColor)
        }

    /** [content] with a touch ripple that stays inside the same rounded corners. */
    fun ripple(content: Drawable, radiusPx: Float): Drawable {
        val mask = GradientDrawable().apply { setColor(Color.WHITE); cornerRadius = radiusPx }
        val ripple = if (dark) Color.argb(60, 255, 255, 255) else Color.argb(40, 0, 0, 0)
        return RippleDrawable(ColorStateList.valueOf(ripple), content, mask)
    }

    /** Round the corners of a whole view (and everything inside it, e.g. the screenshot). */
    fun clipRounded(v: View, radiusPx: Float) {
        v.outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(view: View, outline: Outline) { outline.setRoundRect(0, 0, view.width, view.height, radiusPx) }
        }
        v.clipToOutline = true
    }

    /** A white (or dark) rounded panel with a hairline border. */
    fun card(c: Context, radiusDp: Int = 16, padDp: Int = 12): LinearLayout = LinearLayout(c).apply {
        orientation = LinearLayout.VERTICAL
        background = shape(surface, dpf(c, radiusDp), line, dp(c, 1))
        setPadding(dp(c, padDp), dp(c, padDp), dp(c, padDp), dp(c, padDp))
    }

    /** Rounded grey text field. */
    fun styleField(e: EditText) {
        val c = e.context
        e.background = shape(chip, dpf(c, 14))
        e.minHeight = dp(c, 48)
        e.setTextColor(text)
        e.setHintTextColor(muted)
        e.setPadding(dp(c, 12), dp(c, 10), dp(c, 12), dp(c, 10))
    }
}

enum class UiKind { PRIMARY, TONAL, OUTLINE, CHIP, TEXT }

/** One button style for the whole app: solid blue, tonal, outlined, or plain text. Greyed out when disabled. */
class UiButton(
    context: Context,
    private val kind: UiKind = UiKind.TONAL,
    private val compact: Boolean = false,
    private val radiusDp: Int = if (compact) 12 else 14,
) : Button(context) {
    init {
        isAllCaps = false
        textSize = if (compact) 12.5f else 14f
        typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        minWidth = 0; minimumWidth = 0; minHeight = 0; minimumHeight = 0
        stateListAnimator = null
        elevation = 0f
        gravity = Gravity.CENTER
        maxLines = 1
        val h = Ui.dp(context, if (compact) 6 else 9)
        val w = Ui.dp(context, if (compact) 10 else 14)
        setPadding(w, h, w, h)
        val r = Ui.dpf(context, radiusDp)
        val (fill, fg, stroke) = when (kind) {
            UiKind.PRIMARY -> Triple(Ui.primary, Color.WHITE, 0)
            UiKind.TONAL -> Triple(Ui.soft, Ui.onSoft, 0)
            UiKind.OUTLINE -> Triple(Color.TRANSPARENT, Ui.text, Ui.line)
            UiKind.CHIP -> Triple(Ui.surface, Ui.text, Ui.line)
            UiKind.TEXT -> Triple(Color.TRANSPARENT, Ui.primary, 0)
        }
        background = Ui.ripple(Ui.shape(fill, r, stroke, if (stroke != 0) Ui.dp(context, 1) else 0), r)
        setTextColor(fg)
    }

    override fun setEnabled(enabled: Boolean) {
        super.setEnabled(enabled)
        alpha = if (enabled) 1f else 0.38f
    }
}

/** One bottom-bar tab: icon in a 56x32 pill (filled when selected) with the name underneath. */
class NavItem(context: Context, private val icon: String, name: String) : LinearLayout(context) {
    private val pill = android.widget.TextView(context)
    private val label = android.widget.TextView(context)

    init {
        orientation = VERTICAL
        gravity = Gravity.CENTER_HORIZONTAL
        pill.text = icon; pill.textSize = 18f; pill.gravity = Gravity.CENTER
        addView(pill, LayoutParams(Ui.dp(context, 56), Ui.dp(context, 32)))
        label.text = name; label.textSize = 11.5f; label.gravity = Gravity.CENTER
        addView(label, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(context, 4) })
        setActive(false)
    }

    private var badge = false
    private var activeNow = false

    /** A small dot next to the icon: something on this tab waits for you. */
    fun setBadge(on: Boolean) { badge = on; pill.text = if (on) "$icon\u25CF" else icon }

    fun setActive(active: Boolean) {
        activeNow = active
        pill.background = if (active) Ui.shape(Ui.soft, Ui.dpf(context, 16)) else null
        label.setTextColor(if (active) Ui.text else Ui.muted)
        label.typeface = Typeface.create("sans-serif-medium", if (active) Typeface.BOLD else Typeface.NORMAL)
    }
}
