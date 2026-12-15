package com.example.pcremote

import android.app.Activity
import android.app.Dialog
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.Window
import android.view.WindowManager
import android.view.animation.DecelerateInterpolator
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Every icon in the app, drawn from lines on a 24x24 grid (no emoji, no image files, always the right colour). */
enum class Icon {
    MONITOR, FOLDER, SLIDERS, GEAR, CAMERA, LIVE, CURSOR, TAP, MOVE, KEYBOARD, BOLT, CLOSE, BACK, CHEVRON, MORE, COPY, PASTE, EDIT,
    SEND, ENTER, SELECT_ALL, VOLUME, INFO, LOCK, UNLOCK, PLUS, REFRESH, CHECK, DOWNLOAD, UPLOAD, PACKAGE, LANDSCAPE, QR, CIRCLE, DOT,
    TRASH, CLOCK, BATTERY, ACTIVITY, KEYS, GIT, EYE, LINK, TARGET, PHONE, STOP, PLAY, SUN, MOON, FILE, IMAGE,
}

object Icons {
    private val path = Path()
    private val rect = RectF()

    /** Draw [icon] in a [sizePx] square whose top-left corner is (x, y). */
    fun draw(c: Canvas, icon: Icon, x: Float, y: Float, sizePx: Float, color: Int, strokeScale: Float = 1f) {
        val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE; this.color = color; strokeWidth = 2f * strokeScale
            strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
        }
        val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL; this.color = color }
        c.save()
        c.translate(x, y)
        c.scale(sizePx / 24f, sizePx / 24f)
        fun line(x1: Float, y1: Float, x2: Float, y2: Float) = c.drawLine(x1, y1, x2, y2, stroke)
        fun rr(l: Float, t: Float, r: Float, b: Float, rad: Float, p: Paint = stroke) { rect.set(l, t, r, b); c.drawRoundRect(rect, rad, rad, p) }
        fun poly(vararg v: Float, close: Boolean = false, p: Paint = stroke) {
            path.reset(); path.moveTo(v[0], v[1])
            var i = 2
            while (i < v.size) { path.lineTo(v[i], v[i + 1]); i += 2 }
            if (close) path.close()
            c.drawPath(path, p)
        }
        fun arc(cx: Float, cy: Float, r: Float, start: Float, sweep: Float) { rect.set(cx - r, cy - r, cx + r, cy + r); c.drawArc(rect, start, sweep, false, stroke) }
        when (icon) {
            Icon.MONITOR -> { rr(3f, 4f, 21f, 16f, 2.5f); line(8f, 20f, 16f, 20f); line(12f, 16f, 12f, 20f) }
            Icon.FOLDER -> {
                path.reset(); path.moveTo(3f, 18f); path.lineTo(3f, 6.5f); path.quadTo(3f, 5f, 4.5f, 5f); path.lineTo(9.5f, 5f); path.lineTo(12f, 8f)
                path.lineTo(19.5f, 8f); path.quadTo(21f, 8f, 21f, 9.5f); path.lineTo(21f, 18f); path.quadTo(21f, 19.5f, 19.5f, 19.5f)
                path.lineTo(4.5f, 19.5f); path.quadTo(3f, 19.5f, 3f, 18f); path.close(); c.drawPath(path, stroke)
            }
            Icon.SLIDERS -> {
                line(4f, 7f, 20f, 7f); line(4f, 12f, 20f, 12f); line(4f, 17f, 20f, 17f)
                c.drawCircle(9f, 7f, 2.3f, fill); c.drawCircle(15f, 12f, 2.3f, fill); c.drawCircle(8f, 17f, 2.3f, fill)
            }
            Icon.GEAR -> {
                c.drawCircle(12f, 12f, 3f, stroke); c.drawCircle(12f, 12f, 7f, stroke)
                for (i in 0 until 8) {
                    val a = Math.toRadians(i * 45.0)
                    line(12f + (7f * Math.cos(a)).toFloat(), 12f + (7f * Math.sin(a)).toFloat(), 12f + (9.6f * Math.cos(a)).toFloat(), 12f + (9.6f * Math.sin(a)).toFloat())
                }
            }
            Icon.CAMERA -> { rr(3f, 7f, 21f, 19f, 3f); c.drawCircle(12f, 13f, 3.6f, stroke); poly(8.5f, 7f, 9.5f, 4.8f, 14.5f, 4.8f, 15.5f, 7f) }
            Icon.LIVE -> {
                c.drawCircle(12f, 12f, 2.2f, fill)
                arc(12f, 12f, 5.6f, -45f, 90f); arc(12f, 12f, 5.6f, 135f, 90f); arc(12f, 12f, 9f, -45f, 90f); arc(12f, 12f, 9f, 135f, 90f)
            }
            Icon.CURSOR -> poly(6f, 3.5f, 6f, 18.5f, 9.8f, 15f, 12.6f, 20.5f, 15f, 19.3f, 12.3f, 14f, 17.5f, 14f, close = true)
            Icon.TAP -> {
                poly(7f, 6f, 7f, 18f, 10f, 15.2f, 12.3f, 19.5f, 14.3f, 18.5f, 12.1f, 14.4f, 16f, 14.4f, close = true)
                arc(7f, 6f, 4f, 180f, 90f); arc(7f, 6f, 7.5f, 180f, 90f)
            }
            Icon.MOVE -> {
                line(12f, 3f, 12f, 21f); line(3f, 12f, 21f, 12f)
                poly(9f, 6f, 12f, 3f, 15f, 6f); poly(9f, 18f, 12f, 21f, 15f, 18f); poly(6f, 9f, 3f, 12f, 6f, 15f); poly(18f, 9f, 21f, 12f, 18f, 15f)
            }
            Icon.KEYBOARD -> {
                rr(2f, 6f, 22f, 18f, 3f)
                for (i in 0 until 4) c.drawCircle(6f + i * 4f, 10f, 0.9f, fill)
                for (i in 0 until 3) c.drawCircle(8f + i * 4f, 13.3f, 0.9f, fill)
                line(8f, 16f, 16f, 16f)
            }
            Icon.BOLT -> poly(13.5f, 2.5f, 5f, 13.5f, 11f, 13.5f, 10f, 21.5f, 19f, 10f, 13f, 10f, close = true, p = fill)
            Icon.CLOSE -> { line(6f, 6f, 18f, 18f); line(18f, 6f, 6f, 18f) }
            Icon.BACK -> poly(15f, 5f, 8f, 12f, 15f, 19f)
            Icon.CHEVRON -> poly(9f, 5f, 16f, 12f, 9f, 19f)
            Icon.MORE -> { c.drawCircle(5.5f, 12f, 1.8f, fill); c.drawCircle(12f, 12f, 1.8f, fill); c.drawCircle(18.5f, 12f, 1.8f, fill) }
            Icon.COPY -> { rr(8f, 8f, 20f, 20f, 3f); poly(16f, 8f, 16f, 6f, 16f, 5f); path.reset(); path.moveTo(5f, 15f); path.lineTo(5f, 7f); path.quadTo(5f, 4f, 8f, 4f); path.lineTo(14f, 4f); c.drawPath(path, stroke) }
            Icon.PASTE -> { rr(5f, 5f, 19f, 21f, 2.5f); rr(9f, 3f, 15f, 7f, 1.5f, p = fill); line(9f, 12f, 15f, 12f); line(9f, 16f, 13f, 16f) }
            Icon.EDIT -> { poly(4f, 20f, 5f, 15f, 16f, 4f, 20f, 8f, 9f, 19f, close = true); line(13.5f, 6.5f, 17.5f, 10.5f) }
            Icon.SEND -> poly(3.5f, 11f, 20.5f, 3.5f, 14f, 20.5f, 11.2f, 13f, close = true)
            Icon.ENTER -> { poly(20f, 5f, 20f, 13f, 6f, 13f); poly(10f, 9f, 6f, 13f, 10f, 17f) }
            Icon.SELECT_ALL -> {
                stroke.pathEffect = DashPathEffect(floatArrayOf(3f, 3f), 0f); rr(4f, 4f, 20f, 20f, 3f); stroke.pathEffect = null
                rr(8.5f, 8.5f, 15.5f, 15.5f, 1.5f, p = fill)
            }
            Icon.VOLUME -> { poly(4f, 9.5f, 8f, 9.5f, 12.5f, 5.5f, 12.5f, 18.5f, 8f, 14.5f, 4f, 14.5f, close = true); arc(12.5f, 12f, 4.5f, -50f, 100f); arc(12.5f, 12f, 8f, -50f, 100f) }
            Icon.INFO -> { c.drawCircle(12f, 12f, 9f, stroke); line(12f, 11f, 12f, 16.5f); c.drawCircle(12f, 7.8f, 1.1f, fill) }
            Icon.LOCK -> { rr(5f, 11f, 19f, 21f, 3f); path.reset(); path.moveTo(8f, 11f); path.lineTo(8f, 8f); path.cubicTo(8f, 2.5f, 16f, 2.5f, 16f, 8f); path.lineTo(16f, 11f); c.drawPath(path, stroke) }
            Icon.UNLOCK -> { rr(5f, 11f, 19f, 21f, 3f); path.reset(); path.moveTo(8f, 11f); path.lineTo(8f, 8f); path.cubicTo(8f, 2.5f, 16f, 2.5f, 16f, 6f); c.drawPath(path, stroke) }
            Icon.PLUS -> { line(12f, 5f, 12f, 19f); line(5f, 12f, 19f, 12f) }
            Icon.REFRESH -> { arc(12f, 12f, 8f, -40f, 290f); poly(16.5f, 2.8f, 19.3f, 5.2f, 15.7f, 7.6f) }
            Icon.CHECK -> poly(4.5f, 12.5f, 9.8f, 17.5f, 19.5f, 7f)
            Icon.DOWNLOAD -> { line(12f, 4f, 12f, 15f); poly(7.5f, 10.8f, 12f, 15.3f, 16.5f, 10.8f); poly(4.5f, 18.5f, 4.5f, 20f, 19.5f, 20f, 19.5f, 18.5f) }
            Icon.UPLOAD -> { line(12f, 15f, 12f, 4f); poly(7.5f, 8.4f, 12f, 3.9f, 16.5f, 8.4f); poly(4.5f, 18.5f, 4.5f, 20f, 19.5f, 20f, 19.5f, 18.5f) }
            Icon.PACKAGE -> { poly(12f, 3f, 20f, 7.5f, 20f, 16.5f, 12f, 21f, 4f, 16.5f, 4f, 7.5f, close = true); poly(4f, 7.5f, 12f, 12f, 20f, 7.5f); line(12f, 12f, 12f, 21f) }
            Icon.LANDSCAPE -> { rr(2.5f, 7f, 21.5f, 17f, 2.5f); c.drawCircle(18.5f, 12f, 1f, fill) }
            Icon.QR -> {
                rr(3.5f, 3.5f, 10f, 10f, 1.5f); rr(14f, 3.5f, 20.5f, 10f, 1.5f); rr(3.5f, 14f, 10f, 20.5f, 1.5f)
                c.drawCircle(16f, 16f, 1.2f, fill); c.drawCircle(19.5f, 19.5f, 1.2f, fill); c.drawCircle(19.5f, 15.5f, 1.2f, fill); c.drawCircle(15.5f, 19.5f, 1.2f, fill)
            }
            Icon.FILE -> { poly(6f, 3f, 14f, 3f, 19f, 8f, 19f, 21f, 6f, 21f, close = true); poly(14f, 3f, 14f, 8f, 19f, 8f); line(9f, 13f, 16f, 13f); line(9f, 17f, 16f, 17f) }
            Icon.IMAGE -> { rr(3.5f, 4.5f, 20.5f, 19.5f, 2.5f); c.drawCircle(9f, 10f, 1.8f, fill); poly(4f, 17f, 10f, 12f, 14f, 15.5f, 16.5f, 13.5f, 20f, 17f) }
            Icon.CIRCLE -> c.drawCircle(12f, 12f, 8f, stroke)
            Icon.DOT -> c.drawCircle(12f, 12f, 4f, fill)
            Icon.TRASH -> { line(4f, 7f, 20f, 7f); poly(9f, 7f, 9f, 4.5f, 15f, 4.5f, 15f, 7f); poly(6.5f, 7f, 7.5f, 20f, 16.5f, 20f, 17.5f, 7f); line(10f, 11f, 10f, 16f); line(14f, 11f, 14f, 16f) }
            Icon.CLOCK -> { c.drawCircle(12f, 12f, 9f, stroke); poly(12f, 6.5f, 12f, 12f, 16f, 14f) }
            Icon.BATTERY -> { rr(2.5f, 7f, 19f, 17f, 2.5f); line(21.5f, 10.5f, 21.5f, 13.5f); rr(5f, 9.5f, 12f, 14.5f, 1f, p = fill) }
            Icon.ACTIVITY -> poly(2.5f, 12f, 7f, 12f, 10f, 4.5f, 14f, 19.5f, 17f, 12f, 21.5f, 12f)
            Icon.KEYS -> { rr(3f, 5f, 21f, 19f, 3f); poly(8f, 10f, 11f, 12f, 8f, 14f); line(13f, 15f, 17f, 15f) }
            Icon.GIT -> { c.drawCircle(6.5f, 6f, 2.2f, stroke); c.drawCircle(6.5f, 18f, 2.2f, stroke); c.drawCircle(17.5f, 10f, 2.2f, stroke); line(6.5f, 8.2f, 6.5f, 15.8f); path.reset(); path.moveTo(17.5f, 12.2f); path.cubicTo(17.5f, 15.5f, 6.5f, 12.5f, 6.5f, 15.8f); c.drawPath(path, stroke) }
            Icon.EYE -> { path.reset(); path.moveTo(2.5f, 12f); path.cubicTo(6f, 5.5f, 18f, 5.5f, 21.5f, 12f); path.cubicTo(18f, 18.5f, 6f, 18.5f, 2.5f, 12f); c.drawPath(path, stroke); c.drawCircle(12f, 12f, 3f, stroke) }
            Icon.LINK -> { rr(2.5f, 8.5f, 13f, 15.5f, 3.5f); rr(11f, 8.5f, 21.5f, 15.5f, 3.5f) }
            Icon.TARGET -> { c.drawCircle(12f, 12f, 8f, stroke); c.drawCircle(12f, 12f, 2f, fill); line(12f, 2f, 12f, 6f); line(12f, 18f, 12f, 22f); line(2f, 12f, 6f, 12f); line(18f, 12f, 22f, 12f) }
            Icon.PHONE -> { rr(7f, 2.5f, 17f, 21.5f, 3f); line(10.5f, 18.5f, 13.5f, 18.5f) }
            Icon.STOP -> rr(6.5f, 6.5f, 17.5f, 17.5f, 2.5f, p = fill)
            Icon.PLAY -> poly(8f, 5f, 19f, 12f, 8f, 19f, close = true, p = fill)
            Icon.SUN -> { c.drawCircle(12f, 12f, 4f, stroke); for (i in 0 until 8) { val a = Math.toRadians(i * 45.0); line(12f + (7f * Math.cos(a)).toFloat(), 12f + (7f * Math.sin(a)).toFloat(), 12f + (9.5f * Math.cos(a)).toFloat(), 12f + (9.5f * Math.sin(a)).toFloat()) } }
            Icon.MOON -> { path.reset(); path.moveTo(20f, 14.5f); path.cubicTo(11f, 18f, 5f, 10f, 9.5f, 3.8f); path.cubicTo(3.5f, 4.5f, 1.5f, 13f, 7.5f, 18.5f); path.cubicTo(12f, 22.5f, 18.5f, 20f, 20f, 14.5f); c.drawPath(path, stroke) }
        }
        c.restore()
    }
}

/** A single icon as a view. */
class IconView(context: Context, var icon: Icon, var tint: Int = Ui.text, private val sizeDp: Int = 22) : View(context) {
    override fun onMeasure(w: Int, h: Int) {
        val s = Ui.dp(context, sizeDp)
        setMeasuredDimension(resolveSize(s, w), resolveSize(s, h))
    }

    override fun onDraw(canvas: Canvas) {
        val s = minOf(width, height).toFloat()
        Icons.draw(canvas, icon, (width - s) / 2f, (height - s) / 2f, s, tint)
    }

    fun set(i: Icon, color: Int = tint) { icon = i; tint = color; invalidate() }
}

/** Icon on its own, in a rounded tile (toolbar buttons). Shrinks a little while pressed. */
class IconButton(context: Context, icon: Icon, private val kind: UiKind = UiKind.TONAL, private val radiusDp: Int = 14, iconDp: Int = 22) : FrameLayout(context) {
    private val iv = IconView(context, icon, tintFor(kind), iconDp)

    init {
        isClickable = true; isFocusable = true
        paint()
        addView(iv, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER))
    }

    private fun tintFor(k: UiKind) = when (k) {
        UiKind.PRIMARY -> Ui.onPrimary; UiKind.TONAL -> Ui.onSoft; UiKind.DANGER -> Ui.danger; UiKind.TEXT -> Ui.text; else -> Ui.text
    }

    private fun paint() {
        val r = Ui.dpf(context, radiusDp)
        val fill = when (kind) {
            UiKind.PRIMARY -> Ui.primary; UiKind.TONAL -> Ui.soft; UiKind.CHIP -> Ui.surface; UiKind.OUTLINE -> Color.TRANSPARENT
            UiKind.DANGER -> Ui.blend(Ui.danger, Ui.surface, 0.14f); UiKind.TEXT -> Color.TRANSPARENT
        }
        background = Ui.ripple(Ui.shape(fill, r, if (kind == UiKind.OUTLINE || kind == UiKind.CHIP) Ui.line else 0, if (kind == UiKind.OUTLINE || kind == UiKind.CHIP) Ui.dp(context, 1) else 0), r)
    }

    fun setIcon(i: Icon) = iv.set(i)

    override fun setPressed(pressed: Boolean) {
        super.setPressed(pressed)
        val s = if (pressed) 0.92f else 1f
        animate().scaleX(s).scaleY(s).setDuration(90).start()
    }

    override fun performClick(): Boolean { Ui.haptic(this); return super.performClick() }

    override fun setEnabled(enabled: Boolean) {
        super.setEnabled(enabled)
        animate().alpha(if (enabled) 1f else 0.38f).setDuration(Ui.FAST).start()
    }
}

/** Icon above a short label: the big buttons of the control dock. */
class ActionTile(context: Context, icon: Icon, label: String, private val kind: UiKind = UiKind.TONAL) : LinearLayout(context) {
    val iconView = IconView(context, icon, if (kind == UiKind.PRIMARY) Ui.onPrimary else Ui.onSoft, 22)
    val labelView = TextView(context)

    init {
        orientation = VERTICAL
        gravity = Gravity.CENTER
        isClickable = true; isFocusable = true
        val r = Ui.dpf(context, 16)
        val fill = if (kind == UiKind.PRIMARY) Ui.primary else if (kind == UiKind.OUTLINE) Ui.surface else Ui.soft
        background = Ui.ripple(Ui.shape(fill, r, if (kind == UiKind.OUTLINE) Ui.line else 0, if (kind == UiKind.OUTLINE) Ui.dp(context, 1) else 0), r)
        addView(iconView, LayoutParams(Ui.dp(context, 24), Ui.dp(context, 24)))
        labelView.text = label
        labelView.textSize = 11.5f
        labelView.maxLines = 1
        labelView.typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        labelView.setTextColor(if (kind == UiKind.PRIMARY) Ui.onPrimary else if (kind == UiKind.OUTLINE) Ui.text else Ui.onSoft)
        addView(labelView, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(context, 3) })
    }

    fun setLabel(t: String) { labelView.text = t }
    fun setActiveIcon(i: Icon) = iconView.set(i)

    override fun setPressed(pressed: Boolean) {
        super.setPressed(pressed)
        val s = if (pressed) 0.95f else 1f
        animate().scaleX(s).scaleY(s).setDuration(90).start()
    }

    override fun performClick(): Boolean { Ui.haptic(this); return super.performClick() }

    override fun setEnabled(enabled: Boolean) {
        super.setEnabled(enabled)
        animate().alpha(if (enabled) 1f else 0.4f).setDuration(Ui.FAST).start()
    }
}

/** A switch that slides: pill track, round thumb, accent colour when on. */
class UiSwitch(context: Context) : View(context) {
    private val track = Paint(Paint.ANTI_ALIAS_FLAG)
    private val thumb = Paint(Paint.ANTI_ALIAS_FLAG)
    private var progress = 0f
    var onChange: ((Boolean) -> Unit)? = null
    var checked = false
        private set

    init { isClickable = true; isFocusable = true; setOnClickListener { setChecked(!checked, fromUser = true) } }

    fun setChecked(on: Boolean, fromUser: Boolean = false, animate: Boolean = true) {
        if (on == checked && !fromUser) return
        checked = on
        if (animate && isAttachedToWindow) Ui.tween(progress, if (on) 1f else 0f, Ui.FAST) { progress = it; invalidate() } else { progress = if (on) 1f else 0f; invalidate() }
        if (fromUser) { Ui.haptic(this); onChange?.invoke(on) }
    }

    override fun onMeasure(w: Int, h: Int) = setMeasuredDimension(Ui.dp(context, 50), Ui.dp(context, 30))

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        track.color = Ui.blend(Ui.primary, Ui.blend(Ui.muted, Ui.surface, 0.32f), progress)
        c.drawRoundRect(RectF(Ui.dpf(context, 1), Ui.dpf(context, 3), w - Ui.dpf(context, 1), h - Ui.dpf(context, 3)), h, h, track)
        val r = Ui.dpf(context, 8 + 3 * progress)
        val cx = Ui.dpf(context, 14) + progress * (w - Ui.dpf(context, 28))
        thumb.color = if (progress > 0.5f) (if (Ui.dark) Ui.onPrimary else Color.WHITE) else (if (Ui.dark) 0xFFE9ECF3.toInt() else Color.WHITE)
        c.drawCircle(cx, h / 2f, r, thumb)
    }
}

/** A settings row: title (and optional smaller line) on the left, [UiSwitch] on the right. The whole row is the touch target. */
class SwitchRow(context: Context, title: String, sub: String = "") : LinearLayout(context) {
    private val sw = UiSwitch(context)
    private val titleView = TextView(context)
    val subView = TextView(context)
    private var listener: ((SwitchRow, Boolean) -> Unit)? = null
    var isChecked: Boolean
        get() = sw.checked
        set(v) { sw.setChecked(v) }

    init {
        orientation = HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = Ui.dp(context, 56)
        setPadding(0, Ui.dp(context, 6), 0, Ui.dp(context, 6))
        val texts = LinearLayout(context).apply { orientation = VERTICAL }
        titleView.text = title; titleView.textSize = 15f; titleView.setTextColor(Ui.text)
        texts.addView(titleView)
        subView.text = sub; subView.textSize = 12.5f; subView.setTextColor(Ui.muted)
        subView.visibility = if (sub.isEmpty()) View.GONE else View.VISIBLE
        texts.addView(subView)
        addView(texts, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = Ui.dp(context, 12) })
        addView(sw)
        sw.onChange = { listener?.invoke(this, it) }
        isClickable = true
        setOnClickListener { sw.performClick() }
    }

    fun setOnCheckedChangeListener(l: (SwitchRow, Boolean) -> Unit) { listener = l }
    fun setSub(t: String) { subView.text = t; subView.visibility = if (t.isEmpty()) View.GONE else View.VISIBLE }
    fun setTitle(t: String) { titleView.text = t }
}

/** Two to four options in one pill; the highlight slides to the one you tap. */
class Segmented(context: Context, private val options: List<String>, selected: Int, private val onSelect: (Int) -> Unit) : FrameLayout(context) {
    private val row = LinearLayout(context)
    private val items = ArrayList<TextView>()
    private val ind = View(context)
    var index = selected
        private set
    private var onDark = false

    /** [overScreen]: drawn on the dark chip over the screen picture (white text) instead of the page. */
    constructor(context: Context, options: List<String>, selected: Int, overScreen: Boolean, onSelect: (Int) -> Unit) : this(context, options, selected, onSelect) {
        onDark = overScreen; restyle(); post { moveIndicator(false) }
    }

    init {
        val pad = Ui.dp(context, 3)
        setPadding(pad, pad, pad, pad)
        restyle()
        addView(ind, LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT))
        row.orientation = LinearLayout.HORIZONTAL
        addView(row, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        options.forEachIndexed { i, label ->
            val t = TextView(context).apply {
                text = label; textSize = 13f; gravity = Gravity.CENTER; maxLines = 1
                setPadding(Ui.dp(context, 14), 0, Ui.dp(context, 14), 0)
                typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
                setOnClickListener { select(i, true) }
            }
            items.add(t)
            row.addView(t, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, Ui.dp(context, 34)))
        }
        paintTexts()
        addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> moveIndicator(false) }
    }

    private fun restyle() {
        background = Ui.shape(if (onDark) Ui.scrim else Ui.chip, Ui.dpf(context, 20))
        ind.background = Ui.shape(if (onDark) Color.WHITE else if (Ui.dark) Ui.raised else Ui.surface, Ui.dpf(context, 17))
        paintTexts()
    }

    private fun paintTexts() {
        items.forEachIndexed { i, t ->
            t.setTextColor(if (i == index) (if (onDark) 0xFF12151C.toInt() else Ui.text) else (if (onDark) Color.WHITE else Ui.muted))
        }
    }

    fun select(i: Int, fromUser: Boolean = false) {
        if (i == index && fromUser) return
        index = i
        paintTexts()
        moveIndicator(true)
        if (fromUser) { Ui.haptic(this); onSelect(i) }
    }

    private fun moveIndicator(animate: Boolean) {
        val t = items.getOrNull(index) ?: return
        if (t.width == 0) return
        val lp = ind.layoutParams as LayoutParams
        val toX = t.left.toFloat() + row.left
        if (lp.width != t.width) { lp.width = t.width; ind.layoutParams = lp }
        if (animate) ind.animate().translationX(toX - paddingLeft).setDuration(Ui.NORMAL).setInterpolator(DecelerateInterpolator(1.6f)).start()
        else ind.translationX = toX - paddingLeft
    }
}

/** A small rounded status chip with a coloured dot (online / live / classic ...). */
class Pill(context: Context) : LinearLayout(context) {
    private val dot = object : View(context) {
        var col = Ui.muted
        val p = Paint(Paint.ANTI_ALIAS_FLAG)
        override fun onDraw(c: Canvas) { p.color = col; c.drawCircle(width / 2f, height / 2f, width / 2f, p) }
    }
    val label = TextView(context)
    private var pulse: android.animation.ValueAnimator? = null

    init {
        orientation = HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(Ui.dp(context, 10), 0, Ui.dp(context, 12), 0)
        minimumHeight = Ui.dp(context, 30)
        background = Ui.shape(Ui.chip, Ui.dpf(context, 16))
        addView(dot, LayoutParams(Ui.dp(context, 8), Ui.dp(context, 8)).apply { rightMargin = Ui.dp(context, 7) })
        label.textSize = 12.5f; label.maxLines = 1; label.ellipsize = TextUtils.TruncateAt.END
        label.typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        label.setTextColor(Ui.text)
        addView(label)
    }

    fun set(color: Int, text: String, pulsing: Boolean = false, onScreen: Boolean = false) {
        dot.col = color; dot.invalidate()
        label.text = text
        background = Ui.shape(if (onScreen) Ui.scrim else Ui.chip, Ui.dpf(context, 16))
        label.setTextColor(if (onScreen) Color.WHITE else Ui.text)
        if (pulsing && pulse == null) {
            pulse = android.animation.ValueAnimator.ofFloat(1f, 0.35f).apply {
                duration = 900; repeatMode = android.animation.ValueAnimator.REVERSE; repeatCount = android.animation.ValueAnimator.INFINITE
                addUpdateListener { dot.alpha = it.animatedValue as Float }
                start()
            }
        } else if (!pulsing) { pulse?.cancel(); pulse = null; dot.alpha = 1f }
    }

    override fun onDetachedFromWindow() { pulse?.cancel(); pulse = null; super.onDetachedFromWindow() }
}

/** Heading above a group of settings. */
fun sectionTitle(context: Context, text: String): TextView = TextView(context).apply {
    this.text = text.uppercase()
    textSize = 11.5f
    letterSpacing = 0.08f
    typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
    setTextColor(Ui.muted)
    setPadding(Ui.dp(context, 6), 0, 0, 0)
}

/** A hairline between rows of a card. */
fun divider(context: Context): View = View(context).apply { setBackgroundColor(Ui.line) }.also {
    it.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 1).apply { topMargin = 1; bottomMargin = 1 }
}

/** A line of explanation that stays out of the way: shows a short one-liner, tap to read the rest. */
class FoldNote(context: Context, private val full: String, private val shortText: String = "") : TextView(context) {
    private var open = false

    init {
        textSize = 12.5f
        setTextColor(Ui.muted)
        setLineSpacing(0f, 1.1f)
        setPadding(0, Ui.dp(context, 4), 0, Ui.dp(context, 4))
        apply()
        setOnClickListener { open = !open; apply() }
    }

    private fun apply() {
        if (shortText.isEmpty()) { text = full; return }
        text = if (open) full + "  (less)" else "$shortText  (more)"
    }
}

/**
 * A panel that slides up from the bottom edge over a dimmed screen (menus, pickers, forms). Tap outside or drag down to close.
 * Replaces popup menus and most alert dialogs: bigger targets, one gesture to dismiss, same look everywhere.
 */
class Sheet(private val activity: Activity, title: String? = null, private val fullHeight: Boolean = false) {
    private val dialog = Dialog(activity)
    val body = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private val panel = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private val scroller = ScrollView(activity).apply { isVerticalScrollBarEnabled = false }
    var onDismiss: (() -> Unit)? = null
    private var closing = false

    init {
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE)
        val root = FrameLayout(activity)
        root.setOnClickListener { dismiss() }
        val r = Ui.dpf(activity, 28)
        panel.background = android.graphics.drawable.GradientDrawable().apply {
            setColor(Ui.raised); cornerRadii = floatArrayOf(r, r, r, r, 0f, 0f, 0f, 0f)
        }
        panel.isClickable = true
        val grab = View(activity).apply { background = Ui.shape(Ui.line, Ui.dpf(activity, 3)) }
        panel.addView(grab, LinearLayout.LayoutParams(Ui.dp(activity, 40), Ui.dp(activity, 4)).apply { gravity = Gravity.CENTER_HORIZONTAL; topMargin = Ui.dp(activity, 10); bottomMargin = Ui.dp(activity, 6) })
        if (title != null) panel.addView(TextView(activity).apply {
            text = title; textSize = 18f; setTextColor(Ui.text); typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
            setPadding(Ui.dp(activity, 22), Ui.dp(activity, 6), Ui.dp(activity, 22), Ui.dp(activity, 8))
        })
        body.setPadding(Ui.dp(activity, 18), 0, Ui.dp(activity, 18), Ui.dp(activity, 20))
        scroller.addView(body)
        panel.addView(scroller, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, if (fullHeight) 0 else ViewGroup.LayoutParams.WRAP_CONTENT, if (fullHeight) 1f else 0f))
        root.addView(panel, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, if (fullHeight) ViewGroup.LayoutParams.MATCH_PARENT else ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM))
        // drag down on the handle area to close
        var startY = 0f
        grab.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> startY = e.rawY
                MotionEvent.ACTION_MOVE -> panel.translationY = maxOf(0f, e.rawY - startY)
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> if (panel.translationY > Ui.dp(activity, 80)) dismiss() else panel.animate().translationY(0f).setDuration(Ui.FAST).start()
            }
            true
        }
        dialog.setContentView(root)
        dialog.window?.apply {
            setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            setDimAmount(0.45f)
            addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        }
        dialog.setOnDismissListener { onDismiss?.invoke() }
        dialog.setOnKeyListener { _, code, ev -> if (code == android.view.KeyEvent.KEYCODE_BACK && ev.action == android.view.KeyEvent.ACTION_UP) { dismiss(); true } else false }
    }

    fun add(v: View, lp: LinearLayout.LayoutParams? = null): Sheet { body.addView(v, lp ?: LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)); return this }

    /** One tappable row: icon, title, optional detail, optional check mark. */
    fun item(icon: Icon?, title: String, detail: String = "", checked: Boolean = false, danger: Boolean = false, onClick: () -> Unit): Sheet {
        val row = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            minimumHeight = Ui.dp(activity, 56)
            setPadding(Ui.dp(activity, 8), Ui.dp(activity, 6), Ui.dp(activity, 8), Ui.dp(activity, 6))
            background = Ui.ripple(Ui.shape(if (checked) Ui.soft else Color.TRANSPARENT, Ui.dpf(activity, 14)), Ui.dpf(activity, 14))
            setOnClickListener { Ui.haptic(this); dismiss(); onClick() }
        }
        if (icon != null) row.addView(IconView(activity, icon, if (danger) Ui.danger else if (checked) Ui.onSoft else Ui.muted, 22), LinearLayout.LayoutParams(Ui.dp(activity, 26), Ui.dp(activity, 26)).apply { rightMargin = Ui.dp(activity, 14) })
        val texts = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        texts.addView(TextView(activity).apply { text = title; textSize = 15.5f; setTextColor(if (danger) Ui.danger else Ui.text) })
        if (detail.isNotEmpty()) texts.addView(TextView(activity).apply { text = detail; textSize = 12.5f; setTextColor(Ui.muted) })
        row.addView(texts, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        if (checked) row.addView(IconView(activity, Icon.CHECK, Ui.onSoft, 20), LinearLayout.LayoutParams(Ui.dp(activity, 22), Ui.dp(activity, 22)))
        body.addView(row, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        return this
    }

    fun show(): Sheet {
        dialog.show()
        panel.alpha = 0f
        panel.post {
            panel.translationY = panel.height.toFloat().coerceAtLeast(Ui.dpf(activity, 300))
            panel.alpha = 1f
            panel.animate().translationY(0f).setDuration(Ui.SLOW).setInterpolator(DecelerateInterpolator(1.8f)).start()
        }
        return this
    }

    fun dismiss() {
        if (closing) return
        closing = true
        if (!dialog.isShowing) return
        panel.animate().translationY(panel.height.toFloat()).setDuration(Ui.NORMAL).withEndAction { try { dialog.dismiss() } catch (_: Exception) {} }.start()
    }
}

/** A small message that slides up over the bottom bar and goes away by itself. Replaces toasts inside the main screen. */
class Snack(private val host: FrameLayout) {
    private val view = TextView(host.context).apply {
        textSize = 14f; setTextColor(if (Ui.dark) Ui.text else Color.WHITE); maxLines = 3
        background = Ui.shape(if (Ui.dark) Ui.raised else 0xFF1F2430.toInt(), Ui.dpf(host.context, 16), if (Ui.dark) Ui.line else 0, if (Ui.dark) Ui.dp(host.context, 1) else 0)
        setPadding(Ui.dp(host.context, 18), Ui.dp(host.context, 12), Ui.dp(host.context, 18), Ui.dp(host.context, 12))
        elevation = Ui.dpf(host.context, 8)
        visibility = View.GONE
    }
    private val hide = Runnable { view.animate().alpha(0f).translationY(Ui.dpf(host.context, 12)).setDuration(Ui.NORMAL).withEndAction { view.visibility = View.GONE }.start() }
    var bottomMarginDp = 96

    init { host.addView(view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL)) }

    fun show(msg: String, ms: Long = 2600) {
        val lp = view.layoutParams as FrameLayout.LayoutParams
        lp.bottomMargin = Ui.dp(host.context, bottomMarginDp)
        lp.leftMargin = Ui.dp(host.context, 24); lp.rightMargin = Ui.dp(host.context, 24)
        view.layoutParams = lp
        view.removeCallbacks(hide)
        view.text = msg
        view.visibility = View.VISIBLE
        view.alpha = 0f; view.translationY = Ui.dpf(host.context, 14)
        view.animate().alpha(1f).translationY(0f).setDuration(Ui.NORMAL).setInterpolator(DecelerateInterpolator()).start()
        view.postDelayed(hide, ms)
        view.bringToFront()
    }
}

/** The bottom bar: icons that fill with a pill when selected. */
class NavItem(context: Context, private val icon: Icon, name: String) : LinearLayout(context) {
    private val pill = FrameLayout(context)
    private val iv = IconView(context, icon, Ui.muted, 22)
    private val label = TextView(context)
    private var active = false

    init {
        orientation = VERTICAL
        gravity = Gravity.CENTER_HORIZONTAL
        isClickable = true
        pill.addView(iv, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER))
        addView(pill, LayoutParams(Ui.dp(context, 60), Ui.dp(context, 32)))
        label.text = name; label.textSize = 11.5f; label.gravity = Gravity.CENTER
        addView(label, LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = Ui.dp(context, 3) })
        setActive(false, false)
    }

    fun setActive(on: Boolean, animate: Boolean = true) {
        if (on == active && animate) return
        active = on
        pill.background = Ui.shape(Ui.soft, Ui.dpf(context, 16))
        pill.background.alpha = if (on) 255 else 0
        iv.set(icon, if (on) Ui.onSoft else Ui.muted)
        label.setTextColor(if (on) Ui.text else Ui.muted)
        label.typeface = Typeface.create("sans-serif-medium", if (on) Typeface.BOLD else Typeface.NORMAL)
        if (animate && on) { pill.scaleX = 0.6f; pill.animate().scaleX(1f).setDuration(Ui.NORMAL).setInterpolator(DecelerateInterpolator()).start() }
    }

    override fun performClick(): Boolean { Ui.haptic(this); return super.performClick() }
}

/** A row of items that scrolls sideways when it does not fit (quick actions). */
fun chipScroller(context: Context, row: LinearLayout): HorizontalScrollView = HorizontalScrollView(context).apply {
    isHorizontalScrollBarEnabled = false
    overScrollMode = View.OVER_SCROLL_NEVER
    addView(row)
}
