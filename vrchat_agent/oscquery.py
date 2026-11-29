"""Read live values from VRChat's OSCQuery server.

OSC only tells us about a parameter when it changes, so at startup we don't
know, say, whether the mic is muted. VRChat also runs an OSCQuery HTTP
server on a random port; its log line "Advertising Service ... of type
OSCQuery on <port>" names the port, and GET /<address> returns the current
value as JSON, e.g. {"FULL_PATH": "/avatar/parameters/MuteSelf",
"TYPE": "T", "VALUE": [false]}.
"""

from __future__ import annotations

import glob
import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

_PORT_RE = re.compile(r"of type OSCQuery on (\d+)")


def vrchat_log_dir() -> str:
    return os.path.join(os.path.expandvars(r"%USERPROFILE%"), "AppData", "LocalLow",
                        "VRChat", "VRChat")


def find_port(log_dir: str | None = None) -> int | None:
    """OSCQuery port from the newest VRChat log, or None."""
    logs = glob.glob(os.path.join(log_dir or vrchat_log_dir(), "output_log_*.txt"))
    if not logs:
        return None
    newest = max(logs, key=os.path.getmtime)
    try:
        with open(newest, encoding="utf-8", errors="ignore") as f:
            ports = _PORT_RE.findall(f.read())
    except OSError:
        return None
    return int(ports[-1]) if ports else None


class OscQuery:
    def __init__(self, port: int | None = None, host: str = "127.0.0.1", timeout: float = 2.0):
        self.host = host
        self.port = port if port is not None else find_port()
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return self.port is not None

    def node(self, address: str) -> dict | None:
        if self.port is None:
            return None
        url = f"http://{self.host}:{self.port}{address}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as r:
                return json.load(r)
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def value(self, address: str, default: Any = None) -> Any:
        node = self.node(address)
        if not node or not node.get("VALUE"):
            return default
        return node["VALUE"][0]

    def param(self, name: str, default: Any = None) -> Any:
        return self.value(f"/avatar/parameters/{name}", default)
