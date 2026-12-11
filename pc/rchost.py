"""The controlled side of the PC-to-PC remote: listens on the room's live channel, shows this PC's screen to the controlling PC and
carries out its mouse, keyboard and commands. Windows specifics (screen grab, input injection, running a phone command) are passed in,
so this logic can be tested anywhere."""
import base64
import hashlib
import threading
import time

import rcproto
import rtws


class RemoteHost:
    def __init__(self, get_target, is_enabled, capture, inject, run_command, on_event, host_name):
        """get_target() -> (project url, key, room) or None.  is_enabled() -> bool.  capture(max_w, quality) -> (screen_w, screen_h, jpeg).
        inject: move(fx, fy) button(b, down) wheel(dx, dy) key(vk, scan, extended, down).  run_command(text) -> (ok, text).
        on_event(kind, data) is told what happens: "joined" / "left" (data = controller name), "state" (channel state), "error"."""
        self.get_target, self.is_enabled, self.capture, self.inject = get_target, is_enabled, capture, inject
        self.run_command, self.on_event, self.host_name = run_command, on_event, host_name
        self.channel = None
        self.channel_key = None
        self.lock = threading.Lock()
        self.session = None              # id of the controller in charge
        self.controller = ""
        self.last_seen = 0.0
        self.streaming = threading.Event()
        self.held_keys = {}              # (vk, extended) -> scan
        self.held_buttons = set()
        self.frames = 0
        self.rtt_ms = None
        self.stream_cfg = rcproto.PRESETS[rcproto.DEFAULT_PRESET]

    # ---------------------------------------------------------------- life cycle
    def apply(self):
        """(Re)connect or disconnect to match the settings. Safe to call at any time."""
        tgt = self.get_target() if self.is_enabled() else None
        key = (tgt[0], tgt[2]) if tgt else None
        if key == self.channel_key and (self.channel is not None) == (tgt is not None):
            return
        if self.channel is not None:
            self.end_session("switched off" if tgt is None else "the pairing changed")
            self.channel.stop()
            self.channel = None
        self.channel_key = key
        if tgt:
            url, apikey, room = tgt
            self.channel = rtws.Channel(rtws.realtime_url(url, apikey), rcproto.topic(room), self._on_message,
                                        lambda s: self.on_event("state", s))
            self.channel.start()

    def stop(self):
        self.channel_key = None
        if self.channel is not None:
            self.end_session("closed")
            self.channel.stop()
            self.channel = None

    def watchdog(self):
        """Call about once a second: a controller that went quiet (closed lid, lost network) loses its hold on keys and buttons."""
        if self.session and time.time() - self.last_seen > rcproto.SESSION_TIMEOUT_S:
            self.end_session("the controlling PC stopped answering")

    # ---------------------------------------------------------------- sessions
    def _send(self, event, payload, latest_key=None):
        ch = self.channel
        return ch.send(event, payload, latest_key) if ch else False

    def end_session(self, why):
        with self.lock:
            sid, name = self.session, self.controller
            self.session, self.controller = None, ""
            self.streaming.clear()
        self.release_all()
        if sid:
            self._send("bye", {"s": sid, "why": why})
            self.on_event("left", {"name": name, "why": why})

    def release_all(self):
        for (vk, ex), sc in list(self.held_keys.items()):
            try:
                self.inject.key(vk, sc, ex, 0)
            except Exception:
                pass
        for b in list(self.held_buttons):
            try:
                self.inject.button(b, 0)
            except Exception:
                pass
        self.held_keys.clear()
        self.held_buttons.clear()

    # ---------------------------------------------------------------- messages from the controller
    def _on_message(self, event, p):
        try:
            if not self.is_enabled() or not isinstance(p, dict):
                if event == "hello" and isinstance(p, dict):
                    self._send("deny", {"s": p.get("s"), "why": "remote control is switched off on that PC"})
                return
            sid = p.get("s")
            if not isinstance(sid, str) or not (4 <= len(sid) <= 40):
                return
            if event == "hello":
                self._hello(sid, str(p.get("name") or "another PC")[:40])
                return
            if sid != self.session:
                return                                            # not the controller in charge
            self.last_seen = time.time()
            if event in ("mv", "mb", "wh", "kb"):
                self._input(event, p)
            elif event == "ping":
                self._send("pong", {"s": sid, "t": p.get("t")})
            elif event == "start":
                self._start_stream(sid, p)
            elif event == "stop":
                self.streaming.clear()
            elif event == "rel":
                self.release_all()
            elif event == "bye":
                self.end_session("the controlling PC disconnected")
            elif event == "cmd":
                threading.Thread(target=self._command, args=(sid, p), daemon=True).start()
        except Exception as e:                                    # a bad message must never take the listener down
            self.on_event("error", str(e)[:120])

    def _hello(self, sid, name):
        if self.session and self.session != sid:
            self.end_session("another PC took over")
        with self.lock:
            fresh = self.session != sid
            self.session, self.controller, self.last_seen = sid, name, time.time()
        try:
            sw, sh, _ = 0, 0, None
            sw, sh = self.screen_size()
        except Exception:
            pass
        self._send("welcome", {"s": sid, "name": self.host_name(), "sw": sw, "sh": sh})
        if fresh:
            self.on_event("joined", {"name": name})

    def screen_size(self):
        sw, sh, _ = self.capture(160, 20)
        return sw, sh

    def _input(self, event, p):
        d = rcproto.clean_input(event, p)
        if d is None:
            return
        if event == "mv":
            self.inject.move(d["x"], d["y"])
        elif event == "mb":
            if d["d"]:
                self.held_buttons.add(d["b"])
            else:
                self.held_buttons.discard(d["b"])
            self.inject.button(d["b"], d["d"])
        elif event == "wh":
            self.inject.wheel(d["dx"], d["dy"])
        elif event == "kb":
            k = (d["vk"], d["ex"])
            if d["d"]:
                self.held_keys[k] = d["sc"]
            else:
                self.held_keys.pop(k, None)
            self.inject.key(d["vk"], d["sc"], d["ex"], d["d"])
        self.on_event("input", event)

    def _command(self, sid, p):
        text = str(p.get("text") or "")[:600]
        try:
            ok, out = self.run_command(text)
        except Exception as e:
            ok, out = False, f"failed: {e}"
        self._send("res", {"s": sid, "id": p.get("id"), "ok": bool(ok), "text": str(out)[:400]})

    # ---------------------------------------------------------------- the picture
    def _start_stream(self, sid, p):
        w, q, fps = rcproto.clean_start(p)
        if self.streaming.is_set():
            self.stream_cfg = (w, q, fps)                        # the running loop picks the new numbers up
            return
        self.stream_cfg = (w, q, fps)
        self.streaming.set()
        threading.Thread(target=self._stream_loop, args=(sid,), daemon=True, name="rc-stream").start()

    def _stream_loop(self, sid):
        tuner, cfg = None, None
        last_digest, last_sent, n = None, 0.0, 0
        while self.streaming.is_set() and self.session == sid:
            w, q, fps = self.stream_cfg
            if cfg != (w, q):
                tuner, cfg = rcproto.FrameTuner(w, q), (w, q)
            t0 = time.time()
            try:
                for _ in range(3):                                # re-encode a too-big picture at lower quality, at most twice
                    sw, sh, jpg = self.capture(tuner.w, tuner.q)
                    b64 = base64.b64encode(jpg).decode("ascii")
                    if not tuner.after(len(b64)):
                        break
                digest = hashlib.sha1(jpg).digest()
                if digest != last_digest or t0 - last_sent > 1.5:   # an unchanged screen is sent about every 1.5 s, not every frame
                    n += 1
                    if self._send("fr", {"s": sid, "n": n, "sw": sw, "sh": sh, "jpg": b64}, latest_key="fr"):
                        last_digest, last_sent = digest, t0
                        self.frames += 1
            except Exception as e:
                self.on_event("error", "screen capture: " + str(e)[:100])
                time.sleep(1.0)
            time.sleep(max(0.0, 1.0 / fps - (time.time() - t0)))
