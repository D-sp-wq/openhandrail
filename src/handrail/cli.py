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
from .drivers.windows_apps import registrations
from .drivers.desktop_stream import DesktopStream
from .drivers.windows_vision import (
    MAX_VISION_FRAME_BYTES,
    MAX_VISION_FRAMES_PER_TASK,
    VISION_FRAME_MAX_EDGE,
    WindowVision,
)
from .drivers.windows_uia_driver import WindowsUiaObserverDriver, uia_supported
from .drivers.macos_ax_driver import macos_ax_status
from .drivers.linux_atspi_driver import linux_atspi_status
from .hotkey import (
    DEFAULT_HOTKEY,
    DEFAULT_SUMMON_HOTKEY,
    EmergencyHotkey,
    HotkeyError,
    SummonHotkey,
    hotkey_supported,
    open_overlay,
    parse_hotkey,
    parse_hotkey_setting,
    probe_hotkey,
    validate_hotkey_pair,
)
from .benchmark import format_summary, run_benchmark
from .demo import format_demo, run_demo
from .domain import AppError
from .mcp_server import (
    McpIpcTransport,
    McpSessionManager,
    McpWriteBridgeServer,
    ReadOnlyStore,
    normalize_ipc_endpoint,
    serve_stdio,
)
from .browser_dom import BrowserDomObserver
from .perception import AppMaskRule, FusedObserver, RuleMaskPolicy
from .privacy_mask import (
    MaskConfig,
    load_mask_config_file,
    parse_mask_rules,
    rules_to_json,
    save_mask_config_file,
    with_suggestions,
)
from .voice import VoiceInputService
from .watch import VisionWatchSource, WatchEngine, WatchService, WatchSpec, format_watch
from .providers import CATALOG, MAX_REQUEST_BYTES, build_provider, make_config
from .validation import DEFAULT_KEY_ENV, format_validation, run_validation
from .runtime import ControlPlane, platform_driver_matrix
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


def build_driver(name: str, allowed_apps: tuple[str, ...] = (), registered=None) -> DesktopDriver:
    """Resolve an explicit driver name; never silently falls back."""

    if (allowed_apps or registered) and name not in {"windows-input", "macos-input", "linux-input"}:
        raise ValueError("--allow-app 仅适用于显式启用的 windows-input / macos-input / linux-input。")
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
        return WindowsInputDriver(allowed_apps=allowed_apps, registered=registered)
    # Cross-platform drivers (ADR 0026): explicit registry, no silent fallback.
    # Imports stay inside each branch so the platform modules can land in later
    # tasks without breaking resolution on the other platforms.
    current_platform = platform.system().lower()
    if name == "macos-ax":
        if current_platform != "darwin":
            raise ValueError("macos-ax 驱动仅在 macOS 上可用。")
        from .drivers.macos_ax_driver import MacAccessibilityObserver

        return MacAccessibilityObserver()
    if name == "macos-input":
        if current_platform != "darwin":
            raise ValueError("macos-input 驱动仅在 macOS 上可用。")
        from .drivers.macos_input_driver import MacInputDriver

        return MacInputDriver(allowed_apps=allowed_apps, registered=registered)
    if name == "linux-atspi":
        if current_platform != "linux":
            raise ValueError("linux-atspi 驱动仅在 Linux 上可用。")
        from .drivers.linux_atspi_driver import LinuxAtSpiObserver

        return LinuxAtSpiObserver()
    if name == "linux-input":
        if current_platform != "linux":
            raise ValueError("linux-input 驱动仅在 Linux 上可用。")
        from .drivers.linux_input_driver import LinuxInputDriver

        return LinuxInputDriver(allowed_apps=allowed_apps, registered=registered)
    raise ValueError(f"未知驱动：{name}")


def _voice_options(parser: argparse.ArgumentParser, *, status: bool = False) -> None:
    parser.add_argument("--enable" if status else "--voice", action="store_true", dest="voice",
                        help="启用本地 Vosk 识别（默认关闭，不下载模型）")
    parser.add_argument("--voice-model", type=Path, metavar="DIR", help="已解压的本地 Vosk 模型目录")
    parser.add_argument("--voice-language", choices=("zh-CN", "en-US"), default="zh-CN",
                        help="所选模型的语言标签，默认 zh-CN")
    parser.add_argument("--tier" if status else "--voice-tier", choices=("lite", "standard", "high"),
                        dest="voice_tier", default="lite", help="本地模型分级标签，不改变模型")


def _voice_service(args: argparse.Namespace) -> VoiceInputService:
    return VoiceInputService(enabled=args.voice, tier=args.voice_tier, model=args.voice_model,
                             language=args.voice_language)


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
    _voice_options(serve)
    serve.add_argument("--browser-dom", action="store_true",
                       help="启用浏览器 DOM 只读观察状态（默认关闭；无点击/输入能力）")
    serve.add_argument("--mask-app", action="append", default=[], metavar="PATTERN=MODE",
                       help="按应用隐私遮罩：PATTERN=deny|mask_all|allow，可重复；优先于配置文件与控制台保存值")
    serve.add_argument("--mask-config", type=Path, default=None,
                       help="隐私遮罩配置文件（JSON：{\"rules\":[{\"pattern\":...,\"mode\":...}]}）")
    serve.add_argument("--open-browser", action="store_true", help="服务启动后打开控制台")
    serve.add_argument("--app", action="append", default=[], metavar="ALIAS=EXE", help="注册本地程序路径，不带参数")
    serve.add_argument("--window", action="append", default=[], metavar="ALIAS=HWND", help="注册已打开的主窗口")
    serve.add_argument("--capture-app", action="append", default=[], metavar="NAME.EXE",
                       help="允许截取该前台进程客户区，可重复指定。需 windows-uia 或 windows-input。")
    serve.add_argument("--mask-region", action="append", default=[], metavar="X,Y,W,H",
                       help="截图及 OCR 前遮蔽客户区像素矩形，可重复指定。")
    serve.add_argument("--ocr-context", action="store_true", help="将允许窗口的本地 OCR 文字加入所选模型上下文")
    serve.add_argument(
        "--vision", action="store_true",
        help=(
            "启用视觉输入（ADR 0017）：把授权窗口的内存截图（不落盘）发给声明支持图像输入的模型；"
            "默认关闭，需同时指定 --capture-app 与 windows-uia / windows-input 驱动"
        ),
    )
    mobile = serve.add_argument_group("可选手机伴侣")
    mobile.add_argument("--mobile-relay", metavar="HOST:PORT", help="主动连接自托管公网中继的 TLS 控制端口")
    mobile.add_argument("--relay-ca", type=Path, help="可选中继专用 CA 证书")
    mobile.add_argument("--mobile-stream", action="store_true", help="允许单独授权主屏连续画面，每次均需电脑确认")
    mobile.add_argument("--screen-mask", action="append", default=[], metavar="X,Y,W,H", help="主屏物理像素遮罩")
    mobile.add_argument("--mobile-desktop", action="store_true", help="允许单独授予手机 Windows 受控输入权限")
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
        choices=(
            "sandbox",
            "windows-probe",
            "windows-uia",
            "windows-input",
            "macos-ax",
            "macos-input",
            "linux-atspi",
            "linux-input",
        ),
        default="sandbox",
        help=(
            "执行驱动：sandbox（默认沙盒）| windows-probe（只读窗口元数据）| "
            "windows-uia（只读 UIA 控件树）| windows-input（受控输入预览）；后三者仅 Windows。"
            "跨平台驱动（ADR 0026）：macos-ax / linux-atspi（只读观察）、macos-input / linux-input（受控输入），"
            "仅对应目标平台可用，禁止静默回退"
        ),
    )
    serve.add_argument(
        "--stop-hotkey",
        default=DEFAULT_HOTKEY,
        metavar="SPEC",
        help=f"全局紧急停止热键，例如 {DEFAULT_HOTKEY}；off 关闭；仅 Windows 生效（默认 {DEFAULT_HOTKEY}）",
    )
    serve.add_argument(
        "--summon-hotkey",
        default=DEFAULT_SUMMON_HOTKEY,
        metavar="SPEC",
        help=(
            f"全局唤起热键，例如 {DEFAULT_SUMMON_HOTKEY}；off 关闭；仅 Windows 生效"
            f"（默认 {DEFAULT_SUMMON_HOTKEY}）。按下仅打开本机控制台悬浮模式，"
            "不创建/批准/执行任务；与 --stop-hotkey 相同组合时启动报错"
        ),
    )

    benchmark = sub.add_parser(
        "benchmark", help="运行确定性沙盒任务基准（离线，不代表真实桌面成功率）"
    )
    benchmark.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON 报告")
    benchmark.add_argument("--output", type=Path, default=None, help="把 JSON 报告写入该文件")

    demo = sub.add_parser(
        "demo", help="免 Key 演示：沙盒走完计划/策略/审批/执行/验证全闭环（不联网）"
    )
    demo.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON 报告")
    demo.add_argument(
        "--yes", action="store_true",
        help="预先同意演示中的审批（默认在终端逐次确认；非终端环境自动同意并注明）",
    )

    mcp = sub.add_parser(
        "mcp", help="启动 MCP 只读服务（stdio）：仅观察能力/任务/基准，无写工具"
    )
    mcp.add_argument("--data-dir", type=Path, default=None, help="任务历史所在数据目录（只读打开）")
    mcp.add_argument(
        "--mcp-ipc", dest="mcp_ipc", default=None, metavar="ENDPOINT",
        help=(
            "显式启用本地 IPC 写桥（Windows 命名管道 \\\\.\\pipe\\... / Unix Socket 路径）："
            "零监听端口，仅提供 create_task/get_task_status，审批仍由用户控制台完成；默认关闭。"
        ),
    )

    validate = sub.add_parser(
        "validate-provider",
        help="Provider 验证矩阵：沙盒观察上跑固定规划探针，输出可脱敏报告（Issue #8）",
    )
    validate.add_argument(
        "--provider", default="demo", choices=tuple(CATALOG),
        help="要验证的 Provider（默认 demo，离线）",
    )
    validate.add_argument("--model", default=None, help="模型 ID（真实 Provider 必填）")
    validate.add_argument("--base-url", default=None, help="Base URL（默认用目录默认值）")
    validate.add_argument(
        "--api-key-env", default=None, metavar="VAR",
        help="从该环境变量读取 API Key（避免写进命令行）；默认按 Provider 取常用变量名",
    )
    validate.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON 报告")
    validate.add_argument("--output", type=Path, default=None, help="把 JSON 报告写入该文件")

    observe = sub.add_parser(
        "observe",
        help="感知融合只读观察（默认关闭）：融合 UIA 控件树与截图元数据，不执行任何动作",
    )
    observe.add_argument(
        "--enable-perception-fusion", action="store_true",
        help="显式启用感知融合观察（不加此开关直接报错，默认不采集）",
    )
    observe.add_argument(
        "--capture-app", action="append", default=[], metavar="NAME.EXE",
        help="允许单帧截图元数据的前台进程，可重复指定（仅 Windows，需截图助手）",
    )
    observe.add_argument(
        "--mask-app", action="append", default=[], metavar="PATTERN=MODE",
        help="按应用遮罩：PATTERN=deny|mask_all|allow，可重复指定",
    )
    observe.add_argument("--mask-config", type=Path, default=None, help="隐私遮罩配置文件（JSON）")
    observe.add_argument("--data-dir", type=Path, default=None,
                         help="读取控制台已保存的遮罩配置并把遮罩决策写入审计（可选）")
    observe.add_argument("--enable-browser-dom", action="store_true",
                         help="显式启用浏览器 DOM 只读观察（需 --dom-snapshot，不加开关报错）")
    observe.add_argument("--dom-snapshot", type=Path, default=None,
                         help="DOM 快照 JSON 文件（调用方已取得；本命令不连接浏览器）")
    observe.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON（默认即 JSON）")

    mask_cmd = sub.add_parser(
        "mask", help="按应用隐私遮罩配置：show 查看 / suggest 查看建议清单 / apply-suggestions 确认应用建议 / set 设置规则 / clear 清空"
    )
    mask_cmd.add_argument("action", choices=("show", "suggest", "apply-suggestions", "set", "clear"))
    mask_cmd.add_argument("--rule", action="append", default=[], metavar="PATTERN=MODE",
                          help="set 时的规则，可重复")
    mask_cmd.add_argument("--data-dir", type=Path, default=None, help="配置保存到该数据目录（与控制台共用）")
    mask_cmd.add_argument("--config", type=Path, default=None, help="改为读写该 JSON 配置文件")

    voice_cmd = sub.add_parser(
        "voice", help="离线语音分级与本地模型状态"
    )
    voice_cmd.add_argument("action", choices=("status", "tiers"), nargs="?", default="status")
    _voice_options(voice_cmd, status=True)

    checkpoints_cmd = sub.add_parser(
        "checkpoints", help="列出任务检查点与恢复资格（只读，不执行/不批准）"
    )
    checkpoints_cmd.add_argument("--data-dir", type=Path, default=None)

    workflows_cmd = sub.add_parser(
        "workflows",
        help="工作流模板：list 列出 / compile 从已验证任务编译 / delete 删除 / replay 沙盒回放（仍逐次审批）",
    )
    workflows_cmd.add_argument("action", choices=("list", "compile", "delete", "replay"))
    workflows_cmd.add_argument("target", nargs="?", default=None,
                               help="compile 时为 task_id；delete/replay 时为模板 id")
    workflows_cmd.add_argument("--name", default=None, help="compile 时的模板名称")
    workflows_cmd.add_argument("--param", action="append", default=[], metavar="VAR=TEXT",
                               help="replay 变量替换，可重复")
    workflows_cmd.add_argument("--yes", action="store_true",
                               help="replay 时预先同意审批（默认终端逐次确认）")
    workflows_cmd.add_argument("--data-dir", type=Path, default=None)


    watch_cmd = sub.add_parser(
        "watch",
        help="事件驱动低频感知（默认关闭）：声明成功/失败词，自适应截帧+差分，变化后才 OCR，命中只通知不执行",
    )
    watch_cmd.add_argument("--success", action="append", default=[], metavar="TEXT",
                           help="成功标签文本，可重复（至少一个成功或失败标签）")
    watch_cmd.add_argument("--failure", action="append", default=[], metavar="TEXT",
                           help="失败标签文本，可重复")
    watch_cmd.add_argument("--capture-app", action="append", default=[], metavar="NAME.EXE",
                           help="显式授权截取的前台进程，可重复（仅 Windows，需截图助手）；不指定则不采集")
    watch_cmd.add_argument("--timeout-minutes", type=float, default=10.0,
                           help="超时分钟数（默认 10，上限 60）")
    watch_cmd.add_argument("--min-interval", type=float, default=0.1,
                           help="活动时截帧间隔秒（0.1–2，默认 0.1 即 100ms 一帧）")
    watch_cmd.add_argument("--max-interval", type=float, default=0.8,
                           help="空闲退避上限秒（默认 0.8，可调至 2）")
    watch_cmd.add_argument("--threshold", type=float, default=0.03,
                           help="差分变化阈值（默认 0.03；低于此视为光标/时钟噪声）")
    watch_cmd.add_argument("--allow-initial", action="store_true",
                           help="标签启动时已可见也命中（默认须先消失再出现，防误报）")
    watch_cmd.add_argument("--mask-app", action="append", default=[], metavar="PATTERN=MODE",
                           help="按应用遮罩：PATTERN=deny|mask_all|allow，可重复")
    watch_cmd.add_argument("--mask-config", type=Path, default=None, help="隐私遮罩配置文件（JSON）")
    watch_cmd.add_argument("--data-dir", type=Path, default=None,
                           help="读取控制台遮罩配置并把 watch 事件写入审计（可选）")
    watch_cmd.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON 结果")

    doctor = sub.add_parser(
        "doctor",
        help=(
            "输出本地能力与环境自检（含驱动、凭据后端、语音引擎、更新通道的可用性与降级指引），"
            "不联网、不截屏"
        ),
    )
    doctor.add_argument("--json", action="store_true", dest="as_json")
    doctor.add_argument("--data-dir", type=Path, default=None)
    doctor.add_argument("--web-dir", type=Path, default=None)
    _voice_options(doctor)
    return parser


def _cmd_serve(args: argparse.Namespace) -> int:
    if args.mobile_relay:
        if args.mobile_ip:
            print("错误：中继模式不同时监听局域网。", file=sys.stderr)
            return 2
        args.mobile_ip = "127.0.0.1"
    elif args.relay_ca:
        print("错误：--relay-ca 需要 --mobile-relay。", file=sys.stderr)
        return 2
    mobile = (args.mobile_gateway, args.mobile_ip, args.mobile_origin, args.mobile_cert, args.mobile_key)
    if (args.mobile_stream and (not all(mobile) or os.name != "nt")) or (args.screen_mask and not args.mobile_stream):
        print("错误：主屏共享需要 Windows、--mobile-stream 和全部网关参数。", file=sys.stderr)
        return 2
    if (args.mobile_desktop and (not all(mobile) or args.driver != "windows-input"
                                 or not (args.allow_app or args.app or args.window))
            or any(mobile) and (not all(mobile) or args.driver != "sandbox" and not args.mobile_desktop)):
        print("错误：需要完整网关参数。真实桌面另需 --mobile-desktop、windows-input 和已授权应用。", file=sys.stderr)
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
    if args.vision and not args.capture_app:
        print("错误：--vision 需要同时用 --capture-app NAME.EXE 显式授权可截图的进程。", file=sys.stderr)
        return 2
    try:
        stop_hotkey = parse_hotkey_setting(args.stop_hotkey)
        summon_hotkey = parse_hotkey_setting(args.summon_hotkey)
        validate_hotkey_pair(stop_hotkey, summon_hotkey)
    except HotkeyError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        return 2
    try:
        driver = build_driver(args.driver, tuple(args.allow_app), registrations(args.app, args.window))
        stream = DesktopStream(args.screen_mask) if args.mobile_stream else None
        vision = None
        if args.capture_app or args.ocr_context or args.mask_region or args.vision:
            if args.driver not in ("windows-input", "windows-uia"):
                raise ValueError("截图只适用于 Windows UIA 或受控输入驱动。")
            vision = WindowVision(
                args.capture_app, args.mask_region, context=args.ocr_context, vision=args.vision
            )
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
    plane.vision = vision
    plane.stream = stream
    plane.voice = _voice_service(args)
    plane.browser_dom = BrowserDomObserver(enabled=args.browser_dom)
    try:
        startup_mask = _resolve_mask_config(
            cli_rules=args.mask_app, config_path=args.mask_config,
            saved=plane.mask_config,
        )
    except AppError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        plane.shutdown(); repo.close()
        return 2
    if startup_mask.source in {"cli", "config_file"}:
        plane.set_mask_config(startup_mask)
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
            start_gateway(server, *mobile, desktop=args.mobile_desktop, relay=args.mobile_relay, relay_ca=args.relay_ca)
        except (OSError, ValueError) as exc:
            server.server_close()
            plane.shutdown()
            repo.close()
            print(f"手机网关启动失败：{exc}", file=sys.stderr)
            return 1
        print(f"手机网关已启动：{args.mobile_origin}，请在「安全与环境」中配对。", flush=True)
        if args.mobile_relay:
            print(f"已启用公网中继 {args.mobile_relay}，请核对配对域名。", flush=True)
        if args.mobile_desktop:
            print("注意：可向配对设备授予真实 Windows 操作权限。", flush=True)
    summon_controller: SummonHotkey | None = None
    if summon_hotkey is not None:
        if hotkey_supported():
            # 回调只能打开本机悬浮页；不接触控制面，不能创建/批准/执行任务。
            summon_controller = SummonHotkey(
                summon_hotkey, on_trigger=lambda: open_overlay(bound_port)
            )
            summon_controller.start()
            plane.attach_summon_hotkey(summon_controller)
        else:
            print(
                "提示：全局唤起热键当前仅 Windows 可用；"
                f"可手动打开 http://127.0.0.1:{bound_port}/?overlay=1 使用悬浮模式。",
                flush=True,
            )
    print(f"OpenHandrail {__version__} 已启动：http://127.0.0.1:{bound_port}", flush=True)
    caps = driver.capabilities()
    print(
        f"控制台仅本机回环访问；驱动：{caps.display_name}（真实输入：{'开启' if caps.real_input else '关闭'}）。按 Ctrl+C 停止。",
        flush=True,
    )
    if vision is not None and vision.vision:
        print(
            f"视觉输入：已启用（授权进程：{', '.join(vision.apps)}；仅对声明支持图像输入的模型附带；"
            "截图仅内存、不落盘、失败降级为无图规划）",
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
    if summon_controller is not None:
        summon_status = summon_controller.status()
        if summon_status["enabled"]:
            assert summon_hotkey is not None
            print(
                f"唤起热键：{summon_hotkey.display}（全局生效；按下打开本机控制台悬浮模式，"
                "仅打开页面，不创建/批准/执行任务）",
                flush=True,
            )
        else:
            print(f"警告：全局唤起热键注册失败：{summon_status['error_message']}", flush=True)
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


def _doctor_payload(
    data_dir: Path, web_dir: Path, *, voice: VoiceInputService | None = None,
) -> dict[str, object]:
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
    summon_label = parse_hotkey(DEFAULT_SUMMON_HOTKEY).display
    if hotkey_supported():
        summon_probe = probe_hotkey(DEFAULT_SUMMON_HOTKEY)
        summon_hotkey_info: dict[str, object] = {
            "supported": True,
            "default_hotkey": DEFAULT_SUMMON_HOTKEY,
            "default_hotkey_label": summon_label,
            "default_hotkey_available": bool(summon_probe["available"]),
            "error_code": summon_probe["error_code"],
            "error_message": summon_probe["error_message"],
            "note": (
                "全局唤起热键（Windows RegisterHotKey）：按下仅打开本机控制台悬浮模式"
                "（/?overlay=1），不创建/批准/执行任务；handrail serve 默认注册，"
                "--summon-hotkey off 可关闭；仅 Windows 可用。"
            ),
        }
    else:
        summon_hotkey_info = {
            "supported": False,
            "default_hotkey": DEFAULT_SUMMON_HOTKEY,
            "default_hotkey_label": summon_label,
            "default_hotkey_available": False,
            "error_code": "UNSUPPORTED_PLATFORM",
            "error_message": "全局唤起热键当前仅支持 Windows。",
            "note": "全局唤起热键当前仅支持 Windows；可手动打开控制台 /?overlay=1 使用悬浮模式。",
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
        "platform_drivers": platform_driver_matrix(),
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
        "macos_ax": macos_ax_status(),
        "linux_atspi": linux_atspi_status(),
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
        "summon_hotkey": summon_hotkey_info,
        "perception_fusion": FusedObserver(enabled=False).describe(),
        "vision_input": {
            "supported": bool(uia_supported()),
            "default_enabled": False,
            "requires": ["--vision", "--capture-app NAME.EXE", "--driver windows-input|windows-uia"],
            "providers_with_image_input": sorted(
                provider_id for provider_id, caps in CATALOG.items() if caps.supports_image_input
            ),
            "limits": {
                "max_frame_edge": VISION_FRAME_MAX_EDGE,
                "max_frame_bytes": MAX_VISION_FRAME_BYTES,
                "max_frames_per_task": MAX_VISION_FRAMES_PER_TASK,
                "max_request_bytes": MAX_REQUEST_BYTES,
            },
            "frames_persisted": False,
            "note": (
                "视觉输入 Preview（ADR 0017），默认关闭：handrail serve --driver windows-input "
                "--capture-app NAME.EXE --vision 显式启用；把授权窗口的内存截图（不落盘、不进 SQLite/事件/导出）"
                "发给支持图像输入的模型；隐私遮罩先于采集；失败/超时降级为无图规划；真实视觉模型尚未实测。"
            ),
        },
        "privacy_mask": MaskConfig().describe(),
        "voice": (voice or VoiceInputService()).status(),
        "browser_dom": BrowserDomObserver(enabled=False).describe(),
        "watch": WatchService().status(),
        "provider_validation": {
            "command": "handrail validate-provider",
            "note": (
                "在沙盒观察上对已配置 Provider 跑固定规划探针（结构化计划/动作白名单/"
                "危险拒绝/审批意识/长任务分段），输出可脱敏报告贡献回 Issue #8；"
                "无 Key 时明确报错。真实模型尚未实测，见 docs/provider-validation.md。"
            ),
        },
        "data_dir": str(data_dir),
        "credential_vault": {
            "backend": vault.backend_name(),
            "label": vault.label,
            "default": "session-memory",
            "persistent_keyring_enabled": bool(vault.persistent),
            "remember_key_supported": bool(vault.persistent),
            "degraded": not bool(vault.persistent),
            "degraded_reason": (
                None
                if vault.persistent
                else "未检测到可用的系统凭据库后端，API Key 仅保存在本次会话内存。"
            ),
        },
        "network_boundary": "loopback-only",
        "release_channel": "v0.4-beta",
    }


def _cmd_doctor(args: argparse.Namespace) -> int:
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    web_dir = (args.web_dir or default_web_dir()).expanduser().resolve()
    payload = _doctor_payload(data_dir, web_dir, voice=_voice_service(args))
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
    print(
        "凭据降级：无可用系统凭据库时自动降级为会话内存（不落盘），Key 永不写入 SQLite/日志/导出；"
        "macOS Keychain / Linux Secret Service 后端为 Preview，未真机实测（ADR 0028）。"
    )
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
    mac_status = payload["macos_ax"]
    if mac_status["supported"]:
        mac_line = (
            "可用（preview；handrail serve --driver macos-ax 显式启用）"
            if mac_status["available"]
            else f"不可用（{mac_status['reason']}）"
        )
    else:
        mac_line = f"不支持（{mac_status['reason']}）"
    print(f"macOS Accessibility 只读观察：{mac_line}（权限：{mac_status['permission']}）")
    linux_status = payload["linux_atspi"]
    if linux_status["supported"]:
        linux_line = (
            f"可用（preview；handrail serve --driver linux-atspi 显式启用；会话：{linux_status['session_type']}）"
            if linux_status["available"]
            else f"不可用（{linux_status['reason']}）"
        )
    else:
        linux_line = f"不支持（{linux_status['reason']}）"
    print(f"Linux AT-SPI2 只读观察：{linux_line}")

    def _cross_input_line(driver_id: str, label: str) -> str:
        info = payload["platform_drivers"].get(driver_id, {})
        if info.get("supported"):
            if info.get("available"):
                state = f"可用（preview；handrail serve --driver {driver_id} 显式启用；默认关闭）"
            else:
                state = f"不可用（{info.get('reason') or '未检测到平台后端'}）"
        else:
            state = f"不支持（{info.get('reason') or '仅对应平台可用'}）"
        return f"{label}：{state}"

    print(_cross_input_line("macos-input", "macOS 受控输入"))
    print(_cross_input_line("linux-input", "Linux 受控输入"))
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
    summon = payload["summon_hotkey"]
    if summon["supported"]:
        if summon["default_hotkey_available"]:
            print(
                f"唤起热键：{summon['default_hotkey_label']} 可用"
                "（默认；handrail serve 启动时注册，--summon-hotkey off 关闭；仅打开悬浮模式）"
            )
        else:
            print(f"唤起热键：{summon['default_hotkey_label']} 当前不可用（{summon['error_message']}）")
    else:
        print("唤起热键：当前平台不支持（仅 Windows；可手动打开 /?overlay=1）")
    print("感知融合只读观察：默认关闭（handrail observe --enable-perception-fusion 显式启用；密码剔除、截图不落盘）")
    print("视觉输入：默认关闭（handrail serve --driver windows-input --capture-app NAME.EXE --vision 显式启用；截图仅内存不落盘，视觉模型尚未实测，见 ADR 0017）")
    mask = payload["privacy_mask"]
    print(
        f"按应用隐私遮罩：已配置 {mask['rule_count']} 条规则"
        "（建议清单默认不生效；handrail mask suggest 查看、apply-suggestions 确认应用）"
    )
    voice = payload["voice"]
    print(f"离线语音：{voice['state']} · {voice['engine']} · {voice['language']}。{voice['hint']}")
    print(
        "语音降级：引擎缺失或未启用时保持文字输入，音频仅本机内存、不落盘、不联网；"
        "真实流式 ASR 与 TTS 未实测（ADR 0030）。"
    )
    print("浏览器 DOM 只读观察：默认关闭（handrail observe --enable-browser-dom --dom-snapshot FILE；无点击/输入能力）")
    print("Provider 验证矩阵：handrail validate-provider（沙盒探针、脱敏报告；真实模型尚未实测）")
    print("事件驱动 watch：默认关闭（handrail watch --capture-app NAME.EXE --success TEXT 显式启动；命中只通知不执行、帧不落盘，非实时视频监控）")
    print(
        f"更新通道：{payload['release_channel']}（当前无自动更新）；三平台分发/签名/公证/自动更新验签为 Preview，"
        "未实测，验签失败拒绝安装并保留现版本（ADR 0033）。"
    )
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    report = run_benchmark()
    if args.output is not None:
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"基准 JSON 报告已写入 {args.output}", flush=True)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_summary(report))
    return 0 if report["metrics"]["passed_cases"] == report["metrics"]["total_cases"] else 1


def _cmd_demo(args: argparse.Namespace) -> int:
    interactive = sys.stdin.isatty() and not args.yes and not args.as_json

    def approve(pending: dict) -> bool:
        if not interactive:
            return True
        try:
            answer = input("批准这一步吗？[y/N] ").strip().lower()
        except EOFError:
            return False
        return answer in {"y", "yes"}

    if args.as_json:
        report = run_demo(approve=approve)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if not interactive and not args.yes:
            print("提示：非终端环境，演示审批自动同意（可用 --yes 明确预先同意）。", flush=True)
        report = run_demo(approve=approve, emit=lambda line: print(line, flush=True))
        print()
        print(format_demo(report))
    return 0 if report["passed"] else 1


def _cmd_mcp(args: argparse.Namespace) -> int:
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    endpoint = getattr(args, "mcp_ipc", None)
    if endpoint:
        return _run_mcp_ipc(data_dir, endpoint)
    return serve_stdio(ReadOnlyStore(data_dir / "openhandrail.db"))


def _run_mcp_ipc(data_dir: Path, endpoint: str) -> int:
    """显式启用本地 IPC 写桥（默认关闭）：命名管道 / Unix Socket，零监听端口。"""

    normalized = normalize_ipc_endpoint(endpoint)
    data_dir.mkdir(parents=True, exist_ok=True)
    repo = Repository(data_dir / "openhandrail.db")
    plane = ControlPlane(repo, vault=default_credential_vault())
    sessions = McpSessionManager()
    server = McpWriteBridgeServer(ReadOnlyStore(data_dir / "openhandrail.db"), plane, sessions)
    transport = McpIpcTransport(server, sessions)
    print(
        f"OpenHandrail MCP 本地 IPC 写桥已启动（{normalized}，零监听端口，"
        "仅 create_task/get_task_status，审批只能由用户控制台完成）。",
        file=sys.stderr,
        flush=True,
    )
    try:
        transport.serve(normalized)
    except KeyboardInterrupt:
        return 0
    finally:
        transport.stop()
        plane.shutdown()
        repo.close()
    return 0



def _cmd_validate_provider(args: argparse.Namespace) -> int:
    caps = CATALOG[args.provider]
    key_env = args.api_key_env or DEFAULT_KEY_ENV.get(args.provider)
    api_key = os.environ.get(key_env) if key_env else None
    if caps.requires_api_key and not api_key:
        print(
            f"错误：Provider {args.provider} 需要 API Key，请先设置环境变量 "
            f"{key_env}（或用 --api-key-env 指定变量名）。未配置时不运行探针、不伪造结果。",
            file=sys.stderr,
        )
        return 2
    try:
        config = make_config(
            args.provider, model=args.model, base_url=args.base_url, api_key=api_key
        )
    except AppError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        return 2
    report = run_validation(build_provider(config))
    if args.output is not None:
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"验证报告 JSON 已写入 {args.output}（已脱敏，可贴回 Issue #8）", flush=True)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_validation(report))
    return 0 if report["summary"]["all_passed"] else 1


def _cmd_observe(args: argparse.Namespace) -> int:
    if args.enable_browser_dom:
        if args.dom_snapshot is None:
            print("错误：浏览器 DOM 观察需 --dom-snapshot 指定快照文件（本命令不连接浏览器）。",
                  file=sys.stderr)
            return 2
        try:
            raw = json.loads(args.dom_snapshot.expanduser().read_text(encoding="utf-8"))
            observed = BrowserDomObserver(enabled=True, source=raw).observe()
        except (OSError, json.JSONDecodeError) as exc:
            print(f"错误：DOM 快照无法读取：{exc}", file=sys.stderr)
            return 2
        except AppError as exc:
            print(f"错误：{exc.message}", file=sys.stderr)
            return 2
        print(json.dumps(observed, ensure_ascii=False, indent=2))
        return 0
    if args.dom_snapshot is not None:
        print("错误：浏览器 DOM 观察默认关闭，需显式加 --enable-browser-dom。", file=sys.stderr)
        return 2
    if not args.enable_perception_fusion:
        print(
            "错误：感知融合观察默认关闭。显式加 --enable-perception-fusion 才会采集；"
            "它只融合已单独授权的只读来源，不执行任何动作（见 ADR 0013）。",
            file=sys.stderr,
        )
        return 2
    plane = None
    try:
        saved = MaskConfig()
        if args.data_dir is not None:
            plane = _plane_for_data_dir(args)
            saved = plane.mask_config
        mask_config = _resolve_mask_config(
            cli_rules=args.mask_app, config_path=args.mask_config, saved=saved
        )
        driver = build_driver("windows-uia")
        vision = WindowVision(args.capture_app) if args.capture_app else None
    except (ValueError, AppError) as exc:
        message = exc.message if isinstance(exc, AppError) else str(exc)
        print(f"错误：{message}", file=sys.stderr)
        if plane is not None:
            plane.shutdown(); plane.repo.close()
        return 2
    observer = FusedObserver(
        enabled=True,
        uia_driver=driver,
        vision=vision,
        mask_policy=mask_config.policy if mask_config.rules else None,
    )
    try:
        fused = observer.observe()
    except AppError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        if plane is not None:
            plane.shutdown(); plane.repo.close()
        return 1
    if plane is not None:
        plane.mask_config = mask_config
        plane.audit_mask_decision(
            mask_config.decision_detail(fused.get("foreground_app", "")),
            surface="perception_fusion",
        )
        plane.shutdown(); plane.repo.close()
    print(json.dumps(fused, ensure_ascii=False, indent=2))
    return 0


def _parse_cli_mask_rules(raw_rules: list[str]) -> tuple[AppMaskRule, ...]:
    items = []
    for raw in raw_rules:
        pattern, sep, mode = raw.rpartition("=")
        if not sep or not pattern:
            raise AppError("INVALID_MASK_RULES", f"--mask-app 格式应为 PATTERN=deny|mask_all|allow，收到：{raw}")
        items.append({"pattern": pattern, "mode": mode})
    return parse_mask_rules(items)


def _resolve_mask_config(*, cli_rules: list[str], config_path: Path | None,
                         saved: MaskConfig) -> MaskConfig:
    """Precedence: CLI rules > config file > console-saved > none."""

    if cli_rules:
        return MaskConfig(rules=_parse_cli_mask_rules(cli_rules), source="cli")
    if config_path is not None:
        return load_mask_config_file(config_path.expanduser())
    return saved



def _cmd_watch(args: argparse.Namespace) -> int:
    if not args.success and not args.failure:
        print("错误：watch 至少需要一个 --success 或 --failure 标签（用户声明的事件）。",
              file=sys.stderr)
        return 2
    if not args.capture_app:
        print(
            "错误：watch 默认关闭、不采集。显式加 --capture-app NAME.EXE 授权前台进程后才会截帧；"
            "命中只通知不执行（见 ADR 0016）。",
            file=sys.stderr,
        )
        return 2
    plane = None
    try:
        spec = WatchSpec(
            success_terms=tuple(args.success),
            failure_terms=tuple(args.failure),
            timeout_seconds=args.timeout_minutes * 60,
            min_interval_seconds=args.min_interval,
            max_interval_seconds=args.max_interval,
            diff_threshold=args.threshold,
            allow_initial=args.allow_initial,
        )
        saved = MaskConfig()
        audit = None
        if args.data_dir is not None:
            plane = _plane_for_data_dir(args)
            saved = plane.mask_config
            audit = plane.repo.append_audit
        mask_config = _resolve_mask_config(
            cli_rules=args.mask_app, config_path=args.mask_config, saved=saved
        )
        vision = WindowVision(args.capture_app)
    except (ValueError, AppError) as exc:
        message = exc.message if isinstance(exc, AppError) else str(exc)
        print(f"错误：{message}", file=sys.stderr)
        if plane is not None:
            plane.shutdown(); plane.repo.close()
        return 2
    engine = WatchEngine(
        VisionWatchSource(vision, mask_config), spec,
        mask_config=mask_config, audit=audit,
        notify=lambda payload: print(
            f"通知：watch 命中{payload['kind']}标签「{payload['term']}」，仅通知、未执行任何动作。",
            flush=True,
        ),
    )
    print(
        "watch 已启动（事件驱动低频感知，非实时视频监控）："
        f"成功词 {list(spec.success_terms)}，失败词 {list(spec.failure_terms)}，"
        f"活动期 {spec.min_interval_seconds * 1000:g}ms 一帧、空闲退避至 {spec.max_interval_seconds * 1000:g}ms，"
        f"超时 {spec.timeout_seconds:g} 秒；Ctrl+C 停止，命中只通知不执行。",
        flush=True,
    )
    try:
        result = engine.run()
    except KeyboardInterrupt:
        engine.stop()
        print("watch 已由 Ctrl+C 停止，未执行任何动作。", file=sys.stderr)
        if plane is not None:
            plane.shutdown(); plane.repo.close()
        return 130
    if plane is not None:
        plane.shutdown(); plane.repo.close()
    if args.as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_watch(result))
    return 0 if result.status == "hit" and result.kind == "success" else 1


def _cmd_mask(args: argparse.Namespace) -> int:
    try:
        if args.config is not None:
            config = load_mask_config_file(args.config.expanduser())
            if args.action == "show":
                print(json.dumps(config.describe(), ensure_ascii=False, indent=2)); return 0
            if args.action == "suggest":
                print(json.dumps({"suggestions": config.describe()["suggestions"],
                                  "note": "建议清单默认不生效，apply-suggestions 确认后才写入。"},
                                 ensure_ascii=False, indent=2)); return 0
            if args.action == "apply-suggestions":
                config = with_suggestions(config)
            elif args.action == "set":
                config = MaskConfig(rules=_parse_cli_mask_rules(args.rule), source="config_file")
            elif args.action == "clear":
                config = MaskConfig(source="config_file")
            save_mask_config_file(args.config.expanduser(), config)
            print(json.dumps(config.describe(), ensure_ascii=False, indent=2)); return 0
        plane = _plane_for_data_dir(args)
        try:
            if args.action == "show":
                print(json.dumps(plane.get_privacy_mask(), ensure_ascii=False, indent=2)); return 0
            if args.action == "suggest":
                described = plane.get_privacy_mask()
                print(json.dumps({"suggestions": described["suggestions"],
                                  "note": "建议清单默认不生效，apply-suggestions 确认后才写入。"},
                                 ensure_ascii=False, indent=2)); return 0
            if args.action == "apply-suggestions":
                updated = plane.update_privacy_mask(apply_suggestions=True, source="cli")
            elif args.action == "set":
                updated = plane.update_privacy_mask(
                    rules_to_json(_parse_cli_mask_rules(args.rule)), source="cli")
            else:
                updated = plane.update_privacy_mask([], source="cli")
            print(json.dumps(updated, ensure_ascii=False, indent=2)); return 0
        finally:
            plane.shutdown(); plane.repo.close()
    except AppError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        return 2


def _cmd_voice(args: argparse.Namespace) -> int:
    status = _voice_service(args).status() if args.action == "status" else VoiceInputService().status()
    if args.action == "tiers":
        print(json.dumps({"tiers": status["tiers"],
                          "note": "体积为参考量级（未实测）；本项目不打包/下载模型权重，许可证逐项核模型卡。"},
                         ensure_ascii=False, indent=2))
    else:
        print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0


def _plane_for_data_dir(args: argparse.Namespace) -> ControlPlane:
    data_dir = (args.data_dir or default_data_dir()).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return ControlPlane(Repository(data_dir / "openhandrail.db"))


def _cmd_checkpoints(args: argparse.Namespace) -> int:
    plane = _plane_for_data_dir(args)
    try:
        print(json.dumps({"checkpoints": plane.list_checkpoints()},
                         ensure_ascii=False, indent=2))
        return 0
    finally:
        plane.shutdown()
        plane.repo.close()


def _cmd_workflows(args: argparse.Namespace) -> int:
    import time as _time

    plane = _plane_for_data_dir(args)
    try:
        if args.action == "list":
            print(json.dumps({"workflows": plane.list_workflows()},
                             ensure_ascii=False, indent=2))
            return 0
        if not args.target:
            print("错误：该操作需要目标 id。", file=sys.stderr)
            return 2
        if args.action == "compile":
            if not args.name:
                print("错误：compile 需要 --name。", file=sys.stderr)
                return 2
            template = plane.compile_workflow(args.target, args.name)
            print(json.dumps({"workflow": template}, ensure_ascii=False, indent=2))
            return 0
        if args.action == "delete":
            print(json.dumps(plane.delete_workflow(args.target), ensure_ascii=False))
            return 0
        params = {}
        for item in args.param:
            if "=" not in item:
                print(f"错误：--param 需为 VAR=TEXT：{item}", file=sys.stderr)
                return 2
            key, value = item.split("=", 1)
            params[key] = value
        task = plane.replay_workflow(args.target, params)
        print("回放走同一策略/审批管线，外部副作用仍逐次审批。", flush=True)
        deadline = _time.monotonic() + 60
        while _time.monotonic() < deadline:
            task = plane.get_task(task["id"])
            if task["status"] == "waiting_approval":
                pending = task["pending_approval"]
                approved = args.yes or not sys.stdin.isatty()
                if not approved:
                    answer = input(f"批准「{pending['action_summary']}」吗？[y/N] ").strip().lower()
                    approved = answer in {"y", "yes"}
                plane.resolve_approval(
                    task["id"], step_seq=pending["step_seq"],
                    action_hash_value=pending["action_hash"],
                    decision="approve_once" if approved else "reject",
                )
            elif task["status"] in {"completed", "failed", "stopped"}:
                break
            else:
                _time.sleep(0.02)
        print(json.dumps({"task_id": task["id"], "status": task["status"],
                          "verification": task["verification"],
                          "result_summary": task["result_summary"]},
                         ensure_ascii=False, indent=2))
        return 0 if task["status"] == "completed" else 1
    except AppError as exc:
        print(f"错误：{exc.message}", file=sys.stderr)
        return 1
    finally:
        plane.shutdown()
        plane.repo.close()


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "doctor":
        return _cmd_doctor(args)
    if args.command == "benchmark":
        return _cmd_benchmark(args)
    if args.command == "demo":
        return _cmd_demo(args)
    if args.command == "mcp":
        return _cmd_mcp(args)
    if args.command == "validate-provider":
        return _cmd_validate_provider(args)
    if args.command == "observe":
        return _cmd_observe(args)
    if args.command == "checkpoints":
        return _cmd_checkpoints(args)
    if args.command == "workflows":
        return _cmd_workflows(args)
    if args.command == "mask":
        return _cmd_mask(args)
    if args.command == "voice":
        return _cmd_voice(args)
    if args.command == "watch":
        return _cmd_watch(args)
    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
