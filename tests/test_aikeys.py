"""Offline test of the AI key pool (pc/ai.py KeyPool) and of the agent switching keys by itself. Run: python3 tests/test_aikeys.py"""
import json, os, stat, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc")); os.environ.setdefault("PCR_EDITION", "pilot")
import ai

n = 0
def check(c, m):
    global n
    assert c, m
    n += 1

K = lambda c: (c * 39)[:39]            # a fake key
A, B, C = K("A"), K("B"), K("C")
tmp = tempfile.mkdtemp()
path, legacy = os.path.join(tmp, "ai_keys.json"), os.path.join(tmp, "ai_key.txt")

# ---------- the pool, with a fake clock
t = [1_800_000_000.0]
clock = lambda: t[0]
open(legacy, "w").write(A + "\n")
p = ai.KeyPool(path, legacy, env_key="", rpm=3, now=clock)
check(len(p.rows()) == 1 and p.peek_key() == A and not os.path.exists(legacy), "the old single-key file is taken over and removed")
check(os.path.exists(path) and (os.name == "nt" or stat.S_IMODE(os.stat(path).st_mode) == 0o600), "key file is private")
check(not p.add("short")[0] and not p.add("has space " + A)[0], "bad keys refused")
check(p.add(B, "Second")[0] and not p.add(B)[0] and p.add(C)[0], "add, no duplicates")
check([r["label"] for r in p.rows()] == ["Key 1", "Second", "Key 3"], [r["label"] for r in p.rows()])
check(B not in p.summary() and A not in p.summary() and "\u2026" + B[-4:] in p.summary(), "the summary never shows a key")
q = ai.KeyPool(path, legacy, now=clock)
check([r["label"] for r in q.rows()] == ["Key 1", "Second", "Key 3"], "saved and reloaded")

# sticky: the current key stays until it is in trouble
for _ in range(2):
    k, w, was = p.acquire(); check(k["key"] == A and was is None, "sticky")
# proactive: 3 requests a minute per key -> after 3 on A, B takes the 4th (A is passed over before it hits the limit)
p.acquire()
k, w, was = p.acquire(); check(k["key"] == B and was == "Key 1", "passes over a key that used its per-minute budget")
t[0] += 61
k, w, was = p.acquire(); check(k["key"] == B and was is None, "stays on B (sticky) after A is rested again")
# reactive: a limit with a retry time
p.report_limit(k["id"], 12, False)
k2, w, was = p.acquire(); check(k2["key"] == C and was == "Second", "limit -> next key")
rows = {r["label"]: r for r in p.rows()}
check(rows["Second"]["state"] == "cooling" and 12 <= int(rows["Second"]["detail"].split()[3]) <= 14, rows["Second"])
t[0] += 14
rows = {r["label"]: r for r in p.rows()}
check(rows["Second"]["state"] == "ready", "the key is ready again after the time Google asked for")
# daily limit: rests until 08:00 UTC
p.report_limit(k2["id"], 5, True)
r = {r["label"]: r for r in p.rows()}["Key 3"]
check(r["state"] == "daily", r)
now = t[0]; reset = ai._next_daily_reset(now)
check(reset > now and reset - now <= 86400 and reset % 86400 == 8 * 3600, "reset time is 08:00 UTC")
# invalid key: skipped until switched on again
bad = [x for x in p._all() if x["label"] == "Second"][0]
p.report_bad(bad["id"], "API key not valid")
r = {r["label"]: r for r in p.rows()}["Second"]
check(r["state"] == "invalid" and "not valid" in r["detail"], r)
p.set_on("Second", False); p.set_on("Second", True)
check({r["label"]: r for r in p.rows()}["Second"]["state"] == "ready", "switching a key on again gives it another chance")
# everything resting -> shortest wait; everything unusable -> None
p.reset(); [p.report_limit(x["id"], 30, False) for x in p._all()]
k, w, was = p.acquire(); check(k is None and 25 <= w <= 40, w)
p.reset(); [p.report_bad(x["id"], "x") for x in p._all()]
k, w, was = p.acquire(); check(k is None and w is None, "all invalid -> nothing to wait for")
p.reset()
p.use("Key 3"); k, w, was = p.acquire(); check(k["key"] == C, "use: make a key current")
check(p.move("Key 3", -2)[0] and [r["label"] for r in p.rows()] == ["Key 3", "Key 1", "Second"], "move")
check(p.remove("Second")[0] and len(p.rows()) == 2 and not p.remove("nope")[0], "remove")
check(json.load(open(path))["keys"][0]["key"] == C, "order saved")
e = ai.KeyPool(os.path.join(tmp, "other.json"), None, env_key=A, now=clock)
check(e.rows()[0]["id"] == "env" and e.peek_key() == A and not e.remove("env")[0] and not os.path.exists(os.path.join(tmp, "other.json")), "environment key: listed, never written, not removable")

# ---------- the agent switching keys, against a fake Gemini that answers by key
def txt(s_): return {"candidates": [{"content": {"role": "model", "parts": [{"text": s_}]}, "finishReason": "STOP"}]}
class Srv:
    def __init__(self, by_key):
        self.by_key, self.seen = by_key, []
        outer = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                key = self.headers["x-goog-api-key"]; outer.seen.append(key)
                code, body = outer.by_key[key].pop(0) if len(outer.by_key[key]) > 1 else outer.by_key[key][0]
                self.send_response(code); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps(body).encode())
        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self): self.httpd.shutdown()

def err(code, msg): return (code, {"error": {"message": msg}})
def make(srv, pool):
    cfg = {"provider": "gemini", "model": "m", "mode": "normal", "max_steps": 4, "vision": True, "gemini_base": srv.url}
    return ai.Controller(lambda: cfg, lambda: "", lambda c: (True, "ok", None), sleep=lambda s_: time.sleep(0.01), pool=pool)
def finish(c, secs=20):
    end = time.time() + secs
    while c.busy() and time.time() < end: time.sleep(0.02)
    check(not c.busy(), "agent finished")
def texts(c): return [m["t"] for m in c.tr.msgs]
def newpool(*keys, rpm=0):
    pp = ai.KeyPool(os.path.join(tempfile.mkdtemp(), "k.json"), None, rpm=rpm)
    for i, k_ in enumerate(keys): pp.add(k_, "K" + "ABC"[i])
    return pp

# 1. key A runs out in the middle of a request: B answers the same request; the next question goes straight to B
s = Srv({A: [err(429, "Quota exceeded for metric ... retry in 30s")], B: [(200, txt("hello from B"))]})
pool = newpool(A, B); c = make(s, pool); c.ask("hi"); finish(c)
check(s.seen == [A, B] and texts(c)[-1] == "hello from B", (s.seen, texts(c)))
check(any("KA" in x and "per-minute" in x for x in texts(c)) and any("Switched to key 'KB'" in x for x in texts(c)), texts(c))
s.seen.clear(); c.ask("again"); finish(c)
check(s.seen == [B], "the next question does not touch the key that is resting"); s.close()

# 2. a daily limit rests the key far longer than a minute
s = Srv({A: [err(429, "You exceeded your current quota: GenerateRequestsPerDayPerProjectPerModel-FreeTier")], B: [(200, txt("ok"))]})
pool = newpool(A, B); c = make(s, pool); c.ask("hi"); finish(c)
r = {x["label"]: x for x in pool.rows()}
check(r["KA"]["state"] == "daily" and any("daily" in x for x in texts(c)), (r["KA"], texts(c))); s.close()

# 3. a refused key is marked invalid and skipped, the answer still comes
s = Srv({A: [err(400, "API key not valid. Please pass a valid API key.")], B: [(200, txt("fine"))]})
pool = newpool(A, B); c = make(s, pool); c.ask("hi"); finish(c)
check({x["label"]: x for x in pool.rows()}["KA"]["state"] == "invalid" and texts(c)[-1] == "fine", texts(c)); s.close()
s = Srv({A: [err(403, "PERMISSION_DENIED")], B: [(200, txt("fine"))]})
pool = newpool(A, B); c = make(s, pool); c.ask("hi"); finish(c)
check({x["label"]: x for x in pool.rows()}["KA"]["state"] == "invalid", "403 = invalid key"); s.close()
# a wrong model name (404) is not the key's fault: nothing switches, nothing is marked
s = Srv({A: [err(404, "models/x is not found")], B: [(200, txt("never"))]})
pool = newpool(A, B); c = make(s, pool); c.ask("hi"); finish(c)
check(s.seen == [A] and {x["label"]: x for x in pool.rows()}["KA"]["state"] == "ready" and "not found" in texts(c)[-1], texts(c)); s.close()

# 4. every key limited for long -> a clear message, no endless wait
s = Srv({A: [err(429, "PerDay quota")], B: [err(429, "PerDay quota")]})
pool = newpool(A, B); c = make(s, pool); c.ask("hi"); finish(c)
check("Every API key has used up" in texts(c)[-1] and s.seen == [A, B], texts(c)); s.close()

# 5. one key, a short per-minute limit: waits and carries on (as before)
s = Srv({A: [err(429, "slow down, retry in 1s"), (200, txt("after the wait"))]})
pool = newpool(A); c = make(s, pool); c.ask("hi"); finish(c)
check(s.seen == [A, A] and texts(c)[-1] == "after the wait" and any("Waiting" in x for x in texts(c)), texts(c)); s.close()

# 6. proactive: with 2 requests a minute per key, the third request of a task goes to the other key BEFORE any limit is hit
def call(cmd): return (200, {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": "pc", "args": {"command": cmd}}}]}, "finishReason": "STOP"}]})
s = Srv({A: [call("display:info"), call("display:info"), (200, txt("never A"))], B: [call("display:info"), (200, txt("done on B"))]})
pool = newpool(A, B, rpm=2); c = make(s, pool); c.ask("go"); finish(c)
check(s.seen[:3] == [A, A, B] and texts(c)[-1] == "done on B", (s.seen, texts(c))); s.close()

# 7. no pool: the old single-key behaviour is untouched
s = Srv({"K1": [(200, txt("old way"))]})
cfg = {"provider": "gemini", "model": "m", "mode": "normal", "max_steps": 4, "vision": True, "gemini_base": s.url}
c = ai.Controller(lambda: cfg, lambda: "K1", lambda c_: (True, "ok", None)); c.ask("x"); finish(c)
check(texts(c)[-1] == "old way", "no pool"); s.close()
# an empty pool says what to do
c = make(Srv({A: [(200, txt("x"))]}), ai.KeyPool(os.path.join(tmp, "empty.json"), None)); c.ask("x"); finish(c)
check("add one" in texts(c)[-1], texts(c)[-1])

print(f"aikeys OK ({n} checks)")
