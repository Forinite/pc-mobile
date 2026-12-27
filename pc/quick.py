"""Quick bar logic that needs no window: turning a flat list of shortcuts into groups with automatic names, and opening them.

The phone has the same grouping code (QuickNames.kt). The two are kept identical by one shared test file
(tests/quick_golden.txt) that both must pass, so the PC and the phone always show the same groups and names.

A shortcut is a dict: {"id", "kind": "url" | "folder" | "terminal", "target", "name"}.
  - url      target = the address, e.g. https://www.github.com/Forinite/pc-mobile/actions
  - folder   target = a folder on the PC
  - terminal target = the folder the terminal opens in ("" = its default)
"name" is empty while the shortcut still has its automatic name; once a person types a name it is theirs and is never changed again.
"""
import os
import re
import shutil
import subprocess
import sys
import webbrowser

IS_WIN = sys.platform == "win32"
MAX_TARGET = 2000
MAX_NAME = 80
KINDS = ("url", "folder", "terminal")


# ---------------------------------------------------------------- links

def normalize_url(text):
    """What a person typed or pasted -> a clean http(s) address, or None. Only http and https are ever accepted
    (never javascript:, file: and the like), and a bare 'github.com/x' gets https:// added."""
    t = (text or "").strip()
    if not t or len(t) > MAX_TARGET or re.search(r"\s", t):
        return None
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://(.*)$", t)
    if m:
        if m.group(1).lower() not in ("http", "https"):
            return None
        scheme, rest = m.group(1).lower(), m.group(2)
    elif re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", t) and not re.match(r"^[^/:]+:\d+(/|$)", t):
        return None                                           # mailto:, javascript:, tel: ...
    else:
        scheme, rest = "https", t
    host = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].rsplit("@", 1)[-1]
    if not host or "." not in host.split(":")[0] and host.split(":")[0].lower() != "localhost":
        return None
    return f"{scheme}://{rest}"


def parse_url(target):
    """(host without 'www.', path segments). Query and #fragment are ignored."""
    rest = target.split("://", 1)[-1]
    rest = rest.split("#", 1)[0].split("?", 1)[0]
    host, _, path = rest.partition("/")
    host = host.rsplit("@", 1)[-1].lower()
    if host.startswith("www."):
        host = host[4:]
    return host, [seg for seg in path.split("/") if seg]


# ---------------------------------------------------------------- paths

def _parts(path):
    return [p for p in re.split(r"[\\/]+", path or "") if p]


def base_name(path):
    p = _parts(path)
    return p[-1] if p else ""


def parent_name(path):
    p = _parts(path)
    return p[-2] if len(p) >= 2 else ""


# ---------------------------------------------------------------- colours (same numbers on the phone)

def fnv1a(text):
    h = 2166136261
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def group_color(key):
    """A steady colour per group: the hue comes from the key, saturation 55%, lightness 42%."""
    hue = (fnv1a(key) % 360) / 360.0
    s, l = 0.55, 0.42
    q = l * (1 + s) if l < 0.5 else l + s - l * s
    p = 2 * l - q

    def chan(t):
        t %= 1.0
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p
    r, g, b = (int(chan(hue + d) * 255 + 0.5) for d in (1 / 3, 0, -1 / 3))
    return f"#{r:02X}{g:02X}{b:02X}"


# ---------------------------------------------------------------- grouping and automatic names

def _dedupe(names):
    """Two shortcuts with the same automatic name get ' 2', ' 3' ... so they can be told apart."""
    seen, out = {}, []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n} {seen[n]}")
    return out


def _with_parents(bases, parents):
    """Folders called the same get their parent folder in brackets: 'src (pc-mobile)'."""
    count = {}
    for b in bases:
        count[b] = count.get(b, 0) + 1
    return [f"{b} ({par})" if count[b] > 1 and par else b for b, par in zip(bases, parents)]


def build_view(items):
    """Flat shortcuts -> groups, in the order things were added. Each group:
    {"key", "title", "icon", "color", "items": [{"id", "kind", "target", "name", "custom"}]}.

    Links are grouped by website (without 'www.'). Inside a website, the part of the address that EVERY link in the group shares
    becomes part of the group's title, and each shortcut's automatic name is what is left after it:
        github.com/Forinite/pc-mobile/actions, .../syncplay/actions, .../stopwatch
        -> group 'github.com/Forinite', names 'pc-mobile actions', 'syncplay actions', 'stopwatch'.
    A lone link has nothing to compare with, so the group is just the website and the name is the rest of the address.
    Add github.com itself later and the shared part shrinks to nothing: the group becomes 'github.com' and the others
    become 'Forinite pc-mobile actions' and so on. Names a person typed are never touched."""
    order, groups = [], {}
    for it in items:
        kind = it.get("kind")
        if kind == "url":
            host, segs = parse_url(it.get("target", ""))
            key = "u:" + host
        elif kind == "folder":
            key = "folders"
        elif kind == "terminal":
            key = "terminal"
        else:
            continue
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(it)

    view = []
    for key in order:
        members = groups[key]
        if key.startswith("u:"):
            host = key[2:]
            segs = [parse_url(m["target"])[1] for m in members]
            common = []
            if len(members) >= 2:
                for parts in zip(*segs):
                    if all(p == parts[0] for p in parts):
                        common.append(parts[0])
                    else:
                        break
            title = host + ("/" + "/".join(common) if common else "")
            auto = []
            for s in segs:
                rel = s[len(common):]
                auto.append(" ".join(rel) if rel else (common[-1] if common else host))
            icon = "letter"
        elif key == "folders":
            title, icon = "Folders", "folder"
            auto = _with_parents([base_name(m["target"]) or m["target"] for m in members], [parent_name(m["target"]) for m in members])
        else:
            title, icon = "Terminal", "terminal"
            auto = _with_parents(["Terminal: " + base_name(m["target"]) if base_name(m["target"]) else "Terminal" for m in members],
                                 [parent_name(m["target"]) for m in members])
        auto = _dedupe(auto)
        rows = []
        for m, a in zip(members, auto):
            custom = (m.get("name") or "").strip()
            rows.append({"id": m["id"], "kind": m["kind"], "target": m["target"], "name": custom or a, "custom": bool(custom)})
        letter = next((c for c in title if c.isalnum()), "?").upper()
        view.append({"key": key, "title": title, "icon": icon, "letter": letter, "color": group_color(key), "items": rows})
    return view


def find_item(items, item_id):
    return next((i for i in items if i.get("id") == item_id), None)


KIND_WORDS = {"url": "url", "link": "url", "web": "url", "site": "url", "website": "url",
              "folder": "folder", "dir": "folder", "directory": "folder", "explorer": "folder",
              "terminal": "terminal", "shell": "terminal", "cmd": "terminal", "console": "terminal"}


def kind_word(word):
    """'link' / 'dir' / 'shell' ... -> url | folder | terminal, or None."""
    return KIND_WORDS.get((word or "").strip().lower())


def resolve(items, ref):
    """What a command named: an id, or a name (the person's own, or the automatic one shown on the bar).
    Order: exact id, exact name, then a name that contains the text - but only if that is unambiguous.
    Returns (item, None) or (None, why)."""
    ref = (ref or "").strip()
    if not ref:
        return None, "say which shortcut (its id or its name); quick:list shows them"
    low = ref.lower()
    for it in items:
        if (it.get("id") or "").lower() == low:
            return it, None
    named = [(row["name"], row["id"]) for g in build_view(items) for row in g["items"]]
    exact = [i for n, i in named if n.lower() == low]
    if len(exact) == 1:
        return find_item(items, exact[0]), None
    if len(exact) > 1:
        return None, f"more than one shortcut is called '{ref}': use its id (quick:list)"
    part = [(n, i) for n, i in named if low in n.lower()]
    if len(part) == 1:
        return find_item(items, part[0][1]), None
    if len(part) > 1:
        return None, "more than one shortcut matches '" + ref + "': " + ", ".join(n for n, _ in part[:6]) + " (use the id from quick:list)"
    return None, f"no shortcut called '{ref}' (quick:list shows them)"


def describe(items):
    """One line per shortcut for quick:list: id | name | kind | target (grouped order, as on the bar)."""
    rows = [r for g in build_view(items) for r in g["items"]]
    if not rows:
        return "The Quick bar is empty."
    return "\n".join(f"{r['id']} | {r['name']} | {r['kind']} | {r['target'] or '(home folder)'}" for r in rows)


def folder_problem(path, allow_empty=False):
    """Why a folder may not be opened by a command (None = fine). Only real, absolute, local folders: no network paths
    (opening \\\\server\\share would make Windows send this PC's sign-in hash to that server), nothing relative."""
    p = (path or "").strip()
    if not p:
        return None if allow_empty else "give the folder's full path"
    if p.startswith("\\\\") or p.startswith("//"):
        return "network paths are not opened (only folders on this PC)"
    if not os.path.isabs(p):
        return "give the folder's full path, e.g. C:\\Users\\me\\project"
    if not os.path.isdir(p):
        return f"that folder does not exist on this PC: {p}"
    return None


def same_target(items, kind, target):
    """An existing shortcut that points at the same thing (so adding it twice does nothing)."""
    key = target.rstrip("/\\").lower() if kind != "url" else target.rstrip("/").lower()
    return next((i for i in items if i.get("kind") == kind and i.get("target", "").rstrip("/\\").lower() == key), None)


# ---------------------------------------------------------------- opening a shortcut on this PC

def open_item(item):
    """Open one shortcut. Returns (ok, text). Links are opened by the default browser; folders in Explorer; a terminal in
    Windows Terminal if it is installed (otherwise a normal command prompt window)."""
    kind, target = item.get("kind"), item.get("target", "")
    if kind == "url":
        url = normalize_url(target)
        if not url:
            return False, "that link is not a valid web address"
        webbrowser.open(url)
        return True, f"Opened {url}"
    if kind == "folder":
        why = folder_problem(target)
        if why:
            return False, why
        if IS_WIN:
            os.startfile(target)                                   # noqa: S606  (a folder the shortcut points at, opened in Explorer)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target])
        return True, f"Opened folder {target}"
    if kind == "terminal":
        cwd = target if target else os.path.expanduser("~")
        why = folder_problem(cwd)
        if why:
            return False, why
        if IS_WIN:
            wt = shutil.which("wt")
            if wt:
                subprocess.Popen([wt, "-d", cwd])
            else:
                subprocess.Popen(["cmd.exe", "/k"], cwd=cwd, creationflags=0x00000010)      # CREATE_NEW_CONSOLE
        else:
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-a", "Terminal", cwd])
            else:
                term = next((t for t in ("x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm") if shutil.which(t)), None)
                if not term:
                    return False, "no terminal program was found"
                subprocess.Popen([term], cwd=cwd, start_new_session=True)
        return True, f"Opened a terminal in {cwd}"
    return False, "unknown shortcut type"
