package com.example.pcremote

/**
 * Quick bar grouping and automatic names. This is a line-for-line twin of pc/quick.py: the PC and the phone both work out the
 * groups themselves from the same saved list, so they must give identical answers. One shared test file (tests/quick_golden.txt)
 * is run against both. It uses nothing from Android, so it also runs on a plain JVM.
 *
 * How the names work, in short:
 *  - links are grouped by website (no "www.");
 *  - what EVERY link in the group has in common after the site becomes part of the group's title, and each shortcut's automatic
 *    name is what is left:  github.com/Forinite/pc-mobile/actions + .../syncplay/actions + .../stopwatch
 *    -> group "github.com/Forinite", names "pc-mobile actions", "syncplay actions", "stopwatch";
 *  - one lone link has nothing to compare with: the group is the website and the name is the rest of the address;
 *  - a name a person typed is theirs: it is never changed.
 */
data class QuickItem(val id: String, val kind: String, val target: String, val name: String)

data class QuickRow(val id: String, val kind: String, val target: String, val name: String, val custom: Boolean)

/** [icon] is "letter", "folder" or "terminal"; [color] is "#RRGGBB". */
data class QuickGroup(val key: String, val title: String, val icon: String, val letter: String, val color: String, val items: List<QuickRow>)

object QuickNames {
    const val MAX_TARGET = 2000
    private val SCHEME = Regex("^([A-Za-z][A-Za-z0-9+.-]*)://(.*)$")
    private val OTHER_SCHEME = Regex("^[A-Za-z][A-Za-z0-9+.-]*:")
    private val HOST_PORT = Regex("^[^/:]+:\\d+(/|$)")

    /** Typed or pasted text -> a clean http(s) address, or null. Never accepts javascript:, file: and the like. */
    fun normalizeUrl(text: String?): String? {
        val t = (text ?: "").trim()
        if (t.isEmpty() || t.length > MAX_TARGET || t.any { it.isWhitespace() }) return null
        val m = SCHEME.matchEntire(t)
        val scheme: String
        val rest: String
        if (m != null) {
            scheme = m.groupValues[1].lowercase()
            if (scheme != "http" && scheme != "https") return null
            rest = m.groupValues[2]
        } else if (OTHER_SCHEME.containsMatchIn(t) && !HOST_PORT.containsMatchIn(t)) {
            return null
        } else {
            scheme = "https"; rest = t
        }
        val host = rest.substringBefore("/").substringBefore("?").substringBefore("#").substringAfterLast("@")
        val hostName = host.substringBefore(":")
        if (host.isEmpty() || (!hostName.contains(".") && hostName.lowercase() != "localhost")) return null
        return "$scheme://$rest"
    }

    /** (host without "www.", path segments). Query and #fragment are ignored. */
    fun parseUrl(target: String): Pair<String, List<String>> {
        val rest = target.substringAfter("://").substringBefore("#").substringBefore("?")
        var host = rest.substringBefore("/").substringAfterLast("@").lowercase()
        val path = if (rest.contains("/")) rest.substringAfter("/") else ""
        if (host.startsWith("www.")) host = host.substring(4)
        return host to path.split("/").filter { it.isNotEmpty() }
    }

    private fun parts(path: String): List<String> = path.split(Regex("[\\\\/]+")).filter { it.isNotEmpty() }
    fun baseName(path: String): String = parts(path).lastOrNull() ?: ""
    fun parentName(path: String): String = parts(path).let { if (it.size >= 2) it[it.size - 2] else "" }

    fun fnv1a(text: String): Long {
        var h = 2166136261L
        for (b in text.toByteArray(Charsets.UTF_8)) {
            h = h xor (b.toLong() and 0xFF)
            h = (h * 16777619L) and 0xFFFFFFFFL
        }
        return h
    }

    /** A steady colour per group: hue from the key, saturation 55%, lightness 42%. */
    fun groupColor(key: String): String {
        val hue = (fnv1a(key) % 360L).toDouble() / 360.0
        val s = 0.55
        val l = 0.42
        val q = if (l < 0.5) l * (1 + s) else l + s - l * s
        val p = 2 * l - q
        fun chan(t0: Double): Double {
            val t = ((t0 % 1.0) + 1.0) % 1.0
            return when {
                t < 1.0 / 6 -> p + (q - p) * 6 * t
                t < 1.0 / 2 -> q
                t < 2.0 / 3 -> p + (q - p) * (2.0 / 3 - t) * 6
                else -> p
            }
        }
        fun hex(v: Double) = "%02X".format((v * 255 + 0.5).toInt())
        return "#" + hex(chan(hue + 1.0 / 3)) + hex(chan(hue)) + hex(chan(hue - 1.0 / 3))
    }

    private fun dedupe(names: List<String>): List<String> {
        val seen = HashMap<String, Int>()
        return names.map { n ->
            val c = (seen[n] ?: 0) + 1
            seen[n] = c
            if (c == 1) n else "$n $c"
        }
    }

    private fun withParents(bases: List<String>, parents: List<String>): List<String> {
        val count = HashMap<String, Int>()
        for (b in bases) count[b] = (count[b] ?: 0) + 1
        return bases.indices.map { i -> if ((count[bases[i]] ?: 0) > 1 && parents[i].isNotEmpty()) "${bases[i]} (${parents[i]})" else bases[i] }
    }

    fun buildView(items: List<QuickItem>): List<QuickGroup> {
        val groups = LinkedHashMap<String, MutableList<QuickItem>>()
        for (it in items) {
            val key = when (it.kind) {
                "url" -> "u:" + parseUrl(it.target).first
                "folder" -> "folders"
                "terminal" -> "terminal"
                else -> continue
            }
            groups.getOrPut(key) { mutableListOf() }.add(it)
        }
        val view = ArrayList<QuickGroup>()
        for ((key, members) in groups) {
            val title: String
            val icon: String
            val auto: List<String>
            if (key.startsWith("u:")) {
                val host = key.substring(2)
                val segs = members.map { parseUrl(it.target).second }
                val common = ArrayList<String>()
                if (members.size >= 2) {
                    var i = 0
                    while (segs.all { i < it.size } && segs.all { s -> s[i] == segs[0][i] }) { common.add(segs[0][i]); i++ }
                }
                title = host + if (common.isNotEmpty()) "/" + common.joinToString("/") else ""
                auto = segs.map { s ->
                    val rel = s.drop(common.size)
                    if (rel.isNotEmpty()) rel.joinToString(" ") else (common.lastOrNull() ?: host)
                }
                icon = "letter"
            } else if (key == "folders") {
                title = "Folders"; icon = "folder"
                auto = withParents(members.map { baseName(it.target).ifEmpty { it.target } }, members.map { parentName(it.target) })
            } else {
                title = "Terminal"; icon = "terminal"
                auto = withParents(members.map { if (baseName(it.target).isNotEmpty()) "Terminal: " + baseName(it.target) else "Terminal" },
                    members.map { parentName(it.target) })
            }
            val names = dedupe(auto)
            val rows = members.indices.map { i ->
                val custom = members[i].name.trim()
                QuickRow(members[i].id, members[i].kind, members[i].target, custom.ifEmpty { names[i] }, custom.isNotEmpty())
            }
            val letter = (title.firstOrNull { it.isLetterOrDigit() } ?: '?').uppercaseChar().toString()
            view.add(QuickGroup(key, title, icon, letter, groupColor(key), rows))
        }
        return view
    }
}
