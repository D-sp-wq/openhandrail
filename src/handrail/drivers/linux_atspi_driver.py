"""Read-only Linux AT-SPI2 accessibility observer driver (preview, ADR 0026).

This adapter exposes the active application's AT-SPI2 accessible tree as an
``Observation`` and *never* executes actions: ``capabilities().actions`` is
empty and ``execute`` raises ``DRIVER_READ_ONLY``. It does not capture the
screen and does not inject input.

Honesty rules (spec 5.1 / design 2.2.2(A)):
- Session type (X11 / Wayland) is detected and Wayland restrictions are stated
  explicitly in the observation status.
- When the AT-SPI2 D-Bus accessibility bus is unavailable the driver raises
  ``ATSPI_UNAVAILABLE`` instead of returning a misleading empty tree.
- Reads are bounded by depth, element count and a wall-clock timeout
  (``ATSPI_TIMEOUT``); truncation is marked with ``truncated``.
"""

from __future__ import annotations

import os
import sys
import threading
from typing import Any

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation
from ..privacy_mask import MaskConfig, apply_mask_to_observation
from ._accessibility_common import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_ELEMENTS,
    run_with_timeout,
    role_to_snake,
    sanitize_element,
    shape_elements,
    walk_tree,
)
from .base import DesktopDriver

DRIVER_ID = "linux-atspi"
IS_LINUX = sys.platform.startswith("linux")
DEFAULT_OBSERVE_TIMEOUT = 3.0
ELEMENT_ID_PREFIX = "atspi"

_WAYLAND_RESTRICTION = "Wayland 会话：全局焦点与跨应用子树读取受安全策略限制，仅能观察当前可访问子树。"


class AtSpiError(RuntimeError):
    """Raised when the AT-SPI2 bridge cannot be initialised or queried."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def linux_atspi_supported() -> bool:
    """True only on Linux where AT-SPI2 can exist."""

    return IS_LINUX


def atspi_session_type() -> str:
    """Return ``"x11"`` / ``"wayland"`` / ``"unknown"`` (never raises)."""

    if not IS_LINUX:
        return "unknown"
    session = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    if session in ("wayland", "x11"):
        return session
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def _load_atspi_backend() -> tuple[str | None, Any]:
    """Return ``("pyatspi"|"gi", module)`` or ``(None, None)`` if unavailable."""

    try:
        import pyatspi  # type: ignore

        return "pyatspi", pyatspi
    except Exception:
        pass
    try:
        import gi  # type: ignore

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # type: ignore

        return "gi", Atspi
    except Exception:
        return None, None


def atspi_available() -> bool:
    """True only on Linux with a usable AT-SPI2 binding present."""

    if not IS_LINUX:
        return False
    kind, _module = _load_atspi_backend()
    return kind is not None


# ---------------------------------------------------------------------------
# AT-SPI2 bridge (only reached on Linux; degrades to AtSpiError honestly)
# ---------------------------------------------------------------------------
def _describe_pyatspi(pyatspi: Any, node: Any) -> dict[str, Any]:  # pragma: no cover - Linux only
    try:
        role_name = node.getRoleName() or ""
    except Exception:
        role_name = ""
    try:
        name = node.name or ""
    except Exception:
        name = ""
    enabled = True
    offscreen = False
    try:
        states = node.queryStates()
        enabled = bool(states.contains(pyatspi.STATE_ENABLED))
        offscreen = not bool(states.contains(pyatspi.STATE_SHOWING))
    except Exception:
        pass
    bounds = None
    try:
        extents = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
        width, height = int(extents.width), int(extents.height)
        if width > 0 and height > 0:
            left, top = int(extents.x), int(extents.y)
            bounds = {"left": left, "top": top, "right": left + width, "bottom": top + height}
    except Exception:
        bounds = None
    identifier = ""
    try:
        identifier = str(getattr(node, "id", "") or "")
    except Exception:
        identifier = ""
    return {
        "role": role_to_snake(role_name),
        "name": name,
        "identifier": identifier,
        "is_password": "password" in role_name.lower(),
        "enabled": enabled,
        "offscreen": offscreen,
        "bounds": bounds,
    }


def _collect_pyatspi(pyatspi: Any, max_depth: int, max_elements: int) -> dict[str, Any]:  # pragma: no cover
    desktop = pyatspi.Registry.getDesktop(0)
    if desktop is None:
        raise AtSpiError("ATSPI_UNAVAILABLE", "AT-SPI2 桌面不可用。")

    def children(node: Any) -> list[Any]:
        try:
            return [node.getChildAtIndex(index) for index in range(node.childCount)]
        except Exception:
            return []

    active = None
    app_name = ""
    for application in children(desktop):
        try:
            if application.queryApplication().isActive():
                active = application
                app_name = application.name or ""
                break
        except Exception:
            continue
    root = active or desktop
    raws, truncated = walk_tree(
        root,
        describe=lambda node: _describe_pyatspi(pyatspi, node),
        children=children,
        max_depth=max_depth,
        max_elements=max_elements,
    )
    return {
        "app": app_name or "active-application",
        "title": app_name,
        "elements": raws,
        "truncated": truncated,
        "session_type": atspi_session_type(),
    }


def _describe_gi(Atspi: Any, node: Any, role_name: str) -> dict[str, Any]:  # pragma: no cover - Linux only
    try:
        name = node.get_name() or ""
    except Exception:
        name = ""
    enabled = True
    offscreen = False
    try:
        states = node.get_state_set()
        enabled = bool(states.contains(Atspi.StateType.ENABLED))
        offscreen = not bool(states.contains(Atspi.StateType.SHOWING))
    except Exception:
        pass
    bounds = None
    try:
        extents = node.get_extents(Atspi.CoordType.SCREEN)
        width, height = int(extents.width), int(extents.height)
        if width > 0 and height > 0:
            left, top = int(extents.x), int(extents.y)
            bounds = {"left": left, "top": top, "right": left + width, "bottom": top + height}
    except Exception:
        bounds = None
    return {
        "role": role_to_snake(role_name),
        "name": name,
        "identifier": "",
        "is_password": "password" in role_name.lower(),
        "enabled": enabled,
        "offscreen": offscreen,
        "bounds": bounds,
    }


def _collect_gi(Atspi: Any, max_depth: int, max_elements: int) -> dict[str, Any]:  # pragma: no cover - Linux only
    desktop = Atspi.get_desktop(0)

    def children(node: Any) -> list[Any]:
        try:
            return [node.get_child_at_index(index) for index in range(node.get_child_count())]
        except Exception:
            return []

    def describe(node: Any) -> dict[str, Any]:
        try:
            role_name = node.get_role_name() or ""
        except Exception:
            role_name = ""
        return _describe_gi(Atspi, node, role_name)

    active = None
    app_name = ""
    for application in children(desktop):
        try:
            if application.get_state_set().contains(Atspi.StateType.ACTIVE):
                active = application
                app_name = application.get_name() or ""
                break
        except Exception:
            continue
    root = active or desktop
    raws, truncated = walk_tree(
        root, describe=describe, children=children, max_depth=max_depth, max_elements=max_elements
    )
    return {
        "app": app_name or "active-application",
        "title": app_name,
        "elements": raws,
        "truncated": truncated,
        "session_type": atspi_session_type(),
    }


def _collect_atspi_tree(*, max_depth: int, max_elements: int) -> dict[str, Any]:  # pragma: no cover - Linux
    kind, module = _load_atspi_backend()
    if kind is None:
        raise AtSpiError(
            "ATSPI_UNAVAILABLE",
            "AT-SPI2（D-Bus 可访问性总线）不可用：未找到 pyatspi 或 PyGObject Atspi 绑定。",
        )
    try:
        if kind == "pyatspi":
            return _collect_pyatspi(module, max_depth, max_elements)
        return _collect_gi(module, max_depth, max_elements)
    except AtSpiError:
        raise
    except Exception as exc:
        raise AtSpiError("ATSPI_UNAVAILABLE", f"遍历 AT-SPI2 可访问树失败：{exc}") from exc


class _LinuxAtSpiBackend:
    """Default backend: real AT-SPI2 bridge, degrading to ``AtSpiError``."""

    def platform_supported(self) -> bool:
        return IS_LINUX

    def observe(self, *, max_depth: int, max_elements: int) -> dict[str, Any]:
        if not IS_LINUX:
            raise AtSpiError("ATSPI_UNSUPPORTED_PLATFORM", "Linux AT-SPI2 观察仅在 Linux 上可用。")
        return _collect_atspi_tree(max_depth=max_depth, max_elements=max_elements)


class LinuxAtSpiObserver(DesktopDriver):
    def __init__(
        self,
        *,
        backend: Any | None = None,
        mask_config: MaskConfig | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        max_elements: int = DEFAULT_MAX_ELEMENTS,
        timeout: float = DEFAULT_OBSERVE_TIMEOUT,
    ) -> None:
        self._backend = backend or _LinuxAtSpiBackend()
        self.mask_config = mask_config
        self.max_depth = max(1, min(int(max_depth), 12))
        self.max_elements = max(1, min(int(max_elements), 200))
        self.timeout = float(timeout)

    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id=DRIVER_ID,
            display_name="Linux AT-SPI2 只读观察 (Preview)",
            platform="linux",
            description=(
                "只读遍历活动应用的 AT-SPI2 可访问树（角色、名称、标识、边界、密码标记、"
                "Enabled、离屏），单次观察有深度/数量上限与 3 秒超时；不截图、不注入键鼠，"
                "execute 直接拒绝。Wayland 会话受限项已在状态中显式声明。"
            ),
            real_input=False,
            perception=("atspi_accessible_tree", "active_window_metadata", "session_type"),
            actions=(),
            verification="none",
            experimental=True,
            source_driver=DRIVER_ID,
        )

    def observe(self, goal: str | None = None) -> Observation:
        backend = self._backend
        if not backend.platform_supported():
            return Observation(
                driver_id=DRIVER_ID,
                platform="non-linux",
                app="unsupported",
                summary="Linux AT-SPI2 观察仅在 Linux 上可用。",
                state={"supported": False, "read_only": True},
            )
        try:
            info = run_with_timeout(
                lambda: backend.observe(max_depth=self.max_depth, max_elements=self.max_elements),
                self.timeout,
            )
        except TimeoutError as exc:
            raise AppError(
                "ATSPI_TIMEOUT",
                f"AT-SPI2 观察超时（{self.timeout:g} 秒）：目标应用可能无响应，已放弃本次观察。",
                status=503,
            ) from exc
        except AtSpiError as exc:
            status = 503 if exc.code in {"ATSPI_UNAVAILABLE", "ATSPI_TIMEOUT"} else 400
            raise AppError(exc.code, exc.message, status=status) from exc

        observation = self._build_observation(info)
        if self.mask_config is not None:
            observation, _detail = apply_mask_to_observation(observation, self.mask_config)
        return observation

    def _build_observation(self, info: dict[str, Any]) -> Observation:
        raw_elements = list(info.get("elements") or [])
        sanitized = [sanitize_element(element) for element in raw_elements]
        shaped, shaped_truncated = shape_elements(
            sanitized, prefix=ELEMENT_ID_PREFIX, max_elements=self.max_elements
        )
        truncated = bool(info.get("truncated")) or shaped_truncated
        app = str(info.get("app") or info.get("title") or "unknown")
        title = str(info.get("title") or app)
        display = title or "<无标题>"
        session_type = str(info.get("session_type") or atspi_session_type())
        restricted = [_WAYLAND_RESTRICTION] if session_type == "wayland" else []
        wayland_note = f"（{_WAYLAND_RESTRICTION}）" if restricted else ""
        if shaped:
            suffix = "；已按深度/数量上限截断。" if truncated else "。"
            summary = (
                f"Linux 活动应用「{display}」：AT-SPI2 只读读取到 {len(shaped)} 个控件{suffix}{wayland_note}"
            )
        else:
            summary = (
                f"Linux 活动应用「{display}」：未读取到可暴露的 AT-SPI2 控件。{wayland_note}"
            )
        untrusted = "\n".join(
            str(element.get("name"))
            for element in shaped
            if element.get("name") and not element.get("is_password")
        )[:2000]
        state: dict[str, Any] = {
            "supported": True,
            "read_only": True,
            "truncated": truncated,
            "element_count": len(shaped),
            "session_type": session_type,
            "restricted": restricted,
            "window": {"title": title, "app": app},
        }
        return Observation(
            driver_id=DRIVER_ID,
            platform="linux",
            app=app,
            summary=summary,
            elements=tuple(shaped),
            state=state,
            untrusted_content=untrusted,
        )

    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise AppError(
            "DRIVER_READ_ONLY",
            "Linux AT-SPI2 只读观察驱动不支持执行动作；真实输入驱动另见路线图。",
            status=400,
        )


def linux_atspi_status() -> dict[str, Any]:
    """Honest availability + session restriction status for doctor/system."""

    session_type = atspi_session_type()
    if not IS_LINUX:
        return {
            "supported": False,
            "available": False,
            "session_type": session_type,
            "status": "unsupported",
            "real_input": False,
            "restricted": [],
            "reason": "仅在 Linux 上可用",
            "note": "Linux AT-SPI2 只读观察仅在 Linux 上可用。",
        }
    available = atspi_available()
    restricted = [_WAYLAND_RESTRICTION] if session_type == "wayland" else []
    reason = "" if available else "AT-SPI2（D-Bus 可访问性总线）不可用"
    return {
        "supported": True,
        "available": available,
        "session_type": session_type,
        "status": "preview" if available else "unavailable",
        "real_input": False,
        "restricted": restricted,
        "reason": reason,
        "note": (
            "只读遍历 AT-SPI2 可访问树（不截图、不注入输入）；需 handrail serve --driver "
            "linux-atspi 显式选择。Wayland 受限项已显式声明。真实 AT-SPI2 读取尚未实测。"
        ),
    }