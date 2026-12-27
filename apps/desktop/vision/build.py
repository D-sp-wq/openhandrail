"""Compile against Windows' own .NET Framework and WinRT metadata."""
import os
import subprocess
from pathlib import Path


def build(output: Path):
    windows = Path(os.environ["SystemRoot"])
    framework = windows / "Microsoft.NET/Framework64/v4.0.30319"
    output.parent.mkdir(parents=True, exist_ok=True)
    references = [framework / (name + ".dll") for name in
                   ("System.Runtime", "System.Runtime.WindowsRuntime", "System.Web.Extensions", "System.Windows.Forms",
                   "System.Drawing", "System.Collections", "System.Threading.Tasks", "System.IO")]
    references.extend(windows / ("System32/WinMetadata/Windows." + name + ".winmd")
                      for name in ("Foundation", "Globalization", "Storage", "Graphics", "Media"))
    subprocess.run([framework / "csc.exe", "/nologo", "/optimize+", "/target:exe", "/platform:x64",
                    f"/out:{output}", *[f"/r:{item}" for item in references],
                    Path(__file__).with_name("WindowVision.cs"), Path(__file__).with_name("DesktopStream.cs")], check=True)


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[3] / "build/vision/WindowVision.exe")
