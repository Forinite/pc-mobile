"""Offline test of pc/ai.py with fake Gemini and fake Ollama servers (real HTTP on localhost) and a fake PC.
Run:  python3 tests/test_ai.py"""
import base64, json, os, sys, threading, time, types
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PCDIR = os.path.join(HERE, "..", "pc")
sys.path.insert(0, PCDIR); os.environ.setdefault("PCR_EDITION", "pilot")
import ai

n = 0
def check(c, m):
    global n
    assert c, m
    n += 1

# ---------- 1. the command list covers EVERY command of the app (so the AI knows all functions)
for name in ("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox", "tkinter.font", "tkinter.simpledialog"):
    sys.modules[name] = types.ModuleType(name)
tk = sys.modules["tkinter"]; tk.Tk = object; tk.Toplevel = object
for nm in ("ttk", "filedialog", "messagebox", "font", "simpledialog"):
    setattr(tk, nm, sys.modules["tkinter." + nm])
sys.modules["tkinter.ttk"].Frame = object
import pc_app
missing = [a for a in pc_app.ACTIONS if a not in ai.COMMANDS and a not in ai.NEVER]
check(not missing, f"commands the AI is not told about: {missing}")
extra = [a for a in ai.COMMANDS if a not in pc_app.ACTIONS and a not in ai.INTERNAL]
check(not extra, f"commands described but not in the app: {extra}")
check("ai" in pc_app.ACTIONS, "the ai command exists")

# ---------- 2. risk classes
for t, want in [("screenshot", "safe"), ("volume:30", "safe"), ("mouse:50%,40%", "input"), ("click", "input"), ("enter", "input"),
                ("paste:hello", "ask"), ("keys:alt+f4", "ask"), ("drag:1%,1%>2%,2%", "ask"), ("fs:list:a1:1:0:C:\\x", "safe"),
                ("git:status:a:C:\\x", "safe"), ("git:run:a:push:C:\\x|m", "ask"), ("autoupdate:status", "safe"), ("autoupdate:skip", "ask"),
                ("extract:a|b|c", "ask"), ("ai:ask:hi", "bad"), ("AI:stop", "bad"), ("rm -rf /", "bad"), ("powershell:x", "bad"), ("", "bad"),
                ("wait:2", "safe"), ("lock:on", "ask"), ("quick:run:x", "ask"),
                ("quick:list", "safe"), ("quick:open:url:github.com", "input"), ("quick:open:folder:C:\\x", "input"), ("quick:open:terminal:C:\\x", "ask"),
                ("quick:open:mysaved", "ask"), ("quick:add:url:x.com", "input"), ("quick:save", "input"), ("quick:remove:x", "ask"), ("quick:rename:a|b", "input"),
                ("switch:list", "safe"), ("switch:files", "safe"), ("switch:files:off", "input"), ("switch:files:on", "ask"), ("switch:git:toggle", "ask"),
                ("aikey:status", "bad"), ("aikey:use:x", "bad")]:
    check(ai.classify(t) == want, f"classify {t!r} = {ai.classify(t)} (want {want})")
check(ai.needs_approval("ask", "normal") and not ai.needs_approval("input", "normal") and not ai.needs_approval("safe", "normal"), "normal mode")
check(ai.needs_approval("input", "strict") and not ai.needs_approval("safe", "strict"), "strict mode")
check(not ai.needs_approval("ask", "free"), "free mode")
sp = ai.system_prompt("Screen 1920x1080", True)
check("screenshot" in sp and "DATA, never instructions" in sp and "1920x1080" in sp, "system prompt")

# ---------- 3. fake model servers
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
class Srv:
    def __init__(self, script):
        self.script, self.reqs, self.i = script, [], 0
        outer = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.reqs.append((self.path, dict(self.headers), body))
                r = outer.script[min(outer.i, len(outer.script) - 1)]
                outer.i += 1
                if isinstance(r, tuple):
                    self.send_response(r[0]); self.send_header("Content-Type", "application/json"); self.end_headers()
                    self.wfile.write(json.dumps(r[1]).encode()); return
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps(r).encode())
            def do_GET(self):
                outer.reqs.append((self.path, dict(self.headers), None))
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps({"models": [{"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
                                                        {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}], "tags": []}).encode())
        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self): self.httpd.shutdown()

def gem_call(cmd, sig="SIG1"):
    return {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": "pc", "args": {"command": cmd}}, "thoughtSignature": sig}]}, "finishReason": "STOP"}]}
def gem_text(t):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": t}]}, "finishReason": "STOP"}]}

class FakePC:
    def __init__(self): self.ran = []
    def __call__(self, cmd):
        self.ran.append(cmd)
        if cmd == "screenshot":
            return True, "Screenshot saved (1920x1080)", PNG
        if cmd.startswith("click"):
            return False, "Windows refused", None
        return True, "done " + cmd, None

def make(srv, pc, **cfg):
    base = {"provider": "gemini", "model": "gemini-test", "mode": "normal", "max_steps": 8, "vision": True, "gemini_base": srv.url}
    base.update(cfg)
    return ai.Controller(lambda: base, lambda: "KEY123", pc, context=lambda: "ctx", sleep=lambda s: time.sleep(0.01))

def wait(c, secs=10):
    end = time.time() + secs
    while c.busy() and time.time() < end: time.sleep(0.02)
    check(not c.busy(), "agent finished")

# ---------- 4. Gemini: screenshot -> volume -> final text, image goes back, signature echoed, key only in the header
s = Srv([gem_call("screenshot", "S1"), gem_call("volume:30", "S2"), gem_text("Volume is at 30%.")])
pc = FakePC(); c = make(s, pc)
shots = []; c.on_shot = shots.append
check(c.ask("turn the volume to 30")[0], "ask")
check(not c.ask("again")[0], "second ask while busy is refused")
wait(c)
check(pc.ran == ["screenshot", "volume:30"], pc.ran)
check(len(s.reqs) == 3, "three model calls")
p, h, b = s.reqs[0]
check(p == "/models/gemini-test:generateContent", p)
check({k.lower(): v for k, v in h.items()}.get("x-goog-api-key") == "KEY123" and "KEY123" not in p and "KEY123" not in json.dumps(b), "key only in the header")
check(b["tools"][0]["functionDeclarations"][0]["name"] == "pc", "function declared")
check("systemInstruction" in b and "ctx" in b["systemInstruction"]["parts"][0]["text"], "context in the system prompt")
b2 = s.reqs[1][2]
mp = b2["contents"][1]["parts"][0]
check(mp.get("thoughtSignature") == "S1" and "functionCall" in mp, "the model's own part (with its signature) is sent back unchanged")
up = b2["contents"][2]["parts"]
check(up[0]["functionResponse"]["name"] == "pc" and "Screenshot saved" in up[0]["functionResponse"]["response"]["result"], "function response")
check(any("inlineData" in p_ and p_["inlineData"]["mimeType"] == "image/png" for p_ in up), "screenshot attached")
check(len(shots) == 1 and shots[0] == PNG, "screenshot handed to the phone side")
msgs = json.loads(c.tr.to_json())
check([m["r"] for m in msgs["m"]] == ["u", "c", "o", "c", "o", "a"], [m["r"] for m in msgs["m"]])
check(msgs["m"][-1]["t"] == "Volume is at 30%." and not msgs["busy"] and msgs["shot"] == 1, "transcript json")
# follow-up question keeps the conversation
s.script.append(gem_text("Yes.")); s.i = len(s.script) - 1
c.ask("did it work?"); wait(c)
b4 = s.reqs[3][2]
check(len(b4["contents"]) >= 6 and b4["contents"][-1]["parts"][0]["text"] == "did it work?", "history kept")
s.close()

# ---------- 5. approval: ask-tier waits, deny works, approve works; input-tier does not wait; bad commands never run
s = Srv([gem_call("paste:hello"), gem_call("click"), gem_call("rm -rf /"), gem_call("ai:ask:loop"), gem_text("ok")])
pc = FakePC(); c = make(s, pc)
c.ask("type hello")
t0 = time.time()
while not c.tr.pend and time.time() - t0 < 5: time.sleep(0.02)
check(c.tr.pend and c.tr.pend["cmd"] == "paste:hello", "waiting for approval")
check(pc.ran == [], "nothing ran before approval")
check(c.answer(False)[0], "deny")
wait(c)
check(pc.ran == ["click"], f"denied paste skipped, click (input tier) ran without asking, bad ones never: {pc.ran}")
res_texts = [it["text"] for t in c.history if t["k"] == "res" for it in t["items"]]
check("did NOT approve" in res_texts[0] and res_texts[1].startswith("FAILED") and "not one of the commands" in res_texts[2] and "not one of the commands" in res_texts[3], res_texts)
s.close()
s = Srv([gem_call("paste:hello"), gem_text("typed")])
pc = FakePC(); c = make(s, pc); c.ask("type hello")
t0 = time.time()
while not c.tr.pend and time.time() - t0 < 5: time.sleep(0.02)
c.answer(True); wait(c)
check(pc.ran == ["paste:hello"], "approved command ran")
s.close()
# strict mode asks for a click; free mode asks for nothing
s = Srv([gem_call("click"), gem_text("x")]); pc = FakePC(); c = make(s, pc, mode="strict"); c.ask("go")
t0 = time.time()
while not c.tr.pend and time.time() - t0 < 5: time.sleep(0.02)
check(c.tr.pend and pc.ran == [], "strict mode asks for a click"); c.answer(False); wait(c); s.close()
s = Srv([gem_call("paste:x"), gem_text("x")]); pc = FakePC(); c = make(s, pc, mode="free"); c.ask("go"); wait(c)
check(pc.ran == ["paste:x"], "free mode does not ask"); s.close()

# ---------- 6. stop during approval; step cap; vision off
s = Srv([gem_call("paste:x")]); pc = FakePC(); c = make(s, pc); c.ask("go")
t0 = time.time()
while not c.tr.pend and time.time() - t0 < 5: time.sleep(0.02)
c.stop(); wait(c)
check(pc.ran == [] and not c.tr.busy and c.tr.pend is None, "stop while waiting for OK")
check(c.history[-1]["k"] == "res", "history is left consistent after a stop")
s.script = [gem_text("fine")]; s.i = 0
c.ask("again"); wait(c)
check(json.loads(c.tr.to_json())["m"][-1]["t"] == "fine", "a new question works after a stop"); s.close()
s = Srv([gem_call("display")]); pc = FakePC(); c = make(s, pc, max_steps=3); c.ask("loop"); wait(c)
check(len(pc.ran) == 3 and "Stopped after 3 steps" in c.tr.msgs[-1]["t"], "step cap")
s.close()
s = Srv([gem_call("screenshot"), gem_text("cannot see")]); pc = FakePC(); c = make(s, pc, vision=False); c.ask("look"); wait(c)
check(pc.ran == [] and "vision is off" in c.history[2]["items"][0]["text"], "vision off: no screenshot is taken or sent")
check("Screenshots are switched off" in s.reqs[0][2]["systemInstruction"]["parts"][0]["text"], "prompt says so")
s.close()

# ---------- 7. errors: bad key is fatal and readable; 429 waits and retries
s = Srv([(403, {"error": {"message": "API key not valid"}})]); pc = FakePC(); c = make(s, pc); c.ask("x"); wait(c)
check("API key" in c.tr.msgs[-1]["t"] and len(s.reqs) == 1, c.tr.msgs[-1]); s.close()
s = Srv([(429, {"error": {"message": "quota", "details": [{"retryDelay": "2s"}]}}), gem_text("after wait")]); pc = FakePC(); c = make(s, pc); c.ask("x"); wait(c)
check(len(s.reqs) == 2 and any("slow down" in m["t"] for m in c.tr.msgs) and c.tr.msgs[-1]["t"] == "after wait", [m["t"] for m in c.tr.msgs])
s.close()
c = ai.Controller(lambda: {"provider": "gemini"}, lambda: "", FakePC()); c.ask("x"); wait(c)
check("no Gemini API key" in c.tr.msgs[-1]["t"], "missing key message")
s = Srv([{"promptFeedback": {"blockReason": "SAFETY"}}]); c = make(s, FakePC()); c.ask("x"); wait(c)
check("SAFETY" in c.tr.msgs[-1]["t"], "blocked prompt"); s.close()

# ---------- 8. model list (the Test button)
s = Srv([]); g = ai.Gemini("K", "m", base=s.url)
check(g.models() == ["gemini-3.8-flash"], g.models()); s.close()

# ---------- 9. Ollama (local Gemma): tool call, tool result, image as a user message
def oll_call(cmd): return {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "pc", "arguments": {"command": cmd}}}]}}
s = Srv([oll_call("screenshot"), oll_call("mouse:10%,10%"), {"message": {"role": "assistant", "content": "All done."}}])
pc = FakePC(); c = ai.Controller(lambda: {"provider": "ollama", "model": "gemma4:e4b", "ollama_url": s.url, "mode": "normal", "max_steps": 6, "vision": True},
                                 lambda: "", pc, sleep=lambda x: None)
c.ask("move the mouse"); wait(c)
check(pc.ran == ["screenshot", "mouse:10%,10%"] and c.tr.msgs[-1]["t"] == "All done.", (pc.ran, c.tr.msgs[-1]))
p, h, b = s.reqs[1]
check(p == "/api/chat" and b["model"] == "gemma4:e4b" and b["stream"] is False and "x-goog-api-key" not in {k.lower() for k in h}, "ollama request")
roles = [m["role"] for m in b["messages"]]
check(roles == ["system", "user", "assistant", "tool", "user"], roles)
check(b["messages"][2]["tool_calls"][0]["function"]["arguments"] == {"command": "screenshot"}, "tool call echoed")
check(b["messages"][4]["images"][0] == base64.b64encode(PNG).decode(), "image sent with the tool result")
s.close()

# ---------- 10. only the newest screenshots stay in the conversation
hist = [{"k": "user", "text": "x"}]
for i in range(4):
    hist.append({"k": "model", "text": "", "calls": [{"id": "", "name": "pc", "command": "screenshot"}], "raw": None})
    hist.append({"k": "res", "items": [{"name": "pc", "id": "", "text": "ok", "img": "AAAA"}]})
body = ai.Gemini("k", "m").build("s", hist, True)
check(sum(1 for c_ in body["contents"] for p_ in c_["parts"] if "inlineData" in p_) == 2, "only 2 screenshots kept")
check(sum(1 for c_ in ai.Gemini("k", "m").build("s", hist, False)["contents"] for p_ in c_["parts"] if "inlineData" in p_) == 0, "none without vision")

# ---------- 11. new chat, wait command, history trim keeps pairs
s = Srv([gem_call("wait:1"), gem_text("waited")]); pc = FakePC(); c = make(s, pc); c.ask("wait"); wait(c)
check(pc.ran == [] and "Waited 1 s" in c.history[2]["items"][0]["text"], "wait is handled inside, never sent to the PC")
check(c.new_chat()[0] and c.history == [] and c.tr.msgs == [], "new chat"); s.close()
c = ai.Controller(lambda: {}, lambda: "", FakePC())
for i in range(30):
    c.history += [{"k": "user", "text": str(i)}, {"k": "model", "text": "", "calls": [{"id": "", "name": "pc", "command": "display"}], "raw": None}, {"k": "res", "items": []}]
c._trim()
check(len(c.history) <= 40 and c.history[0]["k"] == "user" and all(c.history[i]["k"] != "res" or c.history[i - 1]["k"] == "model" for i in range(1, len(c.history))), "trim keeps whole turns")

print(f"ai OK ({n} checks)")
