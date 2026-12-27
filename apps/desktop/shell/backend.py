"""Sandbox by default. The parent owns stdin for the lifetime of the desktop."""

import ctypes
import json
import os
import sys
import threading
from pathlib import Path

from handrail.cli import default_data_dir, default_web_dir
from handrail.drivers.capsule_input import CapsuleInputDriver
from handrail.drivers.windows_input import SYSTEM_APPS
from handrail.hotkey import EmergencyHotkey, GlobalHotkey, SummonHotkey, hotkey_supported
from handrail.runtime import ControlPlane
from handrail.server import make_server
from handrail.storage import Repository
from handrail.voice import VoiceInputService

_output = threading.Lock()


def emit(event: str) -> None:
    with _output:
        print(event, flush=True)


def push_to_talk(stopping: threading.Event) -> None:
    # RegisterHotKey has no key-up event. Check only this chord, only while held.
    pressed = ctypes.windll.user32.GetAsyncKeyState
    keys = (0x11, 0x12, ord("V"))
    if not all(pressed(key) & 0x8000 for key in keys):
        return
    emit("talk-start")
    try:
        while all(pressed(key) & 0x8000 for key in keys) and not stopping.wait(0.03):
            pass
    finally:
        emit("talk-end")


def main() -> None:
    web = default_web_dir()
    if not (web / "index.html").is_file():
        raise SystemExit("Build the console before launching the desktop shell.")
    apps = os.environ.get("OPENHANDRAIL_CAPSULE_APPS", "")
    driver = None
    if apps:
        aliases = tuple(apps.split(","))
        if sys.platform != "win32" or not set(aliases) <= SYSTEM_APPS.keys():
            raise SystemExit("Unsupported desktop authorization")
        driver = CapsuleInputDriver(allowed_apps=aliases, show_border=lambda rect: emit(json.dumps({"border": rect})))
    repo = Repository(default_data_dir() / ("controlled.db" if driver else "desktop.db"))
    plane = ControlPlane(repo, driver=driver)
    server = None
    listener = None
    talk = None
    stopping = threading.Event()
    try:
        model = os.environ.get("OPENHANDRAIL_DESKTOP_VOICE_MODEL")
        if model:
            language = "en-US" if os.environ.get("OPENHANDRAIL_DESKTOP_LANGUAGE") == "en-US" else "zh-CN"
            plane.voice = VoiceInputService(enabled=True, model=Path(model), language=language)
        server = make_server(plane, port=0, web_dir=web, quiet=True)
        if hotkey_supported():
            stop = EmergencyHotkey(on_trigger=plane.emergency_stop)
            summon = SummonHotkey(on_trigger=lambda: emit("summon"))
            plane.attach_emergency_hotkey(stop)
            plane.attach_summon_hotkey(summon)
            stop.start()
            summon.start()
            if plane.voice.ready and os.environ.get("OPENHANDRAIL_DESKTOP_PTT") == "1":
                talk = GlobalHotkey("ctrl+alt+v", lambda: push_to_talk(stopping),
                                    label="按住说话", hotkey_id=0x4A55, thread_name="handrail-ptt")
                talk.start()
        listener = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        listener.start()
        emit(json.dumps({"port": server.server_port, "voice": plane.voice.ready,
                         "ptt": bool(talk and talk.status()["enabled"])}))
        # EOF (including a crashed parent) or any input means shutdown. No command interpreter.
        sys.stdin.buffer.read(1)
    finally:
        stopping.set()
        if talk:
            talk.stop()
        if server is not None:
            if listener is not None and listener.is_alive():
                server.shutdown()
                listener.join()
            server.server_close()
        plane.shutdown()
        repo.close()


if __name__ == "__main__":
    main()
