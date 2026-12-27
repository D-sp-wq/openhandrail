"""Opt-in. Exercise real UIA/SendInput against two disposable processes only."""
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from handrail.drivers.windows_apps import registrations
from handrail.drivers.windows_input import Win32InputBackend
from handrail.drivers.windows_input_driver import WindowsInputDriver
from handrail.drivers.windows_vision import WindowVision
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from tests.win32_input_fixture import InputFixtureWindow


@contextmanager
def native_plane(folder):
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
    names = {"palette": "handrailpalette.exe", "writer": "handrailwriter.exe"}
    for name in names.values():
        subprocess.run([framework / "csc.exe", "/nologo", "/target:winexe", "/r:System.Drawing.dll",
                        "/r:System.Windows.Forms.dll", f"/out:{folder / name}",
                        Path(__file__).with_name("WindowFixture.cs")], check=True)
    children = []

    class Backend(Win32InputBackend):
        def send_unicode(self, unit):
            assert children and self.foreground()["pid"] == children[-1].pid
            return super().send_unicode(unit)

    apps = registrations([f"{alias}={folder / name}" for alias, name in names.items()], [])

    def tracked(activate):
        def launch(cancel):
            proc = activate(cancel)
            children.append(proc)
            return proc
        return launch

    for program in apps.values():
        program.activate = tracked(program.activate)
    driver = WindowsInputDriver(backend=Backend(), registered=apps)
    plane = ControlPlane(Repository(":memory:"), driver=driver)
    plane.vision = WindowVision([names["writer"]], ["0,95,8192,8192"])
    source = InputFixtureWindow().start()
    try:
        assert source.bring_to_front()
        from handrail.domain import AppError
        try:
            WindowVision([Path(sys.executable).name]).capture()
        except AppError as error:
            assert error.code == "CAPTURE_PRIVATE", error.code
        else:
            raise AssertionError("Window with password field was not blocked")
        yield plane
    finally:
        source.close()
        for proc in children:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=5)
