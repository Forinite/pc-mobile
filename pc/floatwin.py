"""The AI's floating window: a small, slightly see-through round icon, always on top, that you can drag anywhere - also while the AI works.
It stays quiet when idle (just the orb). While the AI works, or for a few seconds after it said something, a one-line status pill slides
out beside it. Click the orb and it opens into a compact chat panel (messages, thoughts, memory, Allow / Deny, Stop, a box to type in).
While the AI waits for your OK the orb turns amber and shows Allow / Deny buttons right there, so the panel does not even have to be opened.

Only drawing and clicks: everything it shows comes from the ai.Controller (ctl.tr is the transcript), everything it does goes back to it
(ctl.ask / answer / stop). All calls are on the Tk (window) thread."""
import math
import sys
import time
import tkinter as tk

IS_WIN = sys.platform == "win32"
KEY = "#010203"                                   # see-through colour: gives the round / rounded shapes
ORB_R = 22
COL_W, COL_H = 268, 52                            # collapsed: just the small orb; the text pill appears only while there is something to say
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
        self.pill_until = 0.0               # the status pill is shown until this time (it only shows while working, or briefly after)
        self.seen_ver = -1
        self.view = "chat"                  # the expanded panel shows "chat" (with thoughts) or "memory"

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
        self._bind_canvas()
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
            line = _clip(self.status_line(), 30)
            now = time.time()
            if st != "idle" or tr.ver != self.seen_ver:
                if st != "idle" or self.seen_ver != -1:
                    self.pill_until = now + 6
                self.seen_ver = tr.ver
            pill = st != "idle" or now < self.pill_until
            sig = (st, pend, line, self.expanded, tr.ver if self.expanded else 0, pill, self.view)
            self.phase = (self.phase + 14) % 360
            if st == "work" or sig != self.sig:
                self.sig = sig
                self._draw()
            quiet = not self.expanded and not pill
            try:
                self.win.attributes("-alpha", 0.62 if quiet else 1.0)
            except tk.TclError:
                pass
            if tr.pend and not self.expanded and not self.user_hidden:
                self._visible()
        except tk.TclError:
            return
        self.after_id = self.win.after(80 if self.state() == "work" else 250, self.tick)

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
        cy = COL_H // 2
        if tr.pend or st != "idle" or time.time() < self.pill_until:
            _round_rect(c, 26, 9, COL_W - 4, COL_H - 9, 17, fill="#111827", outline="#1F2937", tags=("drag", "pill"))
            if tr.pend:
                c.create_text(52, cy, text="Allow?", anchor="w", fill="#FBBF24", font=(self.font, 9, "bold"), tags=("drag", "pill"))
                c.create_text(94, cy, text=_clip(tr.pend["cmd"], 14), anchor="w", fill="#E5E7EB", font=("Consolas" if IS_WIN else "DejaVu Sans Mono", 8), tags=("drag", "pill"))
                for tag, x, col, glyph in (("allow", COL_W - 50, "#16A34A", "\u2713"), ("deny", COL_W - 24, "#DC2626", "\u2715")):
                    c.create_oval(x - 11, cy - 11, x + 11, cy + 11, fill=col, outline="", tags=(tag, "btn"))
                    c.create_text(x, cy, text=glyph, fill="#FFFFFF", font=(self.font, 10, "bold"), tags=(tag, "btn"))
            else:
                c.create_text(54, cy, text=_clip(self.status_line(), 30), anchor="w", fill="#F3F4F6" if st != "idle" else "#9CA3AF", font=(self.font, 9), tags=("drag", "pill"))
        self._orb(ORB_R + 4, cy, ORB_R - 4, st, 10)

    def _draw_expanded(self, st):
        c = self.canvas
        p = self.pal
        _round_rect(c, 2, 2, EXP_W - 2, EXP_H - 2, 22, fill=p["card"], outline=p["line"], width=1, tags=("drag", "card"))
        self._orb(36, 36, 20, st, 10)
        c.create_text(66, 28, text="AI assistant", anchor="w", fill=p["text"], font=(self.font, 12, "bold"), tags=("drag", "head"))
        c.create_text(66, 47, text=STATES[st][1] if self.view == "chat" else "Memory (what it keeps in mind)", anchor="w", fill=STATES[st][0] if st != "idle" else p["muted"], font=(self.font, 9), tags=("drag", "head"))
        for tag, x, glyph in (("memory", EXP_W - 94, "\u2630" if self.view == "chat" else "\u2715"), ("main", EXP_W - 62, "\u25A3"), ("collapse", EXP_W - 30, "\u2013")):
            c.create_oval(x - 13, 23, x + 13, 49, fill=p["accent"] if (tag == "memory" and self.view == "memory") else p["bg"], outline="", tags=(tag, "btn"))
            c.create_text(x, 36, text=glyph, fill="#FFFFFF" if (tag == "memory" and self.view == "memory") else p["muted"], font=(self.font, 12, "bold"), tags=(tag, "btn"))
        c.itemconfigure(self.panel_win, state="normal")
        c.itemconfigure(self.input_win, state="normal")
        c.itemconfigure(self.approve_win, state="normal" if self.ctl.tr.pend else "hidden")
        if self.ctl.tr.pend:
            self.approve_lbl.config(text="Run:  " + _clip(self.ctl.tr.pend["cmd"], 44))
        self.send_btn.config(text="Stop" if self.ctl.tr.busy else "Send", bg="#DC2626" if self.ctl.tr.busy else p["accent"])
        self._fill_messages()

    def _build_panel_widgets(self):
        """The text box, the Allow/Deny bar and the typing row are real widgets placed on the canvas (shown only when expanded)."""
        c, p, f = self.canvas, self.pal, self.font
        self.text = tk.Text(c, wrap="word", relief="flat", bd=0, highlightthickness=0, background=p["card"], foreground=p["text"], font=(f, 10),
                            padx=6, pady=4, spacing1=2, spacing3=2, cursor="arrow", state="disabled")
        for tag, color, extra in (("u", p["accent"], {"font": (f, 10, "bold")}), ("a", p["text"], {}), ("c", p["muted"], {"font": ("Consolas" if IS_WIN else "DejaVu Sans Mono", 8)}),
                                  ("o", p["ok"], {"font": (f, 9)}), ("x", p["err"], {"font": (f, 9)}), ("s", p["warn"], {"font": (f, 9)}),
                                  ("t", p["muted"], {"font": (f, 9, "italic"), "lmargin1": 8, "lmargin2": 8}), ("m", p["text"], {"font": (f, 9)}), ("mh", p["accent"], {"font": (f, 9, "bold")})):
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
        mem = getattr(self.ctl, "memory", None)
        stamp = (tr.ver, self.view, mem.ver if mem is not None else 0)
        if stamp == self.shown_ver:
            return
        self.shown_ver = stamp
        t = self.text
        t.config(state="normal")
        t.delete("1.0", "end")
        if self.view == "memory":
            if mem is None or not mem.items:
                t.insert("end", "Nothing in memory yet.\nWhen you tell the AI what you like or do not want, it keeps a note here. Manage the notes in the AI tab.", "s")
            else:
                for kind, title in (("like", "You like"), ("dont", "You do not want"), ("fact", "Facts"), ("task", "This task")):
                    rows = [m for m in mem.items if m["kind"] == kind]
                    if rows:
                        t.insert("end", title + "\n", "mh")
                        for m in rows:
                            t.insert("end", "  \u2022 " + m["text"] + "\n", "m")
            t.config(state="disabled")
            return
        with tr.lock:
            msgs = list(tr.msgs[-40:])
        if not msgs:
            t.insert("end", "Tell me what to do on this PC.\nI look at the screen and use the same commands the phone uses. Risky steps wait for your Allow.", "s")
        prefix = {"u": "You  ", "a": "", "c": "\u25B6 ", "o": "   \u2714 ", "x": "   \u2716 ", "s": "", "t": "\U0001F4AD "}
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

    # ---------------------------------------------------------------- dragging, and "a click that did not move" = a button
    # The mouse is handled on the canvas itself and the thing under it is looked up when needed: the picture is redrawn many times a
    # second while the AI works, so bindings on the drawn items would die mid-drag (that made the window impossible to move).
    def _bind_canvas(self):
        c = self.canvas
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._motion)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Button-3>", self._menu)

    def _hit(self, e):
        c = self.canvas
        for i in reversed(c.find_overlapping(e.x, e.y, e.x, e.y)):
            tags = c.gettags(i)
            if tags:
                return set(tags)
        return set()

    def _press(self, e):
        self.drag = (e.x_root, e.y_root, self.x, self.y, False, self._hit(e))

    def _motion(self, e):
        if not self.drag:
            return
        x0, y0, wx, wy, moved, tags = self.drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) + abs(dy) > 4:
            moved = True
        self.drag = (x0, y0, wx, wy, moved, tags)
        if moved and not (tags & {"allow", "deny"}):
            self.x, self.y = wx + dx, wy + dy
            self._geometry()

    def _release(self, e):
        if not self.drag:
            return
        moved, tags = self.drag[4], self.drag[5]
        self.drag = None
        if moved:
            self.set_pos(self.x, self.y)
            return
        end = self._hit(e)
        if "allow" in tags and "allow" in end:
            self.ctl.answer(True)
        elif "deny" in tags and "deny" in end:
            self.ctl.answer(False)
        elif "collapse" in tags and "collapse" in end:
            self.toggle(False)
        elif "main" in tags and "main" in end:
            self.open_main()
        elif "memory" in tags and "memory" in end:
            self.view = "memory" if self.view == "chat" else "chat"
            self.sig = None
            self.tick_now()
        elif ("orb" in tags or "pill" in tags) and not self.expanded:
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
