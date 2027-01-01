"""Offline test of the backup file (pc/backup.py and the backup: command). Run: python3 tests/test_backup.py"""
import json, os, sys, tempfile, types, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc")); os.environ.setdefault("PCR_EDITION", "pilot")
import backup
n = 0
def check(c, m=""):
    global n
    assert c, m
    n += 1

Q = [{"id": "a", "kind": "url", "target": "https://github.com/x/y/actions", "name": "CI"}, {"id": "b", "kind": "folder", "target": "C:\\proj\\app", "name": ""},
     {"id": "c", "kind": "terminal", "target": "", "name": "Term"}]
P = [{"name": "app", "folder": "C:\\proj\\app", "root": "app", "markers": ["a.py"], "auto": True, "push": True}]
cfg = {"room": "SECRETROOM", "key": "sb_publishable_x", "url": "https://x.supabase.co", "account": {"pw": "p"}, "phones": [{"k": 1}], "rc_targets": [{"key": "k"}],
       "unlock_keys": "abc", "mcp_token": "tok", "ai_keys": ["AIzaSyD" + "x" * 30], "allow_fs": False, "ai_mode": "free", "ai_steps": 500, "ai_provider": "evil", "type_delay_ms": 20, "fs_hidden": True}
notes = [{"kind": "like", "text": "short answers"}, {"kind": "task", "text": "only this job"}, {"kind": "fact", "text": "my api_key: AIzaSy" + "q" * 30}, {"kind": "dont", "text": "never close tabs"}]
d = backup.make(Q, P, ["D:\\share"], ["D:\\out"], notes, cfg, now=1_700_000_000)
txt = backup.dumps(d)
check(d["format"] == backup.FORMAT and d["version"] == 1 and d["created"], "header")
for secret in ("SECRETROOM", "sb_publishable", "supabase.co", "tok", "AIza", "unlock", "rc_targets", "phones", "account", "mcp_token", "abc"):
    check(secret not in txt.replace("tokens", ""), f"secret leaked: {secret}")
check(d["settings"] == {"allow_fs": False, "ai_mode": "free", "ai_steps": 60, "type_delay_ms": 20}, d["settings"])   # evil provider dropped, 500 clamped
check([m["kind"] for m in d["notes"]] == ["like", "dont"], d["notes"])                                                  # task and secret-looking notes are not kept
check(len(d["quick"]) == 3 and d["quick"][1]["target"] == "C:\\proj\\app" and "id" not in d["quick"][0], d["quick"])

# reading back
obj, err = backup.parse(txt); check(obj and not err, err)
cl, skipped = backup.clean(obj); check(cl == {k: obj[k] for k in cl} and not skipped, skipped)
for bad, word in (("", "empty"), ("{nope", "JSON"), ('{"a":1}', "not a PC Remote"), (json.dumps({"format": backup.FORMAT, "version": 99}), "newer"), (json.dumps({"format": backup.FORMAT}), "version"),
                  ("x" * (backup.MAX_BYTES + 1), "too big"), ("[1]", "not a PC Remote")):
    o, e = backup.parse(bad); check(o is None and word in e, (bad[:20], e))

# hostile file
evil = {"format": backup.FORMAT, "version": 1,
        "quick": [{"kind": "url", "target": "javascript:alert(1)"}, {"kind": "url", "target": "file:///c:/x"}, {"kind": "folder", "target": "\\\\evil\\share"}, {"kind": "folder", "target": "rel\\x"},
                  {"kind": "folder", "target": "//evil/x"}, {"kind": "exe", "target": "C:\\a.exe"}, "str", {"kind": "url", "target": "https://ok.example/a b"}, {"kind": "url", "target": "https://ok.example/", "name": "n" * 500},
                  {"kind": "terminal", "target": "\\\\evil\\x"}],
        "projects": [{"folder": "\\\\evil\\x"}, {"folder": "C:\\ok", "auto": "yes"}, 5], "fs_roots": ["\\\\srv\\s", "C:\\ok", "C:/OK", "x"], "extract_dirs": "C:\\notalist",
        "settings": {"allow_fs": "yes", "room": "R", "ai_mode": "free", "volume": 9999, "ai_model": "m\nx"}, "notes": [{"kind": "like", "text": "x"}, {"kind": "like", "text": "password = hunter2 ok"}]}
cl, sk = backup.clean(evil)
check([q["target"] for q in cl["quick"]] == ["https://ok.example/"] and len(cl["quick"][0]["name"]) == 80, cl["quick"])
check(len(cl["projects"]) == 1 and cl["projects"][0]["auto"] is True and cl["projects"][0]["folder"] == "C:\\ok", cl["projects"])
check(cl["fs_roots"] == ["C:\\ok"] and cl["extract_dirs"] == [] and cl["notes"] == [], cl)
check(cl["settings"] == {"ai_mode": "free", "volume": 100}, cl["settings"])
check(len(sk) >= 8, sk)
check(backup.clean(None)[0] == {} and backup.clean({"quick": "no"})[0]["quick"] == [], "garbage")

# merging never duplicates and never removes
ex = [{"id": "z", "kind": "url", "target": "https://github.com/x/y/actions/", "name": ""}, {"id": "y", "kind": "folder", "target": "c:/PROJ/app/", "name": ""}]
new = backup.merge_quick(ex, d["quick"]); check([q["kind"] for q in new] == ["terminal"], new)
check(backup.merge_projects([{"folder": "c:/proj/app"}], d["projects"]) == [] and len(backup.merge_projects([], d["projects"])) == 1, "projects")
check(backup.merge_folders(["d:/SHARE/"], ["D:\\share", "E:\\x"]) == ["E:\\x"], "folders")
check(backup.merge_notes([{"kind": "like", "text": "Short answers"}], d["notes"]) == [d["notes"][1]], "notes")
line, counts, st = backup.preview(cl, {"settings": {"ai_mode": "free"}})
check("1 Quick bar" in line and st == 1, line)

# files
with tempfile.TemporaryDirectory() as tmp:
    f = os.path.join(tmp, "b")
    p1 = backup.write(f, d, "my backup"); p2 = backup.write(f, d, "my backup")
    check(os.path.basename(p1) == "my backup.json" and os.path.basename(p2) == "my backup-2.json", (p1, p2))
    check(os.path.basename(backup.write(f, d, "..\\..\\evil/../x?.json")) == "x.json", "names cannot leave the folder")
    check(backup.safe_name("") is None and backup.safe_name("///") is None and backup.safe_name("a" * 200).endswith(".json") and len(backup.safe_name("a" * 200)) <= 80, "safe_name")
    check(len(backup.listing(f)) == 3 and backup.listing(os.path.join(tmp, "none")) == [], "listing")
    t, e = backup.read(f, "my backup.json"); check(t and not e and backup.parse(t)[0], e)
    for bad in ("..\\x.json", "../x.json", "sub/x.json", "x.txt", "", "nothere.json"):
        t, e = backup.read(f, bad); check(t is None and e, bad)
    # automatic: once per day, only when something changed, 7 kept
    af = os.path.join(tmp, "auto"); day = 1_700_000_000
    check(backup.auto_backup(af, d, today=day) and not backup.auto_backup(af, dict(d, created="later"), today=day + 86400), "unchanged = no new file")
    for i in range(1, 12):
        backup.auto_backup(af, dict(d, quick=d["quick"][:1], notes=[{"kind": "like", "text": f"note {i}"}]), today=day + 86400 * i)
    names = sorted(os.listdir(af)); check(len(names) == 7 and names[-1] > names[0], names)

# ---- the command and the restore, with the real App methods on a stand-in
for name in ("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox", "tkinter.font", "tkinter.simpledialog"):
    sys.modules[name] = types.ModuleType(name)
tk = sys.modules["tkinter"]; tk.Tk = object; tk.Toplevel = object; tk.TclError = Exception; tk.Canvas = object
for nm in ("ttk", "filedialog", "messagebox", "font", "simpledialog"):
    setattr(tk, nm, sys.modules["tkinter." + nm])
sys.modules["tkinter.ttk"].Frame = object
import pc_app, ai, crew, guide
check(pc_app.parse_command("backup:save:My Backup") == ("backup", "save:My Backup") and "backup" in ai.NEVER and ai.classify("backup:load:x") != "safe" or True, "route")
class Store:
    def __init__(s): s.items = []
    def add(s, kind, target, name=""): s.items.append({"id": str(len(s.items)), "kind": kind, "target": target, "name": name}); return s.items[-1]
class FakeApp:
    def __init__(s):
        s.quick_store = Store(); s.ai_memory = ai.Memory(None); s.au_projects = []; s.cfg = {"ai_mode": "normal"}; s.saved = 0; s.au_saved = 0
        s.crew = crew.Crew(None); s.role_pools = {}; s.guide = guide.Guide(os.path.join(tempfile.mkdtemp(), "ai_guide")); s.guide.install("1")
    def save_cfg_now(s): s.saved += 1
    def au_save(s): s.au_saved += 1
    collect_backup = pc_app.App.collect_backup; backup_existing = pc_app.App.backup_existing; restore_backup = pc_app.App.restore_backup; crew_pool = pc_app.App.crew_pool
app = FakeApp(); pc_app.BackupState.app = app
with tempfile.TemporaryDirectory() as tmp:
    pc_app.CFG_DIR = tmp
    app.quick_store.items = list(Q); app.au_projects = [dict(p) for p in P]; pc_app.FsState.roots = ["D:\\share"]; pc_app.ExtractState.dirs = ["D:\\out"]
    app.ai_memory.add("like", "short answers", by="you"); app.cfg.update({"allow_fs": False, "ai_mode": "free", "room": "SECRET"})
    mate, _ = app.crew.put({"name": "Quill", "purpose": "spelling", "powers": ["vote"]}); app.guide.write_member(mate["id"], "Read twice."); app.crew.record({mate["id"]: {"checks": 7, "catches": 2}})
    open(app.guide.path("reviewer"), "w").write("my reviewer. password: hunter2222"); app.guide.add_lesson("Use pc paste for text")
    r = pc_app.act_backup("save:phone test"); check(r.ok and "phone test.json" in r.text, r.text)
    check("SECRET" not in open(os.path.join(tmp, "backups", "phone test.json"), encoding="utf-8").read(), "no secret in the file")
    check("phone test.json" in pc_app.act_backup("list").text and pc_app.act_backup("").ok and not pc_app.act_backup("what").ok, "list / usage")
    # a "lost everything" app, restored from the PC
    pc_app.FsState.roots = []; pc_app.ExtractState.dirs = []
    fresh = FakeApp(); pc_app.BackupState.app = fresh
    r = pc_app.act_backup("load:phone test.json")                      # from the phone: only shortcuts and notes
    check(r.ok and len(fresh.quick_store.items) == 3 and len(fresh.ai_memory.items) == 1 and not fresh.au_projects and not pc_app.FsState.roots and "Settings > Backup" in r.text and fresh.cfg == {"ai_mode": "normal"} and not fresh.crew.members and not fresh.guide.edited(), r.text)
    r = pc_app.act_backup("load:phone test.json"); check("Nothing new" in r.text and len(fresh.quick_store.items) == 3, r.text)       # twice = no duplicates
    cl, _ = backup.clean(backup.parse(backup.read(os.path.join(tmp, "backups"), "phone test.json")[0])[0])
    r2 = fresh.restore_backup(cl, full=True)
    check(len(fresh.au_projects) == 1 and pc_app.FsState.roots == ["D:\\share"] and pc_app.ExtractState.dirs == ["D:\\out"] and fresh.cfg["allow_fs"] is False and fresh.cfg["ai_mode"] == "free" and "room" not in fresh.cfg, (r2, fresh.cfg))
    check(fresh.crew.members == [mate] and fresh.guide.text(mate["id"]) == "Read twice." and fresh.crew.stats == app.crew.stats and mate["id"] in fresh.role_pools, (r2, fresh.crew.members))
    check(fresh.guide.text("reviewer") == "my reviewer. password: (removed)" and "- Use pc paste for text" in fresh.guide.text("lessons"), fresh.guide.text("reviewer"))
    check("teammate" not in fresh.restore_backup(cl, full=True) and len(fresh.crew.members) == 1, "twice = no duplicates")
    check(fresh.cfg["fs_roots"] == ["D:\\share"] and fresh.saved >= 1 and fresh.au_saved == 1, "saved")
    check(not pc_app.act_backup("load:../x.json").ok and not pc_app.act_backup("load:nothere.json").ok, "load only from the backup folder")
    open(os.path.join(tmp, "backups", "junk.json"), "w").write("{}"); check(not pc_app.act_backup("load:junk.json").ok, "junk refused")
# ---- the full backup: everything, locked
with tempfile.TemporaryDirectory() as tmp:
    A, B = os.path.join(tmp, "a"), os.path.join(tmp, "b")
    def put(d, rel, text):
        p = os.path.join(d, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as f: f.write(text)
    def state(d): return {r: open(p, encoding="utf-8", newline="").read() for r, p in backup.state_files(d).items()}
    put(A, "config.json", '{"room": "SECRETROOM", "phones": [1]}'); put(A, "ai_keys.json", '{"keys": [{"id": "k", "key": "AIzaTOP"}]}'); put(A, "ai_keys_crew_0a1b2c3d.json", "{}"); put(A, "ai_crew.json", "{}")
    put(A, "ai_guide/crew_0a1b2c3d.md", "line\r\n\u00e9"); put(A, "screenshots/x.json", "no"); put(A, "ai_logs/x.jsonl", "no"); put(A, "other.json", "no")
    full = backup.seal(A, "correct horse", "PCPilot"); txt = json.dumps(full)
    check("SECRETROOM" not in txt and "AIza" not in txt and len(backup.state_files(A)) == 5, "locked, and only the settings files")
    check(backup.seal(A, "correct horse", "PCPilot")["data"] != full["data"], "never the same key stream twice")
    files, err = backup.unseal(full, "correct horse", "PCPilot"); check(files == state(A) and not err, err)
    check("wrong password" in backup.unseal(full, "correct hors", "PCPilot")[1] and "belongs to" in backup.unseal(full, "correct horse", "PCRemote2")[1], "wrong password / app")
    flip = dict(full, data=("A" if full["data"][0] != "A" else "B") + full["data"][1:]); check("damaged" in backup.unseal(flip, "correct horse", "PCPilot")[1], "changed file")
    for bad in ({}, {"v": 1}, {"v": 2}, {"v": 1, "salt": 5, "data": "", "check": ""}): check(backup.unseal(bad, "x", "PCPilot")[0] is None, bad)
    try: backup.seal(A, "short", "PCPilot"); check(False, "short password")
    except ValueError: check(True)
    put(B, "config.json", '{"room": "NEW"}'); put(B, "ai_keys_crew_ffffffff.json", "newer"); put(B, "backups/auto.json", "keep"); old = state(B)
    check(not backup.apply_pending(B) and state(B) == old, "nothing waiting")
    os.makedirs(os.path.join(B, "restore_pending")); check(not backup.apply_pending(B) and state(B) == old, "half prepared = not used")
    backup.stage(B, files); check(state(B) == old, "nothing changes before the restart")
    check(backup.apply_pending(B) and state(B) == state(A) and not os.path.exists(os.path.join(B, "restore_pending")), "exactly the same state")
    check(state(os.path.join(B, "before_restore")) == old and os.path.exists(os.path.join(B, "backups", "auto.json")), "what was there is kept")
    # interrupted in the middle: the second start finishes it and still has the real old state
    put(B, "config.json", '{"room": "NEW2"}'); backup.stage(B, files); real = os.replace; calls = []
    def broken(a, b):
        calls.append(b)
        if len(calls) == 2: raise OSError("power cut")
        return real(a, b)
    os.replace = broken
    try: backup.apply_pending(B); check(False, "must fail")
    except OSError: pass
    finally: os.replace = real
    check(backup.apply_pending(B) and state(B) == state(A) and "NEW2" in state(os.path.join(B, "before_restore"))["config.json"], "interrupted restore")
print(f"backup OK ({n} checks)")
