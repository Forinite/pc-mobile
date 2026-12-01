"""PC Remote MVP (Windows). Standard library only: tkinter + urllib. No pip packages needed to run.

Shows text messages sent from the phone via Supabase and acknowledges them.
It NEVER executes message text; it is only displayed.
"""
import json
import os
import queue
import secrets
import threading
import tkinter as tk
import urllib.error
import urllib.request
from datetime import datetime
from tkinter import messagebox

CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "PCRemoteMVP")
CFG_FILE = os.path.join(CFG_DIR, "config.json")
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no look-alike characters
POLL_MS = 2000


def load_cfg():
    try:
        with open(CFG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {}   # unreadable config: start fresh (user re-enters it)


def save_cfg(cfg):
    os.makedirs(CFG_DIR, exist_ok=True)
    with open(CFG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f)


def new_room():
    return "".join(secrets.choice(ALPHABET) for _ in range(16))


def rpc(url, key, fn, payload):
    """Call a Supabase SQL function over HTTPS."""
    headers = {"Content-Type": "application/json", "apikey": key}
    if key.startswith("eyJ"):                      # legacy JWT-style anon key
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(f"{url}/rest/v1/rpc/{fn}", data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Network error: {e.reason}")
    return json.loads(raw) if raw.strip() else None


def local_time(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S")
    except (ValueError, AttributeError):
        return str(iso)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PC Remote MVP")
        self.geometry("720x580")
        self.cfg = load_cfg()
        self.events = queue.Queue()
        self.last_id = 0        # highest message id displayed (de-duplication)
        self.acked_id = 0       # highest id acknowledged to the server
        self.busy = False

        pad = {"padx": 10, "pady": 3, "anchor": "w"}
        tk.Label(self, text="Supabase project URL (https://xxxx.supabase.co)").pack(**pad)
        self.url_var = tk.StringVar(value=self.cfg.get("url", ""))
        tk.Entry(self, textvariable=self.url_var, width=80).pack(**pad)
        tk.Label(self, text="Supabase anon / publishable key").pack(**pad)
        self.key_var = tk.StringVar(value=self.cfg.get("key", ""))
        tk.Entry(self, textvariable=self.key_var, width=80, show="•").pack(**pad)
        row = tk.Frame(self)
        row.pack(**pad)
        tk.Button(row, text="Save and create pairing string", command=self.save).pack(side="left")
        tk.Button(row, text="New code (unpairs phone)", command=self.regenerate).pack(side="left", padx=8)
        tk.Button(row, text="Copy pairing string", command=self.copy_pairing).pack(side="left")

        self.pair_label = tk.Label(self, text="", fg="#555", justify="left")
        self.pair_label.pack(**pad)
        self.status = tk.Label(self, text="Not configured", fg="#a00")
        self.status.pack(**pad)

        tk.Label(self, text="Incoming messages (displayed only, never executed)", font=("Segoe UI", 11, "bold")).pack(**pad)
        frame = tk.Frame(self)
        frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.text = tk.Text(frame, state="disabled", wrap="word", font=("Consolas", 12))
        bar = tk.Scrollbar(frame, command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)

        self.refresh_pairing_label()
        self.after(200, self.drain)
        self.after(POLL_MS, self.tick)

    # ---- configuration ----
    def pairing_string(self):
        c = self.cfg
        return f"{c['url']}|{c['key']}|{c['room']}" if c.get("url") and c.get("key") and c.get("room") else ""

    def refresh_pairing_label(self):
        if self.pairing_string():
            self.pair_label.config(text=f"Pairing code: {self.cfg['room']}\nClick 'Copy pairing string' and paste it into the phone app.")
        else:
            self.pair_label.config(text="Enter URL and key, then click 'Save and create pairing string'.")

    def save(self):
        url, key = self.url_var.get().strip().rstrip("/"), self.key_var.get().strip()
        if not url.startswith("https://") or not key:
            messagebox.showerror("PC Remote", "Enter an https:// project URL and the anon/publishable key.")
            return
        self.cfg.update(url=url, key=key)
        self.cfg.setdefault("room", new_room())
        save_cfg(self.cfg)
        self.refresh_pairing_label()

    def regenerate(self):
        if not self.cfg.get("url"):
            return
        if messagebox.askyesno("PC Remote", "Create a new code? The current phone will stop working until you re-pair."):
            self.cfg["room"] = new_room()
            save_cfg(self.cfg)
            self.last_id = self.acked_id = 0
            self.text.config(state="normal")
            self.text.delete("1.0", "end")
            self.text.config(state="disabled")
            self.refresh_pairing_label()

    def copy_pairing(self):
        s = self.pairing_string()
        if s:
            self.clipboard_clear()
            self.clipboard_append(s)
            self.status.config(text="Pairing string copied to clipboard", fg="#06c")

    # ---- polling (every 2 s, in a background thread so the window never freezes) ----
    def tick(self):
        if self.pairing_string() and not self.busy:
            self.busy = True
            threading.Thread(target=self.poll_once, args=(self.cfg["url"], self.cfg["key"], self.cfg["room"]), daemon=True).start()
        self.after(POLL_MS, self.tick)

    def poll_once(self, url, key, room):
        try:
            if self.last_id > self.acked_id:                      # acknowledge what was already displayed
                up_to = self.last_id
                rpc(url, key, "ack_messages", {"p_room": room, "p_up_to": up_to})
                self.acked_id = max(self.acked_id, up_to)
            rows = rpc(url, key, "fetch_new_messages", {"p_room": room, "p_after": self.last_id}) or []
            self.events.put(("ok", room, rows))
        except Exception as e:  # shown in the status line; retried on the next tick
            self.events.put(("err", room, str(e)))
        finally:
            self.busy = False

    def drain(self):
        try:
            while True:
                kind, room, data = self.events.get_nowait()
                if room != self.cfg.get("room"):
                    continue                                       # result from an old code
                if kind == "err":
                    self.status.config(text=f"Offline: {data}", fg="#a00")
                    continue
                self.status.config(text=f"Connected - last check {datetime.now():%H:%M:%S}", fg="#080")
                for m in data:
                    if m["id"] <= self.last_id:
                        continue                                   # never show a message twice
                    self.last_id = m["id"]
                    self.text.config(state="normal")
                    self.text.insert("end", f"[{local_time(m['created_at'])}] #{m['id']}\n{m['body']}\n\n")
                    self.text.see("end")
                    self.text.config(state="disabled")
        except queue.Empty:
            pass
        self.after(200, self.drain)


if __name__ == "__main__":
    App().mainloop()
