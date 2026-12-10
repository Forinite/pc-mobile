"""Git for the phone: look at a folder's state, then add + commit + push it. Runs the real `git` of this PC (the same one VS Code uses),
so the credentials already saved on this PC are used. No terminal window is needed and nothing can wait for typed input:
prompts are switched off, so a missing login ends in a clear message instead of a hung command.

Everything takes a folder that pc_app.py has already checked is inside a shared folder."""
import os
import re
import shutil
import subprocess
import time

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
MAX_FILES_SHOWN = 40
MAX_MESSAGE = 200
STEP_TIMEOUT_S = 60
PUSH_TIMEOUT_S = 150
_WIN_GIT = (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files (x86)\Git\cmd\git.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Git\cmd\git.exe"))
RISKY = re.compile(r"(^|[\\/])(\.env(\..*)?|id_rsa.*|id_ed25519.*|.*\.(pem|pfx|p12|key|keystore|jks)|.*(secret|credential|password)s?[^\\/]*)$", re.I)


class GitError(Exception):
    pass


def find_git():
    exe = shutil.which("git")
    if exe:
        return exe
    for p in _WIN_GIT:
        if os.path.isfile(p):
            return p
    return None


def _run(git, folder, args, timeout=STEP_TIMEOUT_S):
    """(returncode, stdout, stderr). Never opens a window, never asks a question."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="echo", SSH_ASKPASS="echo", LC_ALL="C", LANG="C")
    env.pop("GIT_EDITOR", None)
    try:
        p = subprocess.run([git, "-c", "core.quotepath=off", "-C", folder] + list(args), capture_output=True, timeout=timeout,
                           env=env, creationflags=CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} took longer than {timeout} s and was stopped")
    dec = lambda b: b.decode("utf-8", "replace").strip()
    return p.returncode, dec(p.stdout), dec(p.stderr)


def clean_remote(url):
    """Never show a password / token that is part of a remote address."""
    return re.sub(r"//[^/@\s]+@", "//", url or "")


def clean_message(text):
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()
    return s[:MAX_MESSAGE] or ("Update from phone " + time.strftime("%Y-%m-%d %H:%M"))


def parse_status(text):
    """`git status --porcelain=v1 -b` -> dict(branch, upstream, ahead, behind, detached, changes=[(code, path)])."""
    lines = text.splitlines()
    info = {"branch": "", "upstream": "", "ahead": 0, "behind": 0, "detached": False, "changes": []}
    for ln in lines:
        if ln.startswith("## "):
            head = ln[3:]
            m = re.search(r"\[(.*)\]\s*$", head)
            if m:
                for part in m.group(1).split(","):
                    part = part.strip()
                    if part.startswith("ahead "):
                        info["ahead"] = int(part[6:])
                    elif part.startswith("behind "):
                        info["behind"] = int(part[7:])
                head = head[:m.start()].strip()
            if head.startswith("HEAD (no branch)") or head.startswith("No commits yet on "):
                info["detached"] = head.startswith("HEAD")
                info["branch"] = head.replace("No commits yet on ", "")
            elif "..." in head:
                info["branch"], info["upstream"] = head.split("...", 1)
            else:
                info["branch"] = head
        elif len(ln) > 3:
            code, path = ln[:2], ln[3:]
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            info["changes"].append((code.strip() or "?", path.strip('"')))
    return info


def status(folder):
    """What the phone shows before asking for a commit message. Raises GitError with a plain-language reason."""
    git = find_git()
    if not git:
        raise GitError("git is not installed on this PC (or not found) - install Git for Windows")
    rc, top, err = _run(git, folder, ["rev-parse", "--show-toplevel"])
    if rc != 0:
        raise GitError("this folder is not a git repository (no .git in it or above it)")
    rc, out, err = _run(git, folder, ["status", "--porcelain=v1", "-b", "--", "."])
    if rc != 0:
        raise GitError("git status failed: " + (err or out)[:200])
    info = parse_status(out)
    rc, remote, _ = _run(git, folder, ["remote", "get-url", "origin"])
    changes = info["changes"]
    return {
        "repo": os.path.normpath(top), "branch": info["branch"], "upstream": info["upstream"], "ahead": info["ahead"], "behind": info["behind"],
        "detached": info["detached"], "remote": clean_remote(remote) if rc == 0 else "", "total": len(changes),
        "files": [{"s": c, "f": p} for c, p in changes[:MAX_FILES_SHOWN]],
        "risky": [p for _, p in changes if RISKY.search(p)][:10],
    }


def _tail(text, n=6):
    return " | ".join([l for l in text.splitlines() if l.strip()][-n:])


def _auth_hint(text):
    t = text.lower()
    if any(k in t for k in ("terminal prompts disabled", "could not read username", "authentication failed", "permission denied", "invalid credentials", "403", "401")):
        return " - this PC has no saved login for that remote. Push once from VS Code or a terminal to save it, then try again."
    return ""


def run(folder, mode, message):
    """mode: "push" = add + commit + push, "commit" = add + commit, "pushonly" = push what is already committed.
    Returns (ok, [step lines]). Never force-pushes, never pulls, never rewrites anything."""
    if mode not in ("push", "commit", "pushonly"):
        raise GitError("unknown git action")
    git = find_git()
    if not git:
        raise GitError("git is not installed on this PC (or not found) - install Git for Windows")
    st = status(folder)
    if st["detached"]:
        raise GitError("the repository is on a detached HEAD (no branch) - switch to a branch on the PC first")
    steps = []
    if mode in ("push", "commit"):
        rc, out, err = _run(git, folder, ["add", "-A", "--", "."])         # only this folder, not the whole repository
        if rc != 0:
            return False, ["git add failed: " + _tail(err or out)]
        rc, _, _ = _run(git, folder, ["diff", "--cached", "--quiet"])
        if rc == 1:
            msg = clean_message(message)
            rc, out, err = _run(git, folder, ["commit", "-m", msg])
            if rc != 0:
                hint = " - set your name once on this PC: git config --global user.name / user.email" if "user.name" in err or "user.email" in err or "tell me who you are" in err.lower() else ""
                return False, steps + ["commit failed: " + _tail(err or out) + hint]
            rc, h, _ = _run(git, folder, ["rev-parse", "--short", "HEAD"])
            steps.append(f"Committed {h}: {msg}")
        elif rc == 0:
            steps.append("Nothing new to commit")
        else:
            return False, ["git could not check what is staged"]
    if mode in ("push", "pushonly"):
        if mode == "pushonly" and st["ahead"] == 0 and st["upstream"]:
            return True, ["Nothing to push - already up to date"]
        if st["upstream"]:
            args = ["push"]
        elif st["remote"]:
            args = ["push", "-u", "origin", st["branch"]]
        else:
            return False, steps + ["push skipped: this repository has no remote named origin"]
        rc, out, err = _run(git, folder, args, PUSH_TIMEOUT_S)
        if rc != 0:
            behind = " - the remote has newer commits: pull / merge on the PC first" if ("rejected" in err and ("fetch first" in err or "non-fast-forward" in err)) else ""
            return False, steps + ["push failed: " + _tail(err or out) + behind + _auth_hint(err)]
        steps.append(("Pushed to " + (st["upstream"] or f"origin/{st['branch']}")) + ("" if "Everything up-to-date" not in err else " (already up to date)"))
    return True, steps
