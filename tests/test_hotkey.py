"""The global kill-switch hotkey."""

import ctypes
import sys
import threading

import pytest

from vrchat_agent.hotkey import WM_HOTKEY, Hotkey, parse


def test_parse_hotkey():
    mods, vk = parse("ctrl+alt+end")
    assert vk == 0x23 and mods & 0x2 and mods & 0x1
    with pytest.raises(ValueError):
        parse("ctrl+banana")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows hotkeys")
def test_hotkey_callback_on_wm_hotkey():
    pressed = threading.Event()
    hk = Hotkey("ctrl+alt+shift+f9", pressed.set).start()
    try:
        assert hk.active, hk.error
        # what Windows posts when the keys are pressed (we can't press real keys in a test)
        ctypes.WinDLL("user32").PostThreadMessageW(hk._thread_id, WM_HOTKEY, hk.ident, 0)
        assert pressed.wait(2)
    finally:
        hk.stop()
