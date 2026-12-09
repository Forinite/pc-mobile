package com.example.pcremote

import android.Manifest
import android.app.Activity
import android.app.Dialog
import android.content.pm.PackageManager
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.SurfaceTexture
import android.hardware.Camera
import android.view.Gravity
import android.view.Surface
import android.view.TextureView
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.TextView
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * The app's own QR scanner: a full-screen camera preview, and every preview frame is handed to ZXing (a small, widely used
 * QR decoder; it is the only library the scanner needs, and it does not depend on Google Play services). Nothing is
 * recorded or sent anywhere: frames are looked at and thrown away, and the camera is released the moment a code is read,
 * the person taps Cancel, or the app goes to the background.
 *
 * It uses the platform camera API (android.hardware.Camera) rather than CameraX, which keeps the app free of the large
 * AndroidX camera libraries; that API is deprecated but still works on every Android version this app supports.
 */
@Suppress("DEPRECATION")
object QrScan {
    private const val REQ_CAMERA = 4712
    private class Pending(val onText: (String) -> Unit, val onError: (String) -> Unit)
    private var pending: Pending? = null
    private var active: Scanner? = null

    fun scan(activity: Activity, onText: (String) -> Unit, onError: (String) -> Unit) {
        if (activity.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            open(activity, onText, onError)
        } else {
            pending = Pending(onText, onError)
            activity.requestPermissions(arrayOf(Manifest.permission.CAMERA), REQ_CAMERA)
        }
    }

    /** Forward Activity.onRequestPermissionsResult here. */
    fun onPermissionResult(activity: Activity, requestCode: Int, grantResults: IntArray) {
        if (requestCode != REQ_CAMERA) return
        val p = pending ?: return
        pending = null
        if (grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED) open(activity, p.onText, p.onError)
        else p.onError("The camera permission was refused, so the app cannot scan. Allow it in the phone's settings, or paste the long text from the PC instead.")
    }

    /** Close the scanner if it is open (the app is going to the background). */
    fun stop() { active?.close() }

    private fun open(activity: Activity, onText: (String) -> Unit, onError: (String) -> Unit) {
        active?.close()
        active = Scanner(activity, onText, onError).also { it.show() }
    }

    private class Scanner(
        private val activity: Activity,
        private val onText: (String) -> Unit,
        private val onError: (String) -> Unit,
    ) : TextureView.SurfaceTextureListener {
        private val dialog = Dialog(activity, android.R.style.Theme_Black_NoTitleBar_Fullscreen)
        private val texture = TextureView(activity)
        private var camera: Camera? = null
        private var previewW = 0
        private var previewH = 0
        private val busy = AtomicBoolean(false)
        private val finished = AtomicBoolean(false)
        private val worker = Executors.newSingleThreadExecutor()
        private val reader = QRCodeReader()
        private val hints = mapOf<DecodeHintType, Any>(DecodeHintType.TRY_HARDER to true)

        fun show() {
            val dp = { v: Int -> Ui.dp(activity, v) }
            val root = FrameLayout(activity).apply { setBackgroundColor(Color.BLACK) }
            texture.surfaceTextureListener = this
            root.addView(texture, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
            root.addView(Frame(activity), FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
            root.addView(TextView(activity).apply {
                text = "Point the camera at the code on the PC"
                setTextColor(Color.WHITE); textSize = 15f; gravity = Gravity.CENTER
                background = Ui.shape(Ui.scrim, Ui.dpf(activity, 18)); setPadding(dp(18), dp(10), dp(18), dp(10))
            }, FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply { topMargin = dp(48) })
            root.addView(UiButton(activity, UiKind.TONAL, radiusDp = 14).apply {
                text = "Cancel"
                setOnClickListener { close() }
            }, FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply { bottomMargin = dp(32) })
            dialog.setContentView(root)
            dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            dialog.setOnDismissListener { release() }
            dialog.show()
        }

        fun close() {
            release()
            if (dialog.isShowing) dialog.dismiss()
            if (active === this) active = null
        }

        private fun release() {
            val cam = camera ?: return
            camera = null
            try { cam.setPreviewCallback(null); cam.stopPreview() } catch (e: Exception) { /* already stopped */ }
            try { cam.release() } catch (e: Exception) { /* already released */ }
            worker.shutdown()
        }

        private fun fail(message: String) {
            if (!finished.compareAndSet(false, true)) return
            activity.runOnUiThread { close(); onError(message) }
        }

        // ---- camera ----

        override fun onSurfaceTextureAvailable(st: SurfaceTexture, width: Int, height: Int) {
            try {
                val info = Camera.CameraInfo()
                val id = (0 until Camera.getNumberOfCameras()).firstOrNull { Camera.getCameraInfo(it, info); info.facing == Camera.CameraInfo.CAMERA_FACING_BACK } ?: 0
                Camera.getCameraInfo(id, info)
                val cam = Camera.open(id)
                camera = cam
                val params = cam.parameters
                // The biggest picture up to 1920x1080: dense codes need pixels, and ZXing is quick enough at this size.
                val size = params.supportedPreviewSizes.filter { it.width <= 1920 && it.height <= 1080 }.maxByOrNull { it.width * it.height }
                    ?: params.supportedPreviewSizes.first()
                params.setPreviewSize(size.width, size.height)
                if (params.supportedFocusModes?.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE) == true) {
                    params.focusMode = Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE
                }
                cam.parameters = params
                previewW = size.width; previewH = size.height
                val rotation = when (activity.windowManager.defaultDisplay.rotation) {
                    Surface.ROTATION_90 -> 90; Surface.ROTATION_180 -> 180; Surface.ROTATION_270 -> 270; else -> 0
                }
                cam.setDisplayOrientation((info.orientation - rotation + 360) % 360)
                fitPreview(width, height, rotation == 90 || rotation == 270)
                cam.setPreviewTexture(st)
                cam.setPreviewCallback { data, _ -> onFrame(data) }
                cam.startPreview()
            } catch (e: Exception) {
                fail("The camera could not be opened (${e.message ?: "unknown error"}). Paste the long text from the PC instead.")
            }
        }

        /** Keep the picture's proportions (fill the screen, cropping the edges) instead of stretching it. */
        private fun fitPreview(viewW: Int, viewH: Int, landscape: Boolean) {
            val shownW = if (landscape) previewW else previewH
            val shownH = if (landscape) previewH else previewW
            val viewAspect = viewW.toFloat() / viewH
            val picAspect = shownW.toFloat() / shownH
            val m = Matrix()
            if (picAspect > viewAspect) m.setScale(picAspect / viewAspect, 1f, viewW / 2f, viewH / 2f)
            else m.setScale(1f, viewAspect / picAspect, viewW / 2f, viewH / 2f)
            texture.setTransform(m)
        }

        override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, width: Int, height: Int) {}
        override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean = true
        override fun onSurfaceTextureUpdated(st: SurfaceTexture) {}

        // ---- decoding: one frame at a time, the rest are dropped ----

        private fun onFrame(data: ByteArray) {
            if (finished.get() || !busy.compareAndSet(false, true)) return
            val w = previewW
            val h = previewH
            try {
                worker.execute {
                    try {
                        // NV21: the first w*h bytes are the brightness of every pixel, which is all a QR code needs.
                        val source = PlanarYUVLuminanceSource(data, w, h, 0, 0, w, h, false)
                        val text = reader.decode(BinaryBitmap(HybridBinarizer(source)), hints).text
                        if (!text.isNullOrBlank() && finished.compareAndSet(false, true)) {
                            activity.runOnUiThread { close(); onText(text) }
                        }
                    } catch (e: ReaderException) {
                        // no code in this frame: try the next one
                    } catch (e: Exception) {
                        // a damaged frame: ignore
                    } finally {
                        reader.reset()
                        busy.set(false)
                    }
                }
            } catch (e: Exception) {
                busy.set(false)                                   // the worker was shut down while closing
            }
        }
    }

    /** The square that shows where to hold the code. */
    private class Frame(activity: Activity) : View(activity) {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = Ui.dpf(activity, 3); color = Color.WHITE }
        private val box = RectF()
        override fun onDraw(canvas: Canvas) {
            val side = minOf(width, height) * 0.72f
            box.set((width - side) / 2f, (height - side) / 2f, (width + side) / 2f, (height + side) / 2f)
            canvas.drawRoundRect(box, Ui.dpf(context, 20), Ui.dpf(context, 20), paint)
        }
    }
}
