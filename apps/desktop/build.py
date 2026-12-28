"""构建 OpenHandrail 原生桌面产物（三平台流水线，见 docs/adr/0033）。

用法::

    python apps/desktop/build.py --help
    python apps/desktop/build.py --target win                # 现有便携 zip（PyInstaller）
    python apps/desktop/build.py --target win --sign --out dist
    python apps/desktop/build.py --target mac --sign --notarize --out dist
    python apps/desktop/build.py --target linux --out dist

设计要点：
- Windows 沿用现有便携 zip（PyInstaller）构建；NSIS 安装包仍由
  ``npm run package``（electron-builder）产出，本脚本不改其行为。
- macOS（app bundle/dmg）与 Linux（AppImage/deb）为骨架：仅在目标平台且
  工具链就绪时构建；非目标平台或缺少工具链时明确报错/跳过，绝不假装成功。
- 签名（Windows ``signtool`` / macOS ``codesign``）与公证（``notarytool``）
  为可选步骤：缺少证书/身份/工具时如实标注 ``signed=false``/``notarized=false``
  并继续预览构建，不阻断。
- 输出 ``ReleaseArtifact`` 清单（``release-manifest.json``）与 sha256sum 兼容的
  ``SHA256SUMS``，未签名/未公证如实标注；复用 ``scripts/checksums.py``。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "dist"
WORK = ROOT / "build" / "desktop"
SUFFIX = ".exe" if os.name == "nt" else ""
TARGETS = ("win", "mac", "linux")


def _load_checksums():
    path = ROOT / "scripts" / "checksums.py"
    spec = importlib.util.spec_from_file_location("handrail_build_checksums", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checksums = _load_checksums()


class BuildError(RuntimeError):
    """构建无法继续（非目标平台、缺工具链、未产出产物）——绝不假装成功。"""


def project_version() -> str:
    try:
        package = ROOT / "apps" / "desktop" / "shell" / "package.json"
        return json.loads(package.read_text(encoding="utf-8")).get("version") or "0.0.0"
    except (OSError, ValueError):
        return "0.0.0"


def default_target() -> str:
    return {"Windows": "win", "Darwin": "mac", "Linux": "linux"}.get(platform.system(), "win")


@dataclass
class ReleaseArtifact:
    """发布产物清单模型（见 design.md §2.3.2）：未签名/未公证如实标注。"""

    platform: str
    version: str
    signed: bool
    notarized: bool
    checksum: str
    artifact_path: str
    target: str = ""
    method: str = ""
    signature_path: str | None = None
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "platform": self.platform,
            "version": self.version,
            "signed": self.signed,
            "notarized": self.notarized,
            "checksum": self.checksum,
            "artifact_path": self.artifact_path,
            "target": self.target,
            "method": self.method,
            "signature_path": self.signature_path,
            "notes": self.notes,
        }


# ----------------------------------------------------------------- Windows
def build_windows(out_dir, *, runner=subprocess.run) -> ReleaseArtifact:
    """沿用现有便携 zip（PyInstaller）构建；NSIS 安装包由 `npm run package` 产出。"""

    out = Path(out_dir)
    WORK.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    runner([npm, "run", "build"], cwd=ROOT / "apps/console", check=True)
    gateway = out / ("handrail-gateway" + SUFFIX)
    relay = out / ("handrail-relay" + SUFFIX)
    runner(["go", "build", "-trimpath", "-ldflags=-s -w", "-o", str(relay), "./cmd/relay"],
           cwd=ROOT / "services/realtime-gateway", check=True)
    runner(["go", "build", "-trimpath", "-ldflags=-s -w", "-o", str(gateway), "."],
           cwd=ROOT / "services/realtime-gateway", check=True)
    native = []
    if os.name == "nt":
        from vision.build import build
        helper = ROOT / "build/vision/WindowVision.exe"
        build(helper)
        native = ["--add-binary", f"{helper}:."]
    runner([
        sys.executable, "-m", "PyInstaller", "--onefile", "--name", "OpenHandrail",
        "--specpath", str(WORK), "--workpath", str(WORK), "--distpath", str(out), "--paths", str(ROOT / "src"),
        "--add-data", f"{ROOT / 'apps/console/dist'}:console", *native, str(ROOT / "apps/desktop/launcher.py"),
    ], check=True, cwd=ROOT)
    binary = out / ("OpenHandrail" + SUFFIX)
    runner([str(binary), "--version"], check=True)
    archive = out / f"OpenHandrail-preview-{platform.system()}-{platform.machine()}.zip"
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
    return ReleaseArtifact(
        platform="win", version=project_version(), signed=False, notarized=False,
        checksum="", artifact_path=str(archive), target="win", method="portable-zip",
    )


# ----------------------------------------------------------------- macOS / Linux
def _electron_builder(target_flag: str, out_dir, *, runner=subprocess.run):
    shell = ROOT / "apps" / "desktop" / "shell"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    runner([npm, "exec", "--", "electron-builder", target_flag, "--publish", "never"],
           cwd=shell, check=True)
    return out


def _find_artifact(out_dir, suffixes: tuple[str, ...]):
    out = Path(out_dir)
    for base in (out, out / "desktop", ROOT / "dist" / "desktop"):
        if not base.is_dir():
            continue
        matches = sorted(p for p in base.iterdir() if p.is_file() and p.suffix.lower() in suffixes)
        if matches:
            return max(matches, key=lambda p: p.stat().st_mtime)
    return None


def build_macos(out_dir, *, runner=subprocess.run) -> ReleaseArtifact:
    if platform.system() != "Darwin":
        raise BuildError(
            f"macOS 产物只能在 macOS 目标平台构建（当前 {platform.system()}）；本次未生成，未假装成功。"
            "请在具备 Xcode + electron-builder 的 macOS 上运行 --target mac。"
        )
    out = _electron_builder("--mac", out_dir, runner=runner)
    artifact = _find_artifact(out, (".dmg", ".app", ".zip"))
    if artifact is None:
        raise BuildError("electron-builder 未产出 macOS 产物（.dmg/.app）；未假装成功，请检查工具链。")
    return ReleaseArtifact(
        platform="mac", version=project_version(), signed=False, notarized=False,
        checksum="", artifact_path=str(artifact), target="mac", method="electron-builder-dmg",
    )


def build_linux(out_dir, *, runner=subprocess.run) -> ReleaseArtifact:
    if platform.system() != "Linux":
        raise BuildError(
            f"Linux 产物只能在 Linux 目标平台构建（当前 {platform.system()}）；本次未生成，未假装成功。"
            "请在具备 electron-builder 的 Linux 上运行 --target linux。"
        )
    out = _electron_builder("--linux", out_dir, runner=runner)
    artifact = _find_artifact(out, (".appimage", ".deb", ".zip"))
    if artifact is None:
        raise BuildError("electron-builder 未产出 Linux 产物（AppImage/deb）；未假装成功，请检查工具链。")
    return ReleaseArtifact(
        platform="linux", version=project_version(), signed=False, notarized=False,
        checksum="", artifact_path=str(artifact), target="linux", method="electron-builder-appimage",
    )


# ----------------------------------------------------------------- 签名 / 公证（可选）
def sign_windows(artifact, *, env=None, which=shutil.which, runner=subprocess.run) -> tuple[bool, str]:
    env = os.environ if env is None else env
    tool = which("signtool")
    if not tool:
        return False, "未找到 signtool，未签名（signed=false，不阻断预览构建）"
    cert = env.get("OPENHANDRAIL_WIN_CERT")
    if not cert or not Path(cert).is_file():
        return False, "未配置有效 OPENHANDRAIL_WIN_CERT 证书，未签名（signed=false）"
    command = [tool, "sign", "/fd", "sha256", "/f", cert]
    password = env.get("OPENHANDRAIL_WIN_CERT_PASSWORD")
    if password:
        command += ["/p", password]
    command.append(str(artifact))
    result = runner(command, check=False)
    if getattr(result, "returncode", 1) == 0:
        return True, "已用 signtool 签名"
    return False, "signtool 签名失败，未签名（signed=false）"


def sign_macos(artifact, *, env=None, which=shutil.which, runner=subprocess.run) -> tuple[bool, str]:
    env = os.environ if env is None else env
    tool = which("codesign")
    if not tool:
        return False, "未找到 codesign，未签名（signed=false）"
    identity = env.get("OPENHANDRAIL_MAC_IDENTITY")
    if not identity:
        return False, "未配置 OPENHANDRAIL_MAC_IDENTITY，未签名（signed=false）"
    result = runner([tool, "--force", "--options", "runtime", "--sign", identity, str(artifact)], check=False)
    if getattr(result, "returncode", 1) == 0:
        return True, "已用 codesign 签名"
    return False, "codesign 签名失败，未签名（signed=false）"


def notarize_macos(artifact, *, env=None, which=shutil.which, runner=subprocess.run) -> tuple[bool, str]:
    env = os.environ if env is None else env
    tool = which("xcrun")
    if not tool:
        return False, "未找到 xcrun/notarytool，未公证（notarized=false）"
    profile = env.get("OPENHANDRAIL_NOTARY_PROFILE")
    if not profile:
        return False, "未配置 OPENHANDRAIL_NOTARY_PROFILE，未公证（notarized=false）"
    result = runner([tool, "notarytool", "submit", str(artifact), "--keychain-profile", profile, "--wait"], check=False)
    if getattr(result, "returncode", 1) == 0:
        return True, "已提交公证（notarytool）"
    return False, "notarytool 公证失败，未公证（notarized=false）"


def apply_signing(artifact: ReleaseArtifact, *, sign: bool, notarize: bool,
                  env=None, which=shutil.which, runner=subprocess.run) -> ReleaseArtifact:
    notes = [artifact.notes] if artifact.notes else []
    if sign:
        if artifact.target == "win":
            ok, note = sign_windows(artifact.artifact_path, env=env, which=which, runner=runner)
        elif artifact.target == "mac":
            ok, note = sign_macos(artifact.artifact_path, env=env, which=which, runner=runner)
        else:
            ok, note = False, "Linux 目标无内置签名步骤（如需请用 gpg/AppImage 工具另行签名），如实标注 signed=false"
        artifact.signed = ok
        notes.append(note)
    if notarize:
        if artifact.target == "mac":
            ok, note = notarize_macos(artifact.artifact_path, env=env, which=which, runner=runner)
            artifact.notarized = ok
            notes.append(note)
        else:
            notes.append("公证仅适用于 macOS，本次忽略（notarized=false）")
    artifact.notes = "；".join(n for n in notes if n)
    return artifact


# ----------------------------------------------------------------- 清单
def write_release_manifest(artifacts, out_dir, *, version: str | None = None) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    sums = []
    for artifact in artifacts:
        path = Path(artifact.artifact_path)
        if path.is_file():
            artifact.checksum = checksums.sha256_of(path)
            sums.append(f"{artifact.checksum}  {path.name}")
        entries.append(artifact.to_dict())
    manifest = {
        "schema": "handrail.release_manifest/v1",
        "version": version or (artifacts[0].version if artifacts else project_version()),
        "artifacts": entries,
    }
    (out / "release-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "SHA256SUMS").write_text("\n".join(sums) + ("\n" if sums else ""), encoding="utf-8")
    return manifest


# ----------------------------------------------------------------- 入口
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="构建 OpenHandrail 原生桌面产物（三平台流水线，签名/公证可选）")
    parser.add_argument("--target", choices=TARGETS, default=default_target(),
                        help="目标平台（默认当前平台）")
    parser.add_argument("--sign", action="store_true",
                        help="对产物进行代码签名（缺证书时如实标注 signed=false，不阻断）")
    parser.add_argument("--notarize", action="store_true",
                        help="对 macOS 产物进行公证（仅 --target mac）")
    parser.add_argument("--out", type=Path, default=OUT,
                        help="产物输出目录（默认 dist）")
    return parser.parse_args(argv)


def run(*, target: str, sign: bool, notarize: bool, out) -> int:
    out = Path(out)
    try:
        if target == "win":
            artifact = build_windows(out)
        elif target == "mac":
            artifact = build_macos(out)
        elif target == "linux":
            artifact = build_linux(out)
        else:  # pragma: no cover - argparse 已限制
            raise BuildError(f"未知目标平台：{target}")
    except BuildError as exc:
        print(f"构建未完成：{exc}", file=sys.stderr)
        return 2
    except (subprocess.CalledProcessError, FileNotFoundError, OSError) as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        return 2
    apply_signing(artifact, sign=sign, notarize=notarize)
    write_release_manifest([artifact], out)
    print(f"目标平台：{target}  版本：{artifact.version}")
    print(f"产物：{artifact.artifact_path}")
    print(f"签名：signed={artifact.signed}  公证：notarized={artifact.notarized}")
    if artifact.notes:
        print(f"说明：{artifact.notes}")
    print(f"清单：{out / 'release-manifest.json'}  {out / 'SHA256SUMS'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return run(target=args.target, sign=args.sign, notarize=args.notarize, out=args.out)


if __name__ == "__main__":
    raise SystemExit(main())
