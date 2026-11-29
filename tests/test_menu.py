"""The menu window, driven without showing it, against a fake VRChat."""

import sys
import time

import pytest

tk = pytest.importorskip("tkinter")

from vrchat_agent.app import AgentApp  # noqa: E402
from vrchat_agent.osc import OscIn  # noqa: E402

from .fake import FakeVRChat  # noqa: E402


@pytest.fixture(scope="module")
def tk_root():
    # one Tk per process: starting Tk again and again can fail to find its Tcl library
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display for Tk: {e}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def menu(tk_root):
    from vrchat_agent.gui import Menu

    probe = OscIn(port=0)
    listen_port = probe.port
    probe.stop()
    fake = FakeVRChat(reply_port=listen_port)
    win = tk.Toplevel(tk_root)
    win.withdraw()
    app = AgentApp(port=fake.port, listen_port=listen_port, hotkey="none", use_watchdog=False)
    m = Menu(win, app)

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            tk_root.update()
            time.sleep(0.02)

    yield m, fake, pump
    m.close()
    fake.stop()


def transcript(m):
    return m.text.get("1.0", "end")


def test_buttons_move_and_report(menu):
    m, fake, pump = menu
    pump(0.3)
    m.dist.set(1.5)
    m._go("go")
    pump(1.5)
    m._go("left")
    pump(1.5)
    m.app.command("turn 90")
    pump(1.5)
    text = transcript(m)
    assert "walk forward 1.5 m" in text and '"blocked": false' in text
    assert "strafe left 1.5 m" in text
    assert "turn 90" in text


def test_bad_command_and_panic(menu):
    m, fake, pump = menu
    m.cmd_var.set("go two")
    m._run_cmd()
    m.app.panic()
    pump(0.5)
    text = transcript(m)
    assert "go: needs a number" in text and "PANIC" in text
    assert [a for _, a in fake.inbox.history["/input/Voice"]][-1] == (0,)


@pytest.mark.skipif(sys.platform != "win32", reason="status reads Windows processes")
def test_status_labels(menu):
    m, fake, pump = menu
    pump(1.0)
    m._show_status()
    assert m.status_vars["mic"].get() == "closed"
    assert m.status_vars["loop"].get() == "off"
