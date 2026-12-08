package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.content.SharedPreferences
import android.graphics.Typeface
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/** One keyboard shortcut: what the button says, and the keys sent to the PC as "keys:<keys>". */
class Shortcut(val label: String, val keys: String)

/**
 * Keyboard shortcuts for the PC. The phone only sends the text "keys:ctrl+shift+t"; the PC checks it against its own
 * fixed list of keys and presses them (see act_keys in pc_app.py). Built-in groups below, plus your own, which are kept
 * in the app's private storage. Press and hold one of your own to delete it.
 */
class ShortcutsUi(
    private val activity: Activity,
    private val prefs: SharedPreferences,
    private val send: (keys: String, label: String) -> Unit,
) {
    private fun dp(v: Int) = (v * activity.resources.displayMetrics.density).toInt()
    private fun toast(msg: String) = Toast.makeText(activity, msg, Toast.LENGTH_LONG).show()
    private var sheet: AlertDialog? = null

    // ---------------- storage ----------------

    fun custom(): MutableList<Shortcut> {
        val out = mutableListOf<Shortcut>()
        try {
            val a = JSONArray(prefs.getString(KEY, "[]") ?: "[]")
            for (i in 0 until a.length()) {
                val o = a.getJSONObject(i)
                out.add(Shortcut(o.getString("l"), o.getString("k")))
            }
        } catch (e: Exception) {
            // unreadable list: start empty rather than crash
        }
        return out
    }

    private fun write(list: List<Shortcut>) {
        val a = JSONArray()
        for (s in list) a.put(JSONObject().put("l", s.label).put("k", s.keys))
        prefs.edit().putString(KEY, a.toString()).apply()
    }

    // ---------------- the sheet with all the buttons ----------------

    fun open() {
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        val body = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(4), dp(16), dp(8)) }

        fun heading(t: String) = body.addView(TextView(activity).apply {
            text = t; textSize = 12f; setTextColor(Ui.muted); typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setPadding(dp(2), dp(12), 0, dp(4))
        })

        fun grid(items: List<Shortcut>, mine: Boolean) {
            var row: LinearLayout? = null
            items.forEachIndexed { i, s ->
                if (i % COLS == 0) {
                    row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
                    body.addView(row, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(4) })
                }
                val b = UiButton(activity, if (mine) UiKind.TONAL else UiKind.OUTLINE, compact = true).apply {
                    text = s.label
                    contentDescription = "${s.label}: ${pretty(s.keys)}"
                    setOnClickListener { send(s.keys, s.label) }
                    if (mine) setOnLongClickListener { confirmDelete(s); true }
                }
                row!!.addView(b, LinearLayout.LayoutParams(0, dp(40), 1f).apply { setMargins(if (i % COLS == 0) 0 else dp(6), 0, 0, 0) })
            }
            val rest = (COLS - items.size % COLS) % COLS                     // keep the last row's buttons the same width
            repeat(rest) { row?.addView(TextView(activity), LinearLayout.LayoutParams(0, dp(40), 1f).apply { setMargins(dp(6), 0, 0, 0) }) }
        }

        val mine = custom()
        heading(if (mine.isEmpty()) "YOUR SHORTCUTS - none yet" else "YOUR SHORTCUTS  (press and hold one to delete it)")
        if (mine.isNotEmpty()) grid(mine, true)
        body.addView(UiButton(activity, UiKind.PRIMARY, compact = true).apply {
            text = "＋  Add a shortcut"
            setOnClickListener { sheet?.dismiss(); openBuilder() }
        }, LinearLayout.LayoutParams(match, dp(40)).apply { topMargin = dp(6) })
        for ((name, items) in BUILT_IN) { heading(name); grid(items, false) }
        body.addView(TextView(activity).apply {
            text = "They act on whichever window has focus on the PC, so click into it first. Windows itself never lets a program press Ctrl+Alt+Del or Win+L."
            textSize = 11f; setTextColor(Ui.muted); setPadding(dp(2), dp(12), 0, 0)
        })
        val scroll = ScrollView(activity).apply { addView(body) }
        sheet = AlertDialog.Builder(activity).setTitle("Keyboard shortcuts").setView(scroll).setPositiveButton("Close", null).show()
    }

    private fun confirmDelete(s: Shortcut) {
        AlertDialog.Builder(activity)
            .setTitle("Delete \"${s.label}\"?")
            .setMessage(pretty(s.keys))
            .setPositiveButton("Delete") { _, _ ->
                write(custom().filter { !(it.label == s.label && it.keys == s.keys) })
                sheet?.dismiss(); open()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    // ---------------- make your own ----------------

    /** Ctrl / Shift / Alt / Win toggles + a key, or type the whole thing (e.g. "ctrl+k ctrl+c"), + a name for the button. */
    fun openBuilder() {
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        val body = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(8), dp(20), 0) }
        val held = linkedSetOf<String>()
        val keyField = EditText(activity).apply {
            hint = "Key: t, f5, tab, delete, down, ctrl+k ctrl+c …"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            maxLines = 1
        }
        Ui.styleField(keyField)
        val nameField = EditText(activity).apply { hint = "Button name (optional)"; maxLines = 1; inputType = InputType.TYPE_CLASS_TEXT }
        Ui.styleField(nameField)
        val preview = TextView(activity).apply { textSize = 13f; setTextColor(Ui.muted); setPadding(dp(2), dp(10), 0, 0) }

        fun current(): String {
            val typed = keyField.text.toString().trim().lowercase(Locale.ROOT).replace(Regex("\\s+"), " ")
            if (typed.isEmpty()) return ""
            if (typed.contains(' ') || typed.contains('+') || held.isEmpty()) return typed    // typed in full: use as it is
            return (MOD_ORDER.filter { it in held } + typed).joinToString("+")
        }

        fun refresh() {
            val k = current()
            val err = if (k.isEmpty()) null else check(k)
            preview.text = when {
                k.isEmpty() -> "Pick Ctrl / Shift / Alt / Win if needed, then type a key."
                err != null -> "⚠ $err"
                else -> "Sends: ${pretty(k)}"
            }
            preview.setTextColor(if (err != null) Ui.danger else Ui.muted)
        }

        val mods = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        for (m in MOD_ORDER) {
            lateinit var b: UiButton
            fun paint() { b.alpha = if (m in held) 1f else 0.55f; b.text = (if (m in held) "✓ " else "") + m.replaceFirstChar { it.uppercase() } }
            b = UiButton(activity, UiKind.TONAL, compact = true).apply {
                setOnClickListener { if (!held.remove(m)) held.add(m); paint(); refresh() }
            }
            paint()
            mods.addView(b, LinearLayout.LayoutParams(0, dp(38), 1f).apply { setMargins(if (m == MOD_ORDER[0]) 0 else dp(6), 0, 0, 0) })
        }
        body.addView(mods, LinearLayout.LayoutParams(match, wrap))
        body.addView(keyField, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(10) })
        body.addView(nameField, LinearLayout.LayoutParams(match, wrap).apply { topMargin = dp(8) })
        body.addView(preview)
        keyField.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: Editable?) = refresh()
        })
        refresh()

        val dlg = AlertDialog.Builder(activity)
            .setTitle("Add a shortcut")
            .setView(ScrollView(activity).apply { addView(body) })
            .setPositiveButton("Save", null)
            .setNeutralButton("Try it", null)
            .setNegativeButton("Cancel") { _, _ -> open() }
            .show()
        fun valid(): String? {
            val k = current()
            if (k.isEmpty()) { toast("Type a key first."); return null }
            check(k)?.let { toast(it); return null }
            return k
        }
        dlg.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener { valid()?.let { send(it, pretty(it)) } }
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val k = valid() ?: return@setOnClickListener
            val label = nameField.text.toString().trim().ifEmpty { pretty(k) }.take(24)
            val list = custom()
            list.removeAll { it.label.equals(label, ignoreCase = true) }
            list.add(Shortcut(label, k))
            write(list)
            toast("Saved \"$label\"")
            dlg.dismiss()
            open()
        }
    }

    companion object {
        private const val KEY = "shortcuts_custom"
        private const val COLS = 3
        private val MOD_ORDER = listOf("ctrl", "shift", "alt", "win")
        private val ALIASES = mapOf(
            "control" to "ctrl", "ctl" to "ctrl", "cmd" to "win", "super" to "win", "meta" to "win", "windows" to "win",
            "option" to "alt", "return" to "enter", "escape" to "esc", "del" to "delete", "ins" to "insert", "pgup" to "pageup",
            "pgdn" to "pagedown", "bksp" to "backspace", "back" to "backspace", "arrowleft" to "left", "arrowright" to "right",
            "arrowup" to "up", "arrowdown" to "down", "prtsc" to "printscreen", "apps" to "menu", "contextmenu" to "menu",
            "spacebar" to "space", "plus" to "equals", "-" to "minus", "=" to "equals", "," to "comma", "." to "period",
            "/" to "slash", "`" to "backquote", ";" to "semicolon", "'" to "quote", "[" to "bracketleft", "]" to "bracketright",
            "\\" to "backslash", "play" to "playpause", "mute" to "volumemute",
        )
        /** The same key names the PC accepts (KEYS table in pc_app.py); the PC checks again anyway. */
        private val KEYS: Set<String> = buildSet {
            addAll(MOD_ORDER)
            ('a'..'z').forEach { add(it.toString()) }
            ('0'..'9').forEach { add(it.toString()) }
            (1..24).forEach { add("f$it") }
            (0..9).forEach { add("num$it") }
            addAll(listOf("enter", "esc", "tab", "space", "backspace", "delete", "insert", "home", "end", "pageup", "pagedown",
                "left", "up", "right", "down", "printscreen", "capslock", "numlock", "scrolllock", "pause", "menu", "minus",
                "equals", "comma", "period", "slash", "backquote", "semicolon", "quote", "bracketleft", "bracketright", "backslash",
                "nummultiply", "numadd", "numsubtract", "numdecimal", "numdivide", "volumeup", "volumedown", "volumemute",
                "playpause", "nexttrack", "prevtrack", "mediastop", "browserback", "browserforward", "browserrefresh"))
        }

        private fun canon(t: String): String? { val k = ALIASES[t] ?: t; return if (k in KEYS) k else null }

        /** null = fine, otherwise what is wrong (same rules as the PC). */
        fun check(keys: String): String? {
            val chords = keys.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }
            if (chords.isEmpty()) return "Type a key first."
            if (chords.size > 10) return "At most 10 shortcuts in one go."
            for (c0 in chords) {
                val c = c0.substringBefore('*')
                val rep = c0.substringAfter('*', "1").toIntOrNull()
                if (rep == null || rep !in 1..50) return "Repeat must be 1-50 (e.g. down*5)."
                val parts = if (c.endsWith("++")) c.dropLast(2).split('+').filter { it.isNotEmpty() } + "equals" else c.split('+')
                if (parts.any { it.isEmpty() }) return "\"$c0\" is not a complete shortcut."
                val names = parts.map { canon(it) ?: return "Unknown key \"$it\"." }
                if (names.dropLast(1).any { it !in MOD_ORDER }) return "Only Ctrl, Shift, Alt and Win can be held with another key."
            }
            return null
        }

        /** "ctrl+shift+t alt+tab" -> "Ctrl+Shift+T, then Alt+Tab" */
        fun pretty(keys: String): String = keys.trim().split(Regex("\\s+")).joinToString(", then ") { chord ->
            val rep = chord.substringAfter('*', "")
            chord.substringBefore('*').split('+').filter { it.isNotEmpty() }.joinToString("+") { k ->
                val c = canon(k) ?: k
                when {
                    c.length == 1 || Regex("f\\d{1,2}").matches(c) -> c.uppercase(Locale.ROOT)
                    c == "pageup" -> "PgUp"
                    c == "pagedown" -> "PgDn"
                    c == "equals" -> "="
                    c == "minus" -> "-"
                    c == "period" -> "."
                    else -> c.replaceFirstChar { it.uppercase() }
                }
            } + if (rep.isNotEmpty()) " ×$rep" else ""
        }

        val BUILT_IN: List<Pair<String, List<Shortcut>>> = listOf(
            "EDITING" to listOf(
                Shortcut("Undo", "ctrl+z"), Shortcut("Redo", "ctrl+y"), Shortcut("Save", "ctrl+s"),
                Shortcut("Cut", "ctrl+x"), Shortcut("Copy", "ctrl+c"), Shortcut("Paste", "ctrl+v"),
                Shortcut("Select all", "ctrl+a"), Shortcut("Find", "ctrl+f"), Shortcut("Bold", "ctrl+b"),
                Shortcut("Backspace", "backspace"), Shortcut("Delete", "delete"), Shortcut("Tab", "tab"),
            ),
            "TABS AND WINDOWS" to listOf(
                Shortcut("New tab", "ctrl+t"), Shortcut("Close tab", "ctrl+w"), Shortcut("Reopen tab", "ctrl+shift+t"),
                Shortcut("Next tab", "ctrl+tab"), Shortcut("Prev tab", "ctrl+shift+tab"), Shortcut("Refresh", "f5"),
                Shortcut("Switch app", "alt+tab"), Shortcut("Close app", "alt+f4"), Shortcut("Show desktop", "win+d"),
                Shortcut("Maximise", "win+up"), Shortcut("Zoom in", "ctrl+equals"), Shortcut("Zoom out", "ctrl+minus"),
            ),
            "MOVE AROUND" to listOf(
                Shortcut("↑", "up"), Shortcut("↓", "down"), Shortcut("Esc", "esc"),
                Shortcut("←", "left"), Shortcut("→", "right"), Shortcut("Space", "space"),
                Shortcut("Home", "home"), Shortcut("End", "end"), Shortcut("Rename (F2)", "f2"),
                Shortcut("Page up", "pageup"), Shortcut("Page down", "pagedown"), Shortcut("Full screen", "f11"),
            ),
            "WINDOWS" to listOf(
                Shortcut("Start menu", "win"), Shortcut("Run…", "win+r"), Shortcut("Explorer", "win+e"),
                Shortcut("Task Manager", "ctrl+shift+esc"), Shortcut("Snip screen", "win+shift+s"), Shortcut("Settings", "win+i"),
                Shortcut("Play/pause", "playpause"), Shortcut("Next track", "nexttrack"), Shortcut("Emoji", "win+period"),
            ),
        )
    }
}
