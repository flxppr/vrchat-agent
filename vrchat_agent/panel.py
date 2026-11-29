"""Operator panel: a localhost page with the live transcript and a kill switch.

    panel = Panel(driver).start()      # http://127.0.0.1:8770
    panel.event("heard", "hello there")
    panel.event("said", "I heard you say: hello there")

The page shows what the agent heard and said, the running move and queue,
the mic state, and Stop / Panic buttons. It listens on 127.0.0.1 only and
needs no extra packages: the standard library's HTTP server pushes events
to the page with Server-Sent Events.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

PAGE = Path(__file__).with_name("web") / "panel.html"
DEFAULT_PORT = 8770


class Panel:
    def __init__(self, driver=None, host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                 history: int = 300):
        self.driver = driver
        self.host = host
        self.port = port
        self.events: deque = deque(maxlen=history)
        self._clients: list[queue.Queue] = []
        self._lock = threading.Lock()
        self._seq = 0
        self.extra_state: dict[str, Callable[[], Any]] = {}
        self.on_action: dict[str, Callable[[], Any]] = {}
        self._server: ThreadingHTTPServer | None = None

    # -- events

    def event(self, kind: str, text: str = "", **data) -> dict:
        """Add a line to the transcript (kind: heard, said, move, info, warn)."""
        with self._lock:
            self._seq += 1
            ev = {"id": self._seq, "t": time.time(), "kind": kind, "text": text, **data}
            self.events.append(ev)
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(ev)
            except queue.Full:
                pass
        return ev

    def state(self) -> dict:
        s: dict[str, Any] = {"t": time.time()}
        d = self.driver
        if d is not None:
            s.update(current=d.current, queued=d.pending(), mic_mode=d.mic_mode,
                     ptt_held="Voice" in d.out._active_buttons, chat_busy=d.chat.busy())
            if d.mic_mode == "toggle":   # an OSCQuery call each time: only when it matters
                s["muted"] = d.muted()
        for key, fn in self.extra_state.items():
            try:
                s[key] = fn()
            except Exception as e:  # a broken getter mustn't break the page
                s[key] = f"error: {e}"
        return s

    # -- actions

    def act(self, name: str) -> dict:
        if name in self.on_action:
            result = self.on_action[name]()
        elif name == "stop" and self.driver is not None:
            self.driver.stop()
            result = {"stopped": True}
        elif name == "panic" and self.driver is not None:
            result = self.driver.panic()
        else:
            raise KeyError(name)
        self.event("warn" if name == "panic" else "move", f"{name} from the panel", result=result)
        return result if isinstance(result, dict) else {"result": result}

    # -- server

    def start(self) -> "Panel":
        panel = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # quiet
                log.debug("panel: " + fmt, *args)

            def _json(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _host_ok(self) -> bool:
                # refuse other Host names, so a web page can't reach us by DNS rebinding
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
                if host in ("127.0.0.1", "localhost", "::1"):
                    return True
                self._json({"error": "forbidden host"}, 403)
                return False

            def do_GET(self):  # noqa: N802
                if not self._host_ok():
                    return
                if self.path in ("/", "/index.html"):
                    body = PAGE.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/state":
                    self._json(panel.state())
                elif self.path == "/history":
                    self._json(list(panel.events))
                elif self.path == "/events":
                    self._stream()
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):  # noqa: N802
                if not self._host_ok():
                    return
                # only same-origin page requests: a JSON content type can't be sent
                # cross-site without a CORS preflight, which this server never answers
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    self._json({"error": "send application/json"}, 415)
                    return
                name = self.path.strip("/")
                try:
                    self._json(panel.act(name))
                except KeyError:
                    self._json({"error": f"unknown action {name}"}, 404)
                except Exception as e:
                    self._json({"error": str(e)}, 500)

            def _stream(self):
                q: queue.Queue = queue.Queue(maxsize=1000)
                with panel._lock:
                    panel._clients.append(q)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while True:
                        try:
                            ev = q.get(timeout=1.0)
                            msg = f"event: line\ndata: {json.dumps(ev)}\n\n"
                        except queue.Empty:
                            msg = f"event: state\ndata: {json.dumps(panel.state())}\n\n"
                        self.wfile.write(msg.encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    with panel._lock:
                        if q in panel._clients:
                            panel._clients.remove(q)

        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, name="panel", daemon=True).start()
        return self

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


def start_operator(driver, args, on_panic: Callable[[], None] | None = None,
                   extra_state: dict[str, Callable[[], Any]] | None = None):
    """Start the panel and the global kill-switch hotkey for a running agent.

    `on_panic` runs first on every panic (e.g. cut the voice off). Returns
    (panel or None, hotkey or None)."""
    from .hotkey import Hotkey

    panel = None
    if not getattr(args, "no_panel", False):
        panel = Panel(driver, port=getattr(args, "panel_port", DEFAULT_PORT))
        panel.extra_state.update(extra_state or {})

        def panic_action():
            if on_panic:
                on_panic()
            return driver.panic()
        panel.on_action["panic"] = panic_action
        try:
            panel.start()
            print(f"operator panel: {panel.url}", flush=True)
        except OSError as e:
            print(f"operator panel not started: {e}", flush=True)
            panel = None

    hotkey = None
    combo = getattr(args, "hotkey", "ctrl+alt+end")
    if combo and combo != "none":
        def on_hotkey():
            if on_panic:
                on_panic()
            result = driver.panic()
            print(f"kill switch ({combo}): {json.dumps(result)}", flush=True)
            if panel is not None:
                panel.event("warn", f"kill switch {combo}", result=result)
        hotkey = Hotkey(combo, on_hotkey).start()
        print(f"kill switch: {combo}" if hotkey.active else f"kill switch off: {hotkey.error}", flush=True)
    return panel, hotkey
