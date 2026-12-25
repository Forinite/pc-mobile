"""Offline test of the AI's thoughts and memory. Run: python3 tests/test_memory.py"""
import json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc")); os.environ.setdefault("PCR_EDITION", "pilot")
import ai

n = 0
def check(c, m):
    global n
    assert c, m
    n += 1

path = os.path.join(tempfile.mkdtemp(), "mem.json")
m = ai.Memory(path)
ok, t = m.add("like", "Short answers, no emojis");          check(ok and m.items[0]["by"] == "ai" and m.ver == 1, t)
check(m.add("like", "short answers, NO emojis")[1].startswith("already"), "no duplicates, any case")
check(m.add("avoid", "Never close my browser tabs")[0] and m.items[1]["kind"] == "dont", "aliases: avoid -> dont")
check(not m.add("fact", "my password: hunter2")[0] and not m.add("fact", "key AIza" + "x" * 30)[0], "secrets are refused")
check(not m.add("weird", "text here")[0] and not m.add("like", "ab")[0], "bad kind / empty")
check(m.add("fact", "x" * 500)[0] and len(m.items[-1]["text"]) == ai.Memory.MAX_TEXT, "notes are cut short")
check("\n" not in m.add("fact", "line one\nline two\nline three")[1], "one line per note")
m2 = ai.Memory(path); check([i["text"] for i in m2.items] == [i["text"] for i in m.items], "saved on disk and loaded again")
blk = m.prompt_block()
check(blk.index("dont:") < blk.index("like:") < blk.index("fact:") and f"[{m.items[0]['id']}]" in blk, blk)
check(m.forget(m.items[1]["id"])[0] and not any(i["kind"] == "dont" for i in m.items), "forget by id")
check(m.forget("short answers")[0] and not m.forget("nothing like this")[0], "forget by words")
m.add("fact", "Lives in Lagos"); m.add("fact", "Lives in Lagos too")
check("more than one" in m.forget("lives in lagos")[1], "ambiguous words are reported")
m.add("task", "step 1 done"); check(m.clear("task") == 1 and not any(i["kind"] == "task" for i in m.items), "task notes can be cleared alone")
m.ai_may_write = False
check(not m.add("like", "something new")[0] and m.add("like", "something new", by="you")[0], "the owner can stop the AI saving, and still add notes by hand")
m.ai_may_write = True
for i in range(200): m.add("fact", f"fact number {i}")
check(len(m.items) == ai.Memory.MAX_ITEMS and not m.add("fact", "one more")[0], "memory is capped")
check(len(m.prompt_block()) <= ai.Memory.PROMPT_CHARS + 120, "what goes to the model is capped")
check(ai.run_memory_command(m, "remember", "just a plain note without a kind", "you")[0] and m.items[-1]["kind"] == "fact" if len(m.items) < 80 else True, "no kind = fact")

# ---- the agent
def fc(*cmds, text=""):
    parts = ([{"text": text}] if text else []) + [{"functionCall": {"name": "pc", "args": {"command": c}}} for c in cmds]
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}]}
def txt(s_): return {"candidates": [{"content": {"role": "model", "parts": [{"text": s_}]}, "finishReason": "STOP"}]}
class Srv:
    def __init__(self, replies):
        self.replies, self.bodies = list(replies), []
        outer = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                outer.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                body = outer.replies.pop(0) if len(outer.replies) > 1 else outer.replies[0]
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(json.dumps(body).encode())
        self.httpd = HTTPServer(("127.0.0.1", 0), H); self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self): self.httpd.shutdown()
def make(srv, mem, steps=3):
    cfg = {"provider": "gemini", "model": "m", "mode": "normal", "max_steps": steps, "vision": True, "gemini_base": srv.url}
    ran = []
    c = ai.Controller(lambda: cfg, lambda: "KEY", lambda cmd: (ran.append(cmd) or True, "done " + cmd, None), sleep=lambda s_: time.sleep(0.01), memory=mem)
    c.ran = ran
    return c
def finish(c):
    end = time.time() + 15
    while c.busy() and time.time() < end: time.sleep(0.02)
    assert not c.busy()
def roles(c): return [(m_["r"], m_["t"]) for m_ in c.tr.msgs]

mem = ai.Memory(os.path.join(tempfile.mkdtemp(), "m.json"))
mem.add("dont", "Do not open Edge", by="you")
# notes + thoughts cost no steps (max_steps=3 but 2 real commands + the answer after 3 note-only turns still run); thoughts show as 't'; real commands still reach the PC
s = Srv([fc("think:plan: open the calculator, then type 2+2"), fc("remember:like:Wants short replies"), fc("think:now act", "volume:10", text="Starting with the volume"),
         fc("volume:20"), txt("All done")])
c = make(s, mem, steps=3); c.ask("go"); finish(c)
r = roles(c)
check(c.ran == ["volume:10", "volume:20"], c.ran)
check(("t", "plan: open the calculator, then type 2+2") in r and ("t", "Starting with the volume") in r and r[-1] == ("a", "All done"), r)
check(not any(x[0] == "c" and x[1].startswith(("think", "remember")) for x in r), "notebook calls are not shown as commands")
check(any(x[0] == "t" and "Saved" in x[1] and "short replies" in x[1] for x in r) and any(i["text"] == "Wants short replies" and i["by"] == "ai" for i in mem.items), r)
check("Do not open Edge" in json.dumps(s.bodies[0]) and "NOTES YOU KEPT" in json.dumps(s.bodies[0]), "saved notes are in the instructions the model gets")
check(not any(x[0] == "s" and "Stopped after" in x[1] for x in r), "no step-limit message")
s.close()
# an endless thinker is cut off by the step cap anyway
s = Srv([fc("think:hmm")]); c = make(s, ai.Memory(), steps=3); c.ask("go"); finish(c)
check(any("Stopped after 3 steps" in x[1] for x in roles(c)) and len(s.bodies) <= 10, (len(s.bodies), roles(c)[-2:])); s.close()
# the owner switched off saving by the AI
mem2 = ai.Memory(); mem2.ai_may_write = False
s = Srv([fc("remember:like:x y z"), txt("ok")]); c = make(s, mem2); c.ask("go"); finish(c)
check(not mem2.items and any(x[0] == "x" and "switched off" in x[1] for x in roles(c)), roles(c)); s.close()
# new chat drops the task notes, keeps the rest
mem3 = ai.Memory(); mem3.add("task", "scratch"); mem3.add("like", "keeps")
c = make(Srv([txt("x")]), mem3); c.new_chat(); check([i["text"] for i in mem3.items] == ["keeps"], "new chat clears task notes only")
# classify
check(ai.classify("think:x") == "safe" and ai.classify("remember:like:x") == "safe" and ai.classify("forget:x") == "safe" and ai.classify("memory:list") == "bad", "tiers")
print(f"memory OK ({n} checks)")
