"""PC-to-PC remote control: the messages both sides understand, and the checks the controlled PC applies to everything it receives.
Pure functions, no windows and no network, so they are easy to test.

Messages (all through one secret live channel per room):
  controller -> host   hello {s, name}            start {s, w, q, fps}      ping {s, t}        bye {s}
                       mv {s, x, y}  (0..1)       mb {s, b, d}              wh {s, dx, dy}     kb {s, vk, sc, ex, d}     rel {s}
                       cmd {s, id, text}          (any phone command, e.g. lock:hold:60)
  host -> controller   welcome {s, name, w, h, ...}   deny {s, why}   fr {s, n, w, h, sw, sh, jpg}   pong {s, t}
                       res {s, id, ok, text}      bye {s, why}      lock {s, ...}"""
import hashlib

PRESETS = {                      # name: (max width, JPEG quality, frames per second)
    "smooth": (1024, 45, 12),
    "balanced": (1440, 55, 8),
    "sharp": (1920, 70, 5),
}
DEFAULT_PRESET = "balanced"
FRAME_LIMIT = 190_000            # bytes of base64 per picture: Supabase's free plan allows 250 KB per message
MIN_QUALITY, MIN_WIDTH = 25, 640
SESSION_TIMEOUT_S = 9            # the host stops streaming (and lets go of held keys) when the controller has been silent this long
PING_EVERY_S = 2.0
MOUSE_BUTTONS = ("l", "m", "r", "x1", "x2")


def topic(room):
    """The channel name. Derived from the secret room code, so only the paired PCs and phones can find it."""
    return "rc-" + hashlib.sha256(("pcr-rc|" + str(room)).encode()).hexdigest()[:40]


def _num(v, lo, hi, default=None):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f:                                   # NaN
        return default
    return max(lo, min(hi, f))


def clean_input(event, p):
    """Validate one input message. Returns a cleaned dict, or None if it makes no sense (it is then ignored)."""
    if not isinstance(p, dict):
        return None
    if event == "mv":
        x, y = _num(p.get("x"), 0, 1), _num(p.get("y"), 0, 1)
        return None if x is None or y is None else {"x": x, "y": y}
    if event == "mb":
        b, d = p.get("b"), p.get("d")
        return {"b": b, "d": 1 if d else 0} if b in MOUSE_BUTTONS else None
    if event == "wh":
        dx, dy = _num(p.get("dx", 0), -2400, 2400, 0), _num(p.get("dy", 0), -2400, 2400, 0)
        return {"dx": int(dx), "dy": int(dy)} if (dx or dy) else None
    if event == "kb":
        vk, sc = _num(p.get("vk"), -1e9, 1e9), _num(p.get("sc", 0), 0, 255, 0)
        if vk is None or not 1 <= vk <= 254:                      # not a real virtual-key code: ignore, never "fix"
            return None
        return {"vk": int(vk), "sc": int(sc), "ex": 1 if p.get("ex") else 0, "d": 1 if p.get("d") else 0}
    return None


def clean_start(p):
    """(max width, quality, fps) a controller asks for, limited to what the host allows."""
    w = int(_num(p.get("w"), MIN_WIDTH, 1920, PRESETS[DEFAULT_PRESET][0]))
    q = int(_num(p.get("q"), MIN_QUALITY, 80, PRESETS[DEFAULT_PRESET][1]))
    fps = int(_num(p.get("fps"), 1, 15, PRESETS[DEFAULT_PRESET][2]))
    return w, q, fps


class FrameTuner:
    """Keeps every picture under FRAME_LIMIT: if one came out too big, the next ones use lower quality and then fewer pixels;
    when pictures are small again it creeps back up to what was asked for."""

    def __init__(self, width, quality):
        self.want_w, self.want_q = width, quality
        self.w, self.q = width, quality

    def after(self, b64_len):
        if b64_len > FRAME_LIMIT:
            if self.q > MIN_QUALITY + 10:
                self.q = max(MIN_QUALITY, self.q - 10)
            else:
                self.w = max(MIN_WIDTH, int(self.w * 0.8))
            return True                                      # too big: encode this one again with the new settings
        if b64_len < FRAME_LIMIT * 0.55:
            if self.w < self.want_w:
                self.w = min(self.want_w, int(self.w * 1.1) + 1)
            elif self.q < self.want_q:
                self.q = min(self.want_q, self.q + 3)
        return False


def human_duration(seconds):
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    h, m = divmod(round(seconds / 60), 60)
    return f"{h} h" + (f" {m} min" if m else "")
