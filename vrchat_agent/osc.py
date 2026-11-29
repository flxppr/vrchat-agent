"""Thin OSC sender and listener for VRChat.

VRChat listens on 9000 and sends on 9001 (docs.vrchat.com, OSC overview).
Axes are floats in [-1, 1] that must go back to 0; buttons are ints that
must go back to 0. Everything we set is tracked, so `release_all` (run on
exit, Ctrl+C and SIGBREAK) puts every input back to rest.
"""

from __future__ import annotations

import atexit
import signal
import threading
import time
from collections import defaultdict, deque
from typing import Any, Callable

from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import BlockingOSCUDPServer
from pythonosc.udp_client import SimpleUDPClient

VRCHAT_HOST = "127.0.0.1"
VRCHAT_IN_PORT = 9000   # VRChat receives here
VRCHAT_OUT_PORT = 9001  # VRChat sends here

AXES = {"Vertical", "Horizontal", "LookHorizontal"}
BUTTONS = {
    "MoveForward", "MoveBackward", "MoveLeft", "MoveRight",
    "LookLeft", "LookRight", "Jump", "Run", "Voice", "PanicButton",
    "QuickMenuToggleLeft", "QuickMenuToggleRight",
}

CHATBOX_MAX_CHARS = 144
CHATBOX_MAX_LINES = 9


def fit_chatbox(text: str) -> str:
    """Trim text to VRChat's chatbox limits (144 chars, 9 lines)."""
    lines = text.replace("\r\n", "\n").split("\n")[:CHATBOX_MAX_LINES]
    return "\n".join(lines)[:CHATBOX_MAX_CHARS]


class OscOut:
    """Sends input and chatbox messages to VRChat."""

    def __init__(self, host: str = VRCHAT_HOST, port: int = VRCHAT_IN_PORT):
        self._client = SimpleUDPClient(host, port)
        self._lock = threading.Lock()
        self._active_axes: set[str] = set()
        self._active_buttons: set[str] = set()
        self.log: list[tuple[float, str, Any]] = []  # (time, address, value)

    def send(self, address: str, value: Any) -> None:
        with self._lock:
            self._client.send_message(address, value)
            self.log.append((time.monotonic(), address, value))

    def axis(self, name: str, value: float) -> None:
        if name not in AXES:
            raise ValueError(f"unknown axis {name!r}; use one of {sorted(AXES)}")
        value = max(-1.0, min(1.0, float(value)))
        self.send(f"/input/{name}", value)
        if value == 0.0:
            self._active_axes.discard(name)
        else:
            self._active_axes.add(name)

    def button(self, name: str, down: bool) -> None:
        if name not in BUTTONS:
            raise ValueError(f"unknown button {name!r}; use one of {sorted(BUTTONS)}")
        self.send(f"/input/{name}", 1 if down else 0)
        if down:
            self._active_buttons.add(name)
        else:
            self._active_buttons.discard(name)

    def tap(self, name: str, hold: float = 0.1) -> None:
        """Press a button, hold it briefly, release it."""
        self.button(name, True)
        try:
            time.sleep(hold)
        finally:
            self.button(name, False)

    def chat(self, text: str, send_now: bool = True, sound: bool = False) -> str:
        text = fit_chatbox(text)
        self.send("/chatbox/input", [text, bool(send_now), bool(sound)])
        return text

    def typing(self, on: bool) -> None:
        self.send("/chatbox/typing", bool(on))

    def release_all(self) -> None:
        """Zero every axis and release every button.

        Sends zeros for all known inputs, not just the ones we think are
        active, so a previous crashed run is cleaned up too. That includes
        Voice: in push-to-talk a held 1 is an open mic, and in Toggle Mic
        mode only a 0 -> 1 change toggles, so a 0 is always safe. PanicButton
        and the quick-menu toggles are left alone.
        """
        for name in AXES:
            self._client.send_message(f"/input/{name}", 0.0)
        for name in BUTTONS - {"PanicButton", "QuickMenuToggleLeft", "QuickMenuToggleRight"}:
            self._client.send_message(f"/input/{name}", 0)
        self._active_axes.clear()
        self._active_buttons.clear()

    def install_safety(self) -> None:
        """Release everything on normal exit, Ctrl+C and console close.

        A hard kill (Task Manager, power loss) can't be caught from inside
        the process; the next run's `release_all` clears what's left.
        """
        atexit.register(self.release_all)

        def handler(signum, frame):  # noqa: ARG001
            self.release_all()
            raise KeyboardInterrupt

        signal.signal(signal.SIGINT, handler)
        if hasattr(signal, "SIGBREAK"):  # Windows console close / Ctrl+Break
            signal.signal(signal.SIGBREAK, handler)


class OscIn:
    """Listens for what VRChat sends (avatar parameters, avatar changes).

    Keeps the latest value of every address and a timestamped history that
    measurements can integrate over.
    """

    def __init__(self, host: str = VRCHAT_HOST, port: int = VRCHAT_OUT_PORT,
                 keep_history: bool = True, history_len: int = 4000):
        self.latest: dict[str, tuple[float, tuple]] = {}
        # bounded per address: ~40 s of a parameter VRChat sends ~100 times a second
        self.history: dict[str, deque] = defaultdict(lambda: deque(maxlen=history_len))
        self.keep_history = keep_history
        self._callbacks: list[Callable[[float, str, tuple], None]] = []
        self._lock = threading.Lock()
        dispatcher = Dispatcher()
        dispatcher.set_default_handler(self._on_message)
        try:
            self._server = BlockingOSCUDPServer((host, port), dispatcher)
        except OSError as e:
            raise OSError(
                f"can't listen on {host}:{port} ({e}). Another OSC app "
                "(VRCFT, VRCOSC, a chatbox tool...) is probably using it; close it "
                "or start VRChat with --osc=9000:127.0.0.1:<other port>."
            ) from e
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name="osc-in", daemon=True)

    def start(self) -> "OscIn":
        self._thread.start()
        return self

    def stop(self) -> None:
        # shutdown() waits for serve_forever to notice, so it would hang forever on a
        # listener that was never started
        if self._thread.is_alive():
            self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> "OscIn":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    def on_message(self, fn: Callable[[float, str, tuple], None]) -> None:
        self._callbacks.append(fn)

    def _on_message(self, address: str, *args) -> None:
        t = time.monotonic()
        with self._lock:
            self.latest[address] = (t, args)
            if self.keep_history:
                self.history[address].append((t, args))
        for fn in self._callbacks:
            fn(t, address, args)

    def param(self, name: str, default: Any = None) -> Any:
        """Latest value of /avatar/parameters/<name>."""
        entry = self.latest.get(f"/avatar/parameters/{name}")
        return entry[1][0] if entry and entry[1] else default

    def samples(self, name: str, since: float = 0.0) -> list[tuple[float, Any]]:
        with self._lock:
            hist = list(self.history.get(f"/avatar/parameters/{name}", ()))
        return [(t, a[0]) for t, a in hist if t >= since and a]

    def clear_history(self) -> None:
        with self._lock:
            self.history.clear()
