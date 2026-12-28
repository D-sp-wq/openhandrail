"""Freeze the desktop service with its same-origin console on the build host."""

import hashlib
import importlib.metadata
import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORK = ROOT / "build/shell"
CONSOLE = ROOT / "apps/console"
CHINESE_MODEL = "vosk-model-small-cn-0.22"
MODEL_SHA256 = "3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba"


def bundle_chinese_model(archive, notices):
    # Only bundle the known upstream model. No downloads or arbitrary local directories.
    with open(archive, "rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != MODEL_SHA256:
            raise SystemExit(f"Expected the original {CHINESE_MODEL}.zip from alphacephei.com")
        source.seek(0)
        with zipfile.ZipFile(source) as model:
            model.extractall(notices.parent)
    (notices / "vosk-chinese-model.txt").write_text(
        f"Alpha Cephei Inc. — {CHINESE_MODEL}\nhttps://alphacephei.com/vosk/models/{CHINESE_MODEL}.zip\n"
        "Unmodified Chinese speech recognition model. Apache License 2.0 (vosk-Apache-2.0.txt).\n",
        encoding="utf-8",
    )


def build():
    subprocess.run(["npm.cmd" if os.name == "nt" else "npm", "run", "build"], cwd=CONSOLE, check=True)
    WORK.mkdir(parents=True, exist_ok=True)
    optional = ["--collect-all", "vosk"] if os.environ.get("OPENHANDRAIL_BUILD_VOSK") == "1" else []
    archive = os.environ.get("OPENHANDRAIL_BUILD_CN_MODEL_ZIP")
    if archive and not optional:
        raise SystemExit("Set OPENHANDRAIL_BUILD_VOSK=1 to include the Chinese speech model.")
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
    if os.environ.get("OPENHANDRAIL_BUILD_VOSK") == "1":
        # The Windows Vosk wheel declares Apache-2.0 but omits its license file.
        shutil.copyfile(ROOT / "LICENSE", notices / "vosk-Apache-2.0.txt")
        if archive:
            bundle_chinese_model(archive, notices)
        for name in ("vosk", "cffi", "pycparser", "requests", "urllib3", "certifi",
                     "idna", "charset-normalizer", "srt", "tqdm", "websockets", "colorama"):
            dist = importlib.metadata.distribution(name)
            for entry in dist.files or ():
                if entry.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                    shutil.copyfile(dist.locate_file(entry), notices / f"{name}-{entry.name}")
            if name == "vosk":
                (notices / "vosk.txt").write_text(dist.read_text("METADATA"), encoding="utf-8")


if __name__ == "__main__":
    build()
