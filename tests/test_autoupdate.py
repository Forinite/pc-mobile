import os, sys, subprocess, tempfile, zipfile, time, threading, shutil
sys.path.insert(0, sys.argv[1])
import autoupdate as au, gitops

def ok(c, m):
    print(("OK  " if c else "FAIL ") + m)
    if not c: sys.exit(1)

def sh(*a, cwd=None): subprocess.run(a, cwd=cwd, check=True, capture_output=True)

tmp = tempfile.mkdtemp()
remote = os.path.join(tmp, "remote.git"); sh("git", "init", "--bare", "-b", "main", remote)
work = os.path.join(tmp, "work", "pc-remote-mvp"); os.makedirs(work)
sh("git", "init", "-b", "main", work); sh("git", "config", "user.email", "t@t", cwd=work); sh("git", "config", "user.name", "t", cwd=work)
sh("git", "remote", "add", "origin", remote, cwd=work)
open(os.path.join(work, "README.md"), "w").write("v1"); os.makedirs(os.path.join(work, "pc"))
open(os.path.join(work, "pc", "pc_app.py"), "w").write("v1")
sh("git", "add", "-A", cwd=work); sh("git", "commit", "-m", "init", cwd=work); sh("git", "push", "-u", "origin", "main", cwd=work)

def mkzip(name, root, files):
    p = os.path.join(tmp, name)
    with zipfile.ZipFile(p, "w") as z:
        for k, v in files.items(): z.writestr(f"{root}/{k}", v)
    return p

# naming
ok(au.key_of("Pc remote mvp v0.19 live") == "pc-remote-mvp", "key: spaces + version")
ok(au.key_of("pc-remote-mvp-v0.19-live.zip") == "pc-remote-mvp", "key: file name")
ok(au.key_of("pc-remote-mvp (2).zip") == "pc-remote-mvp", "key: browser duplicate")
ok(au.key_of("stockfish-nextjs") == "stockfish-nextjs", "key: plain")

proj = au.new_project(work); proj["auto"] = True
ok(proj["markers"] == ["readme.md"], f"markers {proj['markers']}")
projects = [proj, {"name": "other", "folder": "x", "root": "other", "markers": [], "auto": True, "push": True}]

z1 = mkzip("pc-remote-mvp-v0.20.zip", "pc-remote-mvp", {"README.md": "v2", "pc/pc_app.py": "v2", "new.txt": "n", ".git/evil": "no", "../x": "no"})
p, info, note = au.match(projects, z1)
ok(p is proj and info["root"] == "pc-remote-mvp", "match by first folder")
zbad = mkzip("a.zip", "pc-remote-mvp", {"other.txt": "x"})
ok(au.match(projects, zbad)[0] is None, "same folder name, none of the marker files -> no match")
zno = mkzip("b.zip", "something", {"README.md": "x"})
ok(au.match(projects, zno)[0] is None, "unknown folder -> no match")
ok(au.guess_by_name(projects, "Pc remote mvp v0.19 live.zip") is proj, "guess by file name")

events = []; done = threading.Event(); asked = []
def notify(kind, snap):
    events.append((kind, snap["id"], snap["status"]))
    if kind == "ask": asked.append(snap["id"])
    if kind == "done": done.set()
u = au.Updater(lambda: projects, notify)

# early flow: expect -> ask immediately, type message while "downloading", then arrival
jid = u.expect("pc-remote-mvp-v0.20.zip")
ok(jid and asked == [jid], "asked for the message as soon as the name matched")
u.set_message(jid, "Release 0.20")
u.arrived(z1, jid)
ok(done.wait(20), "job finished")
j = u.jobs[jid]
ok(j.state == "done" and len(asked) == 1, f"done, asked only once ({j.result})")
log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=work, capture_output=True, text=True).stdout.strip()
ok(log == "Release 0.20", "commit message used: " + log)
ok(open(os.path.join(work, "README.md")).read() == "v2" and os.path.exists(os.path.join(work, "new.txt")), "files extracted into the project folder")
ok(not os.path.exists(os.path.join(work, "pc-remote-mvp")), "no nested folder")
rlog = subprocess.run(["git", "--git-dir", remote, "log", "-1", "--format=%s"], capture_output=True, text=True).stdout.strip()
ok(rlog == "Release 0.20", "pushed to the remote")
ok(not os.path.exists(os.path.join(work, ".git", "evil")), ".git never written")

# identical zip -> nothing to commit
done.clear(); asked.clear()
u.arrived(z1)
ok(done.wait(20), "second job finished")
ok("nothing to commit" in u.jobs[max(u.jobs)].result, "identical zip: " + u.jobs[max(u.jobs)].result)

# two zips for the same project at once, message answered by 'answer_oldest' while the first is running
z2 = mkzip("pc-remote-mvp-v0.21.zip", "pc-remote-mvp", {"README.md": "v3"})
z3 = mkzip("pc-remote-mvp-v0.22.zip", "pc-remote-mvp", {"README.md": "v4"})
done.clear(); n_done = []
def notify2(kind, snap):
    if kind == "ask": asked.append(snap["id"])
    if kind == "done": n_done.append(snap)
u2 = au.Updater(lambda: projects, notify2)
j2 = u2.expect("pc-remote-mvp-v0.21.zip"); j3 = u2.expect("pc-remote-mvp-v0.22.zip")
asked.clear()
u2.arrived(z2, j2); u2.arrived(z3, j3)
ok(u2.answer_oldest("Second").id == j2, "answer_oldest picks the first waiting job")
t0 = time.time()
while len(n_done) < 1 and time.time() - t0 < 20: time.sleep(0.1)
print(n_done, [(j.id, j.state, j.status) for j in u2.jobs.values()])
ok(len(n_done) >= 1 and n_done[0]["state"] == "done", "first of two finished")
# the second one still waits for its message (not asked twice)
time.sleep(1)
ok(len(u2.waiting()) == 1, "second still waiting for its own message")
u2.set_message(j3, "Third")
t0 = time.time()
while len(n_done) < 2 and time.time() - t0 < 20: time.sleep(0.1)
ok(len(n_done) == 2 and n_done[1]["state"] == "done", "both finished in order")
subjects = subprocess.run(["git", "log", "-2", "--format=%s"], cwd=work, capture_output=True, text=True).stdout.split("\n")[:2]
ok(subjects == ["Third", "Second"], f"commits in order {subjects}")

# not auto -> ignored quietly; manual -> goes
proj["auto"] = False
u3 = au.Updater(lambda: projects, lambda k, s: None)
jid = u3.arrived(z1)
time.sleep(1)
ok(jid not in u3.jobs, "non-automatic project: ignored quietly")

# watcher: baseline ignored, new finished zip picked up
wd = os.path.join(tmp, "dl"); os.makedirs(wd)
shutil.copy(z1, os.path.join(wd, "old.zip"))
proj["auto"] = True
got = []
class U: 
    def mark_handled(s, p): got.append(("mark", p))
    def seen(s, p): return any(g == ("mark", p) for g in got)
    def arrived(s, p): got.append(("arr", p))
w = au.Watcher(lambda: [wd], U())
w.step(); ok(not any(g[0] == "arr" for g in got), "existing zips are baseline")
shutil.copy(z2, os.path.join(wd, "new.zip"))
w.step(); ok(not any(g[0] == "arr" for g in got), "first look at a new file: not yet (could still be downloading)")
w.step(); ok(any(g == ("arr", os.path.join(wd, "new.zip")) for g in got), "second look, same size: handed over")

# phone-downloaded zip that matches nothing -> stays as "unmatched", a target can be chosen, then it runs
proj["auto"] = True
zodd = mkzip("whatever.zip", "weird-folder", {"README.md": "from odd zip"})
fin = []
u4 = au.Updater(lambda: projects, lambda k, snap: fin.append(snap) if k == "done" else None)
jid = u4.arrived(zodd, ask_target=True)
t0 = time.time()
while u4.jobs[jid].state != "unmatched" and time.time() - t0 < 10: time.sleep(0.05)
ok(u4.jobs[jid].state == "unmatched" and jid in [j.id for j in u4.active()], "unmatched job is kept for choosing")
ok(not u4.retarget(jid, "nope")[0], "unknown project refused")
ok(u4.retarget(jid, "PC-Remote-MVP")[0], "target chosen (case-insensitive)")
ok(u4.answer_oldest("Forced target").id == jid, "message for it")
t0 = time.time()
while not fin and time.time() - t0 < 20: time.sleep(0.05)
ok(fin and fin[0]["state"] == "done", "forced job done: " + (fin[0]["result"] if fin else "?"))
ok(open(os.path.join(work, "README.md")).read() == "from odd zip", "extracted from the odd first folder")
ok(not u4.retarget(jid, "pc-remote-mvp")[0], "finished job cannot be retargeted")
# early guess then retarget before the zip arrives
u5 = au.Updater(lambda: projects, lambda k, snap: None)
j5 = u5.expect("pc-remote-mvp-v9.zip")
ok(u5.retarget(j5, "other")[0] and u5.jobs[j5].project["name"] == "other", "retarget an early job")
print("autoupdate OK")
