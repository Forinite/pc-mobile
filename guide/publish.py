"""Publish new AI instructions WITHOUT building the app.

1. Edit guide/operator.md, reviewer.md, planner.md, advocate.md or recipes.md.
2. Run:  python guide/publish.py "what changed"
3. In the app: AI tab > Team, keys & instructions > Get latest  (from the phone: guide:update).

It checks the texts, writes guide.json (what "Get latest" downloads) and pc/guide_texts.py (what the next app build carries as its
built-in text), runs the team test, then commits and pushes only these files. The GitHub builds ignore them.
--check only checks and writes the two files; nothing is committed."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
NAMES = ("operator", "reviewer", "planner", "advocate", "recipes")
FILES = [f"guide/{n}.md" for n in NAMES] + ["guide/guide.json", "pc/guide_texts.py"]


def load():
    texts = {}
    for n in NAMES:
        with open(os.path.join(HERE, n + ".md"), encoding="utf-8-sig") as f:
            t = texts[n] = f.read().replace("\r\n", "\n").strip() + "\n"
        if not 100 <= len(t) <= 12000:                  # the app refuses anything else
            sys.exit(f"{n}.md has {len(t)} characters; it must have 100 to 12000. Nothing was published.")
    return texts


def write(path, text):
    with open(os.path.join(REPO, path), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def git(*args):
    return subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True, encoding="utf-8")


def main():
    args = [a for a in sys.argv[1:] if a != "--check"]
    texts = load()
    write("guide/guide.json", json.dumps(texts, ensure_ascii=False, indent=1) + "\n")
    write("pc/guide_texts.py", '"""Made by guide/publish.py from guide/*.md. Do not edit here."""\nTEXTS = {\n'
          + "".join(f"    {n!r}: (\n" + "".join(f"        {ln!r}\n" for ln in t.splitlines(True)) + "    ),\n" for n, t in texts.items()) + "}\n")
    if subprocess.run([sys.executable, os.path.join(REPO, "tests", "test_team.py")]).returncode:
        sys.exit("The team test failed. Nothing was published.")
    for n, t in texts.items():
        print(f"{n}: {len(t)} characters")
    if "--check" in sys.argv:
        return
    if git("branch", "--show-current").stdout.strip() != "main":
        sys.exit('"Get latest" reads the branch main: switch to it first. Nothing was published.')
    git("add", "--", *FILES)
    if not git("status", "--porcelain", "--", *FILES).stdout.strip():
        print("No changes since the last time.")
    else:
        r = git("commit", "-m", "AI instructions: " + (" ".join(args) or "update"), "--", *FILES)
        if r.returncode:
            sys.exit(r.stdout + r.stderr)
    r = git("push", "origin", "main")
    if r.returncode:
        sys.exit("Saved on this PC, but the push failed:\n" + r.stderr)
    print('Published. "Get latest" can take up to 5 minutes to see it.')


if __name__ == "__main__":
    main()
