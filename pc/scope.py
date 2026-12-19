"""The "scope": an aiming tool for the AI (and for the phone). Pure logic, no tkinter, no Windows calls, so all of it is tested offline.

It is ONE red point that lives on the screen plus an optional grid, and every position is a fraction of the screen exactly like the
mouse's percent coordinates (pixel = round(fraction * (size - 1)); 50% is the middle). Moving it costs nothing (no real mouse movement,
no screenshot), so the AI can walk it to a target in a few cheap commands, look once, and then click.

Vocabulary
  point    the red dot, (px, py) as fractions 0..1 of the whole screen
  region   the rectangle the grid divides. Starts as the whole screen; `focus` makes it one cell, so a new grid can be made inside that cell
  grid     C columns x R rows over the region. Cells are named like a spreadsheet: column letters, row numbers: A1 top-left, C2 ...
  path     the chain of focused cells, e.g. B2>C1 (what the screen shows in the corner, so a cell is unique on its own)

Commands (everything after "scope:"; see HELP, which is also what the AI is told)
"""
import re
import threading

HELP = (
    "scope:on | off            open / close the aiming overlay (a transparent layer with a red point showing its own coordinates)\n"
    "scope:to:<target>         put the point there. <target> = X%,Y% (screen percent, like mouse:) or a cell id like B2, "
    "optionally with an anchor: B2@tl B2@tr B2@bl B2@br B2@t B2@b B2@l B2@r (default: centre)\n"
    "scope:move:<dir>[:<amount>]   dir = left|right|up|down. amount: a number of steps (a step is one grid cell, or 10% of a focused "
    "region, or 5% of the screen), or 12% / 80px, or `half` = half of your previous step on that axis (first time: half the way to the region's edge), so overshooting then `half` the other way bisects onto the target\n"
    "scope:nudge:<dx>,<dy>     move by signed screen percents, e.g. nudge:-3,2 (diagonals in one command)\n"
    "scope:grid:<C>x<R>        divide the current region into C columns x R rows (e.g. grid:6x4); grid:off removes it. Cells are shown with their ids\n"
    "scope:cell:<id>           centre and edges of a cell (only on request, so nothing is wasted)\n"
    "scope:focus:<id>[:<C>x<R>]    make that cell the region (point jumps to its centre); add CxR to put a finer grid inside it in the same command\n"
    "scope:back | reset        step out one focus level | back to the whole screen with no grid\n"
    "scope:info                where the point, region and grid are\n"
    "scope:zoom[:<width%>]     a close-up picture around the point (default 20% of the screen width) for fine checking\n"
    "scope:go | click[:right|double|middle]   move the real mouse to the point | move there and click"
)

MAX_CELLS_AXIS = 60
DIRS = {"left": (-1, 0), "l": (-1, 0), "right": (1, 0), "r": (1, 0), "up": (0, -1), "u": (0, -1), "down": (0, 1), "d": (0, 1)}
ANCHORS = {"c": (0.5, 0.5), "center": (0.5, 0.5), "centre": (0.5, 0.5), "tl": (0, 0), "tr": (1, 0), "bl": (0, 1), "br": (1, 1),
           "t": (0.5, 0), "top": (0.5, 0), "b": (0.5, 1), "bottom": (0.5, 1), "l": (0, 0.5), "left": (0, 0.5), "r": (1, 0.5), "right": (1, 0.5)}
AUTO_STEP_SCREEN = 0.05
AUTO_STEP_REGION = 0.10


class ScopeError(ValueError):
    pass


def col_name(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_cell(text):
    m = re.fullmatch(r"([A-Za-z]{1,2})(\d{1,3})", (text or "").strip())
    if not m:
        raise ScopeError(f"'{text}' is not a cell id. Cells look like A1, C3, AB12 (column letters, then row number).")
    c = 0
    for ch in m.group(1).upper():
        c = c * 26 + (ord(ch) - 64)
    return c - 1, int(m.group(2)) - 1


def _num(tok):
    try:
        return float(tok)
    except ValueError:
        raise ScopeError(f"'{tok}' is not a number")


class Scope:
    def __init__(self, screen=lambda: (1920, 1080), changed=lambda: None):
        self.lock = threading.RLock()
        self.screen = screen             # () -> (w, h) in pixels
        self.changed = changed           # called after every change that needs a redraw (from any thread)
        self.on = False
        self.reset_state()

    # ------------------------------------------------------------------ state
    def reset_state(self):
        self.px, self.py = 0.5, 0.5
        self.region = (0.0, 0.0, 1.0, 1.0)
        self.grid = None                 # (cols, rows) over self.region
        self.last = [None, None]         # size of the last step on each axis (what `half` halves)
        self.stack = []                  # [(region, grid, label)] of the levels we are inside
        self.path = []                   # labels of the focused cells

    def snapshot(self):
        with self.lock:
            return {"on": self.on, "px": self.px, "py": self.py, "region": self.region, "grid": self.grid, "path": ">".join(self.path),
                    "full": self.region == (0.0, 0.0, 1.0, 1.0)}

    # ------------------------------------------------------------------ geometry helpers
    def _px(self, fx, fy):
        w, h = self.screen()
        return round(fx * (w - 1)), round(fy * (h - 1))

    def point_px(self):
        with self.lock:
            return self._px(self.px, self.py)

    def _fmt_pt(self, fx, fy):
        x, y = self._px(fx, fy)
        return f"{fx * 100:.1f}%,{fy * 100:.1f}% ({x},{y}px)"

    def _cell_rect(self, cid):
        if not self.grid:
            raise ScopeError("There is no grid yet. Make one first, for example scope:grid:4x3")
        c, r = parse_cell(cid)
        cols, rows = self.grid
        if c >= cols or r >= rows:
            raise ScopeError(f"Cell {col_name(c)}{r + 1} is outside the grid: it has columns A-{col_name(cols - 1)} and rows 1-{rows}.")
        x0, y0, x1, y1 = self.region
        cw, ch = (x1 - x0) / cols, (y1 - y0) / rows
        return (x0 + c * cw, y0 + r * ch, x0 + (c + 1) * cw, y0 + (r + 1) * ch)

    def _cell_text(self, label, rect):
        x0, y0, x1, y1 = rect
        w, h = self.screen()
        return (f"{label}: centre {self._fmt_pt((x0 + x1) / 2, (y0 + y1) / 2)}; left {x0 * 100:.1f}% right {x1 * 100:.1f}% "
                f"top {y0 * 100:.1f}% bottom {y1 * 100:.1f}%; size {(x1 - x0) * 100:.1f}%x{(y1 - y0) * 100:.1f}% = {round((x1 - x0) * (w - 1))}x{round((y1 - y0) * (h - 1))}px")

    def _where(self):
        s = f"Point {self._fmt_pt(self.px, self.py)}."
        if self.region != (0.0, 0.0, 1.0, 1.0):
            x0, y0, x1, y1 = self.region
            s += f" Region {'>'.join(self.path)}: x {x0 * 100:.1f}-{x1 * 100:.1f}%, y {y0 * 100:.1f}-{y1 * 100:.1f}%."
        if self.grid:
            cols, rows = self.grid
            x0, y0, x1, y1 = self.region
            s += f" Grid {cols}x{rows} (cells A1-{col_name(cols - 1)}{rows}, each {(x1 - x0) / cols * 100:.1f}%x{(y1 - y0) / rows * 100:.1f}%)."
        return s

    def _target(self, text):
        """X%,Y% | X,Y px | cell[@anchor]  ->  (fx, fy)"""
        t = (text or "").strip()
        if not t:
            raise ScopeError("Say where: scope:to:50%,40% or scope:to:B2")
        if "," in t:
            parts = [p.strip() for p in t.split(",")]
            if len(parts) != 2:
                raise ScopeError("Coordinates look like 50%,40% (or 960,540 in pixels)")
            w, h = self.screen()
            out = []
            for tok, size in zip(parts, (w, h)):
                if tok.endswith("%"):
                    v = _num(tok[:-1]) / 100
                else:
                    v = _num(tok[:-2] if tok.endswith("px") else tok) / max(1, size - 1)
                out.append(min(1.0, max(0.0, v)))
            return out[0], out[1]
        cid, _, anc = t.partition("@")
        a = ANCHORS.get(anc.strip().lower() or "c")
        if a is None:
            raise ScopeError(f"Unknown anchor '{anc}'. Use c, tl, tr, bl, br, t, b, l or r.")
        x0, y0, x1, y1 = self._cell_rect(cid)
        return x0 + (x1 - x0) * a[0], y0 + (y1 - y0) * a[1]

    def _step(self, axis):
        """One 'step' along an axis (0 = x, 1 = y) in screen fractions."""
        x0, y0, x1, y1 = self.region
        span = (x1 - x0, y1 - y0)[axis]
        if self.grid:
            return span / self.grid[axis]
        return span * AUTO_STEP_REGION if self.region != (0.0, 0.0, 1.0, 1.0) else AUTO_STEP_SCREEN

    def _clamp(self, v):
        return min(1.0, max(0.0, v))

    # ------------------------------------------------------------------ the command
    def run(self, arg):
        """arg is everything after 'scope:'. Returns (ok, text). zoom / go / click are NOT handled here (they need the screen): see pc_app."""
        with self.lock:
            try:
                text, redraw = self._run(arg)
            except ScopeError as e:
                return False, str(e)
        if redraw:
            self.changed()
        return True, text

    def _run(self, arg):
        op, _, rest = (arg or "").strip().partition(":")
        op = op.strip().lower()
        rest = rest.strip()
        if op == "":
            raise ScopeError("usage:\n" + HELP)
        if op in ("on", "off"):
            self.on = op == "on"
            if self.on:
                return "Scope on. " + self._where(), True
            return "Scope off.", True
        if op == "info":
            return ("Scope is " + ("on. " if self.on else "off. ") + self._where()), False
        if op in ("to", "at"):
            self.px, self.py = self._target(rest)
            self.last = [None, None]
            return self._where(), True
        if op == "nudge":
            parts = [p.strip().rstrip("%") for p in rest.split(",")]
            if len(parts) != 2:
                raise ScopeError("usage: scope:nudge:<dx>,<dy> in screen percents, e.g. nudge:-3,2")
            ddx, ddy = _num(parts[0]) / 100, _num(parts[1]) / 100
            self.px, self.py = self._clamp(self.px + ddx), self._clamp(self.py + ddy)
            self.last = [abs(ddx) or self.last[0], abs(ddy) or self.last[1]]
            return self._where(), True
        if op == "move":
            d, _, amount = rest.partition(":")
            dx, dy = DIRS.get(d.strip().lower(), (None, None))
            if dx is None:
                raise ScopeError("usage: scope:move:left|right|up|down[:<steps>|<n>%|<n>px|half]")
            axis = 0 if dx else 1
            sign = dx or dy
            amount = amount.strip().lower() or "1"
            w, h = self.screen()
            size_px = (w, h)[axis] - 1
            cur = (self.px, self.py)[axis]
            if amount == "half":
                x0, y0, x1, y1 = self.region
                edge = ((x0, x1), (y0, y1))[axis][1 if sign > 0 else 0]
                base = self.last[axis] if self.last[axis] is not None else abs(edge - cur)
                delta = sign * base / 2
                if abs(delta) < 1.0 / max(1, size_px):               # smaller than one pixel: nothing left to halve
                    raise ScopeError("That is already finer than one pixel (or the point is at that edge).")
            elif amount.endswith("%"):
                delta = sign * _num(amount[:-1]) / 100
            elif amount.endswith("px"):
                delta = sign * _num(amount[:-2]) / max(1, size_px)
            else:
                delta = sign * _num(amount) * self._step(axis)
            new = self._clamp(cur + delta)
            self.last[axis] = abs(new - cur) or self.last[axis]
            if axis == 0:
                self.px = new
            else:
                self.py = new
            return self._where(), True
        if op == "grid":
            if rest.lower() in ("off", "none", "0"):
                self.grid = None
                return "Grid removed. " + self._where(), True
            m = re.fullmatch(r"(\d{1,2})\s*[xX*]\s*(\d{1,2})|(\d{1,2})", rest)
            if not m:
                raise ScopeError("usage: scope:grid:<columns>x<rows>, e.g. grid:6x4 (or grid:5 for 5x5, grid:off)")
            cols, rows = (int(m.group(1)), int(m.group(2))) if m.group(1) else (int(m.group(3)),) * 2
            if not (1 <= cols <= MAX_CELLS_AXIS and 1 <= rows <= MAX_CELLS_AXIS):
                raise ScopeError(f"Use 1 to {MAX_CELLS_AXIS} columns and rows.")
            self.grid = (cols, rows)
            return self._where(), True
        if op == "cell":
            rect = self._cell_rect(rest)
            return self._cell_text((">".join(self.path + [rest.upper()])), rect), False
        if op == "focus":
            cid, _, g = rest.partition(":")
            rect = self._cell_rect(cid)
            new_grid = None
            if g.strip():
                m = re.fullmatch(r"(\d{1,2})\s*[xX*]\s*(\d{1,2})|(\d{1,2})", g.strip())
                if not m:
                    raise ScopeError("The part after the cell must be a grid like 3x3")
                cols, rows = (int(m.group(1)), int(m.group(2))) if m.group(1) else (int(m.group(3)),) * 2
                if not (1 <= cols <= MAX_CELLS_AXIS and 1 <= rows <= MAX_CELLS_AXIS):
                    raise ScopeError(f"Use 1 to {MAX_CELLS_AXIS} columns and rows.")
                new_grid = (cols, rows)
            self.stack.append((self.region, self.grid, self.path[:]))
            self.path = self.path + [cid.strip().upper()]
            self.region, self.grid = rect, new_grid
            self.px, self.py = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
            self.last = [None, None]
            return self._cell_text(">".join(self.path), rect) + " " + self._where(), True
        if op == "back":
            if not self.stack:
                raise ScopeError("Already at the whole screen.")
            self.region, self.grid, self.path = self.stack.pop()
            self.last = [None, None]
            x0, y0, x1, y1 = self.region
            self.px, self.py = self._clamp(self.px), self._clamp(self.py)
            return self._where(), True
        if op == "reset":
            self.reset_state()
            return "Scope reset to the whole screen. " + self._where(), True
        raise ScopeError(f"Unknown scope command '{op}'.\n" + HELP)
