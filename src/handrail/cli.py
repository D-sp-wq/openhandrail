"""Command line entry point for OpenHandrail."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path

from . import __version__
from .drivers.base import DesktopDriver
from .drivers.sandbox import SandboxDriver
from .drivers.windows_probe import WindowsProbeDriver, probe_supported
from .drivers.windows_input_driver import WindowsInputDriver, input_supported
from .drivers.windows_uia_driver import WindowsUiaObserverDriver, uia_supported
from .runtime import ControlPlane
from .server import make_server, serve_forever
from .storage import Repository
from .vault import default_credential_vault

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def default_data_dir() -> Path:
    override = os.environ.get("OPENHANDRAIL_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "OpenHandrail"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "OpenHandrail"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "openhandrail"


def default_web_dir() -> Path:
    return PROJECT_ROOT / "apps" / "console" / "dist"


def build_driver(name: str) -> DesktopDriver:
    """Resolve an explicit driver name; never silently falls back."""

    if name == "sandbox":
        return SandboxDriver()
    if name == "windows-probe":
        if not probe_supported():
            raise ValueError("windows-probe 驱动仅在 Windows 上可用。")
        return WindowsProbeDriver()
    if name == "windows-uia":
        if not uia_supported():
            raise ValueError("windows-uia 驱动仅在 Windows 上可用。")
        return WindowsUiaObserverDriver()
    if name == "windows-input":
        if not input_supported():
            raise ValueError("windows-input 驱动仅在 Windows 上可用。")
        return WindowsInputDriver()
    raise ValueError(f"未知驱动：{name}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handrail",
        description="OpenHandrail — safety-first, model-neutral desktop agent foundation.",
    )
    parser.add_argument("--version", action="version", version=f"OpenHandrail {__version__}")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="启动本地控制面和控制台（仅回环地址）")
    serve.add_argument("--host", default="127.0.0.1", help="仅支持 127.0.0.1 或 localhost")
    serve.add_argument("--port", type=int, default=8787)
    serve.add_argument("--data-dir", type=Path, default=None)
    serve.add_argument("--web-dir", type=Path, default=None)
    serve.add_argument("--approval-ttl", type=int, default=120, help="审批有效期（秒，30–600）")
    serve.add_argument(
        "--driver",
        choices=("sandbox", "windows-probe", "windows-uia", "windows-input"),
        default="sandbox",
        help=(
            "执行驱动：sandbox（默认沙盒）| windows-probe（只读窗口元数据）| "
            "windows-uia（只读 UIA 控件树）| windows-input（受控输入预览）；后三者仅 Windows"
        ),
    )

    doctor = sub.add_parser("doctor", help="输出本地能力与环境自检，不联网、不截屏")
    doctor.add_argument("--json", action="store_true", dest="as_json")
    doctor.add_argument("--data-dir", type=Path, default=None)
    doctor.add_argument("--web-dir", type=Path, default=None)
    return parser


def _cmd_serve(args: argparse.Namespace) -> int:
    if args.host not in {"127.0.0.1", "localhost"}:
        print("错误：当前版本只允许绑定 127.0.0.1；远程配对与认证尚未实现。", file=sys.stderr)
        return 2
    if not 1 <= args.port <= 65535:
        print("错误：端口必须在 1–65535 之间。", file=sys.stderr)
        return 2
    if not 30 <= args.approval_ttl <= 600:
        print("错误：审批有效期必须在 30–600 秒之间。", file=sys.stderr)
        return 2
    try:
        driver = build_driver(args.driver)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    web_dir = (args.web_dir or default_web_dir()).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    repo = Repository(data_dir / "openhandrail.db")
    plane = ControlPlane(
        repo, driver=driver, vault=default_credential_vault(), approval_ttl_seconds=args.approval_ttl
    )
    try:
        server = make_server(plane, host=args.host, port=args.port, web_dir=web_dir)
    except OSError as exc:
        plane.shutdown()
        repo.close()
        print(f"错误：无法监听 {args.host}:{args.port}（{exc.strerror or exc}）。", file=sys.stderr)
        return 1
    except Exception:
        plane.shutdown()
        repo.close()
        raise
    bound_port = int(server.server_address[1])
    print(f"OpenHandrail {__version__} 已启动：http://127.0.0.1:{bound_port}", flush=True)
    caps = driver.capabilities()
    print(
        f"范围：仅本机回环访问；驱动：{caps.display_name}（真实输入：{'开启' if caps.real_input else '关闭'}）。按 Ctrl+C 停止。",
        flush=True,
    )
    if not web_dir.exists():
        print("提示：控制台尚未构建，请运行 `npm --prefix apps/console install && npm --prefix apps/console run build`。", flush=True)
    try:
        serve_forever(server)
    except KeyboardInterrupt:
        print("\n正在停止 OpenHandrail…", flush=True)
    finally:
        plane.shutdown()
        repo.close()
    return 0


def _doctor_payload(data_dir: Path, web_dir: Path) -> dict[str, object]:
    vault = default_credential_vault()
    return {
        "name": "OpenHandrail",
        "version": __version__,
        "python": platform.python_version(),
        "platform": platform.system().lower(),
        "driver": {
            "id": "sandbox",
            "real_input": False,
            "semantic_verification": True,
            "note": "默认驱动为确定性沙盒；不会读取或操作真实桌面。",
        },
        "native_probe": {
            "windows_supported": probe_supported(),
            "real_input": False,
            "status": "preview" if probe_supported() else "unavailable",
        },
        "uia_observer": {
            "supported": uia_supported(),
            "real_input": False,
            "status": "preview" if uia_supported() else "unavailable",
            "note": "只读读取前台窗口 UI Automation 控件树（不截图、不注入输入）；需用 handrail serve --driver windows-uia 显式选择。",
        },
        "input_control": {
            "supported": input_supported(),
            "real_input": True,
            "status": "preview" if input_supported() else "unavailable",
            "actions": ["click_element", "type_text", "press_key", "scroll", "wait"],
            "note": (
                "受控真实输入预览：SendInput 键鼠/滚轮，仅对观察到的前台窗口生效，每步前复核窗口与控件指纹，"
                "type_text 可读回时用只读 ValuePattern 文本读回校验，密码字段拒绝输入；"
                "需用 handrail serve --driver windows-input 显式选择，默认不启用。"
            ),
        },
        "console": {
            "web_dir": str(web_dir),
            "built": (web_dir / "index.html").is_file(),
        },
        "data_dir": str(data_dir),
        "credential_vault": {
            "backend": vault.backend_name(),
            "label": vault.label,
            "default": "session-memory",
            "persistent_keyring_enabled": bool(vault.persistent),
            "remember_key_supported": bool(vault.persistent),
        },
        "network_boundary": "loopback-only",
        "release_channel": "v0.3-alpha",
    }


def _cmd_doctor(args: argparse.Namespace) -> int:
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    web_dir = (args.web_dir or default_web_dir()).expanduser().resolve()
    payload = _doctor_payload(data_dir, web_dir)
    if args.as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    console = payload["console"]
    print(f"OpenHandrail {payload['version']} — {payload['platform']} / Python {payload['python']}")
    print(f"默认驱动：sandbox（真实输入：否，语义校验：是）")
    print(f"控制台：{'已构建' if console['built'] else '未构建'} — {console['web_dir']}")
    print(f"数据目录：{payload['data_dir']}")
    vault = payload["credential_vault"]
    if vault["persistent_keyring_enabled"]:
        print(f"凭据保存：{vault['label']}（{vault['backend']}）；保存时可显式启用“记住密钥”")
    else:
        print(f"凭据保存：{vault['label']}（{vault['backend']}）；仅当前进程，重启后需重新输入")
    print("网络边界：仅 127.0.0.1；远程配对尚未实现")
    print("Windows 只读探针：", "可用（preview）" if payload["native_probe"]["windows_supported"] else "不可用")
    print(
        "Windows UIA 只读观察：",
        "可用（preview；handrail serve --driver windows-uia 显式启用）"
        if payload["uia_observer"]["supported"]
        else "不可用",
    )
    print(
        "Windows 受控输入：",
        "可用（preview；handrail serve --driver windows-input 显式启用；默认关闭）"
        if payload["input_control"]["supported"]
        else "不可用",
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "doctor":
        return _cmd_doctor(args)
    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
