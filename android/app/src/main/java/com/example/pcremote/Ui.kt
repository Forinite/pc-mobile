package com.example.pcremote

import android.animation.ValueAnimator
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
import android.view.HapticFeedbackConstants
import android.view.View
import android.view.ViewOutlineProvider
import android.view.animation.DecelerateInterpolator
import android.view.animation.OvershootInterpolator
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout

/**
 * The look of the whole app in one place (design v2, "calm control").
 *
 *  - **Theme**: System / Light / Dark / Black (pure black for OLED), chosen in Settings and remembered. Everything reads its
 *    colours from here, so a change is one `recreate()` away.
 *  - **Accent**: six colours (Blue, Violet, Teal, Green, Orange, Rose).
 *  - Surfaces are layered by tone, not by borders: page < card < raised (sheets, selected rows).
 *  - Shapes: 20 dp cards, 14 dp controls, full pills for chips and status.
 *  - Motion is short (120-260 ms), decelerating, and always means something: a press shrinks a button a little, sheets
 *    slide up from where they came from, switches slide, tabs fade.
 *
 * Call [init] before the first view is made (MainActivity does it before `setContentView`). The activity theme comes from
 * [themeName] so the system dialogs and the status bar match too.
 */
object Ui {
    enum class Base(val key: String, val label: String) {
        LIGHT("light", "Light"), DARK("dark", "Dark"), BLACK("black", "Black");
    }

    class Accent(val key: String, val label: String, val light: Long, val dark: Long)

    val ACCENTS = listOf(
        Accent("blue", "Blue", 0xFF2563EB, 0xFF5B9BFF),
        Accent("violet", "Violet", 0xFF7C3AED, 0xFFB197FC),
        Accent("teal", "Teal", 0xFF0D9488, 0xFF3DDBC8),
        Accent("green", "Green", 0xFF16A34A, 0xFF5BE08A),
        Accent("orange", "Orange", 0xFFEA580C, 0xFFFF9A5C),
        Accent("rose", "Rose", 0xFFE11D48, 0xFFFF7A93),
    )

    /** "system", "light", "dark" or "black" as stored. */
    var themePref = "system"
        private set
    var accentKey = "blue"
        private set
    var haptics = true
    var base = Base.LIGHT
        private set
    val dark: Boolean get() = base != Base.LIGHT

    fun init(context: Context) {
        val p = context.getSharedPreferences("pc_remote", Context.MODE_PRIVATE)
        themePref = p.getString("ui_theme", "system") ?: "system"
        accentKey = (p.getString("ui_accent", "blue") ?: "blue").takeIf { k -> ACCENTS.any { it.key == k } } ?: "blue"
        haptics = p.getBoolean("ui_haptics", true)
        val night = (context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
        base = when (themePref) {
            "light" -> Base.LIGHT
            "dark" -> Base.DARK
            "black" -> Base.BLACK
            else -> if (night) Base.DARK else Base.LIGHT
        }
    }

    fun save(context: Context, theme: String? = null, accent: String? = null, hapticsOn: Boolean? = null) {
        val e = context.getSharedPreferences("pc_remote", Context.MODE_PRIVATE).edit()
        if (theme != null) e.putString("ui_theme", theme)
        if (accent != null) e.putString("ui_accent", accent)
        if (hapticsOn != null) e.putBoolean("ui_haptics", hapticsOn)
        e.apply()
    }

    /** Name of the generated activity theme (res/values/themes_gen.xml) for the current base + accent. */
    fun themeName(): String = "AppTheme_${base.key}_$accentKey"

    private fun pick(light: Long, dark: Long, black: Long = dark): Int = (when (base) { Base.LIGHT -> light; Base.DARK -> dark; Base.BLACK -> black }).toInt()

    val bg: Int get() = pick(0xFFF3F4F8, 0xFF0B0E14, 0xFF000000)            // page
    val surface: Int get() = pick(0xFFFFFFFF, 0xFF151A23, 0xFF0E0E12)       // cards
    val chip: Int get() = pick(0xFFECEEF4, 0xFF1F2632, 0xFF1A1A20)          // fields, quiet fills, column headers
    val raised: Int get() = pick(0xFFFFFFFF, 0xFF1B2230, 0xFF16161C)        // sheets, menus
    val text: Int get() = pick(0xFF12151C, 0xFFE9ECF3, 0xFFEDEDF0)
    val muted: Int get() = pick(0xFF5F6677, 0xFF9AA3B5, 0xFF9A9AA6)
    val line: Int get() = pick(0xFFE2E5EC, 0xFF262D3A, 0xFF24242C)
    private val accent: Accent get() = ACCENTS.first { it.key == accentKey }
    val primary: Int get() = (if (dark) accent.dark else accent.light).toInt()
    val onPrimary: Int get() = if (dark) 0xFF0B0E14.toInt() else Color.WHITE
    val soft: Int get() = blend(primary, surface, if (dark) 0.22f else 0.13f)    // tonal buttons, selected rows
    val onSoft: Int get() = if (dark) primary else blend(primary, Color.BLACK, 0.25f)
    val ok: Int get() = pick(0xFF15803D, 0xFF4ADE80)
    val warn: Int get() = pick(0xFFB45309, 0xFFFBBF24)
    val danger: Int get() = pick(0xFFDC2626, 0xFFFF7B7B)
    val scrim: Int get() = Color.argb(165, 8, 10, 14)                         // chips drawn over the screen picture
    val onScrim: Int get() = Color.WHITE

    fun blend(top: Int, under: Int, a: Float): Int {
        fun ch(s: Int, d: Int) = (s * a + d * (1 - a)).toInt().coerceIn(0, 255)
        return Color.rgb(ch(Color.red(top), Color.red(under)), ch(Color.green(top), Color.green(under)), ch(Color.blue(top), Color.blue(under)))
    }

    fun dp(c: Context, v: Int): Int = (v * c.resources.displayMetrics.density).toInt()
    fun dpf(c: Context, v: Int): Float = v * c.resources.displayMetrics.density
    fun dpf(c: Context, v: Float): Float = v * c.resources.displayMetrics.density

    fun shape(fill: Int, radiusPx: Float, strokeColor: Int = 0, strokePx: Int = 0): GradientDrawable =
        GradientDrawable().apply {
            setColor(fill)
            cornerRadius = radiusPx
            if (strokePx > 0) setStroke(strokePx, strokeColor)
        }

    /** [content] with a touch ripple that stays inside the same rounded corners. */
    fun ripple(content: Drawable, radiusPx: Float): Drawable {
        val mask = GradientDrawable().apply { setColor(Color.WHITE); cornerRadius = radiusPx }
        val ripple = if (dark) Color.argb(55, 255, 255, 255) else Color.argb(36, 0, 0, 0)
        return RippleDrawable(ColorStateList.valueOf(ripple), content, mask)
    }

    /** Round the corners of a whole view (and everything inside it, e.g. the screen picture). */
    fun clipRounded(v: View, radiusPx: Float) {
        v.outlineProvider = object : ViewOutlineProvider() {
            override fun getOutline(view: View, outline: Outline) { outline.setRoundRect(0, 0, view.width, view.height, radiusPx) }
        }
        v.clipToOutline = true
    }

    /** A rounded panel one tone above the page. Light theme gets a hairline; dark themes rely on the tone difference. */
    fun card(c: Context, radiusDp: Int = 20, padDp: Int = 14): LinearLayout = LinearLayout(c).apply {
        orientation = LinearLayout.VERTICAL
        background = shape(surface, dpf(c, radiusDp), line, if (dark) 0 else dp(c, 1))
        setPadding(dp(c, padDp), dp(c, padDp), dp(c, padDp), dp(c, padDp))
    }

    /** Rounded text field with a focus ring in the accent colour. */
    fun styleField(e: EditText) {
        val c = e.context
        val r = dpf(c, 14)
        fun fill(stroke: Int) = shape(chip, r, stroke, if (stroke != 0) dp(c, 2) else 0)
        e.background = fill(0)
        e.minHeight = dp(c, 48)
        e.setTextColor(text)
        e.setHintTextColor(muted)
        e.setPadding(dp(c, 14), dp(c, 10), dp(c, 14), dp(c, 10))
        e.highlightColor = soft
        e.setOnFocusChangeListener { _, focused -> e.background = fill(if (focused) primary else 0) }
    }

    fun haptic(v: View, strong: Boolean = false) {
        if (haptics) v.performHapticFeedback(if (strong) HapticFeedbackConstants.LONG_PRESS else HapticFeedbackConstants.VIRTUAL_KEY)
    }

    // ------------------------------------------------------------------ motion helpers
    const val FAST = 140L
    const val NORMAL = 220L
    const val SLOW = 320L

    fun fadeIn(v: View, ms: Long = NORMAL, fromY: Float = 0f) {
        v.alpha = 0f; v.translationY = fromY
        v.visibility = View.VISIBLE
        v.animate().alpha(1f).translationY(0f).setDuration(ms).setInterpolator(DecelerateInterpolator()).start()
    }

    fun fadeOut(v: View, ms: Long = FAST, then: (() -> Unit)? = null) {
        v.animate().alpha(0f).setDuration(ms).withEndAction { v.visibility = View.GONE; v.alpha = 1f; then?.invoke() }.start()
    }

    fun pop(v: View) {
        v.scaleX = 0.82f; v.scaleY = 0.82f; v.alpha = 0f
        v.animate().scaleX(1f).scaleY(1f).alpha(1f).setDuration(NORMAL).setInterpolator(OvershootInterpolator(1.6f)).start()
    }

    /** Animate any number between two values (used for sliding switches and tab pills). */
    fun tween(from: Float, to: Float, ms: Long = NORMAL, onValue: (Float) -> Unit): ValueAnimator =
        ValueAnimator.ofFloat(from, to).apply {
            duration = ms
            interpolator = DecelerateInterpolator(1.6f)
            addUpdateListener { onValue(it.animatedValue as Float) }
            start()
        }
}

enum class UiKind { PRIMARY, TONAL, OUTLINE, CHIP, TEXT, DANGER }

/** One button style for the whole app: filled accent, tonal, outlined, quiet text or red. Shrinks slightly while pressed. */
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
            UiKind.PRIMARY -> Triple(Ui.primary, Ui.onPrimary, 0)
            UiKind.TONAL -> Triple(Ui.soft, Ui.onSoft, 0)
            UiKind.OUTLINE -> Triple(Color.TRANSPARENT, Ui.text, Ui.line)
            UiKind.CHIP -> Triple(Ui.surface, Ui.text, Ui.line)
            UiKind.TEXT -> Triple(Color.TRANSPARENT, Ui.primary, 0)
            UiKind.DANGER -> Triple(Ui.blend(Ui.danger, Ui.surface, 0.14f), Ui.danger, 0)
        }
        background = Ui.ripple(Ui.shape(fill, r, stroke, if (stroke != 0) Ui.dp(context, 1) else 0), r)
        setTextColor(fg)
    }

    override fun setPressed(pressed: Boolean) {
        super.setPressed(pressed)
        val s = if (pressed) 0.96f else 1f
        animate().scaleX(s).scaleY(s).setDuration(90).start()
    }

    override fun performClick(): Boolean {
        Ui.haptic(this)
        return super.performClick()
    }

    override fun setEnabled(enabled: Boolean) {
        super.setEnabled(enabled)
        animate().alpha(if (enabled) 1f else 0.38f).setDuration(Ui.FAST).start()
    }
}
