package com.example.pcremote

import android.app.Activity
import android.app.AlertDialog
import android.content.SharedPreferences
import android.graphics.Color
import android.graphics.Typeface
import android.text.InputType
import android.view.Gravity
import android.view.WindowManager
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

/** A saved block of text. Every "(var)" in [text] is a blank to fill in when the template is used. */
class Template(val name: String, val text: String)

/**
 * Template text rules:
 *  - "(var)"        a blank. Each one gets its own question when you use the template.
 *  - "(var:name)"   a blank with a name (the question shows the name). The same name used twice is asked once and
 *                   filled in everywhere it appears.
 */
object Templates {
    private val VAR = Regex("\\(var(?::([^)]*))?\\)", RegexOption.IGNORE_CASE)

    /** One question in the "fill in" dialog. */
    class Slot(val key: String, val label: String, val context: String)

    private fun nameOf(m: MatchResult): String? = m.groups[1]?.value?.trim()?.takeIf { it.isNotEmpty() }

    fun slots(text: String): List<Slot> {
        val found = LinkedHashMap<String, Pair<String?, String>>()      // key -> (name, the line it appears in)
        var plain = 0
        for (m in VAR.findAll(text)) {
            val name = nameOf(m)
            val key = if (name == null) "#${++plain}" else "n:" + name.lowercase(Locale.ROOT)
            if (found.containsKey(key)) continue
            val start = m.range.first
            val lineStart = text.lastIndexOf('\n', start - 1) + 1
            val lineEnd = text.indexOf('\n', start).let { if (it < 0) text.length else it }
            found[key] = Pair(name, text.substring(lineStart, lineEnd).trim())
        }
        val total = found.size
        var n = 0
        return found.map { (key, v) ->
            n++
            Slot(key, v.first ?: "Variable $n of $total", v.second)
        }
    }

    fun count(text: String): Int = slots(text).size

    /** Put the answers into the text. A blank with no answer given stays as an empty string. */
    fun fill(text: String, values: Map<String, String>): String {
        var plain = 0
        return VAR.replace(text) { m ->
            val name = nameOf(m)
            val key = if (name == null) "#${++plain}" else "n:" + name.lowercase(Locale.ROOT)
            values[key] ?: ""
        }
    }
}

/** Templates are kept in the app's private storage, so they are still there after restarting the app. */
class TemplateStore(private val prefs: SharedPreferences) {
    fun all(): MutableList<Template> {
        val out = mutableListOf<Template>()
        try {
            val a = JSONArray(prefs.getString(KEY, "[]") ?: "[]")
            for (i in 0 until a.length()) {
                val o = a.getJSONObject(i)
                out.add(Template(o.getString("name"), o.getString("text")))
            }
        } catch (e: Exception) {
            // unreadable list: start empty rather than crash
        }
        return out
    }

    fun exists(name: String) = all().any { it.name.equals(name, ignoreCase = true) }

    /** Adds a template, or replaces the one with the same name (in the same place in the list). */
    fun save(t: Template) {
        val list = all()
        val at = list.indexOfFirst { it.name.equals(t.name, ignoreCase = true) }
        if (at >= 0) list[at] = t else list.add(t)
        write(list)
    }

    fun delete(name: String) = write(all().filter { !it.name.equals(name, ignoreCase = true) })

    private fun write(list: List<Template>) {
        val a = JSONArray()
        for (t in list) a.put(JSONObject().put("name", t.name).put("text", t.text))
        prefs.edit().putString(KEY, a.toString()).apply()
    }

    private companion object {
        const val KEY = "templates"
    }
}

/** The dialogs behind the editor's "Templates" and "Save as template" buttons. [input] is the editor's text box. */
class TemplateUi(private val activity: Activity, prefs: SharedPreferences, private val input: EditText) {
    private val store = TemplateStore(prefs)

    private fun dp(v: Int) = (v * activity.resources.displayMetrics.density).toInt()
    private fun toast(msg: String) = Toast.makeText(activity, msg, Toast.LENGTH_LONG).show()

    // ---------------- save what is in the box as a template ----------------

    fun saveCurrent() {
        val text = input.text.toString()
        if (text.isBlank()) { toast("Type the text first. Write (var) wherever a value should be filled in later."); return }
        val n = Templates.count(text)
        val nameBox = EditText(activity).apply {
            hint = "Template name, e.g. Git push"
            setSingleLine(true)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        }
        val holder = LinearLayout(activity).apply { setPadding(dp(20), dp(4), dp(20), 0); orientation = LinearLayout.VERTICAL }
        holder.addView(nameBox, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        val found = when (n) {
            0 -> "No variables in this text (it will paste as it is). Write (var) where a value should be filled in later."
            1 -> "1 variable found."
            else -> "$n variables found."
        }
        val dialog = AlertDialog.Builder(activity)
            .setTitle("Save as template")
            .setMessage(found)
            .setView(holder)
            .setPositiveButton("Save", null)               // set below so a missing name does not close the dialog
            .setNegativeButton("Cancel", null)
            .create()
        dialog.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE)
        dialog.show()
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val name = nameBox.text.toString().trim().take(60)
            when {
                name.isEmpty() -> toast("Give the template a name.")
                store.exists(name) -> {
                    dialog.dismiss()
                    AlertDialog.Builder(activity)
                        .setTitle("Replace \"$name\"?")
                        .setMessage("A template with this name already exists.")
                        .setPositiveButton("Replace") { _, _ -> store.save(Template(name, text)); toast("Template \"$name\" updated.") }
                        .setNegativeButton("Cancel", null)
                        .show()
                }
                else -> { store.save(Template(name, text)); dialog.dismiss(); toast("Template \"$name\" saved.") }
            }
        }
    }

    // ---------------- pick a template ----------------

    fun openList() {
        val items = store.all()
        if (items.isEmpty()) {
            AlertDialog.Builder(activity)
                .setTitle("No templates yet")
                .setMessage(
                    "Type some text in the box and write (var) wherever a value should be filled in later. " +
                        "Then tap Save as template and give it a name.\n\nExample:\n" +
                        "git add -A\ngit commit -m \"(var)\"\ngit push\n\n" +
                        "Tip: (var:commit message) does the same but shows that name when you fill it in."
                )
                .setPositiveButton("OK", null)
                .show()
            return
        }
        val labels = items.map { t ->
            val n = Templates.count(t.text)
            if (n == 0) t.name else t.name + "   (" + n + (if (n == 1) " variable)" else " variables)")
        }
        val list = ListView(activity)
        list.adapter = ArrayAdapter(activity, android.R.layout.simple_list_item_1, labels)
        val dialog = AlertDialog.Builder(activity)
            .setTitle("Templates")
            .setMessage("Tap one to use it. Press and hold for more.")
            .setView(list)
            .setNegativeButton("Close", null)
            .create()
        list.setOnItemClickListener { _, _, pos, _ -> dialog.dismiss(); use(items[pos]) }
        list.setOnItemLongClickListener { _, _, pos, _ -> dialog.dismiss(); more(items[pos]); true }
        dialog.show()
    }

    private fun more(t: Template) {
        AlertDialog.Builder(activity)
            .setTitle(t.name)
            .setItems(arrayOf("Load into the text box (to edit it)", "Delete")) { _, which ->
                if (which == 0) {
                    input.setText(t.text)
                    input.setSelection(input.text.length)
                    toast("Loaded. Edit it, then Save as template with the same name to update it.")
                } else {
                    AlertDialog.Builder(activity)
                        .setTitle("Delete \"${t.name}\"?")
                        .setPositiveButton("Delete") { _, _ -> store.delete(t.name); toast("Deleted.") }
                        .setNegativeButton("Cancel", null)
                        .show()
                }
            }
            .setNegativeButton("Close", null)
            .show()
    }

    // ---------------- use a template: ask for each variable, then paste into the box ----------------

    private fun use(t: Template) {
        val slots = Templates.slots(t.text)
        if (slots.isEmpty()) { insert(t.text); return }
        val form = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(20), dp(4), dp(20), dp(4)) }
        val boxes = LinkedHashMap<String, EditText>()
        val wrap = LinearLayout.LayoutParams.WRAP_CONTENT
        val match = LinearLayout.LayoutParams.MATCH_PARENT
        for (s in slots) {
            form.addView(TextView(activity).apply {
                text = s.label; textSize = 14f; setTypeface(typeface, Typeface.BOLD)
                setPadding(0, dp(10), 0, 0)
            }, LinearLayout.LayoutParams(match, wrap))
            if (s.context.isNotEmpty()) {
                form.addView(TextView(activity).apply {
                    text = s.context; textSize = 12f; setTextColor(Color.GRAY); typeface = Typeface.MONOSPACE
                    maxLines = 3
                }, LinearLayout.LayoutParams(match, wrap))
            }
            val box = EditText(activity).apply {
                hint = "Type the value"
                inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
                gravity = Gravity.TOP or Gravity.START
            }
            boxes[s.key] = box
            form.addView(box, LinearLayout.LayoutParams(match, wrap))
        }
        val scroll = ScrollView(activity).apply { addView(form) }
        val dialog = AlertDialog.Builder(activity)
            .setTitle(t.name)
            .setView(scroll)
            .setPositiveButton("Paste") { _, _ ->
                val values = HashMap<String, String>()
                for ((key, box) in boxes) values[key] = box.text.toString()
                insert(Templates.fill(t.text, values))
            }
            .setNegativeButton("Cancel", null)
            .create()
        dialog.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE)
        dialog.show()
        boxes.values.first().requestFocus()
    }

    /** Put the text into the box where the cursor is (replacing any selected text). */
    private fun insert(text: String) {
        val len = input.text.length
        val a = input.selectionStart.let { if (it < 0) len else it }
        val b = input.selectionEnd.let { if (it < 0) len else it }
        input.text.replace(minOf(a, b), maxOf(a, b), text)
        input.setSelection(minOf(minOf(a, b) + text.length, input.text.length))
        input.requestFocus()
    }
}
