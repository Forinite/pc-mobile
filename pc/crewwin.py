"""The team window: every AI of the team as a card with its level, and the recruit window that builds a new teammate in four small steps.
Only the look and the clicks; the rules are in crew.py. Points come from what a member really did (checks, problems found).
Everything is drawn on canvases with plain symbols, so it looks the same on Windows, macOS and Linux. All calls come from the window thread."""
import random
import sys
import tkinter as tk
from tkinter import messagebox

import crew
import team

BG, PANEL, CARD, HOVER, LINE = "#0B1220", "#111B2E", "#17233A", "#1F2F4D", "#2B3D5F"
TEXT, DIM, GOLD, GOOD, BAD, ACCENT = "#F1F5F9", "#93A4BF", "#FBBF24", "#34D399", "#FB7185", "#38BDF8"
FONT = "Segoe UI" if sys.platform == "win32" else "TkDefaultFont"
SYMBOL = "Segoe UI Symbol" if sys.platform == "win32" else FONT
CORE = {"operator": ("\u265E", "#38BDF8", "Gives the commands", "Leads every task"),
        "reviewer": ("\u2609", "#34D399", "Checks the thinking", "Votes, checks results"),
        "planner": ("\u2690", "#FBBF24", "Breaks tasks into steps", "Plans, votes"),
        "advocate": ("\u2665", "#F472B6", "Speaks for you", "Votes, final say")}
ABILITY = {"advise": ("Advise", "Shares tips before the work starts", "1 request per task"),
           "vote": ("Guard", "Votes on every step that changes something, and can stop it", "1 request per step"),
           "final": ("Inspect", "Checks the finished result", "1 request at the end")}
W, H = 176, 196                                  # one card


def round_box(c, x, y, w, h, r=14, **kw):
    p = [x + r, y, x + w - r, y, x + w, y, x + w, y + r, x + w, y + h - r, x + w, y + h, x + w - r, y + h, x + r, y + h, x, y + h, x, y + h - r, x, y + r, x, y]
    return c.create_polygon(p, smooth=True, **kw)


def draw_card(c, x, y, m, stat=None, keys=0, selected=False, tag="card"):
    """m: {"name", "icon", "color", "purpose", "tagline", "on"}. keys: its own keys (None = say nothing)."""
    on = m.get("on", True)
    color, ink = (m["color"], TEXT) if on else ("#64748B", DIM)
    round_box(c, x, y, W, H, fill=HOVER if selected else CARD, outline=color if selected else LINE, width=2 if selected else 1, tags=tag)
    lv, rank, part = crew.level(stat)
    cx, cy = x + W / 2, y + 48
    c.create_oval(cx - 31, cy - 31, cx + 31, cy + 31, outline=LINE, width=4, tags=tag)
    if part > 0:                                 # the ring fills up towards the next level
        c.create_arc(cx - 31, cy - 31, cx + 31, cy + 31, start=90, extent=-359.9 * part, style="arc", outline=color, width=4, tags=tag)
    c.create_oval(cx - 24, cy - 24, cx + 24, cy + 24, fill=color, outline="", tags=tag)
    c.create_text(cx, cy, text=m["icon"], font=(SYMBOL, 19), fill=BG, tags=tag)
    c.create_text(cx, y + 95, text=m["name"] or "?", font=(FONT, 12, "bold"), fill=ink, tags=tag)
    c.create_text(cx, y + 113, text=f"Level {lv}  \u00b7  {rank}" if on else "On the bench", font=(FONT, 8), fill=GOLD if on else DIM, tags=tag)
    c.create_text(cx, y + 142, text=crew.one_line(m.get("purpose"), 42) + ("\u2026" if len(m.get("purpose") or "") > 42 else ""), width=W - 24, justify="center", font=(FONT, 8), fill=DIM, tags=tag)
    c.create_text(cx, y + 168, text=m.get("tagline", ""), font=(FONT, 8, "bold"), fill=color, tags=tag)
    if keys is not None:
        c.create_text(cx, y + 183, text=("\u25ae" * min(keys, 6) + f"  {keys} key{'s' if keys != 1 else ''}") if keys else m.get("nokeys", "shares the operator's keys"), font=(FONT, 7), fill=GOOD if keys else DIM, tags=tag)


def tagline(powers):
    return "  \u00b7  ".join(ABILITY[p][0] for p in crew.POWERS if p in powers) or "no ability yet"


def Btn(master, text, command, main=False):
    """A flat button that keeps its colours on every system, and works with Tab + Enter/Space. .enable(yes) switches it on or off."""
    back, over, ink = (ACCENT, "#7DD3FC", BG) if main else (CARD, HOVER, TEXT)
    b = tk.Label(master, text=text, background=back, foreground=ink, font=(FONT, 10, "bold" if main else "normal"), padx=14, pady=7, cursor="hand2", takefocus=1,
                 highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD)
    b.off = False

    def go(_e=None):
        if not b.off:
            command()
        return "break"

    def enable(yes):
        b.off = not yes
        b.configure(foreground=ink if yes else "#64748B", cursor="hand2" if yes else "arrow")
    b.enable = enable
    for ev in ("<Button-1>", "<Return>", "<space>"):
        b.bind(ev, go)
    b.bind("<Enter>", lambda e: b.off or b.configure(background=over))
    b.bind("<Leave>", lambda e: b.configure(background=back))
    return b


def label(master, text, size=10, bold=False, color=TEXT, bg=PANEL, **kw):
    return tk.Label(master, text=text, font=(FONT, size, "bold" if bold else "normal"), foreground=color, background=bg, justify="left", anchor="w", **kw)


def entry(master, var, **kw):
    return tk.Entry(master, textvariable=var, background=CARD, foreground=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 11), highlightthickness=1,
                    highlightbackground=LINE, highlightcolor=ACCENT, **kw)


# ---------------------------------------------------------------------------------------------------------------------------
class TeamWindow:
    """app needs: crew, guide, role_pools, crew_save(member, text, keys, model), crew_remove(id), ai_team_dialog(role), ai_cfg(), AI_MODELS."""
    COLS = 4

    def __init__(self, app):
        self.app, self.sel = app, "operator"
        w = self.win = tk.Toplevel(app)
        w.title("Your AI team")
        w.configure(background=BG)
        w.geometry(f"800x{max(480, min(680, w.winfo_screenheight() - 110))}+70+20")
        w.minsize(800, 420)
        top = tk.Frame(w, background=BG)
        top.pack(fill="x", padx=18, pady=(14, 4))
        label(top, "Your AI team", 18, True, bg=BG).pack(side="left")
        self.info = label(top, "", 9, color=DIM, bg=BG)
        self.info.pack(side="right")
        mid = tk.Frame(w, background=BG)
        mid.pack(fill="both", expand=True, padx=12)
        self.cv = tk.Canvas(mid, background=BG, highlightthickness=0)
        sb = tk.Scrollbar(mid, command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.cv.bind("<MouseWheel>", lambda e: self.cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        bar = tk.Frame(w, background=PANEL)
        bar.pack(fill="x", side="bottom")
        self.head = label(bar, "", 11, True)
        self.head.pack(fill="x", padx=16, pady=(10, 0))
        self.about = label(bar, "", 9, color=DIM, wraplength=750)
        self.about.pack(fill="x", padx=16, pady=(0, 6))
        self.row = tk.Frame(bar, background=PANEL)
        self.row.pack(fill="x", padx=12, pady=(0, 12))
        self.draw()

    def member(self, rid):
        if rid in CORE:
            icon, color, purpose, tag = CORE[rid]
            return {"id": rid, "name": team.LABEL[rid], "icon": icon, "color": color, "purpose": purpose, "tagline": tag, "on": True, **({"nokeys": "no keys yet"} if rid == "operator" else {})}
        m = self.app.crew.get(rid)
        return m and dict(m, tagline=tagline(m["powers"]))

    def keys(self, rid):
        pool = self.app.key_pool if rid == "operator" else self.app.role_pools.get(rid)
        return len(pool.keys) if pool else 0

    def draw(self):
        if not self.win.winfo_exists():
            return
        c, ids = self.cv, list(CORE) + [m["id"] for m in self.app.crew.members]
        if self.sel not in ids:
            self.sel = "operator"
        c.delete("all")
        spots = ids + (["+"] if len(self.app.crew.members) < crew.MAX_CREW else [])
        for i, rid in enumerate(spots):
            x, y, tag = 6 + (i % self.COLS) * (W + 12), 8 + (i // self.COLS) * (H + 12), "spot%d" % i
            if rid == "+":
                round_box(c, x, y, W, H, fill=BG, outline=ACCENT, dash=(5, 5), tags=tag)
                c.create_text(x + W / 2, y + 78, text="+", font=(FONT, 40), fill=ACCENT, tags=tag)
                c.create_text(x + W / 2, y + 128, text="Recruit a teammate", font=(FONT, 11, "bold"), fill=TEXT, tags=tag)
                c.create_text(x + W / 2, y + 150, text=f"{crew.MAX_CREW - len(self.app.crew.members)} places free", font=(FONT, 8), fill=DIM, tags=tag)
                c.tag_bind(tag, "<Button-1>", lambda e: self.recruit())
            else:
                draw_card(c, x, y, self.member(rid), self.app.crew.stats.get(rid), self.keys(rid), rid == self.sel, tag)
                c.tag_bind(tag, "<Button-1>", lambda e, r=rid: self.pick(r))
            c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"))
            c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""))
        c.configure(scrollregion=(0, 0, self.COLS * (W + 12), 16 + ((len(spots) - 1) // self.COLS + 1) * (H + 12)))
        voters = 3 + sum("vote" in m["powers"] for m in self.app.crew.active())
        self.info.configure(text=f"{4 + len(self.app.crew.active())} active   \u00b7   a checked step uses {voters} requests" + ("" if self.app.ai_cfg()["team"] else "   \u00b7   the AI team is switched off"))
        self.detail()

    def pick(self, rid):
        self.sel = rid
        self.draw()

    def detail(self):
        m, s = self.member(self.sel), self.app.crew.stats.get(self.sel) or {"checks": 0, "catches": 0}
        self.head.configure(text=m["name"], foreground=m["color"])
        did = f"{s['checks']} commands run" if self.sel == "operator" else f"{s['checks']} checks done, {s['catches']} problems found"
        self.about.configure(text=(m["purpose"] or "No purpose yet.") + f"\n{did}. Points are for fun: they do not change how the team decides.")
        for w in self.row.winfo_children():
            w.destroy()
        own = self.sel not in CORE
        items = [("Keys, model and rules", lambda: self.app.ai_team_dialog(self.sel)) if self.sel != "operator" else ("Rules and keys of the team", lambda: self.app.ai_team_dialog())]
        items.append(("Open instructions", lambda: self.app.crew_open_text(self.sel)))
        if own:
            items = [("Edit", lambda: self.recruit(self.sel))] + items + [("Send to the bench" if m["on"] else "Back in the team", self.bench), ("Dismiss", self.dismiss)]
        for text, cmd in items:
            Btn(self.row, text, cmd, main=text == "Edit").pack(side="left", padx=4)
        if len(self.app.crew.members) < crew.MAX_CREW:
            Btn(self.row, "+  Recruit", self.recruit, main=True).pack(side="right", padx=4)

    def bench(self):
        m = self.app.crew.get(self.sel)
        self.app.crew.put(dict(m, on=not m["on"]))
        self.draw()

    def dismiss(self):
        m = self.app.crew.get(self.sel)
        n = self.keys(m["id"])
        if messagebox.askyesno("Your AI team", f"Dismiss {m['name']}?\n\nIts instructions, its points" + (f" and its {n} key(s)" if n else "") + " are removed from this PC. "
                               "To keep them for later, send it to the bench instead.", parent=self.win):
            self.app.crew_remove(m["id"])
            self.draw()

    def recruit(self, mid=None):
        old = getattr(self, "wiz", None)
        if old is not None and old.win.winfo_exists():
            old.win.lift()
            return
        self.wiz = Recruit(self, mid)


# ---------------------------------------------------------------------------------------------------------------------------
class Recruit:
    """Four steps, with the card of the new teammate growing next to them. mid = change that teammate instead."""
    STEPS = ("Choose a role", "Give it a face", "Set its mission", "Power it up")

    def __init__(self, hq, mid=None):
        self.hq, self.app, self.mid, self.step, self.keys, self.tpl = hq, hq.app, mid, 0, [], None
        old = self.app.crew.get(mid) if mid else None
        self.m = dict(old) if old else {"name": "", "icon": crew.ICONS[0], "color": crew.COLORS[0], "purpose": "", "powers": [], "on": True}
        self.text = self.app.guide.text(mid) if old else ""
        self.model = (self.app.ai_cfg()["team_models"].get(mid) or "") if old else ""
        w = self.win = tk.Toplevel(hq.win)
        w.title("Change a teammate" if old else "Recruit a teammate")
        w.configure(background=BG)
        w.geometry("800x560+90+30")
        w.minsize(800, 540)
        w.transient(hq.win)
        side = tk.Frame(w, background=BG)
        side.pack(side="left", fill="y", padx=(16, 8), pady=14)
        self.cv = tk.Canvas(side, width=W + 4, height=H + 74, background=BG, highlightthickness=0)
        self.cv.pack()
        self.todo = label(side, "", 9, color=DIM, bg=BG)
        self.todo.pack(fill="x", pady=(6, 0))
        main = tk.Frame(w, background=PANEL)
        main.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self.dots = tk.Canvas(main, height=52, background=PANEL, highlightthickness=0)
        self.dots.pack(fill="x", padx=18, pady=(12, 0))
        foot = tk.Frame(main, background=PANEL)
        foot.pack(side="bottom", fill="x", padx=18, pady=14)
        self.back = Btn(foot, "Back", lambda: self.show(self.step - 1))
        self.back.pack(side="left")
        self.next = Btn(foot, "Next", self.forward, main=True)
        self.next.pack(side="right")
        self.msg = label(foot, "", 9, color=BAD, wraplength=320)
        self.msg.pack(side="left", padx=12)
        self.page = tk.Frame(main, background=PANEL)
        self.page.pack(fill="both", expand=True, padx=18, pady=4)
        w.bind("<Escape>", lambda e: w.destroy())
        self.show(1 if old else 0)

    # ---- the card and the readiness
    def checks(self):
        return (("a name", bool(self.m["name"])), ("a purpose", bool(self.m["purpose"])), ("instructions", bool(self.text.strip())), ("an ability", bool(self.m["powers"])),
                ("own keys (optional)", bool(self.keys or (self.mid and self.hq.keys(self.mid)))))

    def card(self):
        c, done = self.cv, self.checks()
        c.delete("all")
        draw_card(c, 2, 2, dict(self.m, tagline=tagline(self.m["powers"])), self.app.crew.stats.get(self.mid), None)
        n = sum(ok for _, ok in done)
        c.create_text(2, H + 26, anchor="w", text=f"Readiness  {n * 20}%", font=(FONT, 9, "bold"), fill=GOOD if n == 5 else TEXT)
        for i in range(5):
            c.create_rectangle(2 + i * 35, H + 40, 32 + i * 35, H + 50, fill=self.m["color"] if i < n else CARD, outline="")
        self.todo.configure(text="\n".join(("\u2713 " if ok else "\u25cb ") + t for t, ok in done))

    def show(self, step):
        self.step = max(0, min(3, step))
        self.msg.configure(text="")
        for w in self.page.winfo_children():
            w.destroy()
        d = self.dots
        d.delete("all")
        for i, t in enumerate(self.STEPS):
            x, on = 14 + i * 140, i <= self.step
            if i:
                d.create_line(x - 126, 14, x - 14, 14, fill=ACCENT if on else LINE, width=3)
            d.create_oval(x - 12, 2, x + 12, 26, fill=ACCENT if on else CARD, outline="")
            d.create_text(x, 14, text="\u2713" if i < self.step else str(i + 1), font=(SYMBOL, 9, "bold"), fill=BG if on else DIM)
            d.create_text(x - 12, 40, anchor="w", text=t, font=(FONT, 9, "bold" if i == self.step else "normal"), fill=TEXT if i == self.step else DIM)
        self.back.enable(self.step > (1 if self.mid else 0))
        self.next.configure(text="Next" if self.step < 3 else ("Save" if self.mid else "Recruit!"))
        (self.page_role, self.page_face, self.page_mission, self.page_power)[self.step]()
        self.card()

    # ---- 1. role
    def page_role(self):
        label(self.page, "Who does your team need? Every role is a starting point, you can change all of it.", 10, color=DIM, wraplength=520).pack(fill="x", pady=(0, 8))
        c = tk.Canvas(self.page, background=PANEL, highlightthickness=0, height=340)
        c.pack(fill="both", expand=True)
        for i, t in enumerate(crew.TEMPLATES):
            x, y, tag, sel = 2 + (i % 2) * 272, 4 + (i // 2) * 108, "t%d" % i, self.tpl == t["key"]
            round_box(c, x, y, 262, 98, fill=HOVER if sel else CARD, outline=t["color"] if sel else LINE, width=2 if sel else 1, tags=tag)
            c.create_oval(x + 14, y + 27, x + 58, y + 71, fill=t["color"], outline="", tags=tag)
            c.create_text(x + 36, y + 49, text=t["icon"], font=(SYMBOL, 17), fill=BG, tags=tag)
            c.create_text(x + 72, y + 20, anchor="w", text=t["title"], font=(FONT, 11, "bold"), fill=TEXT, tags=tag)
            c.create_text(x + 72, y + 32, anchor="nw", width=180, text=t["purpose"] or "An empty card. You decide everything.", font=(FONT, 8), fill=DIM, tags=tag)
            c.create_text(x + 72, y + 86, anchor="w", text=tagline(t["powers"]), font=(FONT, 8, "bold"), fill=t["color"], tags=tag)
            c.tag_bind(tag, "<Button-1>", lambda e, t=t: self.choose(t))
            c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"))
            c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""))

    def choose(self, t):
        self.tpl = t["key"]
        self.m.update(icon=t["icon"], color=t["color"], purpose=t["purpose"], powers=list(t["powers"]), name=self.free_name(t))
        self.text = t["text"]
        self.show(1)

    def free_name(self, t):
        free = [n for n in t["names"] if not self.app.crew.name_taken(n) and n != self.m["name"]]
        return random.choice(free) if free else ""

    # ---- 2. face
    def page_face(self):
        label(self.page, "Name", 10, True).pack(fill="x", pady=(4, 2))
        row = tk.Frame(self.page, background=PANEL)
        row.pack(fill="x")
        var = tk.StringVar(value=self.m["name"])

        def typed(*_):
            self.m["name"] = crew.one_line(var.get(), crew.MAX_NAME)
            self.card()
        var.trace_add("write", typed)
        e = entry(row, var, width=24)
        e.pack(side="left", ipady=5)
        e.bind("<Return>", lambda _e: self.forward())
        e.focus_set()
        names = {"names": sum((t["names"] for t in crew.TEMPLATES), ())}
        Btn(row, "Surprise me", lambda: var.set(self.free_name(names) or var.get())).pack(side="left", padx=8)
        label(self.page, "Emblem", 10, True).pack(fill="x", pady=(16, 2))
        c = tk.Canvas(self.page, background=PANEL, highlightthickness=0, height=210)
        c.pack(fill="x")

        def draw():
            c.delete("all")
            for i, ic in enumerate(crew.ICONS):
                x, y, tag, sel = 4 + (i % 9) * 56, 4 + (i // 9) * 56, "i%d" % i, ic == self.m["icon"]
                round_box(c, x, y, 48, 48, 12, fill=self.m["color"] if sel else CARD, outline=TEXT if sel else LINE, tags=tag)
                c.create_text(x + 24, y + 24, text=ic, font=(SYMBOL, 16), fill=BG if sel else TEXT, tags=tag)
                c.tag_bind(tag, "<Button-1>", lambda e, v=ic: put("icon", v))
            c.create_text(4, 134, anchor="w", text="Colour", font=(FONT, 10, "bold"), fill=TEXT)
            for i, col in enumerate(crew.COLORS):
                x, tag = 6 + i * 48, "c%d" % i
                c.create_oval(x, 152, x + 36, 188, fill=col, outline=TEXT if col == self.m["color"] else PANEL, width=3, tags=tag)
                c.tag_bind(tag, "<Button-1>", lambda e, v=col: put("color", v))

        def put(k, v):
            self.m[k] = v
            draw()
            self.card()
        draw()

    # ---- 3. mission
    def page_mission(self):
        label(self.page, "Purpose, in one sentence", 10, True).pack(fill="x", pady=(2, 2))
        var = tk.StringVar(value=self.m["purpose"])

        def typed(*_):
            self.m["purpose"] = crew.one_line(var.get(), crew.MAX_PURPOSE)
            self.card()
        var.trace_add("write", typed)
        entry(self.page, var).pack(fill="x", ipady=4)
        label(self.page, "Abilities: when does it step in?", 10, True).pack(fill="x", pady=(10, 2))
        row = tk.Canvas(self.page, background=PANEL, highlightthickness=0, height=94)
        row.pack(fill="x")

        def draw():
            row.delete("all")
            for i, p in enumerate(crew.POWERS):
                x, tag, on, (name, what, cost) = 2 + i * 180, "p%d" % i, p in self.m["powers"], ABILITY[p]
                round_box(row, x, 2, 172, 88, 12, fill=HOVER if on else CARD, outline=self.m["color"] if on else LINE, width=2 if on else 1, tags=tag)
                row.create_text(x + 12, 17, anchor="w", text=("\u2713 " if on else "+ ") + name, font=(SYMBOL, 10, "bold"), fill=self.m["color"] if on else TEXT, tags=tag)
                row.create_text(x + 12, 28, anchor="nw", width=152, text=what, font=(FONT, 8), fill=DIM, tags=tag)
                row.create_text(x + 12, 79, anchor="w", text="\u26A1 " + cost, font=(SYMBOL, 8), fill=GOLD, tags=tag)
                row.tag_bind(tag, "<Button-1>", lambda e, p=p: flip(p))

        def flip(p):
            self.m["powers"] = [x for x in crew.POWERS if (x in self.m["powers"]) != (x == p)]
            draw()
            self.card()
        draw()
        label(self.page, "Instructions: how should it work?", 10, True).pack(fill="x", pady=(10, 2))
        box = tk.Text(self.page, height=8, wrap="word", background=CARD, foreground=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 10), padx=8, pady=6, highlightthickness=1,
                      highlightbackground=LINE, highlightcolor=ACCENT, undo=True)
        box.insert("1.0", self.text)
        box.pack(fill="both", expand=True)

        def wrote(_e=None):
            self.text = box.get("1.0", "end").strip()[:crew.MAX_TEXT]
            self.card()
        box.bind("<KeyRelease>", wrote)
        box.bind("<<Modified>>", lambda e: (box.edit_modified(False), wrote()) if box.edit_modified() else None)

    # ---- 4. keys
    def page_power(self):
        label(self.page, "Give it its own API keys, so that it does not use up the operator's free limit. You can also skip this and add keys later. "
                         "Keys of the same Google project share one limit.", 10, color=DIM, wraplength=530).pack(fill="x", pady=(2, 8))
        row = tk.Frame(self.page, background=PANEL)
        row.pack(fill="x")
        kv, nv = tk.StringVar(), tk.StringVar()
        label(row, "Key", 9, color=DIM).grid(row=0, column=0, sticky="w")
        label(row, "Name (optional)", 9, color=DIM).grid(row=0, column=1, sticky="w", padx=8)
        e = entry(row, kv, width=36, show="\u2022")
        e.grid(row=1, column=0, ipady=5)
        entry(row, nv, width=14).grid(row=1, column=1, ipady=5, padx=8)
        cells = tk.Canvas(self.page, background=PANEL, highlightthickness=0, height=150)

        def draw():
            cells.delete("all")
            have = [(r["label"], r["tail"], None) for r in self.app.role_pools[self.mid].rows()] if self.mid in self.app.role_pools else []
            rows = have + [(n, "\u2026" + k[-4:], i) for i, (k, n) in enumerate(self.keys)]
            for i in range(max(2, min(8, len(rows)))):
                x, y = 2 + (i % 4) * 134, 6 + (i // 4) * 72
                full = i < len(rows)
                round_box(cells, x, y, 124, 60, 10, fill=CARD, outline=GOOD if full else LINE, dash=() if full else (4, 4))
                if full:
                    cells.create_text(x + 12, y + 20, anchor="w", text="\u26A1 " + (rows[i][0] or "Key")[:12], font=(SYMBOL, 10, "bold"), fill=GOOD)
                    cells.create_text(x + 12, y + 42, anchor="w", text=rows[i][1] + ("" if rows[i][2] is None else "     \u2715 remove"), font=(FONT, 8), fill=DIM)
                else:
                    cells.create_text(x + 62, y + 30, text="empty cell", font=(FONT, 9), fill=DIM)
            self.cell_rows = rows

        def click(ev):
            i = int((ev.x - 2) // 134) + 4 * int((ev.y - 6) // 72)
            if 0 <= i < len(self.cell_rows) and self.cell_rows[i][2] is not None:
                del self.keys[self.cell_rows[i][2]]
                draw()
                self.card()

        def add(_e=None):
            k = kv.get().strip()
            if len(k) < 20 or len(k.split()) != 1:
                self.msg.configure(text="That does not look like an API key (one long word, about 39 characters).")
                return
            if k in [x for x, _ in self.keys] or (self.mid in self.app.role_pools and k in [x["key"] for x in self.app.role_pools[self.mid].keys]):
                self.msg.configure(text="That key is already in a cell.")
                return
            self.keys.append((k, crew.one_line(nv.get(), 30)))
            kv.set("")
            nv.set("")
            self.msg.configure(text="")
            draw()
            self.card()
        self.add_key, self.key_var = add, kv
        e.bind("<Return>", add)
        Btn(row, "Insert key", add).grid(row=1, column=2)
        cells.pack(fill="x", pady=(12, 4))
        cells.bind("<Button-1>", click)
        draw()
        label(self.page, "Model (empty = the same as the operator)", 10, True).pack(fill="x", pady=(4, 2))
        mv = tk.StringVar(value=self.model)
        mv.trace_add("write", lambda *_: setattr(self, "model", mv.get().strip()))
        line = tk.Frame(self.page, background=PANEL)
        line.pack(fill="x")
        entry(line, mv, width=30).pack(side="left", ipady=4)
        cfg = self.app.ai_cfg()
        pick = tk.Menubutton(line, text="Choose \u25be", background=CARD, foreground=TEXT, activebackground=HOVER, activeforeground=TEXT, relief="flat", padx=10, pady=5, font=(FONT, 10))
        menu = tk.Menu(pick, tearoff=0)
        for name in ("",) + tuple(self.app.AI_MODELS["ollama" if cfg["provider"] == "ollama" else "gemini"]):
            menu.add_command(label=name or "(the operator's)", command=lambda n=name: mv.set(n))
        pick.configure(menu=menu)
        pick.pack(side="left", padx=8)

    # ---- on
    def problem(self):
        if self.step >= 1 and not self.m["name"]:
            return 1, "It needs a name."
        if self.step >= 1 and self.app.crew.name_taken(self.m["name"], self.mid):
            return 1, "That name is taken."
        if self.step >= 2 and not self.m["powers"]:
            return 2, "Choose at least one ability, or it never gets a turn."
        if self.step >= 2 and not (self.m["purpose"] or self.text.strip()):
            return 2, "Tell it what it is for: a purpose or instructions."
        return None

    def forward(self):
        if self.step == 0 and not self.tpl:
            self.msg.configure(text="Click a role to start with.")
            return
        bad = self.problem()
        if bad:
            if bad[0] != self.step:
                self.show(bad[0])
            self.msg.configure(text=bad[1])
            return
        if self.step < 3:
            self.show(self.step + 1)
            return
        if self.key_var.get().strip():                       # a key that was typed but not inserted yet
            self.add_key()
            if self.key_var.get().strip():
                return
        m, msg = self.app.crew_save(self.m, self.text, self.keys, self.model)
        if m is None:
            self.msg.configure(text=msg)
            return
        self.hq.sel = m["id"]
        self.hq.draw()
        if self.mid:
            self.win.destroy()
        else:
            self.party(m)

    def party(self, m):
        """The new teammate steps in: a short burst, then its card."""
        for w in self.win.winfo_children():
            w.destroy()
        self.win.update_idletasks()
        w, h = max(self.win.winfo_width(), 800), max(self.win.winfo_height(), 540)
        c = tk.Canvas(self.win, background=BG, highlightthickness=0)
        c.pack(fill="both", expand=True)
        bits = [(random.uniform(-9, 9), random.uniform(-12, 2), random.choice(crew.COLORS), random.randint(3, 6)) for _ in range(60)]

        def frame(i=0):
            if not c.winfo_exists():
                return
            c.delete("bit")
            for vx, vy, col, r in bits:
                x, y = w / 2 + vx * i * 1.6, h / 2 - 60 + vy * i * 1.6 + 0.35 * i * i
                c.create_rectangle(x - r, y - r, x + r, y + r, fill=col, outline="", tags="bit")
            if i == 5:
                draw_card(c, w / 2 - W / 2, h / 2 - 170, dict(m, tagline=tagline(m["powers"])), None, self.hq.keys(m["id"]), True)
                c.create_text(w / 2, h / 2 + 62, text=f"{m['name']} joined your team!", font=(FONT, 20, "bold"), fill=TEXT)
                c.create_text(w / 2, h / 2 + 92, text="It takes part from the next task on.", font=(FONT, 10), fill=DIM)
                c.create_window(w / 2, h / 2 + 140, window=Btn(c, "Back to the team", self.win.destroy, main=True))
            if i < 40:
                c.after(28, frame, i + 1)
            else:
                c.delete("bit")
        frame()
