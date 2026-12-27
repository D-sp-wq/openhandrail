"""Build the portable browser console and signed-message gateway on the host OS."""

import os
import platform
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "dist"
WORK = ROOT / "build" / "desktop"
SUFFIX = ".exe" if os.name == "nt" else ""


def run():
    WORK.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(exist_ok=True)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm, "run", "build"], cwd=ROOT / "apps/console", check=True)
    gateway = OUT / ("handrail-gateway" + SUFFIX)
    relay = OUT / ("handrail-relay" + SUFFIX)
    subprocess.run(["go", "build", "-trimpath", "-ldflags=-s -w", "-o", relay, "./cmd/relay"],
                   cwd=ROOT / "services/realtime-gateway", check=True)
    subprocess.run(["go", "build", "-trimpath", "-ldflags=-s -w", "-o", gateway, "."],
                   cwd=ROOT / "services/realtime-gateway", check=True)
    native = []
    if os.name == "nt":
        from vision.build import build
        helper = ROOT / "build/vision/WindowVision.exe"
        build(helper)
        native = ["--add-binary", f"{helper}:."]
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--name", "OpenHandrail",
        "--specpath", WORK, "--workpath", WORK, "--distpath", OUT, "--paths", ROOT / "src",
        "--add-data", f"{ROOT / 'apps/console/dist'}:console", *native, ROOT / "apps/desktop/launcher.py",
    ], check=True, cwd=ROOT)
    binary = OUT / ("OpenHandrail" + SUFFIX)
    subprocess.run([binary, "--version"], check=True)
    archive = OUT / f"OpenHandrail-preview-{platform.system()}-{platform.machine()}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for file in (binary, gateway, relay, ROOT / "LICENSE", ROOT / "docs/MOBILE.md"):
            bundle.write(file, file.name)
        goroot = Path(subprocess.check_output(["go", "env", "GOROOT"], text=True).strip())
        bundle.write(goroot / "LICENSE", "licenses/go.txt")
        python_license = Path(sys.base_prefix) / "LICENSE.txt"
        if python_license.exists():
            bundle.write(python_license, "licenses/python.txt")
        for package in ("react", "react-dom", "scheduler", "lucide-react", "qrcode.react", "tailwindcss"):
            notice = ROOT / "apps/console/node_modules" / package / "LICENSE"
            bundle.write(notice, "licenses/" + package + ".txt")
    print(archive)


if __name__ == "__main__":
    run()
