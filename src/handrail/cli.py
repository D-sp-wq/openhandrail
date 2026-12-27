"""Command line entry point for OpenHandrail."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path

from . import __version__
from .companion import start_gateway
from .drivers.base import DesktopDriver
from .drivers.sandbox import SandboxDriver
from .drivers.windows_probe import WindowsProbeDriver, probe_supported
from .drivers.windows_input_driver import WindowsInputDriver, input_supported
from .drivers.windows_input import SYSTEM_APPS
from .drivers.windows_uia_driver import WindowsUiaObserverDriver, uia_supported
from .hotkey import (
    DEFAULT_HOTKEY,
    EmergencyHotkey,
    HotkeyError,
    hotkey_supported,
    parse_hotkey,
    parse_hotkey_setting,
    probe_hotkey,
)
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
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "console"
    return PROJECT_ROOT / "apps" / "console" / "dist"


def build_driver(name: str, allowed_apps: tuple[str, ...] = ()) -> DesktopDriver:
    """Resolve an explicit driver name; never silently falls back."""

    if allowed_apps and name != "windows-input":
        raise ValueError("--allow-app 仅适用于显式启用的 windows-input。")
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
        return WindowsInputDriver(allowed_apps=allowed_apps)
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
    serve.add_argument("--dictation", action="store_true", help="启用浏览器本地听写入口，需浏览器支持和单独授权")
    serve.add_argument("--open-browser", action="store_true", help="服务启动后打开控制台")
    mobile = serve.add_argument_group("可选局域网手机伴侣（仅 sandbox，须同时提供五项参数）")
    mobile.add_argument("--mobile-gateway", type=Path, help="Go 网关可执行文件")
    mobile.add_argument("--mobile-ip", help="网关监听的局域网 IPv4 地址")
    mobile.add_argument("--mobile-origin", help="手机可访问的 https://域名:端口")
    mobile.add_argument("--mobile-cert", type=Path, help="PEM 证书链")
    mobile.add_argument("--mobile-key", type=Path, help="PEM 私钥")
    serve.add_argument("--approval-ttl", type=int, default=120, help="审批有效期（秒，30–600）")
    serve.add_argument("--allow-app", action="append", choices=tuple(SYSTEM_APPS), default=[],
                       help="仅 windows-input：授权启动指定系统应用，可重复指定。默认不允许启动任何应用。")
    serve.add_argument(
        "--driver",
        choices=("sandbox", "windows-probe", "windows-uia", "windows-input"),
        default="sandbox",
        help=(
            "执行驱动：sandbox（默认沙盒）| windows-probe（只读窗口元数据）| "
            "windows-uia（只读 UIA 控件树）| windows-input（受控输入预览）；后三者仅 Windows"
        ),
    )
    serve.add_argument(
        "--stop-hotkey",
        default=DEFAULT_HOTKEY,
        metavar="SPEC",
        help=f"全局紧急停止热键，例如 {DEFAULT_HOTKEY}；off 关闭；仅 Windows 生效（默认 {DEFAULT_HOTKEY}）",
    )

    doctor = sub.add_parser("doctor", help="输出本地能力与环境自检，不联网、不截屏")
    doctor.add_argument("--json", action="store_true", dest="as_json")
    doctor.add_argument("--data-dir", type=Path, default=None)
    doctor.add_argument("--web-dir", type=Path, default=None)
    return parser


def _cmd_serve(args: argparse.Namespace) -> int:
    mobile = (args.mobile_gateway, args.mobile_ip, args.mobile_origin, args.mobile_cert, args.mobile_key)
    if any(mobile) and (not all(mobile) or args.driver != "sandbox"):
        print("错误：请同时指定五项 --mobile-* 参数并使用 sandbox 驱动。", file=sys.stderr)
        return 2
    if args.host not in {"127.0.0.1", "localhost"}:
        print("错误：控制台只允许绑定 127.0.0.1。", file=sys.stderr)
        return 2
    if not 1 <= args.port <= 65535:
        print("错误：端口必须在 1–65535 之间。", file=sys.stderr)
        return 2
    if not 30 <= args.approval_ttl <= 600:
        print("错误：审批有效期必须在 30–600 秒之间。", file=sys.stderr)
        return 2
    try:
        stop_hotkey = parse_hotkey_setting(args.stop_hotkey)
    except HotkeyError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        return 2
    try:
        driver = build_driver(args.driver, tuple(args.allow_app))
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
    hotkey_controller: EmergencyHotkey | None = None
    if stop_hotkey is not None:
        if hotkey_supported():
            hotkey_controller = EmergencyHotkey(
                stop_hotkey, on_trigger=lambda: plane.emergency_stop(by="emergency_hotkey")
            )
            hotkey_controller.start()
            plane.attach_emergency_hotkey(hotkey_controller)
        else:
            print("提示：全局紧急停止热键当前仅 Windows 可用；请使用控制台停止任务。", flush=True)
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
    server.dictation = args.dictation
    if all(mobile):
        try:
            start_gateway(server, *mobile)
        except (OSError, ValueError) as exc:
            server.server_close()
            plane.shutdown()
            repo.close()
            print(f"手机网关启动失败：{exc}", file=sys.stderr)
            return 1
        print(f"手机沙盒网关已启动：{args.mobile_origin}，请在「安全与环境」中配对。", flush=True)
    print(f"OpenHandrail {__version__} 已启动：http://127.0.0.1:{bound_port}", flush=True)
    caps = driver.capabilities()
    print(
        f"控制台仅本机回环访问；驱动：{caps.display_name}（真实输入：{'开启' if caps.real_input else '关闭'}）。按 Ctrl+C 停止。",
        flush=True,
    )
    if hotkey_controller is not None:
        hotkey_status = hotkey_controller.status()
        if hotkey_status["enabled"]:
            assert stop_hotkey is not None
            print(
                f"紧急停止热键：{stop_hotkey.display}（全局生效；按下立即停止所有活跃任务，只停不启）",
                flush=True,
            )
        else:
            print(f"警告：全局紧急停止热键注册失败：{hotkey_status['error_message']}", flush=True)
    if not web_dir.exists():
        print("提示：控制台尚未构建，请运行 `npm --prefix apps/console install && npm --prefix apps/console run build`。", flush=True)
    elif args.open_browser:
        import webbrowser
        from threading import Thread

        Thread(target=webbrowser.open, args=(f"http://127.0.0.1:{bound_port}/",), daemon=True).start()
    try:
        serve_forever(server)
    except KeyboardInterrupt:
        print("\n正在停止 OpenHandrail…", flush=True)
    finally:
        if server.companion:
            server.companion.close()
        plane.shutdown()
        repo.close()
    return 0


def _doctor_payload(data_dir: Path, web_dir: Path) -> dict[str, object]:
    vault = default_credential_vault()
    hotkey_label = parse_hotkey(DEFAULT_HOTKEY).display
    if hotkey_supported():
        probe = probe_hotkey(DEFAULT_HOTKEY)
        emergency_stop: dict[str, object] = {
            "supported": True,
            "default_hotkey": DEFAULT_HOTKEY,
            "default_hotkey_label": hotkey_label,
            "default_hotkey_available": bool(probe["available"]),
            "error_code": probe["error_code"],
            "error_message": probe["error_message"],
            "note": (
                "全局紧急停止热键（Windows RegisterHotKey）：按下立即停止所有活跃任务（只停不启）；"
                "handrail serve 默认注册，--stop-hotkey off 可关闭；仅 Windows 可用。"
            ),
        }
    else:
        emergency_stop = {
            "supported": False,
            "default_hotkey": DEFAULT_HOTKEY,
            "default_hotkey_label": hotkey_label,
            "default_hotkey_available": False,
            "error_code": "UNSUPPORTED_PLATFORM",
            "error_message": "全局紧急停止热键当前仅支持 Windows。",
            "note": "全局紧急停止热键当前仅支持 Windows；请使用控制台停止任务。",
        }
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
        "emergency_stop": emergency_stop,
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
    print("网络边界：控制台仅 127.0.0.1；手机沙盒网关默认关闭")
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
    emergency = payload["emergency_stop"]
    if emergency["supported"]:
        if emergency["default_hotkey_available"]:
            print(
                f"紧急停止热键：{emergency['default_hotkey_label']} 可用"
                "（默认；handrail serve 启动时注册，--stop-hotkey off 关闭）"
            )
        else:
            print(f"紧急停止热键：{emergency['default_hotkey_label']} 当前不可用（{emergency['error_message']}）")
    else:
        print("紧急停止热键：当前平台不支持（仅 Windows）")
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
