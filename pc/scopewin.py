"""The scope's picture: one transparent, click-through window over the whole screen that shows the red point (with its own
coordinates), the focused region and the grid with its cell ids. Only drawing, no logic (the logic is scope.py).
All calls come from the Tk (window) thread."""
import ctypes
import sys
import tkinter as tk
from tkinter import font as tkfont

import scope

KEY = "#010203"                 # this colour is see-through (and clicks pass through the window)
RED, WHITE, INK, ORANGE = "#FF2D2D", "#FFFFFF", "#111827", "#FF9500"
LINE_A, LINE_B = "#FFFFFF", "#0A84FF"          # grid lines are a white line with a blue one on top: visible on dark and light screens
IS_WIN = sys.platform == "win32"


def _virtual_screen(win):
    if IS_WIN:
        gm = ctypes.windll.user32.GetSystemMetrics
        x, y, w, h = gm(76), gm(77), gm(78), gm(79)
        if w > 0 and h > 0:
            return x, y, w, h
    return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()


class ScopeWindow:
    def __init__(self, master):
        self.master = master
        self.win = None
        self.canvas = None
        self.geom = (0, 0, 1, 1)
        self.drawn = None
        self.fonts = {}

    # -------------------------------------------------------------- window
    def _create(self):
        win = tk.Toplevel(self.master)
        win.overrideredirect(True)
        win.configure(background=KEY)
        win.attributes("-topmost", True)
        try:
            win.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass                                             # not on Linux: the picture still draws (opaque), for testing only
        win.attributes("-alpha", 0.0)                        # made invisible first so it never takes the focus while it is being set up
        x, y, w, h = _virtual_screen(win)
        win.geometry(f"{w}x{h}+{x}+{y}")
        canvas = tk.Canvas(win, width=w, height=h, background=KEY, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        win.update_idletasks()
        if IS_WIN:
            u = ctypes.windll.user32
            hwnd = u.GetParent(win.winfo_id()) or win.winfo_id()
            ex = u.GetWindowLongW(hwnd, -20)
            u.SetWindowLongW(hwnd, -20, ex | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000)   # LAYERED | TRANSPARENT (click-through) | TOOLWINDOW | NOACTIVATE
        win.attributes("-alpha", 1.0)
        self.win, self.canvas, self.geom = win, canvas, (x, y, w, h)

    def _destroy(self):
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
        self.win = self.canvas = None
        self.drawn = None

    def apply(self, snap):
        """Show / hide / redraw to match the scope's state."""
        if not snap["on"] or not IS_WIN:                     # macOS / Linux: no click-through window, the scope is drawn into the screenshot instead (unixdesk.draw_scope)
            self._destroy()
            return
        if self.win is None:
            self._create()
        key = repr(snap)
        if key != self.drawn:
            self.drawn = key
            self._draw(snap)
        try:
            self.win.attributes("-topmost", True)
        except tk.TclError:
            pass

    # -------------------------------------------------------------- drawing
    def _font(self, size, bold=True):
        k = (size, bold)
        if k not in self.fonts:
            self.fonts[k] = tkfont.Font(family="Segoe UI" if IS_WIN else "DejaVu Sans", size=size, weight="bold" if bold else "normal")
        return self.fonts[k]

    def _label(self, c, x, y, text, size, anchor="nw", color=INK):
        f = self._font(size)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
            c.create_text(x + dx, y + dy, text=text, anchor=anchor, font=f, fill=WHITE)          # white halo so it reads on any background
        c.create_text(x, y, text=text, anchor=anchor, font=f, fill=color)

    def _draw(self, s):
        c = self.canvas
        c.delete("all")
        _, _, W, H = self.geom

        def X(f):
            return f * (W - 1)

        def Y(f):
            return f * (H - 1)

        x0, y0, x1, y1 = s["region"]
        rx0, ry0, rx1, ry1 = X(x0), Y(y0), X(x1), Y(y1)
        if not s["full"]:                                    # the focused region: an orange frame and its path in the corner
            c.create_rectangle(rx0, ry0, rx1, ry1, outline=WHITE, width=5)
            c.create_rectangle(rx0, ry0, rx1, ry1, outline=ORANGE, width=3)
            self._label(c, rx0 + 2, ry0 - 20 if ry0 >= 22 else ry0 + 6, s["path"], 11, color="#B45309")
        if s["grid"]:
            cols, rows = s["grid"]
            cw, ch = (rx1 - rx0) / cols, (ry1 - ry0) / rows
            sx, sy = max(1, int(3 / max(cw, 0.1))), max(1, int(3 / max(ch, 0.1)))   # lines closer than 3 px would only be a smear: skip some
            for i in range(0, cols + 1, sx):
                xx = rx0 + i * cw
                c.create_line(xx, ry0, xx, ry1, fill=LINE_A, width=3)
                c.create_line(xx, ry0, xx, ry1, fill=LINE_B, width=1)
            for j in range(0, rows + 1, sy):
                yy = ry0 + j * ch
                c.create_line(rx0, yy, rx1, yy, fill=LINE_A, width=3)
                c.create_line(rx0, yy, rx1, yy, fill=LINE_B, width=1)
            size = 12 if min(cw, ch) >= 60 else (9 if min(cw, ch) >= 32 else (7 if min(cw, ch) >= 20 else 0))
            if size and cw >= 18 and ch >= 14:               # label every cell that is big enough to carry one
                for j in range(rows):
                    for i in range(cols):
                        self._label(c, rx0 + i * cw + 3, ry0 + j * ch + 1, f"{scope.col_name(i)}{j + 1}", size, color="#0A4FA8")
        # the point: red dot with a white ring, a thin cross, and its own coordinates in a dark tag
        px, py = X(s["px"]), Y(s["py"])
        c.create_line(px - 22, py, px + 22, py, fill=WHITE, width=3)
        c.create_line(px, py - 22, px, py + 22, fill=WHITE, width=3)
        c.create_line(px - 22, py, px + 22, py, fill=RED, width=1)
        c.create_line(px, py - 22, px, py + 22, fill=RED, width=1)
        c.create_oval(px - 8, py - 8, px + 8, py + 8, fill=WHITE, outline="")
        c.create_oval(px - 6, py - 6, px + 6, py + 6, fill=RED, outline="")
        text = f"{s['px'] * 100:.1f}%, {s['py'] * 100:.1f}%"
        f = self._font(10)
        tw = f.measure(text) + 14
        tx = px + 14 if px + 14 + tw < W else px - 14 - tw
        ty = py + 14 if py + 14 + 22 < H else py - 14 - 22
        c.create_rectangle(tx, ty, tx + tw, ty + 22, fill=INK, outline=RED, width=1)
        c.create_text(tx + tw / 2, ty + 11, text=text, fill=WHITE, font=f)
