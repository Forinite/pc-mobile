import sys
import os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pc"))
import quick

def parse(path):
    cases, cur = [], None
    for raw in open(path, encoding="utf-8").read().split("\n"):
        line = raw.rstrip("\r")
        if not line.strip() or line.startswith("#"):
            continue
        if line.startswith("CASE "):
            cur = {"name": line[5:], "items": [], "groups": []}; cases.append(cur)
        elif line.startswith("ITEM "):
            body = line[5:]
            name = ""
            if " || " in body:
                body, name = body.split(" || ", 1)
            kind, _, target = body.partition(" ")
            cur["items"].append({"id": f"id{len(cur['items'])}", "kind": kind, "target": quick.normalize_url(target) or target if kind == "url" else target, "name": name})
        elif line.startswith("GROUP "):
            title, names = line[6:].split(" | ", 1)
            cur["groups"].append((title, names.split(" ; ")))
        elif line.startswith("COLOR "):
            _, k, hexv = line.split(" ")
            cases.append({"color": (k, hexv)})
    return cases

ok = 0
for c in parse(os.path.join(HERE, "quick_golden.txt")):
    if "color" in c:
        k, h = c["color"]; got = quick.group_color(k)
        assert got == h, (k, got, h); ok += 1; continue
    view = quick.build_view(c["items"])
    got = [(g["title"], [i["name"] for i in g["items"]]) for g in view]
    assert got == c["groups"], f"{c['name']}\n  got  {got}\n  want {c['groups']}"
    ok += 1
print("quick golden cases OK:", ok)

# normalize_url
n = quick.normalize_url
assert n("github.com/Forinite") == "https://github.com/Forinite"
assert n(" http://localhost:3000/a ") == "http://localhost:3000/a"
assert n("https://x.org/a b") is None and n("javascript:alert(1)") is None and n("file:///c:/x") is None and n("mailto:a@b.c") is None
assert n("") is None and n("hello") is None and n("ftp://x.org") is None and n("https://") is None
# custom names flagged, view is stable
v = quick.build_view([{"id": "a", "kind": "url", "target": "https://x.org/a", "name": "Mine"}, {"id": "b", "kind": "url", "target": "https://x.org/b", "name": ""}])
assert v[0]["items"][0]["custom"] and not v[0]["items"][1]["custom"]
assert quick.same_target([{"kind": "url", "target": "https://x.org/a/"}], "url", "https://x.org/a")
assert quick.same_target([{"kind": "folder", "target": "C:\\A\\B\\"}], "folder", "c:\\a\\b")
print("quick helpers OK")
