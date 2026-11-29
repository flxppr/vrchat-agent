"""The watchdog releases inputs after a hard kill (no VRChat needed)."""

import subprocess
import sys
import textwrap

from vrchat_agent.osc import OscIn

from .helpers import wait_for


def test_watchdog_releases_after_hard_kill():
    sink = OscIn(port=0).start()
    child = textwrap.dedent(f"""
        import time
        from vrchat_agent import watchdog
        from vrchat_agent.osc import OscOut
        watchdog.start(port={sink.port})
        OscOut(port={sink.port}).axis("Vertical", 1.0)
        time.sleep(60)
    """)
    proc = subprocess.Popen([sys.executable, "-c", child])
    try:
        assert wait_for(lambda: sink.latest.get("/input/Vertical", (0, ()))[1] == (1.0,), 10)
        proc.kill()  # TerminateProcess on Windows: no atexit, no handlers
        assert wait_for(lambda: sink.latest["/input/Vertical"][1] == (0.0,), 5)
    finally:
        proc.kill()
        sink.stop()
