package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Color
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.InputType
import android.view.View
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.util.UUID
import kotlin.concurrent.thread

/**
 * Add + commit + push of a folder, done by the PC (its own git and saved login - the same thing VS Code uses; no terminal needed).
 * Two steps: ask the PC what changed ("git:status"), show it with a commit message box, then tell it to go ("git:run").
 * The PC only accepts folders inside the folders it shares, and never force-pushes.
 */
class GitUi(private val activity: Activity, private val host: FilesHost) {
    private val ui = Handler(Looper.getMainLooper())
    private fun dp(v: Int) = Ui.dp(activity, v)

    fun open(folder: String, commitMessage: String = "Update from phone") {
        if (host.roomId().isEmpty()) { toast("Pair with the PC first."); return }
        val req = newReq()
        val wait = progress("Git: ${folder.trimEnd('\\', '/').substringAfterLast('\\').substringAfterLast('/')}", "Asking the PC what changed…")
        host.sendCommand("git:status:$req:$folder", "git status: $folder") { err ->
            if (err != null) { wait.dismiss(); toast("Not sent: $err"); return@sendCommand }
            await(req, 45_000) { body, problem ->
                wait.dismiss()
                if (body == null) { message("Git", problem ?: "No answer."); return@await }
                if (!body.optBoolean("ok")) { message("Git", body.optString("err", "The PC could not do that.")); return@await }
                showStatus(folder, body, commitMessage)
            }
        }
    }

    // ---------------------------------------------------------------- step 1: what changed + the message box
    private fun showStatus(folder: String, st: JSONObject, suggested: String) {
        val total = st.optInt("total")
        val ahead = st.optInt("ahead")
        val behind = st.optInt("behind")
        val files = st.optJSONArray("files")
        val risky = st.optJSONArray("risky")
        val box = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(8), dp(20), 0) }
        fun line(text: String, color: Int = Ui.text, size: Float = 13f) = TextView(activity).apply {
            this.text = text; textSize = size; setTextColor(color); setPadding(0, dp(2), 0, dp(2))
        }.also { box.addView(it) }
        val up = st.optString("upstream")
        line("Branch  ${st.optString("branch")}" + if (up.isNotEmpty()) "  →  $up" else "  (not on the remote yet)", size = 14f)
        val remote = st.optString("remote")
        if (remote.isNotEmpty()) line("Remote  $remote", Ui.muted, 12f) else line("This repository has no remote called origin, so it can only be committed.", Color.rgb(200, 90, 0))
        if (st.optString("repo").isNotEmpty() && !st.optString("repo").equals(folder.trimEnd('\\', '/'), true))
            line("Only the files in this folder are committed (the repository is ${st.optString("repo")}).", Ui.muted, 12f)
        line(if (total == 0) "No changed files." else "$total changed file${if (total == 1) "" else "s"}:", size = 14f).setPadding(0, dp(8), 0, dp(2))
        if (files != null) for (i in 0 until minOf(files.length(), 8)) {
            val f = files.getJSONObject(i); line("${f.optString("s")}  ${f.optString("f")}", Ui.muted, 12f)
        }
        if (total > 8) line("… and ${total - 8} more", Ui.muted, 12f)
        if (risky != null && risky.length() > 0) {
            val names = (0 until risky.length()).joinToString(", ") { risky.getString(it) }
            line("⚠ Looks like secrets or keys: $names. Check you really want these on the remote.", Color.rgb(200, 40, 40)).setPadding(0, dp(8), 0, dp(2))
        }
        if (ahead > 0) line("$ahead commit${if (ahead == 1) "" else "s"} not pushed yet.", size = 13f)
        if (behind > 0) line("The remote has $behind newer commit${if (behind == 1) "" else "s"}: the push may be rejected until you pull on the PC.", Color.rgb(200, 90, 0))
        val msg = EditText(activity).apply {
            hint = "Commit message"; setText(suggested); setSingleLine(); inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            visibility = if (total > 0) View.VISIBLE else View.GONE
        }
        Ui.styleField(msg)
        box.addView(msg, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(10) })

        val b = AlertDialog.Builder(activity).setTitle("Git: ${folder.trimEnd('\\', '/').substringAfterLast('\\').substringAfterLast('/')}")
            .setView(ScrollView(activity).apply { addView(box) }).setNegativeButton("Cancel", null)
        val canPush = remote.isNotEmpty()
        if (total > 0 && canPush) b.setPositiveButton("Commit & push") { _, _ -> run(folder, "push", msg.text.toString()) }
        else if (total == 0 && canPush && (ahead > 0 || up.isEmpty())) b.setPositiveButton("Push") { _, _ -> run(folder, "pushonly", "") }
        if (total > 0) b.setNeutralButton("Commit only") { _, _ -> run(folder, "commit", msg.text.toString()) }
        b.show()
    }

    // ---------------------------------------------------------------- step 2: do it
    private fun run(folder: String, mode: String, commitMessage: String) {
        val req = newReq()
        val wait = progress("Git", if (mode == "commit") "The PC is committing…" else "The PC is working (add, commit, push). This can take a minute…")
        val m = commitMessage.replace("|", "/")                       // "|" separates the folder from the message in the command
        host.sendCommand("git:run:$req:$mode:$folder|$m", "git $mode: $folder") { err ->
            if (err != null) { wait.dismiss(); toast("Not sent: $err"); return@sendCommand }
            await(req, 240_000) { body, problem ->
                wait.dismiss()
                if (body == null) { message("Git", (problem ?: "No answer.") + " The PC may still be working - check its Activity log."); return@await }
                val steps = body.optJSONArray("steps")
                val text = (0 until (steps?.length() ?: 0)).joinToString("\n") { "• " + steps!!.getString(it) }
                if (body.optBoolean("ok")) message("✓ Done", text.ifEmpty { "Done." }) else message("✖ Not finished", text.ifEmpty { body.optString("err", "Failed.") })
            }
        }
    }

    // ---------------------------------------------------------------- helpers
    private fun newReq() = UUID.randomUUID().toString().replace("-", "").take(10)

    /** Poll the server for the PC's answer to [req] until it arrives or [timeoutMs] passes. onResult runs on the UI thread. */
    private fun await(req: String, timeoutMs: Long, onResult: (JSONObject?, String?) -> Unit) {
        val start = SystemClock.elapsedRealtime()
        thread {
            var body: JSONObject? = null
            var problem: String? = null
            while (body == null && problem == null) {
                try {
                    val t = host.fetchFs(req)
                    if (t.isNotEmpty()) body = JSONObject(t)
                } catch (e: Exception) {
                    if (e.message?.contains("HTTP 404") == true) problem = "The server needs supabase/upgrade_fs.sql (run it once in Supabase)."
                }
                if (body == null && problem == null) {
                    if (SystemClock.elapsedRealtime() - start > timeoutMs) problem = "No answer from the PC - is the app running and online?"
                    else Thread.sleep(1200)
                }
            }
            ui.post { onResult(body, problem) }
        }
    }

    private fun progress(title: String, text: String): AlertDialog =
        AlertDialog.Builder(activity).setTitle(title).setMessage(text).setNegativeButton("Hide", null).show()

    private fun message(title: String, text: String) {
        AlertDialog.Builder(activity).setTitle(title).setMessage(text).setPositiveButton("OK", null).show()
    }

    private fun toast(msg: String) = android.widget.Toast.makeText(activity, msg, android.widget.Toast.LENGTH_SHORT).show()
}
