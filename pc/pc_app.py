"""PC Remote / PC Pilot (Windows; the edition is chosen in edition.py). Standard library only: tkinter + urllib + ctypes. No pip packages needed to run.

Shows text messages sent from the phone via Supabase and acknowledges them.

Message text is NEVER run as a shell command. The only things that can happen are the fixed actions in
ACTIONS below (screenshot, volume, mouse, click, enter, keyboard shortcuts, folder listing, zip extraction, saved extract
folders, sending a file to the phone, idle overlay, keep-awake, zip download, live view, local input lock, remote cursor,
display info). A message runs an action only if the whole message is exactly a known command such as "screenshot" or
"volume:50". The GUI icons call the very same execute() function, so phone messages and PC buttons behave identically.
"""
import atexit
import base64
import hashlib
import hmac
import json
import math
import os
import subprocess
import queue
import re
import secrets
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import uuid
import zlib
import struct
import quick
import quickbar
import typer
import ai
import autoupdate
import desk
import guide
import team
import backup
import crew
import crewwin
import edition
import floatwin
import scope
import scopewin
import gitops
import mcpsrv
import rcclassic
import rcclient
import rchost
import rcproto
import rcview
from array import array
from dataclasses import dataclass
from operator import itemgetter
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from typing import Optional

ED = edition.current()          # which app this is: PC Remote or PC Pilot (see edition.py)
APP_NAME = ED["name"]
APP_VERSION = ED["version"]

IS_WIN = sys.platform == "win32"
if not IS_WIN:
    import unixdesk              # the macOS / Linux side (screen, mouse, keyboard, clipboard ...)
    unixdesk.fix_certificates()
# PCR_CFG_DIR: another settings folder (a second copy for testing, next to the one in use)
CFG_DIR = os.environ.get("PCR_CFG_DIR") or os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")) if IS_WIN else unixdesk.cfg_base(), ED["cfg"])
CFG_FILE = os.path.join(CFG_DIR, "config.json")
SHOT_DIR = os.path.join(CFG_DIR, "screenshots")
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no look-alike characters
POLL_MS = 2000
PAGE_LIMIT = 200                                # must match the limit in supabase/setup.sql
MAX_TEXT = 20000                                # longest text that can be pasted / shared; must match supabase/setup.sql
# ---- look of the PC window: one small palette + font used by every widget (see App.apply_theme) ----
PAL = dict(bg="#F3F4F6", card="#FFFFFF", text="#111827", muted="#6B7280", line="#E5E7EB",
           accent="#2563EB", accent_dark="#1D4ED8", accent_soft="#DBEAFE", ok="#15803D", warn="#B45309", err="#B91C1C")
UI_FONT = "Segoe UI" if sys.platform == "win32" else "TkDefaultFont"
BUILD = "dev"          # the GitHub build replaces this with its run number (pc/stamp_build.py)
FEATURES = ("one commit message request per zip, commit message from any phone tab, add a project from a phone folder, update a project from a new zip (matching folder, extract, commit message, push), control another PC from this PC (full-screen remote window), lock this PC now with a timer, drag and drop, git commit and push, quick bar (links, folders, terminals), keep running with the lid closed, screenshot, live view (stream), volume, mouse move, click, right/double-click, enter key, keyboard shortcuts (keys:...), "
            "select all, copy, paste, copied-text sharing, folder sharing (PC button + Files tab), zip extraction into saved folders "
            "(folders can be added from the phone), files sent to the phone, idle overlay wallpaper, keep-awake, local input lock, "
            "remote cursor, start with Windows, QR pairing with accounts, online/charging indicators, zip upload from phone, display info")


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
    return "".join(secrets.choice(ALPHABET) for _ in range(ROOM_LEN))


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

    # ---- v0.14: keyboard shortcuts, local input lock (low-level hooks), scaled capture for live view, remote cursor ----
    _LRESULT = ctypes.c_ssize_t
    _HOOKPROC = ctypes.WINFUNCTYPE(_LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    class _KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    _user32.MapVirtualKeyW.restype = wintypes.UINT
    _user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    _user32.SetWindowsHookExW.restype = wintypes.HHOOK
    _user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    _user32.CallNextHookEx.restype = _LRESULT
    _user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    _user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    _user32.SetTimer.restype = ctypes.c_size_t
    _user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    _user32.KillTimer.restype = wintypes.BOOL
    _user32.CreateCursor.argtypes = [wintypes.HINSTANCE, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
    _user32.CreateCursor.restype = wintypes.HANDLE
    _user32.SetSystemCursor.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _user32.SetSystemCursor.restype = wintypes.BOOL
    _user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    _user32.SystemParametersInfoW.restype = wintypes.BOOL
    _user32.GetParent.argtypes = [wintypes.HWND]
    _user32.GetParent.restype = wintypes.HWND
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = wintypes.LONG
    _user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
    _user32.SetWindowLongW.restype = wintypes.LONG
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    _user32.MessageBoxW.restype = ctypes.c_int
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _gdi32.StretchBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    _gdi32.StretchBlt.restype = wintypes.BOOL
    _gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
    _gdi32.SetStretchBltMode.restype = ctypes.c_int
    _gdi32.SetBrushOrgEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    _gdi32.SetBrushOrgEx.restype = wintypes.BOOL

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    class _EncoderParameter(ctypes.Structure):
        _fields_ = [("Guid", _GUID), ("NumberOfValues", ctypes.c_ulong), ("Type", ctypes.c_ulong), ("Value", ctypes.c_void_p)]

    class _EncoderParameters(ctypes.Structure):
        _fields_ = [("Count", ctypes.c_uint), ("Parameter", _EncoderParameter * 1)]

    class _GdiplusStartupInput(ctypes.Structure):
        _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", ctypes.c_void_p),
                    ("SuppressBackgroundThread", wintypes.BOOL), ("SuppressExternalCodecs", wintypes.BOOL)]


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
    if not IS_WIN:
        return unixdesk.grab(ScopeState.sc.snapshot())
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


def _guid(text):
    u = uuid.UUID(text)
    return _GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


class _Jpeg:
    """JPEG encoding with Windows' own GDI+ (gdiplus.dll ships with every Windows): native and fast, no packages.

    Used ONLY by the live view. Screenshots keep their PNG path untouched, so the two never affect each other.
    """
    lock = threading.Lock()
    ready = None            # None = not tried yet, False = GDI+ unavailable (the live view then falls back to PNG)
    gdip = ole32 = clsid = quality_guid = None

    @classmethod
    def _start(cls):
        if cls.ready is not None:
            return cls.ready
        try:
            gdip, ole32 = ctypes.WinDLL("gdiplus"), ctypes.WinDLL("ole32")
            gdip.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(_GdiplusStartupInput), ctypes.c_void_p]
            gdip.GdipCreateBitmapFromScan0.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            gdip.GdipSaveImageToStream.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(_EncoderParameters)]
            gdip.GdipDisposeImage.argtypes = [ctypes.c_void_p]
            ole32.CreateStreamOnHGlobal.argtypes = [ctypes.c_void_p, wintypes.BOOL, ctypes.POINTER(ctypes.c_void_p)]
            ole32.GetHGlobalFromStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            token = ctypes.c_size_t(0)
            inp = _GdiplusStartupInput(1, None, False, False)
            if gdip.GdiplusStartup(ctypes.byref(token), ctypes.byref(inp), None) != 0:
                raise OSError("GdiplusStartup failed")
            cls.gdip, cls.ole32 = gdip, ole32
            cls.clsid = _guid("557cf401-1a04-11d3-9a73-0000f81ef32e")          # the built-in JPEG encoder
            cls.quality_guid = _guid("1d5be4b5-fa4a-452d-9cdd-5db35105e7eb")   # EncoderQuality
            cls.ready = True
        except (OSError, AttributeError):
            cls.ready = False
        return cls.ready

    @classmethod
    def encode(cls, w, h, buf, quality):
        """buf = ctypes buffer with top-down 32-bit BGRX pixels. Returns JPEG bytes, or None if GDI+ cannot be used."""
        with cls.lock:
            if not cls._start():
                return None
            gdip, ole32 = cls.gdip, cls.ole32
            bmp, stream = ctypes.c_void_p(), ctypes.c_void_p()
            if gdip.GdipCreateBitmapFromScan0(w, h, w * 4, 0x00022009, buf, ctypes.byref(bmp)) != 0:      # PixelFormat32bppRGB
                return None
            try:
                if ole32.CreateStreamOnHGlobal(None, True, ctypes.byref(stream)) != 0:
                    return None
                vtbl = ctypes.cast(stream, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
                seek = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_longlong, ctypes.c_ulong,
                                          ctypes.POINTER(ctypes.c_ulonglong))(vtbl[5])
                try:
                    q = ctypes.c_ulong(max(10, min(95, int(quality))))
                    params = _EncoderParameters(1)
                    params.Parameter[0] = _EncoderParameter(cls.quality_guid, 1, 4, ctypes.c_void_p(ctypes.addressof(q)))   # 4 = ValueTypeLong
                    if gdip.GdipSaveImageToStream(bmp, stream, ctypes.byref(cls.clsid), ctypes.byref(params)) != 0:
                        return None
                    size = ctypes.c_ulonglong(0)
                    seek(stream, 0, 1, ctypes.byref(size))                       # STREAM_SEEK_CUR: position = bytes written
                    hglobal = ctypes.c_void_p()
                    if ole32.GetHGlobalFromStream(stream, ctypes.byref(hglobal)) != 0:
                        return None
                    ptr = _kernel32.GlobalLock(hglobal)
                    if not ptr:
                        return None
                    try:
                        return ctypes.string_at(ptr, size.value)
                    finally:
                        _kernel32.GlobalUnlock(hglobal)
                finally:
                    release(stream)
            finally:
                gdip.GdipDisposeImage(bmp)


def _grab_scaled(max_w):
    """The whole desktop, shrunk by Windows itself (StretchBlt, HALFTONE) to at most max_w wide in ONE native call.
    Returns (screen_w, screen_h, w, h, ctypes buffer of top-down BGRX pixels). Used by the live view only."""
    SRCCOPY, CAPTUREBLT, HALFTONE = 0x00CC0020, 0x40000000, 4
    with _real_pixels():
        gm = _user32.GetSystemMetrics
        x, y, sw, sh = gm(76), gm(77), gm(78), gm(79)
        if sw <= 0 or sh <= 0:
            raise RuntimeError("could not read screen size")
        tw = min(sw, max_w)
        th = max(1, round(sh * tw / sw))
        screen = _user32.GetDC(None)
        if not screen:
            raise RuntimeError("could not access the screen")
        mem = bmp = None
        try:
            mem = _gdi32.CreateCompatibleDC(screen)
            bmp = _gdi32.CreateCompatibleBitmap(screen, tw, th)
            if not mem or not bmp:
                raise RuntimeError("could not allocate a bitmap")
            old = _gdi32.SelectObject(mem, bmp)
            _gdi32.SetStretchBltMode(mem, HALFTONE)
            _gdi32.SetBrushOrgEx(mem, 0, 0, None)
            ok = _gdi32.StretchBlt(mem, 0, 0, tw, th, screen, x, y, sw, sh, SRCCOPY | CAPTUREBLT)
            _gdi32.SelectObject(mem, old)
            if not ok:
                raise RuntimeError("screen copy failed (is the screen locked?)")
            hdr = _BITMAPINFOHEADER()
            hdr.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            hdr.biWidth, hdr.biHeight = tw, -th
            hdr.biPlanes, hdr.biBitCount, hdr.biCompression = 1, 32, 0
            buf = ctypes.create_string_buffer(tw * th * 4)
            if _gdi32.GetDIBits(mem, bmp, 0, th, buf, ctypes.byref(hdr), 0) == 0:
                raise RuntimeError("could not read pixels (is the screen locked?)")
            return sw, sh, tw, th, buf
        finally:
            if bmp:
                _gdi32.DeleteObject(bmp)
            if mem:
                _gdi32.DeleteDC(mem)
            _user32.ReleaseDC(None, screen)


def capture_frame(max_w, quality):
    """One live-view frame: (screen_w, screen_h, image bytes). JPEG through GDI+, or a small PNG if GDI+ is missing."""
    if not IS_WIN:
        return unixdesk.frame(max_w, quality)
    sw, sh, tw, th, buf = _grab_scaled(max_w)
    jpeg = _Jpeg.encode(tw, th, buf, quality)
    if jpeg is not None:
        return sw, sh, jpeg
    pw, ph, small = downscale_bgra(tw, th, buf.raw, 640)
    return sw, sh, encode_png(pw, ph, small)


def act_screenshot(arg):
    """Take a screenshot and save it on this PC. Always saved locally; sending to the phone is a separate step."""
    if arg:
        return Result(False, "usage: screenshot")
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
        if arg not in ("mute", "up", "down") and not (arg.isdigit() and int(arg) <= 100):
            return Result(False, "usage: volume:0-100, volume:up, volume:down or volume:mute")
        if not unixdesk.volume(arg):
            return Result(False, "the volume could not be changed (no sound output?)")
        return Result(True, f"Volume set to {arg}%", value=int(arg)) if arg.isdigit() else Result(True, "Mute toggled" if arg == "mute" else f"Volume {arg} 10%")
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
        w, h = unixdesk.geometry()[2:4]
        try:
            x, y, clamped = resolve_mouse(arg, w, h)
        except ValueError as e:
            return Result(False, str(e))
        unixdesk.move(x, y)
        return Result(True, f"Mouse moved to {x}, {y} of {w}x{h} ({x * 100 / max(1, w - 1):.1f}%, {y * 100 / max(1, h - 1):.1f}%)" + (" - limited to the screen edge" if clamped else ""))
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


DRAG_USAGE = "usage: drag:X,Y>X,Y  (press at the first point, release at the last; more points in between make the path: drag:10%,10%>30%,20%>60%,60%)"
DRAG_MAX_POINTS = 120
DRAG_MAX_S = 2.5                      # a drag never takes longer than this, however long the path is


def parse_drag(arg, w, h):
    """"10%,10%>30%,20%>60%,60%" -> [(x, y), ...] in pixels of a w x h screen. 2 to DRAG_MAX_POINTS points; raises ValueError."""
    toks = [t for t in (arg or "").split(">")]
    if len(toks) < 2 or len(toks) > DRAG_MAX_POINTS or not all(t.strip() for t in toks):
        raise ValueError(DRAG_USAGE)
    try:
        return [resolve_mouse(t, w, h)[:2] for t in toks]
    except ValueError:
        raise ValueError(DRAG_USAGE)


def drag_steps(points, spacing=7.0, max_steps=260):
    """The pointer positions to visit while the button is held: along the polyline, about `spacing` pixels apart."""
    out = [points[0]]
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
    step = max(spacing, total / max_steps) if total else spacing
    for a, b in zip(points, points[1:]):
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(d / step))
        for i in range(1, n + 1):
            out.append((round(a[0] + (b[0] - a[0]) * i / n), round(a[1] + (b[1] - a[1]) * i / n)))
    return out


SCROLL_USAGE = "usage: scroll:up|down|left|right[:<notches 1-50>]"


def act_scroll(arg):
    """Turn the mouse wheel over whatever is under the pointer."""
    way, _, n = (arg or "").strip().partition(":")
    way, n = way.strip().lower(), n.strip() or "3"
    if way not in ("up", "down", "left", "right") or not n.isdigit() or not 1 <= int(n) <= 50:
        return Result(False, SCROLL_USAGE)
    dx, dy = {"up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0)}[way]
    for _ in range(int(n)):
        if IS_WIN:
            _user32.mouse_event(0x0800 if dy else 0x1000, 0, 0, ((dy or dx) * 120) & 0xFFFFFFFF, 0)
        else:
            unixdesk.scroll(dx, dy)
        time.sleep(0.015)
    return Result(True, f"Scrolled {way} {n} notches")


def act_window(arg):
    return Result(*desk.window_command(arg))


def act_app(arg):
    return Result(*desk.app_command(arg))


def act_drag(arg):
    """Press the left button at the first point, move along the path, release at the last point (drag and drop)."""
    if not IS_WIN:
        w, h = unixdesk.geometry()[2:4]
        try:
            pts = parse_drag(arg, w, h)
        except ValueError as e:
            return Result(False, str(e))
        steps = drag_steps(pts)
        unixdesk.drag(steps, min(0.012, DRAG_MAX_S / max(1, len(steps))))
        return Result(True, f"Dragged from {pts[0][0]}, {pts[0][1]} to {pts[-1][0]}, {pts[-1][1]} ({len(pts)} points, screen {w}x{h})")
    with _real_pixels():
        gm = _user32.GetSystemMetrics
        vx, vy, w, h = gm(76), gm(77), gm(78), gm(79)
        try:
            pts = parse_drag(arg, w, h)
        except ValueError as e:
            return Result(False, str(e))
        steps = drag_steps(pts)
        pause = min(0.012, DRAG_MAX_S / max(1, len(steps)))
        put = lambda p: _user32.SetCursorPos(vx + p[0], vy + p[1])
        if not put(steps[0]):
            raise RuntimeError("Windows refused to move the cursor (is a secure prompt open?)")
        time.sleep(0.08)
        _user32.mouse_event(0x0001, 0, 0, 0, 0)               # let the target see the pointer arrive first
        time.sleep(0.04)
        _user32.mouse_event(0x0002, 0, 0, 0, 0)               # left button down
        try:
            time.sleep(0.12)                                  # hold still briefly so the target registers the press
            for p in steps[1:]:
                put(p)
                _user32.mouse_event(0x0001, 0, 0, 0, 0)       # a zero-distance "move" so apps get a mouse-move message for every step
                time.sleep(pause)
            time.sleep(0.12)                                  # settle on the drop point before letting go
        finally:
            _user32.mouse_event(0x0004, 0, 0, 0, 0)           # left button up - ALWAYS, so the button can never stay stuck down
    a, b = pts[0], pts[-1]
    return Result(True, f"Dragged from {a[0]}, {a[1]} to {b[0]}, {b[1]} ({len(pts)} point{'s' if len(pts) != 1 else ''}, screen {w}x{h})")


def _cursor_pos():
    """Current pointer position in the same coordinates as screenshots / mouse:X,Y (top-left of the desktop = 0,0)."""
    if not IS_WIN:
        return unixdesk.position()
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
        unixdesk.click(button, presses)
        return Result(True, ("Double-clicked" if arg == "double" else f"{button.capitalize()}-clicked") + " at %d, %d" % unixdesk.position())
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
    if not IS_WIN:
        t = unixdesk.clip_get()
        return ("ok", t) if t else ("none", None)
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
    if not IS_WIN:
        unixdesk.clip_set(norm_text(text))
        return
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
    if not IS_WIN:
        unixdesk.edit_combo(chr(key).lower())
        return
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
    _key_combo(VK_CONTROL, ord("A"))
    return Result(True, "Select all sent (Ctrl+A) to the focused window")


def act_enter(arg):
    """enter -> press the Enter key in whichever window has focus on the PC."""
    if arg:
        return Result(False, "usage: enter")
    if IS_WIN:
        _tap_key(0x0D)                                     # VK_RETURN
    else:
        unixdesk.combo([], "enter")
    return Result(True, "Enter pressed in the focused window")


def act_copy(arg):
    """copy -> Ctrl+C in the focused window, then report whether the clipboard really changed."""
    if arg:
        return Result(False, "usage: copy")
    if not IS_WIN:                                         # no "the clipboard changed" counter here: report what is on it afterwards
        old = clipboard_get_text()
        _key_combo(VK_CONTROL, ord("C"))
        for _ in range(20):
            time.sleep(0.04)
            text = clipboard_get_text()
            if text != old:
                break
        if text is None:
            return Result(False, "Copy sent, but there is no text on the clipboard")
        return Result(True, f"Copied {len(text)} characters: {shorten(text, 40)}" if text != old else f"Copy sent. The clipboard holds the same text as before: {shorten(text, 40)}")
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
# Typing text key by key (the phone's keyboard "Type on PC"): type:<text>, typeat:<ms>:<text>, typing:stop|status.
# Real key presses (virtual keys with Shift where the PC's keyboard layout needs it; anything else as a Unicode character),
# one after another and in the order received, on a background thread so that typing:stop works at any moment.
# ======================================================================================
def _vk_scan(ch):
    """The key (and whether Shift is needed) that types this character on THIS PC's current keyboard layout, or None."""
    if not IS_WIN:
        return None
    if ord(ch) > 0xFFFF:                                   # emoji and the like need two units: never a single key
        return None
    r = _user32.VkKeyScanW(ch) & 0xFFFF                    # (declared as WCHAR: it wants the character itself, a number raises an error)
    vk, state = r & 0xFF, (r >> 8) & 0xFF
    if vk == 0xFF or state & ~1:                           # not on this layout, or needs Ctrl / Alt / AltGr: send the character itself
        return None
    return vk, bool(state & 1)


def _press_vk(vk, shift):
    if not IS_WIN:                                         # (only Enter and Tab come as keys there, everything else as characters)
        unixdesk.type_char("\n" if vk == 0x0D else "\t")
        return
    if shift:
        _user32.keybd_event(0x10, 0, 0, 0)                 # VK_SHIFT down
    try:
        _user32.keybd_event(vk, 0, 0, 0)
        _user32.keybd_event(vk, 0, 2, 0)
    finally:
        if shift:
            _user32.keybd_event(0x10, 0, 2, 0)


def _press_unicode(ch):
    """A character the layout has no key for (emoji, accents, other alphabets): sent as Unicode key events."""
    if not IS_WIN:
        unixdesk.type_char(ch)
        return
    units = struct.unpack("<%dH" % (len(ch.encode("utf-16-le")) // 2), ch.encode("utf-16-le"))
    for flags in (4, 4 | 2):                               # KEYEVENTF_UNICODE, then the same + KEYEVENTF_KEYUP
        for u in units:
            _send_unicode_unit(u, flags)


if IS_WIN:
    from ctypes import wintypes as _wt

    class _KBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", _wt.WORD), ("wScan", _wt.WORD), ("dwFlags", _wt.DWORD), ("time", _wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", _wt.LONG), ("dy", _wt.LONG), ("mouseData", _wt.DWORD), ("dwFlags", _wt.DWORD), ("time", _wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", _KBDINPUT), ("mi", _MOUSEINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", _wt.DWORD), ("u", _INPUTUNION)]

    _user32.VkKeyScanW.restype = ctypes.c_short
    _user32.VkKeyScanW.argtypes = [_wt.WCHAR]

    def _send_unicode_unit(unit, flags):
        i = _INPUT(1, _INPUTUNION(ki=_KBDINPUT(0, unit, flags, 0, 0)))
        _user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(_INPUT))
else:
    def _send_unicode_unit(unit, flags):
        pass


TYPER = typer.Typer(_vk_scan, _press_vk, _press_unicode)


def _type_delay_default():
    try:
        return max(0, min(typer.MAX_DELAY_MS, int((SwitchState.cfg or {}).get("type_delay_ms", typer.DEFAULT_DELAY_MS))))
    except (TypeError, ValueError):
        return typer.DEFAULT_DELAY_MS


def act_type(arg):
    """type:<text> -> type it into the focused window key by key (not pasted), in order. Speed: the PC's typing delay (Settings)."""
    return Result(*TYPER.submit(arg, _type_delay_default()))


def act_typeat(arg):
    """typeat:<milliseconds between keys>:<text> -> the same, at a speed chosen by the phone (0 = as fast as possible, up to 1000)."""
    ms, sep, text = (arg or "").partition(":")
    if not sep or not ms.strip().isdigit():
        return Result(False, "usage: typeat:<milliseconds between keys, 0-1000>:<text>")
    return Result(*TYPER.submit(text, int(ms)))


def act_typing(arg):
    """typing:stop | typing:status -> stop the typing (clears what is waiting) / how far it is."""
    verb = (arg or "").strip().lower()
    if verb == "stop":
        return Result(*TYPER.stop())
    if verb in ("", "status"):
        return Result(True, TYPER.status())
    return Result(False, "usage: typing:stop or typing:status")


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
    roots = []              # the folders the PC user chose to share (the phone remembers every one it was sent); nothing outside them is ever listed
    root = ""               # the newest of them (what "Send again" resends)

    @classmethod
    def allows(cls, path):
        return any(_fs_inside(path, r) for r in cls.roots)

    @classmethod
    def shared_text(cls):
        return ", ".join(cls.roots) if cls.roots else "none"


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
    if not FsState.roots:
        return fail("no folder has been shared yet - on the PC use Files tab > Choose folder & send")
    if not FsState.allows(path):
        return fail("that folder is outside the folders shared from the PC (" + FsState.shared_text() + ") - on the PC use Files tab > Choose folder & send")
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
# Git from the phone: look at a shared folder's repository, then add + commit + push it with this PC's own git.
#   git:status:<request id>:<folder>
#   git:run:<request id>:<push|commit|pushonly>:<folder>|<commit message>
# The folder must be inside a folder shared on the Files tab (like browsing and extracting). The answer goes back like a folder answer.
# ======================================================================================
class GitState:
    enabled = True          # the "Git from the phone" checkbox


GIT_USAGE = "usage: git:status:<request id>:<folder>  or  git:run:<request id>:<push|commit|pushonly>:<folder>|<message>"


def act_git(arg):
    op, _, rest = (arg or "").partition(":")
    op = op.strip().lower()
    if op == "status":
        req, _, path = rest.partition(":")
        mode, msg = "", ""
    elif op == "run":
        req, _, rest2 = rest.partition(":")
        mode, _, tail = rest2.partition(":")
        path, _, msg = tail.partition("|")
    else:
        return Result(False, GIT_USAGE)
    req, mode, path = req.strip(), mode.strip().lower(), path.strip()
    if not req.isalnum() or len(req) > 32 or not path or (op == "run" and mode not in ("push", "commit", "pushonly")):
        return Result(False, GIT_USAGE)

    def fail(text):
        return Result(False, "Git: " + text, fs=(req, _fs_reply(req, ok=False, op="git" + op, err=text)))

    if not GitState.enabled and not CallState.from_pc:
        return fail("git from the phone is switched off on the PC (see the settings)")
    if len(path) == 2 and path[1] == ":":
        path += "\\"
    if not os.path.isabs(path):
        return fail("use a full folder path")
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return fail("folder not found: " + path)
    if not FsState.allows(path):
        return fail("that folder is outside the folders shared from the PC (" + FsState.shared_text() + ")")
    try:
        if op == "status":
            st = gitops.status(path)
            return Result(True, f"Git status of {path}: {st['total']} changed file(s) on {st['branch'] or '?'}",
                          fs=(req, _fs_reply(req, ok=True, op="gitstatus", path=path, **st)))
        ok, steps = gitops.run(path, mode, msg)
    except gitops.GitError as e:
        return fail(str(e))
    text = "; ".join(steps)
    return Result(ok, f"Git {mode} in {path}: {text}", fs=(req, _fs_reply(req, ok=ok, op="gitrun", path=path, steps=steps, err="" if ok else steps[-1])))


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
    if not FsState.roots:
        return fail("no folder has been shared yet (PC: Files tab > Choose folder & send)")
    zpath = os.path.abspath(zpath)
    if not zpath.lower().endswith(".zip") or not os.path.isfile(zpath):
        return fail("not a .zip file: " + zpath)
    if not FsState.allows(zpath):
        return fail("that zip is outside the folders shared from the PC (" + FsState.shared_text() + ")")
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
SCREEN_COMMANDS = {"screenshot", "scroll", "window", "app", "scope", "mouse", "drag", "click", "select", "copy", "paste", "enter", "keys", "stream"}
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
        return unixdesk.power()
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
        if not IS_WIN:
            unixdesk.awake(on, keep_screen)
            return
        if not on:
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


class LidControl:
    """Keep the laptop running when its lid is closed, by setting the power plan's "when I close the lid" action to "do nothing".

    Uses powercfg (part of Windows, no extra install; changing the plan you are using normally needs no administrator rights).
    The setting the PC had before is remembered and put back when you turn this off or close this app, so a laptop does not stay
    awake in a bag by accident. Needs a laptop: PCs with no lid simply ignore the setting.
    """
    SUB, SETTING = "SUB_BUTTONS", "LIDACTION"          # 0 = do nothing, 1 = sleep, 2 = hibernate, 3 = shut down

    @classmethod
    def _run(cls, *args):
        flags = 0x08000000 if IS_WIN else 0                  # CREATE_NO_WINDOW: no console flashing up
        return subprocess.run(["powercfg", *args], capture_output=True, text=True, timeout=20, creationflags=flags)

    @classmethod
    def read(cls):
        """(on-battery action, plugged-in action) of the current plan, e.g. (1, 1), or None if it cannot be read."""
        try:
            out = cls._run("/query", "SCHEME_CURRENT", cls.SUB, cls.SETTING).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return parse_lid_query(out)

    @classmethod
    def write(cls, ac, dc):
        try:
            a = cls._run("/setacvalueindex", "SCHEME_CURRENT", cls.SUB, cls.SETTING, str(ac))
            b = cls._run("/setdcvalueindex", "SCHEME_CURRENT", cls.SUB, cls.SETTING, str(dc))
            c = cls._run("/setactive", "SCHEME_CURRENT")
            return a.returncode == 0 and b.returncode == 0 and c.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False


def parse_lid_query(text):
    """Read the two hex values out of `powercfg /query` output (works in any language: only the 0x... numbers are used)."""
    vals = re.findall(r":\s*0x([0-9a-fA-F]{8})\s*$", text or "", re.M)
    if len(vals) >= 2:
        return int(vals[-2], 16), int(vals[-1], 16)                # the last two lines are the AC then DC "current setting" values
    return None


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
    arg = (arg or "").strip()
    texts = {"on": "Keep-awake ON: the PC will not go to sleep by itself", "off": "Keep-awake OFF: the PC may sleep again",
             "screen:on": "The screen is kept on too", "screen:off": "The screen may turn off again"}
    if arg in texts:
        ControlState.post("awake", arg)
        return Result(True, texts[arg])
    return Result(False, AWAKE_USAGE)


LID_USAGE = "usage: lid:on (keep running with the lid closed) or lid:off"


def act_lid(arg):
    """lid:on|off"""
    if not IS_WIN:
        return Result(False, "the lid setting is only supported on Windows")
    arg = (arg or "").strip()
    if arg in ("on", "off"):
        ControlState.post("lid", arg)
        return Result(True, "Lid closed: the PC keeps running" if arg == "on" else "Lid closed: the PC sleeps again (normal setting restored)")
    return Result(False, LID_USAGE)


class SwitchState:
    cfg = None                   # the App's settings dict (set at start), for the switches that live only there


# The on/off switches of the phone's permissions (the tick boxes under Settings > "What the phone may do", Control a PC, AI).
# name -> (what it is, function that says whether it is ON now)
SWITCHES = {
    "files":   ("Browse the shared folders", lambda: FsState.enabled),
    "git":     ("Git commit and push", lambda: GitState.enabled),
    "extract": ("Extract zip files", lambda: ExtractState.enabled),
    "zips":    ("Download zip files uploaded from the phone", lambda: ZipState.enabled),
    "fetch":   ("Send files to the phone when it asks", lambda: FetchState.enabled),
    "remote":  ("Live connection from another PC", lambda: bool((SwitchState.cfg or {}).get("allow_rc", True))),
    "ai":      ("Phone may talk to the AI", lambda: AiState.enabled),
    "assistant": ("The AI assistant itself (tab, floating icon, phone AI tab)", lambda: AiState.master),
}
SWITCH_USAGE = "usage: switch:list | switch:<name>:on|off|toggle|status   names: " + ", ".join(SWITCHES) + "  (aliases: folders=files, zip=zips, live=remote)"
SWITCH_ALIASES = {"folders": "files", "fs": "files", "zip": "zips", "live": "remote", "rc": "remote", "extraction": "extract"}


def act_switch(arg):
    """switch:<name>:on|off|toggle|status  and  switch:list - the permission switches, from a command. The tick box is changed by the window thread."""
    parts = (arg or "").strip().lower().split(":")
    if parts == [""] or parts[0] in ("list", "status", "all"):
        return Result(True, "\n".join(f"{n}: {'ON' if g() else 'OFF'} - {label}" for n, (label, g) in SWITCHES.items() if n not in ("ai", "assistant") or AiState.ctl is not None))
    name = SWITCH_ALIASES.get(parts[0], parts[0])
    if name == "run":
        return Result(False, "the 'Run commands' switch can only be changed at the PC (switching it off from the phone would lock the phone out)")
    if name not in SWITCHES or (name in ("ai", "assistant") and AiState.ctl is None):
        return Result(False, SWITCH_USAGE)
    label, getter = SWITCHES[name]
    op = parts[1] if len(parts) > 1 and parts[1] else "status"
    now = bool(getter())
    if op == "status":
        return Result(True, f"{label}: {'ON' if now else 'OFF'}")
    if op not in ("on", "off", "toggle"):
        return Result(False, SWITCH_USAGE)
    want = (not now) if op == "toggle" else op == "on"
    if want == now:
        return Result(True, f"{label}: already {'ON' if now else 'OFF'}")
    ControlState.post("switch", f"{name}:{'on' if want else 'off'}")
    return Result(True, f"{label}: {'ON' if want else 'OFF'}")


class QuickState:
    store = None                 # the App sets this; quick:... looks shortcuts up and changes them here
    changed = None               # the App sets this: redraws the bar and the Quick bar tab (they belong to the window thread)
    last_opened = None           # (kind, target) of the last thing quick:open opened that is not saved, for quick:save


QUICK_USAGE = ("usage: quick:list | quick:run:<id or name> | quick:open:<url|folder|terminal>:<address or folder> (opens it without saving) | "
               "quick:add:<url|folder|terminal>:<address or folder>[|name] (alias: save) | quick:save (saves what quick:open opened last) | "
               "quick:remove:<id or name> | quick:rename:<id or name>|<new name> (empty name = automatic name)")


def _quick_split(rest):
    """'folder:C:\\x|My name' -> ('folder', 'C:\\x', 'My name'); the first word may also be left out for a web address."""
    kind_s, _, tail = rest.partition(":")
    kind = quick.kind_word(kind_s)
    if kind is None:
        tail = rest                                      # no kind word: a web address typed on its own
        kind = "url" if quick.normalize_url(rest.partition("|")[0]) else None
    target, _, name = tail.partition("|")
    return kind, target.strip(), name.strip()


def _quick_checked(kind, target):
    """The (kind, target) after the checks every command goes through, or an error text."""
    if kind == "url":
        url = quick.normalize_url(target)
        return (url, None) if url else (None, "that is not a valid web address (only http and https links are opened)")
    if kind in ("folder", "terminal"):
        why = quick.folder_problem(target, allow_empty=(kind == "terminal"))
        return (target, None) if not why else (None, why)
    return None, QUICK_USAGE


def act_quick(arg):
    """quick:... - everything the Quick bar can do, as commands (see QUICK_USAGE). The first word picks what; the rest keeps its case."""
    store = QuickState.store
    arg = (arg or "")
    verb, _, rest = arg.partition(":")
    verb, rest = verb.strip().lower(), rest.strip()
    if store is None:
        return Result(False, "the Quick bar is not available")

    def changed():
        if QuickState.changed:
            QuickState.changed()

    if verb == "list":
        return Result(True, quick.describe(store.items))
    names_a_target = verb == "open" and bool(quick.kind_word(rest.partition(":")[0]) or quick.normalize_url(rest.partition("|")[0]))
    if verb == "run" or (verb == "open" and not names_a_target):          # open:<name> works like run:<name>
        item, why = quick.resolve(store.items, rest)
        if item is None and rest:
            store.refresh_now()                          # added a moment ago on the phone: fetch the list and look again
            item, why = quick.resolve(store.items, rest)
        if item is None:
            return Result(False, why or "That Quick bar shortcut no longer exists")
        try:
            ok, text = quick.open_item(item)
        except OSError as e:
            return Result(False, f"Could not open it: {e}")
        return Result(ok, text)
    if verb == "open":
        kind, target, _n = _quick_split(rest)
        if kind is None:
            return Result(False, QUICK_USAGE)
        target, why = _quick_checked(kind, target)
        if why:
            return Result(False, why)
        try:
            ok, text = quick.open_item({"kind": kind, "target": target})
        except OSError as e:
            return Result(False, f"Could not open it: {e}")
        if ok:
            QuickState.last_opened = (kind, target)
            saved = quick.same_target(store.items, kind, target)
            text += " (it is saved on the bar)" if saved else " (not saved: quick:save keeps it on the bar)"
        return Result(ok, text)
    if verb in ("add", "save"):
        if verb == "save" and not rest:
            if not QuickState.last_opened:
                return Result(False, "nothing to save: open something with quick:open first, or use quick:save:<kind>:<target>")
            kind, target, name = QuickState.last_opened[0], QuickState.last_opened[1], ""
        else:
            kind, target, name = _quick_split(rest)
            if kind is None:
                return Result(False, QUICK_USAGE)
        target, why = _quick_checked(kind, target)
        if why:
            return Result(False, why)
        old = quick.same_target(store.items, kind, target)
        if old:
            return Result(True, f"already on the Quick bar (id {old['id']})")
        it = store.add(kind, target, name)
        if it is None:
            return Result(False, "could not add it")
        changed()
        return Result(True, f"Added to the Quick bar: id {it['id']} ({kind}: {target})")
    if verb in ("remove", "delete"):
        item, why = quick.resolve(store.items, rest)
        if item is None:
            return Result(False, why)
        store.remove(item["id"])
        changed()
        return Result(True, f"Removed from the Quick bar: {item['target'] or item['kind']} (id {item['id']})")
    if verb == "rename":
        ref, _, new = rest.partition("|")
        item, why = quick.resolve(store.items, ref)
        if item is None:
            return Result(False, why)
        store.rename(item["id"], new.strip())
        changed()
        return Result(True, f"Renamed (id {item['id']})" if new.strip() else f"Name reset to the automatic one (id {item['id']})")
    return Result(False, QUICK_USAGE)


def act_quickbar(arg):
    """quickbar:on|off|toggle - show or hide the Quick bar on this PC."""
    arg = (arg or "").strip()
    if arg in ("on", "off", "toggle"):
        ControlState.post("qbar", arg)
        return Result(True, {"on": "Quick bar shown on the PC", "off": "Quick bar hidden on the PC", "toggle": "Quick bar toggled on the PC"}[arg])
    return Result(False, "usage: quickbar:on, quickbar:off or quickbar:toggle")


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
        _, _, w, h, n = unixdesk.geometry()
        return Result(True, f"{n} monitor(s), desktop {w}x{h}")
    with _real_pixels():
        gm = _user32.GetSystemMetrics
        text = (f"Primary {gm(0)}x{gm(1)}, {gm(80)} monitor(s), "
                f"desktop {gm(78)}x{gm(79)}")
    return Result(True, text)


# ======================================================================================
# v0.14 (1/4) Keyboard shortcuts: keys:<combo>[ <combo> ...]
#   keys:ctrl+shift+t   keys:alt+tab   keys:win+d   keys:ctrl+k ctrl+c (one after the other)   keys:down*5 (repeat)
# Only key presses from the fixed table below; nothing is typed into or run by a shell. Windows itself refuses a few
# combinations from any program (Ctrl+Alt+Del, Win+L), so those cannot be sent.
# ======================================================================================
KEYS_USAGE = "usage: keys:<combo>, e.g. keys:ctrl+shift+t, keys:alt+tab, keys:ctrl+k ctrl+c, keys:down*5"
KEYS_MAX_CHORDS, KEYS_MAX_REPEAT, KEYS_MAX_PRESSES = 10, 50, 100
_MODS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B}
_VK = dict(_MODS)
_VK.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
_VK.update({f"f{n}": 0x6F + n for n in range(1, 25)})
_VK.update({f"num{n}": 0x60 + n for n in range(10)})
_VK.update({
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91, "pause": 0x13, "menu": 0x5D,
    "minus": 0xBD, "equals": 0xBB, "comma": 0xBC, "period": 0xBE, "slash": 0xBF, "backquote": 0xC0, "semicolon": 0xBA,
    "quote": 0xDE, "bracketleft": 0xDB, "bracketright": 0xDD, "backslash": 0xDC,
    "nummultiply": 0x6A, "numadd": 0x6B, "numsubtract": 0x6D, "numdecimal": 0x6E, "numdivide": 0x6F,
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD, "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1,
    "mediastop": 0xB2, "browserback": 0xA6, "browserforward": 0xA7, "browserrefresh": 0xA8,
})
_KEY_ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "cmd": "win", "super": "win", "meta": "win", "windows": "win", "option": "alt",
    "return": "enter", "escape": "esc", "del": "delete", "ins": "insert", "pgup": "pageup", "pgdn": "pagedown",
    "bksp": "backspace", "back": "backspace", "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
    "prtsc": "printscreen", "apps": "menu", "contextmenu": "menu", "spacebar": "space", "plus": "equals",
    "-": "minus", "=": "equals", ",": "comma", ".": "period", "/": "slash", "`": "backquote", ";": "semicolon",
    "'": "quote", "[": "bracketleft", "]": "bracketright", "\\": "backslash", "play": "playpause", "mute": "volumemute",
}
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F, 0x90}
_KEY_LABELS = {"ctrl": "Ctrl", "shift": "Shift", "alt": "Alt", "win": "Win", "esc": "Esc", "pageup": "PgUp", "pagedown": "PgDn",
               "printscreen": "PrtSc", "backspace": "Backspace", "delete": "Del", "insert": "Ins", "minus": "-", "equals": "=",
               "comma": ",", "period": ".", "slash": "/", "backquote": "`", "semicolon": ";", "quote": "'",
               "bracketleft": "[", "bracketright": "]", "backslash": "\\", "left": "\u2190", "right": "\u2192", "up": "\u2191", "down": "\u2193"}


def key_name(token):
    """Canonical key name for what the user typed ("Control", "PgDn", "=" ...), or None if it is not a known key."""
    t = (token or "").strip().lower()
    t = _KEY_ALIASES.get(t, t)
    return t if t in _VK else None


def key_label(name):
    if name in _KEY_LABELS:
        return _KEY_LABELS[name]
    return name.upper() if len(name) <= 3 else name.capitalize()


def parse_keys(text):
    """"ctrl+shift+t alt+tab*2" -> [(["ctrl", "shift"], "t", 1), (["alt"], "tab", 2)]. Raises ValueError with a reason."""
    chords = (text or "").lower().split()
    if not chords:
        raise ValueError(KEYS_USAGE)
    if len(chords) > KEYS_MAX_CHORDS:
        raise ValueError(f"at most {KEYS_MAX_CHORDS} shortcuts in one go")
    out, presses = [], 0
    for chord in chords:
        repeat = 1
        m = re.fullmatch(r"(.+?)\*(\d{1,3})", chord)
        if m:
            chord, repeat = m.group(1), int(m.group(2))
            if not 1 <= repeat <= KEYS_MAX_REPEAT:
                raise ValueError(f"repeat must be 1-{KEYS_MAX_REPEAT}")
        parts = chord.split("+")
        if chord.endswith("++"):                              # "ctrl++" = Ctrl and the +/= key
            parts = parts[:-2] + ["equals"]
        names = [key_name(p) for p in parts]
        if not parts or any(n is None for n in names):
            bad = next((p for p, n in zip(parts, names) if n is None), chord)
            raise ValueError(f"unknown key '{bad}'. {KEYS_USAGE}")
        mods, key = names[:-1], names[-1]
        if any(mn not in _MODS for mn in mods) or len(set(mods)) != len(mods):
            raise ValueError(f"'{chord}': only ctrl, shift, alt and win can be held with another key")
        presses += repeat
        out.append((mods, key, repeat))
    if presses > KEYS_MAX_PRESSES:
        raise ValueError(f"too many key presses at once (max {KEYS_MAX_PRESSES})")
    return out


def combo_label(mods, key, repeat=1):
    return "+".join(key_label(n) for n in list(mods) + [key]) + (f" \u00D7{repeat}" if repeat > 1 else "")


def _key_event(vk, up):
    flags = (0x1 if vk in _EXTENDED else 0) | (0x2 if up else 0)          # KEYEVENTF_EXTENDEDKEY / KEYEVENTF_KEYUP
    _user32.keybd_event(vk, _user32.MapVirtualKeyW(vk, 0) & 0xFF, flags, 0)


def press_combo(mods, key, repeat=1):
    """Hold the modifiers, tap the key (repeat times), release the modifiers - always, even if something goes wrong."""
    held = []
    try:
        for mname in mods:
            _key_event(_MODS[mname], False)
            held.append(_MODS[mname])
            time.sleep(0.012)
        vk = _VK[key]
        for _ in range(repeat):
            _key_event(vk, False)
            time.sleep(0.018)
            _key_event(vk, True)
            time.sleep(0.018)
    finally:
        for v in reversed(held):
            _key_event(v, True)


def act_keys(arg):
    try:
        chords = parse_keys(arg)
    except ValueError as e:
        return Result(False, str(e))
    for i, (mods, key, repeat) in enumerate(chords):
        if i:
            time.sleep(0.06)
        (press_combo if IS_WIN else unixdesk.combo)(mods, key, repeat)
    return Result(True, "Pressed " + ", then ".join(combo_label(*c) for c in chords) + " in the focused window")


# ======================================================================================
# v0.14 (2/4) Saved extract folders managed from the phone:
#   dest:add:<request id>|<folder>     the folder must be INSIDE the shared folder (the phone cannot see anything else)
#   dest:remove:<request id>|<folder>  the folder must be in the saved list
# ======================================================================================
DEST_USAGE = "usage: dest:add:<request id>|<folder> or dest:remove:<request id>|<folder>"
ExtractState.lock = threading.Lock()


def act_dest(arg):
    head, sep, path = (arg or "").partition("|")
    parts = head.strip().split(":")
    if not sep or len(parts) != 2 or parts[0].lower() not in ("add", "remove") or not parts[1].isalnum() or len(parts[1]) > 32:
        return Result(False, DEST_USAGE)
    op, req = parts[0].lower(), parts[1]
    path = path.strip()

    def fail(msg):
        return Result(False, "Saved folders: " + msg, fs=(req, _fs_reply(req, ok=False, op="dest", err=msg)))

    if not ExtractState.enabled and not CallState.from_pc:
        return fail("changing the saved folders from the phone is switched off on the PC (setting: Extract zip files)")
    if not path or len(path) > 600:
        return fail("bad folder path")
    if len(path) == 2 and path[1] == ":":
        path += "\\"
    if not os.path.isabs(path):
        return fail("use a full path such as C:\\Users\\Name")
    path = os.path.normpath(os.path.abspath(path))
    want = os.path.normcase(path)
    with ExtractState.lock:
        have = next((d for d in ExtractState.dirs if os.path.normcase(os.path.abspath(d)) == want), None)
        if op == "add":
            if not FsState.roots:
                return fail("no folder has been shared yet (PC: Files tab > Choose folder & send)")
            if not FsState.allows(path):
                return fail("only folders inside the folders shared from the PC can be added from the phone")
            if not os.path.isdir(path):
                return fail("folder not found: " + path)
            if have:
                text = f"{path} is already a saved folder"
            else:
                ExtractState.dirs.append(path)
                text = f"Added {path} to the saved extract folders"
        else:
            if not have:
                return fail("that folder is not in the saved list")
            ExtractState.dirs.remove(have)
            text = f"Removed {have} from the saved extract folders"
    ControlState.post("dests", None)                                  # window thread: refresh the list, save, tell the phone
    return Result(True, text, fs=(req, _fs_reply(req, ok=True, op="dest", text=text)))


# ======================================================================================
# v0.14 (3/4) Local input lock: while the phone is in control, this PC's own keyboard and mouse do nothing.
# Done with Windows low-level keyboard/mouse hooks (no admin rights needed). Windows marks every key press / mouse
# event made by a program as "injected"; real ones from the physical keyboard and mouse are not. The hooks let injected
# events through (the phone's commands) and swallow physical ones, so there is no gap between commands at all.
#  - A key/button released during the lock that was pressed BEFORE it started passes, so nothing can get stuck;
#    releases of presses that were swallowed are swallowed too (so e.g. a lone Win release cannot open the Start menu).
#  - One secret key combination on the PC (Settings: "Unlock with") switches it off. Ctrl+Alt+Del always works too
#    (Windows never lets a program block it), so nobody can be locked out for good.
#  - Pressing a blocked key shows a small banner saying the PC is being controlled remotely and which key was pressed.
#   lock:on (arm and lock now)  lock:off (disarm and unlock)  lock:idle:<seconds> (unlock after that long without a phone command)
# ======================================================================================
LOCK_USAGE = "usage: lock:on, lock:off, lock:idle:<10-14400 seconds>, lock:hold[:<1-240 minutes>] or lock:free"
LOCK_IDLE_MIN, LOCK_IDLE_MAX, LOCK_IDLE_DEFAULT = 10, 14400, 120
LOCK_HOLD_MAX_MIN = 240          # "lock now" can be set up to 4 hours ahead
UNLOCK_DEFAULT = "ctrl+alt+shift+u"
CONTROL_COMMANDS = {"scroll", "scope", "mouse", "drag", "click", "select", "copy", "paste", "enter", "keys"}      # "the phone is operating this PC"
_NORM_VK = {0xA0: 0x10, 0xA1: 0x10, 0xA2: 0x11, 0xA3: 0x11, 0xA4: 0x12, 0xA5: 0x12, 0x5C: 0x5B}
_VK_NAMES = {v: n for n, v in _VK.items()}
_MOUSE_NAMES = {0x201: "left mouse button", 0x204: "right mouse button", 0x207: "middle mouse button", 0x20B: "side mouse button",
                0x20A: "mouse wheel", 0x20E: "mouse wheel", 0x200: "mouse move", 0x203: "left mouse button", 0x206: "right mouse button"}


def parse_unlock(text):
    """One combination with at least one modifier, e.g. ctrl+alt+shift+u -> (frozenset of modifier VKs, key VK)."""
    chords = parse_keys(text)
    if len(chords) != 1 or chords[0][2] != 1:
        raise ValueError("use one key combination, e.g. ctrl+alt+shift+u")
    mods, key, _ = chords[0]
    if not mods or key in _MODS:
        raise ValueError("hold at least one of ctrl / alt / shift / win with a normal key, e.g. ctrl+alt+shift+u")
    return frozenset(_MODS[m] for m in mods), _VK[key]


class InputLock:
    armed = False           # "lock while the phone is in control" is switched on
    engaged = False         # the hooks are active right now
    idle_s = LOCK_IDLE_DEFAULT
    unlock = (frozenset({0x11, 0x12, 0x10}), ord("U"))
    on_event = None         # set by the app: on_event(kind, data); called from the hook thread (only puts on a queue)
    _guard = threading.Lock()
    _gen = 0                # which hook thread is the current one (a quick release + engage can briefly overlap two)
    _tid = 0
    _procs = ()
    _down = set()           # real keys pressed (and swallowed) while locked
    _buttons = set()        # real mouse buttons pressed (and swallowed) while locked
    _held_before = set()    # keys already held down when the lock started: their (auto-repeat) presses are swallowed, their release passes
    _last_note = 0.0
    _last_move_note = 0.0

    @classmethod
    def engage(cls):
        if not IS_WIN:
            return
        with cls._guard:
            if cls.engaged:
                return
            cls.engaged = True
            cls._down = set()
            cls._buttons = set()
            cls._gen += 1
            gen = cls._gen
        threading.Thread(target=cls._run, args=(gen,), daemon=True).start()

    @classmethod
    def release(cls):
        with cls._guard:
            if not cls.engaged:
                return
            cls.engaged = False
            tid = cls._tid
        if tid:
            _user32.PostThreadMessageW(tid, 0x0012, 0, 0)                 # WM_QUIT: ends the hook thread, which unhooks

    @classmethod
    def _emit(cls, kind, data=None):
        cb = cls.on_event
        if cb:
            try:
                cb(kind, data)
            except Exception:
                pass

    @classmethod
    def _install(cls):
        hmod = _kernel32.GetModuleHandleW(None)
        hooks = [_user32.SetWindowsHookExW(13, cls._procs[0], hmod, 0),      # WH_KEYBOARD_LL
                 _user32.SetWindowsHookExW(14, cls._procs[1], hmod, 0)]      # WH_MOUSE_LL
        return [h for h in hooks if h], all(hooks)

    @classmethod
    def _run(cls, gen):
        msg = wintypes.MSG()
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)              # creates this thread's message queue
        mine = lambda: cls._gen == gen
        with cls._guard:
            if not mine() or not cls.engaged:
                return                                                       # released (or replaced) before it even started
            cls._tid = _kernel32.GetCurrentThreadId()
        cls._procs = (_HOOKPROC(cls._kb), _HOOKPROC(cls._ms))               # kept referenced while the hooks exist
        cls._held_before = {_NORM_VK.get(v, v) for v in range(8, 255) if _user32.GetAsyncKeyState(v) & 0x8000}
        hooks, ok = cls._install()
        if not ok:
            for h in hooks:
                _user32.UnhookWindowsHookEx(h)
            with cls._guard:
                if mine():
                    cls.engaged = False
                    cls._tid = 0
            cls._emit("error", f"Windows refused the keyboard/mouse hook (error {ctypes.get_last_error()})")
            return
        timer = _user32.SetTimer(None, 0, 5000, None)
        cls._emit("engaged")
        try:
            while cls.engaged and mine():
                r = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0 or r == -1:
                    break
                if msg.message == 0x0113:                                    # WM_TIMER: Windows silently drops a hook that was
                    for h in hooks:                                          # ever too slow, so put fresh ones in place now and then
                        _user32.UnhookWindowsHookEx(h)
                    hooks, _ = cls._install()
        finally:
            if timer:
                _user32.KillTimer(None, timer)
            for h in hooks:
                _user32.UnhookWindowsHookEx(h)
            with cls._guard:
                current = mine()
                if current:
                    cls._tid = 0
                    cls.engaged = False
            if current:
                cls._emit("released")

    @classmethod
    def _note(cls, label, move=False):
        now = time.time()
        if move:
            if now - cls._last_move_note < 1.5:
                return
            cls._last_move_note = now
        elif now - cls._last_note < 0.15:
            return
        cls._last_note = now
        cls._emit("blocked", label)

    @staticmethod
    def _kb(code, wparam, lparam):
        cls = InputLock
        try:
            if code == 0:
                k = ctypes.cast(lparam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                if not (k.flags & 0x10):                                     # LLKHF_INJECTED not set = a real key
                    vk = _NORM_VK.get(k.vkCode, k.vkCode)
                    if wparam in (0x100, 0x104):                             # WM_KEYDOWN / WM_SYSKEYDOWN: swallow
                        if vk in cls._held_before:
                            return 1                                         # auto-repeat of a key held before the lock
                        cls._down.add(vk)
                        mods, key = cls.unlock
                        if vk == key and mods <= (cls._down | cls._held_before):
                            cls.armed = False
                            cls.engaged = False
                            _user32.PostThreadMessageW(cls._tid, 0x0012, 0, 0)
                            cls._emit("unlocked")
                        else:
                            name = _VK_NAMES.get(vk)
                            cls._note(key_label(name) if name else f"key {vk}")
                        return 1
                    if vk in cls._held_before:                               # held before the lock: let the release through
                        cls._held_before.discard(vk)
                        return _user32.CallNextHookEx(None, code, wparam, lparam)
                    if vk in cls._down:                                      # its press was swallowed: swallow the release too
                        cls._down.discard(vk)
                        return 1                                             # (released keys pressed before the lock still pass)
        except Exception:
            pass
        return _user32.CallNextHookEx(None, code, wparam, lparam)

    @staticmethod
    def _ms(code, wparam, lparam):
        try:
            if code == 0:
                m = ctypes.cast(lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                if not (m.flags & 0x01):                                     # LLMHF_INJECTED not set = the real mouse
                    up_of = {0x202: 0x201, 0x205: 0x204, 0x208: 0x207, 0x20C: 0x20B}
                    if wparam in up_of:                                      # a release: swallow it only if its press was swallowed
                        if up_of[wparam] in InputLock._buttons:
                            InputLock._buttons.discard(up_of[wparam])
                            return 1
                    else:
                        if wparam in (0x201, 0x204, 0x207, 0x20B):
                            InputLock._buttons.add(wparam)
                        InputLock._note(_MOUSE_NAMES.get(wparam, "mouse"), move=(wparam == 0x200))
                        return 1
        except Exception:
            pass
        return _user32.CallNextHookEx(None, code, wparam, lparam)


def act_lock(arg):
    if not IS_WIN:
        return Result(False, "the input lock is only supported on Windows")
    arg = (arg or "").strip()
    if arg == "on":
        ControlState.post("lock", "on")
        return Result(True, "Local keyboard and mouse: LOCKED while the phone is in control")
    if arg == "off":
        ControlState.post("lock", "off")
        return Result(True, "Local keyboard and mouse: unlocked, and the lock is switched off")
    if arg.startswith("idle:") and arg[5:].isdigit() and LOCK_IDLE_MIN <= int(arg[5:]) <= LOCK_IDLE_MAX:
        ControlState.post("lock", arg)
        return Result(True, f"The lock now ends {int(arg[5:])} s after the last phone command")
    if arg == "hold" or (arg.startswith("hold:") and arg[5:].isdigit() and 1 <= int(arg[5:]) <= LOCK_HOLD_MAX_MIN):
        ControlState.post("lock", arg)
        return Result(True, "Local keyboard and mouse: LOCKED now" + (f" for {int(arg[5:])} min" if ":" in arg else " until unlocked"))
    if arg == "free":
        ControlState.post("lock", "free")
        return Result(True, "Local keyboard and mouse: unlocked (the 'lock now' hold is released)")
    return Result(False, LOCK_USAGE)


class WinInject:
    """Input for the PC-to-PC remote: positions are fractions (0..1) of the whole desktop, keys are Windows virtual-key codes.
    Everything is injected, so the input lock (which only blocks real keys and buttons) lets it through."""
    BUTTONS = {"l": (0x0002, 0x0004), "r": (0x0008, 0x0010), "m": (0x0020, 0x0040)}

    def move(self, fx, fy):
        with _real_pixels():
            gm = _user32.GetSystemMetrics
            vx, vy, w, h = gm(76), gm(77), gm(78), gm(79)
            _user32.SetCursorPos(vx + min(w - 1, int(fx * w)), vy + min(h - 1, int(fy * h)))

    def button(self, b, down):
        d, u = self.BUTTONS[b]
        _user32.mouse_event(d if down else u, 0, 0, 0, 0)

    def wheel(self, dx, dy):
        if dy:
            _user32.mouse_event(0x0800, 0, 0, dy & 0xFFFFFFFF, 0)          # MOUSEEVENTF_WHEEL
        if dx:
            _user32.mouse_event(0x1000, 0, 0, dx & 0xFFFFFFFF, 0)          # MOUSEEVENTF_HWHEEL

    def key(self, vk, scan, extended, down):
        sc = scan or (_user32.MapVirtualKeyW(vk, 0) & 0xFF)
        _user32.keybd_event(vk, sc, (0x1 if extended else 0) | (0 if down else 0x2), 0)


class PosixInject:
    """The same for macOS and Linux. Keys arrive as Windows virtual-key codes and are turned back into key names."""

    def move(self, fx, fy):
        w, h = unixdesk.geometry()[2:4]
        unixdesk.move(min(w - 1, int(fx * w)), min(h - 1, int(fy * h)))

    def button(self, b, down):
        unixdesk.button(b, down)

    def wheel(self, dx, dy):
        unixdesk.scroll(round(dx / 120), round(dy / 120))

    def key(self, vk, scan, extended, down):
        name = _VK_NAMES.get(_NORM_VK.get(vk, vk))
        if name:
            unixdesk.key_event(name, down)


# ======================================================================================
# v0.14 (4/4) Live view, files to the phone, remote cursor, phone name.
#   stream:on[:low|med|high]  stream:off     frames go to Supabase (live_frames); stops by itself when the phone stops looking
#   fetch:<request id>|<file>                 sends ONE file from inside the shared folder to the phone (max 50 MB)
#   cursor:on / cursor:off                    the stylised pointer with a name tag shown while the phone is in control
#   name:<text>                               the name shown on that tag
# ======================================================================================
STREAM_USAGE = "usage: stream:on, stream:on:low|med|high or stream:off"
STREAM_PRESETS = {"low": (640, 40, 0.45), "med": (960, 55, 0.25), "high": (1280, 70, 0.12)}   # max width, JPEG quality, min seconds per frame
STREAM_VIEWER_TIMEOUT_S = 20
FETCH_USAGE = "usage: fetch:<request id>|<file path>"
FETCH_MAX_BYTES = 50 * 1024 * 1024
FETCH_CHUNK = 512 * 1024          # must stay under the 1,000,000-character limit per piece (base64) in supabase/upgrade_v014.sql
NAME_MAX = 24


class StreamState:
    start = None            # set by the app: start(preset) -> text
    stop = None             # set by the app: stop() -> text


class FetchState:
    enabled = True          # the "Send files to the phone" checkbox
    start = None            # set by the app: start(req, path) -> None


def act_stream(arg):
    arg = (arg or "").strip()
    if StreamState.start is None:
        return Result(False, "the live view is not ready yet")
    if arg == "off":
        return Result(True, StreamState.stop())
    if arg == "on" or (arg.startswith("on:") and arg[3:] in STREAM_PRESETS):
        return Result(True, StreamState.start(arg[3:] if arg.startswith("on:") else "med"))
    return Result(False, STREAM_USAGE)


def act_fetch(arg):
    req, sep, path = (arg or "").partition("|")
    req, path = req.strip(), path.strip()
    if not sep or not req.isalnum() or len(req) > 32:
        return Result(False, FETCH_USAGE)

    def fail(msg):
        return Result(False, "Send to phone failed: " + msg, fs=(req, _fs_reply(req, ok=False, op="fetch", err=msg)))

    if not FetchState.enabled and not CallState.from_pc:
        return fail("sending files to the phone is switched off on the PC (see the settings)")
    if not FsState.roots:
        return fail("no folder has been shared yet (PC: Files tab > Choose folder & send)")
    if not path or len(path) > 600 or not os.path.isabs(path):
        return fail("bad file path")
    path = os.path.abspath(path)
    if not FsState.allows(path):
        return fail("that file is outside the folders shared from the PC (" + FsState.shared_text() + ")")
    if not os.path.isfile(path):
        return fail("file not found: " + path)
    size = os.path.getsize(path)
    if size > FETCH_MAX_BYTES:
        return fail(f"the file is {fmt_size(size)}; the limit is {fmt_size(FETCH_MAX_BYTES)}")
    if FetchState.start is None:
        return fail("not ready yet")
    FetchState.start(req, path)
    name = os.path.basename(path)
    return Result(True, f"Sending {name} ({fmt_size(size)}) to the phone...",
                  fs=(req, _fs_reply(req, ok=True, op="fetch", name=name, size=size)))


def act_cursor(arg):
    arg = (arg or "").strip()
    if arg not in ("on", "off"):
        return Result(False, "usage: cursor:on or cursor:off")
    ControlState.post("cursor", arg)
    return Result(True, "Remote cursor " + ("ON (shown while the phone is in control)" if arg == "on" else "OFF"))


def clean_name(text):
    return re.sub(r"[\x00-\x1f\x7f]", "", text or "").strip()[:NAME_MAX]


def act_name(arg):
    name = clean_name(arg)
    ControlState.post("name", name)
    return Result(True, f"The remote cursor now shows the name \"{name}\"" if name else "The remote cursor shows no name")


# ---- the scope: a red aiming point + grid the AI (or the phone) can move around cheaply (logic in scope.py, picture in scopewin.py) ----
def real_screen_size():
    if not IS_WIN:
        return unixdesk.screen_size()
    with _real_pixels():
        return _user32.GetSystemMetrics(78), _user32.GetSystemMetrics(79)


class ScopeState:
    sc = scope.Scope(screen=real_screen_size)          # the app gives it a redraw callback once the window exists


def crop_bgra(w, h, bgra, x0, y0, x1, y1):
    return b"".join(bgra[(y * w + x0) * 4:(y * w + x1) * 4] for y in range(y0, y1))


def upscale_bgra(w, h, bgra, k):
    if k <= 1:
        return bgra
    out = []
    for y in range(h):
        row = bgra[y * w * 4:(y + 1) * w * 4]
        big = b"".join(row[i:i + 4] * k for i in range(0, len(row), 4))
        out.extend([big] * k)
    return b"".join(out)


def scope_zoom(sc, rest, grab=None):
    """A close-up of the screen around the scope's point (native pixels, enlarged if small). Returns a Result with a preview picture."""
    try:
        pct = float(rest.strip().rstrip("%") or 20)
    except ValueError:
        return Result(False, "usage: scope:zoom[:<width in percent of the screen, 5-100>]")
    frac = min(1.0, max(0.05, pct / 100))
    w, h, bgra = (grab or _grab_screen)()
    snap = sc.snapshot()
    cw = max(16, min(w, round(w * frac)))
    ch = max(10, min(h, round(cw * h / w)))
    cx, cy = snap["px"] * (w - 1), snap["py"] * (h - 1)
    x0 = int(min(max(0, cx - cw / 2), w - cw))
    y0 = int(min(max(0, cy - ch / 2), h - ch))
    data = crop_bgra(w, h, bgra, x0, y0, x0 + cw, y0 + ch)
    k = max(1, min(4, -(-640 // cw)))
    png = encode_png(cw * k, ch * k, upscale_bgra(cw, ch, data, k))
    ix, iy = (cx - x0) / cw * 100, (cy - y0) / ch * 100
    return Result(True, f"Close-up of x {x0 / (w - 1) * 100:.1f}-{(x0 + cw) / (w - 1) * 100:.1f}%, y {y0 / (h - 1) * 100:.1f}-{(y0 + ch) / (h - 1) * 100:.1f}% of the screen; "
                        f"the point is at {ix:.0f}%,{iy:.0f}% of this picture.", preview=png, screen=(cw * k, ch * k))


def act_scope(arg):
    """scope:<op>... see scope.HELP. The ops that need the real screen or mouse (zoom, go, click) are handled here."""
    sc = ScopeState.sc
    op, _, rest = (arg or "").strip().partition(":")
    op = op.strip().lower()
    if op == "zoom":
        return scope_zoom(sc, rest)
    if op in ("go", "click"):
        x, y = sc.point_px()
        res = act_mouse(f"{x},{y}")
        if not res.ok or op == "go":
            return Result(res.ok, res.text)
        clicked = act_click(rest.strip() or "left")
        return Result(clicked.ok, f"At the scope point ({x},{y}): {clicked.text}")
    ok, text = sc.run(arg)
    return Result(ok, text)


class AiState:
    ctl = None              # the ai.Controller, set by the app
    pool = None             # the ai.KeyPool (the API keys), set by the app
    enabled = True          # PC setting: may the phone talk to the AI
    master = False          # PC setting: is the AI assistant switched on at all (Settings > AI assistant). Off = no tab, no icon, nothing runs
    memory = None           # the ai.Memory (the AI's notes), set by the app
    pools = {}              # {"reviewer": KeyPool, ...}: the other three models' own keys
    guide = None            # the guide.Guide: the instruction files
    crew = None             # the crew.Crew: the owner's own teammates


def act_aikey(arg):
    """aikey:status | next | use:<name> | on:<name> | off:<name> | reset - which API key the AI uses. Never shows or accepts a key itself."""
    pool = AiState.pool
    if pool is None:
        return Result(False, "The AI assistant is only in PC Pilot (the AI edition)")
    if not AiState.master:
        return Result(False, "The AI assistant is switched off (PC: Settings > AI assistant)")
    if not AiState.enabled and not CallState.from_pc:
        return Result(False, "The AI is switched off for the phone (PC: AI tab)")
    verb, _, rest = (arg or "").strip().partition(":")
    verb, rest = verb.strip().lower(), rest.strip()
    if AiState.crew is not None:                                              # a teammate of the owner goes by its name
        verb = next((m["id"] for m in AiState.crew.members if m["name"].lower() == verb), verb)
    if verb in AiState.pools or (verb == "operator" and AiState.pools):       # aikey:reviewer:next ... = the same for that model's keys
        pool = AiState.pools.get(verb, pool)
        verb, _, rest = rest.partition(":")
        verb, rest = verb.strip().lower(), rest.strip()
    elif verb in ("", "status", "list") and AiState.pools:
        return Result(True, "\n".join(f"{team.LABEL.get(r) or (AiState.crew.get(r) or {}).get('name', r)}:\n{p.summary()}" for r, p in [("operator", pool), *AiState.pools.items()]))
    if verb in ("", "status", "list"):
        return Result(True, pool.summary())
    if verb == "next":
        return Result(*pool.next())
    if verb == "reset":
        return Result(*pool.reset())
    if verb in ("use", "on", "off") and rest:
        return Result(*(pool.use(rest) if verb == "use" else pool.set_on(rest, verb == "on")))
    return Result(False, "usage: aikey:status, aikey:next, aikey:use:<name>, aikey:on:<name>, aikey:off:<name> or aikey:reset (keys are added on the PC only)")


GUIDE_USAGE = "usage: guide:status | guide:show:<operator|reviewer|planner|advocate|recipes|lessons|suggested> | guide:lesson:<text> | guide:update"


def act_guide(arg):
    """guide:... - the AI team's instruction files, from the phone. Never available to the AI itself."""
    g = AiState.guide
    if g is None:
        return Result(False, "The AI assistant is only in PC Pilot (the AI edition)")
    if not AiState.master:
        return Result(False, "The AI assistant is switched off (PC: Settings > AI assistant)")
    if not AiState.enabled and not CallState.from_pc:
        return Result(False, "The AI is switched off for the phone (PC: AI tab)")
    verb, _, rest = (arg or "").strip().partition(":")
    verb, rest = verb.strip().lower(), rest.strip()
    if verb in ("", "status"):
        return Result(True, g.summary())
    if verb == "show" and rest.lower() in (*guide.DEFAULTS, "suggested"):
        return Result(True, g.text(rest.lower()) or "(empty)")
    if verb == "lesson" and rest:
        return Result(*g.add_lesson(rest))
    if verb == "update":
        return Result(*g.update_from_web())
    return Result(False, GUIDE_USAGE)


MEMORY_USAGE = ("usage: memory:list | memory:add:<like|dont|fact>:<note> | memory:forget:<id or words> | memory:clear[:task] | memory:ai:on|off "
                "(whether the AI may save notes by itself). The notes are what the AI keeps in mind between chats.")


def act_memory(arg):
    """memory:... - the AI's notes, from the phone (the AI itself uses remember / forget / think inside its own chat)."""
    mem = AiState.memory
    if mem is None:
        return Result(False, "The AI assistant is only in PC Pilot (the AI edition)")
    verb, _, rest = (arg or "").strip().partition(":")
    verb = verb.strip().lower()
    if verb in ("", "list"):
        return Result(True, mem.listing())
    if verb == "add":
        return Result(*ai.run_memory_command(mem, "remember", rest.strip(), "you"))
    if verb in ("forget", "remove", "delete"):
        return Result(*mem.forget(rest))
    if verb == "clear":
        kind = rest.strip().lower() or None
        if kind and kind not in ai.Memory.KINDS:
            return Result(False, MEMORY_USAGE)
        return Result(True, f"Removed {mem.clear(kind) if kind else mem.clear()} notes")
    if verb == "ai":
        on = rest.strip().lower() in ("on", "yes", "1", "true")
        mem.ai_may_write = on
        return Result(True, "The AI may save notes by itself" if on else "The AI may not save notes by itself (you can still add them)")
    return Result(False, MEMORY_USAGE)


class BackupState:
    app = None                  # the App sets this: collect() -> the backup dict, restore(clean, full) -> text


BACKUP_USAGE = ("usage: backup:save[:file name] | backup:list | backup:load:<file name> (from the backup folder; from the phone it restores only Quick bar shortcuts and AI notes - "
                "shared folders, update projects and settings are restored on the PC: Settings > Backup)")


def backup_folder():
    return os.path.join(CFG_DIR, "backups")


def act_backup(arg):
    """backup:... - save everything you added yourself into a file, list the files, or load one back (merging, never deleting)."""
    app = BackupState.app
    if app is None:
        return Result(False, "backup is not ready yet")
    verb, _, rest = (arg or "").strip().partition(":")
    verb, rest = verb.strip().lower(), rest.strip()
    folder = backup_folder()
    if verb == "save":
        try:
            path = backup.write(folder, app.collect_backup(), rest or None)
        except OSError as e:
            return Result(False, f"Could not save the backup: {e}")
        return Result(True, f"Backup saved: {path}")
    if verb in ("", "list"):
        rows = backup.listing(folder)
        if not rows:
            return Result(True, f"No backups yet in {folder}. backup:save makes one.")
        return Result(True, f"Backups in {folder}:\n" + "\n".join(f"{n}  ({fmt_size(sz)}, {time.strftime('%Y-%m-%d %H:%M', time.localtime(t))})" for n, sz, t in rows[:30]))
    if verb == "load":
        text, err = backup.read(folder, rest)
        if err:
            return Result(False, err)
        obj, err = backup.parse(text)
        if err:
            return Result(False, err)
        clean, skipped = backup.clean(obj)
        return Result(True, app.restore_backup(clean, full=False, skipped=skipped))
    return Result(False, BACKUP_USAGE)


AI_USAGE = "usage: ai:ask:<what the AI should do>, ai:ok, ai:no, ai:stop, ai:new or ai:status"


def act_ai(arg):
    """The phone's way to the AI assistant. The AI itself then gives the PC ordinary commands (see ai.py), never this one."""
    ctl = AiState.ctl
    if ctl is None:
        return Result(False, "The AI assistant is only in PC Pilot (the AI edition)")
    if not AiState.master:
        return Result(False, "The AI assistant is switched off (PC: Settings > AI assistant)")
    if not AiState.enabled and not CallState.from_pc:
        return Result(False, "The AI is switched off for the phone (PC: AI tab)")
    verb, _, rest = (arg or "").partition(":")
    verb = verb.strip().lower()
    if verb == "ask":
        return Result(*ctl.ask(rest))
    if verb in ("ok", "no"):
        return Result(*ctl.answer(verb == "ok"))
    if verb == "stop":
        return Result(*ctl.stop())
    if verb == "new":
        return Result(*ctl.new_chat())
    if verb == "status":
        return Result(True, ctl.status())
    return Result(False, AI_USAGE)


class AutoState:
    mgr = None              # the autoupdate.Updater, set by the app
    changed = staticmethod(lambda: None)    # the app saves the project list and redraws it


def act_autoupdate(arg):
    """autoupdate:status | msg:<text> (oldest waiting) | skip | jmsg:<id>:<text> | jskip:<id> | cancel:<id>
       target:<id>:<project> | auto:<project>:<on|off> | add:<folder>
    Everything the phone can do with the project updates; the PC does the work."""
    mgr = AutoState.mgr
    if mgr is None:
        return Result(False, "automatic project updates are not ready yet")
    op, _, rest = (arg or "").partition(":")
    op = op.strip().lower()
    usage = "usage: autoupdate:status, msg:<text>, skip, jmsg:<id>:<text>, jskip:<id>, cancel:<id>, target:<id>:<project>, auto:<project>:<on|off>, add:<folder>"

    def job_id(text):
        text = text.strip().lstrip("#")
        return int(text) if text.isdigit() else None

    if op == "status":
        live = mgr.active()
        if not live:
            return Result(True, "No project update is running")
        return Result(True, "; ".join(f"#{j.id} {j.zipname}: {j.status}" + (" (needs a commit message)" if j.project is not None and j.message is None else "") for j in live[:6]))
    if op == "msg":
        if not rest.strip():
            return Result(False, "type the commit message after autoupdate:msg:")
        job = mgr.answer_oldest(rest)
        return Result(True, f"Commit message set for {job.zipname}: {job.message}") if job else Result(False, "no update is waiting for a commit message")
    if op == "skip":
        job = mgr.answer_oldest("")
        return Result(True, f"Using the default commit message for {job.zipname}") if job else Result(False, "no update is waiting for a commit message")
    if op == "jmsg":
        sid, _, text = rest.partition(":")
        jid = job_id(sid)
        if jid is None or not text.strip() or not mgr.set_message(jid, text):
            return Result(False, "that update is not waiting for a message")
        return Result(True, f"Commit message set: {mgr.jobs[jid].message}")
    if op == "jskip":
        jid = job_id(rest)
        return Result(True, "Using the default commit message") if jid is not None and mgr.set_message(jid, "") else Result(False, "no such update")
    if op == "cancel":
        jid = job_id(rest)
        if jid is None or jid not in mgr.jobs:
            return Result(False, "no such update")
        mgr.cancel(jid, "cancelled from the phone")
        return Result(True, "Update cancelled")
    if op == "target":
        sid, _, name = rest.partition(":")
        jid = job_id(sid)
        if jid is None:
            return Result(False, usage)
        ok, text = mgr.retarget(jid, name)
        return Result(ok, ("Target set: " if ok else "Could not set the target: ") + text)
    if op == "auto":
        name, _, state = rest.rpartition(":")
        if state.strip().lower() not in ("on", "off"):
            return Result(False, usage)
        p = mgr.find_project(name)
        if p is None:
            return Result(False, "no project called " + name.strip())
        p["auto"] = state.strip().lower() == "on"
        AutoState.changed()
        return Result(True, f"{p['name']}: automatic update is {'ON' if p['auto'] else 'off'}")
    if op == "add":
        path = rest.strip()
        if len(path) == 2 and path[1] == ":":
            path += "\\"
        if not os.path.isabs(path) or not os.path.isdir(path):
            return Result(False, "use the full path of an existing folder")
        path = os.path.abspath(path)
        if not FsState.allows(path):
            return Result(False, "that folder is outside the folders shared from the PC (" + FsState.shared_text() + ")")
        if not os.path.isdir(os.path.join(path, ".git")):
            return Result(False, "that folder is not a git repository (no .git folder)")
        if any(os.path.normcase(q["folder"]) == os.path.normcase(os.path.normpath(path)) for q in mgr.get_projects()):
            return Result(False, "that folder is already a project")
        mgr.get_projects().append(autoupdate.new_project(path))
        AutoState.changed()
        return Result(True, f"Project '{os.path.basename(path)}' added (automatic is off - turn it on to use it)")
    return Result(False, usage)


# name -> handler. Adding a feature = add one function above and one line here; the phone and the GUI both get it.
ACTIONS = {"screenshot": act_screenshot, "volume": act_volume, "mouse": act_mouse, "click": act_click, "display": act_display,
           "select": act_select, "copy": act_copy, "paste": act_paste, "enter": act_enter, "fs": act_fs, "extract": act_extract,
           "overlay": act_overlay, "awake": act_awake, "lid": act_lid, "zip": act_zip, "keys": act_keys, "dest": act_dest, "lock": act_lock,
           "stream": act_stream, "fetch": act_fetch, "cursor": act_cursor, "name": act_name,
           "quick": act_quick, "quickbar": act_quickbar, "switch": act_switch, "drag": act_drag, "git": act_git, "autoupdate": act_autoupdate, "ai": act_ai, "aikey": act_aikey, "memory": act_memory, "backup": act_backup, "type": act_type, "typeat": act_typeat, "typing": act_typing, "scope": act_scope, "scroll": act_scroll, "window": act_window, "app": act_app, "guide": act_guide}
EXACT_ARG = ("paste", "fs", "extract", "dest", "fetch", "name", "git", "autoupdate", "ai", "quick", "memory", "backup", "type", "typeat", "window", "app", "guide")  # (aikey is lower-cased like any other command)       # argument kept EXACTLY as sent (text, paths, a name)


def parse_command(text):
    """Return (name, arg) if the WHOLE message is exactly a known command, else None."""
    head, sep, rest = (text or "").partition(":")
    name = head.strip().lower()
    if name not in ACTIONS:
        return None
    if name in EXACT_ARG:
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


# ---- start with Windows (like Discord): one value under HKCU\...\Run, no admin rights, removed when switched off ----
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = ED["run"]


def autostart_command():
    """What Windows should run at sign-in: this exe (or pythonw + this script) with --minimized."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(pyw):
        exe = pyw                                            # no console window
    return f'"{exe}" "{os.path.abspath(__file__)}" --minimized'


def _autostart_args():
    return [sys.executable, "--minimized"] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(sys.argv[0] or __file__), "--minimized"]


def autostart_get():
    if not IS_WIN:
        return unixdesk.autostart_get(RUN_NAME)
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, RUN_NAME)[0]
    except OSError:
        return None


def autostart_set(on):
    """Returns None on success, or the reason it failed."""
    if not IS_WIN:
        return unixdesk.autostart_set(RUN_NAME, _autostart_args(), on)
    import winreg
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        return None
    except OSError as e:
        return str(e)


class SystemCursor:
    """Hides the normal Windows pointer while the remote cursor is drawn in its place, and puts it back afterwards.

    Windows' own "reload the pointer scheme" call restores it. A small flag file remembers that it was hidden, so if the
    app ever crashes in between, the next start puts the pointer back straight away (signing out also restores it).
    """
    FLAG = os.path.join(CFG_DIR, "pointer_hidden.flag")
    IDS = (32512, 32513, 32514, 32515, 32516, 32642, 32643, 32644, 32645, 32646, 32648, 32649, 32650, 32651)
    hidden = False

    @classmethod
    def hide(cls):
        if cls.hidden or not IS_WIN:
            return
        try:
            os.makedirs(CFG_DIR, exist_ok=True)
            open(cls.FLAG, "w").close()
        except OSError:
            pass
        and_mask = (ctypes.c_ubyte * 128)(*([0xFF] * 128))       # fully transparent 32x32 pointer
        xor_mask = (ctypes.c_ubyte * 128)()
        for ocr in cls.IDS:
            h = _user32.CreateCursor(None, 0, 0, 32, 32, and_mask, xor_mask)
            if h:
                _user32.SetSystemCursor(h, ocr)                  # Windows takes ownership of h
        cls.hidden = True

    @classmethod
    def restore(cls, force=False):
        if not IS_WIN or not (cls.hidden or force):
            return
        _user32.SystemParametersInfoW(0x0057, 0, None, 0)        # SPI_SETCURSORS: reload the user's pointer scheme
        cls.hidden = False
        try:
            os.remove(cls.FLAG)
        except OSError:
            pass

    @classmethod
    def restore_after_crash(cls):
        if os.path.exists(cls.FLAG):
            cls.restore(force=True)


_INSTANCE_MUTEX = None


def open_path(path):
    if IS_WIN:
        os.startfile(path)
    else:
        unixdesk.open_path(path)


def single_instance():
    """True if no other copy of the app runs (two copies would both run every phone command)."""
    global _INSTANCE_MUTEX
    if not IS_WIN:
        return unixdesk.single_instance(CFG_DIR)
    ctypes.set_last_error(0)
    _INSTANCE_MUTEX = _kernel32.CreateMutexW(None, False, "Local\\" + ED["run"] + (".test" if os.environ.get("PCR_CFG_DIR") else "") + ".single-instance")
    return ctypes.get_last_error() != 183                        # ERROR_ALREADY_EXISTS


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


# ======================================================================================
# v0.15: accounts, pairing by QR code, scrolling pages
# ======================================================================================
PAIR_PREFIX = ED["prefix"]          # the long pairing text (and the QR code) start with this
PAIR_MINUTES = 10              # how long one pairing code works (the server enforces the same 10 minutes)
PBKDF2_ITERS = 200_000
PW_MIN = 6
USER_MIN = 2
PAIR_UNLOCK_S = 600            # the Pairing tab locks itself again after this long without use
ROOM_LEN = 40                  # ~200 random bits: this is the secret that keeps one person's PC away from everybody else's


def default_server():
    """(url, key) typed into project_config.py before building, or ("", "")."""
    if os.environ.get("PCR_OFFLINE"):                          # the self-test never talks to the shared server
        return "", ""
    try:
        import project_config as pc
        return str(pc.SUPABASE_URL or "").strip().rstrip("/"), str(pc.SUPABASE_KEY or "").strip()
    except Exception:
        return "", ""


def make_account(user, password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS)
    return {"user": user, "salt": base64.b64encode(salt).decode("ascii"),
            "hash": base64.b64encode(digest).decode("ascii"), "iters": PBKDF2_ITERS}


def check_password(account, password):
    try:
        salt, want, iters = base64.b64decode(account["salt"]), base64.b64decode(account["hash"]), int(account["iters"])
    except (KeyError, TypeError, ValueError):
        return False
    got = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, iters)
    return hmac.compare_digest(got, want)


def password_problem(user, password, again):
    if len(user) < USER_MIN:
        return f"Pick a username of at least {USER_MIN} characters."
    if len(password) < PW_MIN:
        return f"The password needs at least {PW_MIN} characters."
    if password != again:
        return "The two passwords are not the same."
    return ""


def pair_payload(url, key, token, label):
    """The long pairing text. The QR code holds exactly this text, so scanning and pasting do the same thing."""
    raw = json.dumps({"v": 1, "u": url, "k": key, "t": token, "n": label}, separators=(",", ":")).encode("utf-8")
    return PAIR_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def parse_pair_payload(text):
    """Inverse of pair_payload (the phone does the same in Kotlin). Returns a dict, or None if it is not one."""
    text = (text or "").strip()
    if not text.startswith(PAIR_PREFIX):
        return None
    body = text[len(PAIR_PREFIX):]
    try:
        d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode("utf-8"))
        if d.get("v") == 1 and str(d["u"]).startswith("https://") and d["k"] and len(str(d["t"])) >= 22:
            return d
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def qr_rows(text):
    """The QR code as rows of 0/1 modules (no quiet zone), built with the bundled 'segno' library. Raises if the text is too long."""
    import segno
    return [list(r) for r in segno.make(text, error="l", micro=False).matrix]


def draw_qr(canvas, text, size, border=4):
    """Paint a QR code on a tk Canvas: whole-number pixels per module (crisp, scans best), black on white."""
    rows = qr_rows(text)
    n = len(rows)
    px = max(2, size // (n + 2 * border))
    full = (n + 2 * border) * px
    canvas.delete("all")
    canvas.configure(width=full, height=full)
    canvas.create_rectangle(0, 0, full, full, fill="#FFFFFF", outline="")
    for y, row in enumerate(rows):
        x = 0
        while x < n:
            if row[x]:
                x2 = x
                while x2 < n and row[x2]:
                    x2 += 1
                canvas.create_rectangle((x + border) * px, (y + border) * px, (x2 + border) * px, (y + border + 1) * px,
                                        fill="#000000", outline="")
                x = x2
            else:
                x += 1
    return n


class ScrollPage(ttk.Frame):
    """A tab whose content scrolls: mouse wheel, scroll bar (only when needed), and it follows the window width."""

    def __init__(self, master):
        super().__init__(master)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background=PAL["bg"], yscrollincrement=18)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.body = ttk.Frame(self.canvas, padding=(0, 10, 0, 6))
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.body.bind("<Configure>", lambda _e: self._sync())
        self.canvas.bind("<Configure>", self._on_canvas)
        self.bind("<Enter>", lambda _e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda _e: self.unbind_all("<MouseWheel>"))

    def _on_canvas(self, e):
        self.canvas.itemconfigure(self._win, width=e.width)
        self._sync()

    def _sync(self):
        self.canvas.configure(scrollregion=(0, 0, self.body.winfo_reqwidth(), self.body.winfo_reqheight()))

    def _on_scroll(self, lo, hi):
        if float(lo) <= 0.0 and float(hi) >= 1.0:
            self.vsb.grid_remove()                 # everything fits: no scroll bar
        else:
            self.vsb.grid(row=0, column=1, sticky="ns")
        self.vsb.set(lo, hi)

    def _wheel(self, e):
        lo, hi = self.canvas.yview()
        if lo <= 0.0 and hi >= 1.0:
            return
        self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
        self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def to_top(self):
        self.canvas.yview_moveto(0)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{ED['title']} v{APP_VERSION} (build {BUILD})")
        self.geometry("900x940")
        self.minsize(720, 560)
        self.cfg = load_cfg()
        durl, dkey = default_server()
        if durl and dkey and (self.cfg.get("url"), self.cfg.get("key")) != (durl, dkey):
            # The server built into this copy of the app always wins over anything saved earlier. A different server means the old
            # secret key and paired phones belong to somewhere else, so they are dropped rather than carried over.
            for stale in ("room", "phones", "account_unused"):
                self.cfg.pop(stale, None)
            self.cfg["url"], self.cfg["key"] = durl, dkey
            save_cfg(self.cfg)
        if self.cfg.get("url") and self.cfg.get("key") and not self.cfg.get("room"):
            self.cfg["room"] = new_room()
        self.share_clip = bool(self.cfg.get("share_clip", True))   # send copied text to the phone
        GitState.enabled = bool(self.cfg.get("allow_git", True))
        FsState.enabled = bool(self.cfg.get("allow_fs", True))     # folder browsing from the phone
        roots = [r for r in self.cfg.get("fs_roots", []) if isinstance(r, str) and r]
        old_root = str(self.cfg.get("fs_root", "") or "")           # v0.14 kept just one
        if old_root and old_root not in roots:
            roots.append(old_root)
        FsState.roots = roots                                       # the folders chosen on this PC (the phone remembers all of them)
        FsState.root = roots[-1] if roots else ""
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
        self.lid_keep = bool(self.cfg.get("lid_keep", False))
        self.quick_open_req = 0                 # bumped when this PC wants the phone's Quick bar opened too (reported as "qo")
        self.quick_store = quickbar.QuickStore(self.quick_server, rpc, self.cfg, save_cfg, lambda: None)
        QuickState.store = self.quick_store
        BackupState.app = self
        self.after(20000, self.backup_auto)                          # the daily copy, once the quick list had time to sync
        SwitchState.cfg = self.cfg
        QuickState.changed = lambda: self.events.put(("quick", None, None))
        self.quick_bar = quickbar.QuickBar(self, self.quick_store, UI_FONT)
        self.quick_on = bool(self.cfg.get("qbar_on", True))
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
        self.zip_dir = str(self.cfg.get("zip_dir") or os.path.join(os.path.expanduser("~"), "Downloads", f"{APP_NAME} uploads"))
        self.zip_rows, self.zip_seen, self.zip_progress, self.zip_active = [], None, {}, set()
        self.zip_q = queue.Queue()
        self.au_projects = [dict(p) for p in (self.cfg.get("au_projects") or []) if isinstance(p, dict) and p.get("folder")]
        self.au = autoupdate.Updater(lambda: self.au_projects, lambda kind, snap: self.events.put(("autoupd", None, (kind, snap))),
                                     wait_s=lambda: int(self.cfg.get("au_wait", 0) or 0))
        AutoState.mgr = self.au
        AutoState.changed = self._au_changed
        self.au_dialogs = {}
        self.scope_win = scopewin.ScopeWindow(self)
        ScopeState.sc.changed = lambda: self.events.put(("scope", None, None))
        self.float_ai = None
        self.ai_screen = None                                       # (width, height), kept up to date by ai_refresh
        self.ai_png = None                                          # the newest screenshot the AI took (shown on the phone's chat)
        self.ai_pub_ev = threading.Event()
        self.ai_sent = (None, 0)                                    # what the phone already has: (chat version, screenshot number)
        self.ai_memory = ai.Memory(os.path.join(CFG_DIR, "ai_memory.json"))
        self.ai_memory.ai_may_write = bool(self.cfg.get("ai_memory_write", True))
        if ED["ai"]:
            AiState.memory = self.ai_memory
            AiState.master = bool(self.cfg.get("ai_enabled", False))
        self.key_pool = ai.KeyPool(os.path.join(CFG_DIR, "ai_keys.json"), legacy_path=self.AI_KEY_FILE, env_key=os.environ.get("GEMINI_API_KEY", ""),
                                   rpm=int(self.cfg.get("ai_rpm", 8) or 0))
        if ED["ai"]:
            AiState.pool = self.key_pool
        self.guide = guide.Guide(os.path.join(CFG_DIR, "ai_guide"))
        self.role_pools = {r: ai.KeyPool(os.path.join(CFG_DIR, f"ai_keys_{r}.json"), rpm=int(self.cfg.get("ai_rpm", 8) or 0)) for r in team.HELPERS}
        self.crew = crew.Crew(os.path.join(CFG_DIR, "ai_crew.json"))
        for m in self.crew.members:
            self.role_pools[m["id"]] = self.crew_pool(m["id"])
        if ED["ai"]:
            AiState.crew = self.crew
            self.guide.install(APP_VERSION)
            AiState.guide, AiState.pools = self.guide, self.role_pools
        self.ai_log_file = None
        self.ai_ctl = ai.Controller(self.ai_cfg, self.ai_key, self.ai_run_cmd, context=self.ai_context, on_shot=self._ai_on_shot, pool=self.key_pool, memory=self.ai_memory,
                                    guide=self.guide, pools=self.role_pools, on_log=self._ai_log_line, crew=self.crew)
        self.ai_ctl.tr.notify = self.ai_pub_ev.set
        if ED["ai"]:
            AiState.ctl = self.ai_ctl
            self.after(300, self.ai_apply_enabled)                       # the floating AI icon (floatwin.py)
        AiState.enabled = bool(self.cfg.get("ai_phone", True))
        if ED["ai"]:
            threading.Thread(target=self._ai_pub_loop, daemon=True).start()
        self.au_watcher = None
        self.zip_busy, self.zip_err_shown, self.tick_n = False, False, 0
        # v0.14: files to the phone, live view, local input lock, remote cursor, start with Windows
        SystemCursor.restore_after_crash()                          # the pointer was left hidden by a crash: put it back first
        FetchState.enabled = bool(self.cfg.get("allow_fetch", True))
        FetchState.start = self.fetch_request
        StreamState.start, StreamState.stop = self.stream_start, self.stream_stop
        self.stream_thread = self.stream_stop_evt = None
        self.stream_preset, self.stream_frames, self.stream_started = "med", 0, 0.0
        self.send_q = queue.Queue()
        InputLock.armed = bool(self.cfg.get("lock_armed", False))
        try:
            InputLock.idle_s = max(LOCK_IDLE_MIN, min(LOCK_IDLE_MAX, int(self.cfg.get("lock_idle", LOCK_IDLE_DEFAULT))))
        except (TypeError, ValueError):
            InputLock.idle_s = LOCK_IDLE_DEFAULT
        self.unlock_text = str(self.cfg.get("unlock_keys") or UNLOCK_DEFAULT)
        try:
            InputLock.unlock = parse_unlock(self.unlock_text)
        except ValueError:
            self.unlock_text = UNLOCK_DEFAULT
            InputLock.unlock = parse_unlock(UNLOCK_DEFAULT)
        InputLock.on_event = lambda kind, data: self.events.put(("lock", None, (kind, data)))
        self.last_control, self.last_control_label = 0.0, ""       # last phone command that operated the PC (mouse, keys...)
        self.manual_until = None                                   # "lock now": None = off, inf = until unlocked, else the time it ends
        self.rc_host = self.rc_window = self.rc_client = self.rc_client_now = self.rc_target_now = None
        self.rc_engage_req = False
        self.cursor_on = bool(self.cfg.get("cursor_on", True))
        self.cursor_hide_pointer = bool(self.cfg.get("cursor_hide", True))
        self.remote_name = clean_name(self.cfg.get("remote_name", ""))
        self.cursor_win = self.cursor_canvas = self.cursor_hwnd = None
        self.cursor_shown, self.cursor_label_drawn, self.cursor_top_at = False, None, 0.0
        self.banner_win = self.banner_hwnd = self.banner_text = None
        self.banner_job2 = None
        self.lock_unlocked_by_keys = False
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
        threading.Thread(target=self._send_loop, daemon=True).start()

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
        ttk.Label(titles, text=ED["title"], style="Title.TLabel").pack(anchor="w")
        ttk.Label(titles, text=f"v{APP_VERSION}  ·  build {BUILD}", style="Muted.TLabel").pack(anchor="w")
        self.settings_btn = ttk.Button(header, text="⚙  Settings", command=lambda: self.show_page("settings"))
        self.settings_btn.pack(side="right")
        Tooltip(self.settings_btn, "Permissions, server and start-up")
        self.status = ttk.Label(header, text="Not configured", foreground=PAL["err"], style="Status.TLabel")
        self.status.pack(side="right", padx=10)
        self.countdown = ttk.Label(header, text="", style="Alert.TLabel")      # "Click in 3..." banner: only shown while a delayed action counts down
        # small indicators: is the PC online (reaching the server / phone), is it charging. Banner on the right: new zip / download finished.
        info = ttk.Frame(self)
        info.pack(fill="x", padx=16, pady=(0, 6))
        self.online_lbl = ttk.Label(info, text="● Offline", style="Ind.TLabel", foreground=PAL["err"])
        self.online_lbl.pack(side="left", padx=(0, 14))
        Tooltip(self.online_lbl, "Online = this PC can reach the server, so the phone can control it")
        self.power_lbl = ttk.Label(info, text="Power: ...", style="Ind.TLabel", foreground=PAL["muted"])
        self.power_lbl.pack(side="left")
        Tooltip(self.power_lbl, "Charging / plugged in / on battery (this is also what the phone shows)")
        self.banner = ttk.Label(info, text="", style="BannerOk.TLabel")

        # ---- the tabs. Control, Remote, Pairing and Settings scroll when the window is small. ----
        first_run = "autostart" not in self.cfg
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=16, pady=(2, 14))
        self.pages = {}
        self.build_control_page()
        if ED["ai"]:
            self.build_ai_tab()
        self.build_remote_page()
        self.build_rc_page()
        self.build_files_tab()
        self.build_zips_tab()
        self.build_projects_tab()
        self.build_quick_page()
        self.build_mcp_page()
        self.build_pairing_page()
        self.build_settings_page()
        self.build_activity_page()
        self.notebook.bind("<<NotebookTabChanged>>", self.on_tab_changed)

        self.log(f"{APP_NAME} v{APP_VERSION} (build {BUILD})\nFeatures: {FEATURES}\n", "dim")
        self.log(f"Copied-text sharing with the phone: {'ON' if self.share_clip else 'OFF'} (checkbox under the toolbar)\n\n", "dim")
        self.refresh_pairing_label()
        if not self.cfg.get("phones") and not self.cfg.get("account"):
            self.show_page("pairing")       # first run: start on the Pairing tab (it asks for a username and password)
        if IS_WIN:
            ClipState.owner = self.winfo_id()      # a real window must own clipboard data that we set
        self.after(200, self.drain)
        self.after(4000, self.push_dests)
        self.after(POLL_MS, self.tick)
        self.update_online_label()
        KeepAwake.apply(self.awake_on, self.awake_screen)         # restore "prevent sleep" from the last run
        if self.lid_keep:
            threading.Thread(target=self._lid_set, args=(True,), daemon=True).start()   # restore the lid setting from the last run
        if self.awake_on:
            self.log(f"Keep awake: ON (restored from the last run{', screen kept on too' if self.awake_screen else ''})\n", "dim")
        if self.overlay_on:
            self.log(f"Idle overlay: ON (after {self.overlay_delay} s without activity)\n", "dim")
        self.after(1000, self.housekeeping)
        # start with Windows: keep the registry entry pointing at THIS copy (the exe may have been moved or updated)
        if not IS_WIN:
            if not os.environ.get("PCR_CFG_DIR"):
                autostart_set(bool(self.autostart_var.get()))
        elif os.environ.get("PCR_CFG_DIR"):
            pass                                                    # a test copy never touches the start-up entry of the real one
        else:
            if self.autostart_var.get():
                if autostart_get() != autostart_command():
                    err = autostart_set(True)
                    self.log(f"Start with Windows: {'could not be set up (' + err + ')' if err else 'ON'}"
                             + (" - untick it in Settings if you don't want it" if first_run and not err else "") + "\n", "err" if err else "dim")
                self.cfg["autostart"] = True
                if first_run and self.cfg.get("url"):
                    save_cfg(self.cfg)
            elif autostart_get():
                autostart_set(False)
        if InputLock.armed:
            self.log("Local input lock: armed (this PC's keyboard and mouse lock while the phone is in control)\n", "dim")
        self.update_lock_label()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        atexit.register(SystemCursor.restore)
        self.after(300, self.create_overlays)
        self.after(1500, self.au_watch_start)
        self.after(900, self.rc_start)
        self.after(700, self.quick_start)
        self.after(500, self.cursor_tick)
        if "--minimized" in sys.argv:
            self.after(200, self.iconify)                       # started by Windows at sign-in: stay out of the way

    # ---- the pages ----
    def new_page(self, key, title):
        """A scrolling tab; returns the frame its cards go into."""
        pg = ScrollPage(self.notebook)
        self.notebook.add(pg, text=f"  {title}  ")
        self.pages[key] = pg
        return pg.body

    def autowrap(self, lbl):
        """A label that re-wraps its text to its own width, so nothing is ever cut off on the right."""
        lbl.bind("<Configure>", lambda e: lbl.configure(wraplength=max(140, e.width - 4)))
        return lbl

    def note(self, parent, text, pad=(0, 0), indent=0):
        lbl = ttk.Label(parent, text=text, style="CardMuted.TLabel", justify="left")
        lbl.pack(fill="x", padx=(indent, 0), pady=pad)
        return self.autowrap(lbl)

    def option_row(self, parent, var, command, title, desc="", tip=None):
        """A tick box with its explanation underneath (wrapped), instead of one very long line."""
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 8))
        cb = ttk.Checkbutton(row, text=title, variable=var, command=command, style="Card.TCheckbutton")
        cb.pack(anchor="w")
        if tip:
            Tooltip(cb, tip)
        if desc:
            self.note(row, desc, indent=24)
        return row

    def show_page(self, key):
        pg = self.pages.get(key)
        if pg is not None:
            self.notebook.select(pg)
            if hasattr(pg, "to_top"):
                pg.to_top()

    def build_control_page(self):
        p = self.new_page("control", "Control")

        # Screen and sound
        c1 = self.card("Screen and sound", p)
        self.tool_button(c1, "\U0001F4F7  Screenshot", "Take a screenshot now", lambda: self.run_action("screenshot", "PC"), accent=True)
        self.tool_button(c1, "\U0001F5A5  Display info", "Show screen size and scaling", lambda: self.run_action("display:info", "PC"))
        self.tool_button(c1, "\U0001F4C1  Screenshots", "Open the screenshots folder", self.open_shots_folder)
        c1b = ttk.Frame(c1.master, style="Card.TFrame")
        c1b.pack(fill="x", pady=(8, 0))
        self.tool_button(c1b, "\U0001F507  Mute", "Mute / unmute", lambda: self.run_action("volume:mute", "PC"))
        self.vol_var = tk.IntVar(value=self.cfg.get("volume", 50))
        scale = ttk.Scale(c1b, from_=0, to=100, length=220, variable=self.vol_var, command=self.on_volume_drag, style="Card.Horizontal.TScale")
        scale.pack(side="left", padx=(8, 0))
        self.vol_label = ttk.Label(c1b, width=5, anchor="w", text=f"{self.vol_var.get()}%", style="Card.TLabel")
        self.vol_label.pack(side="left", padx=(6, 0))
        scale.bind("<ButtonRelease-1>", self.on_volume_release)
        Tooltip(scale, "Volume (release to apply)")

        # Mouse. X/Y are a percent of the screen, or pixels
        c2 = self.card("Mouse", p)
        self.mx_var, self.my_var, self.munit = tk.StringVar(value="50"), tk.StringVar(value="50"), tk.StringVar(value="%")
        m1 = ttk.Frame(c2, style="Card.TFrame")
        m1.pack(fill="x")
        for lbl, var in (("X", self.mx_var), ("Y", self.my_var)):
            ttk.Label(m1, text=lbl, style="Card.TLabel").pack(side="left", padx=(0, 4))
            entry = ttk.Entry(m1, textvariable=var, width=6)
            entry.pack(side="left", padx=(0, 10))
            entry.bind("<Return>", lambda _e: self.go_mouse())
        unit_btn = ttk.Button(m1, width=3, textvariable=self.munit, command=self.toggle_unit)
        unit_btn.pack(side="left", padx=(0, 6))
        Tooltip(unit_btn, "Click to switch between % of screen and pixels")
        self.tool_button(m1, "Move  ▶", "Move the mouse pointer to X, Y", self.go_mouse, accent=True)
        m2 = ttk.Frame(c2.master, style="Card.TFrame")
        m2.pack(fill="x", pady=(8, 0))
        self.tool_button(m2, "Click", "Left-click at the pointer's position, after a 3 second delay", lambda: self.delayed_click("left"))
        self.tool_button(m2, "Right-click", "Right-click at the pointer's position, after a 3 second delay", lambda: self.delayed_click("right"))
        self.tool_button(m2, "Double-click", "Double-click at the pointer's position, after a 3 second delay", lambda: self.delayed_click("double"))
        self.note(c2.master, "Clicks wait 3 seconds so you can move the pointer onto the target first.", pad=(6, 0))

        # Keyboard and clipboard
        c3 = self.card("Keyboard", p)
        k1 = ttk.Frame(c3, style="Card.TFrame")
        k1.pack(fill="x")
        self.tool_button(k1, "⏎  Enter", "Press Enter in the window you click into, after a 3 second delay",
                         lambda: self.delayed_action("enter", "Enter", "click into the window first"))
        self.tool_button(k1, "Select all", "Ctrl+A in the window you click into, after a 3 second delay",
                         lambda: self.delayed_action("select:all", "Select all (Ctrl+A)", "click into the window first"))
        self.tool_button(k1, "Copy", "Ctrl+C in the window you click into, after a 3 second delay",
                         lambda: self.delayed_action("copy", "Copy (Ctrl+C)", "click into the window first"))
        k2 = ttk.Frame(c3.master, style="Card.TFrame")
        k2.pack(fill="x", pady=(8, 0))
        ttk.Label(k2, text="Shortcut", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.keys_var = tk.StringVar(value=str(self.cfg.get("last_keys", "ctrl+shift+t")))
        keys_entry = ttk.Entry(k2, textvariable=self.keys_var, width=24)
        keys_entry.pack(side="left", padx=(0, 6))
        keys_entry.bind("<Return>", lambda _e: self.press_shortcut())
        Tooltip(keys_entry, "e.g. ctrl+z, ctrl+shift+t, alt+tab, win+d, f5, ctrl+k ctrl+c (one after the other), down*5")
        self.tool_button(k2, "Press", "Press this shortcut in the window you click into, after a 3 second delay", self.press_shortcut)
        self.note(c3.master, "The phone can send any shortcut too (keys:...). Pressing waits 3 seconds so you can click into the target window.", pad=(6, 0))

        # Clipboard
        c3c = self.card("Clipboard", p)
        self.share_var = tk.BooleanVar(value=self.share_clip)
        self.option_row(c3c, self.share_var, self.on_share_toggle, "Share copied text with the phone",
                        "Text you copy on this PC is sent to the phone (never text from password managers).")
        self.tool_button(c3c, "Send clipboard now", "Send the text that is on this PC's clipboard to the phone right now (also a quick test)",
                         self.share_clipboard_now)

    def build_remote_page(self):
        p = self.new_page("remote", "Remote")

        # Local lock
        c = self.card("Lock this PC's keyboard and mouse", p)
        self.manual_var = tk.BooleanVar(value=False)
        self.option_row(c, self.manual_var, self.on_manual_toggle, "Lock this PC now (whether or not anyone is controlling it)",
                        "Nothing typed or clicked here works until the time below is up, you switch this off, or you press your unlock keys. "
                        "Anything sent by a phone or by another PC still works.")
        rm = ttk.Frame(c, style="Card.TFrame")
        rm.pack(fill="x", pady=(0, 10))
        ttk.Label(rm, text="Release after", style="Card.TLabel").pack(side="left")
        self.manual_min_var = tk.StringVar(value=str(self.cfg.get("manual_min", 60)))
        mspin = ttk.Spinbox(rm, from_=0, to=LOCK_HOLD_MAX_MIN, increment=15, width=5, textvariable=self.manual_min_var, command=self.on_manual_min_change)
        mspin.pack(side="left", padx=6)
        mspin.bind("<Return>", self.on_manual_min_change)
        mspin.bind("<FocusOut>", self.on_manual_min_change)
        ttk.Label(rm, text=f"minutes (0 = until unlocked; up to {LOCK_HOLD_MAX_MIN // 60} hours)", style="Card.TLabel").pack(side="left")
        ttk.Separator(c).pack(fill="x", pady=(0, 10))
        self.lock_var = tk.BooleanVar(value=InputLock.armed)
        self.option_row(c, self.lock_var, self.on_lock_toggle, "Also lock automatically while the phone or another PC is controlling this one",
                        "Only the phone's commands work meanwhile, so nobody can use the PC. Ctrl+Alt+Del always works, and so do your unlock keys below.")
        r = ttk.Frame(c, style="Card.TFrame")
        r.pack(fill="x", pady=(0, 6))
        ttk.Label(r, text="Give the PC back after", style="Card.TLabel").pack(side="left")
        self.lock_idle_var = tk.StringVar(value=str(InputLock.idle_s))
        lspin = ttk.Spinbox(r, from_=LOCK_IDLE_MIN, to=LOCK_IDLE_MAX, increment=10, width=5, textvariable=self.lock_idle_var,
                            command=self.on_lock_idle_change)
        lspin.pack(side="left", padx=6)
        lspin.bind("<Return>", self.on_lock_idle_change)
        lspin.bind("<FocusOut>", self.on_lock_idle_change)
        ttk.Label(r, text="seconds without remote commands (up to 14400 = 4 hours)", style="Card.TLabel").pack(side="left")
        r2 = ttk.Frame(c, style="Card.TFrame")
        r2.pack(fill="x", pady=(0, 4))
        ttk.Label(r2, text="Unlock on this PC with", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.unlock_var = tk.StringVar(value=self.unlock_text)
        un_entry = ttk.Entry(r2, textvariable=self.unlock_var, width=20, show="•")
        un_entry.pack(side="left")
        un_entry.bind("<Return>", self.on_unlock_change)
        un_entry.bind("<FocusOut>", self.on_unlock_change)
        Tooltip(un_entry, "Keep this secret: whoever presses it at the PC gets control back. Example: ctrl+alt+shift+u")
        self.unlock_show = False

        def toggle_show():
            self.unlock_show = not self.unlock_show
            un_entry.config(show="" if self.unlock_show else "•")
        ttk.Button(r2, text="Show", width=6, command=toggle_show).pack(side="left", padx=(4, 0))
        self.lock_state_lbl = ttk.Label(c, text="", style="Ind.TLabel")
        self.lock_state_lbl.configure(background=PAL["card"])
        self.lock_state_lbl.pack(anchor="w", pady=(4, 0))

        # Remote cursor
        c = self.card("Remote cursor", p)
        self.cursor_var = tk.BooleanVar(value=self.cursor_on)
        self.option_row(c, self.cursor_var, self.on_cursor_toggle, "Show a remote cursor with a name tag while the phone is in control",
                        "A blue pointer with a tag showing the phone's name and the last command. It also shows in screenshots and the live view.")
        self.cursor_hide_var = tk.BooleanVar(value=self.cursor_hide_pointer)
        self.option_row(c, self.cursor_hide_var, self.on_cursor_toggle, "Hide the normal pointer meanwhile",
                        "The normal Windows pointer is put back as soon as the remote cursor goes away (and if the app ever crashes, at its next start).")

        # Live view
        c = self.card("Live view", p)
        self.live_lbl = ttk.Label(c, text="Live view: off", style="Card.TLabel")
        self.live_lbl.pack(anchor="w")
        self.note(c, "Started from the phone (the Live switch on its Remote screen). Nothing is captured until then, and it stops by itself "
                     "about 20 seconds after the phone stops watching.", pad=(2, 0))

        # Idle overlay
        c4 = self.card("Idle overlay", p)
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
        ttk.Label(r1, text="seconds", style="Card.TLabel").pack(side="left")
        Tooltip(spin, "Seconds of no keyboard/mouse use (and no phone command) before the overlay comes back")
        self.note(c4, "Counted from the last keyboard, mouse or phone activity.", pad=(0, 6), indent=24)
        r2 = ttk.Frame(c4, style="Card.TFrame")
        r2.pack(fill="x")
        ttk.Label(r2, text="Wallpaper:", style="Card.TLabel").pack(side="left", padx=(0, 6))
        self.ov_img_label = ttk.Label(r2, text=os.path.basename(self.overlay_image) if self.overlay_image else "built-in (dark, with a clock)",
                                      style="CardMuted.TLabel")
        self.ov_img_label.pack(side="left", padx=(0, 10))
        r3 = ttk.Frame(c4.master, style="Card.TFrame")
        r3.pack(fill="x", pady=(8, 0))
        self.tool_button(r3, "Choose image...", "Pick a PNG or GIF picture", self.choose_wallpaper)
        self.tool_button(r3, "Use built-in", "Go back to the built-in wallpaper", self.default_wallpaper)
        self.tool_button(r3, "Preview", "Show the overlay in 2 seconds (keep the mouse still; it clears on the next move)", self.preview_overlay)

        # Keep awake
        c6 = self.card("Sleep", p)
        self.aw_var = tk.BooleanVar(value=self.awake_on)
        self.option_row(c6, self.aw_var, self.on_awake_toggle, "Prevent the PC from going to sleep",
                        "Stops Windows' automatic sleep timer. Nothing runs in the background; closing this app ends it.")
        self.aws_var = tk.BooleanVar(value=self.awake_screen)
        self.option_row(c6, self.aws_var, self.on_awake_toggle, "Keep the screen on too",
                        "Otherwise the screen may turn off, and a locked screen cannot be captured.")
        self.lid_var = tk.BooleanVar(value=self.lid_keep)
        self.option_row(c6, self.lid_var, self.on_lid_toggle, "Keep running when the laptop lid is closed",
                        "Changes the power plan's lid action to \"do nothing\" while this app is open, and puts your old setting back when you turn "
                        "this off or close the app. Leave the laptop somewhere with air around it: a closed, running laptop gets hot. "
                        "With the lid closed and no external monitor the screen is off, so screenshots may be black.")

    # ---------------- MCP server (mcpsrv.py) ----------------
    MCP_LEVELS = (("view", "View only", "Clients can look (screenshots, lists, status) but not press, type or change anything."),
                  ("normal", "Normal (asks first)", "Mouse, clicks and keys work; anything that can send, run, copy or change things asks you here first."),
                  ("full", "Full", "Everything the AI assistant could do, without asking. Only for a client you trust."))

    def mcp_token(self):
        if not self.cfg.get("mcp_token"):
            self.cfg["mcp_token"] = secrets.token_urlsafe(32)
            self.save_cfg_now()
        return self.cfg["mcp_token"]

    def mcp_port(self):
        try:
            return max(1024, min(65535, int(self.cfg.get("mcp_port") or 8765)))
        except (TypeError, ValueError):
            return 8765

    def build_mcp_page(self):
        p = self.new_page("mcp", "MCP")
        self.mcp_srv = mcpsrv.Server(self.ai_run_cmd, self.mcp_confirm, lambda: self.cfg.get("mcp_level", "normal"), self.mcp_token, version=APP_VERSION,
                                     status=lambda: f"PC: {self.cfg.get('remote_name') or 'this PC'}", log=lambda m: self.events.put(("mcplog", None, m)), port=self.mcp_port())
        c = self.card("MCP server", p)
        self.note(c, "MCP lets an AI app that supports it (Claude Code, Claude Desktop, Cursor and others) look at this PC and use it with the same commands the phone sends. "
                     "It is off until you switch it on, it only listens on this PC (127.0.0.1, never the network) and every request needs the secret token below.", pad=(0, 6))
        self.mcp_on_var = tk.BooleanVar(value=bool(self.cfg.get("mcp_on", False)))
        self.option_row(c, self.mcp_on_var, self.mcp_toggle, "Turn the MCP server on", "Needs the app to be running. Switch it off here at any time.")
        self.mcp_status_lbl = ttk.Label(c, text="", style="Card.TLabel")
        self.mcp_status_lbl.pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 6))
        ttk.Label(row, text="Port", style="Card.TLabel").pack(side="left")
        self.mcp_port_var = tk.StringVar(value=str(self.mcp_port()))
        ttk.Entry(row, textvariable=self.mcp_port_var, width=7).pack(side="left", padx=(6, 6))
        ttk.Button(row, text="Apply", command=self.mcp_set_port).pack(side="left")

        c = self.card("What a client may do", p)
        cur = self.cfg.get("mcp_level", "normal")
        self.mcp_level_var = tk.StringVar(value=cur if cur in mcpsrv.LEVELS else "normal")
        for key, title, desc in self.MCP_LEVELS:
            r = ttk.Frame(c, style="Card.TFrame")
            r.pack(fill="x", pady=(0, 6))
            ttk.Radiobutton(r, text=title, value=key, variable=self.mcp_level_var, command=self.mcp_set_level, style="Card.TRadiobutton").pack(anchor="w")
            self.note(r, desc, indent=24)
        self.note(c, "The AI keys, the AI's notes and backups can never be reached through MCP, at any level. Every MCP command is written in the Activity log.", pad=(4, 0))

        c = self.card("Connect a client", p)
        self.note(c, "Copy the token and paste it where the client asks for it, or copy a ready-made setting for your client:", pad=(0, 6))
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 6))
        ttk.Label(row, text="Token", style="Card.TLabel").pack(side="left")
        self.mcp_token_var = tk.StringVar(value="•" * 16)
        self.mcp_token_shown = False
        ttk.Entry(row, textvariable=self.mcp_token_var, state="readonly", width=34).pack(side="left", padx=(6, 6))
        ttk.Button(row, text="Show", command=self.mcp_show_token).pack(side="left")
        ttk.Button(row, text="Copy", command=lambda: self.mcp_copy(self.mcp_token())).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="New token", command=self.mcp_new_token).pack(side="left", padx=(6, 0))
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 6))
        ttk.Label(row, text="Client", style="Card.TLabel").pack(side="left")
        self.mcp_client_var = tk.StringVar()
        self.mcp_client_box = ttk.Combobox(row, textvariable=self.mcp_client_var, state="readonly", width=44, values=list(mcpsrv.client_configs(0, "x")))
        self.mcp_client_box.pack(side="left", padx=(6, 6))
        self.mcp_client_box.current(0)
        self.mcp_client_box.bind("<<ComboboxSelected>>", lambda e: self.mcp_show_config())
        ttk.Button(row, text="Copy setting", style="Accent.TButton", command=lambda: self.mcp_copy(self.mcp_config_text())).pack(side="left")
        self.mcp_cfg_txt = tk.Text(c, height=7, wrap="word", font=("Consolas", 9), relief="flat", bg=PAL.get("bg", "#f4f4f4"))
        self.mcp_cfg_txt.pack(fill="x", pady=(0, 4))
        self.mcp_show_config()
        self.note(c, "The setting contains the token (shown masked above, but written out in the copy). Only paste it into a program you trust.")

        c = self.card("What a client gets", p)
        rows = mcpsrv.tool_catalog()
        self.note(c, f"{len(rows)} tools (one per PC command, named pc_<command>, each with its full help), plus pc_command for any command written out; "
                     "resources pc://commands, pc://status and pc://screen; and two ready-made prompts. Full list: docs/MCP.md.", pad=(0, 6))
        tree = ttk.Treeview(c, columns=("tool", "risk", "what"), show="headings", height=8, selectmode="browse")
        for col, title, width, stretch in (("tool", "Tool", 110, False), ("risk", "Class", 60, False), ("what", "What it does", 520, True)):
            tree.heading(col, text=title, anchor="w")
            tree.column(col, width=width, stretch=stretch, anchor="w")
        for name, cmd, usage, tier, help_ in rows:
            tree.insert("", "end", values=(name, tier, help_))
        tree.pack(fill="x")
        self.after(500, self.mcp_boot)

    def mcp_boot(self):
        if self.cfg.get("mcp_on", False):
            self.mcp_apply()
        else:
            self.mcp_refresh_status()

    def mcp_apply(self):
        """Make the server match the switch."""
        want = bool(self.cfg.get("mcp_on", False))
        try:
            if want and not self.mcp_srv.running:
                self.mcp_srv.start(self.mcp_port())
                self.log(f"MCP server listening on 127.0.0.1:{self.mcp_srv.port}\n", "dim")
            elif not want and self.mcp_srv.running:
                self.mcp_srv.stop()
                self.log("MCP server stopped\n", "dim")
        except OSError as e:
            self.cfg["mcp_on"] = False
            self.mcp_on_var.set(False)
            self.save_cfg_now()
            messagebox.showerror(APP_NAME, f"Could not start the MCP server on port {self.mcp_port()}: {e}\n\nPick another port and try again.", parent=self)
        self.mcp_refresh_status()

    def mcp_refresh_status(self):
        if self.mcp_srv.running:
            self.mcp_status_lbl.config(text=f"On: listening on 127.0.0.1:{self.mcp_srv.port}   (address http://127.0.0.1:{self.mcp_srv.port}/mcp)", foreground=PAL["ok"])
        else:
            self.mcp_status_lbl.config(text="Off", foreground=PAL["muted"])
        self.mcp_show_config()

    def mcp_toggle(self):
        self.cfg["mcp_on"] = bool(self.mcp_on_var.get())
        self.save_cfg_now()
        self.mcp_apply()

    def mcp_set_port(self):
        try:
            port = int(self.mcp_port_var.get())
            if not 1024 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror(APP_NAME, "The port must be a number from 1024 to 65535.", parent=self)
            return
        self.cfg["mcp_port"] = port
        self.save_cfg_now()
        if self.mcp_srv.running:
            self.mcp_srv.stop()
        self.mcp_srv.port = port
        self.mcp_apply()

    def mcp_set_level(self):
        self.cfg["mcp_level"] = self.mcp_level_var.get()
        self.save_cfg_now()
        self.log(f"MCP access level: {self.cfg['mcp_level']}\n", "dim")

    def mcp_show_token(self):
        self.mcp_token_shown = not self.mcp_token_shown
        self.mcp_token_var.set(self.mcp_token() if self.mcp_token_shown else "•" * 16)

    def mcp_new_token(self):
        if messagebox.askyesno(APP_NAME, "Make a new token? Every client using the old one stops working until you give it the new one.", parent=self):
            self.cfg["mcp_token"] = secrets.token_urlsafe(32)
            self.save_cfg_now()
            self.mcp_token_shown = False
            self.mcp_token_var.set("•" * 16)
            self.mcp_show_config()

    def mcp_config_text(self):
        return mcpsrv.client_configs(self.mcp_port(), self.mcp_token()).get(self.mcp_client_var.get(), "")

    def mcp_show_config(self):
        if not hasattr(self, "mcp_cfg_txt"):
            return
        masked = mcpsrv.client_configs(self.mcp_port(), "<your token>").get(self.mcp_client_var.get(), "")
        self.mcp_cfg_txt.config(state="normal")
        self.mcp_cfg_txt.delete("1.0", "end")
        self.mcp_cfg_txt.insert("1.0", masked)
        self.mcp_cfg_txt.config(state="disabled")

    def mcp_copy(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.log("Copied to the clipboard (it contains the MCP token: paste it only into the client).\n", "dim")

    def mcp_confirm(self, text, tier):
        """Called from the MCP server's thread: ask the owner on this PC and wait (at most 2 minutes)."""
        box, ev = {}, threading.Event()
        self.events.put(("mcpask", None, (text, box, ev)))
        ev.wait(mcpsrv.CONFIRM_WAIT_S)
        box["gone"] = True
        return bool(box.get("ok"))

    def mcp_ask_dialog(self, text, box, ev):
        win = tk.Toplevel(self)
        win.title(APP_NAME)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        shown = text if len(text) <= 300 else text[:300] + "…"
        ttk.Label(win, text="An MCP client wants to do this on your PC:", font=(UI_FONT, 10, "bold")).pack(padx=16, pady=(14, 4), anchor="w")
        ttk.Label(win, text=shown, wraplength=420, justify="left").pack(padx=16, pady=(0, 10), anchor="w")

        def answer(ok):
            box["ok"] = ok
            ev.set()
            win.destroy()

        row = ttk.Frame(win)
        row.pack(padx=16, pady=(0, 14), anchor="e")
        ttk.Button(row, text="Don't allow", command=lambda: answer(False)).pack(side="left", padx=(0, 8))
        ttk.Button(row, text="Allow once", style="Accent.TButton", command=lambda: answer(True)).pack(side="left")
        win.protocol("WM_DELETE_WINDOW", lambda: answer(False))

        def poll():
            if box.get("gone") and win.winfo_exists():
                win.destroy()
            elif win.winfo_exists():
                win.after(400, poll)
        win.after(400, poll)
        try:
            win.lift()
            win.focus_force()
        except tk.TclError:
            pass

    def build_settings_page(self):
        p = self.new_page("settings", "Settings")

        c = self.card("Server", p)
        url, key = default_server()
        self.url_var = tk.StringVar(value=self.cfg.get("url", ""))
        self.key_var = tk.StringVar(value=self.cfg.get("key", ""))
        if url and key:
            self.note(c, f"This app uses the shared server {url.replace('https://', '')}. There is nothing to set up: "
                         "create your account on the Pairing tab and scan the code with the phone.")
        else:
            self.note(c, "No shared server is built into this copy of the app, so enter the Supabase address and key of the project you want to use. "
                         "(To build one in, fill in pc/project_config.py before building.)", pad=(0, 6))
            ttk.Label(c, text="Supabase URL", style="Card.TLabel").pack(anchor="w")
            ttk.Entry(c, textvariable=self.url_var).pack(fill="x", pady=(2, 6))
            ttk.Label(c, text="Anon / publishable key", style="Card.TLabel").pack(anchor="w")
            ttk.Entry(c, textvariable=self.key_var, show="•").pack(fill="x", pady=(2, 6))
            ttk.Button(c, text="Save server", style="Accent.TButton", command=self.save).pack(anchor="w")

        c = self.card("What the phone may do", p)
        self.run_var = tk.BooleanVar(value=self.cfg.get("run_commands", True))
        self.option_row(c, self.run_var, self.save_run_setting, "Run commands",
                        "Screenshot, live view, volume, mouse, click, keys, select all, copy, paste, overlay, keep-awake, input lock, cursor, display info.")
        self.fs_var = tk.BooleanVar(value=FsState.enabled)
        self.option_row(c, self.fs_var, self.save_fs_setting, "Browse the shared folders",
                        "Folder and file NAMES only, never file contents.")
        self.git_var = tk.BooleanVar(value=GitState.enabled)
        self.option_row(c, self.git_var, self.save_git_setting, "Git commit and push",
                        "Only in the shared folders. Uses this PC's own git and its saved login; never force-pushes.")
        self.extract_var = tk.BooleanVar(value=ExtractState.enabled)
        self.option_row(c, self.extract_var, self.save_extract_setting, "Extract zip files",
                        "Only into the saved folders; existing files are overwritten.")
        self.zip_var = tk.BooleanVar(value=ZipState.enabled)
        self.option_row(c, self.zip_var, self.save_zip_setting, "Download zip files uploaded from the phone",
                        "Saved in the zip folder only; never opened or extracted.")
        self.fetch_var = tk.BooleanVar(value=FetchState.enabled)
        self.option_row(c, self.fetch_var, self.save_fetch_setting, "Send files to the phone when it asks",
                        f"Only from the shared folders, up to {fmt_size(FETCH_MAX_BYTES)}.")

        if ED["ai"]:
            c = self.card("AI assistant", p)
            self.ai_master_var = tk.BooleanVar(value=AiState.master)
            self.option_row(c, self.ai_master_var, self.save_ai_master, "Turn the AI assistant on",
                            "Adds the AI tab, lets the phone's AI tab work and lets the AI use this PC (it asks you first for risky steps). "
                            "Off: the AI is not shown and cannot do anything. The floating AI icon is a separate option in the AI tab.")

        c = self.card("Backup", p)
        self.note(c, "Save the app into one file and load it back if anything is ever lost. A full backup, locked with your password, brings back everything exactly as it was: pairing, API keys, "
                     "AI teammates, instructions, notes and settings. Without a password the file holds what you added yourself, but no pairing, keys or passwords. "
                     f"A copy without the secrets is also saved automatically once a day in {backup_folder()} (the last 7 are kept).", pad=(0, 6))
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(anchor="w")
        ttk.Button(row, text="Save backup…", style="Accent.TButton", command=self.backup_save_dialog).pack(side="left")
        ttk.Button(row, text="Load backup…", command=self.backup_load_dialog).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Open backup folder", command=lambda: (os.makedirs(backup_folder(), exist_ok=True), quick.open_item({"kind": "folder", "target": backup_folder()}))).pack(side="left", padx=(8, 0))

        c = self.card("This PC", p)
        self.autostart_var = tk.BooleanVar(value=bool(self.cfg.get("autostart", True)))
        self.option_row(c, self.autostart_var, self.save_autostart_setting, f"Start {APP_NAME} when {'Windows starts' if IS_WIN else 'I sign in'}",
                        "Opens minimized, like Discord.")

        c = self.card("About", p)
        self.note(c, f"{APP_NAME} v{APP_VERSION} (build {BUILD})\nSettings are kept in {CFG_DIR}")

    def build_activity_page(self):
        frame = ttk.Frame(self.notebook, style="Card.TFrame")
        self.notebook.add(frame, text="  Activity  ")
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
        style.configure("TButton", background="#F3F4F6", foreground=P["text"], padding=(12, 6), relief="flat", borderwidth=1, bordercolor="#D1D5DB")
        style.map("TButton", background=[("pressed", "#D1D5DB"), ("active", "#E5E7EB")], bordercolor=[("active", "#9CA3AF")])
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

    def card(self, title, parent):
        """A white panel with a small heading; returns the frame the controls go into. (Its .master is the panel itself.)"""
        lf = ttk.LabelFrame(parent, text=title, style="Card.TLabelframe", padding=(12, 8))
        lf.pack(fill="x", padx=10, pady=(0, 10))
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

    def log(self, msg, tag=None):
        self.text.config(state="normal")
        self.text.insert("end", msg, tag) if tag else self.text.insert("end", msg)
        self.text.see("end")
        self.text.config(state="disabled")

    def open_shots_folder(self):
        os.makedirs(SHOT_DIR, exist_ok=True)
        try:
            open_path(SHOT_DIR)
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

    # ---- Pairing tab: needs the account password. Makes the one-time QR code / long text that the phone redeems. ----
    # ---- Quick bar ----
    def quick_server(self):
        c = self.cfg
        return (c["url"], c["key"], c["room"]) if c.get("url") and c.get("key") and c.get("room") else None

    def save_cfg_now(self):
        save_cfg(self.cfg)

    # ---------------- backup file (backup.py) ----------------
    def collect_backup(self):
        notes = [{"kind": m["kind"], "text": m["text"]} for m in list(self.ai_memory.items)]
        return backup.make(quick_items=list(self.quick_store.items), projects=list(self.au_projects), fs_roots=list(FsState.roots),
                           extract_dirs=list(ExtractState.dirs), notes=notes, cfg=self.cfg, app=APP_NAME,
                           crew=[dict(m, text=self.guide.text(m["id"])) for m in self.crew.members], stats=self.crew.stats, guide=self.guide.edited())

    def backup_existing(self):
        return {"quick": list(self.quick_store.items), "projects": list(self.au_projects), "fs_roots": list(FsState.roots),
                "extract_dirs": list(ExtractState.dirs), "notes": [{"kind": m["kind"], "text": m["text"]} for m in list(self.ai_memory.items)],
                "crew": list(self.crew.members), "guide": self.guide.edited(), "settings": {k: self.cfg.get(k) for k in backup.SETTINGS}}

    def restore_backup(self, cl, full, skipped=()):
        """Merge a cleaned backup in. full=False (a command from the phone): only Quick bar shortcuts and AI notes, because those grant nothing."""
        ex = self.backup_existing()
        done = []
        added = 0
        for it in backup.merge_quick(ex["quick"], cl.get("quick", [])):
            if self.quick_store.add(it["kind"], it["target"], it["name"]):
                added += 1
        if added:
            done.append(f"{added} Quick bar shortcut(s)")
            if QuickState.changed:
                QuickState.changed()
        n = 0
        for m in backup.merge_notes(ex["notes"], cl.get("notes", [])):
            if self.ai_memory.add(m["kind"], m["text"], by="you")[0]:
                n += 1
        if n:
            done.append(f"{n} AI note(s)")
        if full:
            new = backup.merge_projects(ex["projects"], cl.get("projects", []))
            if new:
                self.au_projects.extend(dict(p) for p in new)
                self.au_save()
                done.append(f"{len(new)} update project(s)")
            roots = backup.merge_folders(ex["fs_roots"], cl.get("fs_roots", []))
            if roots:
                FsState.roots.extend(roots)
                FsState.root = FsState.roots[-1]
                self.cfg["fs_roots"] = list(FsState.roots)
                done.append(f"{len(roots)} shared folder(s)")
            dirs = backup.merge_folders(ex["extract_dirs"], cl.get("extract_dirs", []))
            if dirs:
                ExtractState.dirs.extend(dirs)
                self.cfg["extract_dirs"] = list(ExtractState.dirs)
                done.append(f"{len(dirs)} extract folder(s)")
            back = 0
            for m in backup.merge_crew(ex["crew"], cl.get("crew", [])):
                if self.crew.put(m)[0]:
                    back += 1
                    self.guide.write_member(m["id"], m["text"])
                    self.role_pools[m["id"]] = self.crew_pool(m["id"])
            if back:
                done.append(f"{back} AI teammate(s) (their API keys are only in a full backup)")
            if not self.crew.stats and cl.get("crew_stats"):
                self.crew.record(cl["crew_stats"])
            texts = self.guide.put_back(cl.get("guide", {}))
            if texts:
                done.append("AI instructions (" + ", ".join(texts) + ")")
            st = {k: v for k, v in cl.get("settings", {}).items() if ex["settings"].get(k) != v}
            if "ai_team_models" in st:
                st["ai_team_models"] = {**(self.cfg.get("ai_team_models") or {}), **st["ai_team_models"]}
            if st:
                self.cfg.update(st)
                done.append(f"{len(st)} setting(s) (restart the app to apply them all)")
            if roots or dirs or st:
                self.save_cfg_now()
        text = ("Restored: " + ", ".join(done) + ".") if done else "Nothing new: everything in that backup is already here."
        if not full and (cl.get("projects") or cl.get("fs_roots") or cl.get("extract_dirs") or cl.get("settings") or cl.get("crew") or cl.get("guide")):
            text += " (Shared folders, update projects, AI teammates, instructions and settings are only restored on the PC: Settings > Backup > Load backup.)"
        if skipped:
            text += f" Skipped {len(skipped)} unusable entr{'y' if len(skipped) == 1 else 'ies'}."
        return text

    def ask_password(self, title, text, twice):
        """A small password window. -> the password, "" for "without", or None when it was closed."""
        win, out = tk.Toplevel(self), {"r": None}
        win.title(title)
        win.configure(background=PAL["card"])
        win.transient(self)
        win.resizable(False, False)
        ttk.Label(win, text=text, style="Card.TLabel", wraplength=440, justify="left").pack(padx=18, pady=(16, 8), anchor="w")
        vs = [tk.StringVar(), tk.StringVar()]
        for i, name in enumerate(("Password", "The same password again") if twice else ("Password",)):
            ttk.Label(win, text=name, style="CardMuted.TLabel").pack(padx=18, anchor="w")
            e = ttk.Entry(win, textvariable=vs[i], show="\u2022", width=44)
            e.pack(padx=18, pady=(0, 6), anchor="w")
            if i == 0:
                e.focus_set()
        info = ttk.Label(win, text="", style="CardMuted.TLabel", foreground=PAL["err"])
        info.pack(padx=18, anchor="w")

        def ok(_e=None):
            p = vs[0].get()
            if twice and len(p) < backup.MIN_PASSWORD:
                info.config(text=f"At least {backup.MIN_PASSWORD} characters, please.")
            elif twice and p != vs[1].get():
                info.config(text="The two passwords are not the same.")
            elif p:
                out["r"] = p
                win.destroy()

        def without():
            out["r"] = ""
            win.destroy()
        row = ttk.Frame(win, style="Card.TFrame")
        row.pack(fill="x", padx=18, pady=(8, 16))
        ttk.Button(row, text="Save full backup" if twice else "Restore everything", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(row, text="Without keys and pairing" if twice else "Only add what is missing", command=without).pack(side="right", padx=8)
        win.bind("<Return>", ok)
        win.bind("<Escape>", lambda e: win.destroy())
        win.grab_set()
        self.wait_window(win)
        return out["r"]

    def backup_save_dialog(self):
        pw = self.ask_password("Save a backup", "A FULL backup puts the app back exactly as it is now: phone pairing, all API keys, AI teammates, instructions, notes and every setting. "
                               "Those secrets are locked with a password you choose. Without that password nobody can open them, and it cannot be recovered.", True)
        if pw is None:
            return
        path = filedialog.asksaveasfilename(parent=self, title="Save a backup of what you added", defaultextension=".json",
                                            initialfile=f"pc-remote-backup-{backup.stamp()}.json", filetypes=[("Backup", "*.json")])
        if not path:
            return
        try:
            data = self.collect_backup()
            if pw:
                self.save_cfg_now()
                data["sealed"] = backup.seal(CFG_DIR, pw, ED["cfg"])
            with open(path, "w", encoding="utf-8") as f:
                f.write(backup.dumps(data))
        except (OSError, ValueError) as e:
            messagebox.showerror(APP_NAME, f"Could not save the backup:\n{e}", parent=self)
            return
        if pw:
            messagebox.showinfo(APP_NAME, "Full backup saved.\n\nWith your password it brings back everything: pairing, API keys, AI teammates, instructions, notes and settings.\n"
                                          "Not in it: screenshots, AI task logs and older backups. Keep the file somewhere other than this PC.", parent=self)
            return
        messagebox.showinfo(APP_NAME, "Backup saved.\n\nIt holds your Quick bar shortcuts, update projects, shared and extract folders, AI notes, AI teammates, changed instructions and preferences.\n"
                                      "It does NOT hold pairing keys, API keys or passwords, so it is safe to keep or share.", parent=self)

    def backup_load_dialog(self):
        path = filedialog.askopenfilename(parent=self, title="Load a backup", filetypes=[("Backup", "*.json"), ("All files", "*.*")])
        if not path:
            return
        try:
            if os.path.getsize(path) > backup.MAX_BYTES:
                raise OSError("that file is too big to be a backup")
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeError) as e:
            messagebox.showerror(APP_NAME, f"Could not read that file:\n{e}", parent=self)
            return
        obj, err = backup.parse(text)
        if err:
            messagebox.showerror(APP_NAME, err, parent=self)
            return
        if isinstance(obj.get("sealed"), dict) and self.backup_load_full(obj["sealed"]):
            return
        cl, skipped = backup.clean(obj)
        line, counts, st = backup.preview(cl, self.backup_existing())
        if not any(counts.values()) and not st:
            messagebox.showinfo(APP_NAME, "Nothing new: everything in that backup is already here.", parent=self)
            return
        if messagebox.askyesno(APP_NAME, f"{line}\n\nThings you already have are kept; nothing is deleted. Add them?", parent=self):
            messagebox.showinfo(APP_NAME, self.restore_backup(cl, full=True, skipped=skipped), parent=self)

    def backup_load_full(self, part):
        """The locked part of a full backup. -> False when the owner only wants to add what is missing (the normal way)."""
        text = "This is a FULL backup. With its password it puts the app back exactly as it was then."
        while True:
            pw = self.ask_password("Load a backup", text, False)
            if pw is None:
                return True
            if not pw:
                return False
            files, err = backup.unseal(part, pw, ED["cfg"])
            if files is not None:
                break
            text = "That did not work: " + err + "."
        if not messagebox.askyesno(APP_NAME, "Replace everything in this app with the backup?\n\nPairing, API keys, AI teammates, notes and all settings become what they were in the backup. "
                                             f"What you have now is copied to the folder {backup.BEFORE} first.\n\nThe app closes now. Start it again and everything is back.", parent=self):
            return True
        try:
            backup.stage(CFG_DIR, files)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not prepare the restore, nothing was changed:\n{e}", parent=self)
            return True
        self.on_close()
        return True

    def backup_auto(self):
        """Once a day (and only when something changed) a copy goes into the backup folder; the last 7 are kept."""
        try:
            backup.auto_backup(backup_folder(), self.collect_backup())
        except Exception:
            pass

    def quick_start(self):
        self.quick_store.sync(force=True, done=lambda: self.events.put(("quick", None, None)))
        if self.quick_on:
            self.quick_bar.show()

    def set_quickbar(self, on, note=True):
        """Show or completely hide the floating bar on this PC (the phone's own bar is separate)."""
        self.quick_on = bool(on)
        self.cfg["qbar_on"] = self.quick_on
        save_cfg(self.cfg)
        if self.quick_on:
            self.quick_bar.show()
        else:
            self.quick_bar.hide()
        if hasattr(self, "qbar_var"):
            self.qbar_var.set(self.quick_on)
        self.hb_force = True
        if note:
            self.log(f"[{datetime.now():%H:%M:%S}] Quick bar on this PC: {'shown' if self.quick_on else 'hidden'}\n", "dim")

    def quick_open_both(self):
        """The 'open' button: this PC's bar, and ask the phone to open its own too."""
        self.set_quickbar(True)
        self.quick_open_req += 1
        self.hb_force = True

    def quick_add(self, kind, target, name=""):
        it = self.quick_store.add(kind, target, name)
        if it is None:
            self.log("Quick bar: nothing added (not a valid web address, or it is already saved)\n", "err") if kind == "url" else None
        self.quick_bar.redraw()
        self.refresh_quick_tab()
        return it

    def quick_add_clipboard(self):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            text = ""
        self.quick_add("url", text.strip())

    def quick_add_folder(self):
        d = filedialog.askdirectory(parent=self, title="Folder for the Quick bar")
        if d:
            self.quick_add("folder", os.path.normpath(d))

    def quick_add_terminal(self):
        d = filedialog.askdirectory(parent=self, title="Folder to open the terminal in (Cancel = your home folder)")
        self.quick_add("terminal", os.path.normpath(d) if d else "")

    def build_quick_page(self):
        body = self.new_page("quick", "Quick bar")
        c = self.card("Quick bar", body)
        self.note(c, "A floating button for your most-used links, folders and terminals. Hover over it to see the groups, click a group "
                     "to see its shortcuts. The phone has the same bar and the same shortcuts.", pad=(0, 6))
        self.qbar_var = tk.BooleanVar(value=self.quick_on)
        self.option_row(c, self.qbar_var, lambda: self.set_quickbar(bool(self.qbar_var.get())), "Show the bar on this PC",
                        "Hiding it here does not touch the phone's bar. You can bring it back here at any time.")
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 4))
        b = ttk.Button(row, text="Open the Quick bar (PC and phone)", style="Accent.TButton", command=self.quick_open_both)
        b.pack(side="left")
        Tooltip(b, "Shows the bar here and asks the phone to open its bar too (the phone app must be open).")

        a = self.card("Add a shortcut", body)
        self.quick_link_var = tk.StringVar()
        r1 = ttk.Frame(a, style="Card.TFrame")
        r1.pack(fill="x", pady=(0, 6))
        e = ttk.Entry(r1, textvariable=self.quick_link_var)
        e.pack(side="left", fill="x", expand=True, padx=(0, 6))
        e.bind("<Return>", lambda _e: self.quick_add_typed())
        ttk.Button(r1, text="Add link", command=self.quick_add_typed).pack(side="left", padx=(0, 6))
        ttk.Button(r1, text="Add the link I copied", command=self.quick_add_clipboard).pack(side="left")
        r2 = ttk.Frame(a, style="Card.TFrame")
        r2.pack(fill="x")
        ttk.Button(r2, text="Add a folder\u2026", command=self.quick_add_folder).pack(side="left", padx=(0, 6))
        ttk.Button(r2, text="Add a terminal\u2026", command=self.quick_add_terminal).pack(side="left")
        self.note(a, "Names are chosen automatically from the web address. Rename one and that name stays; the others keep adjusting.", pad=(8, 0))

        s = self.card("Your shortcuts", body)
        self.quick_tree = ttk.Treeview(s, show="tree", height=10, selectmode="browse")
        self.quick_tree.pack(fill="x", pady=(0, 6))
        self.quick_tree.bind("<Double-1>", lambda _e: self.quick_tree_open())
        r3 = ttk.Frame(s, style="Card.TFrame")
        r3.pack(fill="x")
        for text, cmd in (("Open", self.quick_tree_open), ("Rename\u2026", self.quick_tree_rename),
                          ("Automatic name", self.quick_tree_reset), ("Remove", self.quick_tree_remove)):
            ttk.Button(r3, text=text, command=cmd).pack(side="left", padx=(0, 6))
        self.quick_ids = {}
        self.refresh_quick_tab()

    def quick_add_typed(self):
        if self.quick_add("url", self.quick_link_var.get()):
            self.quick_link_var.set("")

    def refresh_quick_tab(self):
        if not hasattr(self, "quick_tree"):
            return
        tree = self.quick_tree
        for n in tree.get_children():
            tree.delete(n)
        self.quick_ids = {}
        for g in self.quick_store.view():
            parent = tree.insert("", "end", text=f"{g['title']}  ({len(g['items'])})", open=True)
            for it in g["items"]:
                label = it["name"] + ("" if not it["custom"] else "  (your name)")
                self.quick_ids[tree.insert(parent, "end", text=label)] = it["id"]

    def _quick_selected(self):
        sel = self.quick_tree.selection()
        return self.quick_ids.get(sel[0]) if sel else None

    def quick_tree_open(self):
        i = self._quick_selected()
        it = quick.find_item(self.quick_store.items, i) if i else None
        if it:
            ok, text = quick.open_item(it)
            if not ok:
                self.log(f"Quick bar: {text}\n", "err")

    def quick_tree_rename(self):
        i = self._quick_selected()
        if i:
            self.quick_bar.rename(i)

    def quick_tree_reset(self):
        i = self._quick_selected()
        if i:
            self.quick_store.rename(i, "")
            self.quick_bar.redraw()
            self.refresh_quick_tab()

    def quick_tree_remove(self):
        i = self._quick_selected()
        if i:
            self.quick_store.remove(i)
            self.quick_bar.redraw()
            self.refresh_quick_tab()

    def build_pairing_page(self):
        body = self.new_page("pairing", "Pairing")
        self.pair_unlocked = False
        self.pair_unlocked_at = 0.0
        self.pair_fail, self.pair_block_until = 0, 0.0
        self.pair_gen, self.pair_token, self.pair_exp, self.pair_text = 0, None, 0.0, ""
        self.pair_gate = ttk.Frame(body)
        self.pair_main = ttk.Frame(body)
        self.gate_user, self.gate_pw, self.gate_pw2 = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.gate_msg = None
        self._build_pair_main()
        self.render_pair_gate()
        self.pair_gate.pack(fill="x")

    def render_pair_gate(self):
        for w in self.pair_gate.winfo_children():
            w.destroy()
        acct = self.cfg.get("account")
        self.gate_pw.set("")
        self.gate_pw2.set("")
        if not acct:
            c = self.card("Create your account", self.pair_gate)
            self.note(c, "Pick a username and a password. They protect this Pairing tab (and the Pairing section of the phone app), so only you "
                         "can make or scan pairing codes. They stay on this PC: nothing is sent to the server.", pad=(0, 8))
            self.gate_user.set(self.gate_user.get() or clean_name(os.environ.get("USERNAME", "")))
            ttk.Label(c, text="Username", style="Card.TLabel").pack(anchor="w")
            ttk.Entry(c, textvariable=self.gate_user).pack(fill="x", pady=(2, 6))
            ttk.Label(c, text=f"Password (at least {PW_MIN} characters)", style="Card.TLabel").pack(anchor="w")
            e1 = ttk.Entry(c, textvariable=self.gate_pw, show="•")
            e1.pack(fill="x", pady=(2, 6))
            ttk.Label(c, text="Password again", style="Card.TLabel").pack(anchor="w")
            e2 = ttk.Entry(c, textvariable=self.gate_pw2, show="•")
            e2.pack(fill="x", pady=(2, 6))
            e2.bind("<Return>", lambda _e: self.pair_create_account())
            self.gate_msg = ttk.Label(c, text="", style="Card.TLabel", foreground=PAL["err"], justify="left")
            self.gate_msg.pack(fill="x")
            self.autowrap(self.gate_msg)
            ttk.Button(c, text="Create account", style="Accent.TButton", command=self.pair_create_account).pack(anchor="w", pady=(6, 0))
        else:
            c = self.card("Sign in to pair a phone", self.pair_gate)
            self.note(c, f"Account: {acct.get('user', '')}. Enter your password to make a pairing code.", pad=(0, 8))
            ttk.Label(c, text="Password", style="Card.TLabel").pack(anchor="w")
            e1 = ttk.Entry(c, textvariable=self.gate_pw, show="•")
            e1.pack(fill="x", pady=(2, 6))
            e1.bind("<Return>", lambda _e: self.pair_try_unlock())
            self.gate_msg = ttk.Label(c, text="", style="Card.TLabel", foreground=PAL["err"], justify="left")
            self.gate_msg.pack(fill="x")
            self.autowrap(self.gate_msg)
            row = ttk.Frame(c, style="Card.TFrame")
            row.pack(fill="x", pady=(6, 0))
            ttk.Button(row, text="Unlock", style="Accent.TButton", command=self.pair_try_unlock).pack(side="left")
            ttk.Button(row, text="Forgot password...", command=self.pair_forgot).pack(side="left", padx=8)

    def pair_create_account(self):
        user = clean_name(self.gate_user.get())
        problem = password_problem(user, self.gate_pw.get(), self.gate_pw2.get())
        if problem:
            self.gate_msg.config(text=problem)
            return
        self.cfg["account"] = make_account(user, self.gate_pw.get())
        if not self.cfg.get("remote_name"):
            self.cfg["remote_name"] = self.remote_name = user          # the name tag of the remote cursor
        save_cfg(self.cfg)
        self.pair_unlock()

    def pair_try_unlock(self):
        acct = self.cfg.get("account") or {}
        wait = self.pair_block_until - time.time()
        if wait > 0:
            self.gate_msg.config(text=f"Too many wrong passwords. Try again in {int(wait) + 1} seconds.")
            return
        if check_password(acct, self.gate_pw.get()):
            self.pair_fail = 0
            self.pair_unlock()
            return
        self.pair_fail += 1
        if self.pair_fail >= 5:
            self.pair_block_until = time.time() + 30 * (self.pair_fail - 4)
            self.gate_msg.config(text="Wrong password. Wait a little before trying again.")
        else:
            self.gate_msg.config(text="Wrong password.")
        self.gate_pw.set("")

    def pair_forgot(self):
        if not messagebox.askyesno(APP_NAME, "There is no way to recover a forgotten password.\n\nYou can start again: this removes the account AND "
                                   "makes a new secret key, so every phone paired so far stops working until it is paired again.\n\nContinue?"):
            return
        self.cfg.pop("account", None)
        self.cfg.pop("phones", None)
        self.new_key()
        self.render_pair_gate()

    def pair_unlock(self):
        self.pair_unlocked, self.pair_unlocked_at = True, time.time()
        self.pair_gate.pack_forget()
        self.refresh_pairing_label()
        self.pair_main.pack(fill="x")
        self.pages["pairing"].to_top()

    def pair_lock(self):
        self.pair_cancel()
        self.pair_unlocked = False
        self.pair_main.pack_forget()
        self.render_pair_gate()
        self.pair_gate.pack(fill="x")

    def on_tab_changed(self, _e=None):
        if self.pair_unlocked and self.notebook.select() != str(self.pages["pairing"]):
            self.pair_lock()                                              # leaving the tab locks it again

    def _build_pair_main(self):
        m = self.pair_main
        c = self.card("Pair a phone", m)
        self.note(c, "On the phone: open Pairing, sign in, tap \"Scan code\" and point the camera at the code below. "
                     "The code works once and only for 10 minutes. You can also copy the long text and paste it on the phone.", pad=(0, 8))
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x")
        self.pair_btn = ttk.Button(row, text="Create pairing code", style="Accent.TButton", command=self.pair_create)
        self.pair_btn.pack(side="left")
        self.pair_cancel_btn = ttk.Button(row, text="Cancel", command=self.pair_cancel)
        self.qr_box = ttk.Frame(c, style="Card.TFrame")
        self.qr_canvas = tk.Canvas(self.qr_box, width=10, height=10, highlightthickness=1, highlightbackground=PAL["line"], background="#FFFFFF")
        self.qr_canvas.pack(pady=(10, 6))
        self.pair_status = ttk.Label(self.qr_box, text="", style="Card.TLabel", justify="left")
        self.pair_status.pack(fill="x")
        self.autowrap(self.pair_status)
        self.pair_text_var = tk.StringVar()
        trow = ttk.Frame(self.qr_box, style="Card.TFrame")
        trow.pack(fill="x", pady=(6, 0))
        ttk.Entry(trow, textvariable=self.pair_text_var, state="readonly").pack(side="left", fill="x", expand=True)
        ttk.Button(trow, text="Copy long text", command=self.copy_pair_text).pack(side="left", padx=(6, 0))

        c = self.card("This PC's connection", m)
        self.pair_info = ttk.Label(c, text="", style="Card.TLabel", justify="left")
        self.pair_info.pack(fill="x")
        self.autowrap(self.pair_info)
        self.pair_phones = ttk.Label(c, text="", style="CardMuted.TLabel", justify="left")
        self.pair_phones.pack(fill="x", pady=(6, 0))
        self.autowrap(self.pair_phones)
        row = ttk.Frame(c.master, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="New secret key (disconnects all phones)", command=self.regenerate).pack(side="left")

        c = self.card("Account", m)
        self.pair_user = ttk.Label(c, text="", style="Card.TLabel")
        self.pair_user.pack(anchor="w")
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Change password", command=self.pair_change_password).pack(side="left")
        ttk.Button(row, text="Lock now", command=self.pair_lock).pack(side="left", padx=8)


    def refresh_pairing_label(self):
        """Update the Pairing tab's connection card."""
        if not hasattr(self, "pair_info"):
            return
        acct = self.cfg.get("account") or {}
        self.pair_user.config(text=f"Signed in as {acct.get('user', '')}")
        if self.server_ok():
            host = self.cfg["url"].replace("https://", "")
            self.pair_info.config(text=f"Server: {host}\nSecret key ends in ...{self.cfg.get('room', '')[-4:]}"
                                       "  (the phone gets the full key through the pairing code; it is never shown)")
        else:
            self.pair_info.config(text="No server yet: open Settings and enter the project's address and key.")
        phones = self.cfg.get("phones") or []
        self.pair_phones.config(text=("Paired from this PC:\n" + "\n".join(f"  • {p.get('name', 'phone')}  -  {p.get('at', '')}" for p in phones[-8:]))
                                if phones else "No phone has been paired with a code yet.")

    def server_ok(self):
        c = self.cfg
        return bool(str(c.get("url", "")).startswith("https://") and c.get("key"))

    def ensure_room(self):
        if not self.cfg.get("room"):
            self.cfg["room"] = new_room()
            save_cfg(self.cfg)

    def pair_create(self):
        if not self.server_ok():
            messagebox.showinfo(APP_NAME, "There is no server yet. Open Settings and enter the project's address and key first.")
            return
        self.ensure_room()
        self.pair_cancel()
        self.pair_unlocked_at = time.time()
        gen = self.pair_gen
        token = secrets.token_urlsafe(24)
        url, key, room = self.cfg["url"], self.cfg["key"], self.cfg["room"]
        label = f"{(self.cfg.get('account') or {}).get('user', 'PC')}'s PC"[:60]
        self.pair_btn.config(state="disabled")
        self.pair_status.config(text="Making the code...")
        self.qr_box.pack(fill="x")

        def job():
            try:
                rpc(url, key, "create_pair_offer", {"p_token": token, "p_room": room, "p_label": label}, timeout=20)
            except Exception as e:
                hint = " - run supabase/upgrade_v015.sql in Supabase" if "404" in str(e) else ""
                self.events.put(("pair", room, ("error", f"{str(e)[:150]}{hint}", gen)))
                return
            self.events.put(("pair", room, ("offer", (token, pair_payload(url, key, token, label)), gen)))
        threading.Thread(target=job, daemon=True).start()

    def pair_cancel(self):
        self.pair_gen += 1                                                # also stops the background watcher and the countdown
        self.pair_token, self.pair_text, self.pair_exp = None, "", 0.0
        self.pair_text_var.set("")
        self.qr_canvas.delete("all")
        self.qr_box.pack_forget()
        self.pair_cancel_btn.pack_forget()
        self.pair_btn.config(state="normal")

    def copy_pair_text(self):
        if self.pair_text:
            self.clipboard_clear()
            self.clipboard_append(self.pair_text)
            self.pair_status.config(text="Long text copied. Paste it into the phone's Pairing section.")

    def on_pair_event(self, room, data):
        kind, val, gen = data
        if gen != self.pair_gen or room != self.cfg.get("room"):
            return                                                         # an old code
        if kind == "error":
            self.pair_btn.config(state="normal")
            self.pair_status.config(text=f"Could not make a code: {val}")
        elif kind == "offer":
            token, text = val
            self.pair_token, self.pair_text, self.pair_exp = token, text, time.time() + PAIR_MINUTES * 60
            self.pair_text_var.set(text)
            self.qr_box.pack(fill="x")
            try:
                n = draw_qr(self.qr_canvas, text, 420)
                self.qr_canvas.pack(pady=(10, 6))
                if n > 97:
                    self.pair_status.config(text="This code is dense. If the phone cannot scan it, use a shorter (sb_publishable_...) key or copy the long text.")
            except Exception as e:
                self.qr_canvas.pack_forget()
                self.pair_status.config(text=f"Could not draw the QR code ({e}). Copy the long text instead.")
            self.pair_cancel_btn.pack(side="left", padx=8)
            self.pair_btn.config(state="disabled")
            threading.Thread(target=self._pair_watch, args=(token, gen, room), daemon=True).start()
            self._pair_tick(gen)
        elif kind == "paired":
            name = val or "a phone"
            phones = self.cfg.setdefault("phones", [])
            phones.append({"name": name[:60], "at": datetime.now().strftime("%d %b %H:%M")})
            del phones[:-20]
            save_cfg(self.cfg)
            self.pair_cancel()
            self.refresh_pairing_label()
            self.log(f"[{datetime.now():%H:%M:%S}] ✔ Paired with {name}\n\n", "ok")
            self.show_banner(f"✔ Paired with {name}", "ok", 8000)
            self.qr_box.pack(fill="x")
            self.qr_canvas.pack_forget()
            self.pair_status.config(text=f"✔ Paired with {name}. You can close this tab or pair another phone.")
        elif kind == "expired":
            self.pair_cancel()
            self.qr_box.pack(fill="x")
            self.qr_canvas.pack_forget()
            self.pair_status.config(text="That code has expired. Press \"Create pairing code\" for a new one.")

    def _pair_watch(self, token, gen, room):
        url, key = self.cfg.get("url"), self.cfg.get("key")
        while gen == self.pair_gen and time.time() < self.pair_exp + 5:
            try:
                rows = rpc(url, key, "pair_offer_state", {"p_token": token}, timeout=15) or []
                row = rows[0] if isinstance(rows, list) and rows else {}
                state = row.get("state")
                if state == "paired":
                    self.events.put(("pair", room, ("paired", row.get("phone") or "", gen)))
                    return
                if state == "expired":
                    self.events.put(("pair", room, ("expired", None, gen)))
                    return
            except Exception:
                time.sleep(2)
            time.sleep(2)

    def _pair_tick(self, gen):
        if gen != self.pair_gen or not self.pair_token:
            return
        left = int(self.pair_exp - time.time())
        if left <= 0:
            return
        self.pair_status.config(text=f"Waiting for the phone...  {left // 60}:{left % 60:02d} left. Scan the code, or paste the long text on the phone.")
        self.after(1000, self._pair_tick, gen)

    def pair_change_password(self):
        acct = self.cfg.get("account") or {}
        win = tk.Toplevel(self)
        win.title("Change password")
        win.transient(self)
        win.resizable(False, False)
        win.configure(background=PAL["card"], padx=16, pady=14)
        vals = {k: tk.StringVar() for k in ("old", "new", "again")}
        for i, (k, label) in enumerate((("old", "Current password"), ("new", "New password"), ("again", "New password again"))):
            ttk.Label(win, text=label, style="Card.TLabel").grid(row=i * 2, column=0, sticky="w", pady=(0 if i == 0 else 6, 0))
            ttk.Entry(win, textvariable=vals[k], show="•", width=32).grid(row=i * 2 + 1, column=0, sticky="ew")
        msg = ttk.Label(win, text="", style="Card.TLabel", foreground=PAL["err"])
        msg.grid(row=6, column=0, sticky="w", pady=(6, 0))

        def go():
            if not check_password(acct, vals["old"].get()):
                msg.config(text="The current password is wrong.")
                return
            problem = password_problem(acct.get("user", "ok"), vals["new"].get(), vals["again"].get())
            if problem:
                msg.config(text=problem)
                return
            self.cfg["account"] = make_account(acct.get("user", ""), vals["new"].get())
            save_cfg(self.cfg)
            win.destroy()
            self.pair_status.config(text="Password changed (also change it on the phone if you want them to match).")
        ttk.Button(win, text="Change", style="Accent.TButton", command=go).grid(row=7, column=0, sticky="w", pady=(10, 0))
        win.grab_set()

    def save(self):
        url, key = self.url_var.get().strip().rstrip("/"), self.key_var.get().strip()
        if not url.startswith("https://") or not key:
            messagebox.showerror(APP_NAME, "Enter an https:// project URL and the anon/publishable key.")
            return
        if (url, key) != (self.cfg.get("url"), self.cfg.get("key")):
            self.history_done = False       # new server: whatever is already there is backlog, not commands
            self.cfg["room"] = new_room()   # the old secret key belongs to the old server
            self.cfg["phones"] = []
        self.cfg.update(url=url, key=key)
        self.cfg.setdefault("room", new_room())
        save_cfg(self.cfg)
        self.refresh_pairing_label()
        self.status.config(text="Server saved", foreground=PAL["accent"])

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

    def save_git_setting(self):
        GitState.enabled = bool(self.git_var.get())
        self.cfg["allow_git"] = GitState.enabled
        if self.cfg.get("url"):
            save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Git from the phone: {'ON' if GitState.enabled else 'OFF'}\n", "dim")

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
        if messagebox.askyesno(APP_NAME, "Make a new secret key? Every phone paired so far stops working until it is paired again."):
            self.new_key()

    def new_key(self):
        """A new room: old phones can no longer reach this PC, and everything stored on the server for the old room is wiped."""
        old, url, key = self.cfg.get("room"), self.cfg.get("url"), self.cfg.get("key")
        if old and url and key:
            def wipe():
                try:
                    rpc(url, key, "forget_room", {"p_room": old}, timeout=20)
                except Exception:
                    pass                                                  # an old server without forget_room: nothing else to do
            threading.Thread(target=wipe, daemon=True).start()
        self.cfg["room"] = new_room()
        self.cfg["phones"] = []
        save_cfg(self.cfg)
        self.last_id = self.acked_id = 0
        self.history_done = False
        self.zip_rows, self.zip_seen, self.zip_progress = [], None, {}
        self.render_zips()
        self.hb_force = True
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.config(state="disabled")
        self.pair_cancel()
        self.refresh_pairing_label()

    # ---- Files tab: choose a folder, send its structure to the phone, show it here ----
    def build_files_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame")
        self.files_tab = tab
        self.pages["files"] = tab
        self.notebook.add(tab, text="  Files  ")
        bar = ttk.Frame(tab, style="Card.TFrame")
        bar.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Button(bar, text="\U0001F4C2  Choose folder & send to phone", style="Accent.TButton", command=self.fs_choose).pack(side="left")
        self.fs_again_b = ttk.Button(bar, text="Send again", command=self.fs_send_again)
        self.fs_again_b.pack(side="left", padx=(6, 0))
        self.fs_hidden_var = tk.BooleanVar(value=bool(self.cfg.get("fs_hidden", False)))
        ttk.Checkbutton(bar, text="Include hidden", variable=self.fs_hidden_var, command=self.save_fs_hidden,
                        style="Card.TCheckbutton").pack(side="left", padx=14)
        self.fs_root_label = ttk.Label(tab, text="", style="CardMuted.TLabel")
        self.fs_root_label.pack(fill="x", padx=12, pady=(0, 4))
        self.autowrap(self.fs_root_label)
        self.fs_update_label()
        box = ttk.Frame(tab, style="Card.TFrame")
        box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        side_page = ScrollPage(box)                              # scrolls when the window is short: nothing below the fold is out of reach
        side_page.canvas.configure(width=300)
        side_page.pack(side="right", fill="y", padx=(10, 0))
        side = side_page.body
        side_page.canvas.configure(background=PAL["card"])
        side.configure(style="Card.TFrame")
        shared = ttk.LabelFrame(side, text="Folders shared with the phone", style="Card.TLabelframe", padding=8)
        shared.pack(fill="x", padx=(0, 4), pady=(0, 8))
        self.shared_list = tk.Listbox(shared, height=3, width=30, exportselection=False, relief="flat", borderwidth=0, highlightthickness=1,
                                      highlightbackground=PAL["line"], highlightcolor=PAL["accent"], selectbackground=PAL["accent_soft"],
                                      selectforeground=PAL["text"], activestyle="none", font=(UI_FONT, 10))
        self.shared_list.pack(fill="x", pady=2)
        for r in FsState.roots:
            self.shared_list.insert("end", r)
        srow = ttk.Frame(shared, style="Card.TFrame")
        srow.pack(fill="x", pady=(4, 0))
        ttk.Button(srow, text="Send selected", command=self.fs_send_selected).pack(side="left")
        ttk.Button(srow, text="Stop sharing", command=self.fs_unshare).pack(side="left", padx=6)
        panel = ttk.LabelFrame(side, text="Extract a zip into a saved folder", style="Card.TLabelframe", padding=8)
        panel.pack(fill="x", padx=(0, 4))
        ttk.Label(panel, text="1  Click a folder, then a .zip file\n2  Click a saved folder\n3  Extract", style="CardMuted.TLabel").pack(anchor="w", pady=(0, 6))
        self.dest_list = tk.Listbox(panel, height=4, width=30, exportselection=False, relief="flat", borderwidth=0, highlightthickness=1,
                                    highlightbackground=PAL["line"], highlightcolor=PAL["accent"], selectbackground=PAL["accent_soft"],
                                    selectforeground=PAL["text"], activestyle="none", font=(UI_FONT, 10))
        self.dest_list.pack(fill="x", pady=2)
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
        if not path or not FsState.allows(path):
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
            messagebox.showinfo(APP_NAME, "Click a .zip file in the tree first (click its folder to list its files).")
            return
        pick = self.dest_list.curselection()
        if not pick:
            messagebox.showinfo(APP_NAME, "Click one of the saved folders first (use Add folder... to save one).")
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

    def fs_update_label(self):
        n = len(FsState.roots)
        self.fs_root_label.config(text=("Nothing is shared yet. Click the blue button, pick a folder, and it is sent to the phone." if not n else
                                        f"{n} folder{'s' if n != 1 else ''} shared with the phone. The phone can only open these (and what is inside them)."))

    def fs_save_roots(self):
        FsState.root = FsState.roots[-1] if FsState.roots else ""
        self.cfg["fs_roots"] = list(FsState.roots)
        self.cfg.pop("fs_root", None)
        save_cfg(self.cfg)
        self.shared_list.delete(0, "end")
        for r in FsState.roots:
            self.shared_list.insert("end", r)
        self.fs_update_label()

    def fs_choose(self):
        if not self.pairing_string():
            messagebox.showinfo(APP_NAME, "Set up the server and pair a phone first (Pairing tab).")
            return
        path = filedialog.askdirectory(title="Folder to share with the phone", mustexist=True, initialdir=FsState.root or None)
        if not path:
            return
        path = os.path.normpath(path)
        if path in FsState.roots:
            FsState.roots.remove(path)
        FsState.roots.append(path)                  # added to the list: folders shared earlier keep working on the phone
        self.fs_save_roots()
        self.fs_send(path)

    def fs_send_again(self):
        if not FsState.roots:
            self.fs_choose()
            return
        self.fs_send(FsState.root)

    def fs_send_selected(self):
        pick = self.shared_list.curselection()
        if pick:
            self.fs_send(FsState.roots[pick[0]])
        else:
            self.fs_send_again()

    def fs_unshare(self):
        pick = self.shared_list.curselection()
        if not pick:
            messagebox.showinfo(APP_NAME, "Click one of the shared folders first.")
            return
        del FsState.roots[pick[0]]
        self.fs_save_roots()

    def fs_send(self, path):
        hid = "1" if self.fs_hidden_var.get() else "0"
        self.run_action(f"fs:tree:push:2:{hid}:{path}", "PC")        # goes through the same safe code as a phone request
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
            messagebox.showerror(APP_NAME, "That image could not be read. Use a PNG or GIF file (JPEG is not supported without extra libraries).")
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
            now = time.time()
            if self.stream_thread is not None and self.stream_thread.is_alive():
                self.last_remote = now                       # nobody wants to watch the wallpaper live: keep it away while streaming
            self.lock_step(now)
            if self.rc_host is not None:
                self.rc_host.watchdog()
                if self.rc_host.session and self.rc_host.streaming.is_set():
                    self.last_remote = now                   # somebody is watching this screen live
            if int(now * 4) % 4 == 0:
                self.update_live_label()
                self.update_lock_label()
                self.update_rc_label()
            if self.pair_unlocked and not self.pair_token and now - self.pair_unlocked_at > PAIR_UNLOCK_S:
                self.pair_lock()                             # the Pairing tab locks itself when it has not been used for a while
            self.overlay_step()
            self.quick_store.sync(done=lambda: self.events.put(("quick", None, None)))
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

    # ---- lid close ----
    def _lid_set(self, on):
        """(worker thread) change the power plan; remember the old values so they can be put back."""
        if not IS_WIN:
            return False
        if on:
            now = LidControl.read()
            if now is None:
                return False
            if now != (0, 0) or "lid_orig" not in self.cfg:
                if now != (0, 0):
                    self.cfg["lid_orig"] = list(now)
            ok = LidControl.write(0, 0)
        else:
            orig = self.cfg.get("lid_orig") or [1, 1]
            ok = LidControl.write(int(orig[0]), int(orig[1]))
        return ok

    def set_lid(self, on, note=True):
        self.lid_keep = bool(on)
        self.cfg["lid_keep"] = self.lid_keep
        self.lid_var.set(self.lid_keep)
        save_cfg(self.cfg)
        self.hb_force = True

        def job():
            ok = self._lid_set(self.lid_keep)
            if not ok and IS_WIN:
                self.events.put(("log", self.cfg.get("room"), ("Could not change the lid setting (Windows refused it, e.g. a work PC's policy).\n", "err")))
        threading.Thread(target=job, daemon=True).start()
        if note:
            self.log(f"[{datetime.now():%H:%M:%S}] Lid closed: {'keep running' if self.lid_keep else 'normal (sleep)'}\n", "dim")

    def on_lid_toggle(self):
        self.set_lid(bool(self.lid_var.get()))

    def on_awake_toggle(self):
        self.set_awake(on=bool(self.aw_var.get()), screen=bool(self.aws_var.get()))

    def apply_control(self, name, val):
        """A settings change asked for by the phone (runs on the window thread)."""
        if name == "quit":                                          # (only the self-test sends this)
            self.on_close()
            return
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
        elif name == "lid":
            self.set_lid(val == "on")
        elif name == "switch":
            key, _, st = val.partition(":")
            on = st == "on"
            if key == "remote":
                self.rc_allow_var.set(on)
                self.on_rc_allow()
            elif key == "assistant" and ED["ai"]:
                self.ai_master_var.set(on)
                self.save_ai_master()
            elif key == "ai" and ED["ai"]:
                self.ai_phone_var.set(on)
                self.cfg["ai_phone"] = on
                AiState.enabled = on
                self.save_cfg_now()
            else:
                var, fn = {"files": (self.fs_var, self.save_fs_setting), "git": (self.git_var, self.save_git_setting),
                           "extract": (self.extract_var, self.save_extract_setting), "zips": (self.zip_var, self.save_zip_setting),
                           "fetch": (self.fetch_var, self.save_fetch_setting)}.get(key, (None, None))
                if var is not None:
                    var.set(on)
                    fn()
        elif name == "qbar":
            self.set_quickbar(not self.quick_bar.visible if val == "toggle" else val == "on")
        elif name == "dests":                                   # the phone added / removed a saved extract folder
            self.dest_list.delete(0, "end")
            for d in ExtractState.dirs:
                self.dest_list.insert("end", d)
            self.dest_saved()
        elif name == "lock":
            if val == "on":
                self.set_lock_armed(True, note=False)
                self.last_control = time.time()
                InputLock.engage()
            elif val == "off":
                self.set_lock_armed(False, note=False)
            elif val.startswith("idle:"):
                self.set_lock_idle(int(val[5:]))
            elif val == "hold" or val.startswith("hold:"):
                self.set_manual_lock(int(val[5:]) if ":" in val else 0)
            elif val == "free":
                self.clear_manual_lock()
        elif name == "cursor":
            self.cursor_on = val == "on"
            self.cursor_var.set(self.cursor_on)
            self.on_cursor_toggle()
        elif name == "name":
            self.remote_name = val
            self.cfg["remote_name"] = val
            save_cfg(self.cfg)
            self.hb_force = True

    # ---- v0.18: "lock this PC now" (works with nobody controlling it, ends by itself after a chosen time) ----
    def manual_left(self):
        """Seconds left of the 'lock now' hold; -1 = until unlocked; 0 = not holding."""
        m = self.manual_until
        if m is None:
            return 0
        return -1 if m == float("inf") else max(1, int(m - time.time()))

    def set_manual_lock(self, minutes):
        if not IS_WIN:
            self.log("The input lock is only supported on Windows\n", "err")
            self.manual_var.set(False)
            return
        minutes = max(0, min(LOCK_HOLD_MAX_MIN, int(minutes)))
        self.manual_until = time.time() + minutes * 60 if minutes else float("inf")
        self.manual_var.set(True)
        InputLock.engage()
        self.log(f"[{datetime.now():%H:%M:%S}] \U0001F512 Lock now: {'until you unlock it' if not minutes else 'for ' + rcproto.human_duration(minutes * 60)}"
                 " (unlock here with your unlock keys)\n", "warn")
        self.update_lock_label()
        self.hb_force = True

    def clear_manual_lock(self, why="unlocked"):
        if self.manual_until is None:
            return
        self.manual_until = None
        self.manual_var.set(False)
        if not (InputLock.armed and time.time() - self.last_control < InputLock.idle_s):
            InputLock.release()
        self.log(f"[{datetime.now():%H:%M:%S}] \U0001F513 Lock now ended ({why})\n", "dim")
        self.update_lock_label()
        self.hb_force = True

    def on_manual_toggle(self):
        if self.manual_var.get():
            self.set_manual_lock(self.manual_minutes())
        else:
            self.clear_manual_lock("switched off here")

    def manual_minutes(self):
        try:
            n = int(float(self.manual_min_var.get()))
        except ValueError:
            n = int(self.cfg.get("manual_min", 60))
        n = max(0, min(LOCK_HOLD_MAX_MIN, n))
        self.manual_min_var.set(str(n))
        if self.cfg.get("manual_min") != n:
            self.cfg["manual_min"] = n
            save_cfg(self.cfg)
        return n

    def on_manual_min_change(self, _e=None):
        n = self.manual_minutes()
        if self.manual_until is not None and self.manual_var.get():
            self.set_manual_lock(n)                             # changing the time while locked restarts the countdown

    def lock_step(self, now):
        """Every 250 ms: engage / release the input lock the way the settings ask."""
        if self.rc_engage_req:
            self.rc_engage_req = False
            if InputLock.armed and not InputLock.engaged:
                InputLock.engage()
        if self.manual_until is not None:
            if now >= self.manual_until:
                self.clear_manual_lock("time is up")
            elif not InputLock.engaged:
                InputLock.engage()
            return
        if InputLock.engaged and now - self.last_control > InputLock.idle_s:
            InputLock.release()                                  # nobody has been in control for a while: give the PC back

    # ---- v0.18: another PC controls this one (the host side) ----
    def rc_target(self):
        c = self.cfg
        return (c["url"], c["key"], c["room"]) if c.get("url") and c.get("key") and c.get("room") else None

    def rc_start(self):
        self.rc_host = rchost.RemoteHost(
            self.rc_target, lambda: bool(self.cfg.get("allow_rc", True)), capture_frame, (WinInject if IS_WIN else PosixInject)(), self.rc_run_command,
            lambda kind, data: self.rc_host_event(kind, data), lambda: self.remote_name or os.environ.get("COMPUTERNAME", "") or "PC")
        self.rc_host.apply()
        self.update_rc_label()

    def rc_run_command(self, text):
        """A command that came over the live channel (from the phone or another PC): the same road as a message from the phone
        (input lock, overlay, screenshots and folder answers all work the same), without waiting for the 2 s poll."""
        cmd = parse_command(text)
        if cmd is None:
            return False, "not a command"
        self.events.put(("rc", None, ("cmd", text)))          # run on the window thread, like a polled message
        return True, "accepted"

    def rc_host_event(self, kind, data):
        """Called from the network threads."""
        if kind == "input":
            self.last_control, self.last_control_label = time.time(), "another PC"
            if InputLock.armed and not InputLock.engaged:
                self.rc_engage_req = True
            return
        self.events.put(("rc", None, (kind, data)))

    def on_rc_event(self, kind, data):
        stamp = datetime.now().strftime("%H:%M:%S")
        if kind == "joined":
            self.log(f"[{stamp}] \U0001F5A5 {data['name']} is now controlling this PC\n", "warn")
            self.show_banner(f"\U0001F5A5 {data['name']} is controlling this PC", "warn", 6000)
            self.hb_force = True
        elif kind == "left":
            self.log(f"[{stamp}] \U0001F5A5 {data['name'] or 'The other PC'} stopped controlling this PC ({data.get('why', '')})\n", "dim")
            self.hb_force = True
        elif kind == "error":
            self.log(f"[{stamp}] Remote control problem: {data}\n", "err")
        elif kind == "state":
            self.rc_state = data
        elif kind == "added":
            self.rc_added(*data)
        elif kind == "cmd":
            self.run_action(data, "phone")
        self.update_rc_label()

    def update_rc_label(self):
        if not hasattr(self, "rc_host_lbl"):
            return
        h = self.rc_host
        if not self.cfg.get("allow_rc", True):
            text, col = "Off - no other PC can control this one", PAL["muted"]
        elif not IS_WIN:
            text, col = "Only works on Windows", PAL["muted"]
        elif h is not None and h.session:
            text, col = f"\u25CF {h.controller} is controlling this PC", PAL["warn"]
        elif h is not None and h.channel is not None and h.channel.state == "joined":
            text, col = "\u25CF Ready - waiting for another PC", PAL["ok"]
        elif h is not None and h.channel is not None:
            text, col = "\u25CF Connecting to the live channel...", PAL["muted"]
        else:
            text, col = "Not paired yet (see the Pairing tab)", PAL["muted"]
        self.rc_host_lbl.config(text=text, foreground=col)

    def on_rc_allow(self):
        self.cfg["allow_rc"] = bool(self.rc_allow_var.get())
        save_cfg(self.cfg)
        if self.rc_host is not None:
            self.rc_host.apply()
            if not self.cfg["allow_rc"]:
                self.rc_host.end_session("switched off")
        self.update_rc_label()

    # ---- v0.18: this PC controls another PC (the controller side) ----
    def build_rc_page(self):
        p = self.new_page("rc", "Control a PC")
        c = self.card("Let another PC control this one", p)
        self.rc_allow_var = tk.BooleanVar(value=bool(self.cfg.get("allow_rc", True)))
        self.option_row(c, self.rc_allow_var, self.on_rc_allow, "Allow the LIVE connection from another PC",
                        "Only a PC that was paired with this one (Pairing tab) can connect. Switch it off to refuse live connections. The classic connection (the same one the phone uses, every ~2 s) works whenever the live view / mouse / keys are allowed above and is not affected. Needs Windows.")
        self.rc_host_lbl = ttk.Label(c, text="", style="Ind.TLabel")
        self.rc_host_lbl.configure(background=PAL["card"])
        self.rc_host_lbl.pack(anchor="w")

        a = self.card("Add a PC to control", p)
        self.note(a, "On the other PC: Pairing tab \u2192 create a pairing code, copy the long text, and paste it here. It works once and for a few minutes.", pad=(0, 6))
        r = ttk.Frame(a, style="Card.TFrame")
        r.pack(fill="x", pady=(0, 4))
        self.rc_paste_var = tk.StringVar()
        e = ttk.Entry(r, textvariable=self.rc_paste_var)
        e.pack(side="left", fill="x", expand=True, padx=(0, 6))
        e.bind("<Return>", lambda _e: self.rc_add())
        ttk.Button(r, text="Paste", command=lambda: self.rc_paste_var.set(self.clipboard_get() if self._clip_ok() else "")).pack(side="left", padx=(0, 6))
        ttk.Button(r, text="Add this PC", style="Accent.TButton", command=self.rc_add).pack(side="left")
        self.rc_add_lbl = ttk.Label(a, text="", style="CardMuted.TLabel")
        self.rc_add_lbl.pack(anchor="w")

        t = self.card("Your PCs", p)
        self.rc_list = tk.Listbox(t, height=5, activestyle="none", exportselection=False, font=(UI_FONT, 11))
        self.rc_list.pack(fill="x", pady=(0, 6))
        self.rc_list.bind("<Double-Button-1>", lambda _e: self.rc_connect())
        b = ttk.Frame(t, style="Card.TFrame")
        b.pack(fill="x", pady=(0, 8))
        ttk.Button(b, text="Connect", style="Accent.TButton", command=self.rc_connect).pack(side="left", padx=(0, 6))
        ttk.Button(b, text="Rename", command=self.rc_rename).pack(side="left", padx=(0, 6))
        ttk.Button(b, text="Forget", command=self.rc_forget).pack(side="left")
        q = ttk.Frame(t, style="Card.TFrame")
        q.pack(fill="x", pady=(0, 4))
        ttk.Label(q, text="Picture quality", style="Card.TLabel").pack(side="left")
        self.rc_preset_var = tk.StringVar(value=self.cfg.get("rc_preset", rcproto.DEFAULT_PRESET))
        ttk.Combobox(q, textvariable=self.rc_preset_var, values=list(rcproto.PRESETS), width=10, state="readonly").pack(side="left", padx=6)
        self.rc_capture_var = tk.BooleanVar(value=bool(self.cfg.get("rc_capture", True)))
        self.option_row(t, self.rc_capture_var, lambda: None, "Send my keyboard to the other PC (Windows keys, Alt+Tab... included)",
                        "While the remote window is in front, nothing you type works on this PC. Inside the window: Ctrl+Alt+Shift+R switches it on or off. "
                        "Ctrl+Alt+Del cannot be sent (Windows never allows it): use the window menu's Ctrl+Shift+Esc instead.")
        self.rc_mode_var = tk.StringVar(value=self.cfg.get("rc_mode", "live") if self.cfg.get("rc_mode") in ("live", "classic") else "live")
        mr = ttk.Frame(t, style="Card.TFrame")
        mr.pack(fill="x", pady=(0, 2))
        ttk.Label(mr, text="Connection", style="Card.TLabel").pack(side="left", padx=(0, 8))
        ttk.Radiobutton(mr, text="Live (fast, real time)", value="live", variable=self.rc_mode_var, style="Card.TRadiobutton").pack(side="left", padx=(0, 12))
        ttk.Radiobutton(mr, text="Classic (every ~2 s, like the phone)", value="classic", variable=self.rc_mode_var, style="Card.TRadiobutton").pack(side="left")
        self.note(t, "Switch any time - also from the menu icon while connected. Classic needs no live channel: commands go through the database and are picked up about every "
                     "2 seconds, the picture is the live view. A click arrives late, dragging is done as one move, and each key press is sent as a shortcut.", pad=(2, 6))
        self.rc_status_lbl = ttk.Label(t, text="", style="CardMuted.TLabel")
        self.rc_status_lbl.pack(anchor="w")
        self.note(t, "The picture and your input travel through your Supabase project's live channel (not end to end encrypted). Free plan: about 40 hours of "
                     "use a month. The menu icon (\u2630) in the remote window holds the lock, quality, key combinations and Disconnect.", pad=(6, 0))
        self.rc_refresh_list()

    def _clip_ok(self):
        try:
            self.clipboard_get()
            return True
        except tk.TclError:
            return False

    def rc_targets(self):
        return [t for t in self.cfg.get("rc_targets", []) if isinstance(t, dict) and t.get("room") and t.get("url") and t.get("key")]

    def rc_refresh_list(self):
        self.rc_list.delete(0, "end")
        for t in self.rc_targets():
            self.rc_list.insert("end", "  " + str(t.get("name") or "PC"))

    def rc_selected(self):
        sel = self.rc_list.curselection()
        ts = self.rc_targets()
        return ts[sel[0]] if sel and sel[0] < len(ts) else None

    def rc_add(self):
        d = parse_pair_payload(self.rc_paste_var.get())
        if d is None:
            self.rc_add_lbl.config(text="That is not a pairing text - copy the whole long text from the other PC's Pairing tab.", foreground=PAL["err"])
            return
        self.rc_add_lbl.config(text="Adding...", foreground=PAL["muted"])
        me = "PC " + (self.remote_name or os.environ.get("COMPUTERNAME", "") or "controller")

        def job():
            try:
                rows = rpc(d["u"], d["k"], "redeem_pair_offer", {"p_token": d["t"], "p_phone": me[:60]}, timeout=20)
                if not rows:
                    self.events.put(("rc", None, ("added", (None, "That code was already used or has expired - make a new one."))))
                else:
                    self.events.put(("rc", None, ("added", ({"name": rows[0].get("pair_label") or d.get("n") or "PC", "url": d["u"], "key": d["k"],
                                                              "room": rows[0]["pair_room"]}, ""))))
            except Exception as e:
                self.events.put(("rc", None, ("added", (None, f"Could not reach the other PC's server: {e}"))))
        threading.Thread(target=job, daemon=True).start()

    def rc_added(self, target, err):
        if target is None:
            self.rc_add_lbl.config(text=err, foreground=PAL["err"])
            return
        if target["room"] == self.cfg.get("room"):
            self.rc_add_lbl.config(text="That is this PC's own code.", foreground=PAL["err"])
            return
        ts = [t for t in self.rc_targets() if t["room"] != target["room"]] + [target]
        self.cfg["rc_targets"] = ts
        save_cfg(self.cfg)
        self.rc_paste_var.set("")
        self.rc_add_lbl.config(text=f"Added {target['name']}.", foreground=PAL["ok"])
        self.rc_refresh_list()

    def rc_rename(self):
        t = self.rc_selected()
        if not t:
            return
        from tkinter import simpledialog
        name = simpledialog.askstring("Rename", "Name for this PC:", initialvalue=t.get("name", ""), parent=self)
        if name and name.strip():
            t["name"] = name.strip()[:40]
            save_cfg(self.cfg)
            self.rc_refresh_list()

    def rc_forget(self):
        t = self.rc_selected()
        if t and messagebox.askyesno("Forget this PC", f"Remove {t.get('name')} from this list?\n(You can add it again with a new pairing text.)", parent=self):
            self.cfg["rc_targets"] = [x for x in self.rc_targets() if x["room"] != t["room"]]
            save_cfg(self.cfg)
            self.rc_refresh_list()

    def rc_make_client(self, t, mode, preset, holder):
        name = self.remote_name or os.environ.get("COMPUTERNAME", "") or "PC"
        frame = lambda jpg, info: holder["w"].show_frame(jpg, info)
        event = lambda k, d: holder["w"].on_event(k, d)
        if mode == "classic":
            names = {}
            for n, v in _VK.items():
                names.setdefault(v, n)
            c = rcclassic.RcClassic((t["url"], t["key"], t["room"]), name, frame, event, rpc, names)
            c.preset = preset
        else:
            c = rcclient.RcClient((t["url"], t["key"], t["room"]), name, frame, event)
        c.settings = rcproto.PRESETS[preset]
        self.rc_client_now = c
        return c

    def rc_switch(self, mode):
        """From the remote window's menu: carry on with the other connection type. Returns the new client."""
        old, win = self.rc_client_now, self.rc_window
        if win is None or old is None or old.mode == mode:
            return None
        holder = {"w": win}
        new = self.rc_make_client(self.rc_target_now, mode, win.settings.get("preset", rcproto.DEFAULT_PRESET), holder)
        self.rc_client = new
        new.connect()
        threading.Thread(target=old.close, daemon=True).start()
        return new

    def rc_connect(self):
        t = self.rc_selected()
        if not t:
            self.rc_status_lbl.config(text="Select a PC first.", foreground=PAL["err"])
            return
        if self.rc_window is not None:
            self.rc_status_lbl.config(text="Already connected - disconnect first.", foreground=PAL["err"])
            return
        if rcview.Image is None:
            self.rc_status_lbl.config(text="Pillow is missing (pip install pillow). The packaged app includes it.", foreground=PAL["err"])
            return
        preset = self.rc_preset_var.get() if self.rc_preset_var.get() in rcproto.PRESETS else rcproto.DEFAULT_PRESET
        settings = {"preset": preset, "capture": bool(self.rc_capture_var.get())}
        self.cfg["rc_preset"], self.cfg["rc_capture"] = preset, settings["capture"]
        save_cfg(self.cfg)
        mode = self.rc_mode_var.get() if self.rc_mode_var.get() in ("live", "classic") else "live"
        settings["mode"] = mode
        self.cfg["rc_mode"] = mode
        holder = {}
        self.rc_target_now = t
        client = self.rc_make_client(t, mode, preset, holder)

        def closed():
            self.rc_window = self.rc_client = None
            self.cfg["rc_preset"], self.cfg["rc_capture"], self.cfg["rc_mode"] = settings["preset"], settings["capture"], settings["mode"]
            self.rc_mode_var.set(settings["mode"])
            save_cfg(self.cfg)
            self.rc_status_lbl.config(text="Disconnected.", foreground=PAL["muted"])
            threading.Thread(target=self.rc_client_now.close, daemon=True).start()
        win = rcview.RemoteWindow(self, client, t.get("name") or "PC", settings, closed, self.rc_switch)
        holder["w"] = win
        self.rc_window, self.rc_client = win, client
        self.rc_client_now = client
        client.connect()
        self.rc_status_lbl.config(text=f"Connected window open: {t.get('name')}", foreground=PAL["ok"])

    # ---- v0.14: what the phone is doing right now (drives the input lock and the remote cursor) ----
    def remote_control_activity(self, text):
        """A phone command that operates the PC (mouse, click, keys, paste...) is about to run."""
        cmd = parse_command(text)
        if not cmd:
            return
        name, arg = cmd
        labels = {"mouse": "moving", "drag": "drag and drop", "click": "click" if not arg else f"{arg} click", "select": "select all", "copy": "copy",
                  "paste": "paste", "enter": "Enter"}
        if name == "keys":
            try:
                label = ", ".join(combo_label(*c) for c in parse_keys(arg))
            except ValueError:
                label = "keys"
        else:
            label = labels.get(name, name)
        self.last_control, self.last_control_label = time.time(), label
        if InputLock.armed and not InputLock.engaged:
            InputLock.engage()

    def remote_active(self):
        """True while the phone is in control: a recent operating command, the live view, or the lock."""
        return (time.time() - self.last_control < 45 or (self.stream_thread is not None and self.stream_thread.is_alive())
                or InputLock.engaged)

    # ---- local input lock ----
    def set_lock_armed(self, on, note=True):
        InputLock.armed = bool(on)
        self.cfg["lock_armed"] = InputLock.armed
        save_cfg(self.cfg)
        self.lock_var.set(InputLock.armed)
        if not InputLock.armed:
            if self.manual_until is None:
                InputLock.release()
        elif time.time() - self.last_control < InputLock.idle_s and self.last_control:
            InputLock.engage()                                  # the phone is in control right now: lock straight away
        if note:
            self.log(f"[{datetime.now():%H:%M:%S}] Local input lock: {'armed' if InputLock.armed else 'OFF'}"
                     + (f" (locks while the phone is in control, ends {InputLock.idle_s} s after its last command; unlock here with your unlock keys)"
                        if InputLock.armed else "") + "\n", "dim")
        self.update_lock_label()
        self.hb_force = True

    def on_lock_toggle(self):
        self.set_lock_armed(bool(self.lock_var.get()))

    def set_lock_idle(self, n, note=True):
        InputLock.idle_s = max(LOCK_IDLE_MIN, min(LOCK_IDLE_MAX, int(n)))
        self.cfg["lock_idle"] = InputLock.idle_s
        save_cfg(self.cfg)
        self.lock_idle_var.set(str(InputLock.idle_s))
        if note:
            self.log(f"[{datetime.now():%H:%M:%S}] The input lock ends {InputLock.idle_s} s after the last phone command\n", "dim")
        self.hb_force = True

    def on_lock_idle_change(self, _e=None):
        try:
            n = int(float(self.lock_idle_var.get()))
        except ValueError:
            n = InputLock.idle_s
        if n != InputLock.idle_s or str(n) != self.lock_idle_var.get().strip():
            self.set_lock_idle(n)

    def on_unlock_change(self, _e=None):
        text = " ".join(self.unlock_var.get().lower().split())
        if text == self.unlock_text:
            return
        try:
            combo = parse_unlock(text)
        except ValueError as e:
            messagebox.showerror(APP_NAME, f"Unlock keys not changed: {e}")
            self.unlock_var.set(self.unlock_text)
            return
        InputLock.unlock = combo
        self.unlock_text = text
        self.cfg["unlock_keys"] = text
        save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Unlock keys changed\n", "dim")

    def update_lock_label(self):
        left = self.manual_left()
        if self.manual_until is not None and InputLock.engaged:
            more = "until you unlock it" if left < 0 else f"{rcproto.human_duration(left)} left"
            self.lock_state_lbl.config(text=f"\U0001F512 LOCKED now ({more})", foreground=PAL["err"])
        elif InputLock.engaged:
            self.lock_state_lbl.config(text="\U0001F512 LOCKED now", foreground=PAL["err"])
        elif InputLock.armed:
            self.lock_state_lbl.config(text="Armed", foreground=PAL["warn"])
        else:
            self.lock_state_lbl.config(text="Off", foreground=PAL["muted"])

    def on_lock_event(self, kind, data):
        stamp = datetime.now().strftime("%H:%M:%S")
        if kind == "engaged":
            self.log(f"[{stamp}] \U0001F512 Local keyboard and mouse LOCKED - the phone is in control\n", "warn")
        elif kind == "released":
            if not self.lock_unlocked_by_keys:
                self.log(f"[{stamp}] \U0001F513 Local keyboard and mouse unlocked\n", "dim")
            self.lock_unlocked_by_keys = False
        elif kind == "unlocked":
            self.lock_unlocked_by_keys = True
            self.manual_until = None
            self.set_lock_armed(False, note=False)
            self.log(f"[{stamp}] \U0001F513 Unlocked with the unlock keys on this PC - the lock is now switched OFF (tick it again to re-arm)\n", "ok")
            self.show_lock_banner("\U0001F513  Unlocked - this PC is yours again", ok=True)
        elif kind == "blocked":
            self.show_lock_banner(f"\U0001F512  This PC is locked (controlled remotely, or locked by its owner) - its keyboard and mouse do nothing.   You pressed: {data}")
        elif kind == "error":
            self.log(f"[{stamp}] ✖ Input lock could not start: {data}\n", "err")
            self.manual_until = None
            self.set_lock_armed(False, note=False)
        self.update_lock_label()
        self.hb_force = True

    def show_lock_banner(self, text, ok=False):
        """A slim bar at the bottom of the screen. Created once and then only made visible / invisible (alpha), so showing
        it never takes the keyboard focus away from the window the phone is typing into."""
        if not IS_WIN:
            return
        try:
            if self.banner_win is None:
                return
            self.banner_text.config(text=text, fg="#86EFAC" if ok else "#F9FAFB")
            self.banner_win.update_idletasks()
            w, h = self.banner_win.winfo_reqwidth(), self.banner_win.winfo_reqheight()
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            _user32.SetWindowPos(self.banner_hwnd, wintypes.HWND(-1), (sw - w) // 2, sh - h - 70, w, h, 0x0010 | 0x0040)   # TOPMOST, NOACTIVATE|SHOWWINDOW
            self.banner_win.attributes("-alpha", 0.94)
            if self.banner_job2 is not None:
                self.after_cancel(self.banner_job2)
            self.banner_job2 = self.after(2600, self.hide_lock_banner)
        except tk.TclError:
            pass

    def _banner_create(self):
        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0)
        win.configure(background="#111827")
        self.banner_text = tk.Label(win, text=" ", bg="#111827", fg="#F9FAFB", font=(UI_FONT, 12, "bold"), padx=22, pady=12)
        self.banner_text.pack()
        win.update_idletasks()
        self.banner_hwnd = _user32.GetParent(win.winfo_id()) or win.winfo_id()
        ex = _user32.GetWindowLongW(self.banner_hwnd, -20)
        _user32.SetWindowLongW(self.banner_hwnd, -20, ex | 0x00000080 | 0x08000000 | 0x00000020)   # TOOLWINDOW | NOACTIVATE | TRANSPARENT
        self.banner_win = win

    def create_overlays(self):
        """The lock banner and the remote cursor are made ONCE, while this app is starting (and has the focus anyway).
        Afterwards they are only made visible / invisible, so they can never take the keyboard focus away from the window
        the phone is typing into in the middle of a session."""
        if not IS_WIN:
            return
        try:
            if self.banner_win is None:
                self._banner_create()
            if self.cursor_win is None:
                self._cursor_create()
        except tk.TclError as e:
            self.log(f"[{datetime.now():%H:%M:%S}] Could not prepare the lock banner / remote cursor: {e}\n", "warn")

    def hide_lock_banner(self):
        self.banner_job2 = None
        if self.banner_win is not None:
            try:
                self.banner_win.attributes("-alpha", 0.0)
            except tk.TclError:
                pass

    # ---- remote cursor: a stylised pointer + name tag that follows the mouse while the phone is in control ----
    CURSOR_KEY = "#FF00FE"            # this colour is see-through in the cursor window

    def on_cursor_toggle(self):
        self.cursor_on = bool(self.cursor_var.get())
        self.cursor_hide_pointer = bool(self.cursor_hide_var.get())
        self.cfg["cursor_on"], self.cfg["cursor_hide"] = self.cursor_on, self.cursor_hide_pointer
        save_cfg(self.cfg)
        if self.cursor_shown and not self.cursor_hide_pointer:
            SystemCursor.restore()
        elif self.cursor_shown and self.cursor_hide_pointer:
            SystemCursor.hide()
        self.hb_force = True

    def cursor_label(self):
        who = self.remote_name or "Phone"
        live = self.stream_thread is not None and self.stream_thread.is_alive()
        what = self.last_control_label if time.time() - self.last_control < 45 else ("live view" if live else "")
        if InputLock.engaged:
            what = (what + "  \U0001F512") if what else "\U0001F512 locked"
        return f"{who}  ·  {what}" if what else who

    def _cursor_create(self):
        """Made once, then only moved and shown/hidden with its alpha (never re-shown), so it never takes the focus."""
        K = self.CURSOR_KEY
        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.configure(background=K)
        win.attributes("-topmost", True)
        win.attributes("-transparentcolor", K)
        win.attributes("-alpha", 0.0)
        win.geometry("360x52+0+0")
        canvas = tk.Canvas(win, width=360, height=52, background=K, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        win.update_idletasks()
        hwnd = _user32.GetParent(win.winfo_id()) or win.winfo_id()
        ex = _user32.GetWindowLongW(hwnd, -20)
        _user32.SetWindowLongW(hwnd, -20, ex | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000)   # LAYERED | TRANSPARENT (click-through) | TOOLWINDOW | NOACTIVATE
        self.cursor_win, self.cursor_canvas, self.cursor_hwnd = win, canvas, hwnd

    def _cursor_draw(self, label):
        c = self.cursor_canvas
        c.delete("all")
        arrow = [(0, 0), (0, 23), (6, 17.5), (10, 27), (14.5, 25), (10.5, 16), (18, 16)]      # tip at (0, 0) = the mouse position
        ox, oy = 3, 3
        c.create_polygon([(x + ox + 2, y + oy + 2) for x, y in arrow], fill="#0B1220", outline="")             # soft shadow
        c.create_polygon([(x + ox, y + oy) for x, y in arrow], fill=PAL["accent"], outline="#FFFFFF", width=2)
        font = (UI_FONT, 9, "bold")
        tw = tkfont.Font(font=font).measure(label)
        x0, y0, h = 26, 22, 24
        x1, r = x0 + tw + 26, h // 2
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y0 + h - r, x1, y0 + h, x1 - r, y0 + h,
               x0 + r, y0 + h, x0, y0 + h, x0, y0 + h - r, x0, y0 + r, x0, y0]
        c.create_polygon(pts, smooth=True, fill="#111827", outline=PAL["accent"], width=1)
        c.create_oval(x0 + 8, y0 + 9, x0 + 14, y0 + 15, fill="#22C55E" if not InputLock.engaged else "#F59E0B", outline="")
        c.create_text(x0 + 19, y0 + h // 2, text=label, anchor="w", fill="#F9FAFB", font=font)
        self.cursor_label_drawn = label

    def cursor_tick(self):
        """Every 30 ms while shown (250 ms otherwise): follow the mouse, keep the tag up to date, show / hide."""
        busy = False
        try:
            want = IS_WIN and self.cursor_on and self.remote_active() and self.overlay_win is None
            if self.cursor_win is not None:
                if want:
                    label = self.cursor_label()
                    if label != self.cursor_label_drawn:
                        self._cursor_draw(label)
                    pt = wintypes.POINT()
                    _user32.GetCursorPos(ctypes.byref(pt))          # this (window) thread uses the same scaled coordinates as Tk
                    now = time.time()
                    flags = 0x0001 | 0x0010                          # SWP_NOSIZE | SWP_NOACTIVATE
                    if now - self.cursor_top_at < 1.0:
                        flags |= 0x0004                              # SWP_NOZORDER (re-assert "on top" once a second only)
                    else:
                        self.cursor_top_at = now
                    _user32.SetWindowPos(self.cursor_hwnd, wintypes.HWND(-1), pt.x - 3, pt.y - 3, 0, 0, flags)
                    if not self.cursor_shown:
                        self.cursor_win.attributes("-alpha", 1.0)
                        self.cursor_shown = True
                        if self.cursor_hide_pointer:
                            SystemCursor.hide()
                    busy = True
                elif self.cursor_shown:
                    self.cursor_win.attributes("-alpha", 0.0)
                    self.cursor_shown = False
                    SystemCursor.restore()
        except Exception as e:                                       # never let this loop die
            if not getattr(self, "cursor_err_shown", False):
                self.cursor_err_shown = True
                self.log(f"[{datetime.now():%H:%M:%S}] Remote cursor problem: {e}\n", "err")
        self.after(30 if busy else 250, self.cursor_tick)

    # ---- live view (stream:on / stream:off from the phone) ----
    def stream_start(self, preset):
        """Called from the action worker. Starts the capture thread, or changes the quality of the running one."""
        self.stream_preset = preset if preset in STREAM_PRESETS else "med"
        if self.stream_thread is not None and self.stream_thread.is_alive():
            return f"Live view quality set to {self.stream_preset}"
        if not self.pairing_string():
            return "not paired with a phone"
        evt = threading.Event()
        self.stream_stop_evt = evt
        self.stream_frames, self.stream_started = 0, time.time()
        self.stream_thread = threading.Thread(target=self._stream_loop, args=(evt,), daemon=True)
        self.stream_thread.start()
        self.events.put(("stream", self.cfg.get("room"), ("start", self.stream_preset)))
        return f"Live view started ({self.stream_preset} quality) - it stops when the phone stops watching"

    def stream_stop(self):
        evt = self.stream_stop_evt
        if evt is None or self.stream_thread is None or not self.stream_thread.is_alive():
            return "Live view was not running"
        evt.set()
        return "Live view stopped"

    def _stream_loop(self, stop):
        url, key, room = self.cfg.get("url"), self.cfg.get("key"), self.cfg.get("room")
        seq = int(time.time() * 1000)
        last_digest, last_sent, err_shown, reason = None, 0.0, False, "stopped from the phone"
        while not stop.is_set():
            max_w, quality, gap = STREAM_PRESETS.get(self.stream_preset, STREAM_PRESETS["med"])
            t0 = time.time()
            try:
                sw, sh, img = capture_frame(max_w, quality)
                digest = hashlib.sha1(img).digest()
                if digest != last_digest or t0 - last_sent > 4.0:     # unchanged screen: only a keep-alive frame every 4 s
                    seq = max(seq + 1, int(time.time() * 1000))
                    age = rpc(url, key, "put_frame", {"p_room": room, "p_seq": seq, "p_screen_w": sw, "p_screen_h": sh,
                                                      "p_image_b64": base64.b64encode(img).decode("ascii")}, timeout=20)
                    last_digest, last_sent = digest, t0
                    self.stream_frames += 1
                    err_shown = False
                    if age is not None and float(age) > STREAM_VIEWER_TIMEOUT_S and t0 - self.stream_started > STREAM_VIEWER_TIMEOUT_S:
                        reason = "the phone stopped watching"
                        break
            except Exception as e:
                if not err_shown:
                    err_shown = True
                    hint = " - run supabase/upgrade_v014.sql in Supabase" if "404" in str(e) else ""
                    self.events.put(("stream", room, ("error", f"{str(e)[:120]}{hint}")))
                if "404" in str(e):
                    reason = "the database needs supabase/upgrade_v014.sql"
                    break
                stop.wait(2.0)
                continue
            stop.wait(max(0.0, gap - (time.time() - t0)))
        self.events.put(("stream", room, ("end", reason)))

    def on_stream_event(self, kind, data):
        stamp = datetime.now().strftime("%H:%M:%S")
        if kind == "start":
            self.log(f"[{stamp}] \U0001F3A5 Live view started ({data} quality)\n", "ok")
            self.overlay_remote_activity()
        elif kind == "error":
            self.log(f"[{stamp}] ⚠ Live view: could not send a frame ({data})\n", "warn")
        elif kind == "end":
            self.log(f"[{stamp}] \U0001F3A5 Live view stopped: {data} ({self.stream_frames} frame(s) sent)\n", "dim")
        self.update_live_label()
        self.hb_force = True

    def update_live_label(self):
        if self.stream_thread is not None and self.stream_thread.is_alive():
            secs = max(1.0, time.time() - self.stream_started)
            self.live_lbl.config(text=f"Live view: ON ({self.stream_preset}, {self.stream_frames / secs:.1f} fps)", foreground=PAL["ok"])
        else:
            self.live_lbl.config(text="Live view: off", foreground=PAL["muted"])

    # ---- files sent to the phone (fetch:<req>|<path>) ----
    def fetch_request(self, req, path):
        self.send_q.put((req, path))

    def _send_loop(self):
        while True:
            req, path = self.send_q.get()
            url, key, room = self.cfg.get("url"), self.cfg.get("key"), self.cfg.get("room")
            try:
                self._send_file(req, path, url, key, room)
            except Exception as e:
                self.events.put(("send", room, (False, f"Sending {os.path.basename(path)} to the phone failed: {e}")))

    def _send_file(self, req, path, url, key, room):
        name = os.path.basename(path)
        fid = None
        try:
            size = os.path.getsize(path)                        # inside the try: a file deleted meanwhile is reported to the phone
            chunks = max(1, -(-size // FETCH_CHUNK))
            fid = int(rpc(url, key, "begin_pc_file", {"p_room": room, "p_req": req, "p_name": name[:255], "p_size": size,
                                                      "p_chunks": chunks}, timeout=20))
            h, total = hashlib.sha256(), 0
            with open(path, "rb") as f:
                for i in range(chunks):
                    data = f.read(FETCH_CHUNK)
                    h.update(data)
                    total += len(data)
                    b64 = base64.b64encode(data).decode("ascii")
                    last = None
                    for attempt in range(3):
                        try:
                            rpc(url, key, "put_pc_file_chunk", {"p_room": room, "p_id": fid, "p_idx": i, "p_data": b64}, timeout=90)
                            last = None
                            break
                        except Exception as e:
                            last = e
                            if "HTTP 4" in str(e):
                                break
                            time.sleep(1.0 + attempt)
                    if last is not None:
                        raise last
                if total != size or f.read(1):
                    raise RuntimeError("the file changed while it was being sent")
            if not rpc(url, key, "finish_pc_file", {"p_room": room, "p_id": fid, "p_sha256": h.hexdigest()}, timeout=30):
                raise RuntimeError("the server is missing some parts")
            self.events.put(("send", room, (True, f"Sent {name} ({fmt_size(size)}) to the phone")))
        except Exception as e:
            msg = str(e)
            if "404" in msg:
                msg += " - run supabase/upgrade_v014.sql in Supabase"
            if fid is not None:
                try:
                    rpc(url, key, "fail_pc_file", {"p_room": room, "p_id": fid, "p_note": msg[:200]}, timeout=15)
                except Exception:
                    pass
            else:                                               # the phone is waiting for a file row that will never come: tell it
                try:
                    rpc(url, key, "put_fs", {"p_room": room, "p_req": req,
                                             "p_body": _fs_reply(req, ok=False, op="fetch", err=msg[:200])}, timeout=15)
                except Exception:
                    pass
            raise RuntimeError(msg)

    # ---- settings added in v0.14 ----
    def save_fetch_setting(self):
        FetchState.enabled = bool(self.fetch_var.get())
        self.cfg["allow_fetch"] = FetchState.enabled
        save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Sending files to the phone: {'ON' if FetchState.enabled else 'OFF'}\n", "dim")

    def save_autostart_setting(self):
        on = bool(self.autostart_var.get())
        err = autostart_set(on)
        if err:
            messagebox.showerror(APP_NAME, f"Could not change 'Start with Windows': {err}")
            self.autostart_var.set(not on)
            return
        self.cfg["autostart"] = on
        save_cfg(self.cfg)
        self.log(f"[{datetime.now():%H:%M:%S}] Start with Windows: {'ON (opens minimized)' if on else 'OFF'}\n", "dim")

    def press_shortcut(self):
        text = " ".join(self.keys_var.get().lower().split())
        try:
            label = ", then ".join(combo_label(*c) for c in parse_keys(text))
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        self.cfg["last_keys"] = text
        self.delayed_action(f"keys:{text}", label, "click into the window first")

    def on_close(self):
        try:
            self.mcp_srv.stop()
        except Exception:
            pass
        ScopeState.sc.on = False
        try:
            self.scope_win.apply(ScopeState.sc.snapshot())
        except Exception:
            pass
        if self.lid_keep and IS_WIN:
            self._lid_set(False)                          # put the normal lid action back (it is applied again at the next start)
        InputLock.release()
        SystemCursor.restore()
        if self.rc_window is not None:
            try:
                self.rc_window.disconnect()
            except Exception:
                pass
        if self.rc_host is not None:
            self.rc_host.stop()
        if self.stream_stop_evt is not None:
            self.stream_stop_evt.set()
        try:
            if self.cfg.get("url"):
                save_cfg(self.cfg)
        except OSError:
            pass
        self.destroy()

    # ---- status report (online / charging / settings) -> phone ----
    # ---- the AI assistant (ai.py): settings, the road a command takes, and the chat shown on the phone ----
    AI_KEY_FILE = os.path.join(CFG_DIR, "ai_key.txt")           # the OLD single-key file (taken over by ai_keys.json); keys live ONLY on this PC and are never sent to the phone

    def ai_cfg(self):
        return {"provider": self.cfg.get("ai_provider", "gemini"), "model": self.cfg.get("ai_model") or ("gemma4:e4b" if self.cfg.get("ai_provider") == "ollama" else "gemini-3.8-flash"),
                "mode": self.cfg.get("ai_mode", "normal"), "max_steps": int(self.cfg.get("ai_steps", 12) or 12), "vision": bool(self.cfg.get("ai_vision", True)),
                "ollama_url": self.cfg.get("ai_ollama_url") or "http://localhost:11434", "gemini_base": self.cfg.get("ai_base") or None,
                "team": bool(self.cfg.get("ai_team", True)), "team_every": bool(self.cfg.get("ai_team_every", False)), "team_rounds": int(self.cfg.get("ai_team_rounds", 4) or 4),
                "team_models": dict(self.cfg.get("ai_team_models") or {})}

    def ai_key(self):
        """A key to talk to Google with (the pool picks the real one for each request); "" if there is none."""
        return self.key_pool.peek_key()

    def ai_run_cmd(self, text):
        """Called from the AI thread: run ONE command through the normal action road (same worker, same checks) and wait for the answer."""
        box, done = {}, threading.Event()

        def hook(res, delivery):
            box["res"] = res
            done.set()
        self.events.put(("aiexec", None, (text, hook)))
        if not done.wait(240):
            return False, "The PC did not answer in time.", None
        res = box.get("res")
        if res is None:
            return False, "not a command", None
        if res.ok and res.fs:
            return True, res.fs[1], None
        text_ = res.text
        head = ai.parse(text)[0]
        if res.ok and head in ("type", "typeat"):                              # typing runs in the background: a model must hear the real outcome
            TYPER.wait(60)
            if TYPER.error:
                return False, f"The typing stopped after {TYPER.typed} of {TYPER.total} characters: {TYPER.error}", None
            text_ = f"Typed {TYPER.typed} of {TYPER.total} characters" + (" (still typing: typing:status)" if TYPER.busy() else "")
        if res.ok and head == "copy":                                          # the exact text, so nobody has to read small letters off a picture
            clip = clipboard_get_text()
            if clip:
                text_ += "\nThe copied text, exactly: " + clip[:2000] + (" ...(cut)" if len(clip) > 2000 else "")
        if head in CONTROL_COMMANDS or head in ("type", "typeat"):             # say where the keys and clicks went: the most common mistake is the wrong window
            try:
                text_ += f" [front window: {desk.active_title()[:100] or 'none'}]"
            except Exception:
                pass
        return res.ok, text_, (res.preview if res.ok else None)

    AI_LOGS_KEPT = 50

    def _ai_log_line(self, row):
        """The training log: one file per task on this PC (what was asked, proposed, objected to, run). No pictures. The newest 50 are kept."""
        try:
            folder = os.path.join(CFG_DIR, "ai_logs")
            if "task" in row or self.ai_log_file is None:
                os.makedirs(folder, exist_ok=True)
                for old in sorted(f for f in os.listdir(folder) if f.endswith(".jsonl"))[: -(self.AI_LOGS_KEPT - 1)]:
                    os.remove(os.path.join(folder, old))
                self.ai_log_file = os.path.join(folder, f"{datetime.now():%Y%m%d_%H%M%S}.jsonl")
            with open(self.ai_log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": f"{datetime.now():%H:%M:%S}", **row}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def ai_context(self):
        lines = []
        if self.ai_screen:
            lines.append("Main screen about %dx%d." % self.ai_screen)     # (measured on the window thread: Tk must not be called from the AI thread)
        roots = [r for r in FsState.roots] if FsState.roots else []
        lines.append("Folders shared with the phone (the only places fs, extract, fetch and git work): " + ("; ".join(roots) if roots else "none shared yet"))
        if ExtractState.dirs:
            lines.append("Saved extract folders: " + "; ".join(ExtractState.dirs))
        if self.au_projects:
            lines.append("Projects for zip updates: " + ", ".join(f"{p['name']} ({'automatic' if p.get('auto') else 'manual'})" for p in self.au_projects[:12]))
        lines.append("Shortcuts in the Quick bar: " + (", ".join(f"{i.get('name') or i.get('target', '?')} (id {i.get('id', '?')})" for i in (self.quick_store.items or [])[:20]) or "none"))
        return "\n".join(lines)

    def _ai_on_shot(self, png):
        self.ai_png = png

    def _ai_pub_loop(self):
        """Keeps the phone's copy of the chat up to date (newest only; a burst of changes becomes one upload)."""
        while True:
            self.ai_pub_ev.wait()
            time.sleep(0.25)
            self.ai_pub_ev.clear()
            try:
                if not (self.cfg.get("url") and self.cfg.get("key") and self.cfg.get("room")) or not self.pairing_string():
                    continue
                body = self.ai_ctl.tr.to_json()
                ver, shot = json.loads(body)["v"], self.ai_ctl.tr.shot
                if (ver, shot) == self.ai_sent:
                    continue
                if shot != self.ai_sent[1] and self.ai_png:
                    rpc(self.cfg["url"], self.cfg["key"], "put_fs", {"p_room": self.cfg["room"], "p_req": "aishot",
                                                                     "p_body": base64.b64encode(self.ai_png).decode("ascii")}, timeout=30)
                rpc(self.cfg["url"], self.cfg["key"], "put_fs", {"p_room": self.cfg["room"], "p_req": "aichat", "p_body": body}, timeout=30)
                self.ai_sent = (ver, shot)
                self.hb_force = True                             # the phone's tab badge (waiting for your OK) follows quickly
            except Exception:
                self.ai_pub_ev.set()                             # try again in a moment
                time.sleep(3)

    def status_dict(self):
        p = self.power or {}
        return {"v": APP_VERSION, "bat": p.get("percent"), "hb": p.get("has_battery"), "ac": p.get("ac"), "chg": p.get("charging"),
                "ov": self.overlay_on, "ovs": self.overlay_delay, "ovv": self.overlay_win is not None,
                "aw": self.awake_on, "awd": self.awake_screen, "lid": self.lid_keep, "qb": self.quick_bar.visible, "qo": self.quick_open_req,
                "lk": InputLock.armed, "lke": InputLock.engaged, "lki": InputLock.idle_s,
                "lkm": self.manual_until is not None, "lkr": self.manual_left(), "rc": bool(self.rc_host and self.rc_host.session),
                "st": self.stream_thread is not None and self.stream_thread.is_alive(), "stp": self.stream_preset,
                "cu": self.cursor_on, "nm": self.remote_name,
                "aie": 1 if AiState.master else 0, "aib": 1 if self.ai_ctl.busy() else 0, "aip": 1 if self.ai_ctl.tr.pend else 0,
                "aup": [[p["name"], 1 if p.get("auto") else 0] for p in self.au_projects[:12]],
                "auj": [[j.id, j.zipname[:40], j.pname if j.project else "", 1 if (j.project is not None and j.message is None) else 0, j.state, j.status[:60]] for j in self.au.active()[:6]]}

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

    # ---- AI tab: talk to the assistant, pick the model, say how careful it must be ----
    AI_MODES = (("normal", "Ask me only before risky commands (recommended)"), ("strict", "Ask me before everything except looking"), ("free", "Never ask (I accept the risk)"))
    AI_MODELS = {"gemini": ("gemini-3.8-flash", "gemini-4-hydrogen", "gemini-3.5-flash-lite"), "ollama": ("gemma4:e4b", "gemma4:e2b", "gemma4")}

    def build_ai_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame")
        self.pages["ai"] = tab
        self.notebook.add(tab, text="  AI  ")
        self.ai_shown_ver = -1
        top = ttk.Frame(tab, style="Card.TFrame")
        top.pack(fill="x", padx=10, pady=(8, 2))
        self.autowrap(ttk.Label(top, style="CardMuted.TLabel", justify="left", text=(
            "Tell the AI what to do here or from the phone's AI tab. It looks at the screen and gives this PC the same commands the phone gives, one at a time, "
            "and every step is shown. Gemini (cloud) sends your messages, command results and screenshots to Google; Ollama keeps everything on this PC. "
            "Never leave passwords on the screen while the AI is working."))).pack(fill="x")
        row = ttk.Frame(tab, style="Card.TFrame")
        row.pack(fill="x", padx=10, pady=(6, 2))
        self.ai_provider_var = tk.StringVar(value="Gemini (cloud)" if self.cfg.get("ai_provider", "gemini") != "ollama" else "Ollama (this PC)")
        self.ai_model_var = tk.StringVar(value=self.ai_cfg()["model"])
        self.ai_mode_var = tk.StringVar(value=dict(self.AI_MODES).get(self.cfg.get("ai_mode", "normal"), self.AI_MODES[0][1]))
        self.ai_vision_var = tk.BooleanVar(value=bool(self.cfg.get("ai_vision", True)))
        self.ai_phone_var = tk.BooleanVar(value=bool(self.cfg.get("ai_phone", True)))
        self.ai_steps_var = tk.StringVar(value=str(self.cfg.get("ai_steps", 12)))
        ttk.Label(row, text="Model from", style="CardMuted.TLabel").pack(side="left")
        pbox = ttk.Combobox(row, textvariable=self.ai_provider_var, values=("Gemini (cloud)", "Ollama (this PC)"), state="readonly", width=16)
        pbox.pack(side="left", padx=(4, 10))
        pbox.bind("<<ComboboxSelected>>", lambda e: self.ai_provider_changed())
        ttk.Label(row, text="Model", style="CardMuted.TLabel").pack(side="left")
        self.ai_model_box = ttk.Combobox(row, textvariable=self.ai_model_var, values=self.AI_MODELS["gemini"], width=22)
        self.ai_model_box.pack(side="left", padx=(4, 10))
        ttk.Label(row, text="Max steps", style="CardMuted.TLabel").pack(side="left")
        ttk.Spinbox(row, from_=1, to=40, textvariable=self.ai_steps_var, width=4).pack(side="left", padx=4)
        row2 = ttk.Frame(tab, style="Card.TFrame")
        row2.pack(fill="x", padx=10, pady=2)
        ttk.Label(row2, text="Gemini API keys", style="CardMuted.TLabel").pack(side="left")
        self.ai_key_var, self.ai_key_name_var = tk.StringVar(value=""), tk.StringVar(value="")
        self.ai_key_entry = ttk.Entry(row2, textvariable=self.ai_key_var, show="\u2022", width=30)
        self.ai_key_entry.pack(side="left", padx=(4, 4))
        self.ai_key_name_entry = ttk.Entry(row2, textvariable=self.ai_key_name_var, width=11)
        self.ai_key_name_entry.pack(side="left", padx=(0, 4))
        Tooltip(self.ai_key_name_entry, "A name for this key (optional), e.g. the Google account it belongs to")
        self.ai_key_add_btn = ttk.Button(row2, text="Add key", width=9, command=self.ai_key_add)
        self.ai_key_add_btn.pack(side="left")
        self.ai_key_entry.bind("<Return>", lambda _e: self.ai_key_add())
        ttk.Button(row2, text="Test connection", width=15, command=self.ai_test).pack(side="right")
        ttk.Button(row2, text="Save settings", width=14, style="Accent.TButton", command=self.ai_save_settings).pack(side="right", padx=6)
        kr = ttk.Frame(tab, style="Card.TFrame")
        kr.pack(fill="x", padx=10, pady=(0, 2))
        self.ai_key_tree = ttk.Treeview(kr, columns=("key", "state", "used"), height=2, selectmode="browse")
        self.ai_key_tree.heading("#0", text="Key"); self.ai_key_tree.heading("key", text="Ends with"); self.ai_key_tree.heading("state", text="Now"); self.ai_key_tree.heading("used", text="Today")
        self.ai_key_tree.column("#0", width=170, stretch=False); self.ai_key_tree.column("key", width=70, stretch=False)
        self.ai_key_tree.column("state", width=190); self.ai_key_tree.column("used", width=60, stretch=False)
        self.ai_key_tree.tag_configure("current", font=(UI_FONT, 9, "bold"))
        self.ai_key_tree.tag_configure("bad", foreground=PAL["err"])
        self.ai_key_tree.tag_configure("rest", foreground=PAL["warn"])
        self.ai_key_tree.tag_configure("off", foreground=PAL["muted"])
        self.ai_key_tree.pack(side="left", fill="x", expand=True)
        kb = ttk.Frame(kr, style="Card.TFrame")
        kb.pack(side="left", padx=(6, 0), anchor="n")
        for i, (text, op) in enumerate((("Use now", "use"), ("On / off", "toggle"), ("Remove", "remove"), ("Up", "up"), ("Down", "down"), ("Reset limits", "reset"))):
            ttk.Button(kb, text=text, width=11, command=lambda o=op: self.ai_key_action(o)).grid(row=i // 3, column=i % 3, padx=1, pady=1)
        kr2 = ttk.Frame(tab, style="Card.TFrame")
        kr2.pack(fill="x", padx=10, pady=(0, 2))
        self.ai_rpm_var = tk.StringVar(value=str(self.key_pool.rpm))
        ttk.Label(kr2, text="Move to the next key before one gets more than", style="CardMuted.TLabel").pack(side="left")
        ttk.Spinbox(kr2, from_=0, to=600, textvariable=self.ai_rpm_var, width=4).pack(side="left", padx=4)
        ttk.Label(kr2, text="requests a minute (0 = only after a limit is hit).  ", style="CardMuted.TLabel").pack(side="left")
        self.ai_key_state = ttk.Label(kr2, text="", style="CardMuted.TLabel")
        self.ai_key_state.pack(side="left")
        self.after(300, self.ai_keys_refresh)
        row3 = ttk.Frame(tab, style="Card.TFrame")
        row3.pack(fill="x", padx=10, pady=2)
        self.ai_mode_box = ttk.Combobox(row3, textvariable=self.ai_mode_var, values=[t for _, t in self.AI_MODES], state="readonly", width=40)
        self.ai_mode_box.pack(side="left")
        ttk.Checkbutton(row3, text="AI may see screenshots", variable=self.ai_vision_var, style="Card.TCheckbutton").pack(side="left", padx=10)
        ttk.Checkbutton(row3, text="Phone may talk to the AI", variable=self.ai_phone_var, style="Card.TCheckbutton").pack(side="left")
        self.ai_float_var = tk.BooleanVar(value=bool(self.cfg.get("ai_float", False)))
        ttk.Checkbutton(row3, text="Floating AI icon", variable=self.ai_float_var, style="Card.TCheckbutton", command=self.float_toggle).pack(side="left", padx=10)
        self.ai_thoughts_var = tk.BooleanVar(value=bool(self.cfg.get("ai_show_thoughts", True)))
        ttk.Checkbutton(row3, text="Show thoughts", variable=self.ai_thoughts_var, style="Card.TCheckbutton", command=self.ai_thoughts_toggle).pack(side="left")
        ttk.Button(row3, text="Thoughts & memory...", command=self.ai_memory_dialog).pack(side="right")
        row4 = ttk.Frame(tab, style="Card.TFrame")
        row4.pack(fill="x", padx=10, pady=2)
        self.ai_team_var = tk.BooleanVar(value=self.ai_cfg()["team"])
        ttk.Checkbutton(row4, text="AI team: more models check the work and must agree before anything is changed", variable=self.ai_team_var, style="Card.TCheckbutton",
                        command=self.ai_team_toggle).pack(side="left")
        ttk.Button(row4, text="\u2605 Your AI team...", style="Accent.TButton", command=self.crew_window).pack(side="right")
        self.ai_note = self.note(tab, "", pad=(2, 2), indent=10)
        self.ai_log = tk.Text(tab, state="disabled", wrap="word", font=(UI_FONT, 10), relief="flat", borderwidth=0, height=10,
                              background=PAL["card"], foreground=PAL["text"], padx=12, pady=8, spacing1=2, spacing3=2, highlightthickness=0)
        self.ai_log.pack(fill="both", expand=True, padx=10, pady=(4, 2))
        for tag, color in (("u", PAL["accent"]), ("a", PAL["text"]), ("c", PAL["muted"]), ("o", PAL["ok"]), ("x", PAL["err"]), ("s", PAL["warn"]), ("t", PAL["muted"])):
            self.ai_log.tag_configure(tag, foreground=color)
        self.ai_log.tag_configure("t", font=(UI_FONT, 9, "italic"), lmargin1=14, lmargin2=14)
        self.ai_log.tag_configure("u", font=(UI_FONT, 10, "bold"))
        self.ai_approve_bar = ttk.Frame(tab, style="Card.TFrame")
        self.ai_approve_lbl = ttk.Label(self.ai_approve_bar, text="", style="CardMuted.TLabel", wraplength=560, justify="left")
        self.ai_approve_lbl.pack(side="left", fill="x", expand=True)
        ttk.Button(self.ai_approve_bar, text="Deny", command=lambda: self.ai_ctl.answer(False)).pack(side="right", padx=(6, 0))
        ttk.Button(self.ai_approve_bar, text="Allow", style="Accent.TButton", command=lambda: self.ai_ctl.answer(True)).pack(side="right")
        self.ai_bar = ttk.Frame(tab, style="Card.TFrame")
        self.ai_bar.pack(fill="x", padx=10, pady=(2, 10))
        self.ai_input = ttk.Entry(self.ai_bar)
        self.ai_input.pack(side="left", fill="x", expand=True)
        self.ai_input.bind("<Return>", lambda e: self.ai_send())
        ttk.Button(self.ai_bar, text="Send", style="Accent.TButton", command=self.ai_send).pack(side="left", padx=6)
        ttk.Button(self.ai_bar, text="Stop", command=lambda: self.ai_ctl.stop()).pack(side="left")
        ttk.Button(self.ai_bar, text="New chat", command=self.ai_new_chat).pack(side="left", padx=6)
        self.ai_provider_changed(keep_model=True)
        self.after(400, self.ai_refresh)

    # ---- the floating AI icon / chat window ----
    def ai_thoughts_toggle(self):
        self.cfg["ai_show_thoughts"] = bool(self.ai_thoughts_var.get())
        self.save_cfg_now()
        self.ai_shown_ver = -1

    def ai_team_toggle(self):
        self.cfg["ai_team"] = bool(self.ai_team_var.get())
        self.save_cfg_now()

    # ---- your own teammates (crew.py, crewwin.py)
    def crew_pool(self, mid):
        return ai.KeyPool(os.path.join(CFG_DIR, f"ai_keys_{mid}.json"), rpm=int(self.cfg.get("ai_rpm", 8) or 0))

    def crew_window(self):
        old = getattr(self, "hq_win", None)
        if old is not None and old.win.winfo_exists():
            old.win.lift()
            old.draw()
            return
        self.hq_win = crewwin.TeamWindow(self)

    def crew_save(self, member, text, keys=(), model=""):
        """Add or change a teammate: its card, its instructions, new keys [(key, name)] and its model. -> (member or None, message)."""
        m, msg = self.crew.put(member)
        if m is None:
            return None, msg
        try:
            self.guide.write_member(m["id"], text)
        except OSError as e:
            if not member.get("id"):
                self.crew.remove(m["id"])
            return None, f"Could not save the instructions: {e}"
        pool = self.role_pools.setdefault(m["id"], self.crew_pool(m["id"]))
        for key, name in keys:
            pool.add(key, name)
        models = dict(self.cfg.get("ai_team_models") or {})
        models.pop(m["id"], None)
        self.cfg["ai_team_models"] = {**models, **({m["id"]: model} if model else {})}
        self.save_cfg_now()
        self.team_dialog_close()
        return m, msg

    def crew_remove(self, mid):
        self.crew.remove(mid)
        self.role_pools.pop(mid, None)
        self.guide.remove_member(mid)
        try:
            os.remove(os.path.join(CFG_DIR, f"ai_keys_{mid}.json"))
        except OSError:
            pass
        self.cfg["ai_team_models"] = {k: v for k, v in (self.cfg.get("ai_team_models") or {}).items() if k != mid}
        self.save_cfg_now()
        self.team_dialog_close()

    def crew_open_text(self, role):
        """Open one instruction file in the editor (made first when it is not there yet)."""
        try:
            if not os.path.exists(self.guide.path(role)):
                self.guide.write_member(role, self.guide.text(role))
            open_path(self.guide.path(role))
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not open the instructions:\n{e}", parent=self.hq_win.win)

    def team_dialog_close(self):
        """Its tabs are made when it opens: after a change in the team it has to be opened again."""
        old = getattr(self, "team_win", None)
        if old is not None and old.winfo_exists():
            old.destroy()

    def ai_team_dialog(self, show=None):
        """The models that check the operator, and your own teammates: their model and their own keys, how strict they are, and the instruction files. show = the tab to open."""
        old = getattr(self, "team_win", None)
        if old is not None and old.winfo_exists():
            old.lift()
            if show in self.team_tabs:
                old.nametowidget(self.team_tabs[show].master).select(self.team_tabs[show])
            return
        win = self.team_win = tk.Toplevel(self)
        win.title("AI team: keys, models and rules")
        win.geometry("+60+10")                       # (as large as its content needs)
        win.configure(background=PAL["bg"])
        cfg = self.ai_cfg()
        body = ttk.Frame(win, style="Card.TFrame")
        body.pack(fill="both", expand=True, padx=10, pady=10)
        ttk.Label(body, style="CardMuted.TLabel", justify="left", wraplength=760, text=(
            "The operator (the model on the AI tab) proposes a step or a short sequence. The reviewer compares its reasoning with the instructions and the screen, the planner "
            "watches how the task is broken into steps, and the advocate works out from the whole chat what you want, keeps the team on it and decides whether the task is complete. "
            "A step runs when they agree; if they cannot, you decide. Each has its own keys and switches between them by itself. "
            "Without keys of its own a model uses the operator's. Your own teammates have a tab here too.")).pack(fill="x", padx=10, pady=(8, 4))
        model_vars, trees = {}, {}

        def draw():
            for role, tree in trees.items():
                sel = tree.selection()
                tree.delete(*tree.get_children())
                for r in self.role_pools[role].rows():
                    tree.insert("", "end", iid=r["id"], text=("\u25B6 " if r["current"] else "   ") + r["label"], values=(r["tail"], r["state"] + (", " + r["detail"] if r["detail"] else ""), r["used"]))
                if sel and tree.exists(sel[0]):
                    tree.selection_set(sel[0])

        def again():
            if win.winfo_exists():
                draw()
                win.after(2000, again)

        tabs = ttk.Notebook(body)                    # one tab per role: three lists below each other do not fit a small screen
        tabs.pack(fill="x", padx=10, pady=(6, 0))
        self.team_tabs = {}
        names = {**team.LABEL, **{m["id"]: m["name"] for m in self.crew.members}}
        for role, what in (("reviewer", "checks the thinking"), ("planner", "breaks tasks into steps"), ("advocate", "speaks for you, decides what is complete"),
                           *((m["id"], crewwin.tagline(m["powers"])) for m in self.crew.members)):
            pool = self.role_pools[role]
            page = ttk.Frame(tabs, style="Card.TFrame")
            tabs.add(page, text=names[role])
            self.team_tabs[role] = page
            head = ttk.Frame(page, style="Card.TFrame")
            head.pack(fill="x", padx=10, pady=(8, 2))
            ttk.Label(head, text=f"{names[role]} ({what})", style="Card.TLabel", font=(UI_FONT, 10, "bold")).pack(side="left")
            mv = model_vars[role] = tk.StringVar(value=(cfg["team_models"].get(role) or ""))
            ttk.Combobox(head, textvariable=mv, values=("",) + tuple(self.AI_MODELS["ollama" if cfg["provider"] == "ollama" else "gemini"]), width=24).pack(side="right")
            ttk.Label(head, text="Model (empty = the operator's)", style="CardMuted.TLabel").pack(side="right", padx=6)
            mid = ttk.Frame(page, style="Card.TFrame")
            mid.pack(fill="x", padx=10)
            tree = trees[role] = ttk.Treeview(mid, columns=("key", "state", "used"), height=4, selectmode="browse")
            for col, title, width in (("#0", "Key", 150), ("key", "Ends with", 70), ("state", "Now", 210), ("used", "Today", 50)):
                tree.heading(col, text=title)
                tree.column(col, width=width, stretch=col == "state")
            tree.pack(side="left", fill="x", expand=True)
            kb = ttk.Frame(mid, style="Card.TFrame")
            kb.pack(side="left", padx=(6, 0), anchor="n")

            def act(op, pool=pool, tree=tree):
                sel = tree.selection()
                if op == "reset":
                    msg = pool.reset()[1]
                elif not sel:
                    msg = "Click a key in the list first."
                elif op == "use":
                    msg = pool.use(sel[0])[1]
                elif op == "toggle":
                    msg = pool.set_on(sel[0], next(r["state"] for r in pool.rows() if r["id"] == sel[0]) == "off")[1]
                elif messagebox.askyesno(APP_NAME, "Remove this key from this PC?", parent=win):
                    msg = pool.remove(sel[0])[1]
                else:
                    return
                info.config(text=msg)
                draw()
            for i, (text, op) in enumerate((("Use now", "use"), ("On / off", "toggle"), ("Remove", "remove"), ("Reset limits", "reset"))):
                ttk.Button(kb, text=text, width=11, command=lambda o=op, a=act: a(o)).grid(row=i // 2, column=i % 2, padx=1, pady=1)
            add = ttk.Frame(page, style="Card.TFrame")
            add.pack(fill="x", padx=10, pady=(2, 8))
            kv, nv = tk.StringVar(), tk.StringVar()
            ttk.Label(add, text="New key", style="CardMuted.TLabel").pack(side="left")
            ttk.Entry(add, textvariable=kv, show="\u2022", width=34).pack(side="left", padx=4)
            ttk.Label(add, text="Name", style="CardMuted.TLabel").pack(side="left")
            ttk.Entry(add, textvariable=nv, width=12).pack(side="left", padx=4)

            def add_key(pool=pool, kv=kv, nv=nv):
                ok, msg = pool.add(kv.get(), nv.get())
                if ok:
                    kv.set("")
                    nv.set("")
                info.config(text=msg)
                draw()
            ttk.Button(add, text="Add key", command=add_key).pack(side="left")

        if show in self.team_tabs:
            tabs.select(self.team_tabs[show])
        opt = ttk.Frame(body, style="Card.TFrame")
        opt.pack(fill="x", padx=10, pady=(12, 2))
        every = tk.BooleanVar(value=cfg["team_every"])
        ttk.Checkbutton(opt, text="Check every step, also when the operator only looks (uses more requests)", variable=every, style="Card.TCheckbutton").pack(side="left")
        rounds = tk.StringVar(value=str(cfg["team_rounds"]))
        ttk.Spinbox(opt, from_=1, to=10, textvariable=rounds, width=3).pack(side="right")
        ttk.Label(opt, text="You decide after this many objections", style="CardMuted.TLabel").pack(side="right", padx=6)

        ttk.Label(body, text="Instructions", style="Card.TLabel", font=(UI_FONT, 10, "bold")).pack(anchor="w", padx=10, pady=(12, 0))
        ttk.Label(body, style="CardMuted.TLabel", justify="left", wraplength=760, text=(
            "Plain text files, read again at the start of every task: edit and save, no restart needed. lessons.md is yours; suggested.md holds what the team proposes, "
            "and is used only after you move a line to lessons.md.")).pack(fill="x", padx=10)
        lr = ttk.Frame(body, style="Card.TFrame")
        lr.pack(fill="x", padx=10, pady=4)
        lv = tk.StringVar()
        ttk.Entry(lr, textvariable=lv).pack(side="left", fill="x", expand=True)

        def add_lesson():
            ok, msg = self.guide.add_lesson(lv.get())
            if ok:
                lv.set("")
            info.config(text=msg)
        ttk.Button(lr, text="Add lesson", command=add_lesson).pack(side="left", padx=(6, 0))
        info = ttk.Label(body, text="", style="CardMuted.TLabel", wraplength=760, justify="left")

        def latest():
            info.config(text="Looking for newer instructions...")

            def work():
                msg = self.guide.update_from_web()[1]
                self.after(0, lambda: info.winfo_exists() and info.config(text=msg))
            threading.Thread(target=work, daemon=True).start()

        def save():
            self.cfg["ai_team_models"] = {r: v.get().strip() for r, v in model_vars.items() if v.get().strip()}
            self.cfg["ai_team_every"] = bool(every.get())
            try:
                self.cfg["ai_team_rounds"] = max(1, min(10, int(rounds.get())))
            except ValueError:
                self.cfg["ai_team_rounds"] = 4
            self.save_cfg_now()
            info.config(text="Saved.")
        foot = ttk.Frame(body, style="Card.TFrame")
        foot.pack(fill="x", padx=10, pady=6)
        ttk.Button(foot, text="Open instructions folder", command=lambda: open_path(self.guide.folder)).pack(side="left")
        ttk.Button(foot, text="Get latest", command=latest).pack(side="left", padx=6)
        ttk.Button(foot, text="Save", style="Accent.TButton", command=save).pack(side="right")
        info.pack(fill="x", padx=10, pady=(0, 6))
        again()

    def ai_memory_dialog(self):
        """The AI's notes: see, add, remove. (The AI saves notes itself when you tell it what you like or do not want.)"""
        win = getattr(self, "_mem_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            return
        mem = self.ai_memory
        win = self._mem_win = tk.Toplevel(self)
        win.title("Thoughts & memory")
        win.configure(background=PAL["card"])
        win.geometry("640x460")
        win.transient(self)
        ttk.Label(win, style="CardMuted.TLabel", justify="left", wraplength=600, text=(
            "What the AI keeps in mind between chats. 'You like' and 'You do not want' notes steer what it does; facts are lasting details about you or this PC; "
            "'This task' notes are scratch for the job at hand and go with a new chat. Notes never change the approval rules, and the AI never saves passwords. "
            "Its thoughts show in the chat (and the floating window).")).pack(fill="x", padx=12, pady=(10, 4))
        box = ttk.Frame(win, style="Card.TFrame")
        box.pack(fill="both", expand=True, padx=12, pady=4)
        tree = ttk.Treeview(box, columns=("kind", "text", "by"), show="headings", selectmode="extended")
        for col, w, t in (("kind", 110, "Kind"), ("text", 400, "Note"), ("by", 50, "By")):
            tree.heading(col, text=t)
            tree.column(col, width=w, stretch=(col == "text"))
        sb = ttk.Scrollbar(box, command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)

        def draw():
            sel = set(tree.selection())
            tree.delete(*tree.get_children())
            for m in list(mem.items):
                tree.insert("", "end", iid=m["id"], values=(ai.Memory.KINDS[m["kind"]], m["text"], m["by"]))
                if m["id"] in sel:
                    tree.selection_add(m["id"])

        add = ttk.Frame(win, style="Card.TFrame")
        add.pack(fill="x", padx=12, pady=4)
        kinds = {v: k for k, v in ai.Memory.KINDS.items()}
        kv, tv = tk.StringVar(value=ai.Memory.KINDS["like"]), tk.StringVar()
        ttk.Combobox(add, textvariable=kv, values=list(kinds), state="readonly", width=16).pack(side="left")
        ent = ttk.Entry(add, textvariable=tv)
        ent.pack(side="left", fill="x", expand=True, padx=6)

        def do_add(_e=None):
            ok, msg = mem.add(kinds[kv.get()], tv.get(), "you")
            self.show_banner(msg[:120], "ok" if ok else "err", 3000)
            if ok:
                tv.set("")
            draw()

        ent.bind("<Return>", do_add)
        ttk.Button(add, text="Add note", style="Accent.TButton", command=do_add).pack(side="left")
        bar = ttk.Frame(win, style="Card.TFrame")
        bar.pack(fill="x", padx=12, pady=(2, 10))

        def remove():
            for iid in tree.selection():
                mem.forget(iid)
            draw()

        def clear_all():
            if mem.items and messagebox.askyesno(APP_NAME, "Remove ALL notes the AI keeps?", parent=win):
                mem.clear()
                draw()

        ttk.Button(bar, text="Remove selected", command=remove).pack(side="left")
        ttk.Button(bar, text="Clear all", command=clear_all).pack(side="left", padx=6)
        wv = tk.BooleanVar(value=mem.ai_may_write)

        def set_w():
            mem.ai_may_write = bool(wv.get())
            self.cfg["ai_memory_write"] = mem.ai_may_write
            self.save_cfg_now()

        ttk.Checkbutton(bar, text="The AI may save notes by itself", variable=wv, command=set_w, style="Card.TCheckbutton").pack(side="right")
        draw()

        def tick():
            if win.winfo_exists():
                if getattr(win, "_ver", None) != mem.ver:
                    win._ver = mem.ver
                    draw()
                win.after(1000, tick)

        tick()

    def save_ai_master(self):
        self.cfg["ai_enabled"] = bool(self.ai_master_var.get())
        self.save_cfg_now()
        self.ai_apply_enabled()

    def ai_apply_enabled(self):
        """Show or hide everything of the AI according to Settings > AI assistant."""
        if not ED["ai"]:
            return
        on = bool(self.cfg.get("ai_enabled", False))
        AiState.master = on
        if getattr(self.ai_ctl.tr, "off", None) is not (not on):
            self.ai_ctl.tr.off = not on                                 # the phone's AI tab says "switched off on the PC"
            self.ai_ctl.tr.ver += 1
            self.ai_pub_ev.set()
        tab = self.pages["ai"]
        try:
            shown = self.notebook.tab(tab, "state") != "hidden"
            if on and not shown:
                self.notebook.add(tab)
            elif not on and shown:
                self.notebook.hide(tab)
        except tk.TclError:
            pass
        if not on:
            self.ai_ctl.stop()
        self.float_apply()

    def float_toggle(self):
        self.cfg["ai_float"] = bool(self.ai_float_var.get())
        self.save_cfg_now()
        self.float_apply()

    def float_apply(self):
        if not ED["ai"]:
            return
        want = bool(self.cfg.get("ai_float", False)) and AiState.master
        if want and self.float_ai is None:
            self.float_ai = floatwin.FloatAI(self, self.ai_ctl, PAL, UI_FONT, self.float_pos_get, self.float_pos_set, open_main=self.float_open_main, hide_cb=self.float_hide_cb)
            self.float_ai.show()
        elif not want and self.float_ai is not None:
            self.float_ai.close()
            self.float_ai = None

    def float_pos_get(self):
        x, y = self.cfg.get("ai_float_x"), self.cfg.get("ai_float_y")
        return (int(x), int(y)) if x is not None and y is not None else None

    def float_pos_set(self, x, y):
        self.cfg["ai_float_x"], self.cfg["ai_float_y"] = int(x), int(y)
        self.save_cfg_now()

    def float_open_main(self):
        self.deiconify()
        self.lift()
        try:
            self.notebook.select(self.pages["ai"])
        except Exception:
            pass

    def float_hide_cb(self):
        self.ai_float_var.set(False)
        self.float_toggle()

    def ai_keys_draw(self):
        tree = self.ai_key_tree
        sel = tree.selection()
        rows = self.key_pool.rows()
        tree.delete(*tree.get_children())
        for r in rows:
            tags = ["current"] if r["current"] else []
            tags.append({"invalid": "bad", "off": "off", "cooling": "rest", "daily": "rest", "busy": "rest"}.get(r["state"], ""))
            now = {"ready": "ready", "off": "switched off", "invalid": "refused: " + r["detail"], "cooling": r["detail"], "daily": "daily limit, " + r["detail"],
                   "busy": "resting a moment (per-minute budget)"}.get(r["state"], r["state"])
            tree.insert("", "end", iid=r["id"], text=("\u25B6 " if r["current"] else "   ") + r["label"], values=(r["tail"], now, r["used"]), tags=tags)
        if sel and tree.exists(sel[0]):
            tree.selection_set(sel[0])
        ready = sum(1 for r in rows if r["state"] in ("ready", "busy"))
        if not self.ai_provider_var.get().startswith("Ollama"):
            self.ai_key_state.config(text=(f"{ready} of {len(rows)} keys ready. Keys from the same Google project share one limit." if rows
                                           else "No key yet: a free one comes from Google AI Studio."))

    def ai_keys_refresh(self):
        """Redraws the key list every 2 s while the AI tab is on screen (keys change state while the AI works)."""
        try:
            if self.ai_key_tree.winfo_ismapped() or not self.ai_key_tree.get_children():
                self.ai_keys_draw()
        except tk.TclError:
            return
        self.after(2000, self.ai_keys_refresh)

    def ai_key_add(self):
        ok, msg = self.key_pool.add(self.ai_key_var.get(), self.ai_key_name_var.get())
        if ok:
            self.ai_key_var.set("")
            self.ai_key_name_var.set("")
        self.show_banner(msg, "ok" if ok else "err", 5000)
        self.ai_keys_refresh_now()

    def ai_keys_refresh_now(self):
        self.ai_keys_draw()

    def ai_key_action(self, op):
        sel = self.ai_key_tree.selection()
        pool = self.key_pool
        if op == "reset":
            self.show_banner(pool.reset()[1], "ok", 3000)
        elif not sel:
            self.show_banner("Click a key in the list first.", "warn", 3000)
            return
        else:
            kid = sel[0]
            rows = {r["id"]: r for r in pool.rows()}
            if op == "use":
                ok, msg = pool.use(kid)
            elif op == "toggle":
                ok, msg = pool.set_on(kid, rows[kid]["state"] == "off")
            elif op in ("up", "down"):
                ok, msg = pool.move(kid, -1 if op == "up" else 1)
            else:
                if not messagebox.askyesno(APP_NAME, f"Remove the key '{rows[kid]['label']}' from this PC?"):
                    return
                ok, msg = pool.remove(kid)
            self.show_banner(msg, "ok" if ok else "err", 3000)
        self.ai_keys_refresh_now()

    def ai_provider_changed(self, keep_model=False):
        ollama = self.ai_provider_var.get().startswith("Ollama")
        self.ai_model_box.configure(values=self.AI_MODELS["ollama" if ollama else "gemini"])
        if not keep_model:
            self.ai_model_var.set(self.AI_MODELS["ollama" if ollama else "gemini"][0])
        for w in (self.ai_key_entry, self.ai_key_name_entry, self.ai_key_add_btn):
            w.configure(state="disabled" if ollama else "normal")
        if ollama:
            self.ai_key_state.config(text="Ollama needs no key.")
        self.ai_note.config(text=("Ollama must be installed and running on this PC (ollama.com) with the model downloaded: ollama pull gemma4:e4b. "
                                  "Small local models are slower and make more mistakes than Gemini." if ollama else
                                  "Get a free key at aistudio.google.com. The free tier has low request limits (a few per minute), so a long task may pause and wait."))

    def ai_save_settings(self):
        ollama = self.ai_provider_var.get().startswith("Ollama")
        self.cfg["ai_provider"] = "ollama" if ollama else "gemini"
        self.cfg["ai_model"] = self.ai_model_var.get().strip()
        self.cfg["ai_mode"] = next((k for k, t in self.AI_MODES if t == self.ai_mode_var.get()), "normal")
        self.cfg["ai_vision"] = bool(self.ai_vision_var.get())
        self.cfg["ai_phone"] = bool(self.ai_phone_var.get())
        AiState.enabled = self.cfg["ai_phone"]
        try:
            self.cfg["ai_steps"] = max(1, min(40, int(self.ai_steps_var.get())))
        except ValueError:
            self.cfg["ai_steps"] = 12
        try:
            self.key_pool.set_rpm(int(self.ai_rpm_var.get()))
            for p in self.role_pools.values():
                p.set_rpm(self.key_pool.rpm)
            self.cfg["ai_rpm"] = self.key_pool.rpm
        except ValueError:
            pass
        if self.ai_key_var.get().strip() and not ollama:
            self.ai_key_add()                                            # a key typed but not added yet is added now
        self.save_cfg_now()
        self.ai_provider_changed(keep_model=True)
        self.show_banner("AI settings saved", "ok", 4000)

    def ai_test(self):
        self.ai_save_settings()
        cfg = self.ai_cfg()
        pool = self.key_pool

        def work():
            try:
                if cfg["provider"] == "ollama":
                    names = ai.make_provider(cfg, "").models()
                    msg = f"Connected. {len(names)} models available."
                    self.after(0, lambda: self.show_banner(msg[:160], "ok", 9000))
                    return
                entries = pool.entries()
                if not entries:
                    raise ai.ProviderError("There is no Gemini API key yet. Add one (free from Google AI Studio).", fatal=True)
                good, notes, want = 0, [], cfg["model"]
                for k in entries:
                    try:
                        names = ai.make_provider(cfg, k["key"]).models()
                        if want in names:
                            good += 1
                        else:
                            notes.append(f"'{want}' is not available. Try: " + ", ".join(n for n in names if "flash" in n or "gemma" in n)[:120])
                    except ai.ProviderError as e:
                        if e.kind == "badkey":
                            pool.report_bad(k["id"], str(e))
                        elif e.kind == "limit":
                            pool.report_limit(k["id"], e.retry_after, e.daily)
                        notes.append(f"{k['label']}: {str(e)[:70]}")
                msg = f"{good} of {len(entries)} keys work." + ("  " + "  |  ".join(dict.fromkeys(notes)) if notes else "")
                self.after(0, lambda: self.show_banner(msg[:200], "ok" if good == len(entries) else ("warn" if good else "err"), 10000))
            except ai.ProviderError as e:
                self.after(0, lambda: self.show_banner(str(e)[:160], "err", 9000))
        threading.Thread(target=work, daemon=True).start()

    def ai_send(self):
        text = self.ai_input.get().strip()
        if not text:
            return
        ok, msg = self.ai_ctl.ask(text)
        if ok:
            self.ai_input.delete(0, "end")
        else:
            self.show_banner(msg, "warn", 5000)

    def ai_new_chat(self):
        ok, msg = self.ai_ctl.new_chat()
        if not ok:
            self.show_banner(msg, "warn", 4000)

    def ai_refresh(self):
        tr = self.ai_ctl.tr
        try:
            self.ai_screen = (self.winfo_screenwidth(), self.winfo_screenheight())
            if tr.ver != self.ai_shown_ver:
                self.ai_shown_ver = tr.ver
                with tr.lock:
                    msgs, pend = list(tr.msgs), tr.pend
                self.ai_log.config(state="normal")
                self.ai_log.delete("1.0", "end")
                prefix = {"u": "You: ", "a": "AI: ", "c": "  \u25B6 ", "o": "    \u2714 ", "x": "    \u2716 ", "s": "\u2139 ", "t": "\U0001F4AD "}
                show_t = bool(self.cfg.get("ai_show_thoughts", True))
                msgs = [m for m in msgs if show_t or m["r"] != "t"]
                for m in msgs:
                    self.ai_log.insert("end", prefix.get(m["r"], "") + m["t"] + "\n", m["r"])
                self.ai_log.see("end")
                self.ai_log.config(state="disabled")
                if pend:
                    self.ai_approve_lbl.config(text="The AI wants to run:  " + pend["cmd"])
                    if not self.ai_approve_bar.winfo_manager():
                        self.ai_approve_bar.pack(fill="x", padx=10, pady=2, before=self.ai_bar)
                    self.show_banner("The AI is waiting for your OK (AI tab, or the phone)", "warn", 8000)
                elif self.ai_approve_bar.winfo_manager():
                    self.ai_approve_bar.pack_forget()
        finally:
            self.after(300, self.ai_refresh)

    # ---- Projects tab: update a project from a new zip, commit and push ----
    def build_projects_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame")
        self.pages["projects"] = tab
        self.notebook.add(tab, text="  Projects  ")
        self.autowrap(ttk.Label(tab, style="CardMuted.TLabel", justify="left", text=(
            "Register a project folder (a git repository). When a new zip appears whose FIRST FOLDER has the project's name "
            "(e.g. pc-remote-mvp/...), and the project is set to Automatic, the app extracts it into the project folder, asks for a "
            "commit message and pushes. A zip the phone asks this PC to download is recognised by its file name straight away, so the "
            "message is asked while it is still downloading. Nothing is ever force-pushed, and projects that are not Automatic are never touched."))
            ).pack(fill="x", padx=12, pady=(10, 4))
        bar = ttk.Frame(tab, style="Card.TFrame")
        bar.pack(fill="x", padx=10, pady=(4, 4))
        ttk.Button(bar, text="Add project...", style="Accent.TButton", command=self.au_add).pack(side="left")
        ttk.Button(bar, text="Edit...", command=self.au_edit).pack(side="left", padx=6)
        ttk.Button(bar, text="Automatic on/off", command=self.au_toggle).pack(side="left")
        ttk.Button(bar, text="Remove", command=self.au_remove).pack(side="left", padx=6)
        ttk.Button(bar, text="Use a zip now...", command=self.au_manual).pack(side="left")
        box = ttk.Frame(tab, style="Card.TFrame")
        box.pack(fill="x", padx=10, pady=(0, 4))
        self.au_tree = ttk.Treeview(box, columns=("name", "folder", "root", "auto"), show="headings", selectmode="browse", height=5)
        for col, title, width, stretch in (("name", "Project", 140, False), ("folder", "Folder on this PC", 320, True), ("root", "First folder in the zip", 150, False), ("auto", "Automatic", 80, False)):
            self.au_tree.heading(col, text=title, anchor="w")
            self.au_tree.column(col, width=width, minwidth=50, stretch=stretch, anchor="w")
        self.au_tree.pack(fill="x")
        wrow = ttk.Frame(tab, style="Card.TFrame")
        wrow.pack(fill="x", padx=10, pady=(4, 2))
        self.au_watch_var = tk.BooleanVar(value=bool(self.cfg.get("au_watch_on", True)))
        ttk.Checkbutton(wrow, text="Watch for new zip files in:", variable=self.au_watch_var, command=self.au_watch_toggle).pack(side="left")
        self.au_watch_label = ttk.Label(wrow, text="", style="CardMuted.TLabel")
        self.au_watch_label.pack(side="left", padx=6)
        ttk.Button(wrow, text="Change...", command=self.au_watch_change).pack(side="left")
        wrow2 = ttk.Frame(tab, style="Card.TFrame")
        wrow2.pack(fill="x", padx=10, pady=(0, 4))
        ttk.Label(wrow2, text="If I do not type a commit message within (seconds, 0 = keep waiting):", style="CardMuted.TLabel").pack(side="left")
        self.au_wait_var = tk.StringVar(value=str(int(self.cfg.get("au_wait", 0) or 0)))
        ent = ttk.Entry(wrow2, width=6, textvariable=self.au_wait_var)
        ent.pack(side="left", padx=6)
        ent.bind("<FocusOut>", lambda e: self.au_wait_save())
        ent.bind("<Return>", lambda e: self.au_wait_save())
        ttk.Label(tab, text="Updates", style="CardMuted.TLabel").pack(anchor="w", padx=12, pady=(8, 2))
        jbox = ttk.Frame(tab, style="Card.TFrame")
        jbox.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.au_jobs = ttk.Treeview(jbox, columns=("zip", "project", "status"), show="headings", selectmode="browse")
        for col, title, width, stretch in (("zip", "Zip file", 230, False), ("project", "Project", 120, False), ("status", "What is happening", 360, True)):
            self.au_jobs.heading(col, text=title, anchor="w")
            self.au_jobs.column(col, width=width, minwidth=50, stretch=stretch, anchor="w")
        self.au_jobs.pack(fill="both", expand=True)
        self.au_render()

    def _au_changed(self):
        """Called from a worker thread: the project list changed."""
        self.cfg["au_projects"] = self.au_projects
        save_cfg(self.cfg)
        self.events.put(("autoupd", None, ("projects", {})))

    def au_save(self):
        self.cfg["au_projects"] = self.au_projects
        save_cfg(self.cfg)
        self.au_render()

    def au_render(self):
        self.au_tree.delete(*self.au_tree.get_children())
        for i, p in enumerate(self.au_projects):
            self.au_tree.insert("", "end", iid=str(i), values=(p["name"], p["folder"], p.get("root", ""), "ON" if p.get("auto") else "off"))
        self.au_watch_label.config(text="; ".join(self.au_watch_dirs()) or "(none)")

    def au_selected(self):
        sel = self.au_tree.selection()
        return int(sel[0]) if sel else None

    def au_watch_dirs(self):
        d = self.cfg.get("au_watch")
        return [x for x in (d if isinstance(d, list) and d else [os.path.join(os.path.expanduser("~"), "Downloads")]) if x]

    def au_watch_start(self):
        if self.au_watcher is None and self.cfg.get("au_watch_on", True):
            self.au_watcher = autoupdate.Watcher(self.au_watch_dirs, self.au)
            self.au_watcher.start()

    def au_watch_toggle(self):
        self.cfg["au_watch_on"] = bool(self.au_watch_var.get())
        save_cfg(self.cfg)
        if self.au_watcher is not None:
            self.au_watcher.stop_evt.set()
            self.au_watcher = None
        self.au_watch_start()

    def au_watch_change(self):
        path = filedialog.askdirectory(title="Which folder should be watched for new zip files?", initialdir=self.au_watch_dirs()[0])
        if path:
            self.cfg["au_watch"] = [os.path.normpath(path)]
            save_cfg(self.cfg)
            self.au_watch_toggle()
            self.au_render()

    def au_wait_save(self):
        try:
            self.cfg["au_wait"] = max(0, min(86400, int(self.au_wait_var.get().strip() or 0)))
        except ValueError:
            pass
        self.au_wait_var.set(str(self.cfg.get("au_wait", 0)))
        save_cfg(self.cfg)

    def au_add(self):
        path = filedialog.askdirectory(title="Choose the project folder (the git repository)")
        if not path:
            return
        p = autoupdate.new_project(path)
        if not os.path.isdir(os.path.join(p["folder"], ".git")):
            if not messagebox.askyesno(APP_NAME, "That folder has no .git folder, so a commit and push is not possible there (it would only be extracted into).\n\nAdd it anyway?"):
                return
        self.au_edit_dialog(p, new=True)

    def au_edit(self):
        i = self.au_selected()
        if i is None:
            messagebox.showinfo(APP_NAME, "Click a project in the list first.")
            return
        self.au_edit_dialog(self.au_projects[i], new=False)

    def au_edit_dialog(self, p, new):
        win = tk.Toplevel(self)
        win.title("Project")
        win.transient(self)
        win.grab_set()
        win.configure(bg=PAL["card"] if "card" in PAL else "#ffffff")
        body = ttk.Frame(win, style="Card.TFrame")
        body.pack(fill="both", expand=True, padx=14, pady=12)
        vars_ = {"name": tk.StringVar(value=p["name"]), "root": tk.StringVar(value=p.get("root", "")), "markers": tk.StringVar(value=", ".join(p.get("markers", []))),
                 "auto": tk.BooleanVar(value=bool(p.get("auto"))), "push": tk.BooleanVar(value=bool(p.get("push", True)))}
        ttk.Label(body, text=p["folder"], style="CardMuted.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        for r, (label, key) in enumerate((("Name", "name"), ("First folder inside the zip", "root"), ("Marker files (a zip must contain one of them)", "markers")), start=1):
            ttk.Label(body, text=label, style="Card.TLabel").grid(row=r, column=0, sticky="w", pady=3)
            ttk.Entry(body, textvariable=vars_[key], width=44).grid(row=r, column=1, sticky="we", padx=(8, 0), pady=3)
        ttk.Checkbutton(body, text="Automatic: update this project from matching zips (asks for a commit message)", variable=vars_["auto"]).grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 2))
        ttk.Checkbutton(body, text="Push to the remote after committing (never forced)", variable=vars_["push"]).grid(row=5, column=0, columnspan=2, sticky="w")

        def ok():
            name = vars_["name"].get().strip() or p["name"]
            root = vars_["root"].get().strip().strip("/\\") or p["name"]
            marks = [m.strip().lower() for m in vars_["markers"].get().split(",") if m.strip()]
            p.update(name=name, root=root, markers=marks, auto=bool(vars_["auto"].get()), push=bool(vars_["push"].get()))
            if new:
                self.au_projects.append(p)
            self.au_save()
            win.destroy()

        row = ttk.Frame(body, style="Card.TFrame")
        row.grid(row=6, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(row, text="Save", style="Accent.TButton", command=ok).pack(side="left")
        ttk.Button(row, text="Cancel", command=win.destroy).pack(side="left", padx=6)

    def au_toggle(self):
        i = self.au_selected()
        if i is None:
            messagebox.showinfo(APP_NAME, "Click a project in the list first.")
            return
        self.au_projects[i]["auto"] = not self.au_projects[i].get("auto")
        self.au_save()
        self.au_tree.selection_set(str(i))

    def au_remove(self):
        i = self.au_selected()
        if i is not None and messagebox.askyesno(APP_NAME, f"Remove '{self.au_projects[i]['name']}' from this list?\n(Nothing on disk is deleted.)"):
            del self.au_projects[i]
            self.au_save()

    def au_manual(self):
        path = filedialog.askopenfilename(title="Choose the zip file", filetypes=[("Zip files", "*.zip")])
        if path:
            self.au.arrived(path, manual=True)

    def au_event(self, kind, snap):
        self.hb_force = True                               # the phone sees the change within a moment
        if kind == "projects":
            self.au_render()
            return
        iid = str(snap["id"])
        if kind in ("job", "ask", "done") and snap["state"] != "cancelled" or kind == "done":
            vals = (snap["zip"], snap["project"], snap["status"])
            if self.au_jobs.exists(iid):
                self.au_jobs.item(iid, values=vals)
            else:
                self.au_jobs.insert("", 0, iid=iid, values=vals)
        if kind == "ask":
            self.au_message_box(snap)
        elif kind == "done":
            self.au_close_box(snap["id"])
            ok = snap["state"] == "done"
            self.log(f"[{datetime.now():%H:%M:%S}] {chr(0x2714) if ok else chr(0x2716)} {snap['result']}\n\n", "ok" if ok else "err")
            if snap["state"] != "cancelled":
                self.show_banner(("\u2714 " if ok else "\u2716 ") + snap["result"][:100], "ok" if ok else "err", 15000)
        elif kind == "job" and snap["message"] is not None:
            self.au_close_box(snap["id"])

    def au_close_box(self, jid):
        win = self.au_dialogs.pop(jid, None)
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    def au_message_box(self, snap):
        """A small window that asks for the commit message. Not modal: the work goes on behind it, and several can be open at once."""
        jid = snap["id"]
        win = tk.Toplevel(self)
        self.au_dialogs[jid] = win
        win.title(f"Commit message - {snap['project']}")
        win.transient(self)
        win.attributes("-topmost", True)
        win.after(1500, lambda: win.attributes("-topmost", False))
        body = ttk.Frame(win, style="Card.TFrame")
        body.pack(fill="both", expand=True, padx=14, pady=12)
        ttk.Label(body, text=f"{snap['zip']}  ->  {snap['project']}", style="Card.TLabel").pack(anchor="w")
        ttk.Label(body, text="Type the commit message. The work carries on meanwhile; it pushes as soon as you have answered.\nEmpty = \"Update " + snap["project"] + " from " + snap["zip"] + "\"", style="CardMuted.TLabel", justify="left").pack(anchor="w", pady=(2, 6))
        var = tk.StringVar()
        ent = ttk.Entry(body, textvariable=var, width=56)
        ent.pack(fill="x")
        ent.focus_set()

        def use():
            self.au.set_message(jid, var.get())

        def skip():
            self.au.cancel(jid, "skipped by you")

        ent.bind("<Return>", lambda e: use())
        row = ttk.Frame(body, style="Card.TFrame")
        row.pack(anchor="e", pady=(10, 0))
        ttk.Button(row, text="Use this message", style="Accent.TButton", command=use).pack(side="left")
        ttk.Button(row, text="Skip this update", command=skip).pack(side="left", padx=6)
        win.protocol("WM_DELETE_WINDOW", lambda: None if jid in self.au.jobs and self.au.jobs[jid].message is None else self.au_close_box(jid))
        self.show_banner(f"\u270E Commit message needed for {snap['project']}", "warn", 12000)

    # ---- Zips tab: files uploaded from the phone ----
    def build_zips_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame")
        self.zips_tab = tab
        self.pages["zips"] = tab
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
            open_path(self.zip_dir)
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
            messagebox.showinfo(APP_NAME, "Click a zip file in the list first.")
        elif r["status"] == "downloaded":
            messagebox.showinfo(APP_NAME, "That one was already downloaded. Send it again from the phone to get a new copy.")
        elif r["status"] == "uploading":
            messagebox.showinfo(APP_NAME, "That upload from the phone is not finished yet.")
        else:
            self.run_action(f"zip:download:{r['id']}", "PC")

    def zip_remove_selected(self):
        r = self.zip_selected_row()
        if r is None or not self.pairing_string():
            return
        if not messagebox.askyesno(APP_NAME, f"Remove '{r['name']}' from the list?\n(A downloaded file on this PC is not deleted. A file not yet downloaded is deleted from the server.)"):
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
        au_job = self.au.expect(name)                    # sounds like an automatic project? then the commit message is asked for right now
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
            self.au.arrived(final, au_job, ask_target=True)               # looks inside, and (for an automatic project) extracts, commits and pushes
            sent = self._zip_status(url, key, room, zid, "downloaded", final)
            self.events.put(("zip_done", room, (zid, True, f"Downloaded {name} ({fmt_size(written)}) to {final}"
                                                + ("" if sent else " (could not tell the phone - no connection)"), f"Downloaded {name}")))
        except Exception as e:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if au_job:
                self.au.cancel(au_job, "the download failed")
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
    def run_action(self, text, source, hook=None):
        """Queue a command for the single worker thread (window never freezes; commands run in the order given).

        Order matters: the action itself ALWAYS runs first and does not depend on the phone. Only afterwards do
        we try to hand the result to the phone, and a failure there is reported but never undoes the action.
        """
        cmd = parse_command(text)
        if cmd is None:
            if hook:
                hook(Result(False, "not a command"), None)
            return
        if source in ("phone", "ai") and cmd[0] in SCREEN_COMMANDS:
            self.overlay_remote_activity()       # the phone is about to look at / use the screen: clear the overlay and restart its idle count
        if source in ("phone", "ai") and cmd[0] in CONTROL_COMMANDS:
            self.remote_control_activity(text)   # input lock + remote cursor follow what the phone is doing
        self.action_q.put((text, source, self.cfg.get("room"), hook))

    def _action_loop(self):
        while True:
            text, source, room, hook = self.action_q.get()
            try:
                self._action_worker(text, source, room, hook)
            except Exception as e:   # one bad action must never stop the queue
                bad = Result(False, f"{text} failed: {e}")
                self.events.put(("action", room, (text, source, bad, None)))
                if hook:
                    hook(bad, None)

    def _action_worker(self, text, source, room, hook=None):
        with self.action_lock:
            wait = OVERLAY_SETTLE_S - (time.time() - self.overlay_hidden_at)
            if source in ("phone", "ai") and 0 < wait <= OVERLAY_SETTLE_S:
                time.sleep(wait)                 # the overlay was just cleared: give Windows a moment to repaint before a screenshot / click
            CallState.from_pc = (source == "PC")
            if source == "ai" and self.float_ai and self.float_ai.shot_hidden:
                time.sleep(0.25)                             # let Windows repaint without the AI's floating window
            try:
                res = execute(text)
            finally:
                CallState.from_pc = False
            delivery = None
            if source == "ai":
                pass                                         # the AI's screenshots go to its own chat, not to the phone's Remote tab
            elif res is not None and res.ok and res.file:
                delivery = self.deliver_to_phone(res)
            elif res is not None and res.fs:                 # folder answers go back even when they are an error message
                delivery = self.deliver_fs(res)
        self.events.put(("action", room, (text, source, res, delivery)))
        if hook:
            hook(res, delivery)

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
                if kind == "lock":
                    self.on_lock_event(*data)
                    continue
                if kind == "stream":
                    self.on_stream_event(*data)
                    continue
                if kind == "rc":
                    self.on_rc_event(*data)
                    continue
                if kind == "autoupd":
                    self.au_event(*data)
                    continue
                if kind == "scope":
                    self.scope_win.apply(ScopeState.sc.snapshot())
                    continue
                if kind == "mcpask":
                    self.mcp_ask_dialog(*data)
                    continue
                if kind == "mcplog":
                    self.log(str(data) + "\n", "dim")
                    continue
                if kind == "floathide":
                    if self.float_ai:
                        self.float_ai.set_shot_hidden(bool(data))
                    continue
                if kind == "aiexec":
                    text, hook = data
                    pc_ = parse_command(text)
                    if self.float_ai and pc_ and (pc_[0] == "screenshot" or (pc_[0] == "scope" and pc_[1].startswith("zoom"))):
                        self.float_ai.set_shot_hidden(True)             # the AI's own window must not be in (or cover) the picture it takes
                        inner = hook

                        def hook(res, delivery, inner=inner):
                            inner(res, delivery)
                            self.events.put(("floathide", None, False))
                    self.run_action(text, "ai", hook=hook)               # the AI's command goes the same road as one from the phone
                    continue
                if kind == "pair":
                    self.on_pair_event(room, data)
                    continue
                if kind == "log":
                    self.log(data[0], data[1])
                    continue
                if kind == "quick":
                    self.quick_bar.redraw()
                    self.refresh_quick_tab()
                    continue
                if kind == "send":
                    if room == self.cfg.get("room"):
                        mark = "\u2714" if data[0] else "\u2716"
                        self.log(f"[{datetime.now():%H:%M:%S}] {mark} {data[1]}\n\n", "ok" if data[0] else "err")
                        self.show_banner(("\U0001F4E4 " if data[0] else "\u2716 ") + data[1][:90], "ok" if data[0] else "err", 8000)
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


def main():
    if not single_instance():
        if "--minimized" not in sys.argv:             # a second copy would run every phone command twice
            if IS_WIN:
                _user32.MessageBoxW(None, f"{APP_NAME} is already running.\n\nLook for it in the taskbar.", APP_NAME, 0x40)
            else:
                print(f"{APP_NAME} is already running.")
        sys.exit(0)
    if not IS_WIN:
        unixdesk.prepare()
    try:
        backup.apply_pending(CFG_DIR)                  # a full backup that was loaded last time: before anything reads the settings
    except OSError as e:                               # (it stays ready and is tried again at the next start)
        print("The backup could not be put back yet:", e)
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    App().mainloop()


def selftest():
    """--selftest <file>: open the real window, run a few harmless commands through the normal road, write what happened to the file and quit.
    The build runs this with every packed app on Windows, macOS and Linux (with PCR_CFG_DIR and PCR_OFFLINE set)."""
    out = sys.argv[sys.argv.index("--selftest") + 1]
    app, rows = App(), []

    def work():
        try:
            time.sleep(2)
            for cmd in ("display:info", "mouse:30%,40%", "scroll:down:1", "scope:on", "scope:grid:4x3", "screenshot", "scope:zoom", "scope:off", "window:list", "awake:on", "awake:off"):
                ok, text, png = app.ai_run_cmd(cmd)
                rows.append({"cmd": cmd, "ok": ok, "text": text[:300], "picture": len(png or b"")})
            before = clipboard_get_text()
            clipboard_set_text("self-test \u00e9")
            rows.append({"cmd": "(clipboard)", "ok": clipboard_get_text() == "self-test \u00e9", "text": "", "picture": 0})
            if before:
                clipboard_set_text(before)
        except Exception as e:
            rows.append({"cmd": "(error)", "ok": False, "text": repr(e), "picture": 0})
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"app": APP_NAME, "version": APP_VERSION, "build": BUILD, "system": sys.platform, "rows": rows}, f, indent=1)
        app.events.put(("ctl", None, ("quit", None)))
    threading.Thread(target=work, daemon=True).start()
    app.after(90000, app.destroy)
    app.mainloop()
    return 0 if rows and all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    main()
