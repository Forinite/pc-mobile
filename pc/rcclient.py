"""The controlling side of the PC-to-PC remote, without any window: connects to the other PC's live channel, says hello, asks for the
picture and sends mouse, keys and commands. The window (rcview.py) sits on top of this."""
import base64
import itertools
import threading
import time
import uuid

import rcproto
import rtws


class RcClient:
    mode = "live"

    def __init__(self, target, my_name, on_frame, on_event):
        """target = (project url, key, room). on_frame(jpeg bytes, info dict) runs on a network thread.
        on_event(kind, data): "state" (connecting / joined), "welcome" ({name, sw, sh}), "denied" (why), "ended" (why), "rtt" (ms), "result" ({id, ok, text})."""
        self.target, self.my_name, self.on_frame, self.on_event = target, my_name, on_frame, on_event
        self.sid = uuid.uuid4().hex[:16]
        self.channel = None
        self.welcome = None
        self.alive = False
        self.settings = rcproto.PRESETS[rcproto.DEFAULT_PRESET]
        self.last_pong = 0.0
        self.rtt_ms = None
        self._ids = itertools.count(1)
        self._thread = None
        self.frames = 0
        self.ended = False                 # the other PC ended this session (e.g. another PC took over): do not greet again by ourselves

    def connect(self):
        url, key, room = self.target
        self.alive = True
        self.channel = rtws.Channel(rtws.realtime_url(url, key), rcproto.topic(room), self._on_message, lambda s: self.on_event("state", s))
        self.channel.start()
        self._thread = threading.Thread(target=self._keepalive, daemon=True, name="rc-client")
        self._thread.start()

    def reconnect(self):
        """Ask to be in control again after the other PC ended the session."""
        self.ended = False

    def close(self):
        if not self.alive:
            return
        self.alive = False
        ch = self.channel
        if ch:
            ch.send("bye", {"s": self.sid})
            time.sleep(0.25)                                       # let the goodbye leave before the connection closes
            ch.stop()

    # ---------------------------------------------------------------- sending
    def _s(self, event, payload=None, latest_key=None):
        ch = self.channel
        d = {"s": self.sid}
        if payload:
            d.update(payload)
        return bool(ch and ch.send(event, d, latest_key))

    def mouse_move(self, fx, fy):
        self._s("mv", {"x": round(fx, 5), "y": round(fy, 5)}, latest_key="mv")

    def mouse_button(self, b, down):
        self._s("mb", {"b": b, "d": 1 if down else 0})

    def wheel(self, dx, dy):
        self._s("wh", {"dx": int(dx), "dy": int(dy)})

    def key(self, vk, scan, extended, down):
        self._s("kb", {"vk": int(vk), "sc": int(scan), "ex": 1 if extended else 0, "d": 1 if down else 0})

    def release_all(self):
        self._s("rel")

    def command(self, text):
        cid = next(self._ids)
        self._s("cmd", {"id": cid, "text": text})
        return cid

    def set_quality(self, width, quality, fps):
        self.settings = (width, quality, fps)
        if self.welcome:
            self._s("start", {"w": width, "q": quality, "fps": fps})

    # ---------------------------------------------------------------- receiving
    def _on_message(self, event, p):
        if not isinstance(p, dict) or p.get("s") != self.sid:
            return
        if event == "welcome":
            first = self.welcome is None
            self.welcome = {"name": str(p.get("name") or "the other PC"), "sw": int(p.get("sw") or 0), "sh": int(p.get("sh") or 0)}
            self.last_pong = time.time()
            self._s("start", {"w": self.settings[0], "q": self.settings[1], "fps": self.settings[2]})
            if first:
                self.on_event("welcome", self.welcome)
        elif event == "fr":
            try:
                jpg = base64.b64decode(p.get("jpg") or "")
            except ValueError:
                return
            self.frames += 1
            self.last_pong = time.time()
            self.on_frame(jpg, {"n": p.get("n"), "sw": p.get("sw"), "sh": p.get("sh")})
        elif event == "pong":
            self.last_pong = time.time()
            try:
                self.rtt_ms = max(0, int((time.time() - float(p.get("t"))) * 1000))
                self.on_event("rtt", self.rtt_ms)
            except (TypeError, ValueError):
                pass
        elif event == "deny":
            self.on_event("denied", str(p.get("why") or "refused"))
        elif event == "bye":
            self.welcome = None
            self.ended = True
            self.on_event("ended", str(p.get("why") or "the other PC ended the session"))
        elif event == "res":
            self.on_event("result", {"id": p.get("id"), "ok": bool(p.get("ok")), "text": str(p.get("text") or "")})

    def _keepalive(self):
        last_hello = 0.0
        while self.alive:
            now = time.time()
            if self.channel and self.channel.state == "joined":
                if self.welcome is None and not self.ended:
                    if now - last_hello > 2.0:                    # keep greeting until the other PC answers (it may still be starting)
                        last_hello = now
                        self._s("hello", {"name": self.my_name})
                else:
                    self._s("ping", {"t": now}, latest_key="ping")
                    if now - self.last_pong > rcproto.SESSION_TIMEOUT_S:
                        self.welcome = None
                        self.on_event("ended", "the other PC stopped answering - waiting for it to come back")
            time.sleep(rcproto.PING_EVERY_S if self.welcome else 0.5)
