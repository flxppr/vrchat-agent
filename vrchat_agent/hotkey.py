"""A global hotkey that works whichever window has focus (Windows).

RegisterHotKey on a thread with its own message loop; the callback runs on
that thread when WM_HOTKEY arrives. The hotkey lasts only while the
process runs, nothing is saved. The default kill switch is Ctrl+Alt+End.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Callable

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
VK = {"end": 0x23, "pause": 0x13, "f12": 0x7B, "f9": 0x78, "home": 0x24, "delete": 0x2E}
MODS = {"ctrl": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}


def parse(combo: str) -> tuple[int, int]:
    """'ctrl+alt+end' -> (modifiers, virtual key)."""
    *mods, key = [p.strip().lower() for p in combo.split("+")]
    if key not in VK:
        raise ValueError(f"unknown key {key!r}; use one of {sorted(VK)}")
    flags = MOD_NOREPEAT
    for m in mods:
        if m not in MODS:
            raise ValueError(f"unknown modifier {m!r}; use ctrl, alt, shift or win")
        flags |= MODS[m]
    return flags, VK[key]


class Hotkey:
    def __init__(self, combo: str, callback: Callable[[], None], ident: int = 0x5A11):
        self.combo = combo
        self.mods, self.vk = parse(combo)
        self.callback = callback
        self.ident = ident
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self.error: str | None = None
        self.presses = 0

    def start(self) -> "Hotkey":
        if sys.platform != "win32":
            self.error = "global hotkeys need Windows"
            return self
        threading.Thread(target=self._run, name="hotkey", daemon=True).start()
        self._ready.wait(2)
        return self

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32")
        self._thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, self.ident, self.mods, self.vk):
            self.error = (f"couldn't register {self.combo} (error {ctypes.get_last_error()}); "
                          "another program may own it")
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self.ident:
                    self.presses += 1
                    try:
                        self.callback()
                    except Exception:  # keep listening
                        pass
        finally:
            user32.UnregisterHotKey(None, self.ident)

    @property
    def active(self) -> bool:
        return self._ready.is_set() and self.error is None

    def stop(self) -> None:
        if self._thread_id is not None:
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
