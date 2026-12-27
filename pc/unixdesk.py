"""The macOS and Linux side of the PC app: the same things pc_app.py does on Windows with ctypes, done here with
mss (screen), pynput (mouse, keyboard), Pillow (pictures) and small system tools (clipboard, volume, sleep).

pc_app.py uses this module only when it does not run on Windows. The installers bring the Python packages along; from source:
    pip install mss pynput pillow

macOS asks once for "Screen Recording" and "Accessibility" (System Settings > Privacy & Security). Without them the picture shows only the
wallpaper and clicks do nothing. On Linux an X11 session is needed: Wayland does not let programs see the screen or press keys.
The packages are loaded on first use, so the app still starts and explains the problem when one is missing."""
import os
import shutil
import subprocess
import sys
import threading
import time

IS_MAC = sys.platform == "darwin"
_lock = threading.RLock()
_have = {}


class Unsupported(RuntimeError):
    pass


def cfg_base():
    """Where settings folders go on this system."""
    if IS_MAC:
        return os.path.expanduser("~/Library/Application Support")
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def _why(e):
    if not IS_MAC and os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        return "this Linux session uses Wayland, which does not allow it: log out and choose an X11 / Xorg session on the login screen"
    return f"{e}"


def prepare():
    """Create the mouse and keyboard controllers. Called on the main thread at start: macOS wants the keyboard layout read there."""
    with _lock:
        if "mouse" in _have:
            return True
        try:
            from pynput import keyboard, mouse
            _have.update(kb=keyboard, ms=mouse, mouse=mouse.Controller(), keyboard=keyboard.Controller())
            return True
        except Exception as e:                       # ImportError, or no display
            _have["err"] = _why(e)
            return False


def _need():
    if "mouse" not in _have and not prepare():
        raise Unsupported("the mouse and keyboard cannot be used here: " + _have.get("err", "unknown reason"))
    return _have


def _tool(cmd, text=None, timeout=10):
    try:
        r = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode == 0, r.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return False, ""


# ---- screen
def _shot():
    """(left, top, width, height in mouse units, monitors, PIL image RGB of that size)"""
    try:
        import mss
        from PIL import Image
        with mss.mss() as s:
            m = s.monitors[0]
            raw = s.grab(m)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            if img.size != (m["width"], m["height"]):               # Retina: the picture has more pixels than the mouse has positions
                img = img.resize((m["width"], m["height"]), Image.LANCZOS)
            return m["left"], m["top"], m["width"], m["height"], len(s.monitors) - 1, img
    except Exception as e:
        raise RuntimeError("could not take a picture of the screen: " + _why(e))


def geometry():
    """(left, top, width, height, monitor count) of the whole desktop."""
    try:
        import mss
        with mss.mss() as s:
            m = s.monitors[0]
            return m["left"], m["top"], m["width"], m["height"], len(s.monitors) - 1
    except Exception as e:
        raise RuntimeError("could not read the screen size: " + _why(e))


def screen_size():
    try:
        return geometry()[2:4]
    except RuntimeError:
        return 1920, 1080


def grab(scope=None):
    """(width, height, BGRA bytes). scope = a scope snapshot to draw into the picture (there is no see-through window on these systems)."""
    _, _, w, h, _, img = _shot()
    if scope and scope.get("on"):
        draw_scope(img, scope)
    return w, h, img.convert("RGBA").tobytes("raw", "BGRA")


def frame(max_w, quality):
    """One live-view picture: (screen width, screen height, JPEG bytes)."""
    import io
    _, _, w, h, _, img = _shot()
    if w > max_w:
        img = img.resize((max_w, max(1, round(h * max_w / w))))
    b = io.BytesIO()
    img.save(b, "JPEG", quality=max(10, min(95, int(quality))))
    return w, h, b.getvalue()


def draw_scope(img, s):
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    W, H = img.size
    x0, y0, x1, y1 = s["region"]
    ax, ay, bx, by = x0 * (W - 1), y0 * (H - 1), x1 * (W - 1), y1 * (H - 1)

    def label(x, y, t, fill):
        w = d.textlength(t)
        d.rectangle((x - 2, y - 1, x + w + 2, y + 12), fill="#FFFFFF")
        d.text((x, y), t, fill=fill)
    if not s["full"]:
        d.rectangle((ax, ay, bx, by), outline="#FF9500", width=3)
    if s["grid"]:
        import scope as scope_mod
        cols, rows = s["grid"]
        cw, ch = (bx - ax) / cols, (by - ay) / rows
        for i in range(cols + 1):
            d.line((ax + i * cw, ay, ax + i * cw, by), fill="#0A84FF")
        for j in range(rows + 1):
            d.line((ax, ay + j * ch, bx, ay + j * ch), fill="#0A84FF")
        if cw >= 20 and ch >= 14:
            for j in range(rows):
                for i in range(cols):
                    label(ax + i * cw + 3, ay + j * ch + 2, f"{scope_mod.col_name(i)}{j + 1}", "#0A4FA8")
    px, py = s["px"] * (W - 1), s["py"] * (H - 1)
    d.line((px - 22, py, px + 22, py), fill="#FF2D2D", width=2)
    d.line((px, py - 22, px, py + 22), fill="#FF2D2D", width=2)
    d.ellipse((px - 6, py - 6, px + 6, py + 6), fill="#FF2D2D", outline="#FFFFFF")
    label(px + 12, py + 12, f"{s['px'] * 100:.1f}%, {s['py'] * 100:.1f}%", "#111827")


# ---- mouse
def move(x, y):
    left, top = geometry()[:2]
    _need()["mouse"].position = (left + x, top + y)


def position():
    left, top = geometry()[:2]
    x, y = _need()["mouse"].position
    return int(x - left), int(y - top)


def _btn(name):
    return getattr(_need()["ms"].Button, {"l": "left", "r": "right", "m": "middle"}.get(name, name))


def button(name, down):
    m = _need()["mouse"]
    (m.press if down else m.release)(_btn(name))


def click(name, count=1):
    _need()["mouse"].click(_btn(name), count)


def drag(steps, pause):
    left, top = geometry()[:2]
    m = _need()["mouse"]
    m.position = (left + steps[0][0], top + steps[0][1])
    time.sleep(0.1)
    m.press(_btn("left"))
    try:
        time.sleep(0.12)
        for p in steps[1:]:
            m.position = (left + p[0], top + p[1])
            time.sleep(pause)
        time.sleep(0.12)
    finally:
        m.release(_btn("left"))


def scroll(dx, dy):
    """In wheel notches: dy > 0 = up, dx > 0 = right."""
    _need()["mouse"].scroll(dx, dy)


# ---- keyboard (names as in pc_app._VK)
_NAMES = {"ctrl": "ctrl", "shift": "shift", "alt": "alt", "win": "cmd", "enter": "enter", "esc": "esc", "tab": "tab", "space": "space", "backspace": "backspace",
          "delete": "delete", "insert": "insert", "home": "home", "end": "end", "pageup": "page_up", "pagedown": "page_down", "left": "left", "up": "up",
          "right": "right", "down": "down", "printscreen": "print_screen", "capslock": "caps_lock", "numlock": "num_lock", "scrolllock": "scroll_lock",
          "pause": "pause", "menu": "menu", "volumeup": "media_volume_up", "volumedown": "media_volume_down", "volumemute": "media_volume_mute",
          "playpause": "media_play_pause", "nexttrack": "media_next", "prevtrack": "media_previous"}
_CHARS = {"minus": "-", "equals": "=", "comma": ",", "period": ".", "slash": "/", "backquote": "`", "semicolon": ";", "quote": "'", "bracketleft": "[",
          "bracketright": "]", "backslash": "\\", "nummultiply": "*", "numadd": "+", "numsubtract": "-", "numdecimal": ".", "numdivide": "/"}


def _key(name):
    K = _need()["kb"].Key
    if name in _CHARS:
        return _CHARS[name]
    if name.startswith("num") and name[3:].isdigit():
        return name[3:]
    if len(name) == 1:
        return name
    k = getattr(K, _NAMES.get(name, name), None)
    if k is None:
        raise Unsupported(f"the key '{name}' does not exist on this system")
    return k


def combo(mods, key, repeat=1):
    kb = _need()["keyboard"]
    keys, k = [_key(m) for m in mods], _key(key)
    held = []
    try:
        for m in keys:
            kb.press(m)
            held.append(m)
            time.sleep(0.012)
        for _ in range(repeat):
            kb.press(k)
            time.sleep(0.018)
            kb.release(k)
            time.sleep(0.018)
    finally:
        for m in reversed(held):
            kb.release(m)


def edit_combo(letter):
    """Copy, paste, select all: Cmd on a Mac, Ctrl elsewhere."""
    combo(["win" if IS_MAC else "ctrl"], letter)


def key_event(name, down):
    kb = _need()["keyboard"]
    (kb.press if down else kb.release)(_key(name))


def type_char(ch):
    kb = _need()["keyboard"]
    K = _need()["kb"].Key
    if ch in "\r\n":
        ch = K.enter
    elif ch == "\t":
        ch = K.tab
    kb.press(ch)
    kb.release(ch)


# ---- clipboard
def _clip_cmds():
    if IS_MAC:
        return ["pbpaste"], ["pbcopy"]
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return ["wl-paste", "--no-newline", "--type", "text"], ["wl-copy"]
    if shutil.which("xclip"):
        return ["xclip", "-selection", "clipboard", "-o"], ["xclip", "-selection", "clipboard", "-i"]
    if shutil.which("xsel"):
        return ["xsel", "-b", "-o"], ["xsel", "-b", "-i"]
    raise Unsupported("the clipboard needs xclip (sudo apt install xclip)")


def clip_get():
    """The text on the clipboard, or None."""
    ok, out = _tool(_clip_cmds()[0], timeout=3)
    return out if ok and out else None


def clip_set(text):
    cmd = _clip_cmds()[1]
    env = dict(os.environ, LC_CTYPE="UTF-8") if IS_MAC else None                 # pbcopy reads its input in the locale's encoding
    try:                                                                         # (no output pipes: xclip stays alive in the background and would keep them open)
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        p.communicate(text.encode("utf-8"), timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"could not set the clipboard: {e}")
    if p.returncode:
        raise RuntimeError("could not set the clipboard")


# ---- volume
def volume(arg):
    """'up' | 'down' | 'mute' | 0-100 -> True if it worked"""
    if IS_MAC:
        if arg == "mute":
            s = "set volume output muted (not (output muted of (get volume settings)))"
        elif arg in ("up", "down"):
            s = f"set volume output volume ((output volume of (get volume settings)) {'+' if arg == 'up' else '-'} 10)"
        else:
            s = f"set volume output volume {int(arg)}"
        return _tool(["osascript", "-e", s])[0]
    if shutil.which("pactl"):
        if arg == "mute":
            return _tool(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])[0]
        return _tool(["pactl", "set-sink-volume", "@DEFAULT_SINK@", {"up": "+10%", "down": "-10%"}.get(arg, f"{arg}%")])[0]
    if shutil.which("amixer"):
        return _tool(["amixer", "-q", "set", "Master", {"up": "10%+", "down": "10%-", "mute": "toggle"}.get(arg, f"{arg}%")])[0]
    raise Unsupported("volume control needs pactl (PulseAudio / PipeWire) or amixer")


# ---- power, sleep
def power():
    """Same shape as pc_app.power_status()."""
    if IS_MAC:
        import re
        ok, out = _tool(["pmset", "-g", "batt"])
        if not ok:
            return None
        m = re.search(r"(\d+)%;\s*([a-zA-Z ]+)", out)
        return {"has_battery": bool(m), "ac": "AC Power" in out, "charging": bool(m and m.group(2).strip().startswith("charging")), "percent": int(m.group(1)) if m else None}
    base, bat, ac = "/sys/class/power_supply", None, None

    def read(*p):
        try:
            with open(os.path.join(base, *p)) as f:
                return f.read().strip()
        except OSError:
            return ""
    try:
        names = os.listdir(base)
    except OSError:
        return None
    for n in names:
        t = read(n, "type")
        if t == "Battery" and read(n, "scope") != "Device" and bat is None:
            bat = n
        elif t == "Mains":
            ac = read(n, "online") == "1" or bool(ac)
    pct = read(bat, "capacity") if bat else ""
    status = read(bat, "status") if bat else ""
    return {"has_battery": bat is not None, "ac": ac if ac is not None else (status != "Discharging" if bat else True), "charging": status == "Charging",
            "percent": int(pct) if pct.isdigit() else None}


_awake = {"p": None}


def awake(on, screen=False):
    """Keep the computer awake with the system's own tool, tied to this process."""
    p = _awake["p"]
    if p is not None:
        p.terminate()
        _awake["p"] = None
    if not on:
        return
    if IS_MAC:
        cmd = ["caffeinate", "-i"] + (["-d"] if screen else []) + ["-w", str(os.getpid())]
    elif shutil.which("systemd-inhibit"):
        cmd = ["systemd-inhibit", "--what=" + ("idle:sleep" if screen else "sleep"), "--who=PC Remote", "--why=keep awake", "tail", f"--pid={os.getpid()}", "-f", "/dev/null"]
    else:
        return
    try:
        _awake["p"] = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


# ---- opening folders, starting at sign-in, one copy only
def open_path(path):
    subprocess.Popen(["open" if IS_MAC else "xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _auto_file(name):
    return os.path.expanduser(f"~/Library/LaunchAgents/com.pcremote.{name.lower()}.plist") if IS_MAC else os.path.join(cfg_base(), "autostart", name.lower() + ".desktop")


def _auto_text(name, args):
    if IS_MAC:
        from xml.sax.saxutils import escape
        items = "".join(f"<string>{escape(a)}</string>" for a in args)
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                f'<plist version="1.0"><dict><key>Label</key><string>com.pcremote.{name.lower()}</string><key>ProgramArguments</key><array>{items}</array>'
                "<key>RunAtLoad</key><true/></dict></plist>\n")
    quoted = " ".join('"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`").replace("%", "%%") + '"' for a in args)
    return f"[Desktop Entry]\nType=Application\nName={name}\nExec={quoted}\nX-GNOME-Autostart-enabled=true\n"


def autostart_get(name):
    try:
        with open(_auto_file(name), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def autostart_set(name, args, on):
    p = _auto_file(name)
    try:
        if on:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(_auto_text(name, args))
        elif os.path.exists(p):
            os.remove(p)
        return None
    except OSError as e:
        return str(e)


_instance = {"f": None}


def single_instance(folder):
    import fcntl
    os.makedirs(folder, exist_ok=True)
    f = open(os.path.join(folder, "instance.lock"), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _instance["f"] = f
    return True


def fix_certificates():
    """A packed app does not find the system's certificates on every Linux and on macOS: use the bundled ones then."""
    import ssl
    if os.environ.get("SSL_CERT_FILE") or os.path.exists(ssl.get_default_verify_paths().cafile or ""):
        return
    try:
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()
    except ImportError:
        pass
