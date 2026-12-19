"""Offline test of the scope (pc/scope.py) and its zoom helper. Run: python3 tests/test_scope.py"""
import os, struct, sys, types
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc"))
import scope

n = 0
def check(c, m):
    global n
    assert c, m
    n += 1
def near(a, b, t=0.06):
    return abs(a - b) <= t

calls = []
sc = scope.Scope(screen=lambda: (1001, 501), changed=lambda: calls.append(1))
ok, t = sc.run("on");                       check(ok and sc.on and "50.0%,50.0%" in t and "500,250px" in t, t)
ok, t = sc.run("to:25%,75%");               check(ok and near(sc.px, .25, 1e-9) and near(sc.py, .75, 1e-9), t)
ok, t = sc.run("to:500,250");               check(ok and near(sc.px, .5, 1e-9) and near(sc.py, .5, 1e-9), "pixel coordinates: " + t)
ok, t = sc.run("to:150%,-5%");              check(ok and sc.px == 1.0 and sc.py == 0.0, "clamped to the screen")
# grid + cells
ok, t = sc.run("grid:4x3");                 check(ok and sc.grid == (4, 3) and "A1-D3" in t, t)
n0 = len(calls)
ok, t = sc.run("cell:B2");                  check(ok and "centre 37.5%,50.0%" in t and "left 25.0% right 50.0% top 33.3% bottom 66.7%" in t, t)
ok, t = sc.run("info");                     check(ok and len(calls) == n0, "cell / info do not redraw")
ok, t = sc.run("to:B2@tl");                 check(ok and near(sc.px, .25, 1e-9) and near(sc.py, 1 / 3, 1e-9), t)
ok, t = sc.run("to:d3@br");                 check(ok and sc.px == 1.0 and sc.py == 1.0, "lower-case id + anchor")
ok, t = sc.run("to:B2");                    check(near(sc.px, .375, 1e-9) and near(sc.py, .5, 1e-9), "cell centre is the default")
# focus: region, nested grid, unique path, back
ok, t = sc.run("focus:B2:3x3");             check(ok and sc.path == ["B2"] and sc.grid == (3, 3) and near(sc.px, .375, 1e-9), t)
ok, t = sc.run("cell:C1");                  check(ok and "B2>C1" in t and "left 41.7% right 50.0%" in t, t)
ok, t = sc.run("focus:C1");                 check(ok and sc.path == ["B2", "C1"] and sc.grid is None, t)
ok, t = sc.run("grid:2x2");                 check(ok and sc.grid == (2, 2), t)
ok, t = sc.run("back");                     check(ok and sc.path == ["B2"] and sc.grid == (3, 3), "back restores the level's grid")
ok, t = sc.run("back");                     check(ok and sc.path == [] and sc.grid == (4, 3) and sc.region == (0, 0, 1, 1), t)
ok, t = sc.run("back");                     check(not ok, "nothing to go back to")
# errors are readable and change nothing
before = sc.snapshot()
for bad in ("cell:Z9", "cell:E1", "cell:A4", "cell:zz", "to:Q7", "grid:61x2", "grid:axb", "move:sideways", "nudge:1", "focus:A9", "bogus", "to:B2@zz", ""):
    ok, t = sc.run(bad); check(not ok and t, f"{bad!r} -> {t}")
check(sc.snapshot() == before, "errors change nothing")
ok, t = scope.Scope().run("cell:A1");       check(not ok and "no grid" in t, "cell without a grid: " + t)
# moving
sc.run("reset"); check(sc.grid is None and sc.region == (0, 0, 1, 1) and sc.on, "reset keeps the overlay on")
sc.run("to:50%,50%")
ok, t = sc.run("move:right");               check(near(sc.px, .55, 1e-9), "auto step on the whole screen = 5%")
ok, t = sc.run("move:left:2");              check(near(sc.px, .45, 1e-9), "2 steps")
ok, t = sc.run("move:down:12%");            check(near(sc.py, .62, 1e-9), "percent")
ok, t = sc.run("move:up:50px");             check(near(sc.py, .62 - 50 / 500, 1e-9), "pixels")
ok, t = sc.run("nudge:-3,2");               check(near(sc.px, .42, 1e-9) and near(sc.py, .62 - .1 + .02, 1e-9), "nudge")
sc.run("nudge:-100,100");                   check(sc.px == 0 and sc.py == 1, "nudge clamps")
sc.run("grid:10x10"); sc.run("to:50%,50%")
sc.run("move:right:3");                     check(near(sc.px, .8, 1e-9), "with a grid a step is one cell")
# bisecting: overshoot and come back with `half`
sc.run("reset"); sc.run("to:10%,50%")
sc.run("move:right:40%");                   # 50%: overshoots a target at 42%
ok, t = sc.run("move:left:half");           check(near(sc.px, .30, 1e-9), "half of the previous step (20%) back")
ok, t = sc.run("move:right:half");          check(near(sc.px, .40, 1e-9), "then 10% forward")
ok, t = sc.run("move:right:half");          check(near(sc.px, .45, 1e-9), "then 5%")
ok, t = sc.run("move:left:half");           check(near(sc.px, .425, 1e-9), "converging on 42%")
sc.run("to:50%,50%")
ok, t = sc.run("move:right:half");          check(near(sc.px, .75, 1e-9), "first `half` = half the way to the edge")
ok, t = sc.run("move:right:half");          check(near(sc.px, .875, 1e-9), "again: half of that step")
for _ in range(20):
    ok, t = sc.run("move:right:half")
    if not ok: break
check(not ok and "finer than one pixel" in t, "stops at pixel precision")
# focused region: auto step is 10% of the region; half is relative to the region edge
sc.run("reset"); sc.run("grid:2x2"); sc.run("focus:B2")
check(sc.region == (.5, .5, 1, 1) and near(sc.px, .75, 1e-9), "focus")
sc.run("to:B2@tl") if False else None
sc.run("to:50%,50%"); sc.run("move:right")
check(near(sc.px, .55, 1e-9), "10% of a 50% wide region = 5% of the screen")
check(sc.snapshot()["path"] == "B2" and not sc.snapshot()["full"], "snapshot")
sc.run("off");                              check(not sc.on and not sc.snapshot()["on"], "off")
check(scope.col_name(0) == "A" and scope.col_name(25) == "Z" and scope.col_name(26) == "AA" and scope.parse_cell("ab12") == (27, 11), "cell names")

# ---------------- the zoom helper in pc_app (headless: Tk stubbed)
for name in ("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox", "tkinter.font", "tkinter.simpledialog"):
    sys.modules[name] = types.ModuleType(name)
tk = sys.modules["tkinter"]; tk.Tk = object; tk.Toplevel = object; tk.TclError = Exception; tk.Canvas = object
for nm in ("ttk", "filedialog", "messagebox", "font", "simpledialog"):
    setattr(tk, nm, sys.modules["tkinter." + nm])
sys.modules["tkinter.ttk"].Frame = object
import pc_app
W, H = 200, 100
bgra = b"".join(bytes([x % 256, y % 256, 0, 255]) for y in range(H) for x in range(W))
c = pc_app.crop_bgra(W, H, bgra, 10, 20, 14, 22)
check(len(c) == 4 * 2 * 4 and c[:4] == bytes([10, 20, 0, 255]) and c[16:20] == bytes([10, 21, 0, 255]), "crop")
u = pc_app.upscale_bgra(2, 2, bytes([1, 0, 0, 255, 2, 0, 0, 255, 3, 0, 0, 255, 4, 0, 0, 255]), 2)
check(len(u) == 4 * 4 * 4 and u[:8] == bytes([1, 0, 0, 255, 1, 0, 0, 255]) and u[16:20] == bytes([1, 0, 0, 255]) and u[32:36] == bytes([3, 0, 0, 255]) and u[40:44] == bytes([4, 0, 0, 255]), "upscale")
z = scope.Scope(screen=lambda: (W, H)); z.run("to:50%,50%")
r = pc_app.scope_zoom(z, "20", grab=lambda: (W, H, bgra))
png = r.preview
pw, ph = struct.unpack(">II", png[16:24])
check(r.ok and png[:8] == b"\x89PNG\r\n\x1a\n" and pw == 40 * 4 and ph == 20 * 4, (r.text, pw, ph))
import re
m = re.search(r"point is at (\d+)%,(\d+)%", r.text); check(m and abs(int(m.group(1)) - 50) <= 3 and abs(int(m.group(2)) - 50) <= 3, r.text)
z.run("to:0%,0%"); r = pc_app.scope_zoom(z, "50", grab=lambda: (W, H, bgra))
check(r.ok and "x 0.0-" in r.text and "the point is at 0%,0%" in r.text, "near the edge the window stays on the screen: " + r.text)
check(not pc_app.scope_zoom(z, "abc").ok, "bad width")
print(f"scope OK ({n} checks)")
