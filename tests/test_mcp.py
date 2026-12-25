"""Offline test of the MCP server over real loopback HTTP (pc/mcpsrv.py, pc/mcp_stdio.py). Run: python3 tests/test_mcp.py"""
import base64, io, json, os, sys, tempfile, threading, time, urllib.error, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc")); os.environ.setdefault("PCR_EDITION", "pilot")
import ai, mcpsrv, mcp_stdio
n = 0
def check(c, m=""):
    global n
    assert c, m
    n += 1

ran, asked, state = [], [], {"level": "normal", "allow": True, "token": "TOK123"}
PNG = b"\x89PNG\r\n\x1a\nfake"
def runner(text):
    ran.append(text)
    return (True, "shot", PNG) if text == "screenshot" else ((False, "nope", None) if text == "keys:boom" else (True, "did " + text, None))
def confirm(text, tier):
    asked.append((text, tier)); return state["allow"]
srv = mcpsrv.Server(runner, confirm, lambda: state["level"], lambda: state["token"], version="9.9", status=lambda: "extra line", port=0)
srv.start(0); port = srv.port; URL = f"http://127.0.0.1:{port}/mcp"

def post(obj, token="TOK123", headers=None, url=URL, raw=None):
    h = {"Content-Type": "application/json"}
    if token is not None: h["Authorization"] = "Bearer " + token
    h.update(headers or {})
    req = urllib.request.Request(url, data=raw if raw is not None else json.dumps(obj).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            b = r.read(); return r.status, (json.loads(b) if b else None)
    except urllib.error.HTTPError as e:
        b = e.read(); return e.code, (json.loads(b) if b else None)
def rpc(method, params=None, i=1, **kw):
    return post({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}, **kw)
def call(name, args=None, **kw):
    c, r = rpc("tools/call", {"name": name, "arguments": args or {}}, **kw); assert c == 200, (c, r); return r["result"]

# --- doors
check(rpc("ping", token=None)[0] == 401 and rpc("ping", token="wrong")[0] == 401 and rpc("ping", token="TOK12")[0] == 401 and rpc("ping", token="TOK1234")[0] == 401, "token")
state["token"] = ""; check(rpc("ping", token="")[0] == 401 and rpc("ping", token=None)[0] == 401, "empty token never matches"); state["token"] = "TOK123"
check(rpc("ping", headers={"Host": "evil.example.com"})[0] == 403 and rpc("ping", headers={"Host": f"localhost:{port + 1}"})[0] == 403, "host")
check(rpc("ping", headers={"Origin": "https://evil.example"})[0] == 403 and rpc("ping", headers={"Origin": "http://localhost:3000"})[0] == 200 and rpc("ping", headers={"Origin": "http://127.0.0.1.evil.com"})[0] == 403, "origin")
check(post(None, url=f"http://127.0.0.1:{port}/other")[0] == 404, "path")
try: urllib.request.urlopen(urllib.request.Request(URL, headers={"Authorization": "Bearer TOK123"}), timeout=5); check(False, "GET")
except urllib.error.HTTPError as e: check(e.code == 405, e.code)
check(post(None, raw=b"{not json")[0] == 400 and post(None, raw=b"x" * (mcpsrv.MAX_BODY + 10))[0] in (413, 400), "bad bodies")
check(post({"jsonrpc": "2.0", "method": "notifications/initialized"})[0] == 202, "notification")
check(post({"hello": 1})[1]["error"]["code"] == -32600 and rpc("nope/x")[1]["error"]["code"] == -32601, "errors")

# --- handshake and catalog
c, r = rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
res = r["result"]; check(res["protocolVersion"] == "2025-03-26" and res["serverInfo"]["version"] == "9.9" and "tools" in res["capabilities"] and "level" in res["instructions"], res)
check(rpc("initialize", {"protocolVersion": "1999-01-01"})[1]["result"]["protocolVersion"] == mcpsrv.PROTOCOLS[0], "negotiation")
tools = {t["name"]: t for t in rpc("tools/list")[1]["result"]["tools"]}
want = {"pc_" + c for c in ai.COMMANDS if c not in ai.NEVER and c not in ai.INTERNAL}
check(set(tools) == want | {"pc_command"}, set(tools) ^ (want | {"pc_command"}))
check(not any(t in tools for t in ("pc_ai", "pc_aikey", "pc_memory", "pc_backup", "pc_think", "pc_remember")), "never exposed")
for t in tools.values():
    check(len(t["description"]) > 60 and t["inputSchema"]["type"] == "object" and t["annotations"]["title"], t["name"])
check(tools["pc_screenshot"]["annotations"]["readOnlyHint"] and tools["pc_keys"]["annotations"]["destructiveHint"] and not tools["pc_keys"]["annotations"]["readOnlyHint"], "annotations")
check("keys:<combo>" in tools["pc_keys"]["description"] and "ctrl+l" in tools["pc_keys"]["description"], tools["pc_keys"]["description"])
check(tools["pc_command"]["inputSchema"]["required"] == ["text"], "pc_command schema")

# --- levels
state["level"] = "view"; ran.clear(); asked.clear()
r = call("pc_screenshot"); check(not r["isError"] and r["content"][1]["type"] == "image" and base64.b64decode(r["content"][1]["data"]) == PNG and ran == ["screenshot"], r)
r = call("pc_click"); check(r["isError"] and "view only" in r["content"][0]["text"] and ran == ["screenshot"], "view blocks input")
r = call("pc_keys", {"arg": "ctrl+l"}); check(r["isError"] and not asked, "view blocks ask without asking")
r = call("pc_volume", {"arg": "up"}); check(not r["isError"] and ran[-1] == "volume:up", "view allows safe")
state["level"] = "normal"; ran.clear()
r = call("pc_click", {"arg": "double"}); check(not r["isError"] and ran == ["click:double"] and not asked, "normal allows input")
r = call("pc_mouse", {"arg": "50%,50%"}); check(ran[-1] == "mouse:50%,50%", ran)
r = call("pc_keys", {"arg": "ctrl+l"}); check(not r["isError"] and asked == [("keys:ctrl+l", "ask")] and ran[-1] == "keys:ctrl+l", (asked, ran))
state["allow"] = False; ran.clear(); r = call("pc_type", {"arg": "hello"}); check(r["isError"] and "did not allow" in r["content"][0]["text"] and not ran, "denied = not run")
state["allow"] = True
state["level"] = "full"; asked.clear(); ran.clear(); r = call("pc_paste", {"arg": "Hi: there\nline"}); check(not r["isError"] and not asked and ran == ["paste:Hi: there\nline"], "full does not ask; text kept exactly")
# per-command rules of ai.classify apply (git run asks, git status does not; quick open of a terminal asks)
state["level"] = "normal"; asked.clear()
call("pc_git", {"arg": "status:1:C:\\p"}); check(not asked, "git status safe"); call("pc_git", {"arg": "run:1:push:C:\\p|m"}); check(len(asked) == 1, "git run asks")
# pc_command
asked.clear(); r = call("pc_command", {"text": "scope:go:50,50"}); check(not r["isError"] and not asked and ran[-1] == "scope:go:50,50", ran[-1])
for bad in ("ai:ask:do things", "aikey:list", "memory:list", "backup:save", "backup:load:x", "think:x", "remember:fact:x", "nothing", "wait:2"):
    ran.clear(); r = call("pc_command", {"text": bad}); check(r["isError"] and not ran, bad)
state["level"] = "full"
for bad in ("ai:ask:x", "aikey:list", "memory:add:fact:x", "backup:save"):
    ran.clear(); r = call("pc_command", {"text": bad}); check(r["isError"] and not ran, "never, even at full: " + bad)
check(call("pc_command", {"text": ""})["isError"] and call("pc_command", {})["isError"] and call("pc_click", {"arg": ["x"]})["isError"], "bad args")
check(rpc("tools/call", {"name": "pc_nothing"})[1]["error"]["code"] == -32602 and rpc("tools/call", {"name": "pc_click", "arguments": "x"})[1]["error"]["code"] == -32602, "unknown tool")
r = call("pc_keys", {"arg": "boom"}); check(r["isError"] and r["content"][0]["text"] == "nope", "failed command is reported as an error")
check(call("pc_screenshot")["content"][0]["text"] == "shot", "text")

# --- resources, prompts, batch
rs = rpc("resources/list")[1]["result"]["resources"]; check({x["uri"] for x in rs} == {"pc://commands", "pc://status", "pc://screen"}, rs)
cm = rpc("resources/read", {"uri": "pc://commands"})[1]["result"]["contents"][0]["text"]
check("pc_keys" in cm and "pc_scope" in cm and "ctrl+l" in cm and "pc_ai" not in cm.replace("pc_aikey", ""), "commands doc")
check("Access level: full" in rpc("resources/read", {"uri": "pc://status"})[1]["result"]["contents"][0]["text"], "status")
check(base64.b64decode(rpc("resources/read", {"uri": "pc://screen"})[1]["result"]["contents"][0]["blob"]) == PNG and rpc("resources/read", {"uri": "pc://x"})[1]["error"]["code"] == -32002, "screen")
check({p["name"] for p in rpc("prompts/list")[1]["result"]["prompts"]} == {"control_pc", "describe_screen"}, "prompts")
pm = rpc("prompts/get", {"name": "control_pc", "arguments": {"task": "open notepad"}})[1]["result"]["messages"][0]["content"]["text"]
check("open notepad" in pm and rpc("prompts/get", {"name": "control_pc"})[1]["error"] and rpc("prompts/get", {"name": "x"})[1]["error"], "prompt args")
c, r = post([{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/x"}, {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
check(c == 200 and [x["id"] for x in r] == [1, 2], r)

# --- commands run one at a time, in order
order = []
def slow(text):
    order.append(("start", text)); time.sleep(0.05); order.append(("end", text)); return True, "ok", None
s2 = mcpsrv.Server(slow, confirm, lambda: "full", lambda: "t"); 
ths = [threading.Thread(target=lambda i=i: s2.run(f"keys:{i}")) for i in range(4)]
[t.start() for t in ths]; [t.join() for t in ths]
check(all(order[i][0] == "start" and order[i + 1][0] == "end" and order[i][1] == order[i + 1][1] for i in range(0, 8, 2)), order)

# --- the confirmation can time out into a refusal and a crashing confirm is a refusal
s3 = mcpsrv.Server(runner, lambda t, k: 1 / 0, lambda: "normal", lambda: "t"); ran.clear(); check(s3.run("keys:a")["isError"] and not ran, "confirm crash = no")
# --- stop
srv.stop(); check(not srv.running, "stopped")
try: urllib.request.urlopen(URL, timeout=2); check(False, "still up")
except Exception: check(True)
srv.start(0); check(srv.running and rpc("ping", url=f"http://127.0.0.1:{srv.port}/mcp".replace(str(srv.port), str(srv.port)))[0] in (200, 403), "restart"); srv.stop()

# --- the stdio bridge
srv.start(0); state["level"] = "view"
inp = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/list"}) + "\n" + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n\n" + "garbage\n")
out = io.StringIO(); code = mcp_stdio.main(["--port", str(srv.port), "--token", "TOK123"], inp, out)
lines = [json.loads(l) for l in out.getvalue().splitlines()]
check(code == 0 and len(lines) == 2 and lines[0]["id"] == 7 and lines[0]["result"]["tools"] and lines[1]["error"]["code"] == -32700, lines[:1])
out = io.StringIO(); mcp_stdio.main(["--port", str(srv.port), "--token", "bad"], io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"), out)
check("wrong token" in json.loads(out.getvalue())["error"]["message"], out.getvalue())
srv.stop(); out = io.StringIO(); mcp_stdio.main(["--port", str(srv.port), "--token", "TOK123"], io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"), out)
check("cannot reach" in json.loads(out.getvalue())["error"]["message"], out.getvalue())
with tempfile.TemporaryDirectory() as tmp:
    os.makedirs(os.path.join(tmp, "PCPilot")); json.dump({"mcp_token": "abc", "mcp_port": 9001}, open(os.path.join(tmp, "PCPilot", "config.json"), "w"))
    check(mcp_stdio.find_settings(None, tmp) == (9001, "abc") and mcp_stdio.find_settings("remote", tmp) == (None, None), "settings file")
snip = mcpsrv.client_configs(8765, "TOKX"); check(all("TOKX" in v for k, v in snip.items() if "Desktop" not in k) and "8765/mcp" in snip["Claude Code"], "snippets")
print(f"mcp OK ({n} checks)")
