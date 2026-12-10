"""Extracting a zip that lands in a git folder. Uses real git repositories in a temporary folder.
Run: python tests/test_zipgit.py"""
import os
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pc"))
import gitops  # noqa: E402
import pc_app  # noqa: E402


def git(folder, *args):
    subprocess.run(["git", "-C", folder] + list(args), check=True, capture_output=True)


def make_repo(path):
    os.makedirs(path, exist_ok=True)
    git(path, "init", "-q")
    git(path, "config", "user.name", "test")
    git(path, "config", "user.email", "test@example.invalid")


def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return path


def repos(zpath, dest):
    with zipfile.ZipFile(zpath) as z:
        return pc_app._zip_repos(z.infolist(), dest)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


with tempfile.TemporaryDirectory() as tmp:
    projects = os.path.join(tmp, "mobile-projects")        # the saved folder: not a repository itself
    remote = os.path.join(projects, "remote")
    make_repo(remote)

    # the repository is a folder inside the zip and inside the saved folder
    z = make_zip(os.path.join(tmp, "remote-v0.17.zip"), {"remote/a.txt": "new", "remote/sub/b.txt": "b", "notes.txt": "n"})
    assert repos(z, projects) == [remote]

    # the saved folder is the repository, or a folder inside one
    flat = make_zip(os.path.join(tmp, "flat.zip"), {"c.txt": "c"})
    assert repos(flat, remote) == [remote]
    inner = os.path.join(remote, "docs")
    os.makedirs(inner)
    assert repos(flat, inner) == [inner]

    # nothing git: no push offered (also an extra wrapper folder around the project)
    assert repos(flat, projects) == []
    assert repos(make_zip(os.path.join(tmp, "w.zip"), {"remote-v0.17/remote/a.txt": "x"}), projects) == []
    assert repos(make_zip(os.path.join(tmp, "bad.zip"), {"../escape.txt": "x"}), remote) == []

    # the repository's own .git is never overwritten by what is in the zip
    before = read(os.path.join(remote, ".git", "config"))
    evil = make_zip(os.path.join(tmp, "g.zip"), {"remote/.git/config": "broken", "remote/.git/hooks/pre-commit": "x", "remote/a.txt": "new"})
    ok, text = pc_app._extract_zip(evil, projects)
    assert ok and "the zip's .git was ignored" in text, text
    assert read(os.path.join(remote, ".git", "config")) == before
    assert not os.path.exists(os.path.join(remote, ".git", "hooks", "pre-commit"))

    # extract, then commit through the same code the phone uses
    ok, text = pc_app._extract_zip(z, projects)
    assert ok, text
    ok, steps = gitops.run(repos(z, projects)[0], "commit", "remote-v0.17")
    assert ok and "remote-v0.17" in steps[0], steps
    assert gitops.status(remote)["total"] == 0

    # a repository that comes with the zip into a place that has none is extracted as it is
    fresh = os.path.join(tmp, "fresh")
    os.makedirs(fresh)
    ok, text = pc_app._extract_zip(make_zip(os.path.join(tmp, "n.zip"), {"p/.git/HEAD": "h", "p/.git/config": "c"}), fresh)
    assert ok and read(os.path.join(fresh, "p", ".git", "config")) == "c", text

print("zip + git folders OK")
