"""A small live channel to Supabase Realtime ("broadcast"): a plain WebSocket client (RFC 6455) speaking the Phoenix channel protocol
Supabase uses. Standard library only, so the exe needs nothing extra. Used for the PC-to-PC remote, where the 2-second polling the
phone uses would be far too slow. Messages are small JSON objects: send("event", {...}) / on_message("event", {...}).

Never blocks the caller: send() only queues; a writer thread does the network work. A frame that has not left yet can be replaced by
a newer one (latest_key), so a slow network shows the newest picture instead of falling further behind."""
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
import time
from collections import OrderedDict
from urllib.parse import quote, urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
HEARTBEAT_S = 25
MAX_FRAME = 4 * 1024 * 1024
MAX_QUEUE = 300


class WsError(Exception):
    pass


class WebSocket:
    """Client side of RFC 6455: text frames in and out, ping/pong, close."""

    def __init__(self, url, timeout=15):
        u = urlsplit(url)
        if u.scheme not in ("ws", "wss"):
            raise WsError("not a ws:// or wss:// address")
        host, port = u.hostname, u.port or (443 if u.scheme == "wss" else 80)
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if u.scheme == "wss":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        self.sock = sock
        self.send_lock = threading.Lock()
        self.closed = False
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise WsError("the server closed the connection during the handshake")
            head += chunk
            if len(head) > 16384:
                raise WsError("handshake answer too long")
        head, _, rest = head.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        if " 101 " not in lines[0] + " ":
            raise WsError("the server refused the connection: " + lines[0][:80])
        headers = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip() for l in lines[1:] if ":" in l}
        want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if headers.get("sec-websocket-accept") != want:
            raise WsError("bad handshake answer")
        self.buf = bytearray(rest)
        sock.settimeout(None)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WsError("connection closed")
            self.buf += chunk
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _send_frame(self, opcode, payload):
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        # XOR with the repeating 4-byte mask, done on big integers (fast in pure Python)
        pad = (-n) % 4
        data = int.from_bytes(payload + b"\0" * pad, "big") ^ int.from_bytes(mask * ((n + pad) // 4), "big")
        masked = data.to_bytes(n + pad, "big")[:n]
        with self.send_lock:
            self.sock.sendall(head + mask + masked)

    def send_text(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self):
        """Next text message (str); answers pings itself. Raises WsError when the connection ends."""
        parts, kind = [], None
        while True:
            b0, b1 = self._read(2)
            fin, op = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if n > MAX_FRAME:
                raise WsError("message too big")
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n) if n else b""
            if mask:
                pad = (-n) % 4
                data = (int.from_bytes(data + b"\0" * pad, "big") ^ int.from_bytes(mask * ((n + pad) // 4), "big")).to_bytes(n + pad, "big")[:n]
            if op == 0x8:
                self.closed = True
                raise WsError("closed by the server")
            if op == 0x9:
                self._send_frame(0xA, data)
                continue
            if op == 0xA:
                continue
            if op in (0x1, 0x2):
                kind, parts = op, [data]
            elif op == 0x0:
                parts.append(data)
            if fin and kind is not None:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        self.closed = True
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def realtime_url(project_url, key):
    host = urlsplit(project_url).netloc
    return f"wss://{host}/realtime/v1/websocket?apikey={quote(key)}&vsn=1.0.0"


class Channel:
    """One broadcast channel. Keeps itself connected (joins again after any drop). Callbacks run on the reader thread."""

    def __init__(self, ws_url, name, on_message, on_state=None):
        self.ws_url, self.topic = ws_url, "realtime:" + name
        self.on_message, self.on_state = on_message, on_state or (lambda s: None)
        self.state = "closed"                       # closed | connecting | joined
        self._stop = threading.Event()
        self._cv = threading.Condition()
        self._q = OrderedDict()                     # key -> text   (keys make a newer message replace an unsent older one)
        self._seq = 0
        self._ws = None
        self._threads = []

    # ---- public ----
    def start(self):
        self._stop.clear()
        t = threading.Thread(target=self._run, daemon=True, name="rt-channel")
        t.start()
        self._threads = [t]

    def stop(self):
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        ws = self._ws
        if ws:
            ws.close()
        self._set("closed")

    def send(self, event, payload, latest_key=None):
        """Queue a message. With latest_key, an unsent message with the same key is replaced. Returns False if not joined."""
        if self.state != "joined":
            return False
        self._seq += 1
        text = json.dumps({"topic": self.topic, "event": "broadcast", "ref": str(self._seq),
                           "payload": {"type": "broadcast", "event": event, "payload": payload}}, separators=(",", ":"))
        with self._cv:
            key = latest_key if latest_key else "#" + str(self._seq)
            if key in self._q:
                del self._q[key]
            self._q[key] = text
            while len(self._q) > MAX_QUEUE:
                self._q.popitem(last=False)
            self._cv.notify()
        return True

    def pending(self):
        with self._cv:
            return len(self._q)

    # ---- internals ----
    def _set(self, s):
        if s != self.state:
            self.state = s
            try:
                self.on_state(s)
            except Exception:
                pass

    def _raw(self, ws, topic, event, payload, ref):
        ws.send_text(json.dumps({"topic": topic, "event": event, "payload": payload, "ref": str(ref), "join_ref": "1"}, separators=(",", ":")))

    def _run(self):
        delay = 1.0
        while not self._stop.is_set():
            self._set("connecting")
            try:
                ws = WebSocket(self.ws_url)
                self._ws = ws
                self._raw(ws, self.topic, "phx_join", {"config": {"broadcast": {"self": False, "ack": False}, "presence": {"key": ""}, "private": False}}, 1)
                writer = threading.Thread(target=self._write_loop, args=(ws,), daemon=True, name="rt-writer")
                writer.start()
                while not self._stop.is_set():
                    msg = json.loads(ws.recv_text())
                    ev = msg.get("event")
                    if ev == "phx_reply" and msg.get("topic") == self.topic:
                        st = (msg.get("payload") or {}).get("status")
                        if st == "ok":
                            self._set("joined")
                            delay = 1.0
                        elif st == "error":
                            raise WsError("could not join the channel: " + json.dumps(msg.get("payload"))[:120])
                    elif ev == "broadcast" and msg.get("topic") == self.topic:
                        p = msg.get("payload") or {}
                        try:
                            self.on_message(p.get("event"), p.get("payload") or {})
                        except Exception:
                            pass
                    elif ev in ("phx_close", "phx_error") and msg.get("topic") == self.topic:
                        raise WsError("channel closed by the server")
            except (WsError, OSError, ValueError):
                pass
            finally:
                ws = self._ws
                self._ws = None
                if ws:
                    ws.close()
                with self._cv:
                    self._q.clear()
                    self._cv.notify_all()
                self._set("closed" if self._stop.is_set() else "connecting")
            if self._stop.wait(delay):
                break
            delay = min(15.0, delay * 2)

    def _write_loop(self, ws):
        last_hb = time.time()
        ref = 1000
        while not self._stop.is_set() and self._ws is ws and not ws.closed:
            with self._cv:
                if not self._q:
                    self._cv.wait(timeout=1.0)
                item = self._q.popitem(last=False)[1] if (self._q and self.state == "joined") else None
            try:
                if item is not None:
                    ws.send_text(item)
                if time.time() - last_hb > HEARTBEAT_S:
                    ref += 1
                    last_hb = time.time()
                    self._raw(ws, "phoenix", "heartbeat", {}, ref)
            except (OSError, WsError):
                try:
                    ws.sock.close()                      # wakes the reader, which then reconnects
                except Exception:
                    pass
                return
