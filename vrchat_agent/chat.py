"""Chatbox paging: split long text into 144-character pages and pace them.

M0 found no rate limit down to 0.5 s between messages, but people need
time to read, so each page stays up for a reading time (about 14
characters a second, 2 to 10 s) and pages are never closer than 1 s.
"""

from __future__ import annotations

import queue
import threading

from .body import hold
from .osc import CHATBOX_MAX_CHARS, CHATBOX_MAX_LINES, OscOut

MIN_GAP = 1.0
CHARS_PER_SECOND = 14.0


def pages(text: str, limit: int = CHATBOX_MAX_CHARS, max_lines: int = CHATBOX_MAX_LINES) -> list[str]:
    """Split on word boundaries into pages within the chatbox limits.

    Words longer than a page are cut. Line breaks are kept, but a page
    never has more than `max_lines` lines.
    """
    out: list[str] = []
    page = ""
    for line_no, line in enumerate(text.replace("\r\n", "\n").split("\n")):
        words = line.split(" ")
        for i, word in enumerate(words):
            while len(word) > limit:  # a single huge word
                if page:
                    out.append(page)
                    page = ""
                out.append(word[:limit])
                word = word[limit:]
            sep = "" if not page else ("\n" if i == 0 and line_no > 0 else " ")
            candidate = page + sep + word
            if len(candidate) > limit or candidate.count("\n") >= max_lines:
                out.append(page)
                page = word
            else:
                page = candidate
    if page.strip():
        out.append(page)
    return [p.strip() for p in out if p.strip()]


def read_time(page: str) -> float:
    return max(2.0, min(10.0, len(page) / CHARS_PER_SECOND))


class Chatter:
    """Posts pages one after another on its own thread, so talking never
    blocks moving. `clear()` drops what hasn't been shown yet."""

    def __init__(self, out: OscOut):
        self.out = out
        self._queue: queue.Queue = queue.Queue()
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._run, name="chatter", daemon=True)
        self._thread.start()

    def say(self, text: str) -> list[str]:
        split = pages(text)
        for p in split:
            self._queue.put(p)
        return split

    def thinking(self, on: bool = True) -> None:
        """Show (or hide) the typing indicator while a reply is on its way."""
        self.out.typing(on)

    def clear(self) -> None:
        self._cancel.set()
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
        self.out.typing(False)

    def busy(self) -> bool:
        return not self._queue.empty()

    def _run(self) -> None:
        while True:
            page = self._queue.get()
            if page is None:
                return
            self._cancel.clear()
            self.out.chat(page)
            hold(max(MIN_GAP, read_time(page)), self._cancel)

    def close(self) -> None:
        self.clear()
        self._queue.put(None)
