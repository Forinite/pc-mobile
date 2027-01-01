"""The AI's instructions, kept as plain text files so they can be changed WITHOUT rebuilding or restarting the app.

Folder: <settings folder>/ai_guide/
    operator.md    how the model that gives the commands should work
    reviewer.md    how the model that checks its thinking should judge
    planner.md     how the model that breaks tasks into steps should work
    advocate.md    how the model that speaks for the owner should work
    recipes.md     known-good command sequences for common jobs (all three see it)
    lessons.md     your own additions: one "- " line per lesson (all three see it; never replaced by an update)
    suggested.md   lessons the AI team proposes after a task. NOT used until somebody moves them to lessons.md

The files are read again at the start of every task, so an edit counts from the next question on. A file that is missing or empty
falls back to the text built into the app. A file you edited is never overwritten by a newer app or by "Get latest": a small index
(index.json) remembers the text the app wrote itself, and only a file that still has exactly that text is replaced.

The texts themselves are guide/*.md in the project. guide/publish.py publishes them without an app build.

The approval rules are code (ai.classify / ai.needs_approval). Nothing written here can switch them off."""
import hashlib
import json
import os
import re
import threading
import urllib.request

from guide_texts import TEXTS

LATEST_URL = "https://raw.githubusercontent.com/Forinite/pc-mobile/main/guide/guide.json"
MAX_FILE = 12000            # characters of one file that reach a model
MAX_LESSON = 300
MAX_SUGGESTED = 60

LESSONS = """# Lessons
One line per lesson, starting with "- ". This file is yours: updates never replace it.
"""

DEFAULTS = {**TEXTS, "lessons": LESSONS}
UPDATABLE = ("operator", "reviewer", "planner", "advocate", "recipes")
ROLES = ("operator", "reviewer", "planner", "advocate")


def _digest(text):
    return hashlib.sha256(text.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()


def one_line(text, n=MAX_LESSON):
    return " ".join(str(text or "").split())[:n]


class Guide:
    def __init__(self, folder=None):
        self.folder = folder                    # None = only the built-in texts (tests, or a folder that cannot be written)
        self._lock = threading.RLock()

    def path(self, name):
        return os.path.join(self.folder, name + ".md")

    def _read(self, name):
        if not self.folder:
            return None
        try:
            with open(self.path(name), "r", encoding="utf-8-sig") as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None

    def _write(self, name, text):
        tmp = self.path(name) + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, self.path(name))

    def _index(self):
        try:
            with open(os.path.join(self.folder, "index.json"), "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _apply(self, texts):
        """Write these texts where the file is missing or still exactly as the app wrote it. -> (updated names, kept names)."""
        with self._lock:
            os.makedirs(self.folder, exist_ok=True)
            idx, updated, kept = self._index(), [], []
            for name, text in texts.items():
                have = self._read(name)
                if have is not None and _digest(have) == _digest(text):
                    idx[name] = _digest(text)
                elif have is None or not have.strip() or idx.get(name) == _digest(have):
                    self._write(name, text)
                    idx[name] = _digest(text)
                    updated.append(name)
                else:
                    kept.append(name)
            with open(os.path.join(self.folder, "index.json"), "w", encoding="utf-8") as f:
                json.dump(idx, f)
            return updated, kept

    def install(self, version=""):
        """At app start: put the built-in texts in the folder. A newer app brings newer texts; "Get latest" texts are not rolled back."""
        if not self.folder:
            return [], []
        try:
            with self._lock:
                idx = self._index()
                if idx.get("_app") == version and all(self._read(n) is not None for n in DEFAULTS):
                    return [], []
                res = self._apply(DEFAULTS)
                idx = self._index()
                idx["_app"] = version
                with open(os.path.join(self.folder, "index.json"), "w", encoding="utf-8") as f:
                    json.dump(idx, f)
                return res
        except OSError:
            return [], []

    def text(self, name):
        """What the models get: the file, or the built-in text when it is missing or empty."""
        t = self._read(name)
        return (t if t and t.strip() else DEFAULTS.get(name, "")).strip()[:MAX_FILE]

    def prompt(self, role):
        """The instruction block for one role, read fresh."""
        parts = [self.text(role)] + ([] if role == "advocate" else [self.text("recipes")])      # (the advocate never says how)
        lessons = self.text("lessons")
        if re.search(r"^\s*[-*] \S", lessons, re.M):
            parts.append(lessons)
        return "\n\n".join(p for p in parts if p)

    # ---- your own teammates (crew.py) and the backup
    def write_member(self, mid, text):
        with self._lock:
            os.makedirs(self.folder, exist_ok=True)
            self._write(mid, str(text or "").strip()[:MAX_FILE] + "\n")

    def remove_member(self, mid):
        try:
            os.remove(self.path(mid))
        except OSError:
            pass

    def edited(self):
        """The files that differ from the standard texts: {name: text}."""
        idx, out = self._index() if self.folder else {}, {}
        for name in DEFAULTS:
            t = self._read(name)
            if t and t.strip() and _digest(t) not in (idx.get(name), _digest(DEFAULTS[name])):
                out[name] = t
        return out

    def put_back(self, texts):
        """Texts from a backup. A file you changed here stays; lessons are added line by line. -> names that were restored."""
        mine, done = self.edited(), []
        for name, text in texts.items():
            if name == "lessons":
                have = (self._read(name) or "").lower()
                new = [ln[2:] for ln in text.splitlines() if ln.startswith("- ") and ln[2:].strip().lower() not in have]
                if sum(self.add_lesson(x)[0] for x in new):
                    done.append(name)
            elif name in DEFAULTS and name not in mine and (self._read(name) or "").strip() != text.strip():
                with self._lock:
                    os.makedirs(self.folder, exist_ok=True)
                    self._write(name, text)
                done.append(name)
        return done

    # ---- changing it
    def add_lesson(self, text):
        text = one_line(text)
        if len(text) < 5:
            return False, "the lesson is empty"
        with self._lock:
            have = self._read("lessons") or LESSONS
            if text.lower() in have.lower():
                return True, "That lesson is already there."
            try:
                os.makedirs(self.folder, exist_ok=True)
                self._write("lessons", have.rstrip() + "\n- " + text + "\n")
            except (OSError, TypeError) as e:
                return False, f"could not save the lesson: {e}"
        return True, "Lesson saved. The AI uses it from the next task on."

    def suggest(self, lessons):
        """Lessons the team proposes. Kept apart, because a task's screen content could have influenced them."""
        lessons = [x for x in (one_line(t) for t in lessons or []) if len(x) >= 10]
        if not (self.folder and lessons):
            return 0
        with self._lock:
            old = [ln for ln in (self._read("suggested") or "").splitlines() if ln.startswith("- ")]
            known = "\n".join(old).lower() + (self._read("lessons") or "").lower()
            new = ["- " + x for x in lessons if x.lower() not in known]
            if not new:
                return 0
            try:
                self._write("suggested", "# Suggested by the AI team (not used until moved to lessons.md)\n" + "\n".join((old + new)[-MAX_SUGGESTED:]) + "\n")
            except OSError:
                return 0
            return len(new)

    def update_from_web(self, url=LATEST_URL, fetch=None):
        """"Get latest": newer instruction texts from the project page. Files you edited, and lessons.md, stay as they are."""
        if not self.folder:
            return False, "there is no folder for the instructions"
        try:
            if fetch is not None:
                raw = fetch(url)
            else:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "pc-remote"}), timeout=20) as r:
                    raw = r.read(400_000).decode("utf-8")
            data = json.loads(raw)
            texts = {n: data[n] for n in UPDATABLE if isinstance(data.get(n), str) and 100 <= len(data[n]) <= MAX_FILE}
        except Exception as e:
            return False, f"Could not get the latest instructions: {e}"
        if not texts:
            return False, "The downloaded file holds no usable instructions."
        try:
            updated, kept = self._apply(texts)
        except OSError as e:
            return False, f"Could not save the instructions: {e}"
        msg = ("Updated: " + ", ".join(updated)) if updated else "The instructions are already up to date."
        return True, msg + (". Kept your edited version of: " + ", ".join(kept) if kept else "")

    def summary(self):
        idx = self._index() if self.folder else {}
        out = []
        for n in DEFAULTS:
            t = self._read(n)
            state = "built-in" if t is None or not t.strip() else ("your notes" if n == "lessons" else ("standard" if idx.get(n) == _digest(t) else "edited by you"))
            out.append(f"{n}: {state}, {len(self.text(n))} characters")
        waiting = sum(1 for ln in (self._read("suggested") or "").splitlines() if ln.startswith("- "))
        return "\n".join(out) + f"\nsuggested lessons waiting: {waiting}\nFolder: {self.folder}"
