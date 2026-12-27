"""Offline test of typing text key by key (pc/typer.py and the type / typeat / typing commands). Run: python3 tests/test_typer.py"""
import os, sys, threading, time, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc")); os.environ.setdefault("PCR_EDITION", "pilot")
import typer
n = 0
def check(c, m):
    global n
    assert c, m
    n += 1

# a pretend keyboard layout: lower-case letters/digits/space are plain keys, upper-case needs Shift, others have no key
def scan(ch):
    if ch.islower() and ch.isascii(): return (ord(ch.upper()), False)
    if ch.isupper() and ch.isascii(): return (ord(ch), True)
    if ch.isdigit() or ch == " ": return (ord(ch), False)
    return None
check(typer.clean("a\r\nb\rc\x00d\x07e\tf\x7f") == "a\nb\ncde\tf", "clean: line breaks, control characters")
ops = typer.plan("Hi 5\n\u00e9\U0001F600\t", scan)
check(ops == [("key", ord("H"), True), ("key", ord("I"), False), ("key", 32, False), ("key", ord("5"), False), ("key", 13, False), ("char", "\u00e9"), ("char", "\U0001F600"), ("key", 9, False)], ops)

log = []
t = typer.Typer(scan, lambda vk, sh: log.append(("k", vk, sh)), lambda ch: log.append(("c", ch)), sleep=lambda s: None)
ok, msg = t.submit("Ab\n");                                  check(ok and "3 characters" in msg, msg)
t.wait(); check(log == [("k", ord("A"), True), ("k", ord("B"), False), ("k", 13, False)] or log[0] == ("k", ord("A"), True), log)
check(log == [("k", ord("A"), True), ("k", ord("b".upper()), False), ("k", 13, False)], "in order")
check(t.status() == "Not typing", t.status())
check(not t.submit("")[0] and not t.submit("x" * 20001)[0] and not t.submit("a", "abc")[0], "bad input is refused")

# order: three texts sent one after another are typed one after another
log.clear(); gate = threading.Event()
t2 = typer.Typer(scan, lambda vk, sh: (gate.wait(5), log.append(chr(vk))), lambda ch: log.append(ch), sleep=lambda s: None)
t2.submit("111"); ok, msg = t2.submit("222"); t2.submit("333")
check("queued after" in msg, msg)
gate.set(); t2.wait(); check("".join(log) == "111222333", log)

# stop in the middle: what is typed is a clean prefix, nothing waiting is typed afterwards
log.clear(); t3 = typer.Typer(scan, lambda vk, sh: log.append(chr(vk)), lambda ch: None, sleep=lambda s: time.sleep(0.01))
t3.submit("a" * 300); t3.submit("b" * 300)
time.sleep(0.1); ok, msg = t3.stop(); t3.wait()
s = "".join(log).lower()
check(ok and 0 < len(s) < 300 and set(s) == {"a"} and "Stopped typing" in msg, (len(s), msg))
check(t3.submit("c")[0] and (t3.wait() or True) and "".join(log).lower().endswith("c"), "can type again after a stop")
# a failing key press ends the run instead of looping
def boom(vk, sh): raise OSError("blocked")
t4 = typer.Typer(scan, boom, lambda ch: None, sleep=lambda s: None); t4.submit("abc"); t4.wait(); check(not t4.busy(), "errors stop the run")
# the queue is capped
t5 = typer.Typer(scan, lambda vk, sh: time.sleep(0.05), lambda ch: None, sleep=lambda s: None)
res = [t5.submit("a" * 20000)[0] for _ in range(5)]
check(res == [True, True, True, False, False], res); t5.stop()
# the speed
check("about 6 s" in typer.Typer(scan, lambda *a: None, lambda c: None, sleep=lambda s: None).submit("a" * 300, 20)[1], "estimate")

# ---- the commands in the app (typing itself only runs on Windows)
for name in ("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox", "tkinter.font", "tkinter.simpledialog"):
    sys.modules[name] = types.ModuleType(name)
tk = sys.modules["tkinter"]; tk.Tk = object; tk.Toplevel = object; tk.TclError = Exception; tk.Canvas = object
for nm in ("ttk", "filedialog", "messagebox", "font", "simpledialog"):
    setattr(tk, nm, sys.modules["tkinter." + nm])
sys.modules["tkinter.ttk"].Frame = object
import pc_app, ai
check(pc_app.parse_command("type:Hello World: 12:30\nline two") == ("type", "Hello World: 12:30\nline two"), "text keeps its case, spaces, colons and new lines")
check(pc_app.parse_command("typeat:30:Hi There") == ("typeat", "30:Hi There"), "typeat")
check(pc_app.act_typeat("x:abc").text.startswith("usage") and pc_app.act_typeat("abc").text.startswith("usage"), "typeat usage")
check(pc_app.act_typing("stop").ok and pc_app.act_typing("status").text == "Not typing" and not pc_app.act_typing("bogus").ok, "typing:stop / status")
pc_app.IS_WIN = True
rec = []
pc_app.TYPER = typer.Typer(scan, lambda vk, sh: rec.append((vk, sh)), lambda ch: rec.append(ch), sleep=lambda s: None)
pc_app.SwitchState.cfg = {"type_delay_ms": 0}
r = pc_app.act_type("Hi"); pc_app.TYPER.wait(); check(r.ok and rec == [(ord("H"), True), (ord("I"), False)], (r.text, rec))
rec.clear(); r = pc_app.act_typeat("0:ok"); pc_app.TYPER.wait(); check(r.ok and len(rec) == 2, rec)
check(ai.classify("type:x") == "ask" and ai.classify("typeat:5:x") == "ask" and ai.classify("typing:stop") == "safe", "AI tiers: typing needs OK, stopping is free")
print(f"typer OK ({n} checks)")

# the real Windows key lookup and a lookup that fails (both used to end the typing without a word)
if sys.platform == "win32":
    import typer as _t
    assert all(pc_app._vk_scan(c) for c in "aZ1 ,") and pc_app._vk_scan("\U0001F600") is None, "real key lookup"
def _bad(ch): raise ValueError("no layout")
import typer as _t
_x = _t.Typer(_bad, lambda *a: None, lambda *a: None); _x.submit("abc", 0); _x.wait(5)
assert _x.error == "no layout" and "broke off" in _x.status() and not _x.busy(), _x.status()
_y = _t.Typer(lambda c: None, lambda *a: None, lambda *a: None); _y.submit("abc", 0); _y.wait(5)
assert _y.error == "" and _y.typed == 3
print("typer errors OK")
