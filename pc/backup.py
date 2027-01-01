"""Backup file: everything a person typed in themselves (Quick bar shortcuts, zip-update projects, shared folders, extract folders,
AI notes, own AI teammates, changed AI instructions, preferences) in ONE readable JSON file, and a safe way to put it back after a re-install or a lost config.

Rules this module keeps (the tests check them):
  - NO SECRETS: pairing keys/rooms, other PCs' keys, API keys, the MCP token, unlock passwords and account data are never written, and
    are ignored if a (hand-edited) file contains them. Preferences are copied from a fixed allow-list, nothing else.
  - Loading MERGES: what is already there stays; things that are already there (same shortcut, same folder) are not added twice.
  - Loading never trusts the file: wrong types are dropped, sizes are capped, network paths (\\\\server\\x) and relative paths are refused.
  - A load that comes from the PHONE (backup:load) may only restore things that grant nothing: Quick bar shortcuts and AI notes.
    Shared folders, extract folders, update projects, teammates, instructions and preferences (which hold the safety switches) are
    restored from this PC only.

The FULL backup is the same file with one more part, "sealed": the settings files themselves (pairing, API keys, tokens, everything), locked
with a password the owner chooses. Only that part can put the app back exactly as it was. It is saved and loaded in the PC window only, and
never made by the daily copy or from the phone, because nobody is there to give a password.
    key  = scrypt(password, random salt)       text = zlib(json) XOR HMAC-SHA256 key stream       checked with HMAC-SHA256 before it is opened
It replaces the settings instead of merging. That happens at the next start (stage / apply_pending), before anything has read them, and the
files that were there go to <settings>/before_restore first.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import time
import zlib

import crew as crew_mod

FORMAT = "pc-remote-backup"
VERSION = 1
MAX_BYTES = 2_000_000
MAX_QUICK, MAX_PROJECTS, MAX_FOLDERS, MAX_NOTES = 300, 100, 100, 200
KEEP_AUTO = 7
QUICK_KINDS = ("url", "folder", "terminal")
GUIDE_NAMES = ("operator", "reviewer", "planner", "advocate", "recipes", "lessons")
MAX_GUIDE = 60_000
NOTE_KINDS = ("like", "dont", "fact")                      # "task" notes belong to one job and are not worth keeping

# preference name -> checker (returns the cleaned value or raises ValueError). Nothing outside this list is ever saved or restored.
def _bool(v):
    if isinstance(v, bool):
        return v
    raise ValueError
def _int(lo, hi):
    def f(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError
        return max(lo, min(hi, int(v)))
    return f
def _one_of(*opts):
    def f(v):
        if v in opts:
            return v
        raise ValueError
    return f
def _text(n):
    def f(v):
        if isinstance(v, str) and len(v) <= n and "\n" not in v:
            return v
        raise ValueError
    return f

def _models(v):
    if not isinstance(v, dict):
        raise ValueError
    return {k: m for k, m in v.items() if isinstance(k, str) and (k in crew_mod.CORE or crew_mod.ID.match(k)) and isinstance(m, str) and re.match(r"^[\w.:/-]{1,80}$", m)}

SETTINGS = {
    "allow_fs": _bool, "allow_extract": _bool, "allow_git": _bool, "allow_zip": _bool, "allow_fetch": _bool, "allow_rc": _bool,
    "share_clip": _bool, "qbar_on": _bool, "au_watch_on": _bool, "autostart": _bool, "cursor_hide": _bool,
    "ai_enabled": _bool, "ai_phone": _bool, "ai_float": _bool, "ai_show_thoughts": _bool, "ai_memory_write": _bool, "ai_vision": _bool, "ai_team": _bool, "ai_team_every": _bool,
    "ai_team_rounds": _int(1, 10), "ai_team_models": _models, "awake_on": _bool, "awake_screen": _bool, "cursor_on": _bool,
    "ai_mode": _one_of("strict", "normal", "free"), "ai_provider": _one_of("gemini", "ollama"),
    "ai_model": _text(80), "ai_steps": _int(1, 60), "ai_rpm": _int(0, 600),
    "type_delay_ms": _int(0, 1000), "au_wait": _int(0, 3600), "lock_idle": _int(0, 100000),
    "volume": _int(0, 100),
}
# These are on purpose NOT in SETTINGS (listed so a test can prove they never travel): room, key, url, account, phones, rc_targets,
# unlock_keys, mcp_token, ai keys, fs_hidden.


def is_abs_local(p):
    """A full path on this PC: C:\\x or C:/x or /x. Network paths and relative paths are not accepted."""
    if not isinstance(p, str) or not p.strip() or len(p) > 1000 or "\x00" in p:
        return False
    p = p.strip()
    if p.startswith("\\\\") or p.startswith("//"):
        return False
    return bool(re.match(r"^[A-Za-z]:[\\/]", p) or p.startswith("/"))


def _norm(p):
    return os.path.normpath(p.strip().replace("\\", "/")).lower().rstrip("/")


# ---------------------------------------------------------------- making a backup

def make(quick_items=(), projects=(), fs_roots=(), extract_dirs=(), notes=(), cfg=None, app="PC Remote", now=None, crew=(), stats=None, guide=None):
    """The backup as a dict (nothing is written here). Inputs are whatever the app holds; they are cleaned the same way a load cleans them."""
    data = {"format": FORMAT, "version": VERSION, "app": str(app)[:40],
            "created": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now or time.time()))}
    c, _ = clean({"quick": list(quick_items), "projects": list(projects), "fs_roots": list(fs_roots), "extract_dirs": list(extract_dirs),
                  "notes": list(notes), "settings": dict(cfg or {}), "crew": list(crew), "crew_stats": dict(stats or {}), "guide": dict(guide or {})})
    data.update(c)
    return data


def dumps(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- reading one

def parse(text):
    """Text of a backup file -> (dict or None, error). Accepts only this app's own format."""
    if not isinstance(text, str) or not text.strip():
        return None, "the file is empty"
    if len(text) > MAX_BYTES:
        return None, "the file is too big to be a backup"
    try:
        obj = json.loads(text)
    except ValueError:
        return None, "that is not a backup file (it is not valid JSON)"
    if not isinstance(obj, dict) or obj.get("format") != FORMAT:
        return None, "that is not a PC Remote backup file"
    v = obj.get("version")
    if not isinstance(v, int) or v < 1:
        return None, "the backup has no version number"
    if v > VERSION:
        return None, f"this backup was made by a newer version of the app (format {v}); update the app first"
    return obj, None


def _no_secrets(text):
    """Instruction text without anything that looks like a key or a password in it."""
    text = "".join(c for c in (text if isinstance(text, str) else "").replace("\r\n", "\n") if c in "\n\t" or ord(c) >= 32)
    text = re.sub(r"\bAIza[0-9A-Za-z_-]{20,}", "(removed)", text)
    return re.sub(r"(?i)((?:api[_ -]?key|password|passwd|secret|token)\s*[:=]\s*)(?=\S*\d)\S{6,}", r"\1(removed)", text)


def clean(obj):
    """-> (clean dict with only valid, allow-listed content, list of what was skipped and why)."""
    skipped, out = [], {}
    if not isinstance(obj, dict):
        return {}, ["nothing readable"]

    quick, seen = [], set()
    for it in (obj.get("quick") if isinstance(obj.get("quick"), list) else [])[:MAX_QUICK * 2]:
        if not isinstance(it, dict):
            continue
        kind, target, name = it.get("kind"), it.get("target"), it.get("name") or ""
        if kind not in QUICK_KINDS or not isinstance(target, str) or not isinstance(name, str):
            skipped.append("a shortcut with a wrong kind or address"); continue
        target = target.strip()
        if kind == "url":
            if not re.match(r"^https?://\S+$", target, re.I) or len(target) > 2000:
                skipped.append(f"web address not accepted: {target[:60]}"); continue
        elif kind == "folder" and not is_abs_local(target):
            skipped.append(f"folder not accepted: {target[:60]}"); continue
        elif kind == "terminal" and target and not is_abs_local(target):
            skipped.append(f"terminal folder not accepted: {target[:60]}"); continue
        key = (kind, _norm(target) if kind != "url" else target.rstrip("/").lower())
        if key in seen:
            continue
        seen.add(key)
        quick.append({"kind": kind, "target": target, "name": name.strip()[:80]})
    out["quick"] = quick[:MAX_QUICK]

    projects, seen = [], set()
    for p in (obj.get("projects") if isinstance(obj.get("projects"), list) else [])[:MAX_PROJECTS * 2]:
        if not isinstance(p, dict) or not is_abs_local(p.get("folder")):
            if isinstance(p, dict):
                skipped.append(f"project folder not accepted: {str(p.get('folder'))[:60]}")
            continue
        if _norm(p["folder"]) in seen:
            continue
        seen.add(_norm(p["folder"]))
        projects.append({"name": str(p.get("name") or os.path.basename(p["folder"].rstrip("\\/")) or "project")[:80], "folder": p["folder"].strip(),
                         "root": str(p.get("root") or "")[:200], "markers": [str(m)[:200] for m in (p.get("markers") or []) if isinstance(m, str)][:12],
                         "auto": bool(p.get("auto")), "push": bool(p.get("push", True))})
    out["projects"] = projects[:MAX_PROJECTS]

    for key in ("fs_roots", "extract_dirs"):
        lst, seen = [], set()
        for d in (obj.get(key) if isinstance(obj.get(key), list) else [])[:MAX_FOLDERS * 2]:
            if not is_abs_local(d):
                skipped.append(f"folder not accepted: {str(d)[:60]}"); continue
            if _norm(d) not in seen:
                seen.add(_norm(d)); lst.append(d.strip())
        out[key] = lst[:MAX_FOLDERS]

    notes, seen = [], set()
    for m in (obj.get("notes") if isinstance(obj.get("notes"), list) else [])[:MAX_NOTES * 2]:
        if not isinstance(m, dict) or m.get("kind") not in NOTE_KINDS or not isinstance(m.get("text"), str):
            continue
        text = " ".join(m["text"].split())[:240]
        if len(text) < 3 or re.search(r"(api[_ -]?key|password|passwd|secret|token)\s*[:=]", text, re.I) or re.search(r"\bAIza[0-9A-Za-z_-]{20,}", text):
            skipped.append("a note that looked like a secret or was empty"); continue
        k = (m["kind"], text.lower())
        if k not in seen:
            seen.add(k); notes.append({"kind": m["kind"], "text": text})
    out["notes"] = notes[:MAX_NOTES]

    crew, names = [], set()
    for m in (obj.get("crew") if isinstance(obj.get("crew"), list) else [])[:crew_mod.MAX_CREW * 2]:
        c = crew_mod.clean_member(m)
        if c is None or c["name"].lower() in names or any(x["id"] == c["id"] for x in crew):
            skipped.append("a teammate that is not complete"); continue
        names.add(c["name"].lower())
        crew.append(dict(c, text=_no_secrets(m.get("text"))[:crew_mod.MAX_TEXT]))
    out["crew"] = crew[:crew_mod.MAX_CREW]
    out["crew_stats"] = crew_mod.clean_stats(obj.get("crew_stats"))
    raw = obj.get("guide") if isinstance(obj.get("guide"), dict) else {}
    out["guide"] = {k: _no_secrets(raw[k])[:MAX_GUIDE] for k in GUIDE_NAMES if isinstance(raw.get(k), str) and raw[k].strip()}

    st = {}
    raw = obj.get("settings") if isinstance(obj.get("settings"), dict) else {}
    for k, check in SETTINGS.items():
        if k in raw:
            try:
                st[k] = check(raw[k])
            except ValueError:
                skipped.append(f"setting {k} has a wrong value")
    out["settings"] = st
    return out, skipped


# ---------------------------------------------------------------- putting it back (merge)

def merge_quick(existing, incoming):
    """-> list of the incoming shortcuts that are not there yet."""
    have = set()
    for i in existing:
        t = str(i.get("target", ""))
        have.add((i.get("kind"), _norm(t) if i.get("kind") != "url" else t.rstrip("/").lower()))
    new = []
    for i in incoming:
        k = (i["kind"], _norm(i["target"]) if i["kind"] != "url" else i["target"].rstrip("/").lower())
        if k not in have:
            have.add(k); new.append(i)
    return new


def merge_projects(existing, incoming):
    have = {_norm(p.get("folder", "")) for p in existing if isinstance(p, dict) and p.get("folder")}
    new = []
    for p in incoming:
        if _norm(p["folder"]) not in have:
            have.add(_norm(p["folder"])); new.append(p)
    return new


def merge_folders(existing, incoming):
    have = {_norm(d) for d in existing if isinstance(d, str)}
    new = []
    for d in incoming:
        if _norm(d) not in have:
            have.add(_norm(d)); new.append(d)
    return new


def merge_notes(existing, incoming):
    have = {(m.get("kind"), str(m.get("text", "")).lower()) for m in existing}
    return [m for m in incoming if (m["kind"], m["text"].lower()) not in have]


def merge_crew(existing, incoming):
    """Teammates that are not there yet (same id or same name = there)."""
    have = {m["id"] for m in existing} | {m["name"].lower() for m in existing}
    return [m for m in incoming if m["id"] not in have and m["name"].lower() not in have]


def preview(clean_data, existing=None):
    """A short sentence for a confirmation question: how much would be added (not counting what is there already)."""
    ex = existing or {}
    n = {"quick": len(merge_quick(ex.get("quick", []), clean_data.get("quick", []))),
         "projects": len(merge_projects(ex.get("projects", []), clean_data.get("projects", []))),
         "fs_roots": len(merge_folders(ex.get("fs_roots", []), clean_data.get("fs_roots", []))),
         "extract_dirs": len(merge_folders(ex.get("extract_dirs", []), clean_data.get("extract_dirs", []))),
         "notes": len(merge_notes(ex.get("notes", []), clean_data.get("notes", [])))}
    n["crew"] = len(merge_crew(ex.get("crew", []), clean_data.get("crew", [])))
    n["guide"] = sum(1 for k, v in clean_data.get("guide", {}).items() if (ex.get("guide") or {}).get(k, "").strip() != v.strip())
    st = sum(1 for k, v in clean_data.get("settings", {}).items() if (ex.get("settings") or {}).get(k) != v)
    parts = [f"{n['quick']} Quick bar shortcut(s)", f"{n['projects']} update project(s)", f"{n['fs_roots']} shared folder(s)",
             f"{n['extract_dirs']} extract folder(s)", f"{n['notes']} AI note(s)", f"{n['crew']} AI teammate(s)", f"{n['guide']} instruction file(s)", f"{st} changed setting(s)"]
    return "New from this backup: " + ", ".join(parts) + ".", n, st


# ---------------------------------------------------------------- the full backup (locked with a password)

STATE_FILE = re.compile(r"^(config\.json|ai_memory\.json|ai_crew\.json|ai_keys(_(reviewer|planner|advocate|crew_[0-9a-f]{6,12}))?\.json|ai_guide/(index\.json|[a-z0-9_]{1,40}\.md))$")
MIN_PASSWORD = 8
MAX_STATE = 8_000_000
PENDING, BEFORE = "restore_pending", "before_restore"


def state_files(folder):
    """The settings files that make up the state of the app: {relative name: full path}. Screenshots, logs and backups are not part of it."""
    out = {}
    for sub in ("", "ai_guide"):
        d = os.path.join(folder, sub)
        for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            rel = f"{sub}/{n}" if sub else n
            if STATE_FILE.match(rel) and os.path.isfile(os.path.join(d, n)):
                out[rel] = os.path.join(d, n)
    return out


def _keys(password, salt):
    k = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 15, r=8, p=1, maxmem=2 ** 26, dklen=64)
    return k[:32], k[32:]


def _stream(key, data):
    """data XOR key stream. The key is used once only (a new random salt for every file), so a plain counter is enough."""
    pad = b"".join(hmac.digest(key, i.to_bytes(8, "big"), "sha256") for i in range(len(data) // 32 + 1))[:len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(len(data), "big")


def seal(folder, password, app):
    """All settings files, locked -> the "sealed" part of a backup."""
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"the password needs at least {MIN_PASSWORD} characters")
    files = {}
    for rel, path in state_files(folder).items():
        with open(path, "r", encoding="utf-8", newline="") as f:
            files[rel] = f.read()
    raw = zlib.compress(json.dumps({"app": app, "files": files}).encode("utf-8"), 9)
    salt = os.urandom(16)
    enc, mac = _keys(password, salt)
    data = _stream(enc, raw)
    return {"v": 1, "salt": base64.b64encode(salt).decode(), "data": base64.b64encode(data).decode(),
            "check": hmac.new(mac, b"pcr-sealed-1" + salt + data, "sha256").hexdigest()}


def unseal(part, password, app):
    """-> ({relative name: text}, None) or (None, what is wrong). Nothing is written."""
    try:
        if part.get("v") != 1:
            return None, "this full backup was made by a newer version of the app; update the app first"
        salt, data = base64.b64decode(part["salt"], validate=True), base64.b64decode(part["data"], validate=True)
        enc, mac = _keys(password, salt)
        if not hmac.compare_digest(hmac.new(mac, b"pcr-sealed-1" + salt + data, "sha256").hexdigest(), str(part["check"])):
            return None, "wrong password, or the file is damaged"
        z = zlib.decompressobj()
        raw = z.decompress(_stream(enc, data), MAX_STATE)
        if z.unconsumed_tail:
            return None, "the full backup is too big"
        d = json.loads(raw)
        if d["app"] != app:
            return None, f"this full backup belongs to {d['app']}, not to {app}"
        files = {k: v for k, v in d["files"].items() if STATE_FILE.match(k) and isinstance(v, str)}
        if not isinstance(json.loads(files["config.json"]), dict):
            raise ValueError
        return files, None
    except (KeyError, ValueError, TypeError, AttributeError, zlib.error):
        return None, "the full part of this backup cannot be read"


def stage(folder, files):
    """Put the files ready for the next start. The list is written last: without it nothing is applied."""
    p = os.path.join(folder, PENDING)
    shutil.rmtree(p, ignore_errors=True)
    for rel, text in files.items():
        dst = os.path.join(p, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    with open(os.path.join(p, "ready"), "w", encoding="utf-8") as f:
        json.dump(sorted(files), f)


def apply_pending(folder):
    """At app start, before the settings are read. -> True when a full backup was put in place. Safe to repeat when it was interrupted."""
    p, before = os.path.join(folder, PENDING), os.path.join(folder, BEFORE)
    if not os.path.isdir(p):
        return False
    try:
        with open(os.path.join(p, "ready"), encoding="utf-8") as f:
            names = [n for n in json.load(f) if STATE_FILE.match(n)]
    except (OSError, ValueError, TypeError):
        shutil.rmtree(p, ignore_errors=True)
        return False
    if not os.path.exists(os.path.join(p, "saved")):          # (once: a second try must not save a half-restored state over the real one)
        shutil.rmtree(before, ignore_errors=True)
        for rel, path in state_files(folder).items():
            os.makedirs(os.path.dirname(os.path.join(before, rel)), exist_ok=True)
            shutil.copy2(path, os.path.join(before, rel))
        open(os.path.join(p, "saved"), "w").close()
    for rel in names:
        dst = os.path.join(folder, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(p, rel), dst + ".tmp")
        os.replace(dst + ".tmp", dst)
    for rel, path in state_files(folder).items():
        if rel not in names:                                  # made after the backup; a copy is in before_restore
            os.remove(path)
    shutil.rmtree(p, ignore_errors=True)
    return True


# ---------------------------------------------------------------- files

def stamp(now=None):
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now or time.time()))


def safe_name(name):
    """A backup file name (no folders, only letters/digits/space/._-), always ending in .json; None if nothing usable is left."""
    base = os.path.basename(str(name or "").replace("\\", "/")).strip()
    base = re.sub(r"[^\w .-]", "", base).strip(" .")
    if not base:
        return None
    if not base.lower().endswith(".json"):
        base += ".json"
    return base[:80] if len(base) <= 80 else base[:75] + ".json"


def write(folder, data, name=None):
    """Writes the backup into `folder` and returns its path. Never overwrites by accident: a taken name gets -2, -3 ..."""
    os.makedirs(folder, exist_ok=True)
    base = safe_name(name) or f"pc-remote-backup-{stamp()}.json"
    stem = base[:-5]
    path, n = os.path.join(folder, base), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(folder, f"{stem}-{n}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(dumps(data))
    os.replace(tmp, path)
    return path


def listing(folder):
    """[(name, size, mtime)] newest first, only *.json files directly in the folder."""
    try:
        rows = [(e.name, e.stat().st_size, e.stat().st_mtime) for e in os.scandir(folder) if e.is_file() and e.name.lower().endswith(".json")]
    except OSError:
        return []
    return sorted(rows, key=lambda r: -r[2])


def read(folder, name):
    """The text of a backup inside `folder` (only by plain file name: no ..\\, no other folders). -> (text, error)."""
    n = os.path.basename(str(name or "").replace("\\", "/"))
    if not n or n != str(name).strip() or not n.lower().endswith(".json"):
        return None, "give just the file name of a backup in the backup folder (see backup:list)"
    p = os.path.join(folder, n)
    try:
        if os.path.getsize(p) > MAX_BYTES:
            return None, "that file is too big to be a backup"
        with open(p, "r", encoding="utf-8") as f:
            return f.read(), None
    except OSError:
        return None, f"no backup named {n} in the backup folder"


def auto_backup(folder, data, today=None, keep=KEEP_AUTO):
    """One automatic backup per day (auto-YYYYMMDD.json), only if something changed since the last one; the oldest are removed.
    -> path written or None."""
    day = time.strftime("%Y%m%d", time.localtime(today or time.time()))
    path = os.path.join(folder, f"auto-{day}.json")
    body = {k: v for k, v in data.items() if k != "created"}
    try:
        autos = sorted(n for n in os.listdir(folder) if re.match(r"^auto-\d{8}\.json$", n)) if os.path.isdir(folder) else []
        if autos:
            try:
                with open(os.path.join(folder, autos[-1]), "r", encoding="utf-8") as f:
                    last = json.load(f)
                if {k: v for k, v in last.items() if k != "created"} == body:
                    return None
            except (OSError, ValueError):
                pass
        os.makedirs(folder, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(dumps(data))
        os.replace(tmp, path)
        autos = sorted(set(autos) | {os.path.basename(path)})
        for old in autos[:-keep]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
        return path
    except OSError:
        return None
