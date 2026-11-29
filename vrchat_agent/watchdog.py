"""A separate process that releases every input when the agent dies.

`release_all` runs on normal exit, Ctrl+C and console close, but a hard
kill (Task Manager, `taskkill /F`, a crash in native code) skips it and
can leave an axis held, so the avatar keeps walking. The watchdog waits on
the agent's process handle and sends the zeros itself when it ends.

    python -m vrchat_agent.watchdog <parent pid> [host] [port]
"""

from __future__ import annotations

import os
import subprocess
import sys

from .osc import VRCHAT_HOST, VRCHAT_IN_PORT, OscOut

SYNCHRONIZE = 0x00100000
INFINITE = 0xFFFFFFFF


def wait_for_exit(pid: int) -> None:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return  # already gone
        try:
            kernel32.WaitForSingleObject(handle, INFINITE)
        finally:
            kernel32.CloseHandle(handle)
    else:
        import time
        while True:
            try:
                os.kill(pid, 0)
            except OSError:
                return
            time.sleep(0.2)


def start(host: str = VRCHAT_HOST, port: int = VRCHAT_IN_PORT) -> subprocess.Popen:
    """Start a watchdog for the current process. It lives on its own (no
    console window, its own process group) so Ctrl+C here doesn't kill it
    before it can clean up."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    if getattr(sys, "frozen", False):   # the packaged .exe: it runs main() on --watchdog
        cmd = [sys.executable, "--watchdog"]
    else:
        cmd = [sys.executable, "-m", "vrchat_agent.watchdog"]
    return subprocess.Popen(
        [*cmd, str(os.getpid()), host, str(port)],
        creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, close_fds=True)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    pid = int(argv[0])
    host = argv[1] if len(argv) > 1 else VRCHAT_HOST
    port = int(argv[2]) if len(argv) > 2 else VRCHAT_IN_PORT
    wait_for_exit(pid)
    OscOut(host, port).release_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
