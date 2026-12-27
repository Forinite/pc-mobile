"""PCMCP: a tiny bridge for MCP clients that only start programs (stdio), such as Claude Desktop.

It reads JSON-RPC messages (one per line) from standard input, forwards each to the PC app's MCP server on 127.0.0.1 and writes the answer to standard output.
It needs the app running with the MCP switch on. Port and token are read from the app's own settings file, or given:
    PCMCP.exe                       (PC Pilot / PC Remote settings are found by themselves)
    PCMCP.exe --edition remote      (use the PC Remote 2 settings instead of PC Pilot)
    PCMCP.exe --port 8765 --token XXXX
Standard library only; it never opens a network port itself.
"""
import json
import os
import sys
import urllib.error
import urllib.request

CFG_DIRS = {"pilot": "PCPilot", "remote": "PCRemote2"}


def cfg_base():
    """The folder that holds the settings folders of the apps (the same as unixdesk.cfg_base, without its desktop imports)."""
    if sys.platform == "win32":
        return os.environ.get("APPDATA") or os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support")
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def find_settings(edition=None, appdata=None):
    """-> (port, token) from the app's config file, or (None, None)."""
    base = appdata or cfg_base()
    for ed in ([edition] if edition else ["pilot", "remote"]):
        try:
            with open(os.path.join(base, CFG_DIRS[ed], "config.json"), "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError, KeyError):
            continue
        if cfg.get("mcp_token"):
            return int(cfg.get("mcp_port") or 8765), str(cfg["mcp_token"])
    return None, None


def forward(url, token, line, timeout=300):
    """One input line -> the line to print (or None when the server answered with nothing, as for notifications)."""
    try:
        msg = json.loads(line)
    except ValueError:
        return json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
    rid = msg.get("id") if isinstance(msg, dict) else None
    req = urllib.request.Request(url, data=line.encode("utf-8"), headers={"Content-Type": "application/json", "Authorization": "Bearer " + token}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8")
            return body.strip() or None
    except urllib.error.HTTPError as e:
        why = "wrong token: copy it again from the PC app (MCP tab)" if e.code == 401 else f"the PC app answered HTTP {e.code}"
    except (urllib.error.URLError, OSError):
        why = "cannot reach the PC app: start it and switch on MCP in its MCP tab"
    if isinstance(msg, dict) and "id" in msg:
        return json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": why}})
    return None


def main(argv=None, stdin=None, stdout=None):
    argv, stdin, stdout = argv if argv is not None else sys.argv[1:], stdin or sys.stdin, stdout or sys.stdout
    port, token, edition = None, None, None
    it = iter(argv)
    for a in it:
        if a == "--port":
            port = int(next(it, "0") or 0)
        elif a == "--token":
            token = next(it, "")
        elif a == "--edition":
            edition = next(it, "")
    if not (port and token):
        p2, t2 = find_settings(edition)
        port, token = port or p2, token or t2
    if not (port and token):
        sys.stderr.write("PCMCP: could not find the PC app's MCP settings. Start the app, open its MCP tab and switch MCP on, or pass --port and --token.\n")
        return 2
    url = f"http://127.0.0.1:{port}/mcp"
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        out = forward(url, token, line)
        if out:
            stdout.write(out + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
