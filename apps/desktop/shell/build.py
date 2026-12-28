"""Freeze the desktop service with its same-origin console on the build host."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORK = ROOT / "build/shell"
CONSOLE = ROOT / "apps/console"


def build():
    subprocess.run(["npm.cmd" if os.name == "nt" else "npm", "run", "build"], cwd=CONSOLE, check=True)
    WORK.mkdir(parents=True, exist_ok=True)
    optional = ["--collect-all", "vosk"] if os.environ.get("OPENHANDRAIL_BUILD_VOSK") == "1" else []
    if optional and importlib.util.find_spec("vosk") is None:
        raise SystemExit("Install vosk in this build environment before requesting OPENHANDRAIL_BUILD_VOSK.")
    if os.name == "nt":
        subprocess.run([sys.executable, ROOT / "apps/desktop/vision/build.py"], check=True, cwd=ROOT)
        optional.extend(["--add-binary", f"{ROOT / 'build/vision/WindowVision.exe'}:."])
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--name", "handrail-service",
        "--specpath", WORK, "--workpath", WORK / "work", "--distpath", WORK, "--paths", ROOT / "src",
        "--add-data", f"{CONSOLE / 'dist'}:console", *optional, Path(__file__).with_name("backend.py"),
    ], check=True, cwd=ROOT)
    notices = WORK / "handrail-service/licenses"
    notices.mkdir(exist_ok=True)
    for package in ("core", "utils"):
        shutil.copyfile(Path(__file__).parent / "node_modules" / "@floating-ui" / package / "LICENSE",
                        notices / f"floating-ui-{package}.txt")
    for package in ("react", "react-dom", "scheduler", "lucide-react", "qrcode.react", "tailwindcss"):
        shutil.copyfile(CONSOLE / "node_modules" / package / "LICENSE", notices / f"{package}.txt")
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.exists():
        shutil.copyfile(python_license, notices / "python.txt")


if __name__ == "__main__":
    build()
