"""Typing text on the PC one key at a time, in order (the phone's "type it" button), instead of pasting it.

Pure logic, no Windows calls: the two things that actually press keys are handed in (press_key(vk, shift) and press_char(ch)), so this is
testable anywhere. Jobs run one after another on a background thread, so the phone's command returns at once and a long text can be
stopped (typing:stop) at any moment; texts sent one after another are typed in the order they were sent."""
import threading
import time

VK_RETURN, VK_TAB = 0x0D, 0x09
MAX_TEXT = 20000
MAX_QUEUED_CHARS = 60000          # everything waiting at once (stops a flood from piling up)
DEFAULT_DELAY_MS = 12
MAX_DELAY_MS = 1000


def clean(text):
    """Line breaks become one \\n (typed as Enter); other control characters are dropped, a tab stays (typed as Tab)."""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in "\n\t" or ch >= " " and ch != "\x7f")


def plan(text, scan):
    """The key presses for a text: ("key", vk, shift) | ("char", ch). scan(ch) -> (vk, needs_shift) or None (then the character is sent as itself)."""
    out = []
    for ch in clean(text):
        if ch == "\n":
            out.append(("key", VK_RETURN, False))
        elif ch == "\t":
            out.append(("key", VK_TAB, False))
        else:
            hit = scan(ch)
            out.append(("key", hit[0], bool(hit[1])) if hit else ("char", ch))
    return out


class Typer:
    def __init__(self, scan, press_key, press_char, sleep=time.sleep):
        self.scan, self.press_key, self.press_char, self.sleep = scan, press_key, press_char, sleep
        self._lock = threading.Lock()
        self._jobs = []                   # [(text, delay_ms)]
        self._thread = None
        self._stop = threading.Event()
        self.typed = 0                    # characters typed in the current run
        self.total = 0                    # characters queued in the current run
        self.queued_chars = 0
        self.error = ""                   # why the last run broke off ("" = it did not)

    def submit(self, text, delay_ms=None):
        """-> (ok, message). Returns at once; the typing happens on the background thread."""
        text = clean(text)
        if not text:
            return False, "nothing to type"
        if len(text) > MAX_TEXT:
            return False, f"text is too long ({len(text)} characters, max {MAX_TEXT})"
        try:
            delay = DEFAULT_DELAY_MS if delay_ms is None else max(0, min(MAX_DELAY_MS, int(delay_ms)))
        except (TypeError, ValueError):
            return False, "the delay must be a number of milliseconds (0-%d)" % MAX_DELAY_MS
        with self._lock:
            if self.queued_chars + len(text) > MAX_QUEUED_CHARS:
                return False, "too much text is already waiting to be typed (typing:stop clears it)"
            self._jobs.append((text, delay))
            self.queued_chars += len(text)
            self.total += len(text)
            waiting = len(self._jobs) > 1 or (self._thread is not None and self._thread.is_alive())
            if not (self._thread and self._thread.is_alive()):
                self._stop.clear()
                self.typed, self.total, self.error = 0, len(text), ""
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        secs = len(text) * delay / 1000.0
        return True, (f"Typing {len(text)} characters" + (f" (about {secs:.0f} s)" if secs >= 2 else "") + (", queued after the text already being typed" if waiting else "")
                      + " into the focused window")

    def _run(self):
        while True:
            with self._lock:
                if not self._jobs or self._stop.is_set():
                    self._jobs.clear()
                    self.queued_chars = 0
                    return
                text, delay = self._jobs.pop(0)
            try:
                ops = plan(text, self.scan)
            except Exception as e:                         # a layout lookup that fails must not end the thread without a word
                self.error = str(e) or type(e).__name__
                self._stop.set()
                continue
            for op in ops:
                if self._stop.is_set():
                    break
                try:
                    if op[0] == "key":
                        self.press_key(op[1], op[2])
                    else:
                        self.press_char(op[1])
                except Exception as e:
                    self.error = str(e) or type(e).__name__
                    self._stop.set()
                    break
                self.typed += 1
                with self._lock:
                    self.queued_chars = max(0, self.queued_chars - 1)
                if delay:
                    self.sleep(delay / 1000.0)

    def busy(self):
        return bool(self._thread and self._thread.is_alive())

    def stop(self):
        with self._lock:
            n = max(0, self.total - self.typed) if self.busy() else 0
            self._jobs.clear()
            self.queued_chars = 0
        self._stop.set()
        return True, (f"Stopped typing ({self.typed} of {self.total} characters were typed)" if n else "Nothing was being typed")

    def status(self):
        if not self.busy():
            return "Not typing" + (f" (the last text broke off: {self.error})" if self.error else "")
        return f"Typing: {self.typed} of {self.total} characters done"

    def wait(self, timeout=10):
        """For tests: wait until everything is typed."""
        t = self._thread
        if t:
            t.join(timeout)
