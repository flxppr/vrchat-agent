"""A fake VRChat on loopback ports for tests."""

import math
import threading
import time

from pythonosc.udp_client import SimpleUDPClient

from vrchat_agent.osc import OscIn


class FakeVRChat:
    """Receives our input on its own port and answers like VRChat would, at
    60 Hz and only when a value changes:

    - LookHorizontal v  -> AngularY = v * deg_per_s
    - Vertical/Horizontal -> VelocityZ/VelocityX = axis * walk speed
      (run speed while Run is held), and VelocityMagnitude; after release
      it brakes at 9.6 m/s^2, like VRChat
    - `wall_after` metres of walking -> velocity drops to 0 (blocked)
    - a Voice press (0 -> 1) toggles MuteSelf, like VRChat's toggle mode
    """

    def __init__(self, reply_port: int, deg_per_s: float = 120.0, walk: float = 3.0,
                 run: float = 4.0, wall_after: float | None = None, muted: bool = False):
        self.inbox = OscIn(port=0).start()
        self.port = self.inbox.port
        self.reply = SimpleUDPClient("127.0.0.1", reply_port)
        self.deg_per_s = deg_per_s
        self.walk, self.run = walk, run
        self.wall_after = wall_after
        self.walked = 0.0
        self.muted = muted
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _in(self, name, default=0.0):
        entry = self.inbox.latest.get(f"/input/{name}")
        return entry[1][0] if entry else default

    def _send(self, last, name, value):
        if last.get(name) != value:
            self.reply.send_message(f"/avatar/parameters/{name}", float(value))
            last[name] = value

    def _loop(self):
        last = {}
        dt = 1 / 60
        voice_was = 0
        vx_now = vz_now = 0.0
        self.reply.send_message("/avatar/parameters/MuteSelf", self.muted)
        while not self._stop.is_set():
            voice = self._in("Voice", 0)
            if voice and not voice_was:
                self.muted = not self.muted
                self.reply.send_message("/avatar/parameters/MuteSelf", self.muted)
            voice_was = voice
            self._send(last, "AngularY", self._in("LookHorizontal") * self.deg_per_s)
            speed = self.run if self._in("Run", 0) else self.walk
            vz = self._in("Vertical") * speed
            vx = self._in("Horizontal") * speed
            # speed up at once, brake at 9.6 m/s^2
            cmd, now_speed = math.hypot(vx, vz), math.hypot(vx_now, vz_now)
            if cmd < now_speed:
                keep = max(0.0, now_speed - 9.6 * dt) / now_speed
                vx, vz = vx_now * keep, vz_now * keep
            vx_now, vz_now = vx, vz
            if self.wall_after is not None and self.walked >= self.wall_after:
                vx = vz = 0.0
            self.walked += math.hypot(vx, vz) * dt
            self._send(last, "VelocityZ", vz)
            self._send(last, "VelocityX", vx)
            self._send(last, "VelocityMagnitude", math.hypot(vx, vz))
            time.sleep(dt)

    def stop(self):
        self._stop.set()
        self._thread.join()
        self.inbox.stop()
