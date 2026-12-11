"""The classic way of controlling another PC, for when the live channel is unwanted or unavailable: exactly what the phone does.
Commands go through the database as ordinary messages (the other PC picks them up about every 2 seconds), and the picture is the
"live view" frames it uploads. Slower and coarser than the live channel (a click arrives within ~2 s, there is no dragging
a window smoothly), but it needs nothing except the normal pairing. Has the same methods as rcclient.RcClient, so the window
does not care which one it talks to."""
import base64
import queue
import threading
import time

PRESET_TO_STREAM = {"smooth": "low", "balanced": "med", "sharp": "high"}
CLICK_PAIR_S = 0.33          # a second click this soon at the same place is a double click
MOVE_MIN = 0.01              # pointer travel (fraction of the screen) that turns a click into a drag
MODS = {0x10: "shift", 0xA0: "shift", 0xA1: "shift", 0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl", 0x12: "alt", 0xA4: "alt", 0xA5: "alt",
        0x5B: "win", 0x5C: "win"}


def pct(f):
    return f"{max(0.0, min(1.0, f)) * 100:.2f}%"


class RcClassic:
    mode = "classic"

    def __init__(self, target, my_name, on_frame, on_event, rpc, vk_names, poll_s=0.35):
        """target = (url, key, room). rpc(url, key, fn, body, timeout) as in the PC app. vk_names: {virtual-key code: key name the PC app knows}."""
        self.target, self.my_name, self.on_frame, self.on_event = target, my_name, on_frame, on_event
        self.rpc, self.vk_names, self.poll_s = rpc, vk_names, poll_s
        self.alive = False
        self.welcome = None
        self.settings = (1440, 55, 8)
        self.preset = "balanced"
        self.rtt_ms = None
        self.frames = 0
        self.ended = False
        self.q = queue.Queue()
        self.pos = (0.5, 0.5)
        self.press = None                        # (button, start position, path) while a button is down
        self.mods = set()
        self.keybuf = []
        self.key_timer = None
        self.click_timer = None
        self.last_click = None                   # (time, position) of the left click waiting to see if it becomes a double click
        self.scroll = 0
        self.scroll_timer = None
        self.lock = threading.Lock()
        self.sent = []                           # every command put on the wire (tests, and the log)

    # ---------------------------------------------------------------- life cycle
    def connect(self):
        self.alive = True
        self.on_event("state", "joined")
        threading.Thread(target=self._writer, daemon=True, name="rcc-write").start()
        threading.Thread(target=self._reader, daemon=True, name="rcc-read").start()

    def reconnect(self):
        pass

    def close(self):
        if not self.alive:
            return
        self._flush_all()
        self.q.put("stream:off")
        time.sleep(0.4)
        self.alive = False
        self.q.put(None)

    def set_quality(self, width, quality, fps):
        self.settings = (width, quality, fps)
        for name, s in (("smooth", (1024, 45, 12)), ("balanced", (1440, 55, 8)), ("sharp", (1920, 70, 5))):
            if s == (width, quality, fps):
                self.preset = name
        self.q.put("stream:on:" + PRESET_TO_STREAM[self.preset])

    # ---------------------------------------------------------------- sending (one worker keeps the order)
    def _post(self, text):
        self.q.put(text)

    def _writer(self):
        url, key, room = self.target
        while True:
            text = self.q.get()
            if text is None:
                return
            self.sent.append(text)
            try:
                self.rpc(url, key, "send_message", {"p_room": room, "p_body": text}, 15)
            except Exception as e:
                self.on_event("result", {"id": 0, "ok": False, "text": f"could not send '{text[:30]}': {str(e)[:80]}"})

    def command(self, text):
        self._flush_all()
        self._post(text)
        self.on_event("result", {"id": 0, "ok": True, "text": "sent (the other PC picks it up within about 2 s)"})
        return 0

    def mouse_move(self, fx, fy):
        self.pos = (fx, fy)
        with self.lock:
            p = self.press
            if p and (abs(fx - p[2][-1][0]) + abs(fy - p[2][-1][1])) > 0.004:
                p[2].append((fx, fy))

    def mouse_button(self, b, down):
        if b not in ("l", "r"):
            return
        with self.lock:
            if down:
                self.press = (b, self.pos, [self.pos])
                return
            p, self.press = self.press, None
        if not p or p[0] != b:
            return
        path = p[2] + [self.pos]
        far = max(abs(x - p[1][0]) + abs(y - p[1][1]) for x, y in path)
        if b == "l" and far > MOVE_MIN:
            if len(path) > 40:
                step = (len(path) - 1) / 39
                path = [path[round(i * step)] for i in range(40)]
            self._post("drag:" + ">".join(f"{pct(x)},{pct(y)}" for x, y in path))
        elif b == "r":
            self._post(f"mouse:{pct(self.pos[0])},{pct(self.pos[1])}")
            self._post("click:right")
        else:
            self._left_click(self.pos)

    def _left_click(self, pos):
        now = time.time()
        if self.click_timer is not None and self.last_click and now - self.last_click[0] < CLICK_PAIR_S \
                and abs(pos[0] - self.last_click[1][0]) + abs(pos[1] - self.last_click[1][1]) < 0.02:
            self.click_timer.cancel()
            self.click_timer = self.last_click = None
            self._post(f"mouse:{pct(pos[0])},{pct(pos[1])}")
            self._post("click:double")
            return
        self.last_click = (now, pos)

        def fire():
            self.click_timer = self.last_click = None
            self._post(f"mouse:{pct(pos[0])},{pct(pos[1])}")
            self._post("click")
        self.click_timer = threading.Timer(CLICK_PAIR_S, fire)
        self.click_timer.daemon = True
        self.click_timer.start()

    def wheel(self, dx, dy):
        self.scroll += dy
        if self.scroll_timer is None:
            self.scroll_timer = threading.Timer(0.4, self._flush_scroll)
            self.scroll_timer.daemon = True
            self.scroll_timer.start()

    def _flush_scroll(self):
        total, self.scroll, self.scroll_timer = self.scroll, 0, None
        n = min(40, max(1, round(abs(total) / 120 * 3)))
        if total:
            self._post(f"keys:{'up' if total > 0 else 'down'}*{n}")

    def key(self, vk, scan, extended, down):
        """Keys are sent as shortcuts: modifiers held + the key, collected for a moment so a typed word is one message."""
        vk = int(vk)
        if vk in MODS:
            (self.mods.add if down else self.mods.discard)(MODS[vk])
            return
        if not down:
            return
        name = self.vk_names.get(vk)
        if not name:
            return
        chord = "+".join([m for m in ("ctrl", "alt", "shift", "win") if m in self.mods] + [name])
        with self.lock:
            self.keybuf.append(chord)
            full = len(self.keybuf) >= 10
        if full:
            self._flush_keys()
        elif self.key_timer is None:
            self.key_timer = threading.Timer(0.35, self._flush_keys)
            self.key_timer.daemon = True
            self.key_timer.start()

    def _flush_keys(self):
        with self.lock:
            chords, self.keybuf, self.key_timer = self.keybuf, [], None
        if chords:
            self._post("keys:" + " ".join(chords))

    def _flush_all(self):
        self._flush_keys()
        if self.scroll:
            self._flush_scroll()

    def release_all(self):
        self.mods.clear()
        with self.lock:
            self.press = None

    # ---------------------------------------------------------------- the picture: poll the uploaded frames
    def _reader(self):
        url, key, room = self.target
        after, last_start, last_frame = 0, 0.0, time.time()
        self.q.put("stream:on:" + PRESET_TO_STREAM[self.preset])
        last_start = time.time()
        while self.alive:
            try:
                rows = self.rpc(url, key, "fetch_frame", {"p_room": room, "p_after": after}, 20)
            except Exception as e:
                self.on_event("ended", f"cannot reach the server: {str(e)[:80]}")
                time.sleep(2)
                continue
            now = time.time()
            if rows:
                r = rows[0]
                after = int(r["seq"])
                try:
                    img = base64.b64decode(r["image_b64"])
                except ValueError:
                    continue
                last_frame = now
                self.frames += 1
                self.rtt_ms = int(float(r.get("age_s") or 0) * 1000)
                if self.welcome is None:
                    self.welcome = {"name": self._name(), "sw": int(r["screen_w"]), "sh": int(r["screen_h"])}
                    self.on_event("welcome", self.welcome)
                self.on_event("rtt", self.rtt_ms)
                self.on_frame(img, {"n": self.frames, "sw": int(r["screen_w"]), "sh": int(r["screen_h"])})
                time.sleep(0.05)
                continue
            if now - last_frame > 8 and now - last_start > 8:             # nothing arriving: ask for the picture again
                self.q.put("stream:on:" + PRESET_TO_STREAM[self.preset])
                last_start = now
                if self.welcome is None:
                    self.on_event("ended", "waiting for the other PC (it picks up commands about every 2 s)")
            time.sleep(self.poll_s)

    def _name(self):
        try:
            import json
            url, key, room = self.target
            rows = self.rpc(url, key, "fetch_status", {"p_room": room}, 10)
            return str(json.loads(rows[0]["body"]).get("nm") or "the other PC")
        except Exception:
            return "the other PC"
