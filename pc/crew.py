"""Your own teammates: extra AI models next to the four built-in ones (team.py), each with a name, a purpose, instructions and keys.

A teammate has one or more abilities. They decide when it is asked:
    advise   before the work starts: gives the operator advice from its own field        (1 request per task)
    vote     before every step that changes something: agrees or objects, as the reviewer does  (1 request per checked step)
    final    at the end: checks the result; the advocate hears it and decides             (1 request per finish)
It can never give a command, approve one, or change the approval rules: those stay with the operator, the owner and ai.classify.

Kept in  <settings>/ai_crew.json           name, look, purpose, abilities, on/off, and what every member did (also the built-in four)
         <settings>/ai_guide/<id>.md       its instructions, a plain text file like the others, read again for every task
         <settings>/ai_keys_<id>.json      its own keys (ai.KeyPool); without keys it uses the operator's
Pure logic, no window. The window is crewwin.py."""
import json
import math
import os
import re
import threading

ID = re.compile(r"^crew_[0-9a-f]{6,12}$")             # it becomes part of file names, so nothing else is accepted
CORE = ("operator", "reviewer", "planner", "advocate")
MAX_CREW = 8
MAX_NAME, MAX_PURPOSE, MAX_TEXT = 18, 300, 12000
POWERS = ("advise", "vote", "final")
ICONS = "\u2605\u265E\u265C\u2696\u2602\u2693\u26A1\u2600\u2744\u2618\u273F\u266B\u2708\u2615\u270E\u2692\u2624\u262F"     # plain symbols: every system draws them
COLORS = ("#38BDF8", "#A78BFA", "#F472B6", "#FB7185", "#FBBF24", "#34D399", "#2DD4BF", "#F97316")
RANKS = ((1, "Rookie"), (3, "Regular"), (6, "Skilled"), (10, "Veteran"), (15, "Ace"), (25, "Legend"))

# Starting points in the recruit window. Everything in them can be changed.
TEMPLATES = (
    {"key": "guard", "title": "Safety guard", "icon": "\u265C", "color": "#FB7185", "powers": ["vote"], "names": ("Bastion", "Aegis", "Warden"),
     "purpose": "Stops steps that delete, overwrite or send something you did not ask for.",
     "text": "Look only at the harm a step could do.\n\n- Object when it deletes, overwrites, closes unsaved work, sends or publishes something the owner did not ask for.\n"
             "- Object when the wrong window is in front and the keys would land there.\n- Agree with everything else, even if you would do it another way.\n- When you object, name the exact thing that would be lost."},
    {"key": "proof", "title": "Proofreader", "icon": "\u270E", "color": "#38BDF8", "powers": ["vote", "final"], "names": ("Quill", "Comma", "Inkwell"),
     "purpose": "Checks every text that is typed or sent for spelling, tone and names.",
     "text": "Look only at the words.\n\n- Check typed or pasted text for spelling, grammar, a fitting tone and the right names.\n- Object only to a real mistake, and give the corrected text.\n"
             "- Do not object to a matter of taste.\n- Agree with every step that types nothing.\n- At the end, read the text on the screen once more."},
    {"key": "scout", "title": "Scout", "icon": "\u2708", "color": "#FBBF24", "powers": ["advise"], "names": ("Ranger", "Compass", "Swift"),
     "purpose": "Finds the shortest reliable way before the work starts.",
     "text": "Before the work starts, say in a few lines:\n\n- the shortest reliable way to get there with the commands that exist\n- the one thing that most often goes wrong with this kind of task\n"
             "- what to look at first\n\nIf the task is simple, say so in one line."},
    {"key": "privacy", "title": "Privacy keeper", "icon": "\u2602", "color": "#A78BFA", "powers": ["vote"], "names": ("Veil", "Cipher", "Hush"),
     "purpose": "Keeps passwords, private messages and money details from being shown, copied or sent.",
     "text": "Look only at private data.\n\n- Object when a step copies, types, sends or uploads a password, key, bank detail, address or private message that the task does not need.\n"
             "- Object when private data would go to the wrong person or a public place.\n- Never repeat the private data in your answer.\n- Agree with everything else."},
    {"key": "inspector", "title": "Quality inspector", "icon": "\u2696", "color": "#34D399", "powers": ["final"], "names": ("Gauge", "Verity", "Benchmark"),
     "purpose": "Looks at the finished work with fresh eyes and points out what is still wrong.",
     "text": "Look only at the finished result.\n\n- Compare it with what the owner asked for, point by point.\n- Accept it only when you can see each point in the results or the picture.\n"
             "- When something is missing, name it exactly.\n- Do not ask for extras the owner did not ask for."},
    {"key": "blank", "title": "From scratch", "icon": "\u2605", "color": "#2DD4BF", "powers": ["vote"], "names": ("Nova", "Echo", "Atlas"), "purpose": "", "text": ""},
)


def one_line(v, n):
    return "".join(c for c in " ".join(str(v or "").split()) if c.isprintable())[:n].strip()


def clean_member(m):
    """A member from a file or the window -> a safe one, or None. Never trusts ids, colours or sizes."""
    if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not ID.match(m["id"]):
        return None
    name = one_line(m.get("name"), MAX_NAME)
    powers = [p for p in POWERS if p in (m.get("powers") if isinstance(m.get("powers"), list) else [])]
    if not name or not powers:
        return None
    icon, color = m.get("icon"), m.get("color")
    return {"id": m["id"], "name": name, "purpose": one_line(m.get("purpose"), MAX_PURPOSE), "powers": powers,
            "icon": icon if isinstance(icon, str) and len(icon) == 1 and icon in ICONS else ICONS[0], "color": color if color in COLORS else COLORS[0], "on": m.get("on") is not False}


def clean_stats(raw):
    out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else ()):
        if (k in CORE or (isinstance(k, str) and ID.match(k))) and isinstance(v, dict):
            out[k] = {f: max(0, min(10 ** 7, v[f])) if isinstance(v.get(f), int) and not isinstance(v.get(f), bool) else 0 for f in ("checks", "catches")}
    return out


def level(stat):
    """-> (level, rank, progress to the next level 0..1). A check gives 1 point, a problem found 3. Only for show: it changes nothing in the team."""
    xp = (stat or {}).get("checks", 0) + 3 * (stat or {}).get("catches", 0)
    lv = 1 + math.isqrt(xp // 5)
    lo, hi = 5 * (lv - 1) ** 2, 5 * lv ** 2
    return lv, [r for need, r in RANKS if lv >= need][-1], (xp - lo) / (hi - lo)


class Crew:
    def __init__(self, path=None):
        self.path, self.members, self.stats = path, [], {}
        self._lock = threading.RLock()
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.load(json.load(f))
        except (OSError, ValueError, TypeError):
            pass

    def load(self, d):
        d = d if isinstance(d, dict) else {}
        for m in d.get("members") if isinstance(d.get("members"), list) else []:
            m = clean_member(m)
            if m and len(self.members) < MAX_CREW and not self.get(m["id"]) and not self.name_taken(m["name"]):
                self.members.append(m)
        self.stats = clean_stats(d.get("stats"))

    def _save(self):
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"members": self.members, "stats": self.stats}, f, ensure_ascii=False, indent=1)
        os.replace(self.path + ".tmp", self.path)

    def get(self, mid):
        return next((m for m in self.members if m["id"] == mid), None)

    def active(self):
        with self._lock:
            return [dict(m) for m in self.members if m["on"]]

    def name_taken(self, name, but=None):
        n = one_line(name, MAX_NAME).lower()
        return n in CORE + ("owner", "ai") or any(m["name"].lower() == n and m["id"] != but for m in self.members)

    def put(self, m):
        """Add a member (no id) or change one (its id). -> (member or None, message)."""
        with self._lock:
            old = self.get(m.get("id"))
            if not old and len(self.members) >= MAX_CREW:
                return None, f"The team is full ({MAX_CREW} teammates)."
            new = clean_member(dict(m, id=m.get("id") or "crew_" + os.urandom(4).hex()))
            if new is None:
                return None, "A teammate needs a name and at least one ability."
            if self.name_taken(new["name"], new["id"]):
                return None, f"The name {new['name']} is taken."
            before = list(self.members)
            if old:
                self.members[self.members.index(old)] = new
            else:
                self.members.append(new)
            try:
                self._save()
            except OSError as e:
                self.members = before
                return None, f"Could not save: {e}"
            return new, "Saved."

    def remove(self, mid):
        with self._lock:
            self.members = [m for m in self.members if m["id"] != mid]
            self.stats.pop(mid, None)
            self._save()

    def record(self, counts):
        """Add what the members did in one task: {id: {"checks": n, "catches": n}}."""
        with self._lock:
            for k, v in clean_stats(counts).items():
                s = self.stats.setdefault(k, {"checks": 0, "catches": 0})
                for f in s:
                    s[f] += v[f]
            try:
                self._save()
            except OSError:
                pass
