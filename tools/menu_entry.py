"""Entry point of the packaged vrchat-agent.exe.

The .exe is the menu window, with two hidden modes:

- `vrchat-agent.exe --watchdog <pid> <host> <port>`: the watchdog for another
  copy of itself (a frozen app can't run `python -m`).
- `vrchat-agent.exe --selftest <report.json>`: load every heavy part (speech
  models, VRChat audio capture, the voice cable) without opening a window,
  write what worked, and exit. Used to check a build.
"""

import json
import sys
import time
import traceback


def selftest(report_path: str) -> int:
    results = {}

    def check(name, fn):
        t0 = time.monotonic()
        try:
            results[name] = {"ok": True, "detail": fn(), "s": round(time.monotonic() - t0, 2)}
        except Exception as e:
            results[name] = {"ok": False, "error": f"{type(e).__name__}: {e}",
                             "trace": traceback.format_exc()[-800:]}

    def tts():
        from vrchat_agent.speech import load_voice
        voice, warning = load_voice()
        x, rate = voice.synth("Self test.")
        return {"voice": voice.spec, "seconds": round(len(x) / rate, 2), "warning": warning}

    def stt():
        import numpy as np
        from vrchat_agent.speech import Transcriber
        t = Transcriber(lambda *a: None)
        return {"silence": t.transcribe(np.zeros(16000, np.float32))}

    def capture():
        from vrchat_agent.procloop import ProcessCapture, find_pid
        pid = find_pid()
        if pid is None:
            return "VRChat not running: skipped"
        with ProcessCapture(pid) as cap:
            time.sleep(1.0)
            return {"seconds_captured": round(len(cap.read()) / 48000, 2)}

    def cable():
        from vrchat_agent.mouth import find_cable
        c = find_cable()
        return c.name if c else None

    def page():
        from pathlib import Path
        import vrchat_agent
        web = Path(vrchat_agent.__file__).with_name("web")
        return sorted(p.name for p in web.iterdir())

    check("files", page)
    check("tts", tts)
    check("stt", stt)
    check("capture", capture)
    check("cable", cable)
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    return 0 if all(r["ok"] for r in results.values()) else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--watchdog":
        from vrchat_agent.watchdog import main as watchdog_main

        sys.exit(watchdog_main(sys.argv[2:]))
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    from vrchat_agent.gui import main

    main()
