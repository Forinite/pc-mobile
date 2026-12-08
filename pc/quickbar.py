"""The Quick bar on the PC: the saved shortcuts (kept on the server so the phone shows the same ones) and the floating bar.

Kept out of pc_app.py so that file stays about "the PC does things for the phone". The bar is one small borderless window:
a round button; hover it and the groups (one icon per website / Folders / Terminal) drop down; click a group and its shortcuts
open sideways. Grouping and names come from quick.py, which the phone mirrors exactly (QuickNames.kt)."""
import threading
import time
import tkinter as tk
import uuid
import tkinter.font
from tkinter import simpledialog

import quick

SYNC_S = 8                         # how often the server is asked whether the list changed
KEY = "#FF00FE"                    # see-through colour of the bar window (Windows)
CIRCLE = 52
CELL = 46                          # one group icon
GAP = 6
MAX_ROWS = 6                       # groups visible at once; more scroll with the mouse wheel
MAX_CHIPS = 5
BAR_BG = "#1F2937"
BAR_FG = "#F9FAFB"
ACCENT = "#2563EB"


def new_id():
    return uuid.uuid4().hex[:12]


class QuickStore:
    """The shortcut list. Local copy in the settings file (works offline), the server is the shared truth."""

    def __init__(self, get_server, rpc, cfg, save_cfg, on_change):
        self.get_server, self.rpc, self.cfg, self.save_cfg, self.on_change = get_server, rpc, cfg, save_cfg, on_change
        self.items = list(cfg.get("quick_items") or [])
        self.rev = int(cfg.get("quick_rev") or 0)
        self.lock = threading.Lock()
        self.last_sync = 0.0
        self.busy = False

    def _save_local(self):
        self.cfg["quick_items"], self.cfg["quick_rev"] = self.items, self.rev
        try:
            self.save_cfg(self.cfg)
        except OSError:
            pass

    def view(self):
        return quick.build_view(self.items)

    def sync(self, force=False, done=None):
        """Check the server in the background; calls on_change() (via done) when the list changed."""
        srv = self.get_server()
        if not srv or self.busy:
            return
        if not force and time.time() - self.last_sync < SYNC_S:
            return
        self.busy = True
        self.last_sync = time.time()
        url, key, room = srv

        def job():
            changed = False
            try:
                rev = int(self.rpc(url, key, "quick_rev", {"p_room": room}) or 0)
                if force or rev != self.rev:
                    rows = self.rpc(url, key, "quick_list", {"p_room": room}) or []
                    with self.lock:
                        self.items = [{"id": r["id"], "kind": r["kind"], "target": r["target"], "name": r.get("name") or ""} for r in rows]
                        self.rev = rev
                        self._save_local()
                    changed = True
            except Exception:
                pass                                     # offline or not set up yet: keep what we have
            finally:
                self.busy = False
            if changed and done:
                done()

        threading.Thread(target=job, daemon=True).start()

    def _push(self, fn, body, local, done=None):
        """Apply the change here at once (so the bar reacts instantly), then tell the server."""
        with self.lock:
            local()
            self._save_local()
        srv = self.get_server()
        if srv:
            url, key, room = srv

            def job():
                try:
                    self.rev = int(self.rpc(url, key, fn, dict(body, p_room=room)) or self.rev)
                    self.cfg["quick_rev"] = self.rev
                    self.save_cfg(self.cfg)
                except Exception:
                    self.last_sync = 0.0                  # the next check puts things right
                if done:
                    done()

            threading.Thread(target=job, daemon=True).start()

    def add(self, kind, target, name=""):
        """Returns the new item, or None if it is already there / not valid."""
        if kind == "url":
            target = quick.normalize_url(target)
            if not target:
                return None
        elif kind in ("folder", "terminal"):
            target = (target or "").strip()
            if kind == "folder" and not target:
                return None
        else:
            return None
        if quick.same_target(self.items, kind, target):
            return None
        it = {"id": new_id(), "kind": kind, "target": target, "name": (name or "").strip()}
        self._push("quick_put", {"p_id": it["id"], "p_kind": kind, "p_target": target, "p_name": it["name"] or None},
                   lambda: self.items.append(it))
        return it

    def rename(self, item_id, name):
        it = quick.find_item(self.items, item_id)
        if not it:
            return
        name = (name or "").strip()

        def local():
            it["name"] = name
        self._push("quick_put", {"p_id": it["id"], "p_kind": it["kind"], "p_target": it["target"], "p_name": name or None}, local)

    def refresh_now(self):
        """Fetch the list right now (used when the phone asks for a shortcut this PC has not heard of yet)."""
        srv = self.get_server()
        if not srv:
            return
        url, key, room = srv
        try:
            rows = self.rpc(url, key, "quick_list", {"p_room": room}) or []
            rev = int(self.rpc(url, key, "quick_rev", {"p_room": room}) or 0)
        except Exception:
            return
        with self.lock:
            self.items = [{"id": r["id"], "kind": r["kind"], "target": r["target"], "name": r.get("name") or ""} for r in rows]
            self.rev = rev
            self._save_local()

    def remove(self, item_id):
        def local():
            self.items[:] = [i for i in self.items if i["id"] != item_id]
        self._push("quick_delete", {"p_id": item_id}, local)


class QuickBar:
    """The floating bar. All drawing happens on one canvas; the window is resized to fit what is showing."""

    def __init__(self, app, store, font):
        self.app, self.store, self.font = app, store, font
        self.win = None
        self.canvas = None
        self.mode = "circle"                 # circle | groups | chips
        self.group_key = None
        self.scroll = 0                      # first visible group
        self.chip_scroll = 0
        self.leave_job = None
        self.drag = None
        self.hits = []                       # (x0, y0, x1, y1, action, data)
        self.menu_open = False
        pos = app.cfg.get("qbar_pos") or [60, 220]
        self.x, self.y = int(pos[0]), int(pos[1])          # top-left of the circle on the screen

    # ---- show / hide ----
    @property
    def visible(self):
        return self.win is not None

    def show(self):
        if self.win is not None:
            return
        w = tk.Toplevel(self.app)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=KEY)
        try:
            w.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        c = tk.Canvas(w, bg=KEY, highlightthickness=0, bd=0)
        c.pack(fill="both", expand=True)
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._motion)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<ButtonPress-3>", self._right)
        c.bind("<Enter>", self._enter)
        c.bind("<Leave>", self._leave)
        c.bind("<MouseWheel>", self._wheel)
        c.bind("<Button-4>", lambda e: self._wheel(e, 120))
        c.bind("<Button-5>", lambda e: self._wheel(e, -120))
        self.win, self.canvas = w, c
        self.mode, self.group_key = "circle", None
        self.redraw()

    def hide(self):
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
        self.win = self.canvas = None

    # ---- layout / drawing ----
    def _screen(self):
        return self.win.winfo_screenwidth(), self.win.winfo_screenheight()

    def redraw(self):
        if self.win is None:
            return
        c = self.canvas
        c.delete("all")
        self.hits = []
        view = self.store.view()
        sw, sh = self._screen()
        self.x = max(0, min(self.x, sw - CIRCLE))
        self.y = max(0, min(self.y, sh - CIRCLE))
        groups_h = 0
        n_rows = 0
        if self.mode != "circle":
            n_rows = min(MAX_ROWS, len(view)) + 1                      # + the "+" button
            groups_h = n_rows * (CELL + GAP) + GAP
        down = self.y + CIRCLE + groups_h <= sh or self.y < sh // 2     # open downwards unless there is no room
        W = CIRCLE
        chips = []
        sel = None
        if self.mode == "chips":
            sel = next((g for g in view if g["key"] == self.group_key), None)
            if sel is None:
                self.mode = "groups"
            else:
                chips = sel["items"][self.chip_scroll:self.chip_scroll + MAX_CHIPS]
        # Width of the chips panel
        chip_w = []
        if chips:
            f = tk.font.Font(family=self.app_font(), size=10)
            chip_w = [min(220, f.measure(i["name"]) + 28) for i in chips]
        panel_w = (sum(chip_w) + GAP * (len(chips) + 1) + (30 if sel and len(sel["items"]) > MAX_CHIPS else 0)) if chips else 0
        right = self.x + CIRCLE + panel_w <= sw
        W = CIRCLE + (panel_w if panel_w else 0)
        H = CIRCLE + groups_h
        wx = self.x if right else self.x - panel_w
        wy = self.y if down else self.y - groups_h
        self.win.geometry(f"{W}x{H}+{wx}+{wy}")
        ox = 0 if right else panel_w                                    # the circle's x inside the window
        oy = 0 if down else groups_h
        # the round button
        self._round(ox, oy, CIRCLE, CIRCLE, 26, BAR_BG, "circle")
        c.create_oval(ox + 6, oy + 6, ox + CIRCLE - 6, oy + CIRCLE - 6, fill=ACCENT, outline="")
        c.create_text(ox + CIRCLE / 2, oy + CIRCLE / 2, text="⚡", fill="white", font=(self.app_font(), 17))
        self.hits.append((ox, oy, ox + CIRCLE, oy + CIRCLE, "circle", None))
        if self.mode == "circle":
            return
        # the column of groups
        col_x = ox + (CIRCLE - CELL) // 2
        top = oy + CIRCLE + GAP if down else oy - groups_h + GAP
        visible = view[self.scroll:self.scroll + MAX_ROWS]
        for i, g in enumerate(visible):
            gy = top + i * (CELL + GAP)
            self._group_icon(col_x, gy, g, selected=(g["key"] == self.group_key))
            self.hits.append((col_x, gy, col_x + CELL, gy + CELL, "group", g["key"]))
            if self.mode == "chips" and g["key"] == self.group_key:
                self._chips(ox, col_x, gy, chips, chip_w, right, sel)
        by = top + len(visible) * (CELL + GAP)
        self._round(col_x, by, CELL, CELL, 14, BAR_BG, None)
        c.create_text(col_x + CELL / 2, by + CELL / 2, text="+", fill=BAR_FG, font=(self.app_font(), 18, "bold"))
        self.hits.append((col_x, by, col_x + CELL, by + CELL, "plus", None))
        if not view:
            pass

    def app_font(self):
        return self.font

    def _round(self, x, y, w, h, r, fill, tag):
        c = self.canvas
        pts = [x + r, y, x + w - r, y, x + w, y, x + w, y + r, x + w, y + h - r, x + w, y + h, x + w - r, y + h,
               x + r, y + h, x, y + h, x, y + h - r, x, y + r, x, y]
        c.create_polygon(pts, smooth=True, fill=fill, outline="")

    def _group_icon(self, x, y, g, selected):
        c = self.canvas
        self._round(x, y, CELL, CELL, 14, g["color"], None)
        if selected:
            c.create_rectangle(x - 2, y - 2, x + CELL + 2, y + CELL + 2, outline="white", width=2)
        if g["icon"] == "folder":
            text, size = "\U0001F4C1", 15
        elif g["icon"] == "terminal":
            text, size = ">_", 14
        else:
            text, size = g["letter"], 17
        c.create_text(x + CELL / 2, y + CELL / 2, text=text, fill="white", font=(self.app_font(), size, "bold"))

    def _chips(self, ox, col_x, gy, chips, widths, right, sel):
        c = self.canvas
        x = col_x + CELL + GAP if right else col_x - GAP
        for it, w in zip(chips, widths):
            x0 = x if right else x - w
            self._round(x0, gy, w, CELL, 14, BAR_BG, None)
            c.create_text(x0 + w / 2, gy + CELL / 2, text=it["name"], fill=BAR_FG, font=(self.app_font(), 10), width=w - 14)
            self.hits.append((x0, gy, x0 + w, gy + CELL, "chip", it["id"]))
            x = x0 + w + GAP if right else x0 - GAP
        if len(sel["items"]) > MAX_CHIPS:
            more = self.chip_scroll + MAX_CHIPS < len(sel["items"])
            x0 = x if right else x - 24
            self._round(x0, gy, 24, CELL, 12, BAR_BG, None)
            c.create_text(x0 + 12, gy + CELL / 2, text="›" if more else "‹", fill=BAR_FG, font=(self.app_font(), 16, "bold"))
            self.hits.append((x0, gy, x0 + 24, gy + CELL, "chipmore", None))

    # ---- mouse ----
    def _hit(self, e):
        for x0, y0, x1, y1, act, data in reversed(self.hits):
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                return act, data
        return None, None

    def _enter(self, _e=None):
        if self.leave_job:
            self.win.after_cancel(self.leave_job)
            self.leave_job = None
        if self.mode == "circle" and not self.drag:
            self.mode = "groups"
            self.scroll = 0
            self.redraw()

    def _leave(self, _e=None):
        if self.win is None or self.menu_open:
            return
        if self.leave_job:
            self.win.after_cancel(self.leave_job)
        self.leave_job = self.win.after(350, self._collapse)

    def _collapse(self):
        self.leave_job = None
        if self.win is None or self.menu_open or self.drag:
            return
        self.mode, self.group_key, self.chip_scroll = "circle", None, 0
        self.redraw()

    def _press(self, e):
        act, data = self._hit(e)
        self.drag = None
        if act == "circle":
            self.drag = (e.x_root, e.y_root, self.x, self.y, False)

    def _motion(self, e):
        if not self.drag:
            return
        sx, sy, ox, oy, moved = self.drag
        if abs(e.x_root - sx) + abs(e.y_root - sy) > 5 or moved:
            self.drag = (sx, sy, ox, oy, True)
            self.x, self.y = ox + e.x_root - sx, oy + e.y_root - sy
            self.mode = "circle"
            self.redraw()

    def _release(self, e):
        drag, self.drag = self.drag, None
        if drag and drag[4]:
            self.app.cfg["qbar_pos"] = [self.x, self.y]
            try:
                self.app.save_cfg_now()
            except Exception:
                pass
            return
        act, data = self._hit(e)
        if act == "circle":
            if self.mode == "circle":
                self.mode = "groups"
            else:
                self.mode, self.group_key = "circle", None
            self.redraw()
        elif act == "group":
            if self.mode == "chips" and self.group_key == data:
                self.mode, self.group_key = "groups", None
            else:
                self.mode, self.group_key, self.chip_scroll = "chips", data, 0
            self.redraw()
        elif act == "chip":
            self.run(data)
        elif act == "chipmore":
            view = self.store.view()
            g = next((g for g in view if g["key"] == self.group_key), None)
            if g:
                self.chip_scroll = 0 if self.chip_scroll + MAX_CHIPS >= len(g["items"]) else self.chip_scroll + MAX_CHIPS
                self.redraw()
        elif act == "plus":
            self._plus_menu(e)

    def _wheel(self, e, delta=None):
        d = delta if delta is not None else e.delta
        view = self.store.view()
        if self.mode in ("groups", "chips") and len(view) > MAX_ROWS:
            self.scroll = max(0, min(len(view) - MAX_ROWS, self.scroll + (-1 if d > 0 else 1)))
            self.redraw()

    def _right(self, e):
        act, data = self._hit(e)
        if act == "chip":
            self._chip_menu(e, data)
        else:
            self._plus_menu(e, extra=True)

    # ---- actions ----
    def run(self, item_id):
        it = quick.find_item(self.store.items, item_id)
        if it:
            ok, text = quick.open_item(it)
            if not ok:
                self.app.log(f"Quick bar: {text}\n", "err")

    def _popup(self, menu, e):
        self.menu_open = True
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()
            self.menu_open = False
            self._leave()

    def _chip_menu(self, e, item_id):
        it = quick.find_item(self.store.items, item_id)
        if not it:
            return
        m = tk.Menu(self.win, tearoff=0)
        m.add_command(label="Open", command=lambda: self.run(item_id))
        m.add_command(label="Rename…", command=lambda: self.rename(item_id))
        row = next((r for g in self.store.view() for r in g["items"] if r["id"] == item_id), None)
        if row and row["custom"]:
            m.add_command(label="Use the automatic name again", command=lambda: self._changed(self.store.rename(item_id, "")))
        m.add_separator()
        m.add_command(label="Remove", command=lambda: self._changed(self.store.remove(item_id)))
        self._popup(m, e)

    def _plus_menu(self, e, extra=False):
        m = tk.Menu(self.win, tearoff=0)
        m.add_command(label="Add the link I copied", command=self.add_clipboard_link)
        m.add_command(label="Add a folder…", command=self.add_folder)
        m.add_command(label="Add a terminal…", command=self.add_terminal)
        m.add_separator()
        m.add_command(label="Hide the Quick bar", command=lambda: self.app.set_quickbar(False))
        self._popup(m, e)

    def _changed(self, _=None):
        self.redraw()
        self.app.refresh_quick_tab()

    def rename(self, item_id):
        it = quick.find_item(self.store.items, item_id)
        if not it:
            return
        self.menu_open = True
        try:
            new = simpledialog.askstring("Rename shortcut", "Name:", initialvalue=it.get("name") or "", parent=self.app)
        finally:
            self.menu_open = False
        if new is not None:
            self.store.rename(item_id, new)
            self._changed()

    def add_clipboard_link(self):
        self.app.quick_add_clipboard()

    def add_folder(self):
        self.app.quick_add_folder()

    def add_terminal(self):
        self.app.quick_add_terminal()
