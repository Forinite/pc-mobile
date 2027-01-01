"""Update a working project from a new zip, then commit and push it - automatically, once you have set a project to do so.

The idea: you download "pc-remote-mvp-v0.20.zip" (from a chat, a browser, or the phone). The PC looks at the FIRST FOLDER
inside the zip ("pc-remote-mvp/"), finds the project you registered for that folder name, extracts the zip into the project's
folder, asks for a commit message (as early as it knows, so you can type it while the work is still running) and pushes.

No tkinter in here: the window is only told what is going on through callbacks, so all of this is testable.
Safety rules:
  - only projects YOU registered on the PC, and only the ones switched to "automatic", are ever touched
  - the zip's first folder name has to match; the project's marker files (a few file names) must match too when it has any
  - files are written to ".part" files first, anything outside the project folder is ignored, ".git" is never touched
  - git is never forced and never pulled (gitops.py), and nothing is pushed without a commit message being known
"""
import hashlib
import os
import queue
import re
import threading
import time
import zipfile

import gitops

JUNK = ("__macosx", ".ds_store", "thumbs.db")
MARKER_COUNT = 4
DEFAULT_WAIT_S = 0                       # 0 = wait for you to type the commit message, however long it takes


def key_of(name):
    """'Pc remote mvp v0.19 live', 'pc-remote-mvp-v0.19-live.zip', 'pc-remote-mvp (2)' -> 'pc-remote-mvp'."""
    s = (name or "").strip().lower()
    if s.endswith(".zip"):
        s = s[:-4]
    s = re.sub(r"\s*\(\d+\)\s*$", "", s)
    s = re.sub(r"[\s_]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    s = re.sub(r"-v?\d+(\.\d+)*(-.*)?$", "", s)       # a version (and anything after it) at the end is not part of the project name
    return s.strip("-")


def zip_info(zpath):
    """{'root': the single first folder or None, 'roots': [...], 'files': set of lower-case paths below the root}."""
    with zipfile.ZipFile(zpath) as zf:
        names = [n.replace("\\", "/").lstrip("/") for n in zf.namelist()]
    names = [n for n in names if n and not any(n.lower().startswith(j) or ("/" + j) in n.lower() for j in JUNK)]
    roots = []
    for n in names:
        r = n.split("/", 1)[0]
        if r not in roots:
            roots.append(r)
    top_files = [n for n in names if "/" not in n]
    root = roots[0] if len(roots) == 1 and not top_files else None
    files = set()
    if root:
        pre = root + "/"
        files = {n[len(pre):].lower() for n in names if n.startswith(pre) and not n.endswith("/")}
    return {"root": root, "roots": roots, "files": files}


def pick_markers(folder):
    """A few file names that identify a project: plain files in its top folder (not hidden, not big, not generated)."""
    out = []
    try:
        names = sorted(os.listdir(folder), key=lambda n: (n.lower() != "readme.md", n.lower()))
    except OSError:
        return out
    for n in names:
        p = os.path.join(folder, n)
        if n.startswith(".") or not os.path.isfile(p) or n.lower().endswith((".zip", ".log", ".pyc", ".exe")):
            continue
        out.append(n.lower())
        if len(out) >= MARKER_COUNT:
            break
    return out


def new_project(folder, name="", root=""):
    folder = os.path.normpath(folder)
    base = os.path.basename(folder.rstrip("\\/")) or folder
    return {"name": name or base, "folder": folder, "root": root or base, "markers": pick_markers(folder), "auto": False, "push": True}


def match(projects, zpath):
    """The best registered project for this zip, or None. Returns (project, info, note)."""
    try:
        info = zip_info(zpath)
    except (zipfile.BadZipFile, OSError):
        return None, None, "not a valid zip"
    if not info["root"]:
        return None, info, "the zip has no single first folder"
    k = key_of(info["root"])
    best, best_hits = None, -1
    for p in projects:
        if key_of(p.get("root") or p.get("name")) != k:
            continue
        marks = [m.lower() for m in p.get("markers", [])]
        hits = sum(1 for m in marks if m in info["files"])
        if marks and hits == 0:
            continue                                         # right folder name but none of its files: a different project
        if hits > best_hits:
            best, best_hits = p, hits
    return best, info, ("" if best else f"no registered project is called '{info['root']}'")


def guess_by_name(projects, filename):
    """Before a zip has arrived only its file name is known: which AUTOMATIC project does it sound like?"""
    k = key_of(os.path.basename(filename))
    if not k:
        return None
    for p in projects:
        if p.get("auto") and key_of(p.get("root") or p.get("name")) == k:
            return p
    return None


def _inside(path, root):
    a = os.path.normcase(os.path.abspath(path))
    b = os.path.normcase(os.path.abspath(root))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def extract_project(zpath, dest, root):
    """Extract 'root/...' of the zip into dest (the root folder name is dropped). Returns (ok, text, files_written)."""
    import shutil
    pre = root + "/"
    written = failed = 0
    first_error = ""
    try:
        with zipfile.ZipFile(zpath) as zf:
            infos = [i for i in zf.infolist() if i.filename.replace("\\", "/").lstrip("/").startswith(pre)]
            total = sum(i.file_size for i in infos if not i.is_dir())
            os.makedirs(dest, exist_ok=True)
            if shutil.disk_usage(dest).free < total + 50 * 1024 * 1024:
                return False, "not enough free disk space", 0
            for info in infos:
                rel = info.filename.replace("\\", "/").lstrip("/")[len(pre):]
                if not rel:
                    continue
                parts = rel.split("/")
                if parts[0].lower() == ".git" or any(j in rel.lower() for j in JUNK):
                    continue                                 # the repository itself is never written to
                target = os.path.abspath(os.path.join(dest, rel))
                if not _inside(target, dest):
                    continue
                if info.is_dir():
                    os.makedirs(target, exist_ok=True)
                    continue
                tmp = target + ".part"
                try:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with zf.open(info) as src, open(tmp, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    os.replace(tmp, target)
                    written += 1
                except OSError as e:
                    failed += 1
                    first_error = first_error or f"{rel}: {e.strerror or e}"
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
    except zipfile.BadZipFile:
        return False, "not a valid zip", 0
    except RuntimeError:
        return False, "the zip is password-protected", 0
    if failed:
        return False, f"{failed} file(s) could not be written (first: {first_error}) - {written} were", written
    return True, f"{written} file(s) written", written


class Job:
    def __init__(self, jid, zipname, project=None, path=""):
        self.id = jid
        self.zipname = zipname
        self.path = path
        self.project = project
        self.status = "waiting for the download" if not path else "checking the zip"
        self.state = "new"                    # new / running / need_message / done / failed / cancelled
        self.message = None
        self.msg_event = threading.Event()
        self.prompted = False
        self.digest = ""                      # sha256 of the zip: one zip = one update = one message request
        self.repeat = False
        self.forced = False                   # the target was chosen by hand: no content check
        self.started = False                  # extraction has begun: the target can no longer change
        self.info = None
        self.ask_target = False
        self.result = ""
        self.created = time.time()

    @property
    def pname(self):
        return self.project["name"] if self.project else "?"

    def snapshot(self):
        return {"id": self.id, "zip": self.zipname, "project": self.pname if self.project else "", "status": self.status, "state": self.state,
                "message": self.message, "need_message": self.project is not None and self.message is None and self.state in ("new", "running", "need_message"),
                "result": self.result, "unmatched": self.state == "unmatched"}


class Updater:
    """Owns the jobs. `get_projects()` -> list of project dicts; `notify(kind, snapshot)` is called from worker threads:
    'job' = something changed, 'ask' = please show a commit-message box for this job, 'done' = finished (snapshot['result'])."""

    def __init__(self, get_projects, notify, wait_s=lambda: DEFAULT_WAIT_S):
        self.get_projects = get_projects
        self.notify = notify
        self.wait_s = wait_s
        self.jobs = {}
        self.order = []
        self._n = 0
        self._lock = threading.Lock()
        self._arrive_lock = threading.Lock()
        self._queues = {}
        self.handled = {}                     # normalised zip path -> mtime already dealt with
        self._intake = queue.Queue()          # zips are looked at one at a time, in the order they arrived
        threading.Thread(target=self._intake_loop, daemon=True).start()

    # ---- bookkeeping ----
    def _new(self, zipname, project=None, path=""):
        with self._lock:
            self._n += 1
            job = Job(self._n, zipname, project, path)
            self.jobs[job.id] = job
            self.order.append(job.id)
        return job

    def _set(self, job, status, state=None):
        job.status = status
        if state:
            job.state = state
        self.notify("job", job.snapshot())

    def _ask(self, job):
        if not job.prompted and not job.repeat and job.project is not None and job.message is None:
            job.prompted = True
            self.notify("ask", job.snapshot())

    def waiting(self):
        """Jobs that need a commit message, oldest first."""
        return [self.jobs[i] for i in self.order if self.jobs[i].project is not None and self.jobs[i].message is None
                and self.jobs[i].state in ("new", "running", "need_message")]

    def active(self):
        """Updates that are not finished (including the ones waiting for a project to be chosen)."""
        return [self.jobs[i] for i in self.order if self.jobs[i].state in ("new", "running", "need_message", "unmatched")]

    def mark_handled(self, path):
        try:
            self.handled[os.path.normcase(os.path.abspath(path))] = os.path.getmtime(path)
        except OSError:
            pass

    def seen(self, path):
        try:
            return self.handled.get(os.path.normcase(os.path.abspath(path))) == os.path.getmtime(path)
        except OSError:
            return True

    # ---- the commit message ----
    def set_message(self, jid, text):
        job = self.jobs.get(jid)
        if job is None or job.state in ("done", "failed", "cancelled"):
            return False
        msg = gitops.clean_message(text) if (text or "").strip() else ""
        job.message = msg or self.default_message(job)
        job.msg_event.set()
        self.notify("job", job.snapshot())
        return True

    def default_message(self, job):
        return f"Update {job.pname} from {job.zipname}"

    def answer_oldest(self, text):
        w = self.waiting()
        if not w:
            return None
        self.set_message(w[0].id, text)
        return w[0]

    def cancel(self, jid, why="cancelled"):
        job = self.jobs.get(jid)
        if job is None or job.state in ("done", "failed", "cancelled"):
            return
        job.state = "cancelled"
        job.result = why
        job.msg_event.set()
        job.status = why
        self.notify("done", job.snapshot())

    # ---- entry points ----
    def expect(self, zipname):
        """A zip with this FILE NAME is about to be downloaded. If the name sounds like an automatic project: start asking now."""
        p = guess_by_name(self.get_projects(), zipname)
        if p is None or any(j.zipname == zipname for j in self.active()):
            return None                                   # same name already in progress: decide by content once it is here
        job = self._new(zipname, p)
        job.state = "running"
        self._set(job, "downloading " + zipname)
        self._ask(job)
        return job.id

    def arrived(self, path, jid=None, manual=False, ask_target=False):
        """A zip file is now complete on disk. Returns the job id (or None when it is not for any project / is not automatic)."""
        self.mark_handled(path)
        name = os.path.basename(path)
        try:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            digest = h.hexdigest()
        except OSError:
            digest = ""
        # the same content must never ask twice (phone download + folder watcher, a second copy, a touched file).
        # Chosen by hand ("manual") may be applied again once the earlier update is over.
        blocking = ("new", "running", "need_message", "unmatched") + (() if manual else ("cancelled",))
        with self._arrive_lock:
            twin = next((j for j in list(self.jobs.values()) if digest and j.digest == digest and j.id != jid and j.state in blocking), None)
            job = self.jobs.get(jid) if jid else None
            if twin is None:
                if job is None or job.path:
                    job = self._new(name, None, path)
                job.digest = digest
                # already committed once: look first, and ask only if it really changes something
                job.repeat = any(digest and j.digest == digest and j.state == "done" for j in list(self.jobs.values()))
                job.path, job.zipname = path, name
        if twin is not None:
            if job is not None and not job.path:
                self.cancel(job.id, f"{name} is the same zip as one already handled")
            return twin.id
        job.ask_target = ask_target or manual
        self._intake.put((job, manual))
        return job.id

    def _intake_loop(self):
        while True:
            job, manual = self._intake.get()
            try:
                self._prepare(job, manual)
            except Exception as e:
                job.state = "failed"
                job.result = f"unexpected problem: {e}"
                self.notify("done", job.snapshot())

    def _prepare(self, job, manual):
        projects = self.get_projects()
        p, info, note = match(projects, job.path)
        job.info = info
        if job.forced and job.project is not None:
            p, note = job.project, ""                           # chosen by hand: the zip only needs a single first folder
            if not info or not info["root"]:
                return self._fail(job, "the zip has no single first folder to extract from")
        elif p is None or (not p.get("auto") and not manual):
            if job.project is not None or job.ask_target:
                # an automatic project was expected / the zip came from the phone: keep the job so a target can be chosen
                job.project = None if p is None else job.project
                job.state = "unmatched"
                job.result = ""
                self._set(job, "no automatic project matches (" + (note or "not automatic") + ") - choose a project", "unmatched")
            else:
                job.state = "cancelled"                         # an unrelated zip: stay quiet
                self.jobs.pop(job.id, None)
                if job.id in self.order:
                    self.order.remove(job.id)
            return
        job.project = p
        self._enqueue(job)

    def _enqueue(self, job):
        p = job.project
        job.state = "running"
        self._set(job, f"matched {p['name']}")
        self._ask(job)
        q = self._queues.get(p["name"])
        if q is None:
            q = self._queues[p["name"]] = queue.Queue()
            threading.Thread(target=self._worker, args=(q,), daemon=True).start()
        q.put((job, job.info))

    def find_project(self, name):
        n = (name or "").strip().lower()
        for p in self.get_projects():
            if p["name"].lower() == n:
                return p
        return None

    def retarget(self, jid, pname):
        """Choose (or change) the project a waiting update goes to. Works until its extraction has started."""
        job = self.jobs.get(jid)
        p = self.find_project(pname)
        if job is None:
            return False, "no such update"
        if p is None:
            return False, "no project called " + pname
        if job.started or job.state in ("done", "failed", "cancelled"):
            return False, "that update has already started"
        job.project, job.forced = p, True
        if job.state == "unmatched":
            self._enqueue(job)
        else:
            self._set(job, f"target: {p['name']}")
            self._ask(job)
        return True, f"{job.zipname} -> {p['name']}"

    def _worker(self, q):
        while True:
            job, info = q.get()
            try:
                self._run(job, info)
            except Exception as e:
                job.state = "failed"
                job.result = f"unexpected problem: {e}"
                self.notify("done", job.snapshot())

    def _run(self, job, info):
        if job.state == "cancelled":
            return
        job.started = True
        p = job.project
        folder = p["folder"]
        if not os.path.isdir(folder):
            return self._fail(job, f"the project folder no longer exists: {folder}")
        before = ""
        try:
            st = gitops.status(folder)
            if st["total"]:
                before = f" ({st['total']} file(s) in the folder were already changed and are included)"
        except gitops.GitError as e:
            return self._fail(job, str(e))
        self._set(job, "extracting")
        ok, text, n = extract_project(job.path, folder, info["root"])
        if not ok:
            return self._fail(job, "extract: " + text)
        try:
            st = gitops.status(folder)
        except gitops.GitError as e:
            return self._fail(job, str(e))
        if st["total"] == 0:
            job.state = "done"
            job.result = f"{p['name']}: the zip is identical to what is already there ({n} files checked) - nothing to commit"
            self._set(job, job.result)
            self.notify("done", job.snapshot())
            return
        self._set(job, f"{st['total']} changed file(s) - waiting for the commit message" if job.message is None else "committing", "need_message" if job.message is None else None)
        job.repeat = False
        self._ask(job)
        w = self.wait_s()
        if not job.msg_event.wait(timeout=(w if w and w > 0 else None)):
            self.set_message(job.id, "")                         # nobody answered in time: the default message
        if job.state == "cancelled":
            return
        self._set(job, "committing and pushing" if p.get("push", True) else "committing", "running")
        try:
            ok, steps = gitops.run(folder, "push" if p.get("push", True) else "commit", job.message)
        except gitops.GitError as e:
            return self._fail(job, str(e))
        job.result = f"{p['name']}: " + "; ".join(steps) + before
        job.state = "done" if ok else "failed"
        self._set(job, job.result)
        self.notify("done", job.snapshot())

    def _fail(self, job, why):
        job.state = "failed"
        job.result = f"{job.pname}: {why}"
        self._set(job, job.result)
        self.notify("done", job.snapshot())


class Watcher(threading.Thread):
    """Looks at some folders every few seconds; a NEW, finished .zip file is handed to the updater. What is in the folders when
    watching starts is ignored (old downloads are never touched)."""

    def __init__(self, folders, updater, interval=3.0):
        super().__init__(daemon=True)
        self.folders = folders                # a function returning the list of folders
        self.updater = updater
        self.interval = interval
        self.stop_evt = threading.Event()
        self.sizes = {}
        self.baseline = None
        self.step()                           # what is there right now is the baseline

    def scan(self):
        found = {}
        for d in self.folders():
            try:
                for n in os.listdir(d):
                    if n.lower().endswith(".zip"):
                        p = os.path.join(d, n)
                        try:
                            found[p] = (os.path.getsize(p), os.path.getmtime(p))
                        except OSError:
                            pass
            except OSError:
                pass
        return found

    def step(self):
        found = self.scan()
        if self.baseline is None:
            self.baseline = {p: v for p, v in found.items()}
            for p in found:
                self.updater.mark_handled(p)
            self.sizes = dict(found)
            return []
        fresh = []
        for p, v in found.items():
            if self.updater.seen(p):
                continue
            if self.sizes.get(p) == v and zipfile.is_zipfile(p):       # same size and time on two looks = the download has finished
                fresh.append(p)
        self.sizes = dict(found)
        for p in fresh:
            self.updater.arrived(p)
        return fresh

    def run(self):
        while not self.stop_evt.wait(self.interval):
            try:
                self.step()
            except Exception:
                pass
