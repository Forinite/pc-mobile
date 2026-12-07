"""PC Remote MVP (Windows). Standard library only: tkinter + urllib + ctypes. No pip packages needed to run.

Shows text messages sent from the phone via Supabase and acknowledges them.

Message text is NEVER run as a shell command. The only things that can happen are the fixed actions in
ACTIONS below (screenshot, volume, mouse, click, enter, folder listing, zip extraction, idle overlay, keep-awake, zip download, display info). A message runs an action only if the whole message is
exactly a known command such as "screenshot" or "volume:50". The GUI icons call the very same
execute() function, so phone messages and PC buttons behave identically.
"""
import base64
import hashlib
import json
import math
import os
import queue
import re
import secrets
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import zlib
import struct
from array import array
from dataclasses import dataclass
from operator import itemgetter
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
from typing import Optional

CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "PCRemoteMVP")
CFG_FILE = os.path.join(CFG_DIR, "config.json")
SHOT_DIR = os.path.join(CFG_DIR, "screenshots")
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no look-alike characters
POLL_MS = 2000
PAGE_LIMIT = 200                                # must match the limit in supabase/setup.sql
MAX_TEXT = 20000                                # longest text that can be pasted / shared; must match supabase/setup.sql
IS_WIN = sys.platform == "win32"
APP_VERSION = "0.13"
# ---- look of the PC window: one small palette + font used by every widget (see App.apply_theme) ----
PAL = dict(bg="#F3F4F6", card="#FFFFFF", text="#111827", muted="#6B7280", line="#E5E7EB",
           accent="#2563EB", accent_dark="#1D4ED8", accent_soft="#DBEAFE", ok="#15803D", warn="#B45309", err="#B91C1C")
UI_FONT = "Segoe UI" if sys.platform == "win32" else "TkDefaultFont"
BUILD = "dev"          # the GitHub build replaces this with its run number (pc/stamp_build.py)
FEATURES = "screenshot, volume, mouse move, click, right/double-click, enter key, select all, copy, paste, copied-text sharing, folder sharing (PC button + Files tab), zip extraction into saved folders, idle overlay wallpaper, keep-awake, online/charging indicators, zip upload from phone (download button or zip:download command), display info"


# ======================================================================================
# Config + Supabase helpers (unchanged behaviour)
# ======================================================================================
def load_cfg():
    try:
        with open(CFG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {}   # unreadable config: start fresh (user re-enters it)


def save_cfg(cfg):
    os.makedirs(CFG_DIR, exist_ok=True)
    with open(CFG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f)


def new_room():
    return "".join(secrets.choice(ALPHABET) for _ in range(16))


def rpc(url, key, fn, payload, timeout=10):
    """Call a Supabase SQL function over HTTPS."""
    headers = {"Content-Type": "application/json", "apikey": key}
    if key.startswith("eyJ"):                      # legacy JWT-style anon key
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(f"{url}/rest/v1/rpc/{fn}", data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Network error: {e.reason}")
    return json.loads(raw) if raw.strip() else None


def local_time(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S")
    except (ValueError, AttributeError):
        return str(iso)


# ======================================================================================
# Actions: the ONE place where "things the PC can do" live.
# Phone messages and GUI icons both go through execute(); neither has its own copy.
# ======================================================================================
@dataclass
class Result:
    ok: bool
    text: str                       # one-line human-readable outcome
    file: Optional[str] = None      # a file produced by the action (e.g. screenshot path) -> offered to the phone
    value: Optional[int] = None     # e.g. the volume that was set, so the GUI slider can follow
    preview: Optional[bytes] = None         # phone-sized PNG of a screenshot (what actually gets uploaded)
    screen: Optional[tuple] = None          # (width, height) of the real screen the screenshot came from
    fs: Optional[tuple] = None              # (request id, json text) answer to a folder request -> sent to the phone (also when it failed)


if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    # Explicit signatures: without them 64-bit handles get truncated to 32 bits.
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCursorPos.restype = wintypes.BOOL
    _user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _user32.GetClipboardSequenceNumber.argtypes = []
    _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterClipboardFormatW.restype = wintypes.UINT
    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL
    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    _gdi32.BitBlt.restype = wintypes.BOOL
    _gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                                 ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    _gdi32.GetDIBits.restype = ctypes.c_int
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _gdi32.DeleteDC.restype = wintypes.BOOL

    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    class _SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),     # unsigned: 255 means "unknown"
                    ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]

    _user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
    _user32.GetLastInputInfo.restype = wintypes.BOOL
    _kernel32.GetTickCount.argtypes = []
    _kernel32.GetTickCount.restype = wintypes.DWORD
    _kernel32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(_SYSTEM_POWER_STATUS)]
    _kernel32.GetSystemPowerStatus.restype = wintypes.BOOL
    _kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    _kernel32.SetThreadExecutionState.restype = wintypes.DWORD

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class _real_pixels:
    """Make this worker thread DPI-aware while capturing, then put it back.

    Done per-thread (not per-process) so the Tk window keeps its normal look/scaling, while GetSystemMetrics and
    BitBlt still report/return true physical pixels on scaled (125%, 150%...) displays.
    """

    def __enter__(self):
        self.old = None
        if IS_WIN:
            try:
                f = _user32.SetThreadDpiAwarenessContext
                f.argtypes = [ctypes.c_void_p]
                f.restype = ctypes.c_void_p
                self.old = f(ctypes.c_void_p(-4))      # PER_MONITOR_AWARE_V2 (Windows 10 1703+)
            except (AttributeError, OSError):
                self.old = None                         # older Windows: capture may be at scaled size
        return self

    def __exit__(self, *exc):
        if IS_WIN and self.old:
            try:
                _user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(self.old))
            except (AttributeError, OSError):
                pass


def encode_png(width, height, bgra):
    """Encode a top-down 32-bit BGRA buffer as an RGB PNG using only zlib (no Pillow needed)."""
    px = bytearray(bgra)
    rgb = bytearray(width * height * 3)
    rgb[0::3] = px[2::4]    # R
    rgb[1::3] = px[1::4]    # G
    rgb[2::3] = px[0::4]    # B
    stride = width * 3
    raw = b"".join(b"\x00" + bytes(rgb[y * stride:(y + 1) * stride]) for y in range(height))

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 3))
            + chunk(b"IEND", b""))


def downscale_bgra(w, h, bgra, max_w):
    """Nearest-neighbour downscale of a top-down BGRA buffer to at most max_w pixels wide (same aspect ratio)."""
    if w <= max_w:
        return w, h, bgra
    tw = max_w
    th = max(1, round(h * tw / w))
    xs = [min(w - 1, int((i + 0.5) * w / tw)) for i in range(tw)]
    ys = [min(h - 1, int((j + 0.5) * h / th)) for j in range(th)]
    src = array("I")
    if src.itemsize != 4:
        raise RuntimeError("unexpected integer size")
    src.frombytes(bgra)
    pick = itemgetter(*xs)
    out = array("I")
    for y in ys:
        out.extend(pick(src[y * w:(y + 1) * w]))
    return tw, th, out.tobytes()


def make_preview(w, h, bgra):
    """Phone-sized PNG. Shrinks further if the file would be too big to send comfortably."""
    for max_w in (1280, 960, 640):
        pw, ph, small = downscale_bgra(w, h, bgra, max_w)
        png = encode_png(pw, ph, small)
        if len(png) <= 2_500_000:
            break
    return png


def _grab_screen():
    """Capture the whole virtual desktop (all monitors). Returns (width, height, bgra_bytes)."""
    SM_X, SM_Y, SM_CX, SM_CY = 76, 77, 78, 79
    SRCCOPY, CAPTUREBLT, DIB_RGB = 0x00CC0020, 0x40000000, 0
    with _real_pixels():
        x, y = _user32.GetSystemMetrics(SM_X), _user32.GetSystemMetrics(SM_Y)
        w, h = _user32.GetSystemMetrics(SM_CX), _user32.GetSystemMetrics(SM_CY)
        if w <= 0 or h <= 0:
            raise RuntimeError("could not read screen size")
        screen = _user32.GetDC(None)
        if not screen:
            raise RuntimeError("could not access the screen")
        mem = bmp = None
        try:
            mem = _gdi32.CreateCompatibleDC(screen)
            bmp = _gdi32.CreateCompatibleBitmap(screen, w, h)
            if not mem or not bmp:
                raise RuntimeError("could not allocate a bitmap")
            old = _gdi32.SelectObject(mem, bmp)
            ok = _gdi32.BitBlt(mem, 0, 0, w, h, screen, x, y, SRCCOPY | CAPTUREBLT)
            _gdi32.SelectObject(mem, old)
            if not ok:
                raise RuntimeError("screen copy failed (is the screen locked?)")
            hdr = _BITMAPINFOHEADER()
            hdr.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            hdr.biWidth, hdr.biHeight = w, -h          # negative height = top-down rows
            hdr.biPlanes, hdr.biBitCount, hdr.biCompression = 1, 32, 0
            buf = ctypes.create_string_buffer(w * h * 4)
            if _gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(hdr), DIB_RGB) == 0:
                raise RuntimeError("could not read pixels (is the screen locked?)")
            return w, h, buf.raw
        finally:
            if bmp:
                _gdi32.DeleteObject(bmp)
            if mem:
                _gdi32.DeleteDC(mem)
            _user32.ReleaseDC(None, screen)


def act_screenshot(arg):
    """Take a screenshot and save it on this PC. Always saved locally; sending to the phone is a separate step."""
    if arg:
        return Result(False, "usage: screenshot")
    if not IS_WIN:
        return Result(False, "screenshots are only supported on Windows")
    w, h, bgra = _grab_screen()
    png = encode_png(w, h, bgra)
    os.makedirs(SHOT_DIR, exist_ok=True)
    path = os.path.join(SHOT_DIR, f"screenshot_{datetime.now():%Y%m%d_%H%M%S}.png")
    n = 1
    while os.path.exists(path):                          # two shots in the same second
        n += 1
        path = os.path.join(SHOT_DIR, f"screenshot_{datetime.now():%Y%m%d_%H%M%S}_{n}.png")
    with open(path, "wb") as f:
        f.write(png)
    return Result(True, f"Screenshot saved ({w}x{h}): {path}", file=path,
                  preview=make_preview(w, h, bgra), screen=(w, h))


def _tap_key(vk, times=1):
    for _ in range(times):
        _user32.keybd_event(vk, 0, 0, 0)
        _user32.keybd_event(vk, 0, 2, 0)                 # KEYEVENTF_KEYUP
        time.sleep(0.003)


def act_volume(arg):
    """volume:0-100 (absolute), volume:up, volume:down, volume:mute (toggle).

    Windows only exposes relative volume keys without extra packages: each key press moves volume by 2%.
    So an absolute level is "press down 50 times to reach 0, then up level/2 times".
    """
    VK_MUTE, VK_DOWN, VK_UP = 0xAD, 0xAE, 0xAF
    arg = (arg or "").strip()
    if not IS_WIN:
        return Result(False, "volume control is only supported on Windows")
    if arg == "mute":
        _tap_key(VK_MUTE)
        return Result(True, "Mute toggled")
    if arg in ("up", "down"):
        _tap_key(VK_UP if arg == "up" else VK_DOWN, 5)
        return Result(True, f"Volume {arg} 10%")
    if arg.isdigit() and 0 <= int(arg) <= 100:
        level = int(arg)
        steps = round(level / 2)
        _tap_key(VK_DOWN, 50)
        _tap_key(VK_UP, steps)
        return Result(True, f"Volume set to ~{steps * 2}%", value=steps * 2)
    return Result(False, "usage: volume:0-100, volume:up, volume:down or volume:mute")


MOUSE_USAGE = "usage: mouse:X,Y  (each as a percent like 50% or as pixels like 960; 0,0 = top-left of the screen)"


def resolve_mouse(arg, w, h):
    """Turn "50%,25%" / "960,540" / mixed into pixel coordinates on a w x h screen.

    Percent is of the screen size, pixels are from the top-left. Values past the edge stop at the edge.
    Returns (x, y, clamped). Raises ValueError with a usage message for anything else.
    """
    parts = [p.strip() for p in (arg or "").split(",")]
    if len(parts) != 2 or not all(parts):
        raise ValueError(MOUSE_USAGE)
    out, clamped = [], False
    for tok, size in zip(parts, (w, h)):
        pct = tok.endswith("%")
        num = tok[:-1] if pct else (tok[:-2] if tok.endswith("px") else tok)
        try:
            v = float(num)
        except ValueError:
            raise ValueError(MOUSE_USAGE)
        if not math.isfinite(v):
            raise ValueError(MOUSE_USAGE)
        pos = int(round(v / 100 * (size - 1) if pct else v))
        edge = max(0, min(size - 1, pos))
        clamped = clamped or edge != pos
        out.append(edge)
    return out[0], out[1], clamped


def act_mouse(arg):
    """Move the mouse pointer. Uses the same coordinate space as the screenshot (the whole desktop, all monitors)."""
    if not IS_WIN:
        return Result(False, "mouse control is only supported on Windows")
    with _real_pixels():
        gm = _user32.GetSystemMetrics
        vx, vy, w, h = gm(76), gm(77), gm(78), gm(79)
        try:
            x, y, clamped = resolve_mouse(arg, w, h)
        except ValueError as e:
            return Result(False, str(e))
        if not _user32.SetCursorPos(vx + x, vy + y):
            raise RuntimeError("Windows refused to move the cursor (is a secure prompt open?)")
    pct = f"{x * 100 / max(1, w - 1):.1f}%, {y * 100 / max(1, h - 1):.1f}%"
    return Result(True, f"Mouse moved to {x}, {y} of {w}x{h} ({pct})" + (" - limited to the screen edge" if clamped else ""))


def _cursor_pos():
    """Current pointer position in the same coordinates as screenshots / mouse:X,Y (top-left of the desktop = 0,0)."""
    pt = wintypes.POINT()
    with _real_pixels():
        if not _user32.GetCursorPos(ctypes.byref(pt)):
            raise RuntimeError("could not read the pointer position")
        return pt.x - _user32.GetSystemMetrics(76), pt.y - _user32.GetSystemMetrics(77)


CLICK_USAGE = "usage: click, click:left, click:right, click:middle or click:double"
_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}   # (down, up) flags


def act_click(arg):
    """Click at the pointer's CURRENT position (use mouse:X,Y first to put it somewhere)."""
    arg = (arg or "").strip() or "left"
    presses = 2 if arg == "double" else 1
    button = "left" if arg == "double" else arg
    if button not in _BUTTONS:
        return Result(False, CLICK_USAGE)
    if not IS_WIN:
        return Result(False, "clicking is only supported on Windows")
    down, up = _BUTTONS[button]
    _user32.mouse_event(0x0001, 0, 0, 0, 0)       # a zero-distance "move" first: some apps only accept a click once they've seen the pointer arrive
    time.sleep(0.03)
    for i in range(presses):
        _user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.04)                          # hold the button briefly, like a real finger (instant press+release is ignored by some apps)
        _user32.mouse_event(up, 0, 0, 0, 0)
        if i + 1 < presses:
            time.sleep(0.06)
    try:
        where = " at %d, %d" % _cursor_pos()
    except Exception:
        where = ""
    return Result(True, ("Double-clicked" if arg == "double" else f"{button.capitalize()}-clicked") + where)


# ======================================================================================
# Text on the PC: select all, copy, paste, and the clipboard behind them. Windows only (ctypes, no packages).
# ======================================================================================
CF_UNICODETEXT = 13
VK_CONTROL = 0x11


class ClipState:
    """Shared by the paste action and the clipboard-sharing thread.

    known = the text the phone already has. A paste from the phone sets it FIRST, so the clipboard change that the
    paste itself causes is not echoed back to the phone (which would overwrite what the user was editing there).
    """
    lock = threading.Lock()
    known = None
    owner = None      # window handle that owns clipboard data we set (Windows wants a real window for that)


def norm_text(text):
    """Line endings the way the phone shows them: a plain newline."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def shorten(text, n=50):
    """One line, whitespace collapsed, cut to n characters - for the log."""
    flat = " ".join(text.split())
    return flat if len(flat) <= n else flat[:n - 1] + "\u2026"


def clipboard_sequence():
    """Number that changes every time ANY program changes the clipboard. Cheap to poll."""
    return int(_user32.GetClipboardSequenceNumber()) if IS_WIN else 0


def _open_clipboard(owner=None):
    for _ in range(15):                     # another program may be holding it for a moment
        if _user32.OpenClipboard(owner):
            return True
        time.sleep(0.02)
    return False


def clipboard_read():
    """Read the clipboard text. Returns (status, text): status is "ok", "none" (no text on it: image, files, empty)
    or "busy" (another program is holding the clipboard right now - try again shortly)."""
    if not _open_clipboard():
        return "busy", None
    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return "none", None
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return "busy", None                  # text is listed but the owner has not produced it yet
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return "busy", None
        try:
            return "ok", ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def clipboard_get_text():
    """The text on the clipboard, or None if it holds no text or cannot be read right now."""
    status, text = clipboard_read()
    return text if status == "ok" else None


def clipboard_is_private():
    """True if the program that copied asked not to be monitored (password managers do this). We then share nothing."""
    fmt = _user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
    return bool(fmt and _user32.IsClipboardFormatAvailable(fmt))


def clipboard_set_text(text):
    data = (norm_text(text).replace("\n", "\r\n") + "\0").encode("utf-16-le")      # Windows wants CRLF + a terminator
    if not _open_clipboard(ClipState.owner):
        raise RuntimeError("the clipboard is busy (another program is using it)")
    try:
        _user32.EmptyClipboard()
        handle = _kernel32.GlobalAlloc(0x0002, len(data))                          # GMEM_MOVEABLE
        if not handle:
            raise RuntimeError("out of memory")
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            _kernel32.GlobalFree(handle)
            raise RuntimeError("could not lock clipboard memory")
        ctypes.memmove(ptr, data, len(data))
        _kernel32.GlobalUnlock(handle)
        if not _user32.SetClipboardData(CF_UNICODETEXT, handle):
            _kernel32.GlobalFree(handle)
            raise RuntimeError("Windows refused to set the clipboard")
        # success: the system now owns the memory, so it must not be freed here
    finally:
        _user32.CloseClipboard()


def _key_combo(modifier, key):
    """Press modifier+key (e.g. Ctrl+C) and always release the modifier, even if something goes wrong."""
    _user32.keybd_event(modifier, 0, 0, 0)
    try:
        time.sleep(0.01)
        _user32.keybd_event(key, 0, 0, 0)
        time.sleep(0.01)
        _user32.keybd_event(key, 0, 2, 0)                  # KEYEVENTF_KEYUP
        time.sleep(0.01)
    finally:
        _user32.keybd_event(modifier, 0, 2, 0)


def act_select(arg):
    """select:all -> Ctrl+A in whichever window has focus on the PC."""
    if arg != "all":
        return Result(False, "usage: select:all")
    if not IS_WIN:
        return Result(False, "select all is only supported on Windows")
    _key_combo(VK_CONTROL, ord("A"))
    return Result(True, "Select all sent (Ctrl+A) to the focused window")


def act_enter(arg):
    """enter -> press the Enter key in whichever window has focus on the PC."""
    if arg:
        return Result(False, "usage: enter")
    if not IS_WIN:
        return Result(False, "the Enter key is only supported on Windows")
    _tap_key(0x0D)                                         # VK_RETURN
    return Result(True, "Enter pressed in the focused window")


def act_copy(arg):
    """copy -> Ctrl+C in the focused window, then report whether the clipboard really changed."""
    if arg:
        return Result(False, "usage: copy")
    if not IS_WIN:
        return Result(False, "copy is only supported on Windows")
    before = clipboard_sequence()
    _key_combo(VK_CONTROL, ord("C"))
    for _ in range(20):                                    # give the program up to ~0.8 s to fill the clipboard
        time.sleep(0.04)
        if clipboard_sequence() != before:
            break
    else:
        return Result(False, "Ctrl+C sent, but the clipboard did not change (nothing selected, or the program ignored it)")
    text = clipboard_get_text()
    if text is None:
        return Result(True, "Copied (the selection is not text, so there is nothing to show on the phone)")
    return Result(True, f"Copied {len(text)} characters: {shorten(text, 40)}")


def act_paste(arg):
    """paste:<text> -> put the text on the clipboard and press Ctrl+V in the focused window.

    The text is used exactly as sent (case, spaces, newlines). It is only ever placed on the clipboard; it is never
    run, evaluated or typed into a shell by this program.
    """
    if not IS_WIN:
        return Result(False, "paste is only supported on Windows")
    if not arg:
        return Result(False, "nothing to paste")
    if len(arg) > MAX_TEXT:
        return Result(False, f"text is too long ({len(arg)} characters, max {MAX_TEXT})")
    with ClipState.lock:
        ClipState.known = norm_text(arg)                   # BEFORE touching the clipboard: see ClipState
    clipboard_set_text(arg)
    time.sleep(0.1)                                        # let the clipboard settle before the program reads it
    _key_combo(VK_CONTROL, ord("V"))
    return Result(True, f"Pasted {len(arg)} characters (Ctrl+V) into the focused window")


# ======================================================================================
# Folder browsing for the phone's "Files" screen. Only NAMES (and file sizes) are ever read: no file is opened,
# copied or sent, and nothing is run. The phone asks, the PC answers through Supabase (put_fs / fetch_fs).
# The PC user picks ONE folder with the "Choose folder & send" button (Files tab); the phone can only ever browse inside it.
#   fs:tree:push:<levels>:<hidden 0/1>:<folder>   (from the PC's own button) folder tree below <folder>, sent to the phone unasked
#   fs:tree:<id>:<levels>:<hidden 0/1>:<folder>   folders below <folder>, <levels> deep (1-3)  -> {"tree": {...}}
#   fs:list:<id>:1:<hidden 0/1>:<folder>          folders AND files of just that folder        -> {"folders": [...], "files": [...]}
# ======================================================================================
FS_USAGE = "usage: fs:tree|list:<request id>:<levels>:<show hidden 0/1>:<folder path>"
FS_MAX_FOLDERS = 2000       # most folders in one answer (the answer says so when it was cut)
FS_MAX_FILES = 3000
FS_MAX_LEVELS = 3
FS_MAX_JSON = 3_500_000     # must stay under the limit in supabase/upgrade_fs.sql


class CallState:
    from_pc = False         # True while running a command that came from this PC's own buttons (set by the action worker)


class ExtractState:
    enabled = True          # the "Let the phone extract zip files" checkbox
    dirs = []               # the saved destination folders: the ONLY places a zip is ever extracted to
    busy = False
    on_done = None          # set by the app: on_done(request id, ok, text); called from the extraction thread


class FsState:
    enabled = True          # the "Let the phone browse folders" checkbox
    root = ""               # the one folder the PC user chose to share; nothing outside it is ever listed


def _fs_inside(path, root):
    a = os.path.normcase(os.path.abspath(path))
    b = os.path.normcase(os.path.abspath(root))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def fmt_size(n):
    if n is None or n < 0:
        return ""
    if n < 1024:
        return f"{n} B"
    for unit, div in (("KB", 1024), ("MB", 1024 ** 2), ("GB", 1024 ** 3)):
        if n < div * 1024 or unit == "GB":
            return f"{n / div:.1f} {unit}"


def _fs_attrs(entry):
    try:
        return getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)    # only exists on Windows
    except OSError:
        return 0


def _fs_hidden(entry):
    if IS_WIN:
        return bool(_fs_attrs(entry) & 0x6)                 # hidden or system
    return entry.name.startswith(".")


def _fs_mtime(entry):
    try:
        return int(entry.stat().st_mtime)
    except (OSError, ValueError, OverflowError):
        return 0


def _fs_entries(path):
    with os.scandir(path) as it:
        return sorted(it, key=lambda e: e.name.lower())


def _fs_folders(path, levels, hidden, budget):
    """Sub-folders of path as nodes {"n": name, "c": [children]}. "c" is only present when the children were read;
    {"e": 1} marks a folder that could not be read. Returns None when path itself is unreadable."""
    try:
        entries = _fs_entries(path)
    except OSError:
        return None
    out = []
    for e in entries:
        try:
            if not e.is_dir() or (not hidden and _fs_hidden(e)):
                continue
        except OSError:
            continue
        if budget["left"] <= 0:
            budget["cut"] = True
            break
        budget["left"] -= 1
        node = {"n": e.name, "m": _fs_mtime(e)}
        if levels > 1 and not (_fs_attrs(e) & 0x400):      # 0x400 = junction / link: listed, but not entered (avoids loops)
            kids = _fs_folders(e.path, levels - 1, hidden, budget)
            if kids is None:
                node["e"] = 1
            else:
                node["c"] = kids
        out.append(node)
    return out


def _fs_list(path, hidden):
    """Folders [name, modified] and files [name, size, modified] of ONE folder (modified = unix seconds). Raises OSError."""
    entries = _fs_entries(path)
    folders, files, cut = [], [], False
    for e in entries:
        try:
            if not hidden and _fs_hidden(e):
                continue
            if e.is_dir():
                if len(folders) < FS_MAX_FOLDERS:
                    folders.append([e.name, _fs_mtime(e)])
                else:
                    cut = True
            elif len(files) < FS_MAX_FILES:
                try:
                    size = e.stat().st_size
                except OSError:
                    size = -1
                files.append([e.name, size, _fs_mtime(e)])
            else:
                cut = True
        except OSError:
            continue
    return folders, files, cut


def _fs_reply(req, **data):
    data["req"] = req
    text = json.dumps(data, separators=(",", ":"))
    if len(text) > FS_MAX_JSON:
        text = json.dumps({"req": req, "ok": False, "err": "the answer was too big - open a smaller folder"}, separators=(",", ":"))
    return text


def act_fs(arg):
    parts = [p.strip() for p in (arg or "").split(":", 4)]      # only the first four colons separate fields: the path keeps its own "C:"
    if len(parts) != 5:
        return Result(False, FS_USAGE)
    op, req, levels_s, hid_s, path = parts
    op = op.lower()
    if op not in ("tree", "list") or not req.isalnum() or len(req) > 32 or not levels_s.isdigit() or hid_s not in ("0", "1"):
        return Result(False, FS_USAGE)

    def fail(msg):
        return Result(False, "Folder request failed: " + msg, fs=(req, _fs_reply(req, ok=False, err=msg)))

    if not FsState.enabled and not CallState.from_pc:      # the PC user's own buttons always work; the switch is for the phone
        return fail("folder browsing is switched off on the PC (see the settings)")
    if not path or len(path) > 600:
        return fail("bad folder path")
    if len(path) == 2 and path[1] == ":":
        path += "\\"                                         # "C:" -> "C:\"
    if not os.path.isabs(path):
        return fail("use a full path such as C:\\Users\\Name")
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return fail("folder not found: " + path)
    if not FsState.root:
        return fail("no folder has been shared yet - on the PC use Files tab > Choose folder & send")
    if not _fs_inside(path, FsState.root):
        return fail("that folder is outside the folder shared from the PC")
    hidden = hid_s == "1"
    budget = {"left": FS_MAX_FOLDERS, "cut": False}

    if op == "tree":
        levels = max(1, min(FS_MAX_LEVELS, int(levels_s)))
        kids = _fs_folders(path, levels, hidden, budget)
        if kids is None:
            return fail("not readable (access denied?): " + path)
        name = os.path.basename(path.rstrip("\\/")) or path
        found = FS_MAX_FOLDERS - budget["left"]
        reply = _fs_reply(req, ok=True, op="tree", path=path, tree={"n": name, "c": kids}, cut=budget["cut"],
                          hid=1 if hidden else 0, stamp=int(time.time() * 1000))
        return Result(True, f"Folder structure of {path}: {found} folder(s), {levels} level(s)" + (" (cut: too many)" if budget["cut"] else ""),
                      fs=(req, reply))

    try:
        folders, files, cut = _fs_list(path, hidden)
    except OSError:
        return fail("not readable (access denied?): " + path)
    reply = _fs_reply(req, ok=True, op="list", path=path, folders=folders, files=files, cut=cut,
                      hid=1 if hidden else 0, stamp=int(time.time() * 1000))
    return Result(True, f"Folder contents of {path}: {len(folders)} folder(s), {len(files)} file(s)" + (" (cut: too many)" if cut else ""),
                  fs=(req, reply))



# ======================================================================================
# Extract a .zip into one of the SAVED folders. Safety rules (the phone can ask, but cannot widen them):
#  - the zip must be inside the folder shared on the Files tab, and the target must be one of the saved folders
#  - files that already exist ARE overwritten (this is how a folder gets updated); each file is written to a temporary
#    ".part" file first and then swapped in, so a failure never leaves a half-written file behind
#  - entries that would land outside the target folder are ignored
#  - extract:<request id>|<saved folder>|<zip file>      (request id "local" = the PC's own button, no answer sent to the phone)
# ======================================================================================
EXTRACT_USAGE = "usage: extract:<request id>|<saved folder>|<zip file>"


def _extract_zip(zpath, dest):
    """Returns (ok, text). Extracts straight into dest."""
    import shutil
    import zipfile
    try:
        with zipfile.ZipFile(zpath) as zf:
            infos = zf.infolist()
            total = sum(i.file_size for i in infos if not i.is_dir())
            if shutil.disk_usage(dest).free < total + 100 * 1024 * 1024:
                return False, f"not enough free disk space (the zip needs {fmt_size(total)})"
            done = replaced = failed = unsafe = 0
            first_error = ""
            for info in infos:
                name = info.filename.replace("\\", "/").lstrip("/")
                target = os.path.abspath(os.path.join(dest, name))
                if not name or not _fs_inside(target, dest):
                    unsafe += 1                                    # e.g. "../../x" or a drive letter: never written
                    continue
                if info.is_dir():
                    os.makedirs(target, exist_ok=True)
                    continue
                existed = os.path.exists(target)
                tmp = target + ".part"
                try:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with zf.open(info) as src, open(tmp, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    os.replace(tmp, target)                        # overwrites an existing file
                except RuntimeError:
                    raise                                          # password-protected: handled below
                except OSError as e:                               # e.g. the file is open in another program, or a folder has that name
                    failed += 1
                    first_error = first_error or f"{name}: {e.strerror or e}"
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    continue
                done += 1
                if existed:
                    replaced += 1
    except zipfile.BadZipFile:
        return False, "this is not a valid zip file"
    except RuntimeError as e:
        return False, "password-protected zips are not supported" if "password" in str(e).lower() else f"zip error: {e}"
    note = (f", {replaced} of them replaced an existing file" if replaced else "") + (f", {unsafe} unsafe path(s) ignored" if unsafe else "")
    if failed:
        return False, f"Extracted {done} file(s) into {dest}{note}, but {failed} could not be written (first problem: {first_error})"
    return True, f"Extracted {done} file(s) ({fmt_size(total)}) into {dest}{note}"


def act_extract(arg):
    parts = [p.strip() for p in (arg or "").split("|", 2)]
    if len(parts) != 3 or not parts[0].isalnum() or len(parts[0]) > 32:
        return Result(False, EXTRACT_USAGE)
    req, dest, zpath = parts
    quiet = CallState.from_pc and req == "local"               # the PC's own button: nobody to answer

    def fail(msg):
        return Result(False, "Extract failed: " + msg, fs=None if quiet else (req, _fs_reply(req, ok=False, op="extract", err=msg)))

    if not ExtractState.enabled and not CallState.from_pc:
        return fail("extracting from the phone is switched off on the PC (see the settings)")
    if not FsState.root:
        return fail("no folder has been shared yet (PC: Files tab > Choose folder & send)")
    zpath = os.path.abspath(zpath)
    if not zpath.lower().endswith(".zip") or not os.path.isfile(zpath):
        return fail("not a .zip file: " + zpath)
    if not _fs_inside(zpath, FsState.root):
        return fail("that zip is outside the folder shared from the PC")
    want = os.path.normcase(os.path.abspath(dest))
    if not any(os.path.normcase(os.path.abspath(d)) == want for d in ExtractState.dirs):
        return fail("that folder is not in the PC's saved folders")
    dest = os.path.abspath(dest)
    if not os.path.isdir(dest):
        return fail("the saved folder no longer exists: " + dest)
    if ExtractState.busy:
        return fail("another extraction is still running")
    ExtractState.busy = True

    def work():
        try:
            ok, text = _extract_zip(zpath, dest)
        except Exception as e:
            ok, text = False, f"error: {e}"
        ExtractState.busy = False
        cb = ExtractState.on_done
        if cb:
            cb(None if quiet else req, ok, text)

    threading.Thread(target=work, daemon=True).start()
    return Result(True, f"Extracting {os.path.basename(zpath)} into {dest} (running in the background)...")


# ======================================================================================
# Idle overlay, keep-awake, PC status and zip downloads (v0.13)
# ======================================================================================
OVERLAY_MIN_S, OVERLAY_MAX_S, OVERLAY_DEFAULT_S = 5, 3600, 15
HEARTBEAT_S = 5                       # the PC reports its status this often; the phone calls it "online" while the last report is < 20 s old
OVERLAY_SETTLE_S = 0.3                # after the overlay is cleared for a phone command, wait this long so the real screen is on show (screenshots!)
# Phone commands that mean "I am about to look at / use the screen": they clear the overlay first.
SCREEN_COMMANDS = {"screenshot", "mouse", "click", "select", "copy", "paste", "enter"}
OVERLAY_USAGE = f"usage: overlay:on, overlay:off, overlay:show, overlay:hide or overlay:delay:<{OVERLAY_MIN_S}-{OVERLAY_MAX_S} seconds>"
AWAKE_USAGE = "usage: awake:on, awake:off, awake:screen:on or awake:screen:off"
ZIP_USAGE = "usage: zip:download:<id> or zip:download:all"


def idle_ms():
    """Milliseconds since the last keyboard/mouse input in this Windows session (real or injected). None if unknown."""
    if not IS_WIN:
        return None
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if not _user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return (int(_kernel32.GetTickCount()) - int(info.dwTime)) & 0xFFFFFFFF      # both are 32-bit tick counts that wrap around


def power_status():
    """{'has_battery': bool|None, 'ac': bool|None, 'charging': bool, 'percent': int|None}, or None if Windows won't say."""
    if not IS_WIN:
        return None
    st = _SYSTEM_POWER_STATUS()
    if not _kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return None
    flag = int(st.BatteryFlag)
    pct = int(st.BatteryLifePercent)
    return {"has_battery": None if flag == 255 else not bool(flag & 128),
            "ac": {0: False, 1: True}.get(int(st.ACLineStatus)),
            "charging": flag != 255 and bool(flag & 8),
            "percent": pct if 0 <= pct <= 100 else None}


class KeepAwake:
    """Stops Windows from going to sleep by itself (the idle timer), using SetThreadExecutionState.

    This is the cleanest way: no extra process, no fake key presses, nothing to clean up. Windows ties the request to the
    thread that made it, so a small thread holds it and waits; when the thread ends (switch off, or the app is closed or
    crashes) the request vanishes by itself and the PC sleeps normally again.
    It does NOT stop a sleep that the user asks for (Start menu > Sleep, the power button, closing a laptop lid).
    """
    _stop = None

    @classmethod
    def apply(cls, on, keep_screen=False):
        cls.stop()
        if not (on and IS_WIN):
            return
        evt = threading.Event()
        cls._stop = evt
        flags = 0x80000000 | 0x00000001 | (0x00000002 if keep_screen else 0)     # ES_CONTINUOUS | ES_SYSTEM_REQUIRED [| ES_DISPLAY_REQUIRED]

        def hold():
            _kernel32.SetThreadExecutionState(flags)
            evt.wait()
            _kernel32.SetThreadExecutionState(0x80000000)                      # ES_CONTINUOUS alone = "I no longer need it"

        threading.Thread(target=hold, daemon=True).start()

    @classmethod
    def stop(cls):
        if cls._stop is not None:
            cls._stop.set()
            cls._stop = None


class ControlState:
    post = None             # set by the app: post(name, value) hands a settings change to the window thread (Tk is not thread-safe)


def act_overlay(arg):
    """overlay:on|off|show|hide|delay:<seconds>. The check happens here; the change itself is made by the window thread."""
    if not IS_WIN:
        return Result(False, "the idle overlay is only supported on Windows")
    arg = (arg or "").strip()
    texts = {"on": "Overlay switched ON", "off": "Overlay switched OFF", "show": "Overlay shown now (clears on the next key or mouse move)",
             "hide": "Overlay cleared (it comes back after the idle time)"}
    if arg in texts:
        ControlState.post("overlay", arg)
        return Result(True, texts[arg])
    if arg.startswith("delay:"):
        n = arg[6:]
        if n.isdigit() and OVERLAY_MIN_S <= int(n) <= OVERLAY_MAX_S:
            ControlState.post("overlay", "delay:" + n)
            return Result(True, f"Overlay idle time set to {int(n)} seconds")
    return Result(False, OVERLAY_USAGE)


def act_awake(arg):
    """awake:on|off|screen:on|screen:off"""
    if not IS_WIN:
        return Result(False, "keep-awake is only supported on Windows")
    arg = (arg or "").strip()
    texts = {"on": "Keep-awake ON: the PC will not go to sleep by itself", "off": "Keep-awake OFF: the PC may sleep again",
             "screen:on": "The screen is kept on too", "screen:off": "The screen may turn off again"}
    if arg in texts:
        ControlState.post("awake", arg)
        return Result(True, texts[arg])
    return Result(False, AWAKE_USAGE)


# ---- zip files uploaded from the phone ----
class ZipState:
    enabled = True          # the "Let the phone download uploaded zip files" checkbox
    start = None            # set by the app: start(target) -> (ok, text); target is "all" or an upload id


def act_zip(arg):
    """zip:download:<id> / zip:download:all -> download uploaded zip file(s) into the PC's zip folder. Never opens or extracts them."""
    parts = [p.strip() for p in (arg or "").split(":")]
    if len(parts) != 2 or parts[0] != "download" or not (parts[1] == "all" or (parts[1].isdigit() and len(parts[1]) < 15)):
        return Result(False, ZIP_USAGE)
    if not ZipState.enabled and not CallState.from_pc:
        return Result(False, "downloading uploaded zips from the phone is switched off on the PC (see the settings)")
    if ZipState.start is None:
        return Result(False, "zip downloads are not ready yet")
    ok, text = ZipState.start(parts[1])
    return Result(ok, text)


_WIN_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def safe_zip_name(name):
    """A file name that is safe to create on Windows: no folders, no odd characters, no reserved names, always ends in .zip."""
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    stem = base[:-4] if base.lower().endswith(".zip") else base
    stem = stem.rstrip(" .")[:100].rstrip(" .") or "upload"
    if stem.lower() in _WIN_RESERVED:
        stem = "_" + stem
    return stem + ".zip"


def unique_path(folder, filename):
    """folder\\filename, or folder\\filename (2) ... if that already exists: a download never overwrites anything."""
    stem, ext = os.path.splitext(filename)
    path, n = os.path.join(folder, filename), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(folder, f"{stem} ({n}){ext}")
    return path


def local_stamp(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%d %b %H:%M")
    except (ValueError, AttributeError):
        return str(iso)


def act_display(arg):
    """Report screen size(s) and monitor count."""
    if arg != "info":
        return Result(False, "usage: display:info")
    if not IS_WIN:
        return Result(False, "display info is only supported on Windows")
    with _real_pixels():
        gm = _user32.GetSystemMetrics
        text = (f"Primary {gm(0)}x{gm(1)}, {gm(80)} monitor(s), "
                f"desktop {gm(78)}x{gm(79)}")
    return Result(True, text)


# name -> handler. Adding a feature = add one function above and one line here; the phone and the GUI both get it.
ACTIONS = {"screenshot": act_screenshot, "volume": act_volume, "mouse": act_mouse, "click": act_click, "display": act_display,
           "select": act_select, "copy": act_copy, "paste": act_paste, "enter": act_enter, "fs": act_fs, "extract": act_extract,
           "overlay": act_overlay, "awake": act_awake, "zip": act_zip}


def parse_command(text):
    """Return (name, arg) if the WHOLE message is exactly a known command, else None."""
    head, sep, rest = (text or "").partition(":")
    name = head.strip().lower()
    if name not in ACTIONS:
        return None
    if name in ("paste", "fs", "extract"):
        return (name, rest) if sep else None               # pasted text and folder paths are kept EXACTLY as sent (case, spaces, newlines)
    return name, rest.strip().lower()


def execute(text):
    """Run a command string. Returns a Result, or None when the text is not a command (just a chat message)."""
    cmd = parse_command(text)
    if cmd is None:
        return None
    name, arg = cmd
    try:
        return ACTIONS[name](arg)
    except Exception as e:   # never let an action crash the app
        return Result(False, f"{name} failed: {e}")


def log_label(text):
    """What to show in the log for a message: pasted text is shortened (it can be thousands of characters)."""
    cmd = parse_command(text)
    if cmd and cmd[0] == "paste":
        return f"paste: {shorten(cmd[1], 60)}  ({len(cmd[1])} characters)"
    return text


# ======================================================================================
# GUI
# ======================================================================================
class Tooltip:
    """Tiny hover label so icon-only buttons stay self-explanatory."""

    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def show(self, _e=None):
        if self.tip:
            return
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")
        tk.Label(self.tip, text=self.text, bg="#ffffe1", relief="solid", borderwidth=1,
                 font=("Segoe UI", 9), padx=4, pady=1).pack()

    def hide(self, _e=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"PC Remote MVP v{APP_VERSION} (build {BUILD})")
        self.geometry("860x860")
        self.minsize(720, 560)
        self.cfg = load_cfg()
        self.share_clip = bool(self.cfg.get("share_clip", True))   # send copied text to the phone
        FsState.enabled = bool(self.cfg.get("allow_fs", True))     # folder browsing from the phone
        FsState.root = str(self.cfg.get("fs_root", "") or "")      # the folder chosen on this PC
        ExtractState.enabled = bool(self.cfg.get("allow_extract", True))
        ExtractState.dirs = [d for d in self.cfg.get("extract_dirs", []) if isinstance(d, str)]   # saved destination folders
        ExtractState.on_done = self.extract_finished
        # idle overlay / keep-awake / status report / zip uploads (v0.13)
        self.overlay_on = bool(self.cfg.get("overlay_on", False))
        try:
            self.overlay_delay = max(OVERLAY_MIN_S, min(OVERLAY_MAX_S, int(self.cfg.get("overlay_delay", OVERLAY_DEFAULT_S))))
        except (TypeError, ValueError):
            self.overlay_delay = OVERLAY_DEFAULT_S
        self.overlay_image = str(self.cfg.get("overlay_image", "") or "")
        self.awake_on = bool(self.cfg.get("awake_on", False))
        self.awake_screen = bool(self.cfg.get("awake_screen", False))
        self.overlay_win = self.overlay_canvas = self.overlay_img = self.ov_clock_item = self.ov_date_item = None
        self.overlay_job = None
        self.overlay_shown_at = self.overlay_hidden_at = 0.0
        self.last_remote = time.time()          # last phone command that needed the screen (restarts the idle count)
        self.hb_next, self.hb_force, self.hb_busy, self.hb_err_shown, self.hk_err_shown = 0.0, True, False, False, False
        self.power = None
        self.banner_job = None
        ControlState.post = lambda name, val: self.events.put(("ctl", None, (name, val)))
        ZipState.enabled = bool(self.cfg.get("allow_zip", True))
        ZipState.start = self.zip_request
        self.zip_dir = str(self.cfg.get("zip_dir") or os.path.join(os.path.expanduser("~"), "Downloads", "PC Remote uploads"))
        self.zip_rows, self.zip_seen, self.zip_progress, self.zip_active = [], None, {}, set()
        self.zip_q = queue.Queue()
        self.zip_busy, self.zip_err_shown, self.tick_n = False, False, 0
        self.fs_path_of, self.fs_iid_of, self.fs_files = {}, {}, {}   # Files tab bookkeeping: iid->path, path->iid, path->file list
        self.force_share = False                                    # set by the "Send clipboard now" button
        self.events = queue.Queue()
        self.last_id = 0        # highest message id displayed (de-duplication)
        self.acked_id = 0       # highest id acknowledged to the server
        self.busy = False
        self.online = False     # last poll succeeded -> the server (and so the phone) is reachable
        self.history_done = False   # False until the first backlog has been loaded; backlog is never executed
        self.action_lock = threading.Lock()   # actions run one at a time (volume taps must not interleave)
        self.action_q = queue.Queue()         # ...and strictly in the order they were requested (move, THEN click)
        self.click_block_until = 0.0          # see delayed_click
        self.click_pending = False
        threading.Thread(target=self._action_loop, daemon=True).start()
        threading.Thread(target=self._clipboard_loop, daemon=True).start()
        threading.Thread(target=self._zip_loop, daemon=True).start()

        self.apply_theme()
        self.logo = None
        try:                                                        # the app icon: window + taskbar, and a small logo in the header
            from app_icon import ICON_PNG_B64
            icon = tk.PhotoImage(data="".join(ICON_PNG_B64))
            self.iconphoto(True, icon)
            self.logo = icon.subsample(2, 2)
        except Exception:
            pass

        # ---- header: name + version on the left, connection status and settings on the right ----
        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=(12, 6))
        if self.logo is not None:
            ttk.Label(header, image=self.logo).pack(side="left", padx=(0, 10))
        titles = ttk.Frame(header)
        titles.pack(side="left")
        ttk.Label(titles, text="PC Remote", style="Title.TLabel").pack(anchor="w")
        ttk.Label(titles, text=f"v{APP_VERSION}  \u00B7  build {BUILD}", style="Muted.TLabel").pack(anchor="w")
        self.settings_btn = ttk.Button(header, text="\u2699  Settings", command=self.toggle_settings)
        self.settings_btn.pack(side="right")
        Tooltip(self.settings_btn, "Connection and permissions")
        self.status = ttk.Label(header, text="Not configured", foreground=PAL["err"], style="Status.TLabel")
        self.status.pack(side="right", padx=10)
        self.countdown = ttk.Label(header, text="", style="Alert.TLabel")      # "Click in 3..." banner: only shown while a delayed action counts down
        # small indicators: is the PC online (reaching the server / phone), is it charging. Banner on the right: new zip / download finished.
        info = ttk.Frame(self)
        info.pack(fill="x", padx=16, pady=(0, 6))
        self.online_lbl = ttk.Label(info, text="\u25CF Offline", style="Ind.TLabel", foreground=PAL["err"])
        self.online_lbl.pack(side="left", padx=(0, 14))
        Tooltip(self.online_lbl, "Online = this PC can reach the server, so the phone can control it")
        self.power_lbl = ttk.Label(info, text="Power: ...", style="Ind.TLabel", foreground=PAL["muted"])
        self.power_lbl.pack(side="left")
        Tooltip(self.power_lbl, "Charging / plugged in / on battery (this is also what the phone shows)")
        self.banner = ttk.Label(info, text="", style="BannerOk.TLabel")

        # ---- card 1: screen and sound ----
        c1 = self.card("Screen and sound")
        self.tool_button(c1, "\U0001F4F7  Screenshot", "Take a screenshot now", lambda: self.run_action("screenshot", "PC"), accent=True)
        self.tool_button(c1, "\U0001F5A5  Display info", "Show screen size and scaling", lambda: self.run_action("display:info", "PC"))
        self.tool_button(c1, "\U0001F4C1  Screenshots", "Open the screenshots folder", self.open_shots_folder)
        ttk.Separator(c1, orient="vertical").pack(side="left", fill="y", padx=10, pady=2)
        self.tool_button(c1, "\U0001F507  Mute", "Mute / unmute", lambda: self.run_action("volume:mute", "PC"))
        self.vol_var = tk.IntVar(value=self.cfg.get("volume", 50))
        scale = ttk.Scale(c1, from_=0, to=100, length=150, variable=self.vol_var, command=self.on_volume_drag, style="Card.Horizontal.TScale")
        scale.pack(side="left", padx=(8, 0))
        self.vol_label = ttk.Label(c1, width=5, anchor="w", text=f"{self.vol_var.get()}%", style="Card.TLabel")
        self.vol_label.pack(side="left", padx=(6, 0))
        scale.bind("<ButtonRelease-1>", self.on_volume_release)
        Tooltip(scale, "Volume (release to apply)")

        # ---- card 2: mouse. X/Y are a percent of the screen, or pixels ----
        c2 = self.card("Mouse")
        self.mx_var, self.my_var, self.munit = tk.StringVar(value="50"), tk.StringVar(value="50"), tk.StringVar(value="%")
        for lbl, var in (("X", self.mx_var), ("Y", self.my_var)):
            ttk.Label(c2, text=lbl, style="Card.TLabel").pack(side="left", padx=(0, 4))
            entry = ttk.Entry(c2, textvariable=var, width=6)
            entry.pack(side="left", padx=(0, 10))
            entry.bind("<Return>", lambda _e: self.go_mouse())
        unit_btn = ttk.Button(c2, width=3, textvariable=self.munit, command=self.toggle_unit)
        unit_btn.pack(side="left", padx=(0, 6))
        Tooltip(unit_btn, "Click to switch between % of screen and pixels")
        self.tool_button(c2, "Move  \u25B6", "Move the mouse pointer to X, Y", self.go_mouse, accent=True)
        ttk.Separator(c2, orient="vertical").pack(side="left", fill="y", padx=10, pady=2)
        self.tool_button(c2, "Click", "Left-click at the pointer's position, after a 3 second delay", lambda: self.delayed_click("left"))
        self.tool_button(c2, "Right-click", "Right-click at the pointer's position, after a 3 second delay", lambda: self.delayed_click("right"))
        self.tool_button(c2, "Double-click", "Double-click at the pointer's position, after a 3 second delay", lambda: self.delayed_click("double"))

        # ---- card 3: keyboard shortcuts + sharing copied text with the phone ----
        c3 = self.card("Keyboard and clipboard")
        self.tool_button(c3, "\u23CE  Enter", "Press Enter in the window you click into, after a 3 second delay",
                         lambda: self.delayed_action("enter", "Enter", "click into the window first"))
        self.tool_button(c3, "Select all", "Ctrl+A in the window you click into, after a 3 second delay",
                         lambda: self.delayed_action("select:all", "Select all (Ctrl+A)", "click into the window first"))
        self.tool_button(c3, "Copy", "Ctrl+C in the window you click into, after a 3 second delay",
                         lambda: self.delayed_action("copy", "Copy (Ctrl+C)", "click into the window first"))
        ttk.Separator(c3, orient="vertical").pack(side="left", fill="y", padx=10, pady=2)
        self.share_var = tk.BooleanVar(value=self.share_clip)
        share_cb = ttk.Checkbutton(c3, text="Share copied text with phone", variable=self.share_var, command=self.on_share_toggle,
                                   style="Card.TCheckbutton")
        share_cb.pack(side="left", padx=(0, 8))
        Tooltip(share_cb, "Text you copy on this PC is sent to the phone (not text from password managers)")
        self.tool_button(c3, "Send clipboard now", "Send the text that is on this PC's clipboard to the phone right now (also a quick test)",
                         self.share_clipboard_now)

        # ---- card 4: idle overlay wallpaper + keep the PC awake ----
        c4 = self.card("Idle overlay and sleep")
        r1 = ttk.Frame(c4, style="Card.TFrame")
        r1.pack(fill="x", pady=(0, 6))
        self.ov_var = tk.BooleanVar(value=self.overlay_on)
        ttk.Checkbutton(r1, text="Cover the whole screen with a wallpaper after", variable=self.ov_var, command=self.on_overlay_toggle,
                        style="Card.TCheckbutton").pack(side="left")
        self.ov_delay_var = tk.StringVar(value=str(self.overlay_delay))
        spin = ttk.Spinbox(r1, from_=OVERLAY_MIN_S, to=OVERLAY_MAX_S, increment=5, width=5, textvariable=self.ov_delay_var, command=self.on_delay_change)
        spin.pack(side="left", padx=6)
        spin.bind("<Return>", self.on_delay_change)
        spin.bind("<FocusOut>", self.on_delay_change)
        ttk.Label(r1, text="seconds without activity", style="Card.TLabel").pack(side="left", padx=(0, 10))
        self.tool_button(r1, "Preview", "Show the overlay in 2 seconds (keep the mouse still; it clears on the next move)", self.preview_overlay)
        Tooltip(spin, "Seconds of no keyboard/mouse use (and no phone command) before the overlay comes back")
        r2 = ttk.Frame(c4, style="Card.TFrame")
        r2.pack(fill="x", pady=(0, 6))
        ttk.Label(r2, text="Wallpaper:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.ov_img_label = ttk.Label(r2, text=os.path.basename(self.overlay_image) if self.overlay_image else "built-in (dark, with a clock)",
                                      style="CardMuted.TLabel")
        self.ov_img_label.pack(side="left", padx=(0, 10))
        self.tool_button(r2, "Choose image...", "Pick a PNG or GIF picture", self.choose_wallpaper)
        self.tool_button(r2, "Use built-in", "Go back to the built-in wallpaper", self.default_wallpaper)
        r3 = ttk.Frame(c4, style="Card.TFrame")
        r3.pack(fill="x")
        self.aw_var = tk.BooleanVar(value=self.awake_on)
        aw_cb = ttk.Checkbutton(r3, text="Prevent the PC from going to sleep", variable=self.aw_var, command=self.on_awake_toggle, style="Card.TCheckbutton")
        aw_cb.pack(side="left", padx=(0, 16))
        Tooltip(aw_cb, "Stops Windows' automatic sleep timer. Nothing runs in the background; closing this app ends it.")
        self.aws_var = tk.BooleanVar(value=self.awake_screen)
        aws_cb = ttk.Checkbutton(r3, text="Keep the screen on too", variable=self.aws_var, command=self.on_awake_toggle, style="Card.TCheckbutton")
        aws_cb.pack(side="left")
        Tooltip(aws_cb, "Also stops the screen from turning off (otherwise it may turn off, and a locked screen cannot be captured)")

        # ---- settings (hidden once configured, to save space) ----
        self.settings = ttk.LabelFrame(self, text="Settings", style="Card.TLabelframe", padding=(12, 8))
        self.settings.columnconfigure(1, weight=1)
        ttk.Label(self.settings, text="Connection", style="CardHead.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        ttk.Label(self.settings, text="Supabase URL", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=2)
        self.url_var = tk.StringVar(value=self.cfg.get("url", ""))
        ttk.Entry(self.settings, textvariable=self.url_var).grid(row=1, column=1, sticky="ew", pady=2)
        ttk.Label(self.settings, text="Anon / publishable key", style="Card.TLabel").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=2)
        self.key_var = tk.StringVar(value=self.cfg.get("key", ""))
        ttk.Entry(self.settings, textvariable=self.key_var, show="\u2022").grid(row=2, column=1, sticky="ew", pady=2)
        row = ttk.Frame(self.settings, style="Card.TFrame")
        row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 2))
        ttk.Button(row, text="Save and create pairing string", style="Accent.TButton", command=self.save).pack(side="left")
        ttk.Button(row, text="Copy pairing string", command=self.copy_pairing).pack(side="left", padx=6)
        ttk.Button(row, text="New code (unpairs phone)", command=self.regenerate).pack(side="left")
        self.pair_label = ttk.Label(self.settings, text="", style="CardMuted.TLabel", justify="left")
        self.pair_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(2, 6))
        ttk.Separator(self.settings, orient="horizontal").grid(row=5, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Label(self.settings, text="What the phone may do", style="CardHead.TLabel").grid(row=6, column=0, columnspan=2, sticky="w", pady=(2, 4))
        self.run_var = tk.BooleanVar(value=self.cfg.get("run_commands", True))
        ttk.Checkbutton(self.settings, variable=self.run_var, command=self.save_run_setting, style="Card.TCheckbutton",
                        text="Run commands (screenshot, volume, mouse, click, enter, select all, copy, paste, overlay, keep-awake, display info)").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=1)
        self.fs_var = tk.BooleanVar(value=FsState.enabled)
        ttk.Checkbutton(self.settings, variable=self.fs_var, command=self.save_fs_setting, style="Card.TCheckbutton",
                        text="Browse the shared folder (folder and file NAMES only, never file contents)").grid(
            row=8, column=0, columnspan=2, sticky="w", pady=1)
        self.extract_var = tk.BooleanVar(value=ExtractState.enabled)
        ttk.Checkbutton(self.settings, variable=self.extract_var, command=self.save_extract_setting, style="Card.TCheckbutton",
                        text="Extract zip files (only into the saved folders; existing files are overwritten)").grid(
            row=9, column=0, columnspan=2, sticky="w", pady=1)
        self.zip_var = tk.BooleanVar(value=ZipState.enabled)
        ttk.Checkbutton(self.settings, variable=self.zip_var, command=self.save_zip_setting, style="Card.TCheckbutton",
                        text="Download zip files uploaded from the phone (saved in the zip folder only; never opened or extracted)").grid(
            row=10, column=0, columnspan=2, sticky="w", pady=1)

        # ---- tabs: Log | Files ----
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=16, pady=(2, 14))
        frame = ttk.Frame(self.notebook, style="Card.TFrame")
        self.notebook.add(frame, text="  Activity log  ")
        self.build_files_tab()
        self.build_zips_tab()
        logbar = ttk.Frame(frame, style="Card.TFrame")
        logbar.pack(side="top", fill="x", padx=8, pady=(6, 0))
        ttk.Label(logbar, text="What the phone asked for, and what happened", style="CardMuted.TLabel").pack(side="left")
        clear_b = ttk.Button(logbar, text="Clear", command=self.clear_log)
        clear_b.pack(side="right")
        self.text = tk.Text(frame, state="disabled", wrap="word", font=("Consolas", 10), relief="flat", borderwidth=0,
                            background=PAL["card"], foreground=PAL["text"], padx=12, pady=8, spacing1=1, spacing3=1,
                            highlightthickness=0, insertbackground=PAL["text"])
        sb = ttk.Scrollbar(frame, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.tag_configure("head", foreground=PAL["muted"])
        self.text.tag_configure("ok", foreground=PAL["ok"])
        self.text.tag_configure("warn", foreground=PAL["warn"])
        self.text.tag_configure("err", foreground=PAL["err"])
        self.text.tag_configure("dim", foreground=PAL["muted"])

        self.log(f"PC Remote MVP v{APP_VERSION} (build {BUILD})\nFeatures: {FEATURES}\n", "dim")
        self.log(f"Copied-text sharing with the phone: {'ON' if self.share_clip else 'OFF'} (checkbox under the toolbar)\n\n", "dim")
        self.refresh_pairing_label()
        if not self.pairing_string():
            self.toggle_settings()          # first run: show the setup form
        if IS_WIN:
            ClipState.owner = self.winfo_id()      # a real window must own clipboard data that we set
        self.after(200, self.drain)
        self.after(4000, self.push_dests)
        self.after(POLL_MS, self.tick)
        self.update_online_label()
        KeepAwake.apply(self.awake_on, self.awake_screen)         # restore "prevent sleep" from the last run
        if self.awake_on:
            self.log(f"Keep awake: ON (restored from the last run{', screen kept on too' if self.awake_screen else ''})\n", "dim")
        if self.overlay_on:
            self.log(f"Idle overlay: ON (after {self.overlay_delay} s without activity)\n", "dim")
        self.after(1000, self.housekeeping)

    # ---- small GUI helpers ----
    def apply_theme(self):
        """One flat, light look for the whole window (the 'clam' theme lets every colour be set)."""
        P = PAL
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        self.configure(background=P["bg"])
        style.configure(".", background=P["bg"], foreground=P["text"], font=(UI_FONT, 10), bordercolor=P["line"],
                        focuscolor=P["bg"], troughcolor=P["line"])
        style.configure("TFrame", background=P["bg"])
        style.configure("Card.TFrame", background=P["card"])
        style.configure("TLabel", background=P["bg"], foreground=P["text"])
        style.configure("Card.TLabel", background=P["card"])
        style.configure("CardHead.TLabel", background=P["card"], font=(UI_FONT, 10, "bold"))
        style.configure("CardMuted.TLabel", background=P["card"], foreground=P["muted"])
        style.configure("Muted.TLabel", foreground=P["muted"], font=(UI_FONT, 9))
        style.configure("Title.TLabel", font=(UI_FONT, 17, "bold"))
        style.configure("Status.TLabel", background=P["card"], padding=(12, 5), relief="solid", borderwidth=1, bordercolor=P["line"])
        style.configure("Ind.TLabel", font=(UI_FONT, 9, "bold"))
        style.configure("BannerOk.TLabel", background="#DCFCE7", foreground="#166534", padding=(10, 4), font=(UI_FONT, 10, "bold"))
        style.configure("BannerWarn.TLabel", background="#FEF3C7", foreground="#92400E", padding=(10, 4), font=(UI_FONT, 10, "bold"))
        style.configure("BannerErr.TLabel", background="#FEE2E2", foreground="#991B1B", padding=(10, 4), font=(UI_FONT, 10, "bold"))
        style.configure("Alert.TLabel", background="#FEF3C7", foreground="#92400E", padding=(10, 5), font=(UI_FONT, 10, "bold"))
        style.configure("TButton", background=P["card"], foreground=P["text"], padding=(12, 6), relief="flat", borderwidth=1, bordercolor=P["line"])
        style.map("TButton", background=[("pressed", "#E5E7EB"), ("active", "#F3F4F6")], bordercolor=[("active", "#D1D5DB")])
        style.configure("Accent.TButton", background=P["accent"], foreground="#FFFFFF", bordercolor=P["accent"])
        style.map("Accent.TButton", background=[("pressed", P["accent_dark"]), ("active", P["accent_dark"])],
                  bordercolor=[("active", P["accent_dark"])], foreground=[("disabled", "#BFDBFE")])
        style.configure("TCheckbutton", background=P["bg"])
        style.configure("Card.TCheckbutton", background=P["card"])
        style.map("Card.TCheckbutton", background=[("active", P["card"])])
        style.configure("TEntry", padding=5, fieldbackground="#FFFFFF", bordercolor=P["line"])
        style.configure("Card.Horizontal.TScale", background=P["card"], troughcolor=P["line"])
        style.configure("TSeparator", background=P["line"])
        style.configure("TLabelframe", background=P["bg"], bordercolor=P["line"], relief="solid")
        style.configure("Card.TLabelframe", background=P["card"], bordercolor=P["line"], relief="solid")
        style.configure("Card.TLabelframe.Label", background=P["card"], foreground=P["muted"], font=(UI_FONT, 9, "bold"))
        style.configure("TNotebook", background=P["bg"], borderwidth=0)
        style.configure("TNotebook.Tab", background=P["bg"], foreground=P["muted"], padding=(16, 8), borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected", P["card"])], foreground=[("selected", P["accent"])])
        style.configure("Treeview", background="#FFFFFF", fieldbackground="#FFFFFF", rowheight=26, borderwidth=0)
        style.map("Treeview", background=[("selected", P["accent_soft"])], foreground=[("selected", P["text"])])
        style.configure("TScrollbar", background="#D1D5DB", troughcolor=P["card"], bordercolor=P["card"], arrowcolor=P["muted"])

    def card(self, title):
        """A white rounded-looking panel with a small heading; returns the frame the buttons go into."""
        lf = ttk.LabelFrame(self, text=title, style="Card.TLabelframe", padding=(12, 8))
        lf.pack(fill="x", padx=16, pady=(0, 8))
        inner = ttk.Frame(lf, style="Card.TFrame")
        inner.pack(fill="x")
        return inner

    def tool_button(self, parent, text, tip, command, accent=False):
        b = ttk.Button(parent, text=text, command=command, style="Accent.TButton" if accent else "TButton")
        b.pack(side="left", padx=(0, 6))
        Tooltip(b, tip)
        return b

    def set_countdown(self, text):
        if text:
            self.countdown.config(text=text)
            if not self.countdown.winfo_manager():
                self.countdown.pack(side="right", padx=6)
        else:
            self.countdown.pack_forget()

    def clear_log(self):
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.config(state="disabled")

    def icon_button(self, parent, glyph, tip, command):
        b = ttk.Button(parent, text=glyph, width=3, command=command)
        b.pack(side="left", padx=1)
        Tooltip(b, tip)
        return b

    def toggle_unit(self):
        self.munit.set("px" if self.munit.get() == "%" else "%")

    def go_mouse(self):
        x, y = self.mx_var.get().strip(), self.my_var.get().strip()
        u = "%" if self.munit.get() == "%" else ""
        self.run_action(f"mouse:{x}{u},{y}{u}", "PC")      # same path as a phone message

    CLICK_DELAY_S = 3

    def delayed_click(self, kind):
        """PC buttons only: wait 3 seconds, THEN click at wherever the pointer is.

        The delay gives you time to move the pointer off the button onto the target. (Phone-sent clicks are not
        delayed.) If the pointer is still over the button, the click would press it again and loop forever, so
        presses are ignored while a countdown runs and for 2 seconds after the click fires.
        """
        names = {"left": "Click", "right": "Right-click", "double": "Double-click"}
        self.delayed_action("click" if kind == "left" else f"click:{kind}", names[kind], "move the pointer to the target")

    def delayed_action(self, command, name, hint):
        """Run any command after the 3 second countdown (so keyboard shortcuts reach the window you clicked into)."""
        if self.click_pending or time.time() < self.click_block_until:
            return
        self.click_pending = True
        self._countdown(self.CLICK_DELAY_S, command, name, hint)

    def _countdown(self, n, command, name, hint):
        if n > 0:
            self.set_countdown(f"{name} in {n}...  {hint}")
            self.after(1000, self._countdown, n - 1, command, name, hint)
            return
        self.set_countdown("")
        self.click_pending = False
        self.click_block_until = time.time() + 2.0
        self.run_action(command, "PC")

    def toggle_settings(self):
        if self.settings.winfo_manager():
            self.settings.pack_forget()
        else:
            self.settings.pack(fill="x", padx=16, pady=(0, 8), before=self.notebook)

    def log(self, msg, tag=None):
        self.text.config(state="normal")
        self.text.insert("end", msg, tag) if tag else self.text.insert("end", msg)
        self.text.see("end")
        self.text.config(state="disabled")

    def open_shots_folder(self):
        os.makedirs(SHOT_DIR, exist_ok=True)
        try:
            os.startfile(SHOT_DIR)           # Windows only
        except (AttributeError, OSError) as e:
            self.log(f"[{datetime.now():%H:%M:%S}] Could not open folder: {e}\n", "err")

    # ---- volume slider ----
    def on_volume_drag(self, _v):
        self.vol_label.config(text=f"{self.vol_var.get()}%")

    def on_volume_release(self, _e):
        level = max(0, min(100, int(round(self.vol_var.get()))))
        self.cfg["volume"] = level
        self.run_action(f"volume:{level}", "PC")

    # ---- configuration ----
    def pairing_string(self):
        c = self.cfg
        return f"{c['url']}|{c['key']}|{c['room']}" if c.get("url") and c.get("key") and c.get("room") else ""

    def refresh_pairing_label(self):
        if self.pairing_string():
            self.pair_label.config(text=f"Pairing code: {self.cfg['room']}\nClick 'Copy pairing string' and paste it into the phone app.")
        else:
            self.pair_label.config(text="Enter URL and key, then click 'Save and create pairing string'.")

    def save(self):
        url, key = self.url_var.get().strip().rstrip("/"), self.key_var.get().strip()
        if not url.startswith("https://") or not key:
            messagebox.showerror("PC Remote", "Enter an https:// project URL and the anon/publishable key.")
            return
        if (url, key) != (self.cfg.get("url"), self.cfg.get("key")):
            self.history_done = False       # new server: whatever is already there is backlog, not commands
        self.cfg.update(url=url, key=key)
        self.cfg.setdefault("room", new_room())
        save_cfg(self.cfg)
        self.refresh_pairing_label()

    def save_run_setting(self):
        self.cfg["run_commands"] = bool(self.run_var.get())
        if self.cfg.get("url"):
            save_cfg(self.cfg)

    def save_fs_setting(self):
        FsState.enabled = bool(self.fs_var.get())
        self.cfg["allow_fs"] = FsState.enabled
        if self.cfg.get("url"):
            save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Folder browsing from the phone: {'ON' if FsState.enabled else 'OFF'}\n", "dim")

    def save_extract_setting(self):
        ExtractState.enabled = bool(self.extract_var.get())
        self.cfg["allow_extract"] = ExtractState.enabled
        save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Zip extraction from the phone: {'ON' if ExtractState.enabled else 'OFF'}\n", "dim")

    def save_zip_setting(self):
        ZipState.enabled = bool(self.zip_var.get())
        self.cfg["allow_zip"] = ZipState.enabled
        save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Zip download from the phone: {'ON' if ZipState.enabled else 'OFF'}\n", "dim")

    def regenerate(self):
        if not self.cfg.get("url"):
            return
        if messagebox.askyesno("PC Remote", "Create a new code? The current phone will stop working until you re-pair."):
            self.cfg["room"] = new_room()
            save_cfg(self.cfg)
            self.last_id = self.acked_id = 0
            self.history_done = False
            self.zip_rows, self.zip_seen, self.zip_progress = [], None, {}
            self.render_zips()
            self.hb_force = True
            self.text.config(state="normal")
            self.text.delete("1.0", "end")
            self.text.config(state="disabled")
            self.refresh_pairing_label()

    def copy_pairing(self):
        s = self.pairing_string()
        if s:
            self.clipboard_clear()
            self.clipboard_append(s)
            self.status.config(text="Pairing string copied to clipboard", foreground=PAL["accent"])

    # ---- Files tab: choose a folder, send its structure to the phone, show it here ----
    def build_files_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame")
        self.files_tab = tab
        self.notebook.add(tab, text="  Files  ")
        bar = ttk.Frame(tab, style="Card.TFrame")
        bar.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Button(bar, text="\U0001F4C2  Choose folder & send to phone", style="Accent.TButton", command=self.fs_choose).pack(side="left")
        self.fs_again_b = ttk.Button(bar, text="Send again", command=self.fs_send_again)
        self.fs_again_b.pack(side="left", padx=(6, 0))
        self.fs_hidden_var = tk.BooleanVar(value=bool(self.cfg.get("fs_hidden", False)))
        ttk.Checkbutton(bar, text="Include hidden", variable=self.fs_hidden_var, command=self.save_fs_hidden,
                        style="Card.TCheckbutton").pack(side="left", padx=14)
        self.fs_root_label = ttk.Label(tab, text=FsState.root or "No folder shared yet. Click the blue button, pick a folder, and it is sent to the phone.",
                                       style="CardMuted.TLabel")
        self.fs_root_label.pack(fill="x", padx=12, pady=(0, 4))
        box = ttk.Frame(tab, style="Card.TFrame")
        box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        panel = ttk.LabelFrame(box, text="Extract a zip into a saved folder", style="Card.TLabelframe", padding=8)
        panel.pack(side="right", fill="y", padx=(10, 0))
        ttk.Label(panel, text="1  Click a folder, then a .zip file\n2  Click a saved folder\n3  Extract", style="CardMuted.TLabel").pack(anchor="w", pady=(0, 6))
        self.dest_list = tk.Listbox(panel, height=8, width=32, exportselection=False, relief="flat", borderwidth=0, highlightthickness=1,
                                    highlightbackground=PAL["line"], highlightcolor=PAL["accent"], selectbackground=PAL["accent_soft"],
                                    selectforeground=PAL["text"], activestyle="none", font=(UI_FONT, 10))
        self.dest_list.pack(fill="both", expand=True, pady=2)
        row = ttk.Frame(panel, style="Card.TFrame")
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Add folder...", command=self.dest_add).pack(side="left")
        ttk.Button(row, text="Remove", command=self.dest_remove).pack(side="left", padx=6)
        ttk.Button(panel, text="Extract selected zip", style="Accent.TButton", command=self.extract_selected).pack(fill="x", pady=(8, 0))
        for d in ExtractState.dirs:
            self.dest_list.insert("end", d)
        self.fs_tree = ttk.Treeview(box, show="tree", selectmode="browse")
        self.fs_tree.bind("<<TreeviewSelect>>", self.fs_on_select)
        sb = ttk.Scrollbar(box, command=self.fs_tree.yview)
        self.fs_tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.fs_tree.pack(side="left", fill="both", expand=True)

    def fs_on_select(self, _event=None):
        sel = self.fs_tree.selection()
        if sel and "dir" in self.fs_tree.item(sel[0], "tags"):
            self.fs_list_local(self.fs_path_of.get(sel[0], ""))          # clicking a folder lists its files here (not sent to the phone)

    def fs_list_local(self, path):
        if not path or not FsState.root or not _fs_inside(path, FsState.root):
            return
        try:
            folders, files, cut = _fs_list(path, bool(self.fs_hidden_var.get()))
        except OSError:
            return
        self.fs_apply({"ok": True, "op": "list", "path": path, "folders": folders, "files": files})

    def dest_add(self):
        path = filedialog.askdirectory(title="Folder to save as an extraction target", mustexist=True)
        if not path:
            return
        path = os.path.normpath(path)
        if path not in ExtractState.dirs:
            ExtractState.dirs.append(path)
            self.dest_list.insert("end", path)
            self.dest_saved()

    def dest_remove(self):
        pick = self.dest_list.curselection()
        if not pick:
            return
        del ExtractState.dirs[pick[0]]
        self.dest_list.delete(pick[0])
        self.dest_saved()

    def dest_saved(self):
        self.cfg["extract_dirs"] = list(ExtractState.dirs)        # permanent: kept in the config file
        save_cfg(self.cfg)
        self.push_dests()

    def push_dests(self):
        """Tell the phone which folders are saved (so it can offer them). Runs in the background."""
        if not self.pairing_string():
            return
        dests = [{"n": os.path.basename(d.rstrip("\\/")) or d, "p": d} for d in ExtractState.dirs]
        body = _fs_reply("dests", ok=True, op="dests", dests=dests, stamp=int(time.time() * 1000))
        url, key, room = self.cfg.get("url"), self.cfg.get("key"), self.cfg.get("room")

        def job():
            try:
                rpc(url, key, "put_fs", {"p_room": room, "p_req": "dests", "p_body": body}, timeout=20)
            except Exception as e:
                hint = " - run supabase/upgrade_fs.sql again" if "404" in str(e) else ""
                self.events.put(("extract_done", room, (False, f"Could not send the saved folders to the phone ({str(e)[:80]}){hint}")))
        threading.Thread(target=job, daemon=True).start()

    def extract_selected(self):
        sel = self.fs_tree.selection()
        iid = sel[0] if sel else None
        zpath = self.fs_path_of.get(iid, "") if iid else ""
        if not iid or "file" not in self.fs_tree.item(iid, "tags") or not zpath.lower().endswith(".zip"):
            messagebox.showinfo("PC Remote", "Click a .zip file in the tree first (click its folder to list its files).")
            return
        pick = self.dest_list.curselection()
        if not pick:
            messagebox.showinfo("PC Remote", "Click one of the saved folders first (use Add folder... to save one).")
            return
        self.run_action(f"extract:local|{ExtractState.dirs[pick[0]]}|{zpath}", "PC")

    def extract_finished(self, req, ok, text):
        """Called from the extraction thread when a zip is done: tell the phone (if it asked), then log it."""
        if req and self.pairing_string():
            body = _fs_reply(req, ok=True, op="extract", text=text) if ok else _fs_reply(req, ok=False, op="extract", err=text)
            try:
                rpc(self.cfg["url"], self.cfg["key"], "put_fs", {"p_room": self.cfg["room"], "p_req": req, "p_body": body}, timeout=30)
            except Exception as e:
                text += f" (could not tell the phone: {str(e)[:80]})"
        self.events.put(("extract_done", self.cfg.get("room"), (ok, text)))

    def save_fs_hidden(self):
        self.cfg["fs_hidden"] = bool(self.fs_hidden_var.get())
        if self.cfg.get("url"):
            save_cfg(self.cfg)

    def fs_choose(self):
        if not self.pairing_string():
            messagebox.showinfo("PC Remote", "Pair with the phone first (settings).")
            return
        path = filedialog.askdirectory(title="Folder to share with the phone", mustexist=True, initialdir=FsState.root or None)
        if not path:
            return
        path = os.path.normpath(path)
        FsState.root = path
        self.cfg["fs_root"] = path
        save_cfg(self.cfg)
        self.fs_root_label.config(text=path)
        self.fs_send_again()

    def fs_send_again(self):
        if not FsState.root:
            self.fs_choose()
            return
        hid = "1" if self.fs_hidden_var.get() else "0"
        self.run_action(f"fs:tree:push:2:{hid}:{FsState.root}", "PC")        # goes through the same safe code as a phone request
        self.notebook.select(self.files_tab)

    def _fs_insert(self, parent, path, name, folder):
        iid = self.fs_tree.insert(parent, "end", text=name, tags=("dir" if folder else "file",))
        self.fs_path_of[iid] = path
        if folder:
            self.fs_iid_of[path] = iid
        return iid

    def _fs_add_files(self, iid, path):
        for item in self.fs_files.get(path, []):
            name, extra = item[0], fmt_size(item[1])
            fid = self.fs_tree.insert(iid, "end", text=name + (f"    ({extra})" if extra else ""), tags=("file",))
            self.fs_path_of[fid] = os.path.join(path, name)

    def _fs_fill(self, iid, path, nodes):
        for n in nodes:
            p = os.path.join(path, n["n"])
            child = self._fs_insert(iid, p, "\U0001F4C1 " + n["n"], True)
            if "c" in n:
                self._fs_fill(child, p, n["c"])
            elif n.get("e"):
                self.fs_tree.insert(child, "end", text="(not readable)")
        self._fs_add_files(iid, path)

    def fs_apply(self, data):
        """Show what was just sent to the phone (a pushed tree, or a folder the phone refreshed) in the Files tab."""
        if not data.get("ok"):
            return
        tv, path, op = self.fs_tree, data.get("path", ""), data.get("op")
        try:
            if op == "tree":
                if data.get("req") == "push":
                    tv.delete(*tv.get_children())
                    self.fs_path_of.clear(); self.fs_iid_of.clear(); self.fs_files.clear()
                    iid = self._fs_insert("", path, "\U0001F4C1 " + (os.path.basename(path.rstrip("\\/")) or path), True)
                else:
                    iid = self.fs_iid_of.get(path)
                    if iid is None:
                        return
                    tv.delete(*tv.get_children(iid))
                self._fs_fill(iid, path, data["tree"].get("c") or [])
                tv.item(iid, open=True)
            elif op == "list":
                iid = self.fs_iid_of.get(path)
                if iid is None:
                    return
                self.fs_files[path] = sorted(data.get("files", []), key=lambda f: f[2] if len(f) > 2 else 0, reverse=True)   # newest first
                names = {f[0] for f in data.get("folders", [])}
                have = set()
                for c in tv.get_children(iid):
                    base = os.path.basename(self.fs_path_of.get(c, ""))
                    if "file" in tv.item(c, "tags") or base not in names:
                        tv.delete(c)                      # old file rows and folders that no longer exist
                    else:
                        have.add(base)
                for nm in sorted(names - have, key=str.lower):
                    self._fs_insert(iid, os.path.join(path, nm), "\U0001F4C1 " + nm, True)
                self._fs_add_files(iid, path)
                tv.item(iid, open=True)
        except tk.TclError:
            pass

    # ---- idle overlay (the wallpaper that covers the screen) ----
    def set_overlay(self, on, note=True):
        self.overlay_on = bool(on)
        self.cfg["overlay_on"] = self.overlay_on
        save_cfg(self.cfg)
        self.ov_var.set(self.overlay_on)
        if not self.overlay_on:
            self.hide_overlay()
        else:
            self.last_remote = time.time()                  # count from now, so it does not pop up the instant it is switched on
        if note:
            self.log(f"[{datetime.now():%H:%M:%S}] Idle overlay: {'ON' if self.overlay_on else 'OFF'}"
                     + (f" (covers the screen after {self.overlay_delay} s without activity)" if self.overlay_on else "") + "\n", "dim")
        self.hb_force = True

    def set_overlay_delay(self, n, note=True):
        self.overlay_delay = max(OVERLAY_MIN_S, min(OVERLAY_MAX_S, int(n)))
        self.cfg["overlay_delay"] = self.overlay_delay
        save_cfg(self.cfg)
        self.ov_delay_var.set(str(self.overlay_delay))
        if note:
            self.log(f"[{datetime.now():%H:%M:%S}] Idle overlay time: {self.overlay_delay} seconds\n", "dim")
        self.hb_force = True

    def on_overlay_toggle(self):
        self.set_overlay(bool(self.ov_var.get()))

    def on_delay_change(self, _e=None):
        try:
            n = int(float(self.ov_delay_var.get()))
        except ValueError:
            n = self.overlay_delay
        if n != self.overlay_delay or str(n) != self.ov_delay_var.get().strip():
            self.set_overlay_delay(n)

    def preview_overlay(self):
        self.log(f"[{datetime.now():%H:%M:%S}] Overlay preview in 2 seconds - keep the mouse still, it clears on the next move\n", "dim")
        self.after(2000, self.show_overlay)

    def choose_wallpaper(self):
        path = filedialog.askopenfilename(title="Wallpaper for the idle overlay (PNG or GIF)",
                                          filetypes=[("PNG or GIF image", "*.png *.gif"), ("All files", "*.*")])
        if not path:
            return
        try:
            tk.PhotoImage(file=path)                         # make sure Tk can really read it before saving
        except tk.TclError:
            messagebox.showerror("PC Remote", "That image could not be read. Use a PNG or GIF file (JPEG is not supported without extra libraries).")
            return
        self.overlay_image = path
        self.cfg["overlay_image"] = path
        save_cfg(self.cfg)
        self.ov_img_label.config(text=os.path.basename(path))

    def default_wallpaper(self):
        self.overlay_image = ""
        self.cfg["overlay_image"] = ""
        save_cfg(self.cfg)
        self.ov_img_label.config(text="built-in (dark, with a clock)")

    def show_overlay(self):
        """A borderless, always-on-top window over the WHOLE desktop (all monitors). Main thread only."""
        if self.overlay_win is not None or not IS_WIN:
            return
        x, y, w, h = self.winfo_vrootx(), self.winfo_vrooty(), self.winfo_vrootwidth(), self.winfo_vrootheight()
        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.configure(background="#05070B", cursor="none")
        win.geometry(f"{w}x{h}{x:+d}{y:+d}")
        win.attributes("-topmost", True)
        canvas = tk.Canvas(win, width=w, height=h, background="#05070B", highlightthickness=0, bd=0, cursor="none")
        canvas.pack(fill="both", expand=True)
        self.overlay_win, self.overlay_canvas, self.overlay_img, self.ov_clock_item = win, canvas, None, None
        self.overlay_shown_at = time.time()
        drawn = False
        if self.overlay_image:
            try:
                img = tk.PhotoImage(file=self.overlay_image)
                iw, ih = img.width(), img.height()
                if iw > w or ih > h:                         # Tk can only scale by whole numbers without extra libraries
                    k = max(-(-iw // w), -(-ih // h))
                    img = img.subsample(k, k)
                else:
                    k = min(w // iw, h // ih)
                    if k >= 2:
                        img = img.zoom(k, k)
                canvas.create_image(w // 2, h // 2, image=img)
                self.overlay_img = img                       # keep a reference or Tk drops the picture
                drawn = True
            except (tk.TclError, OSError, ZeroDivisionError) as e:
                self.log(f"[{datetime.now():%H:%M:%S}] Wallpaper image could not be shown ({e}); using the built-in one\n", "warn")
        if not drawn:
            bands = 48
            for i in range(bands):                           # a soft top-to-bottom gradient
                t = i / (bands - 1)
                col = "#%02x%02x%02x" % (int(8 + 20 * t), int(12 + 26 * t), int(22 + 44 * t))
                canvas.create_rectangle(0, h * i // bands, w, h * (i + 1) // bands + 1, fill=col, outline="")
            self.ov_clock_item = canvas.create_text(w // 2, h // 2 - h // 16, text="", fill="#E5E7EB", font=(UI_FONT, max(28, h // 7), "bold"))
            self.ov_date_item = canvas.create_text(w // 2, h // 2 + h // 12, text="", fill="#94A3B8", font=(UI_FONT, max(12, h // 40)))
            canvas.create_text(w // 2, h - h // 14, text="Move the mouse or press a key", fill="#475569", font=(UI_FONT, max(10, h // 70)))
        self.overlay_clock()
        self.hb_force = True

    def overlay_clock(self):
        """Once a second while the overlay is up: update the clock and keep the window above the taskbar."""
        self.overlay_job = None
        win = self.overlay_win
        if win is None:
            return
        try:
            if self.ov_clock_item is not None:
                now = datetime.now()
                self.overlay_canvas.itemconfigure(self.ov_clock_item, text=now.strftime("%H:%M"))
                self.overlay_canvas.itemconfigure(self.ov_date_item, text=now.strftime("%A, %d %B %Y"))
            win.attributes("-topmost", True)
            win.lift()
        except tk.TclError:
            pass
        self.overlay_job = self.after(1000, self.overlay_clock)

    def hide_overlay(self):
        if self.overlay_job is not None:
            self.after_cancel(self.overlay_job)
            self.overlay_job = None
        win, self.overlay_win = self.overlay_win, None
        self.overlay_canvas = self.overlay_img = self.ov_clock_item = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass
            self.overlay_hidden_at = time.time()
            self.hb_force = True

    def overlay_remote_activity(self):
        """A phone command that needs the real screen: clear the overlay NOW and restart the idle count."""
        self.last_remote = time.time()
        if self.overlay_win is not None:
            self.hide_overlay()
            self.update_idletasks()

    def overlay_step(self):
        real = idle_ms()
        if real is None:
            return
        if self.overlay_win is not None:
            if real < (time.time() - self.overlay_shown_at) * 1000 - 400:      # a key or mouse move happened AFTER the overlay appeared
                self.hide_overlay()
            return
        if self.overlay_on and min(real, (time.time() - self.last_remote) * 1000) >= self.overlay_delay * 1000:
            self.show_overlay()

    def housekeeping(self):
        """Every 250 ms: overlay idle check, and the status report to the phone every few seconds."""
        try:
            self.overlay_step()
            if self.hb_force or time.time() >= self.hb_next:
                self.heartbeat()
        except Exception as e:                               # never let this loop die
            if not self.hk_err_shown:
                self.hk_err_shown = True
                self.log(f"[{datetime.now():%H:%M:%S}] Overlay/status problem: {e}\n", "err")
        self.after(250, self.housekeeping)

    # ---- keep-awake ----
    def set_awake(self, on=None, screen=None, note=True):
        if on is not None:
            self.awake_on = bool(on)
        if screen is not None:
            self.awake_screen = bool(screen)
        self.cfg["awake_on"], self.cfg["awake_screen"] = self.awake_on, self.awake_screen
        save_cfg(self.cfg)
        self.aw_var.set(self.awake_on)
        self.aws_var.set(self.awake_screen)
        KeepAwake.apply(self.awake_on, self.awake_screen)
        if note:
            self.log(f"[{datetime.now():%H:%M:%S}] Keep awake: {'ON' if self.awake_on else 'OFF'}"
                     + (" (screen kept on too)" if self.awake_on and self.awake_screen else "") + "\n", "dim")
        self.hb_force = True

    def on_awake_toggle(self):
        self.set_awake(on=bool(self.aw_var.get()), screen=bool(self.aws_var.get()))

    def apply_control(self, name, val):
        """A settings change asked for by the phone (runs on the window thread)."""
        if name == "overlay":
            if val == "on":
                self.set_overlay(True)
            elif val == "off":
                self.set_overlay(False)
            elif val == "show":
                self.show_overlay()
            elif val == "hide":
                self.last_remote = time.time()
                self.hide_overlay()
            elif val.startswith("delay:"):
                self.set_overlay_delay(int(val[6:]))
        elif name == "awake":
            if val in ("on", "off"):
                self.set_awake(on=(val == "on"))
            elif val in ("screen:on", "screen:off"):
                self.set_awake(screen=(val == "screen:on"))

    # ---- status report (online / charging / settings) -> phone ----
    def status_dict(self):
        p = self.power or {}
        return {"v": APP_VERSION, "bat": p.get("percent"), "hb": p.get("has_battery"), "ac": p.get("ac"), "chg": p.get("charging"),
                "ov": self.overlay_on, "ovs": self.overlay_delay, "ovv": self.overlay_win is not None,
                "aw": self.awake_on, "awd": self.awake_screen}

    def heartbeat(self):
        self.hb_next = time.time() + HEARTBEAT_S
        self.hb_force = False
        self.power = power_status()
        self.update_power_label()
        if not self.pairing_string():
            return
        if self.hb_busy:
            self.hb_force = True                             # a report is still on its way: send the newer one right after
            return
        body = json.dumps(self.status_dict(), separators=(",", ":"))
        url, key, room = self.cfg["url"], self.cfg["key"], self.cfg["room"]
        self.hb_busy = True

        def job():
            try:
                rpc(url, key, "put_status", {"p_room": room, "p_body": body}, timeout=15)
                self.hb_err_shown = False
            except Exception as e:
                if "404" in str(e) and not self.hb_err_shown:
                    self.hb_err_shown = True
                    self.events.put(("clip_note", room, "Could not report the PC status to the phone - run supabase/upgrade_features.sql in Supabase"))
            finally:
                self.hb_busy = False

        threading.Thread(target=job, daemon=True).start()

    def update_online_label(self):
        if not self.pairing_string():
            self.online_lbl.config(text="\u25CF Not paired", foreground=PAL["muted"])
        elif self.online:
            self.online_lbl.config(text="\u25CF Online", foreground=PAL["ok"])
        else:
            self.online_lbl.config(text="\u25CF Offline", foreground=PAL["err"])

    def update_power_label(self):
        p = self.power
        pct = f"  {p['percent']}%" if p and p.get("percent") is not None else ""
        if p is None:
            text, col = "Power: unknown", PAL["muted"]
        elif p["has_battery"] is False:
            text, col = "\U0001F50C No battery", PAL["muted"]
        elif p["charging"]:
            text, col = "\u26A1 Charging" + pct, PAL["ok"]
        elif p["ac"]:
            text, col = "\U0001F50C Plugged in" + pct, PAL["ok"]
        else:
            text, col = "\U0001F50B On battery" + pct, PAL["warn"]
        self.power_lbl.config(text=text, foreground=col)

    def show_banner(self, text, kind="ok", ms=10000):
        style = {"ok": "BannerOk.TLabel", "warn": "BannerWarn.TLabel", "err": "BannerErr.TLabel"}[kind]
        self.banner.config(text=text, style=style)
        if not self.banner.winfo_manager():
            self.banner.pack(side="right")
        if self.banner_job is not None:
            self.after_cancel(self.banner_job)
        self.banner_job = self.after(ms, self.hide_banner)

    def hide_banner(self):
        self.banner_job = None
        self.banner.pack_forget()

    # ---- Zips tab: files uploaded from the phone ----
    def build_zips_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame")
        self.zips_tab = tab
        self.notebook.add(tab, text="  Zips  ")
        bar = ttk.Frame(tab, style="Card.TFrame")
        bar.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Button(bar, text="\u2B07  Download selected", style="Accent.TButton", command=self.zip_download_selected).pack(side="left")
        ttk.Button(bar, text="Download all waiting", command=lambda: self.run_action("zip:download:all", "PC")).pack(side="left", padx=6)
        ttk.Button(bar, text="Open folder", command=self.zip_open_folder).pack(side="left")
        ttk.Button(bar, text="Change folder...", command=self.zip_change_folder).pack(side="left", padx=6)
        ttk.Button(bar, text="Remove from list", command=self.zip_remove_selected).pack(side="left")
        self.zip_dir_label = ttk.Label(tab, text="", style="CardMuted.TLabel")
        self.zip_dir_label.pack(fill="x", padx=12, pady=(0, 4))
        self.refresh_zip_dir_label()
        box = ttk.Frame(tab, style="Card.TFrame")
        box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.zip_tree = ttk.Treeview(box, columns=("name", "size", "when", "status"), show="headings", selectmode="browse")
        for col, title, width, stretch in (("name", "Zip file", 280, True), ("size", "Size", 80, False), ("when", "Uploaded", 110, False),
                                           ("status", "Status", 240, True)):
            self.zip_tree.heading(col, text=title, anchor="w")
            self.zip_tree.column(col, width=width, minwidth=60, stretch=stretch, anchor="w")
        sb = ttk.Scrollbar(box, command=self.zip_tree.yview)
        self.zip_tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.zip_tree.pack(side="left", fill="both", expand=True)
        self.render_zips()

    def refresh_zip_dir_label(self):
        self.zip_dir_label.config(text=f"Zip files sent from the phone are saved to: {self.zip_dir}   (they are never opened or extracted automatically)")

    def zip_open_folder(self):
        os.makedirs(self.zip_dir, exist_ok=True)
        try:
            os.startfile(self.zip_dir)                       # Windows only
        except (AttributeError, OSError) as e:
            self.log(f"[{datetime.now():%H:%M:%S}] Could not open folder: {e}\n", "err")

    def zip_change_folder(self):
        path = filedialog.askdirectory(title="Where should uploaded zip files be saved?", initialdir=self.zip_dir if os.path.isdir(self.zip_dir) else None)
        if path:
            self.zip_dir = os.path.normpath(path)
            self.cfg["zip_dir"] = self.zip_dir
            save_cfg(self.cfg)
            self.refresh_zip_dir_label()

    def zip_selected_row(self):
        sel = self.zip_tree.selection()
        if not sel:
            return None
        return next((r for r in self.zip_rows if str(r["id"]) == sel[0]), None)

    def zip_download_selected(self):
        r = self.zip_selected_row()
        if r is None:
            messagebox.showinfo("PC Remote", "Click a zip file in the list first.")
        elif r["status"] == "downloaded":
            messagebox.showinfo("PC Remote", "That one was already downloaded. Send it again from the phone to get a new copy.")
        elif r["status"] == "uploading":
            messagebox.showinfo("PC Remote", "That upload from the phone is not finished yet.")
        else:
            self.run_action(f"zip:download:{r['id']}", "PC")

    def zip_remove_selected(self):
        r = self.zip_selected_row()
        if r is None or not self.pairing_string():
            return
        if not messagebox.askyesno("PC Remote", f"Remove '{r['name']}' from the list?\n(A downloaded file on this PC is not deleted. A file not yet downloaded is deleted from the server.)"):
            return
        url, key, room, zid = self.cfg["url"], self.cfg["key"], self.cfg["room"], r["id"]

        def job():
            try:
                rpc(url, key, "delete_zip", {"p_room": room, "p_id": zid}, timeout=20)
            except Exception as e:
                self.events.put(("clip_note", room, f"Could not remove the entry ({str(e)[:80]})"))
            self.zip_refresh()

        threading.Thread(target=job, daemon=True).start()

    def zip_status_text(self, r):
        st, note = r.get("status"), r.get("note") or ""
        if st == "uploading":
            return "\u2026 Uploading from the phone"
        if st == "ready":
            return "\u23F3 Waiting - not downloaded yet"
        if st == "downloading":
            prog = self.zip_progress.get(r["id"])
            return f"\u2B07 Downloading {prog[0]}/{prog[1]}" if prog else "\u2B07 Downloading..."
        if st == "downloaded":
            return "\u2714 Downloaded" + (f" - {os.path.basename(note)}" if note else "")
        return "\u2716 Failed" + (f": {note}" if note else "")

    def render_zips(self):
        tv = self.zip_tree
        sel = tv.selection()
        keep = sel[0] if sel else None
        tv.delete(*tv.get_children())
        for r in self.zip_rows:
            tv.insert("", "end", iid=str(r["id"]), values=(r["name"], fmt_size(r.get("size") or 0) or "-", local_stamp(r.get("created_at")),
                                                            self.zip_status_text(r)))
        if keep and tv.exists(keep):
            tv.selection_set(keep)
        waiting = sum(1 for r in self.zip_rows if r.get("status") == "ready")
        self.notebook.tab(self.zips_tab, text=f"  Zips ({waiting})  " if waiting else "  Zips  ")

    def zip_refresh(self):
        """Ask the server for the list of uploads (background thread). Called every ~4 s and after every change."""
        if not self.pairing_string() or self.zip_busy:
            return
        self.zip_busy = True
        url, key, room = self.cfg["url"], self.cfg["key"], self.cfg["room"]

        def job():
            try:
                self.events.put(("zips", room, rpc(url, key, "list_zips", {"p_room": room}) or []))
            except Exception as e:
                self.events.put(("zips_err", room, str(e)))
            finally:
                self.zip_busy = False

        threading.Thread(target=job, daemon=True).start()

    def on_zips(self, rows):
        self.zip_err_shown = False
        if self.zip_seen is None:                            # first list after start / re-pair: what is already there is not "new"
            self.zip_seen = {r["id"] for r in rows if r["status"] != "uploading"}
        else:
            for r in sorted(rows, key=lambda r: r["id"]):
                if r["id"] not in self.zip_seen and r["status"] != "uploading":
                    self.zip_seen.add(r["id"])
                    size = fmt_size(r.get("size") or 0)
                    self.log(f"[{datetime.now():%H:%M:%S}] \U0001F4E6 Zip file uploaded from the phone: {r['name']}" + (f" ({size})" if size else "")
                             + "\n   See the Zips tab - click Download, or send zip:download:" + str(r["id"]) + " from the phone.\n\n", "ok")
                    self.show_banner(f"\U0001F4E6 New zip from the phone: {r['name']}" + (f" ({size})" if size else ""), "ok", 15000)
        ids = {r["id"] for r in rows}
        self.zip_progress = {k: v for k, v in self.zip_progress.items() if k in ids}
        if rows != self.zip_rows:
            self.zip_rows = rows
            self.render_zips()

    def zip_request(self, target):
        """Called by the zip:download action (worker thread): queue the work, answer at once."""
        if not self.pairing_string():
            return False, "not paired with a phone"
        self.zip_q.put(target)
        return True, "Downloading all waiting zip files..." if target == "all" else f"Downloading uploaded zip #{target}..."

    def _zip_loop(self):
        while True:
            target = self.zip_q.get()
            url, key, room = self.cfg.get("url"), self.cfg.get("key"), self.cfg.get("room")
            try:
                self._zip_job(target, url, key, room)
            except Exception as e:
                msg = f"Zip download problem: {e}"
                self.events.put(("zip_done", room, (None, False, msg, msg)))

    def _zip_job(self, target, url, key, room):
        rows = rpc(url, key, "list_zips", {"p_room": room}, timeout=20) or []
        if target == "all":
            todo = [r for r in rows if r["status"] == "ready" or (r["status"] == "downloading" and r["id"] not in self.zip_active)]
        else:
            todo = [r for r in rows if str(r["id"]) == target and r["status"] in ("ready", "downloading", "failed")]
        todo = [r for r in todo if r["id"] not in self.zip_active]
        if not todo:
            msg = "Nothing to download: " + ("no zip file is waiting." if target == "all" else
                                             f"upload #{target} is already downloaded, removed, still uploading or already in progress.")
            self.events.put(("zip_done", room, (None, False, msg, msg)))
            return
        for r in sorted(todo, key=lambda r: r["id"]):
            self.zip_active.add(r["id"])
            try:
                self._zip_download_one(r, url, key, room)
            finally:
                self.zip_active.discard(r["id"])

    def _zip_status(self, url, key, room, zid, status, note=""):
        try:
            rpc(url, key, "set_zip_status", {"p_room": room, "p_id": zid, "p_status": status, "p_note": note}, timeout=20)
            return True
        except Exception:
            return False

    def _zip_chunk(self, url, key, room, zid, idx):
        last = None
        for _ in range(3):
            try:
                data = rpc(url, key, "fetch_zip_chunk", {"p_room": room, "p_id": zid, "p_idx": idx}, timeout=60)
                if data:
                    return base64.b64decode(data)
                last = RuntimeError(f"part {idx + 1} is missing on the server")
            except Exception as e:
                last = e
            time.sleep(1.0)
        raise RuntimeError(str(last))

    def _zip_download_one(self, r, url, key, room):
        import zipfile
        zid, name, total, want_size, want_sha = r["id"], r["name"], int(r.get("chunks") or 0), int(r.get("size") or 0), r.get("sha256") or ""
        tmp = None
        try:
            os.makedirs(self.zip_dir, exist_ok=True)
            final = unique_path(self.zip_dir, safe_zip_name(name))
            tmp = final + ".part"
            self._zip_status(url, key, room, zid, "downloading", "")
            self.events.put(("zip_progress", room, (zid, 0, total)))
            h, written = hashlib.sha256(), 0
            with open(tmp, "wb") as f:
                for i in range(total):
                    raw = self._zip_chunk(url, key, room, zid, i)
                    f.write(raw)
                    h.update(raw)
                    written += len(raw)
                    self.events.put(("zip_progress", room, (zid, i + 1, total)))
            if written != want_size:
                raise RuntimeError(f"size does not match ({written} of {want_size} bytes arrived)")
            if want_sha and h.hexdigest() != want_sha:
                raise RuntimeError("the file arrived damaged (checksum mismatch)")
            if not zipfile.is_zipfile(tmp):
                raise RuntimeError("this is not a valid zip file")
            os.replace(tmp, final)
            tmp = None
            sent = self._zip_status(url, key, room, zid, "downloaded", final)
            self.events.put(("zip_done", room, (zid, True, f"Downloaded {name} ({fmt_size(written)}) to {final}"
                                                + ("" if sent else " (could not tell the phone - no connection)"), f"Downloaded {name}")))
        except Exception as e:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            self._zip_status(url, key, room, zid, "failed", str(e)[:200])
            self.events.put(("zip_done", room, (zid, False, f"Download of {name} failed: {e}", f"Download failed: {name}")))

    def show_zip_event(self, kind, data):
        """Results coming back from the zip background threads (window thread)."""
        stamp = datetime.now().strftime("%H:%M:%S")
        if kind == "zips":
            self.on_zips(data)
        elif kind == "zips_err":
            if not self.zip_err_shown:
                self.zip_err_shown = True
                hint = " - run supabase/upgrade_features.sql in Supabase" if "404" in data else ""
                self.log(f"[{stamp}] \u26A0 Could not read the list of zip uploads ({data[:80]}){hint}\n\n", "warn")
        elif kind == "zip_progress":
            zid, done, total = data
            self.zip_progress[zid] = (done, total)
            row = next((r for r in self.zip_rows if r["id"] == zid), None)
            if row is not None and self.zip_tree.exists(str(zid)):
                self.zip_tree.set(str(zid), "status", self.zip_status_text({**row, "status": "downloading"}))
        elif kind == "zip_done":
            zid, ok, text, short = data
            self.zip_progress.pop(zid, None)
            mark = "\u2714" if ok else "\u2716"                # (no backslashes inside f-string braces: Python 3.11 in CI)
            self.log(f"[{stamp}] {mark} {text}\n\n", "ok" if ok else "err")
            self.show_banner(("\u2714 " if ok else "\u2716 ") + short, "ok" if ok else "err", 12000)
            self.zip_refresh()

    # ---- running actions (shared by phone messages and GUI icons) ----
    def run_action(self, text, source):
        """Queue a command for the single worker thread (window never freezes; commands run in the order given).

        Order matters: the action itself ALWAYS runs first and does not depend on the phone. Only afterwards do
        we try to hand the result to the phone, and a failure there is reported but never undoes the action.
        """
        cmd = parse_command(text)
        if cmd is None:
            return
        if source == "phone" and cmd[0] in SCREEN_COMMANDS:
            self.overlay_remote_activity()       # the phone is about to look at / use the screen: clear the overlay and restart its idle count
        self.action_q.put((text, source, self.cfg.get("room")))

    def _action_loop(self):
        while True:
            text, source, room = self.action_q.get()
            try:
                self._action_worker(text, source, room)
            except Exception as e:   # one bad action must never stop the queue
                self.events.put(("action", room, (text, source, Result(False, f"{text} failed: {e}"), None)))

    def _action_worker(self, text, source, room):
        with self.action_lock:
            wait = OVERLAY_SETTLE_S - (time.time() - self.overlay_hidden_at)
            if source == "phone" and 0 < wait <= OVERLAY_SETTLE_S:
                time.sleep(wait)                 # the overlay was just cleared: give Windows a moment to repaint before a screenshot / click
            CallState.from_pc = (source == "PC")
            try:
                res = execute(text)
            finally:
                CallState.from_pc = False
            delivery = None
            if res is not None and res.ok and res.file:
                delivery = self.deliver_to_phone(res)
            elif res is not None and res.fs:                 # folder answers go back even when they are an error message
                delivery = self.deliver_fs(res)
        self.events.put(("action", room, (text, source, res, delivery)))

    def deliver_to_phone(self, res):
        """Try to hand an action's result (a screenshot) to the phone.

        Returns (status, note) with status "sent" or "not_sent". The local action has already succeeded by the
        time this runs, so "not_sent" is a warning, not a failure. The screenshot is stored on the server
        (newest few kept), so a phone that is offline right now still gets it when it next opens.
        """
        if not self.pairing_string():
            return "not_sent", "not paired with a phone"
        if not self.online:
            return "not_sent", "can't reach the server (offline)"
        if not res.preview or not res.screen:
            return "not_sent", "nothing to send"
        try:
            rpc(self.cfg["url"], self.cfg["key"], "put_screenshot",
                {"p_room": self.cfg["room"], "p_screen_w": res.screen[0], "p_screen_h": res.screen[1],
                 "p_image_b64": base64.b64encode(res.preview).decode("ascii")}, timeout=60)
        except Exception as e:
            hint = " - run supabase/upgrade_screenshots.sql in Supabase first" if "404" in str(e) else ""
            return "not_sent", f"upload failed ({str(e)[:120]}){hint}"
        return "sent", ""

    def deliver_fs(self, res):
        """Hand a folder answer to the phone. Returns (status, note) like deliver_to_phone."""
        if not self.pairing_string():
            return "not_sent", "not paired with a phone"
        if not self.online:
            return "not_sent", "can't reach the server (offline)"
        req, body = res.fs
        try:
            rpc(self.cfg["url"], self.cfg["key"], "put_fs", {"p_room": self.cfg["room"], "p_req": req, "p_body": body}, timeout=30)
        except Exception as e:
            hint = " - run supabase/upgrade_fs.sql in Supabase first" if "404" in str(e) else ""
            return "not_sent", f"upload failed ({str(e)[:120]}){hint}"
        return "sent", ""

    # ---- copied text -> phone ----
    def on_share_toggle(self):
        self.share_clip = bool(self.share_var.get())
        self.cfg["share_clip"] = self.share_clip
        if self.cfg.get("url"):
            save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Sharing copied text with the phone: {'ON' if self.share_clip else 'OFF'}\n", "dim")

    def share_clipboard_now(self):
        """Button: send whatever is on the clipboard right now, even if sharing looks up to date. Also a quick self-test."""
        self.force_share = True
        self.log(f"[{datetime.now():%H:%M:%S}] Sending the current clipboard text to the phone...\n", "dim")

    def _clipboard_loop(self):
        """Watch the Windows clipboard. When text is copied (Ctrl+C anywhere, or the phone's ^C button), send it to the phone.

        Only copies made AFTER the app started are shared. A copy is never dropped silently: if the clipboard is busy it
        is retried for a few seconds, if the server is unreachable it is kept and sent as soon as it is back, and every
        reason for NOT sending (nothing but an image copied, private data, too long...) is written to the log.
        Nothing is sent while sharing is switched off.
        """
        if not IS_WIN:
            return
        last_seq = clipboard_sequence()
        dirty = False
        busy_tries = 0
        while True:
            time.sleep(0.3)
            try:
                seq = clipboard_sequence()
                if seq != last_seq:
                    last_seq, dirty, busy_tries = seq, True, 0
                force = self.force_share
                if force:
                    self.force_share = False
                    dirty = True
                if not dirty:
                    continue
                if not self.share_clip and not force:
                    dirty = False
                    continue
                if not (self.online and self.pairing_string()):
                    if force:
                        self.events.put(("clip_note", self.cfg.get("room"), "Not sent: the PC app is not connected / paired yet"))
                        dirty = False
                    continue                                   # a normal copy waits until connected
                outcome = self._share_clipboard(force)
                if outcome == "busy" and busy_tries < 10:      # ~3 s of retries
                    busy_tries += 1
                    continue
                if outcome == "busy":
                    self.events.put(("clip_note", self.cfg.get("room"), "Copied text could not be read (another program kept the clipboard locked)"))
                dirty = False
            except Exception as e:                             # never let this thread die
                dirty = False
                self.events.put(("clip_note", self.cfg.get("room"), f"Clipboard sharing problem: {e}"))

    def _share_clipboard(self, force=False):
        """Returns "busy" if the clipboard could not be read yet (the caller retries); anything else means done."""
        room, url, key = self.cfg.get("room"), self.cfg.get("url"), self.cfg.get("key")
        if clipboard_is_private():
            self.events.put(("clip_note", room, "Copied text was marked private by its program (e.g. a password manager): not shared"))
            return "private"
        status, text = clipboard_read()
        if status == "busy":
            return "busy"
        if text is None:
            self.events.put(("clip_note", room, "The clipboard changed but holds no text (an image or files?): nothing to share"))
            return "none"
        text = norm_text(text)
        if not text.strip():
            self.events.put(("clip_note", room, "The clipboard changed but the text is empty: nothing to share"))
            return "empty"
        if len(text) > MAX_TEXT:
            self.events.put(("clip_note", room, f"Copied text is too long to share ({len(text)} characters, max {MAX_TEXT})"))
            return "long"
        with ClipState.lock:
            if text == ClipState.known and not force:
                return "known"                                 # the phone already has exactly this text
            ClipState.known = text
        try:
            rpc(url, key, "put_clipboard", {"p_room": room, "p_body": text})
        except Exception as e:
            with ClipState.lock:
                ClipState.known = None
            hint = " - run supabase/upgrade_clipboard.sql in Supabase first" if "404" in str(e) else ""
            self.events.put(("clip_note", room, f"Could not share copied text ({str(e)[:100]}){hint}"))
            return "error"
        self.events.put(("clip_ok", room, text))
        return "sent"

    def show_clip_event(self, kind, data):
        stamp = datetime.now().strftime("%H:%M:%S")
        if kind == "clip_ok":
            self.log(f"[{stamp}] \U0001F4CB Copied text sent to phone ({len(data)} characters): {shorten(data, 30)}\n\n", "dim")
        else:
            self.log(f"[{stamp}] \u26A0 {data}\n\n", "warn")

    # ---- polling (every 2 s, in a background thread so the window never freezes) ----
    def tick(self):
        if self.pairing_string() and not self.busy:
            self.busy = True
            threading.Thread(target=self.poll_once, args=(self.cfg["url"], self.cfg["key"], self.cfg["room"]), daemon=True).start()
        self.tick_n += 1
        if self.tick_n % 2 == 0:
            self.zip_refresh()                   # every ~4 s: look for zip files uploaded from the phone
        self.after(POLL_MS, self.tick)

    def poll_once(self, url, key, room):
        try:
            if self.last_id > self.acked_id:                      # acknowledge what was already displayed
                up_to = self.last_id
                rpc(url, key, "ack_messages", {"p_room": room, "p_up_to": up_to})
                self.acked_id = max(self.acked_id, up_to)
            rows = rpc(url, key, "fetch_new_messages", {"p_room": room, "p_after": self.last_id}) or []
            self.events.put(("ok", room, rows))
        except Exception as e:  # shown in the status line; retried on the next tick
            self.events.put(("err", room, str(e)))
        finally:
            self.busy = False

    def drain(self):
        try:
            while True:
                kind, room, data = self.events.get_nowait()
                if kind == "action":
                    self.show_action_result(*data)
                    continue
                if kind == "ctl":
                    self.apply_control(*data)
                    continue
                if kind in ("zips", "zips_err", "zip_progress", "zip_done"):
                    if room == self.cfg.get("room"):
                        self.show_zip_event(kind, data)
                    continue
                if kind == "extract_done":
                    mark = "\u2714" if data[0] else "\u2716"
                    self.log(f"[{datetime.now():%H:%M:%S}] {mark} {data[1]}\n\n", "ok" if data[0] else "err")
                    continue
                if kind in ("clip_ok", "clip_note"):
                    if room == self.cfg.get("room"):
                        self.show_clip_event(kind, data)
                    continue
                if room != self.cfg.get("room"):
                    continue                                       # result from an old code
                if kind == "err":
                    self.online = False
                    self.status.config(text=f"Offline: {data}", foreground=PAL["err"])
                    self.update_online_label()
                    continue
                self.online = True
                self.update_online_label()
                self.status.config(text=f"Connected - last check {datetime.now():%H:%M:%S}", foreground=PAL["ok"])
                self.handle_messages(data)
        except queue.Empty:
            pass
        self.after(200, self.drain)

    def handle_messages(self, rows):
        # The first load after start / re-pair is history: shown, but never executed, so restarting the app can't
        # replay old "screenshot" or "volume:100" messages. (A full page means more history is still coming.)
        live = self.history_done and self.run_var.get()
        for m in rows:
            if m["id"] <= self.last_id:
                continue                                           # never show a message twice
            self.last_id = m["id"]
            self.log(f"[{local_time(m['created_at'])}] #{m['id']}\n", "head")
            self.log(f"{log_label(m['body'])}\n")
            if parse_command(m["body"]):
                if live:
                    self.run_action(m["body"], "phone")
                elif not self.history_done:
                    self.log("   (older message, not run)\n", "dim")
                else:
                    self.log("   (command received, but 'Run commands from phone' is off)\n", "dim")
            self.log("\n")
        if len(rows) < PAGE_LIMIT:
            self.history_done = True

    def show_action_result(self, text, source, res, delivery):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log(f"[{stamp}] \u25B6 {log_label(text).strip()}  ({source})\n", "head")
        if res is None:
            return
        mark = "\u2714" if res.ok else "\u2716"      # (no backslashes inside f-string braces: Python 3.11 in CI)
        self.log(f"   {mark} {res.text}\n", "ok" if res.ok else "err")
        if res.fs and res.ok:
            try:
                self.fs_apply(json.loads(res.fs[1]))
            except Exception:
                pass
        if res.ok and res.value is not None:
            self.vol_var.set(res.value)                            # slider follows commands sent from the phone
            self.vol_label.config(text=f"{res.value}%")
            self.cfg["volume"] = res.value
        if delivery:
            status, note = delivery
            if status == "sent":
                self.log("   \u2714 Sent to phone\n", "ok")
            elif res.fs:
                self.log(f"   \u26A0 Not sent to phone: {note}.\n", "warn")
            else:
                self.log(f"   \u26A0 Not sent to phone: {note}. File kept on this PC.\n", "warn")
        self.log("\n")


if __name__ == "__main__":
    App().mainloop()
