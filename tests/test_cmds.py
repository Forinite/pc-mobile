"""Offline test of the new commands: quick:..., switch:..., aikey:... (no windows, no network). Run: python3 tests/test_cmds.py"""
import os, sys, tempfile, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc")); os.environ.setdefault("PCR_EDITION", "pilot")
for name in ("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox", "tkinter.font", "tkinter.simpledialog"):
    sys.modules[name] = types.ModuleType(name)
tk = sys.modules["tkinter"]; tk.Tk = object; tk.Toplevel = object; tk.TclError = Exception; tk.Canvas = object
for nm in ("ttk", "filedialog", "messagebox", "font", "simpledialog"):
    setattr(tk, nm, sys.modules["tkinter." + nm])
sys.modules["tkinter.ttk"].Frame = object
import pc_app, quick, quickbar, ai

n = 0
def check(c, m):
    global n
    assert c, m
    n += 1

# ---------------- quick:
cfg = {}
store = quickbar.QuickStore(lambda: None, None, cfg, lambda c: None, lambda: None)
pc_app.QuickState.store = store
redraws = []
pc_app.QuickState.changed = lambda: redraws.append(1)
opened = []
quick.open_item = lambda it: (opened.append(dict(it)) or True, f"Opened {it.get('target') or it['kind']}")
def run(t):
    r = pc_app.execute(t); assert r is not None, t
    return r
home = tempfile.mkdtemp(); sub = os.path.join(home, "My Project"); os.mkdir(sub)

r = run("quick:list");                                     check(r.ok and "empty" in r.text, r.text)
r = run("quick:add:url:github.com/Forinite/pc-mobile|Phone repo"); check(r.ok and len(store.items) == 1 and store.items[0]["target"] == "https://github.com/Forinite/pc-mobile", r.text)
check(store.items[0]["name"] == "Phone repo" and redraws, "add keeps the name and the exact case of the address")
r = run("quick:add:url:github.com/Forinite/pc-mobile");     check(r.ok and "already" in r.text and len(store.items) == 1, "no duplicates")
r = run("quick:add:link:javascript:alert(1)");              check(not r.ok and len(store.items) == 1, "only http/https: " + r.text)
r = run("quick:add:url:file:///c:/x");                      check(not r.ok, "file: refused")
r = run("quick:add:folder:" + sub + "|Work");               check(r.ok and len(store.items) == 2, r.text)
r = run("quick:add:folder:relative/dir");                   check(not r.ok and "full path" in r.text, r.text)
r = run("quick:add:folder:\\\\evil\\share");                check(not r.ok and "network" in r.text, r.text)
r = run("quick:add:folder:" + os.path.join(home, "nope"));  check(not r.ok and "does not exist" in r.text, r.text)
r = run("quick:add:terminal:" + sub);                       check(r.ok and len(store.items) == 3, r.text)
r = run("quick:add:terminal:");                             check(r.ok and len(store.items) == 4 and store.items[3]["target"] == "", "a terminal in the home folder")
r = run("quick:list");                                      check(r.ok and r.text.count("\n") == 3 and "Phone repo" in r.text and sub in r.text, r.text)

# run by id, by name, by part of a name; ambiguity is reported
fid = next(i["id"] for i in store.items if i["kind"] == "folder")
opened.clear(); r = run("quick:run:" + fid.upper());         check(r.ok and opened[-1]["kind"] == "folder", "id, any case")
opened.clear(); r = run("quick:run:work");                   check(r.ok and opened[-1]["target"] == sub, "by name, any case")
opened.clear(); r = run("quick:open:phone");                 check(r.ok and opened[-1]["kind"] == "url", "open:<name> works like run")
r = run("quick:run:zzz");                                    check(not r.ok and "no shortcut" in r.text, r.text)
r = run("quick:run:term");                                   check(not r.ok and "more than one" in r.text, r.text)

# open without saving
opened.clear(); r = run("quick:open:url:example.org/Docs?q=A")
check(r.ok and opened[-1] == {"kind": "url", "target": "https://example.org/Docs?q=A"} and "not saved" in r.text and len(store.items) == 4, (opened, r.text))
opened.clear(); r = run("quick:open:example.org")
check(r.ok and opened[-1]["kind"] == "url", "a bare address needs no kind word")
opened.clear(); r = run("quick:open:dir:" + home);           check(r.ok and opened[-1] == {"kind": "folder", "target": home}, "kind aliases")
opened.clear(); r = run("quick:open:folder:" + sub);         check(r.ok and "saved on the bar" in r.text, "says when it is already saved: " + r.text)
opened.clear(); r = run("quick:open:terminal:" + home);      check(r.ok and opened[-1]["kind"] == "terminal", r.text)
opened.clear(); r = run("quick:open:folder:" + os.path.join(home, "missing")); check(not r.ok and not opened, r.text)
opened.clear(); r = run("quick:open:javascript:alert(1)");   check(not r.ok and not opened, "no scripts: " + r.text)
opened.clear(); r = run("quick:open:folder:\\\\10.0.0.1\\c$"); check(not r.ok and not opened, "no network paths (they would leak the PC's sign-in hash)")
# save what was just opened
run("quick:open:url:example.org/Docs?q=A")
r = run("quick:save");                                       check(r.ok and len(store.items) == 5 and store.items[-1]["target"] == "https://example.org/Docs?q=A", r.text)
pc_app.QuickState.last_opened = None
r = run("quick:save");                                       check(not r.ok and "nothing to save" in r.text, r.text)
# rename / reset name / remove
r = run("quick:rename:Work|Daily folder");                   check(r.ok and store.items[1]["name"] == "Daily folder", r.text)
r = run("quick:rename:Daily folder|");                       check(r.ok and store.items[1]["name"] == "", "empty name = automatic")
r = run("quick:remove:phone repo");                          check(r.ok and len(store.items) == 4 and all(i["name"] != "Phone repo" for i in store.items), r.text)
r = run("quick:remove:nothing here");                        check(not r.ok, r.text)
r = run("quick:wat");                                        check(not r.ok and "usage" in r.text, "usage text")
check(pc_app.parse_command("quick:open:folder:C:\\Users\\Me\\My Project") == ("quick", "open:folder:C:\\Users\\Me\\My Project"), "case and spaces of paths are kept")

# ---------------- switch:
posted = []
pc_app.ControlState.post = lambda name, val: posted.append((name, val))
pc_app.SwitchState.cfg = {"allow_rc": True}
pc_app.FsState.enabled = True; pc_app.GitState.enabled = False; pc_app.ExtractState.enabled = True; pc_app.ZipState.enabled = True; pc_app.FetchState.enabled = True
pc_app.AiState.ctl = None
r = run("switch:list")
check(r.ok and "files: ON" in r.text and "git: OFF" in r.text and "remote: ON" in r.text and "ai:" not in r.text, r.text)
r = run("switch:files:off");                                 check(r.ok and posted[-1] == ("switch", "files:off") and "OFF" in r.text, (r.text, posted))
r = run("switch:git:off");                                   check(r.ok and "already OFF" in r.text and len(posted) == 1, "no change posted when nothing changes")
r = run("switch:git:on");                                    check(posted[-1] == ("switch", "git:on"), posted)
r = run("switch:folders:toggle");                            check(posted[-1] == ("switch", "files:off"), "alias + toggle: " + str(posted[-1]))
r = run("switch:live:off");                                  check(posted[-1] == ("switch", "remote:off"), posted[-1])
r = run("switch:zip:status");                                check(r.ok and "ON" in r.text, r.text)
r = run("switch:run:off");                                   check(not r.ok and "only be changed at the PC" in r.text, r.text)
r = run("switch:ai:off");                                    check(not r.ok, "the AI switch does not exist in the other edition")
r = run("switch:bogus:on");                                  check(not r.ok and "usage" in r.text, r.text)
check(len(posted) == 4, posted)

# ---------------- aikey:
pc_app.AiState.pool = None
check(not run("aikey:status").ok, "only in the AI edition")
tmp = tempfile.mkdtemp()
pool = ai.KeyPool(os.path.join(tmp, "k.json"), None)
pool.add("A" * 39, "First"); pool.add("B" * 39, "Second")
pc_app.AiState.pool = pool; pc_app.AiState.enabled = True; pc_app.AiState.master = True
r = run("aikey:status");                                     check(r.ok and "First" in r.text and "Second" in r.text and "A" * 20 not in r.text, "no key is ever shown: " + r.text)
r = run("aikey:next");                                       check(r.ok and "Second" in r.text, r.text)
r = run("aikey:use:first");                                  check(r.ok and "First" in r.text, r.text)
r = run("aikey:off:second");                                 check(r.ok and any(x["state"] == "off" for x in pool.rows()), r.text)
r = run("aikey:next");                                       check(not r.ok, "no other key is ready")
r = run("aikey:on:second");                                  check(r.ok, r.text)
r = run("aikey:add:" + "C" * 39);                            check(not r.ok and "usage" in r.text and len(pool.rows()) == 2, "keys are never added by a command")
pc_app.AiState.enabled = False
check(not run("aikey:status").ok, "follows the 'phone may talk to the AI' switch")
check(ai.classify("aikey:status") == "bad" and ai.classify("quick:list") == "safe", "the AI cannot touch its own keys")
print(f"cmds OK ({n} checks)")
