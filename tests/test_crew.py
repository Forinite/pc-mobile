"""Offline test of the owner's own teammates (pc/crew.py) and their part in the team (pc/team.py, pc/ai.py). Run: python3 tests/test_crew.py"""
import json, os, sys, tempfile, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pc"))
import ai, crew, guide, team
n = 0
def check(c, m=""):
    global n
    assert c, m
    n += 1
tmp = tempfile.mkdtemp(); path = os.path.join(tmp, "ai_crew.json")

# ---------- the list
c = crew.Crew(path); m, _ = c.put({"name": "  Quill\n ", "purpose": "spelling", "powers": ["final", "vote", "root"], "icon": "XX", "color": "red"})
check(m["name"] == "Quill" and m["powers"] == ["vote", "final"] and m["icon"] in crew.ICONS and m["color"] in crew.COLORS and crew.ID.match(m["id"]), m)
for bad in ({"name": "", "powers": ["vote"]}, {"name": "X", "powers": []}, {"name": "quill", "powers": ["vote"]}, {"name": "Reviewer", "powers": ["vote"]}, {"id": "../../x", "name": "X", "powers": ["vote"]}):
    check(c.put(bad)[0] is None, bad)
check(c.put(dict(m, name="Inky"))[0]["id"] == m["id"] and len(c.members) == 1 and crew.Crew(path).members == c.members, "change and read again")
c.put(dict(c.members[0], on=False)); check(c.active() == [], "bench")
for i in range(crew.MAX_CREW): last = c.put({"name": f"M{i}", "powers": ["advise"]})
check(last[0] is None and "full" in last[1], last)
check(crew.level(None) == (1, "Rookie", 0.0) and crew.level({"checks": 5, "catches": 0})[0] == 2 and crew.level({"checks": 2, "catches": 1})[0] == 2 and 0 <= crew.level({"checks": 999, "catches": 9})[2] < 1, "levels")
open(path, "w").write('{"members": [5, {"id": "crew_zz"}, {"id": "crew_aabbcc", "name": "Ok", "powers": ["vote"]}], "stats": {"x": {}, "operator": {"checks": -4, "catches": "a"}}}')
c = crew.Crew(path); check([x["name"] for x in c.members] == ["Ok"] and c.stats == {"operator": {"checks": 0, "catches": 0}}, c.stats)
for t in crew.TEMPLATES: check(set(t["powers"]) <= set(crew.POWERS) and t["icon"] in crew.ICONS and t["color"] in crew.COLORS and all(len(x) <= crew.MAX_NAME for x in t["names"]), t["key"])

# ---------- in a whole task, with fake models
def call(*cmds): return {"candidates": [{"content": {"parts": [{"functionCall": {"name": "pc", "args": {"reason": "because", "commands": list(cmds)}}}]}}]}
def text(t): return {"candidates": [{"content": {"parts": [{"text": t if isinstance(t, str) else json.dumps(t)}]}}]}
def pool(k): p = ai.KeyPool(os.path.join(tempfile.mkdtemp(), "k.json"), rpm=0); p.add(k * 30, k); return p
WISH = {"wants": "a letter", "complete_when": [], "not_wanted": [], "needs_action": True}
class Net:
    def __init__(self, op, vote=({"agree": True},), final=({"ok": True, "why": "fine"},), adv=({"status": "complete", "why": "seen"},)):
        self.q = {"op": list(op), "vote": list(vote), "final": list(final), "advfinal": list(adv)}; self.seen = []; self.lock = threading.Lock()
    def __call__(self, url, body, headers=None, timeout=90, method="POST"):
        s, u = body["systemInstruction"]["parts"][0]["text"], json.dumps(body["contents"])
        who = ("op" if "tools" in body else ("advise" if '"advice"' in s else "vote" if '"agree"' in s else "final") if "You are Quill, a specialist" in s
               else "wish" if '"needs_action"' in s else "advfinal" if '"needs_owner"' in s else "plan" if "Break it into steps" in u else "done" if '"done"' in s else "yes")
        with self.lock:
            self.seen.append((who, headers["x-goog-api-key"], url, s, u))
            if who in self.q: r = self.q[who].pop(0) if len(self.q[who]) > 1 else self.q[who][0]
            else: r = {"advise": {"advice": "Use the template"}, "wish": WISH, "plan": {"steps": []}, "done": {"done": True, "why": "seen"}, "yes": {"agree": True}}[who]
        if isinstance(r, Exception): raise r
        return r if "candidates" in r else text(r)
    def of(self, who): return [s for s in self.seen if s[0] == who]
def go(net, powers=("advise", "vote", "final"), own_keys=True):
    ran, box = [], crew.Crew(os.path.join(tempfile.mkdtemp(), "c.json")); g = guide.Guide(os.path.join(tempfile.mkdtemp(), "g")); g.install("1")
    q, _ = box.put({"name": "Quill", "purpose": "Checks spelling", "powers": list(powers)}); g.write_member(q["id"], "READ EVERY WORD TWICE")
    ctl = ai.Controller(lambda: {"provider": "gemini", "model": "m", "mode": "free", "team": True, "max_steps": 8, "team_models": {q["id"]: "special"}}, lambda: "", lambda x: ran.append(x) or (True, "did " + x, None),
                        post=net, sleep=lambda s: None, pool=pool("O"), guide=g, pools={q["id"]: pool("Q")} if own_keys else {}, crew=box)
    ctl.ask("write a letter"); end = time.time() + 20
    while ctl.busy() and time.time() < end: time.sleep(0.01)
    return ctl, ran, box, q
net = Net([call("click"), text("done")]); ctl, ran, box, q = go(net); chat = "\n".join(x["t"] for x in ctl.tr.msgs)
check(ran == ["click"] and "Quill advises: Use the template" in chat and "Quill agrees" in chat and "Quill accepts the result" in chat, chat)
check("Use the template" in net.of("op")[0][4], "the operator hears the advice")
v = net.of("vote")[0]; check(v[1] == "Q" * 30 and "/special:" in v[2] and "READ EVERY WORD TWICE" in v[3] and "Checks spelling" in v[3], "own key, model, purpose and instructions")
check(box.stats[q["id"]] == {"checks": 3, "catches": 0} and box.stats["operator"]["checks"] == 1 and box.stats["reviewer"]["checks"] == 2, box.stats)
net = Net([call("click"), call("enter"), text("done")], vote=[{"agree": False, "why": "typo", "fix": ""}, {"agree": True}]); ctl, ran, box, q = go(net)
check(ran == ["enter"] and "Quill: typo" in net.of("op")[1][4] and box.stats[q["id"]]["catches"] == 1, (ran, box.stats))
net = Net([call("click"), text("done"), call("enter"), text("done")], final=[{"ok": False, "why": "no date"}, {"ok": True}], adv=[{"status": "not_complete", "why": "no date"}, {"status": "complete"}]); ctl, ran, box, q = go(net)
check(ran == ["click", "enter"] and "Quill: no date" in net.of("advfinal")[0][4] and "TEAMMATES" not in net.of("advfinal")[1][4], "the advocate hears it and decides")
net = Net([call("click"), text("done"), text("done")], final=[{"ok": False, "why": "no date"}, {"ok": True}], adv=["?"]); ctl, ran, box, q = go(net)
check(len(net.of("op")) == 3 and "no date" in net.of("op")[2][4], "without the advocate an objection still counts")
net = Net([call("click"), text("done")], vote=[ai.ProviderError("down", fatal=True)]); ctl, ran, box, q = go(net, powers=["vote"], own_keys=False)
check(ran == ["click"] and not net.of("advise") and not net.of("final") and net.of("vote")[0][1] == "O" * 30, "a teammate that is down stops nothing; without keys it uses the operator's")
print(f"crew OK ({n} checks)")
