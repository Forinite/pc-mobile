"""The window of the controlling PC: the other PC's screen fills this one completely (task bar too), and the only thing drawn on top
is a small menu icon you can drag anywhere. Mouse and keyboard go to the other PC; nothing you type does anything on this one.
Needs Pillow to show the pictures (tkinter cannot read JPEG itself)."""
import collections
import ctypes
import sys
import threading
import time
import tkinter as tk

import rcproto

try:
    from PIL import Image, ImageTk
except ImportError:                                   # reported in the window with an install hint
    Image = ImageTk = None

IS_WIN = sys.platform == "win32"
EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x6F, 0x90, 0xA3, 0xA5, 0x5B, 0x5C, 0x5D}
MOVE_EVERY_S = 0.033
LOCK_CHOICES = [("until I unlock it", 0), ("for 15 minutes", 15), ("for 30 minutes", 30), ("for 1 hour", 60), ("for 2 hours", 120), ("for 4 hours", 240)]
MENU_BG, MENU_FG = "#111827", "#F9FAFB"
TOGGLE_KEY = "Ctrl+Alt+Shift+R"


class KeyCapture:
    """Windows only: a low-level keyboard hook that swallows every key while the remote window is in front and forwards it instead.
    (A plain window never sees Win, Alt+Tab, Alt+F4... - the hook does, before Windows acts on them.)"""
    WM_KEYDOWN, WM_SYSKEYDOWN = 0x100, 0x104

    def __init__(self, hwnd_getter, send, on_toggle):
        self.hwnd_getter, self.send, self.on_toggle = hwnd_getter, send, on_toggle
        self.active = False
        self.enabled = False
        self.thread = None
        self.tid = 0
        self.ok = IS_WIN

    def start(self):
        if not IS_WIN or self.thread is not None:
            return
        self.thread = threading.Thread(target=self._run, daemon=True, name="rc-keys")
        self.thread.start()

    def stop(self):
        self.enabled = False
        if self.tid:
            ctypes.windll.user32.PostThreadMessageW(self.tid, 0x0012, 0, 0)          # WM_QUIT
        self.thread = None

    def _run(self):
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t

        class KBD(ctypes.Structure):
            _fields_ = [("vk", wintypes.DWORD), ("sc", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("extra", ctypes.c_size_t)]
        PROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, PROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.CallNextHookEx.restype = LRESULT
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        hook = [None]

        def cb(code, wparam, lparam):
            try:
                if code == 0 and self.enabled:
                    k = ctypes.cast(lparam, ctypes.POINTER(KBD)).contents
                    fg = user32.GetForegroundWindow()
                    if not (k.flags & 0x10) and fg and fg == self.hwnd_getter():          # real keys only, only while we are in front
                        down = wparam in (self.WM_KEYDOWN, self.WM_SYSKEYDOWN)
                        held = lambda v: user32.GetAsyncKeyState(v) & 0x8000
                        if down and k.vk == 0x52 and held(0x11) and held(0x12) and held(0x10):
                            self.on_toggle()
                            return 1
                        if self.active:
                            self.send(k.vk, k.sc, bool(k.flags & 1), down)
                            return 1
            except Exception:
                pass
            return user32.CallNextHookEx(hook[0], code, wparam, lparam)
        proc = PROC(cb)
        hook[0] = user32.SetWindowsHookExW(13, proc, kernel32.GetModuleHandleW(None), 0)
        if not hook[0]:
            self.ok = False
            return
        self.tid = kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            user32.UnhookWindowsHookEx(hook[0])
            self.tid = 0


class RemoteWindow:
    """One remote session on screen. `client` is an RcClient; `master` the app's main window."""

    def __init__(self, master, client, title, settings, on_close, on_switch=None):
        self.master, self.client, self.title, self.on_close, self.on_switch = master, client, title, on_close, on_switch
        self.settings = settings                                    # dict: preset, capture
        self.win = tk.Toplevel(master)
        self.win.configure(background="black")
        self.win.title("Remote - " + title)
        self.win.protocol("WM_DELETE_WINDOW", self.disconnect)
        self.fullscreen = True
        self._apply_fullscreen()
        self.canvas = tk.Canvas(self.win, background="black", highlightthickness=0, cursor="arrow")
        self.canvas.pack(fill="both", expand=True)
        self.photo = None
        self.pending = None
        self.frame_dims = (0, 0)
        self.view = (0, 0, 1.0, 1.0)                               # x offset, y offset, drawn width, height
        self.status = "Connecting..."
        self.status_until = 0.0
        self.capture_on = bool(settings.get("capture", True))
        self.last_move = 0.0
        self.move_job = None
        self.latest = None
        self.pressed = set()
        self.closed = False
        self.menu_pos = [18, 18]
        self.drag_from = None
        self.moved = False
        self.rtt = None
        self.last_error = ""
        self.events = collections.deque()
        self.locked_other = False
        self._build_icon()
        self.menu = self._build_menu()
        for ev, fn in (("<Motion>", self.on_motion), ("<B1-Motion>", self.on_motion), ("<B2-Motion>", self.on_motion), ("<B3-Motion>", self.on_motion),
                       ("<MouseWheel>", self.on_wheel), ("<Shift-MouseWheel>", self.on_hwheel), ("<FocusOut>", self.on_focus_out),
                       ("<Configure>", self.on_resize)):
            self.canvas.bind(ev, fn)
        for n in (1, 2, 3):
            self.canvas.bind(f"<ButtonPress-{n}>", lambda e, n=n: self.on_button(e, n, True))
            self.canvas.bind(f"<ButtonRelease-{n}>", lambda e, n=n: self.on_button(e, n, False))
        self.win.bind("<KeyPress>", lambda e: self.on_tk_key(e, True))
        self.win.bind("<KeyRelease>", lambda e: self.on_tk_key(e, False))
        self.win.bind("<FocusIn>", lambda e: self.canvas.focus_set())
        self.keys = KeyCapture(self._hwnd, self.send_key, lambda: self.win.after_idle(self.toggle_capture))
        self.keys.active = self.capture_on
        self.keys.enabled = True
        self.keys.start()
        self.win.after(10, self.tick)
        self.win.after(200, self._focus)
        if Image is None:
            self.say("Pillow is missing - install it (pip install pillow) to see the other PC", 600)

    # ------------------------------------------------------------------ window
    def _hwnd(self):
        if not IS_WIN:
            return None
        try:
            return ctypes.windll.user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
        except tk.TclError:
            return None

    def _focus(self):
        try:
            self.win.lift()
            self.win.focus_force()
            self.canvas.focus_set()
        except tk.TclError:
            pass

    def _apply_fullscreen(self):
        try:
            self.win.attributes("-fullscreen", self.fullscreen)
            self.win.attributes("-topmost", self.fullscreen)
            if not self.fullscreen:
                self.win.geometry("1100x680")
        except tk.TclError:
            pass

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        self._apply_fullscreen()

    def say(self, text, seconds=3.0):
        self.status, self.status_until = text, time.time() + seconds

    # ------------------------------------------------------------------ the picture
    def show_frame(self, jpg, info):
        """Called from the network thread: keep only the newest picture."""
        self.pending = (jpg, info)

    def tick(self):
        if self.closed:
            return
        try:
            self._handle_events()
            item, self.pending = self.pending, None
            if item and Image is not None:
                self._draw(*item)
            elif not item:
                self._draw_overlay()
        except tk.TclError as e:
            self.last_error = repr(e)
            if self.closed:
                return
        self.win.after(15, self.tick)

    def _draw(self, jpg, info):
        import io
        try:
            img = Image.open(io.BytesIO(jpg))
            sw = int(info.get("sw") or 0) or img.width
            sh = int(info.get("sh") or 0) or img.height
            cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
            scale = min(cw / sw, ch / sh)
            w, h = max(1, int(sw * scale)), max(1, int(sh * scale))
            self.frame_dims = (sw, sh)
            img.draft("RGB", (w, h))                              # JPEG can be decoded at a fraction of its size: much faster
            img = img.convert("RGB").resize((w, h), Image.BILINEAR)
            self.photo = ImageTk.PhotoImage(img, master=self.canvas)
        except Exception as e:
            self.last_error = repr(e)
            return
        self.view = ((cw - w) // 2, (ch - h) // 2, w, h)
        self.canvas.delete("pic")
        self.canvas.create_image(self.view[0], self.view[1], anchor="nw", image=self.photo, tags="pic")
        self.canvas.tag_lower("pic")
        self._draw_overlay()

    def _draw_overlay(self):
        c = self.canvas
        c.delete("ovl")
        x, y = self.menu_pos
        if time.time() < self.status_until or not self.photo:
            text = self.status if time.time() < self.status_until else "Waiting for the other PC..."
            t = c.create_text(x + 44, y + 17, text=text, anchor="w", fill="#F9FAFB", font=("Segoe UI", 10, "bold"), tags="ovl")
            bb = c.bbox(t)
            if bb:
                r = c.create_rectangle(bb[0] - 8, bb[1] - 4, bb[2] + 8, bb[3] + 4, fill="#111827", outline="#374151", tags="ovl")
                c.tag_lower(r, t)
        c.tag_raise("icon")
        c.tag_raise("ovl")

    def on_resize(self, _e=None):
        if self.frame_dims[0]:
            sw, sh = self.frame_dims
            cw, ch = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
            scale = min(cw / sw, ch / sh)
            w, h = int(sw * scale), int(sh * scale)
            self.view = ((cw - w) // 2, (ch - h) // 2, w, h)

    # ------------------------------------------------------------------ the menu icon
    def _build_icon(self):
        c = self.canvas
        x, y = self.menu_pos
        c.create_oval(0, 0, 34, 34, fill="#111827", outline="#6B7280", width=2, tags=("icon", "icon_bg"))
        for dy in (11, 17, 23):
            c.create_line(10, dy, 24, dy, fill="#F9FAFB", width=2, capstyle="round", tags=("icon", "icon_bar"))
        c.move("icon", x, y)
        c.tag_bind("icon", "<ButtonPress-1>", self.icon_press)
        c.tag_bind("icon", "<B1-Motion>", self.icon_drag)
        c.tag_bind("icon", "<ButtonRelease-1>", self.icon_release)
        c.tag_bind("icon", "<Enter>", lambda e: c.configure(cursor="fleur"))
        c.tag_bind("icon", "<Leave>", lambda e: c.configure(cursor="arrow"))
        self._icon_xy = (x, y)

    def _icon_set(self, x, y):
        cw, ch = max(40, self.canvas.winfo_width()), max(40, self.canvas.winfo_height())
        x, y = max(0, min(cw - 36, x)), max(0, min(ch - 36, y))
        dx, dy = x - self._icon_xy[0], y - self._icon_xy[1]
        self.canvas.move("icon", dx, dy)
        self._icon_xy = (x, y)
        self.menu_pos = [x, y]

    def icon_press(self, e):
        self.drag_from = (e.x - self._icon_xy[0], e.y - self._icon_xy[1])
        self.moved = False
        return "break"

    def icon_drag(self, e):
        if self.drag_from:
            nx, ny = e.x - self.drag_from[0], e.y - self.drag_from[1]
            if abs(nx - self._icon_xy[0]) + abs(ny - self._icon_xy[1]) > 3:
                self.moved = True
            if self.moved:
                self._icon_set(nx, ny)
        return "break"

    def icon_release(self, e):
        if self.drag_from and not self.moved:
            self.open_menu()
        self.drag_from = None
        return "break"

    def _build_menu(self):
        m = tk.Menu(self.win, tearoff=0, background=MENU_BG, foreground=MENU_FG, activebackground="#2563EB", activeforeground="white",
                    font=("Segoe UI", 10))
        self.capture_var = tk.BooleanVar(value=self.capture_on)
        self.full_var = tk.BooleanVar(value=True)
        self.preset_var = tk.StringVar(value=self.settings.get("preset", rcproto.DEFAULT_PRESET))
        m.add_checkbutton(label=f"Send my keyboard to the other PC   ({TOGGLE_KEY})", variable=self.capture_var, command=self.set_capture_from_menu)
        m.add_separator()
        lock = tk.Menu(m, tearoff=0, background=MENU_BG, foreground=MENU_FG, activebackground="#2563EB", font=("Segoe UI", 10))
        for text, minutes in LOCK_CHOICES:
            lock.add_command(label="Lock " + text, command=lambda mi=minutes: self.lock_other(mi))
        lock.add_separator()
        lock.add_command(label="Unlock it", command=lambda: self.run_cmd("lock:free", "Unlocking the other PC"))
        m.add_cascade(label="Lock the other PC's own keyboard and mouse", menu=lock)
        keys = tk.Menu(m, tearoff=0, background=MENU_BG, foreground=MENU_FG, activebackground="#2563EB", font=("Segoe UI", 10))
        for label, combo in (("Windows key", "win"), ("Alt+Tab", "alt+tab"), ("Ctrl+Esc", "ctrl+esc"), ("Ctrl+Shift+Esc (Task Manager)", "ctrl+shift+esc"),
                             ("Alt+F4", "alt+f4"), ("Win+D (show desktop)", "win+d"), ("Win+L (lock Windows)", "win+l")):
            keys.add_command(label=label, command=lambda c=combo, l=label: self.run_cmd("keys:" + c, "Sent " + l))
        m.add_cascade(label="Send a key combination the keyboard cannot", menu=keys)
        q = tk.Menu(m, tearoff=0, background=MENU_BG, foreground=MENU_FG, activebackground="#2563EB", selectcolor="#93C5FD", font=("Segoe UI", 10))
        for name, (w, qual, fps) in rcproto.PRESETS.items():
            q.add_radiobutton(label=f"{name.capitalize()}  ({w}px, {fps} fps)", value=name, variable=self.preset_var, command=self.set_preset)
        m.add_cascade(label="Picture quality", menu=q)
        self.mode_var = tk.StringVar(value=self.settings.get("mode", "live"))
        cm = tk.Menu(m, tearoff=0, background=MENU_BG, foreground=MENU_FG, activebackground="#2563EB", selectcolor="#93C5FD", font=("Segoe UI", 10))
        cm.add_radiobutton(label="Live (fast, real time)", value="live", variable=self.mode_var, command=self.switch_mode)
        cm.add_radiobutton(label="Classic (every ~2 s, like the phone)", value="classic", variable=self.mode_var, command=self.switch_mode)
        m.add_cascade(label="Connection type", menu=cm)
        m.add_checkbutton(label="Full screen", variable=self.full_var, command=self.menu_fullscreen)
        m.add_separator()
        m.add_command(label="Disconnect", command=self.disconnect)
        self.menu_items = m
        return m

    def open_menu(self):
        self.keys.active = False                                   # while the menu is open the keyboard works the menu
        self.client.release_all()
        x, y = self._icon_xy
        try:
            self.menu.tk_popup(self.win.winfo_rootx() + x + 36, self.win.winfo_rooty() + y + 10)
        finally:
            self.menu.grab_release()
            self.keys.active = self.capture_on
            self._focus()

    # ------------------------------------------------------------------ menu actions
    def set_capture_from_menu(self):
        self.capture_on = bool(self.capture_var.get())
        self.settings["capture"] = self.capture_on
        self.say("Your keyboard goes to the other PC" if self.capture_on else f"Your keyboard works on this PC ({TOGGLE_KEY} to send it again)")
        if not self.capture_on:
            self.client.release_all()

    def toggle_capture(self):
        self.capture_var.set(not self.capture_on)
        self.set_capture_from_menu()
        self.keys.active = self.capture_on

    def set_preset(self):
        name = self.preset_var.get()
        self.settings["preset"] = name
        self.client.set_quality(*rcproto.PRESETS[name])
        self.say("Picture quality: " + name)

    def switch_mode(self):
        mode = self.mode_var.get()
        if self.on_switch is None or mode == self.settings.get("mode"):
            return
        new = self.on_switch(mode)
        if new is not None:
            self.client.release_all()
            self.client = new
            self.settings["mode"] = mode
            self.welcome_shown = False
            self.say("Switching to the " + ("live" if mode == "live" else "classic (about every 2 s)") + " connection...", 5)
        else:
            self.mode_var.set(self.settings.get("mode", "live"))

    def menu_fullscreen(self):
        self.fullscreen = bool(self.full_var.get())
        self._apply_fullscreen()

    def run_cmd(self, text, note):
        self.client.command(text)
        self.say(note)

    def lock_other(self, minutes):
        self.client.command("lock:hold" + (f":{minutes}" if minutes else ""))
        self.locked_other = True
        self.say("Locking the other PC " + ("until you unlock it" if not minutes else f"for {rcproto.human_duration(minutes * 60)}"))

    def disconnect(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.client.release_all()
        except Exception:
            pass
        self.keys.stop()
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self.on_close()

    def on_event(self, kind, data):
        """Told by the client from a network thread: queued, and handled by tick() on the window thread."""
        self.events.append((kind, data))

    def _handle_events(self):
        while self.events:
            kind, data = self.events.popleft()
            if kind == "result":
                if not data.get("ok"):
                    self.say("The other PC said: " + data.get("text", "no"), 6)
            elif kind == "ended":
                self.say(str(data), 8)
            elif kind == "denied":
                self.say("The other PC refused: " + str(data), 10)
            elif kind == "welcome":
                self.say("Connected to " + data["name"], 3)
            elif kind == "rtt":
                self.rtt = data

    # ------------------------------------------------------------------ mouse and keys -> the other PC
    def _frac(self, e):
        ox, oy, w, h = self.view
        if w <= 1 or h <= 1:
            return None
        return min(1.0, max(0.0, (e.x - ox) / w)), min(1.0, max(0.0, (e.y - oy) / h))

    def on_motion(self, e):
        if self.drag_from or not self.frame_dims[0]:
            return
        f = self._frac(e)
        if not f:
            return
        self.latest = f
        now = time.time()
        if now - self.last_move >= MOVE_EVERY_S:
            self.last_move = now
            self.client.mouse_move(*f)
        elif self.move_job is None:
            self.move_job = self.win.after(int(MOVE_EVERY_S * 1000), self._flush_move)

    def _flush_move(self):
        self.move_job = None
        if self.latest and not self.closed:
            self.last_move = time.time()
            self.client.mouse_move(*self.latest)

    def on_button(self, e, n, down):
        if self.drag_from is not None and down:
            return
        f = self._frac(e)
        if not f or not self.frame_dims[0]:
            return
        name = {1: "l", 2: "m", 3: "r"}[n]
        self.client.mouse_move(*f)
        self.latest = f
        self.client.mouse_button(name, down)
        (self.pressed.add if down else self.pressed.discard)(name)

    def on_wheel(self, e):
        self.client.wheel(0, int(e.delta))

    def on_hwheel(self, e):
        self.client.wheel(int(-e.delta), 0)

    def on_focus_out(self, _e=None):
        if self.pressed or True:
            self.client.release_all()
            self.pressed.clear()

    def send_key(self, vk, scan, ext, down):
        self.client.key(vk, scan, ext, down)

    def on_tk_key(self, e, down):
        """Plain window key events: used where the keyboard hook is not available (not Windows) or was refused."""
        if self.keys.thread is not None and self.keys.ok and IS_WIN:
            return "break"                                         # the hook already handles every key
        if not self.capture_on:
            return None
        vk = int(e.keycode)
        if not 1 <= vk <= 254:
            return "break"
        self.client.key(vk, 0, vk in EXTENDED_VKS, down)
        return "break"
