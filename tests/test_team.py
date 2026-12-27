"""Offline test of the AI team (pc/team.py), the instruction files (pc/guide.py) and how pc/ai.py uses them, with fake models and a fake PC.
Run:  python3 tests/test_team.py"""
import json, os, sys, tempfile, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pc"))
import ai, desk, guide, team
n = 0
def check(c, m):
    global n
    assert c, m
    n += 1

# ---------- the instruction files
d = os.path.join(tempfile.mkdtemp(), "ai_guide"); g = guide.Guide(d)
up, kept = g.install("1")
check(set(up) == set(guide.DEFAULTS) and not kept, (up, kept))
check(g.install("1") == ([], []), "nothing to do the second time")
open(g.path("reviewer"), "w").write("my own reviewer text")
check(g.prompt("reviewer").startswith("my own reviewer text"), "an edit counts at once, without a restart")
g.install("2"); check(g.text("reviewer") == "my own reviewer text", "a newer app keeps an edited file")
new = {k: guide.DEFAULTS[k] + "\nNEWER" for k in guide.UPDATABLE}; new["lessons"] = "x" * 200
ok, msg = g.update_from_web(fetch=lambda u: json.dumps(new))
check(ok and "operator" in msg and "Kept your edited version of: reviewer" in msg and g.text("operator").endswith("NEWER"), msg)
check("xxxx" not in g.text("lessons"), "lessons are never replaced")
check(g.install("2") == ([], []) and g.text("operator").endswith("NEWER"), "a restart does not roll the update back")
check(not g.update_from_web(fetch=lambda u: "<html>")[0] and not g.update_from_web(fetch=lambda u: "{}")[0], "bad downloads are refused")
check("# Lessons" not in g.prompt("operator"), "no lessons, no lesson block")
check(g.add_lesson("Use pc paste for text")[0] and "- Use pc paste for text" in g.prompt("planner"), "a lesson reaches every role")
check(g.suggest(["Always look before clicking"]) == 1 and g.suggest(["Always look before clicking"]) == 0, "suggested once")
check("Always look before clicking" not in g.prompt("operator"), "a suggested lesson is not used by itself")
os.remove(g.path("planner")); check(g.text("planner") == guide.DEFAULTS["planner"].strip(), "a missing file falls back to the built-in text")
repo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "guide", "guide.json")
web = json.load(open(repo, encoding="utf-8"))
check(web == {k: guide.DEFAULTS[k] for k in guide.UPDATABLE}, "guide.json and guide_texts.py agree (run: python guide/publish.py --check)")
for part in guide.UPDATABLE:
    check(open(os.path.join(os.path.dirname(repo), part + ".md"), encoding="utf-8-sig").read().replace("\r\n", "\n").strip() == web[part].strip(), f"guide/{part}.md is published (run: python guide/publish.py --check)")

# ---------- reading answers
check(team.parse_json('```json\n{"agree": true}\n```') == {"agree": True} and team.parse_json('Sure: {"a": 1} ok') == {"a": 1} and team.parse_json("no") is None, "json")
check(team.as_bool("Yes") is True and team.as_bool("object") is False and team.as_bool("maybe") is None and team.as_bool(None) is None, "bools")
c = ai.read_call("pc", {"commands": ["click", " ", "enter"], "reason": "r"})
check(c["commands"] == ["click", "enter"] and c["command"] == "click", c)
check(ai.read_call("pc", {"command": "click"})["commands"] == ["click"] and ai.read_call("pc", {"commands": "click"})["commands"] == ["click"], "both forms")
for t, want in (("scroll:down", "input"), ("window:list", "safe"), ("window:focus:x", "input"), ("window:max:x", "input"), ("window:close:x", "ask"), ("app:open:x", "ask"), ("app:find:x", "safe"), ("guide:lesson:x", "bad")):
    check(ai.classify(t) == want, (t, ai.classify(t)))
check([a[0] for a in desk.pick([("Notepad", 1), ("Notepad++", 2)], "notepad", lambda a: a[0])] == ["Notepad"], "the exact name wins")
check(desk.pick(["Untitled - Notepad"], "pad untitled") and not desk.pick(["a"], ""), "words in any order")

# ---------- the whole loop with fake models
def call(*cmds, reason="because"):
    return {"candidates": [{"content": {"parts": [{"functionCall": {"name": "pc", "args": {"reason": reason, "commands": list(cmds)}}}]}}]}
def text(t): return {"candidates": [{"content": {"parts": [{"text": t if isinstance(t, str) else json.dumps(t)}]}}]}
YES, NO = {"agree": True, "why": "fine"}, {"agree": False, "why": "wrong window", "fix": "window:focus:Notepad"}
PLAN, DONE = {"steps": [{"do": "Notepad is in front", "how": "window:focus", "check": "title"}]}, {"done": True, "why": "seen"}
WISH, FINAL = {"wants": "hello in Notepad", "complete_when": ["hello is visible"], "not_wanted": [], "needs_action": True}, {"status": "complete", "wants": "hello", "why": "seen by the advocate"}

class Net:
    """The model server: answers by role. Every role has its own list of answers; the last one repeats."""
    def __init__(self, op, rev=(YES,), pla=(YES,), done=(DONE,), plan=(PLAN,), wish=(WISH,), adv=(YES,), final=(FINAL,)):
        self.q = {"op": list(op), "rev": list(rev), "pla": list(pla), "done": list(done), "plan": list(plan), "wish": list(wish), "adv": list(adv), "final": list(final)}; self.seen = []; self.lock = threading.Lock()
    def __call__(self, url, body, headers=None, timeout=90, method="POST"):
        sysm = body["systemInstruction"]["parts"][0]["text"]
        who = "op" if "tools" in body else ("wish" if '"needs_action"' in sysm else "final" if '"needs_owner"' in sysm else "adv" if "You are the ADVOCATE" in sysm else "plan" if "Break it into steps" in json.dumps(body) else "done" if '"done"' in sysm else "rev" if "You are the REVIEWER" in sysm else "pla")
        with self.lock:
            self.seen.append((who, headers["x-goog-api-key"], url, body))
            r = self.q[who].pop(0) if len(self.q[who]) > 1 else self.q[who][0]
        if isinstance(r, Exception): raise r
        return r if "candidates" in r else text(r)
    def n(self, who): return sum(1 for s in self.seen if s[0] == who)

def pool(*keys):
    p = ai.KeyPool(os.path.join(tempfile.mkdtemp(), "k.json"), rpm=0)
    for k in keys: p.add(k * 30, k)
    return p
class PC:
    def __init__(self, fail=()): self.ran, self.fail = [], fail
    def __call__(self, t):
        self.ran.append(t); return (t not in self.fail), "did " + t, (b"png" if t == "screenshot" else None)
def go(net, pc=None, ask="write hello", answer=None, pools=None, **cfg):
    pc = pc or PC(); logs = []
    c = ai.Controller(lambda: {"provider": "gemini", "model": "m", "mode": "free", "max_steps": 12, "vision": True, "team": True, **cfg}, lambda: "", pc, post=net, sleep=lambda s: time.sleep(0.001),
                      pool=pool("o", "p"), guide=g, pools=pools if pools is not None else {"reviewer": pool("r", "s"), "planner": pool("t", "u"), "advocate": pool("v", "w")}, on_log=logs.append)
    c.ask(ask); end = time.time() + 15
    while c.busy() and time.time() < end:
        if c.tr.pend and answer is not None: c.answer(answer)
        time.sleep(0.005)
    check(not c.busy(), "the task ends")
    c.logs = logs
    return c, pc
chat = lambda c: "\n".join(m["t"] for m in c.tr.msgs)

net = Net([call("window:focus:Notepad", "paste:hello", "screenshot"), text("Done, I see hello.")])
c, pc = go(net)
check(pc.ran == ["window:focus:Notepad", "paste:hello", "screenshot"], pc.ran)
check((net.n("wish"), net.n("plan"), net.n("rev"), net.n("pla"), net.n("adv"), net.n("done"), net.n("final")) == (1,) * 7, "one agreement covers the whole sequence")
keys = {w: {s[1][0] for s in net.seen if s[0] == w} for w in ("op", "rev", "pla", "done", "wish", "adv", "final")}
check("select:all" in [s for s in net.seen if s[0] == "rev"][0][3]["systemInstruction"]["parts"][0]["text"], "the reviewer knows the commands")
check(keys == {"op": {"o"}, "rev": {"r"}, "pla": {"t"}, "done": {"r"}, "wish": {"v"}, "adv": {"v"}, "final": {"v"}}, f"every role uses its own keys: {keys}")
done_body = [s for s in net.seen if s[0] == "done"][0][3]
check(any("inlineData" in p for p in done_body["contents"][0]["parts"]), "the reviewer sees the newest screenshot")
check("Plan: 1. Notepad is in front" in chat(c) and "Reviewer agrees" in chat(c) and "Reviewer confirms" in chat(c), chat(c))
check(any(r.get("verdict") == "agree" for r in c.logs) and any(r.get("ran") == "paste:hello" for r in c.logs), "the training log")

net = Net([call("paste:hello"), call("window:focus:Notepad", "paste:hello"), text("Done.")], rev=[NO, YES])
c, pc = go(net)
check(pc.ran == ["window:focus:Notepad", "paste:hello"], f"the rejected step never ran: {pc.ran}")
op2 = json.dumps([s for s in net.seen if s[0] == "op"][1][3])
check("NOT RUN" in op2 and "wrong window" in op2 and "window:focus:Notepad" in op2, "the operator gets the objection and the suggested fix")
check("THE DISCUSSION ABOUT THIS STEP" in json.dumps([s for s in net.seen if s[0] == "rev"][1][3]), "the reviewers remember the discussion")

same = {"agree": False, "why": "type first", "fix": "1. window:focus:Notepad\n2. paste:hello"}
net = Net([call("window:focus:Notepad", "paste:hello"), text("Done.")], pla=[same]); c, pc = go(net)
check(pc.ran == ["window:focus:Notepad", "paste:hello"] and net.n("pla") == 1, "an objection that suggests the same commands is an agreement")
net = Net([call("paste:hello"), call("window:focus:Notepad", "paste:hello"), text("Done.")], rev=[dict(same), {"agree": False, "why": "hm", "fix": "enter"}]); c, pc = go(net)
check(pc.ran == ["window:focus:Notepad", "paste:hello"] and net.n("rev") == 2, "it cannot reject what it asked for before")
check(team.bare(["paste:a", "enter"]) != team.bare(["paste:ab", "enter"]), "different text is a different proposal")

for yes in (False, True):
    net = Net([call("click"), call("click"), call("click"), text("I stopped.")], pla=[NO])
    if yes: net.q["op"] = [call("click"), call("click"), text("ok")]
    c, pc = go(net, answer=yes, team_rounds=2)
    check(pc.ran == (["click"] if yes else []), f"no agreement: the owner decides, even in 'never ask' mode ({yes}): {pc.ran}")
    check("could not agree" in chat(c), chat(c))

net = Net([call("screenshot"), call("volume:30"), text("ok")]); c, pc = go(net)
check(net.n("rev") == 0 and pc.ran == ["screenshot", "volume:30"], "looking and harmless settings need no agreement")
net = Net([call("screenshot"), text("ok")]); go(net, team_every=True); check(net.n("rev") == 1, "unless every step is to be checked")

net = Net([call("click", "paste:x", "enter"), text("sorry")]); c, pc = go(net, PC(fail=("paste:x",)))
check(pc.ran == ["click", "paste:x"], "a sequence stops at the first failure")
check("rest of the sequence was NOT run: enter" in json.dumps([x for x in net.seen if x[0] == "op"][-1][3]), "and the operator is told")

boom = ai.ProviderError("down", fatal=True)
net = Net([call("click"), text("ok")], rev=[boom], pla=[boom], done=[boom], plan=[boom], wish=[boom], adv=[boom], final=[boom]); c, pc = go(net, answer=False)
check(pc.ran == [] and "Nobody could check" in chat(c), "nobody can check: ask the owner")
net = Net([call("click"), text("ok")], rev=[boom], done=[boom]); c, pc = go(net); check(pc.ran == ["click"], "one of them is enough when the other is unreachable")
net = Net([call("click"), text("ok")], rev=[text("hmm"), YES]); c, pc = go(net); check(pc.ran == ["click"] and net.n("rev") == 2, "an unreadable answer is asked for again")

net = Net([call("click"), text("done"), call("enter"), text("really done")], done=[{"done": False, "missing": "press enter", "lessons": ["Press enter after pasting an address"]}, DONE], final=[{"status": "not_complete", "wants": "the page open", "why": "only the address is typed"}, FINAL])
c, pc = go(net); check(pc.ran == ["click", "enter"] and c.tr.msgs[-1]["t"].endswith("seen by the advocate"), "an unfinished task goes back to the operator")
TALK = dict(WISH, needs_action=False)
net = Net([text("Hello!")], plan=[{"steps": []}], wish=[TALK]); c, pc = go(net, ask="hi"); check(net.n("done") == 0 and net.n("final") == 0 and "Hello!" in chat(c), "small talk is not reviewed")

net = Net([call("click"), text("ok")]); c, pc = go(net, mode="normal", pools={}); check(pc.ran == ["click"] and {s[1][0] for s in net.seen} == {"o"}, "roles without keys borrow the operator's")
net = Net([call("app:open:x"), text("ok")]); c, pc = go(net, mode="normal", answer=False); check(pc.ran == [], "agreement of the team does not replace the owner's approval")
net = Net([call("powershell:x"), text("ok")]); c, pc = go(net); check(pc.ran == [] and net.n("rev") == 0, "unknown commands never reach the PC")
net = Net([call(*["click"] * 7), text("ok")]); c, pc = go(net); check(pc.ran == [], "too long a sequence")

# ---------- the advocate
body = lambda net, who, i=0: json.dumps([s for s in net.seen if s[0] == who][i][3])
NOTYET = {"status": "not_complete", "wants": "the start of the download confirmed", "why": "'Downloading webpage' is not the download"}
net = Net([call("enter"), text("It started."), call("wait:1", "screenshot"), text("Now at 3%.")], final=[NOTYET, FINAL]); c, pc = go(net)
check(net.n("done") == 2 and "screenshot" in pc.ran, "the advocate overrules a reviewer who says done")
back = body(net, "op", 2); check("the start of the download confirmed" in back and "is not the download" in back, "the operator hears the wish and why it is not complete")
check([r["final_check"] for r in c.logs if "final_check" in r] == ["not_complete", "complete"], "the final decisions are in the log")
net = Net([call("click"), text("ok")], done=[{"done": False, "missing": "x"}]); c, pc = go(net); check(net.n("op") == 2 and "Advocate: complete" in chat(c), "it also has the final say the other way round")
net = Net([text("All done!"), call("click"), text("Now really.")], final=[NOTYET, FINAL]); c, pc = go(net); check(pc.ran == ["click"], "a claim without any command is checked too")
net = Net([call("click"), text("done")], final=[NOTYET]); c, pc = go(net); check("NOT CONFIRMED AS COMPLETE" in c.tr.msgs[-1]["t"] and net.n("final") == team.MAX_SENT_BACK + 1, "it ends with a clear warning")
net = Net([call("click"), text("Please enter the code.")], final=[{"status": "needs_owner", "why": "a code", "owner_step": "enter the code"}]); c, pc = go(net); check(net.n("op") == 2 and "NOT complete yet, this needs you" in chat(c), "only the owner can go on")
net = Net([call("click"), text("ok")], final=[boom], done=[{"done": False, "missing": "y"}, DONE]); c, pc = go(net); check(net.n("done") == 2, "without the advocate the reviewer decides")
net = Net([call("click"), text("ok"), text("ok")], final=[dict(FINAL, parts=[{"part": "download started", "means": "page is read", "proof": "only_begun"}]), FINAL]); c, pc = go(net)
check(net.n("final") == 2 and "download started: page is read" in body(net, "op", 2), "its own list of proofs counts more than its verdict")
net = Net([call("click"), text("ok"), text("ok")], final=[dict(FINAL, errors="Account does not exist"), FINAL]); c, pc = go(net); check(net.n("final") == 2, "an open error is not complete")
net = Net([call("click"), text("ok"), text("ok")], final=[{"status": "needs_owner", "why": "hard"}, FINAL]); c, pc = go(net); check(net.n("final") == 2, "needs_owner without a reason does not count")
OFF = {"agree": False, "why": "The owner wants the profile Chance, this is Fortune"}
net = Net([call("click"), call("enter"), text("ok")], adv=[OFF, YES]); c, pc = go(net); check(pc.ran == ["enter"] and "the profile Chance" in body(net, "op", 1), "drifting away is stopped, with the wish")
net = Net([call("click"), text("ok")], adv=[boom]); c, pc = go(net); check(pc.ran == ["click"], "an unreachable advocate does not block the work")
net = Net([call("click"), text("ok")], rev=[boom], pla=[boom]); c, pc = go(net, answer=False); check(pc.ran == [], "its yes alone is not a check")
net = Net([text("Which profile?")], wish=[TALK]); c, pc = go(net, ask="Make a Render account on my Chance profile")
c.ask("You are free to proceed"); end = time.time() + 15
while c.busy() and time.time() < end: time.sleep(0.005)
w = body(net, "wish", 1); check("Chance profile" in w and "Which profile?" in w and "free to proceed" in w, "it reads the whole chat, not only the last message")
check("ALL COMMANDS" not in w and "# Recipes" not in w, "it is not told how things are done")
c.new_chat(); check(c.chat == [], "a new chat starts clean")
long = [("Owner", "FIRST " + "a" * 1400)] + [("AI", "b" * 900)] * 60 + [("Owner", "LAST")]
t = team.chat_text(long); check(len(t) < team.CHAT_CHARS + 200 and "FIRST" in t and t.endswith("LAST") and "left out" in t, "a long chat keeps its beginning and end")

lim = ai.ProviderError("limit", retry_after=30, kind="limit")
net = Net([call("click"), text("ok")], rev=[lim, YES]); c, pc = go(net); check([s[1][0] for s in net.seen if s[0] == "rev"] == ["r", "s"], "the reviewer switches to its second key")
drop = ai.ProviderError("no internet", retry_after=0.01, kind="net")
net = Net([drop, call("click"), drop, text("ok")]); c, pc = go(net); check(pc.ran == ["click"] and "Trying again" in chat(c), "a short loss of the internet does not end the task")
net = Net([{"candidates": [{"content": {"parts": [{"functionCall": {"name": "pc", "args": {"command": "click"}}}]}}]}, text("ok")]); c, pc = go(net, team=False)
check(pc.ran == ["click"] and {s[0] for s in net.seen} == {"op"} and "YOUR TEAM" not in net.seen[0][3]["systemInstruction"]["parts"][0]["text"], "team off = as before")
print(f"team OK ({n} checks)")
