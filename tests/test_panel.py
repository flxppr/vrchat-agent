"""Operator panel (no VRChat needed)."""

import http.client
import json
import threading
import time

import pytest

from vrchat_agent.driver import Driver
from vrchat_agent.osc import OscIn, OscOut
from vrchat_agent.panel import Panel

from .helpers import wait_for


@pytest.fixture
def running_panel():
    sink = OscIn(port=0).start()
    driver = Driver(OscOut(port=sink.port), None, None)
    panel = Panel(driver, port=0).start()
    yield panel, driver, sink
    panel.stop()
    driver.close()
    sink.stop()


def request(panel, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", panel.port, timeout=5)
    conn.request(method, path, body=body, headers=headers or {})
    r = conn.getresponse()
    data = r.read()
    conn.close()
    return r.status, data


def test_page_state_and_history(running_panel):
    panel, driver, _ = running_panel
    status, body = request(panel, "GET", "/")
    assert status == 200 and b"<title>vrchat-agent panel</title>" in body
    panel.event("heard", "hello")
    status, body = request(panel, "GET", "/history")
    assert status == 200 and json.loads(body)[-1]["text"] == "hello"
    status, body = request(panel, "GET", "/state")
    state = json.loads(body)
    assert state["mic_mode"] == "ptt" and state["ptt_held"] is False


def test_panic_needs_json_and_runs(running_panel):
    panel, driver, sink = running_panel
    status, _ = request(panel, "POST", "/panic", body="x", headers={"Content-Type": "text/plain"})
    assert status == 415   # what a cross-site form could send
    status, body = request(panel, "POST", "/panic", body="{}", headers={"Content-Type": "application/json"})
    assert status == 200 and json.loads(body)["mute"] == "push-to-talk released"
    assert wait_for(lambda: sink.latest.get("/input/Voice", (0, ()))[1] == (0,))


def test_other_host_refused(running_panel):
    panel, _, _ = running_panel
    status, _ = request(panel, "GET", "/state", headers={"Host": "evil.example:8770"})
    assert status == 403


def test_events_stream(running_panel):
    panel, _, _ = running_panel
    got = []

    def listen():
        conn = http.client.HTTPConnection("127.0.0.1", panel.port, timeout=5)
        conn.request("GET", "/events")
        r = conn.getresponse()
        while len(got) < 1:
            line = r.fp.readline().decode()
            if line.startswith("data:") and '"heard"' in line:
                got.append(json.loads(line[5:]))
        conn.close()

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    time.sleep(0.3)
    panel.event("heard", "streamed line")
    t.join(5)
    assert got and got[0]["text"] == "streamed line"
