"""Windows on the screen and installed programs, on Windows, macOS and Linux:  window:...  and  app:...

Only fixed operations: list / find / bring to the front / ask to close a window, and start a program that the system itself lists as
installed (Start menu, /Applications, .desktop files). A name is only ever compared with that list, never run as a command."""
import glob
import os
import re
import shutil
import subprocess
import sys
import time

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
WINDOW_USAGE = "usage: window:list | window:active | window:focus:<part of the title> | window:max:<part of the title> | window:wait:<part of the title>[:<seconds 1-20>] | window:close:<part of the title>"
APP_USAGE = "usage: app:open:<name> or app:find:<name>"
NO_WINDOW = 0x08000000 if IS_WIN else 0


def _run(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        return r.returncode == 0, (r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return False, ""


# ---------------------------------------------------------------------------------------------------------------- windows
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _u = ctypes.WinDLL("user32", use_last_error=True)             # an own handle: argument types set here do not touch other modules
    _PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _u.EnumWindows.argtypes = [_PROC, wintypes.LPARAM]
    _u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _u.IsWindowVisible.argtypes = [wintypes.HWND]
    _u.IsIconic.argtypes = [wintypes.HWND]
    _u.GetForegroundWindow.restype = wintypes.HWND
    _u.SetForegroundWindow.argtypes = [wintypes.HWND]
    _u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    _dwm = ctypes.WinDLL("dwmapi")
    _dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

    def _title(h):
        buf = ctypes.create_unicode_buffer(512)
        _u.GetWindowTextW(h, buf, 512)
        return buf.value

    def windows():
        """[(handle, title, minimized)] of the normal windows, front one first."""
        out = []

        def each(h, _l):
            if _u.IsWindowVisible(h):
                t = _title(h)
                cloaked = wintypes.DWORD(0)                       # suspended Store apps are "visible" but not on the screen
                _dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
                tool = _u.GetWindowLongW(h, -20) & 0x80
                if t and not cloaked.value and not tool and t != "Program Manager":
                    out.append((h, t, bool(_u.IsIconic(h))))
            return True
        _u.EnumWindows(_PROC(each), 0)
        return out

    def active_title():
        h = _u.GetForegroundWindow()
        return _title(h) if h else ""

    def _focus(w):
        h, _, mini = w
        if mini:
            _u.ShowWindow(h, 9)                                   # SW_RESTORE
        if _u.GetForegroundWindow() != h:
            _u.keybd_event(0x12, 0, 0, 0)                         # Windows only lets the program with the last input change the front window
            _u.SetForegroundWindow(h)
            _u.keybd_event(0x12, 0, 2, 0)
        time.sleep(0.2)
        return _u.GetForegroundWindow() == h

    _u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

    def _maximize(w):
        _u.ShowWindow(w[0], 3)                                    # SW_MAXIMIZE
        time.sleep(0.3)
        return True

    def where(w):
        """How much of the window is on the screen, in words a model can use."""
        r = wintypes.RECT()
        if not _u.GetWindowRect(w[0], ctypes.byref(r)):
            return ""
        sw, sh = _u.GetSystemMetrics(0), _u.GetSystemMetrics(1)
        pc = [round(100 * v / n) for v, n in ((r.left, sw), (r.top, sh), (r.right, sw), (r.bottom, sh))]
        off = _u.GetSystemMetrics(80) == 1 and (pc[0] < -3 or pc[1] < -3 or pc[2] > 103 or pc[3] > 103)
        return f" It covers x {pc[0]}-{pc[2]}%, y {pc[1]}-{pc[3]}% of the screen." + (" PART OF IT IS OFF THE SCREEN: use window:max to see all of it." if off else "")

    def _close(w):
        return bool(_u.PostMessageW(w[0], 0x0010, 0, 0))          # WM_CLOSE: the program may still ask to save
elif IS_MAC:
    def _osa(script, *args):
        return _run(["osascript", "-e", script, *args])

    def windows():
        ok, out = _osa('tell application "System Events" to set r to ""\ntell application "System Events"\nrepeat with p in (processes whose background only is false)\n'
                       'repeat with w in windows of p\nset r to r & (name of p) & " - " & (name of w) & linefeed\nend repeat\nend repeat\nend tell\nreturn r')
        return [(ln.split(" - ", 1)[0], ln, False) for ln in out.splitlines() if ln.strip()] if ok else []

    def active_title():
        ok, out = _osa('tell application "System Events"\nset p to first process whose frontmost is true\nset t to name of p\n'
                       'try\nset t to t & " - " & (name of front window of p)\nend try\nend tell\nreturn t')
        return out if ok else ""

    def where(w):
        return ""

    def _maximize(w):
        ok, size = _osa('tell application "Finder" to get bounds of window of desktop')
        nums = re.findall(r"-?\d+", size)
        if not ok or len(nums) != 4:
            return False
        return _osa('on run argv\ntell application "System Events" to tell front window of process (item 1 of argv)\nset position to {0, 25}\n'
                    'set size to {(item 2 of argv) as integer, (item 3 of argv) as integer}\nend tell\nend run', w[0], nums[2], str(int(nums[3]) - 25))[0]

    def _focus(w):
        return _osa("on run argv\ntell application (item 1 of argv) to activate\nend run", w[0])[0]

    def _close(w):
        name = w[1].split(" - ", 1)[-1]
        return _osa('on run argv\ntell application "System Events" to tell process (item 1 of argv) to click (first button of (first window whose name is (item 2 of argv)) '
                    'whose subrole is "AXCloseButton")\nend run', w[0], name)[0]
else:
    def windows():
        ok, out = _run(["wmctrl", "-l"])
        rows = [ln.split(None, 3) for ln in out.splitlines()] if ok else []
        return [(r[0], r[3], False) for r in rows if len(r) == 4]

    def active_title():
        return _run(["xdotool", "getactivewindow", "getwindowname"])[1]

    def where(w):
        return ""

    def _maximize(w):
        return _run(["wmctrl", "-i", "-r", w[0], "-b", "add,maximized_vert,maximized_horz"])[0]

    def _focus(w):
        return _run(["wmctrl", "-i", "-a", w[0]])[0]

    def _close(w):
        return _run(["wmctrl", "-i", "-c", w[0]])[0]


def pick(items, text, name=lambda x: x):
    """The items that fit best: same name, else starts with it, else contains it, else contains all its words."""
    q = " ".join((text or "").lower().split())
    if not q:
        return []
    names = [(it, " ".join(name(it).lower().split())) for it in items]
    for test in (lambda n: n == q, lambda n: n.startswith(q), lambda n: q in n, lambda n: all(p in n for p in q.split())):
        hit = [it for it, n in names if test(n)]
        if hit:
            return hit
    return []


def _missing_tool():
    if not IS_WIN and not IS_MAC and not shutil.which("wmctrl"):
        return "install wmctrl and xdotool for the window commands (sudo apt install wmctrl xdotool)"
    return ""


def window_command(arg):
    """-> (ok, text)"""
    op, _, rest = (arg or "").strip().partition(":")
    op, rest = op.strip().lower(), rest.strip()
    why = _missing_tool()
    if why:
        return False, why
    if op in ("", "list"):
        ws = windows()
        front = active_title()
        return True, ("Front window: " + (front or "(none)") + "\nOpen windows:\n" + "\n".join("- " + w[1][:140] + (" (minimized)" if w[2] else "") for w in ws[:40])) if ws else "No windows are open."
    if op == "active":
        return True, "Front window: " + (active_title() or "(none)")
    if op == "wait" and rest:
        m = re.fullmatch(r"(.+?):(\d{1,2})", rest)
        title, secs = (m.group(1), max(1, min(20, int(m.group(2))))) if m else (rest, 10)
        end = time.time() + secs
        while True:
            hit = pick(windows(), title, lambda w: w[1])
            if hit:
                return True, f"The window is there: {hit[0][1][:140]}. Front window: {active_title() or '(none)'}"
            if time.time() >= end:
                return False, f"No window with '{title}' in its title appeared within {secs} s. window:list shows what is open."
            time.sleep(0.3)
    if op in ("focus", "max", "close") and rest:
        hit = pick(windows(), rest, lambda w: w[1])
        if not hit:
            return False, f"No open window has '{rest}' in its title. window:list shows what is open."
        if op == "close":
            if len(hit) > 1:
                return False, "More than one window matches: " + "; ".join(w[1][:80] for w in hit[:6])
            return (True, f"Asked '{hit[0][1][:120]}' to close (it may ask about unsaved work).") if _close(hit[0]) else (False, "The window could not be closed.")
        if _focus(hit[0]):
            if op == "max" and not _maximize(hit[0]):
                return False, f"'{hit[0][1][:120]}' is in front, but it could not be made full size."
            return True, f"In front now{', full size' if op == 'max' else ''}: {hit[0][1][:140]}.{where(hit[0]) if op == 'focus' else ''}"
        return False, f"The system did not bring '{hit[0][1][:120]}' to the front. Front window: {active_title() or '(none)'}"
    return False, WINDOW_USAGE


# ---------------------------------------------------------------------------------------------------------------- programs
_apps = {"t": 0.0, "list": []}


def apps():
    """[(name, id)] of the installed programs, kept for 5 minutes."""
    if _apps["list"] and time.time() - _apps["t"] < 300:
        return _apps["list"]
    out = []
    if IS_WIN:
        ok, txt = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ForEach-Object { $_.Name + \"`t\" + $_.AppID }"], 40)
        out = [tuple(ln.split("\t", 1)) for ln in txt.splitlines() if "\t" in ln]
    elif IS_MAC:
        for d in ("/Applications", "/System/Applications", "/System/Applications/Utilities", "/Applications/Utilities", os.path.expanduser("~/Applications")):
            out += [(os.path.basename(p)[:-4], p) for p in glob.glob(d + "/*.app")]
    else:
        dirs = [os.path.expanduser("~/.local/share")] + (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") + ["/var/lib/flatpak/exports/share", "/var/lib/snapd/desktop"]
        for d in dirs:
            for p in glob.glob(os.path.join(d, "applications", "*.desktop")):
                try:
                    with open(p, encoding="utf-8", errors="replace") as f:
                        txt = f.read()
                except OSError:
                    continue
                m = re.search(r"^Name=(.+)$", txt, re.M)
                if m and not re.search(r"^(NoDisplay|Hidden)=true", txt, re.M | re.I):
                    out.append((m.group(1).strip(), p))
    if out:
        _apps.update(t=time.time(), list=out)
    return out


def app_command(arg):
    op, _, rest = (arg or "").strip().partition(":")
    op, rest = op.strip().lower(), rest.strip()
    if op not in ("open", "find") or not rest:
        return False, APP_USAGE
    if op == "open":
        rest = re.sub(r"\.(exe|app|lnk)$", "", rest, flags=re.I)
    hit = pick(apps(), rest, lambda a: a[0])
    if not hit:
        return False, f"No installed program is called '{rest}'."
    names = list(dict.fromkeys(a[0] for a in hit))
    if op == "find":
        return True, "Matching programs: " + "; ".join(names[:15])
    if len(names) > 1:
        return False, "More than one program matches, use the full name: " + "; ".join(names[:10])
    name, ident = hit[0]
    try:
        if IS_WIN:
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + ident])
        elif IS_MAC:
            subprocess.Popen(["open", ident])
        else:
            subprocess.Popen(["gio", "launch", ident] if shutil.which("gio") else ["gtk-launch", os.path.basename(ident)], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return False, f"Could not start {name}: {e}"
    return True, f"Starting {name}. Use window:wait to see when its window is there."
