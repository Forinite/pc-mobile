"""The AI's floating window: a small round icon with a one-line status ("what is it doing right now"), always on top, that you can drag
anywhere. Click it and it opens into a compact chat panel (messages, Allow / Deny, Stop, a box to type in). While the AI waits for your
OK the icon turns amber and shows Allow / Deny buttons right on it, so the panel does not even have to be opened.

Only drawing and clicks: everything it shows comes from the ai.Controller (ctl.tr is the transcript), everything it does goes back to it
(ctl.ask / answer / stop). All calls are on the Tk (window) thread."""
import math
import sys
import time
import tkinter as tk

IS_WIN = sys.platform == "win32"
KEY = "#010203"                                   # see-through colour: gives the round / rounded shapes
ORB_R = 28
COL_W, COL_H = 304, 64
EXP_W, EXP_H = 380, 500
STATES = {"idle": ("#2563EB", "Ready"), "work": ("#7C3AED", "Working"), "wait": ("#F59E0B", "Needs your OK")}


def _round_rect(c, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return c.create_polygon(pts, smooth=True, **kw)


def _clip(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "\u2026"


class FloatAI:
    def __init__(self, master, ctl, pal, ui_font, get_pos, set_pos, open_main=lambda: None, hide_cb=lambda: None):
        self.master, self.ctl, self.pal, self.font = master, ctl, pal, ui_font
        self.get_pos, self.set_pos, self.open_main, self.hide_cb = get_pos, set_pos, open_main, hide_cb
        self.win = self.canvas = None
        self.expanded = False
        self.shot_hidden = False
        self.user_hidden = False
        self.x = self.y = 0
        self.sig = None
        self.phase = 0.0
        self.shown_ver = -1
        self.drag = None
        self.after_id = None

    # ---------------------------------------------------------------- window
    def show(self):
        if self.win is not None:
            self.user_hidden = False
            self._visible()
            return
        win = tk.Toplevel(self.master)
        win.overrideredirect(True)
        win.configure(background=KEY)
        win.attributes("-topmost", True)
        try:
            win.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        pos = self.get_pos()
        self.x, self.y = pos if pos else (sw - COL_W - 28, sh - COL_H - 90)
        self.x, self.y = max(0, min(self.x, sw - 60)), max(0, min(self.y, sh - 60))
        self.win = win
        self.canvas = tk.Canvas(win, width=COL_W, height=COL_H, background=KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.user_hidden = False
        self.expanded = False
        self._geometry()
        self._build_panel_widgets()
        self.sig = None
        self.tick()

    def close(self):
        if self.after_id and self.win is not None:
            try:
                self.win.after_cancel(self.after_id)
            except tk.TclError:
                pass
        self.after_id = None
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
        self.win = self.canvas = None

    def set_shot_hidden(self, flag):
        """Out of the way while the AI takes a screenshot (so it never covers what it is looking at, and is not in the picture)."""
        self.shot_hidden = flag
        self._visible()

    def _visible(self):
        if self.win is None:
            return
        try:
            if self.shot_hidden or self.user_hidden:
                self.win.withdraw()
            else:
                self.win.deiconify()
                self.win.attributes("-topmost", True)
        except tk.TclError:
            pass

    def _geometry(self):
        w, h = (EXP_W, EXP_H) if self.expanded else (COL_W, COL_H)
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        x = max(0, min(self.x, sw - w))
        y = max(0, min(self.y, sh - h - 40))
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self.canvas.configure(width=w, height=h)

    # ---------------------------------------------------------------- state
    def state(self):
        tr = self.ctl.tr
        if tr.pend:
            return "wait"
        return "work" if tr.busy else "idle"

    def status_line(self):
        tr = self.ctl.tr
        with tr.lock:
            msgs = list(tr.msgs[-6:])
        st = self.state()
        if st == "idle" and not msgs:
            return "Click to chat with the AI"
        for m in reversed(msgs):
            r, t = m["r"], m["t"]
            if r == "c":
                return "\u25B6 " + t
            if r == "a":
                return "\U0001F4AC " + t
            if r == "x":
                return "\u2716 " + t
            if r == "s":
                return "\u2139 " + t
            if r == "o" and st == "idle":
                return "\u2714 " + t
            if r == "u" and st == "work":
                return "Thinking\u2026"
        return "Ready" if st == "idle" else "Working\u2026"

    def tick(self):
        if self.win is None:
            return
        try:
            st = self.state()
            tr = self.ctl.tr
            pend = tr.pend["cmd"] if tr.pend else ""
            line = _clip(self.status_line(), 34)
            sig = (st, pend, line, self.expanded, tr.ver if self.expanded else 0)
            self.phase = (self.phase + 14) % 360
            if st == "work" or sig != self.sig:
                self.sig = sig
                self._draw()
            if tr.pend and not self.expanded and not self.user_hidden:
                self._visible()
        except tk.TclError:
            return
        self.after_id = self.win.after(70 if self.state() == "work" else 250, self.tick)

    # ---------------------------------------------------------------- drawing
    def _orb(self, cx, cy, r, st, label_size):
        c = self.canvas
        color = STATES[st][0]
        pulse = 0
        if st == "wait":
            pulse = 3 * (0.5 + 0.5 * math.sin(time.time() * 5))
        c.create_oval(cx - r - 2 - pulse, cy - r - 2 - pulse, cx + r + 2 + pulse, cy + r + 2 + pulse, fill="", outline=color, width=2, tags=("drag", "orb"))
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline="#FFFFFF", width=2, tags=("drag", "orb"))
        if st == "work":
            c.create_arc(cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4, start=self.phase, extent=110, style="arc", outline="#C4B5FD", width=3, tags=("drag", "orb"))
        c.create_text(cx, cy, text="AI", fill="#FFFFFF", font=(self.font, label_size, "bold"), tags=("drag", "orb"))

    def _draw(self):
        c = self.canvas
        keep = {self.panel_win, self.approve_win, self.input_win}
        for i in c.find_all():                      # clear the drawing but keep the three embedded widgets
            if i not in keep:
                c.delete(i)
        st = self.state()
        if self.expanded:
            self._draw_expanded(st)
        else:
            self._draw_collapsed(st)

    def _draw_collapsed(self, st):
        c = self.canvas
        tr = self.ctl.tr
        for w in (self.panel_win, self.approve_win, self.input_win):
            c.itemconfigure(w, state="hidden")
        _round_rect(c, 30, 12, COL_W - 4, COL_H - 12, 20, fill="#111827", outline="#1F2937", tags=("drag", "pill"))
        if tr.pend:
            c.create_text(66, COL_H // 2, text="Allow?", anchor="w", fill="#FBBF24", font=(self.font, 9, "bold"), tags=("drag", "pill"))
            c.create_text(110, COL_H // 2, text=_clip(tr.pend["cmd"], 15), anchor="w", fill="#E5E7EB", font=("Consolas" if IS_WIN else "DejaVu Sans Mono", 8), tags=("drag", "pill"))
            for tag, x, col, glyph in (("allow", COL_W - 56, "#16A34A", "\u2713"), ("deny", COL_W - 26, "#DC2626", "\u2715")):
                c.create_oval(x - 12, COL_H // 2 - 12, x + 12, COL_H // 2 + 12, fill=col, outline="", tags=(tag, "btn"))
                c.create_text(x, COL_H // 2, text=glyph, fill="#FFFFFF", font=(self.font, 11, "bold"), tags=(tag, "btn"))
            c.tag_bind("allow", "<ButtonRelease-1>", lambda e: self.ctl.answer(True))
            c.tag_bind("deny", "<ButtonRelease-1>", lambda e: self.ctl.answer(False))
        else:
            c.create_text(66, COL_H // 2, text=_clip(self.status_line(), 34), anchor="w", fill="#F3F4F6" if st != "idle" else "#9CA3AF",
                          font=(self.font, 9), tags=("drag", "pill"))
        self._orb(32, COL_H // 2, ORB_R - 2, st, 12)
        self._bind_drag()

    def _draw_expanded(self, st):
        c = self.canvas
        p = self.pal
        _round_rect(c, 2, 2, EXP_W - 2, EXP_H - 2, 22, fill=p["card"], outline=p["line"], width=1, tags=("drag", "card"))
        self._orb(36, 36, 20, st, 10)
        c.create_text(66, 28, text="AI assistant", anchor="w", fill=p["text"], font=(self.font, 12, "bold"), tags=("drag", "head"))
        c.create_text(66, 47, text=STATES[st][1], anchor="w", fill=STATES[st][0] if st != "idle" else p["muted"], font=(self.font, 9), tags=("drag", "head"))
        for tag, x, glyph in (("main", EXP_W - 62, "\u25A3"), ("collapse", EXP_W - 30, "\u2013")):
            c.create_oval(x - 13, 23, x + 13, 49, fill=p["bg"], outline="", tags=(tag, "btn"))
            c.create_text(x, 36, text=glyph, fill=p["muted"], font=(self.font, 12, "bold"), tags=(tag, "btn"))
        c.tag_bind("collapse", "<ButtonRelease-1>", lambda e: self.toggle(False))
        c.tag_bind("main", "<ButtonRelease-1>", lambda e: self.open_main())
        c.itemconfigure(self.panel_win, state="normal")
        c.itemconfigure(self.input_win, state="normal")
        c.itemconfigure(self.approve_win, state="normal" if self.ctl.tr.pend else "hidden")
        if self.ctl.tr.pend:
            self.approve_lbl.config(text="Run:  " + _clip(self.ctl.tr.pend["cmd"], 44))
        self.send_btn.config(text="Stop" if self.ctl.tr.busy else "Send", bg="#DC2626" if self.ctl.tr.busy else p["accent"])
        self._fill_messages()
        self._bind_drag()

    def _build_panel_widgets(self):
        """The text box, the Allow/Deny bar and the typing row are real widgets placed on the canvas (shown only when expanded)."""
        c, p, f = self.canvas, self.pal, self.font
        self.text = tk.Text(c, wrap="word", relief="flat", bd=0, highlightthickness=0, background=p["card"], foreground=p["text"], font=(f, 10),
                            padx=6, pady=4, spacing1=2, spacing3=2, cursor="arrow", state="disabled")
        for tag, color, extra in (("u", p["accent"], {"font": (f, 10, "bold")}), ("a", p["text"], {}), ("c", p["muted"], {"font": ("Consolas" if IS_WIN else "DejaVu Sans Mono", 8)}),
                                  ("o", p["ok"], {"font": (f, 9)}), ("x", p["err"], {"font": (f, 9)}), ("s", p["warn"], {"font": (f, 9)})):
            self.text.tag_configure(tag, foreground=color, **extra)
        self.panel_win = c.create_window(14, 62, anchor="nw", window=self.text, width=EXP_W - 28, height=EXP_H - 62 - 132, state="hidden")
        bar = tk.Frame(c, background=p["bg"])
        self.approve_lbl = tk.Label(bar, text="", background=p["bg"], foreground=p["text"], font=(f, 9), anchor="w")
        self.approve_lbl.pack(side="left", fill="x", expand=True, padx=8, pady=6)
        tk.Button(bar, text="Deny", command=lambda: self.ctl.answer(False), relief="flat", background=p["line"], foreground=p["text"], font=(f, 9, "bold"), width=6).pack(side="right", padx=(4, 8), pady=6)
        tk.Button(bar, text="Allow", command=lambda: self.ctl.answer(True), relief="flat", background="#16A34A", foreground="#FFFFFF", font=(f, 9, "bold"), width=6).pack(side="right", pady=6)
        self.approve_win = c.create_window(14, EXP_H - 128, anchor="nw", window=bar, width=EXP_W - 28, height=46, state="hidden")
        row = tk.Frame(c, background=p["card"])
        self.entry = tk.Entry(row, relief="flat", background=p["bg"], foreground=p["text"], insertbackground=p["text"], font=(f, 10), highlightthickness=1,
                              highlightbackground=p["line"], highlightcolor=p["accent"])
        self.entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        self.entry.bind("<Return>", lambda e: self._send())
        self.entry.bind("<Button-1>", lambda e: self.entry.focus_force())      # a window without a title bar needs the focus asked for
        self.send_btn = tk.Button(row, text="Send", command=self._send, relief="flat", background=p["accent"], foreground="#FFFFFF", font=(f, 9, "bold"), width=7)
        self.send_btn.pack(side="right", ipady=4)
        self.input_win = c.create_window(14, EXP_H - 72, anchor="nw", window=row, width=EXP_W - 28, height=44, state="hidden")

    def _fill_messages(self):
        tr = self.ctl.tr
        if tr.ver == self.shown_ver:
            return
        self.shown_ver = tr.ver
        with tr.lock:
            msgs = list(tr.msgs[-40:])
        t = self.text
        t.config(state="normal")
        t.delete("1.0", "end")
        if not msgs:
            t.insert("end", "Tell me what to do on this PC.\nI look at the screen and use the same commands the phone uses. Risky steps wait for your Allow.", "s")
        prefix = {"u": "You  ", "a": "", "c": "\u25B6 ", "o": "   \u2714 ", "x": "   \u2716 ", "s": ""}
        for m in msgs:
            t.insert("end", prefix.get(m["r"], "") + m["t"] + "\n", m["r"])
        t.see("end")
        t.config(state="disabled")

    # ---------------------------------------------------------------- actions
    def _send(self):
        if self.ctl.tr.busy:
            self.ctl.stop()
            return
        text = self.entry.get().strip()
        if not text:
            return
        ok, _ = self.ctl.ask(text)
        if ok:
            self.entry.delete(0, "end")

    def toggle(self, expand=None):
        want = (not self.expanded) if expand is None else expand
        if want == self.expanded:
            return
        if want:
            self.collapsed_pos = (self.x, self.y)
        self.expanded = want
        self._geometry()
        self.sig = None
        self.shown_ver = -1
        self.tick_now()
        if want:
            self.entry.focus_force()
        else:
            if getattr(self, "collapsed_pos", None):
                self.x, self.y = self.collapsed_pos
                self._geometry()

    def tick_now(self):
        if self.win is not None:
            self.sig = None
            self._draw()

    # ---------------------------------------------------------------- dragging (and "a click that did not move" = open / close)
    def _bind_drag(self):
        c = self.canvas
        c.tag_bind("drag", "<ButtonPress-1>", self._press)
        c.tag_bind("drag", "<B1-Motion>", self._motion)
        c.tag_bind("drag", "<ButtonRelease-1>", self._release)
        c.tag_bind("drag", "<Button-3>", self._menu)

    def _press(self, e):
        self.drag = (e.x_root, e.y_root, self.x, self.y, False)

    def _motion(self, e):
        if not self.drag:
            return
        x0, y0, wx, wy, moved = self.drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) + abs(dy) > 4:
            moved = True
        self.drag = (x0, y0, wx, wy, moved)
        if moved:
            self.x, self.y = wx + dx, wy + dy
            self._geometry()

    def _release(self, e):
        if not self.drag:
            return
        moved = self.drag[4]
        self.drag = None
        if moved:
            self.set_pos(self.x, self.y)
        else:
            tags = self.canvas.gettags("current")
            if ("orb" in tags or "pill" in tags) and not self.expanded:
                self.toggle(True)
            elif "orb" in tags and self.expanded:
                self.toggle(False)

    def _menu(self, e):
        m = tk.Menu(self.win, tearoff=0)
        m.add_command(label="Collapse" if self.expanded else "Open chat", command=lambda: self.toggle())
        m.add_command(label="Stop the AI", command=self.ctl.stop)
        m.add_command(label="Open the main window", command=self.open_main)
        m.add_command(label="Hide this window (bring it back in the AI tab)", command=self.hide_cb)
        m.tk_popup(e.x_root, e.y_root)

    def hide_by_user(self):
        self.user_hidden = True
        self._visible()
