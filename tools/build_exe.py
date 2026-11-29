"""Build the menu as dist\\vrchat-agent\\vrchat-agent.exe with PyInstaller.

    .venv\\Scripts\\python tools\\build_exe.py

A folder build (one .exe next to its libraries) starts fast; a one-file
build would unpack ~300 MB of speech libraries on every start. The speech
models themselves aren't bundled: they download once on first use (or are
reused from gmod-agent), into %LOCALAPPDATA%\\vrchat-agent\\models.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    icon = ROOT / "vrchat_agent" / "web" / "icon.ico"
    if not icon.exists():
        subprocess.run([sys.executable, str(ROOT / "tools" / "make_icon.py"), str(icon)], check=True)
    args = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", "vrchat-agent",
        "--icon", str(icon),
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        "--add-data", f"{ROOT / 'vrchat_agent' / 'web'}{';' if sys.platform == 'win32' else ':'}vrchat_agent/web",
        "--collect-all", "sherpa_onnx",
        "--collect-data", "soundcard",
        "--hidden-import", "comtypes.stream",
        str(ROOT / "tools" / "menu_entry.py"),
    ]
    print(" ".join(args), flush=True)
    result = subprocess.run(args, cwd=ROOT)
    if result.returncode == 0:
        print(f"\nbuilt {ROOT / 'dist' / 'vrchat-agent' / 'vrchat-agent.exe'}")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
