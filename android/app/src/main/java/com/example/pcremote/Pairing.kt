package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Typeface
import android.os.Build
import android.os.SystemClock
import android.text.InputType
import android.util.Base64
import android.view.View
import android.widget.EditText
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec

/**
 * The Pairing section: a username and password (kept only on this phone) protect it, and inside it the phone pairs with a
 * PC by scanning the QR code the PC shows (or pasting the long text under it).
 *
 * How pairing works: the PC makes a one-time token and stores it on the server. The QR code holds the server address,
 * its public key and that token. The phone sends the token to the server (redeem_pair_offer); the server answers with
 * the PC's secret room code ONCE and forgets the token. The room code is what links the phone to that PC from then on.
 */
class PairingUi(
    private val activity: Activity,
    private val prefs: android.content.SharedPreferences,
    private val host: Host,
) {
    interface Host {
        /** The current room code, or "" when not paired. */
        fun room(): String
        /** Use this server and room from now on (and forget the previous PC's screenshots etc. if the room changed). UI thread. */
        fun connect(url: String, key: String, room: String)
        /** Forget the pairing. UI thread. */
        fun unpair()
        fun version(): String
    }

    val view = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private var unlockedAt = 0L                    // SystemClock.elapsedRealtime(), 0 = locked
    private var failures = 0
    private var blockedUntil = 0L
    private var busy = false

    private fun dp(v: Int) = Ui.dp(activity, v)
    private val match = LinearLayout.LayoutParams.MATCH_PARENT
    private val wrap = LinearLayout.LayoutParams.WRAP_CONTENT

    init { render() }

    // ---------------- lock state ----------------

    fun isUnlocked() = unlockedAt != 0L

    fun lock() { unlockedAt = 0L; render() }

    /** Call when the panel is opened or the app comes back to the front: lock again if it was left unlocked too long. */
    fun checkTimeout() {
        if (unlockedAt != 0L && SystemClock.elapsedRealtime() - unlockedAt > UNLOCK_MS) lock()
    }

    fun refresh() = render()

    // ---------------- account (stays on this phone) ----------------

    private fun hasAccount() = !prefs.getString("acct_hash", "").isNullOrEmpty()

    private fun algo(): String = try {
        SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256"); "PBKDF2WithHmacSHA256"
    } catch (e: Exception) { "PBKDF2WithHmacSHA1" }             // Android 7.x has no SHA-256 variant

    private fun derive(pw: String, salt: ByteArray, iters: Int, algo: String): ByteArray =
        SecretKeyFactory.getInstance(algo).generateSecret(PBEKeySpec(pw.toCharArray(), salt, iters, 256)).encoded

    private fun b64(b: ByteArray) = Base64.encodeToString(b, Base64.NO_WRAP)

    /** PBKDF2 is slow on purpose, so it runs off the UI thread. */
    private fun background(work: () -> Unit) { Thread { work() }.start() }

    private fun saveAccount(user: String, pw: String, done: () -> Unit) {
        background {
            val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
            val algo = algo()
            val hash = derive(pw, salt, ITERS, algo)
            activity.runOnUiThread {
                prefs.edit().putString("acct_user", user).putString("acct_salt", b64(salt)).putString("acct_hash", b64(hash))
                    .putInt("acct_iters", ITERS).putString("acct_algo", algo).apply()
                done()
            }
        }
    }

    private fun checkPassword(pw: String, result: (Boolean) -> Unit) {
        val salt = Base64.decode(prefs.getString("acct_salt", "") ?: "", Base64.NO_WRAP)
        val want = Base64.decode(prefs.getString("acct_hash", "") ?: "", Base64.NO_WRAP)
        val iters = prefs.getInt("acct_iters", ITERS)
        val algo = prefs.getString("acct_algo", "PBKDF2WithHmacSHA256") ?: "PBKDF2WithHmacSHA256"
        background {
            val ok = try { MessageDigest.isEqual(derive(pw, salt, iters, algo), want) } catch (e: Exception) { false }
            activity.runOnUiThread { result(ok) }
        }
    }

    private fun problem(user: String, pw: String, again: String): String = when {
        user.trim().length < 2 -> "Pick a username of at least 2 characters."
        pw.length < 6 -> "The password needs at least 6 characters."
        pw != again -> "The two passwords are not the same."
        else -> ""
    }

    // ---------------- building the screen ----------------

    private fun text(t: String, size: Float = 13f, color: Int = Ui.text, medium: Boolean = false) = TextView(activity).apply {
        this.text = t; textSize = size; setTextColor(color)
        if (medium) typeface = Typeface.create("sans-serif-medium", if (size >= 15f) Typeface.BOLD else Typeface.NORMAL)
    }

    private fun field(hint: String, password: Boolean = false, multiline: Boolean = false) = EditText(activity).apply {
        this.hint = hint
        inputType = when {
            password -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            multiline -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            else -> InputType.TYPE_CLASS_TEXT
        }
        if (multiline) minLines = 2
        Ui.styleField(this)
    }

    private fun add(v: View, top: Int = 8) = view.addView(v, LinearLayout.LayoutParams(match, if (v is UiButton) dp(48) else wrap).apply { topMargin = dp(top) })

    /** The three numbered steps from the design (number badge, bold line, muted detail). */
    private fun steps(): LinearLayout {
        val box = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        listOf(
            Triple("Open ${BuildConfig.APP_NAME} on your PC", "Go to its Pairing tab.", 1),
            Triple("Create a pairing code", "A QR code appears on the PC.", 2),
            Triple("Scan it with this phone", "Takes about two seconds.", 3),
        ).forEach { (title, detail, n) ->
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(TextView(activity).apply {
                text = n.toString(); textSize = 14f; gravity = Gravity.CENTER; setTextColor(Ui.onSoft)
                typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
                background = Ui.shape(Ui.soft, Ui.dpf(activity, 16))
            }, LinearLayout.LayoutParams(dp(32), dp(32)))
            val col = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
            col.addView(text(title, 14.5f, medium = true))
            col.addView(text(detail, 12f, Ui.muted))
            row.addView(col, LinearLayout.LayoutParams(0, wrap, 1f).apply { leftMargin = dp(12) })
            box.addView(row, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
        }
        return box
    }

    private fun message(t: String): TextView = text(t, 12f, Ui.danger).also { it.visibility = if (t.isEmpty()) View.GONE else View.VISIBLE }

    private fun render() {
        view.removeAllViews()
        when {
            isUnlocked() -> renderMain()
            hasAccount() -> renderSignIn()
            else -> renderCreate()
        }
    }

    private fun renderCreate() {
        view.addView(text("Create your account", 15f, medium = true))
        add(text("A username and password protect this Pairing section, so only you can pair this phone with a PC. They stay on this phone: nothing is sent anywhere.", 12f, Ui.muted), 4)
        val user = field("Username").also { add(it) }
        val pw = field("Password (at least 6 characters)", password = true).also { add(it) }
        val again = field("Password again", password = true).also { add(it) }
        val msg = message("").also { add(it, 6) }
        add(UiButton(activity, UiKind.PRIMARY).apply {
            text = "Create account"
            setOnClickListener {
                val u = user.text.toString().trim()
                val p = problem(u, pw.text.toString(), again.text.toString())
                if (p.isNotEmpty()) { msg.text = p; msg.visibility = View.VISIBLE; return@setOnClickListener }
                if (busy) return@setOnClickListener
                busy = true; isEnabled = false
                saveAccount(u, pw.text.toString()) { busy = false; unlockedAt = SystemClock.elapsedRealtime(); render() }
            }
        }, 10)
    }

    private fun renderSignIn() {
        view.addView(text("Sign in to pair", 15f, medium = true))
        add(text("Account: ${prefs.getString("acct_user", "")}. Enter your password to open the Pairing section.", 12f, Ui.muted), 4)
        val pw = field("Password", password = true).also { add(it) }
        val msg = message("").also { add(it, 6) }
        val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        val unlock = UiButton(activity, UiKind.PRIMARY).apply { text = "Unlock" }
        unlock.setOnClickListener {
            val wait = blockedUntil - SystemClock.elapsedRealtime()
            if (wait > 0) { msg.text = "Too many wrong passwords. Try again in ${wait / 1000 + 1} seconds."; msg.visibility = View.VISIBLE; return@setOnClickListener }
            if (busy) return@setOnClickListener
            busy = true; unlock.isEnabled = false
            checkPassword(pw.text.toString()) { ok ->
                busy = false; unlock.isEnabled = true
                if (ok) { failures = 0; unlockedAt = SystemClock.elapsedRealtime(); render() }
                else {
                    failures++
                    if (failures >= 5) blockedUntil = SystemClock.elapsedRealtime() + 30_000L * (failures - 4)
                    msg.text = if (failures >= 5) "Wrong password. Wait a little before trying again." else "Wrong password."
                    msg.visibility = View.VISIBLE
                    pw.setText("")
                }
            }
        }
        row.addView(unlock)
        row.addView(UiButton(activity, UiKind.TEXT).apply {
            text = "Forgot password"
            setOnClickListener { confirmReset() }
        }, LinearLayout.LayoutParams(wrap, wrap).apply { leftMargin = dp(8) })
        add(row, 10)
    }

    private fun confirmReset() {
        AlertDialog.Builder(activity)
            .setTitle("Forgot your password?")
            .setMessage("A forgotten password cannot be recovered. You can start again: this removes the account AND unpairs this phone, so you pair it again with a new code from the PC.")
            .setPositiveButton("Start again") { _, _ ->
                prefs.edit().remove("acct_user").remove("acct_salt").remove("acct_hash").remove("acct_iters").remove("acct_algo").apply()
                host.unpair()
                unlockedAt = 0L
                render()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun renderMain() {
        val paired = host.room().isNotEmpty()
        view.addView(text("Pair with your PC", 15f, medium = true))
        add(text(if (paired) "●  Paired · …${host.room().takeLast(4)}" else "●  Not paired yet", 12f, if (paired) Ui.ok else Ui.danger), 2)
        add(steps(), 4)
        val msg = text("", 12f, Ui.danger).also { it.visibility = View.GONE }
        add(UiButton(activity, UiKind.PRIMARY).apply {
            text = "Scan code"
            setOnClickListener {
                QrScan.scan(activity, { redeem(it, msg) }, { show(msg, it, true) })
            }
        }, 10)
        add(text("or paste the long text from the PC:", 12f, Ui.muted), 12)
        val input = field("Pairing text", multiline = true).also { add(it, 4) }
        add(UiButton(activity, UiKind.TONAL).apply {
            text = "Connect"
            setOnClickListener {
                val t = input.text.toString().trim()
                if (t.isEmpty()) show(msg, "Paste the pairing text first.", true) else { redeem(t, msg); input.setText("") }
            }
        }, 8)
        add(msg, 8)
        val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        if (paired) row.addView(UiButton(activity, UiKind.OUTLINE, compact = true).apply {
            text = "Unpair this phone"
            setOnClickListener {
                AlertDialog.Builder(activity).setTitle("Unpair this phone?")
                    .setMessage("The phone stops controlling the PC until you scan a new code.")
                    .setPositiveButton("Unpair") { _, _ -> host.unpair(); render() }
                    .setNegativeButton("Cancel", null).show()
            }
        })
        row.addView(UiButton(activity, UiKind.TEXT, compact = true).apply { text = "Change password"; setOnClickListener { changePassword() } })
        row.addView(UiButton(activity, UiKind.TEXT, compact = true).apply { text = "Lock"; setOnClickListener { lock() } })
        add(row, 12)
        add(text("Signed in as ${prefs.getString("acct_user", "")} · app version ${host.version()}", 11f, Ui.muted), 8)
    }

    private fun show(tv: TextView, t: String, error: Boolean) {
        tv.text = t
        tv.setTextColor(if (error) Ui.danger else Ui.ok)
        tv.visibility = View.VISIBLE
    }

    private fun changePassword() {
        val box = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(8), dp(20), 0) }
        val old = field("Current password", password = true)
        val new1 = field("New password", password = true)
        val new2 = field("New password again", password = true)
        for (f in listOf(old, new1, new2)) box.addView(f, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
        val dlg = AlertDialog.Builder(activity).setTitle("Change password").setView(box)
            .setPositiveButton("Change", null).setNegativeButton("Cancel", null).create()
        dlg.setOnShowListener {
            dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val p = problem(prefs.getString("acct_user", "ok") ?: "ok", new1.text.toString(), new2.text.toString())
                checkPassword(old.text.toString()) { ok ->
                    when {
                        !ok -> old.error = "Wrong password"
                        p.isNotEmpty() -> new1.error = p
                        else -> saveAccount(prefs.getString("acct_user", "") ?: "", new1.text.toString()) { dlg.dismiss() }
                    }
                }
            }
        }
        dlg.show()
    }

    // ---------------- redeeming a pairing code ----------------

    /** Text from the QR code or the paste box: a v0.15 pairing code, or an old "url|key|room" string. */
    private fun redeem(raw: String, msg: TextView) {
        val text = raw.trim()
        if (text.startsWith(PREFIX)) {
            val offer = parseOffer(text)
            if (offer == null) { show(msg, "That pairing code is damaged or incomplete. Make a new one on the PC.", true); return }
            show(msg, "Pairing...", false)
            background {
                val result = try {
                    val rows = JSONArray(call(offer.url, offer.key, "redeem_pair_offer",
                        JSONObject().put("p_token", offer.token).put("p_phone", Build.MODEL.take(60))))
                    if (rows.length() == 0) Result.failure(Exception("USED")) else Result.success(rows.getJSONObject(0).getString("pair_room"))
                } catch (e: Exception) { Result.failure(e) }
                activity.runOnUiThread {
                    val room = result.getOrNull()
                    when {
                        room != null -> { host.connect(offer.url, offer.key, room); render() }
                        result.exceptionOrNull()?.message == "USED" -> show(msg, "That code was already used or has expired (they last 10 minutes). Make a new one on the PC.", true)
                        else -> {
                            val m = result.exceptionOrNull()?.message ?: "unknown error"
                            show(msg, if (m.contains("404")) "The server is missing the pairing functions: run supabase/upgrade_v015.sql in Supabase." else "Could not reach the server ($m).", true)
                        }
                    }
                }
            }
        } else if (text.contains("|") || text.startsWith("pcr1.")) {
            show(msg, "That is from an older version of ${BuildConfig.APP_NAME}. Update the PC app and make a new pairing code.", true)
        } else {
            show(msg, "That is not a ${BuildConfig.APP_NAME} pairing code.", true)
        }
    }

    private class Offer(val url: String, val key: String, val token: String)

    private fun parseOffer(text: String): Offer? = try {
        val body = text.removePrefix(PREFIX)
        val json = JSONObject(String(Base64.decode(body, Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP), Charsets.UTF_8))
        val url = json.getString("u").trimEnd('/')
        val key = json.getString("k")
        val token = json.getString("t")
        if (json.optInt("v") == 1 && url.startsWith("https://") && key.isNotBlank() && token.length in 22..100) Offer(url, key, token) else null
    } catch (e: Exception) { null }

    /** POST to a Supabase function on an explicit server (the phone is not paired yet, so it has no saved address). */
    private fun call(url: String, key: String, fn: String, body: JSONObject): String {
        val conn = URL("$url/rest/v1/rpc/$fn").openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"; conn.connectTimeout = 10000; conn.readTimeout = 15000; conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("apikey", key)
            if (key.startsWith("eyJ")) conn.setRequestProperty("Authorization", "Bearer $key")
            conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            val text = (if (code in 200..299) conn.inputStream else conn.errorStream)?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
            if (code !in 200..299) throw java.io.IOException("HTTP $code: ${text.take(120)}")
            return text
        } finally { conn.disconnect() }
    }

    private companion object {
        const val PREFIX = BuildConfig.PAIR_PREFIX
        const val ITERS = 100_000
        const val UNLOCK_MS = 10 * 60 * 1000L
    }
}
