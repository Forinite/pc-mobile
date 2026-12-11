import sys, time, base64, threading
sys.path.insert(0, sys.argv[1])
import rcproto, rchost, rcclient
URL = "http://127.0.0.1:8899"
import rtws
# the tests talk to the fake hub over plain ws://
rtws.realtime_url = lambda u, k: "ws://127.0.0.1:8899/realtime/v1/websocket?apikey=k&vsn=1.0.0"
def ok(c, m): assert c, m; print("OK ", m)
def wait(cond, t=6):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.02)
    return cond()
assert rcproto.topic("r" * 40) == rcproto.topic("r" * 40) != rcproto.topic("s" * 40) and "r" * 10 not in rcproto.topic("r" * 40)
# ---- pure checks
cl = rcproto.clean_input
assert cl("mv", {"x": 2, "y": -1}) == {"x": 1, "y": 0} and cl("mv", {"x": "a", "y": 0}) is None and cl("mv", {"x": float("nan"), "y": 0}) is None
assert cl("mb", {"b": "l", "d": 1}) == {"b": "l", "d": 1} and cl("mb", {"b": "evil", "d": 1}) is None
assert cl("wh", {"dy": 99999}) == {"dx": 0, "dy": 2400} and cl("wh", {}) is None
assert cl("kb", {"vk": 65, "sc": 30, "ex": 0, "d": 1}) == {"vk": 65, "sc": 30, "ex": 0, "d": 1} and cl("kb", {"vk": 0}) is None and cl("kb", {"vk": 999}) is None
assert cl("zz", {}) is None and cl("mv", "x") is None
assert rcproto.clean_start({"w": 99999, "q": 1, "fps": 500}) == (1920, 25, 15)
t = rcproto.FrameTuner(1440, 55)
assert t.after(300000) and t.q == 45 and t.after(300000) and t.q == 35 and t.after(300000) and t.q == 35 and t.w < 1440
w0 = t.w
for _ in range(60): t.after(50000)
assert t.w == 1440 and t.q == 55 and w0 < 1440
assert rcproto.human_duration(45) == "45 s" and rcproto.human_duration(3600) == "60 min" and rcproto.human_duration(7200) == "2 h" and rcproto.human_duration(9000) == "2 h 30 min"
print("OK  protocol helpers")
# ---- host + controller over the (independent) fake hub
class Inj:
    def __init__(s): s.log = []
    def move(s, x, y): s.log.append(("mv", round(x, 3), round(y, 3)))
    def button(s, b, d): s.log.append(("mb", b, d))
    def wheel(s, dx, dy): s.log.append(("wh", dx, dy))
    def key(s, vk, sc, ex, d): s.log.append(("kb", vk, sc, ex, d))
inj, events, cmds = Inj(), [], []
state = {"enabled": True, "shots": 0, "big": False}
def capture(w, q):
    state["shots"] += 1
    state["last"] = (w, q)
    n = 400_000 if state["big"] and q > 30 else 20_000 if not state.get("tick") else 20_000
    body = (b"\xff\xd8" + bytes([state["shots"] % 251 if state.get("tick") else 7]) * n + b"\xff\xd9")
    return 1920, 1080, body
host = rchost.RemoteHost(lambda: ("http://x", "k", "R" * 40), lambda: state["enabled"], capture, inj,
                         lambda text: (cmds.append(text) or (True, "did " + text)), lambda k, d: events.append((k, d)), lambda: "HOSTPC")
host.apply()
frames, cev = [], []
cli = rcclient.RcClient(("http://x", "k", "R" * 40), "LAPTOP", lambda j, i: frames.append((j, i)), lambda k, d: cev.append((k, d)))
cli.connect()
ok(wait(lambda: cli.welcome), "controller says hello, host welcomes it with the screen size: " + str(cli.welcome))
ok(cli.welcome["sw"] == 1920 and cli.welcome["name"] == "HOSTPC" and ("joined", {"name": "LAPTOP"}) in events, "host knows who is controlling")
ok(wait(lambda: len(frames) >= 2) and frames[0][0].startswith(b"\xff\xd8") and frames[0][1]["sw"] == 1920, "pictures arrive")
n1 = len(frames); time.sleep(1.0); n2 = len(frames)
ok(n2 - n1 <= 2, f"an unchanged screen is not re-sent every frame ({n2 - n1} in 1 s)")
state["tick"] = True; n3 = len(frames); time.sleep(1.2)
ok(len(frames) - n3 >= 4, f"a changing screen streams ({len(frames) - n3} in 1.2 s)")
cli.mouse_move(0.5, 0.25); cli.mouse_button("l", True); cli.wheel(0, -120); cli.key(65, 30, False, True); cli.key(0x25, 75, True, True)
ok(wait(lambda: len(inj.log) == 5), "mouse, button, wheel and keys arrive in order")
ok(inj.log == [("mv", 0.5, 0.25), ("mb", "l", 1), ("wh", 0, -120), ("kb", 65, 30, 0, 1), ("kb", 0x25, 75, 1, 1)], str(inj.log))
cli.release_all(); ok(wait(lambda: ("kb", 0x25, 75, 1, 0) in inj.log and ("mb", "l", 0) in inj.log and ("kb", 65, 30, 0, 0) in inj.log), "'release all' lets go of every held key and button")
inj.log.clear()
cli.mouse_move(5, -5); ok(wait(lambda: inj.log == [("mv", 1.0, 0.0)]), "out-of-range positions are clamped")
inj.log.clear(); cli._s("mb", {"b": "weird", "d": 1}); cli._s("kb", {"vk": "x"}); cli._s("mv", {"x": None}); time.sleep(0.4)
ok(inj.log == [], "garbage input is ignored")
cid = cli.command("lock:hold:60"); ok(wait(lambda: any(k == "result" and d["id"] == cid and d["ok"] for k, d in cev)) and cmds == ["lock:hold:60"], "a command runs on the host and its answer returns")
ok(cli.rtt_ms is not None or wait(lambda: cli.rtt_ms is not None, 4), f"round trip measured: {cli.rtt_ms} ms")
# oversize pictures are squeezed
state["big"] = True; ok(wait(lambda: state["last"][1] < 55 or state["last"][0] < 1440), "pictures that are too big get lower quality: " + str(state["last"]))
state["big"] = False
# a second controller takes over
cev2 = []; cli2 = rcclient.RcClient(("http://x", "k", "R" * 40), "DESKTOP", lambda j, i: None, lambda k, d: cev2.append((k, d)))
cli2.connect(); ok(wait(lambda: cli2.welcome), "second PC connects")
ok(wait(lambda: any(k == "ended" and "took over" in d for k, d in cev)), "first PC is told another PC took over")
inj.log.clear(); cli.mouse_move(0.1, 0.1); time.sleep(0.5); ok(inj.log == [], "input from the replaced PC is ignored")
cli2.key(66, 48, False, True); ok(wait(lambda: ("kb", 66, 48, 0, 1) in inj.log), "the new PC's input works")
# silent controller: keys are let go, streaming stops
cli2.alive = False; cli2.channel.stop()
ok(wait(lambda: (host.watchdog() or True) and host.session is None, 14), "a controller that goes silent loses its session")
ok(("kb", 66, 48, 0, 0) in inj.log, "its held key was released")
s0 = state["shots"]; time.sleep(1.0); ok(state["shots"] - s0 <= 1, "streaming stopped")
# switched off
state["enabled"] = False; cev3 = []
cli3 = rcclient.RcClient(("http://x", "k", "R" * 40), "X", lambda j, i: None, lambda k, d: cev3.append((k, d))); cli3.connect()
ok(wait(lambda: any(k == "denied" for k, d in cev3)), "switched-off host answers 'denied'")
for c in (cli, cli3): c.close()
host.stop()
print("rc OK")
