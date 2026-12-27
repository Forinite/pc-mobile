"""Offline test of the terminal agent (pc/pilot_cli.py) with a fake model and real files and shell. Run: python3 tests/test_pilot_cli.py"""
import os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc"))
import ai, pilot_cli as pc
n = 0
def check(c, m=""):
    global n
    assert c, m
    n += 1

# --- what runs without asking
for c in ("git status", "git log --oneline -5", "ls", "dir src", "Get-ChildItem"): check(pc.only_looks(c), c)
for c in ("", "rm x", "git push", "git", "git -c a=b status", "ls; rm x", "ls | rm", "ls\nrm x", "ls $(rm x)", "ls `rm x`", "git diff --output=x", "git diff --ext-diff",
          "ls \\\\evil\\share", "ls //evil/share", "ls > x", "ls & rm x", "cat .env"): check(not pc.only_looks(c), c)
check("\x1b" not in pc.printable("a\x1b[2Kb") and "\r" not in pc.printable("rm x\rls") and pc.printable("é ok\n") == "é ok\n", "terminal codes")

with tempfile.TemporaryDirectory() as tmp:
    root, other = os.path.join(tmp, "proj"), os.path.join(tmp, "proj2")
    os.makedirs(os.path.join(root, "src")); os.makedirs(other)
    def put(p, t):
        with open(p, "w", encoding="utf-8", newline="") as f: f.write(t)
    def get(p):
        with open(p, encoding="utf-8", newline="") as f: return f.read()
    put(os.path.join(root, "src", "a.py"), "x = 1\r\ny = 2\r\n"); put(os.path.join(root, ".env"), "PASS=hunter2"); put(os.path.join(other, "o.txt"), "outside")
    asked, answer = [], [True]
    t = pc.Tools(root, lambda title, d: asked.append((title, d)) or answer[0])
    r = lambda name, **a: t.run(name, a)[0]
    # --- looking inside the project asks nothing, outside and secrets do
    check("a.py" in r("list_files") and "a.py:2: y = 2" in r("search", regex="Y =") and "1\tx = 1" in r("read_file", path="src/a.py") and not asked, asked)
    check("hunter2" not in r("search", regex="PASS") and not asked, "secrets are not searched")
    answer[0] = "not that one"
    for p in ("../proj2/o.txt", os.path.join(other, "o.txt"), ".env"): check("said no: not that one" in r("read_file", path=p), p)
    check(len(asked) == 3 and "said no" in r("list_files", path=".."), asked)
    # --- a refusal changes nothing
    check("said no" in r("edit_file", path="src/a.py", old_text="x = 1", new_text="x = 9") and "said no" in r("write_file", path="new/b.txt", content="hi")
          and "said no" in r("shell", command="echo hi > made.txt", why="w"), "refused")
    check(get(os.path.join(root, "src", "a.py")) == "x = 1\r\ny = 2\r\n" and not os.path.exists(os.path.join(root, "new")) and not os.path.exists(os.path.join(root, "made.txt")), "nothing changed")
    # --- approved
    answer[0] = True
    check("Changed" in r("edit_file", path="src/a.py", old_text="x = 1\ny = 2", new_text="x = 3\ny = 4") and get(os.path.join(root, "src", "a.py")) == "x = 3\r\ny = 4\r\n", "CRLF kept")
    check("0 times" in r("edit_file", path="src/a.py", old_text="zz", new_text="") and "2 times" in r("edit_file", path="src/a.py", old_text=" = ", new_text="") and "0 times" in r("edit_file", path="src/a.py", old_text="", new_text="q"), "must be unique")
    check("Saved" in r("write_file", path="new/b.txt", content="é\n") and get(os.path.join(root, "new", "b.txt")) == "é\n", "write")
    # --- the real shell
    o = r("shell", command='echo "a b é"', why="w"); check("a b é" in o and "[exit code 0]" in o, o)
    o = r("shell", command="exit 3", why="w"); check("[exit code 3]" in o, o)
    t0 = time.time(); o = r("shell", command="echo before; sleep 90", why="w", timeout=20); check("stopped after 20 s" in o and "before" in o and time.time() - t0 < 60, o)   # (a busy PC needs long to start PowerShell)
    check("no tool" in r("shell_x") and "Missing" in r("read_file") and "Error" in r("read_file", path="nope") and "Error" in r("search", regex="("), "bad calls")
    # --- PC commands
    sent = []; t.pc = lambda c: sent.append(c) or (True, "done", "IMG"); asked.clear()
    check(t.run("pc", {"command": "screenshot"}) == ("done", "IMG") and not asked, "looking is free")
    r("pc", command="keys:ctrl+w"); check(len(asked) == 1 and len(sent) == 2, asked)
    check("not a PC Pilot command" in r("pc", command="aikey:list") and len(sent) == 2, "never the keys")

    # --- a whole task with a fake Gemini
    bodies, replies, typed = [], [], []
    def call(name, **a): return {"candidates": [{"content": {"parts": [{"functionCall": {"name": name, "args": a}, "thoughtSignature": "SIG"}]}}]}
    def say(x): return {"candidates": [{"content": {"parts": [{"text": x}]}}]}
    def post(url, body, headers=None, **k):
        bodies.append(body); x = replies.pop(0)
        if isinstance(x, BaseException): raise x
        return x
    class Quiet(pc.Screen):
        def out(self, text="", code=""): typed.append(text)
    pool = ai.KeyPool(os.path.join(tmp, "k.json"), env_key="K" * 30, rpm=0)
    def session(answers=(), **k):
        it = iter(answers); bodies.clear(); typed.clear()
        return pc.Session(root, {"provider": "gemini", "model": "m"}, pool, Quiet(False), post=post, ask=lambda q: next(it), **k)
    s = session(["y"]); replies[:] = [call("read_file", path="src/a.py"), call("edit_file", path="src/a.py", old_text="x = 3", new_text="x = 5"), say("Done.")]
    check(s.run("set x to 5") and "x = 5" in get(os.path.join(root, "src", "a.py")) and "\nDone.\n" in typed, typed)
    check([f["name"] for f in bodies[0]["tools"][0]["functionDeclarations"]] == [x["name"] for x in pc.TOOLS], "own tools")
    check(bodies[1]["contents"][1]["parts"][0]["thoughtSignature"] == "SIG" and "x = 3" in bodies[1]["contents"][2]["parts"][0]["functionResponse"]["response"]["result"], "history")
    s = session(["use z instead", "a"]); replies[:] = [call("write_file", path="y.txt", content="1"), call("write_file", path="z.txt", content="1"), call("write_file", path="z2.txt", content="1"), say("ok")]
    s.run("make a file"); check("use z instead" in str(bodies[1]) and not os.path.exists(os.path.join(root, "y.txt")) and os.path.exists(os.path.join(root, "z2.txt")) and s.yes, "answers")
    s = session(interactive=False); replies[:] = [call("write_file", path="q.txt", content="1"), say("could not")]
    s.run("x"); check(not os.path.exists(os.path.join(root, "q.txt")), "one-shot never changes without --yes")
    s = session(); replies[:] = [ai.ProviderError("bad", fatal=True), say("hello")]
    check(not s.run("hi") and s.ctl.history == [] and s.run("hi") and len(s.ctl.history) == 2, "an error leaves a clean conversation")
    # Ctrl+C inside a step: every call still gets an answer
    def boom(q): raise KeyboardInterrupt
    s = session(); s.ask_line = boom; replies[:] = [call("write_file", path="q.txt", content="1"), say("fine")]
    check(not s.run("x") and s.ctl.history[-1]["k"] == "res" and "Stopped" in s.ctl.history[-1]["items"][0]["text"] and s.run("go on"), "stop")
    check(s.command("/model abc") and s.cfg["model"] == "abc" and s.command("/new") and s.ctl.history == [] and s.command("!echo yo") and "yo" in s.ctl.history[0]["text"] and not s.command("/exit"), "commands")

# --- the link to the app, over the real MCP server
import mcpsrv
srv = mcpsrv.Server(lambda c: (c != "keys:boom", "did " + c, b"PNG" if c == "screenshot" else None), lambda c, tier: True, lambda: "full", lambda: "TOK", port=0)
srv.start(0); find = pc.mcp_stdio.find_settings; pc.mcp_stdio.find_settings = lambda ed=None: (srv.port, "TOK")
link = pc.pc_link(); check(link is not None, "found")
ok, text, img = link("window:active"); check(ok and "did window:active" in text and img is None, text)
check(link("screenshot")[2] == "UE5H" and not link("keys:boom")[0], "picture and failure")
srv.stop(); check(pc.pc_link() is None, "app closed"); pc.mcp_stdio.find_settings = find
print(f"pilot cli OK ({n} checks)")
