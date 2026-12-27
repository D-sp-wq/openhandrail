"""Controlled Windows input (SendInput) primitives for the ``windows-input`` preview driver.

Standard library only. This module does **not** use UI Automation input or
control patterns to act; reading the foreground control tree and the optional
read-only ``ValuePattern`` text readback stay in the read-only observer
(``windows_uia.py``). Input is injected with ``SendInput`` (keyboard, mouse,
wheel) and the cursor is positioned with ``SetCursorPos`` followed by a
read-back check, so a click is abandoned when the pointer did not land on the
intended pixel.

Pure helpers (element resolution, bounds checks, key/scroll mapping, UTF-16
encoding, foreground comparison) are separated from the ctypes backend so they
can be unit-tested on any platform.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .windows_uia import DEFAULT_OBSERVE_TIMEOUT, _process_name, observe_foreground, read_focused_value

IS_WINDOWS = sys.platform == "win32"
SYSTEM_APPS = {"notepad": "notepad.exe", "mspaint": "mspaint.exe", "charmap": "charmap.exe"}

WHEEL_DELTA = 120

# Only these control roles may receive typed text. ``combo_box`` is excluded on
# purpose: a click on it may open a dropdown instead of focusing a text field.
EDITABLE_ROLES = frozenset({"edit", "document"})

KEY_VK: dict[str, int] = {
    "ENTER": 0x0D,
    "ESC": 0x1B,
    "TAB": 0x09,
    "SPACE": 0x20,
    "BACKSPACE": 0x08,
    "ARROW_LEFT": 0x25,
    "ARROW_UP": 0x26,
    "ARROW_RIGHT": 0x27,
    "ARROW_DOWN": 0x28,
}
EXTENDED_KEYS = frozenset({"ARROW_LEFT", "ARROW_UP", "ARROW_RIGHT", "ARROW_DOWN"})

_MAX_TITLE = 160


class InputError(RuntimeError):
    """Typed refusal from the controlled-input layer (never a crash)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Pure helpers (platform independent, fully unit-tested)
# ---------------------------------------------------------------------------


def element_fingerprint(element: dict[str, Any]) -> tuple[str, str, str]:
    """(role, name, automation_id) fingerprint of a control (IDs are per-frame)."""

    return (
        str(element.get("role") or ""),
        str(element.get("name") or ""),
        str(element.get("automation_id") or ""),
    )


def identity_matches(expected: dict[str, Any], candidate: dict[str, Any]) -> bool:
    """True when ``candidate`` is the same control as ``expected``.

    When both reads carry a UIA ``runtime_id`` it is compared first: it stays
    stable for the control's lifetime in the desktop session, even if the name
    changes or another control shares the name. A different runtime id means
    the control was recreated and is refused. If either side has no runtime id
    the ``(role, name, automation_id)`` fingerprint is compared instead.
    """

    expected_runtime_id = str(expected.get("runtime_id") or "")
    candidate_runtime_id = str(candidate.get("runtime_id") or "")
    if expected_runtime_id and candidate_runtime_id:
        return expected_runtime_id == candidate_runtime_id
    return element_fingerprint(expected) == element_fingerprint(candidate)


def locate_element(
    snapshot: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    fresh: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    element_id: str,
) -> dict[str, Any]:
    """Resolve a planned ``element_id`` against a fresh control snapshot.

    The per-frame ID is accepted only when its identity is unchanged (see
    ``identity_matches``: UIA runtime id when both reads carry one, otherwise
    the role/name/automation_id fingerprint). Otherwise the identity must match
    exactly one control in the fresh snapshot; zero or several are refused.
    """

    expected = next((item for item in snapshot if item.get("id") == element_id), None)
    if expected is None:
        raise InputError("ELEMENT_NOT_FOUND", f"元素 {element_id} 不在任务开始时的观察快照中。")

    same_id = next((item for item in fresh if item.get("id") == element_id), None)
    if same_id is not None and identity_matches(expected, same_id):
        return same_id

    matches = [item for item in fresh if identity_matches(expected, item)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise InputError(
            "ELEMENT_CHANGED",
            f"重新观察时找不到元素 {element_id}（{expected.get('role')}「{expected.get('name')}」）；界面可能已变化。",
        )
    raise InputError(
        "ELEMENT_AMBIGUOUS",
        f"元素 {element_id} 在重新观察中匹配到 {len(matches)} 个相同控件，已拒绝猜测。",
    )


def click_point(element: dict[str, Any], screen_width: int, screen_height: int) -> tuple[int, int]:
    """Center pixel of an element's bounding box, refused when not on screen."""

    bounds = element.get("bounds")
    if not isinstance(bounds, dict):
        raise InputError("ELEMENT_NOT_VISIBLE", "控件没有可用的边界矩形。")
    values: list[int] = []
    for key in ("left", "top", "right", "bottom"):
        value = bounds.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise InputError("ELEMENT_NOT_VISIBLE", "控件边界矩形不完整。")
        values.append(value)
    left, top, right, bottom = values
    if right <= left or bottom <= top:
        raise InputError("ELEMENT_NOT_VISIBLE", "控件边界为空（宽或高 ≤ 0）。")
    x = left + (right - left) // 2
    y = top + (bottom - top) // 2
    if not (0 <= x < screen_width and 0 <= y < screen_height):
        raise InputError(
            "ELEMENT_OFFSCREEN",
            f"控件中心 ({x}, {y}) 不在主屏幕 {screen_width}×{screen_height} 内；多屏/负坐标暂不支持。",
        )
    return x, y


def verify_foreground(observed: dict[str, Any], current: dict[str, Any]) -> None:
    """The foreground window must still be the window observed at plan time."""

    observed_hwnd = int(observed.get("hwnd") or 0)
    if (
        observed_hwnd <= 0
        or int(current.get("hwnd") or 0) != observed_hwnd
        or int(current.get("pid") or 0) != int(observed.get("pid") or 0)
    ):
        raise InputError("TARGET_WINDOW_CHANGED", "前台窗口已变化，动作已中止。")
    if current.get("minimized"):
        raise InputError("TARGET_WINDOW_MINIMIZED", "目标窗口已最小化，动作已中止。")


def ensure_actionable(element: dict[str, Any]) -> None:
    """Refuse controls that UIA reports as offscreen or disabled."""

    if element.get("offscreen"):
        raise InputError("ELEMENT_OFFSCREEN", "控件被 UI Automation 标记为 offscreen（不可见），已拒绝操作。")
    if element.get("enabled") is False:
        raise InputError("ELEMENT_DISABLED", "控件被 UI Automation 标记为不可用（enabled=false），已拒绝操作。")


def utf16_units(text: str) -> tuple[int, ...]:
    """Encode text as the UTF-16 code units ``SendInput`` expects."""

    raw = text.encode("utf-16-le")
    return tuple(raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2))


def scroll_delta(direction: str, amount: int) -> tuple[bool, int]:
    """Map direction/amount to (horizontal, signed per-notch wheel delta)."""

    if direction not in {"up", "down", "left", "right"}:
        raise InputError("INVALID_SCROLL", f"不支持的滚动方向：{direction}")
    if isinstance(amount, bool) or not isinstance(amount, int) or not 1 <= amount <= 10:
        raise InputError("INVALID_SCROLL", "滚动格数必须是 1–10 的整数。")
    delta = WHEEL_DELTA
    if direction in {"down", "left"}:
        delta = -delta
    return direction in {"left", "right"}, delta


def window_center(rect: dict[str, Any] | None, screen_width: int, screen_height: int) -> tuple[int, int]:
    """Center of a window rectangle (used to aim wheel input at the window)."""

    if not isinstance(rect, dict):
        raise InputError("WINDOW_RECT_UNAVAILABLE", "无法取得前台窗口矩形，已放弃滚动。")
    return click_point({"bounds": rect}, screen_width, screen_height)


def coordinate_point(
    x: Any,
    y: Any,
    client: dict[str, Any] | None,
    screen_width: int,
    screen_height: int,
) -> tuple[int, int]:
    """Map normalized 0–1 coordinates inside a window's client area to a screen pixel.

    The screenshot frame and the click share the same client-area coordinate
    space; anything missing, malformed or outside the primary screen is refused
    (ADR 0018). Multi-monitor / negative coordinates remain unsupported.
    """

    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        raise InputError("INVALID_COORDINATE", "坐标动作缺少有效的归一化坐标。")
    if not (0.0 <= float(x) <= 1.0 and 0.0 <= float(y) <= 1.0):
        raise InputError("INVALID_COORDINATE", "归一化坐标必须在 0–1 之间。")
    if not isinstance(client, dict):
        raise InputError("CLIENT_AREA_UNAVAILABLE", "无法读取目标窗口客户区，已放弃坐标点击。")
    values: list[int] = []
    for key in ("left", "top", "width", "height"):
        value = client.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise InputError("CLIENT_AREA_UNAVAILABLE", "目标窗口客户区信息不完整，已放弃坐标点击。")
        values.append(value)
    left, top, width, height = values
    if width <= 0 or height <= 0:
        raise InputError("CLIENT_AREA_UNAVAILABLE", "目标窗口客户区为空，已放弃坐标点击。")
    px = left + min(width - 1, max(0, int(round(float(x) * (width - 1)))))
    py = top + min(height - 1, max(0, int(round(float(y) * (height - 1)))))
    if not (0 <= px < screen_width and 0 <= py < screen_height):
        raise InputError(
            "COORDINATE_OFFSCREEN",
            f"目标点 ({px}, {py}) 不在主屏幕 {screen_width}×{screen_height} 内；多屏/负坐标暂不支持。",
        )
    return px, py


def value_readback_verdict(before: str | None, typed: str, after: str | None) -> str:
    """Classify a ValuePattern text readback taken after ``type_text``.

    ``match``       - the field's text now equals ``before + typed``;
    ``mismatch``    - it differs (the caret was not at the end, input was
                      dropped or reformatted, ...);
    ``unavailable`` - either read returned no text (no ValuePattern, focus
                      elsewhere, or the read failed or timed out).
    """

    if not isinstance(before, str) or not isinstance(after, str):
        return "unavailable"
    return "match" if after == before + typed else "mismatch"


# ---------------------------------------------------------------------------
# Win32 backend (ctypes, standard library only)
# ---------------------------------------------------------------------------

if IS_WINDOWS:  # pragma: no cover - Windows only

    _ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    _INPUT_MOUSE = 0
    _INPUT_KEYBOARD = 1

    _MOUSEEVENTF_LEFTDOWN = 0x0002
    _MOUSEEVENTF_LEFTUP = 0x0004
    _MOUSEEVENTF_WHEEL = 0x0800
    _MOUSEEVENTF_HWHEEL = 0x1000

    _KEYEVENTF_EXTENDEDKEY = 0x0001
    _KEYEVENTF_KEYUP = 0x0002
    _KEYEVENTF_UNICODE = 0x0004

    class Win32InputBackend:
        """Thin ctypes wrapper: window metadata, cursor, SendInput."""

        def __init__(self, observe_timeout: float = DEFAULT_OBSERVE_TIMEOUT) -> None:
            self.observe_timeout = float(observe_timeout)
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._enable_dpi_awareness()
            u = self._user32
            u.GetForegroundWindow.restype = ctypes.c_void_p
            u.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
            u.GetWindowTextLengthW.restype = ctypes.c_int
            u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
            u.GetWindowTextW.restype = ctypes.c_int
            u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            u.GetWindowThreadProcessId.restype = ctypes.c_uint32
            u.IsIconic.argtypes = [ctypes.c_void_p]
            u.IsIconic.restype = ctypes.c_int
            u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
            u.GetWindowRect.restype = ctypes.c_int
            u.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
            u.GetClientRect.restype = ctypes.c_int
            u.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.POINT)]
            u.ClientToScreen.restype = ctypes.c_int
            u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            u.GetCursorPos.restype = ctypes.c_int
            u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
            u.SetCursorPos.restype = ctypes.c_int
            u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
            u.SendInput.restype = wintypes.UINT

        def _enable_dpi_awareness(self) -> None:
            """UIA bounding rectangles are physical pixels; keep this process matching."""

            try:
                setter = getattr(self._user32, "SetProcessDpiAwarenessContext", None)
                if setter is not None:
                    setter.argtypes = [ctypes.c_void_p]
                    setter.restype = ctypes.c_int
                    if setter(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
                        return
            except Exception:
                pass
            try:
                shcore = ctypes.WinDLL("shcore")
                shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass

        # ---------------------------------------------------------- metadata
        def launch(self, app: str) -> subprocess.Popen:
            # No PATH lookup, file association, shell, arguments or user-provided path.
            directory = ctypes.create_unicode_buffer(32768)
            get_system = ctypes.WinDLL("kernel32").GetSystemDirectoryW
            get_system.argtypes = [wintypes.LPWSTR, wintypes.UINT]
            get_system.restype = wintypes.UINT
            if not 0 < get_system(directory, len(directory)) < len(directory):
                raise InputError("APP_LAUNCH_FAILED", "无法确认 Windows 系统目录。")
            exe = Path(directory.value) / SYSTEM_APPS[app]
            return subprocess.Popen([str(exe)], cwd=directory.value, shell=False)

        def foreground(self) -> dict[str, Any]:
            u = self._user32
            hwnd = int(u.GetForegroundWindow() or 0)
            if not hwnd:
                return {"hwnd": 0, "title": "", "pid": 0, "process": "", "minimized": False, "rect": None}
            length = max(0, min(_MAX_TITLE, u.GetWindowTextLengthW(ctypes.c_void_p(hwnd))))
            title = ""
            if length:
                buffer = ctypes.create_unicode_buffer(length + 1)
                u.GetWindowTextW(ctypes.c_void_p(hwnd), buffer, length + 1)
                title = buffer.value
            pid_box = ctypes.c_uint32()
            u.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid_box))
            pid = int(pid_box.value)
            rect_box = wintypes.RECT()
            rect = None
            if u.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect_box)):
                rect = {
                    "left": int(rect_box.left),
                    "top": int(rect_box.top),
                    "right": int(rect_box.right),
                    "bottom": int(rect_box.bottom),
                }
            return {
                "hwnd": hwnd,
                "title": title,
                "pid": pid,
                "process": _process_name(pid),
                "minimized": bool(u.IsIconic(ctypes.c_void_p(hwnd))),
                "rect": rect,
            }

        def observe(self, max_depth: int, max_elements: int) -> dict[str, Any]:
            return observe_foreground(max_depth=max_depth, max_elements=max_elements, timeout=self.observe_timeout)

        def client_area(self, hwnd: int) -> dict[str, int] | None:
            """Client area of ``hwnd`` in physical screen pixels (this process is DPI aware)."""

            if int(hwnd) <= 0:
                return None
            rect = wintypes.RECT()
            if not self._user32.GetClientRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(rect)):
                return None
            point = wintypes.POINT(0, 0)
            if not self._user32.ClientToScreen(ctypes.c_void_p(int(hwnd)), ctypes.byref(point)):
                return None
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width <= 0 or height <= 0:
                return None
            return {"left": int(point.x), "top": int(point.y), "width": width, "height": height}

        def focused(self) -> dict[str, Any] | None:
            from .windows_uia import read_focus
            return read_focus(self.observe_timeout)

        def read_value(self, fingerprint: tuple[str, str, str]) -> str | None:
            """Read-only ValuePattern text of the focused control (if it is ``fingerprint``)."""

            return read_focused_value(fingerprint, timeout=self.observe_timeout)

        # ------------------------------------------------------------ cursor
        def cursor_pos(self) -> tuple[int, int]:
            point = wintypes.POINT()
            if not self._user32.GetCursorPos(ctypes.byref(point)):
                raise InputError("INPUT_UNAVAILABLE", "无法读取鼠标指针位置。")
            return int(point.x), int(point.y)

        def move_cursor(self, x: int, y: int) -> None:
            if not self._user32.SetCursorPos(int(x), int(y)):
                raise InputError("INPUT_REJECTED", "SetCursorPos 失败，无法移动鼠标指针。")

        # -------------------------------------------------------------- send
        def _send(self, *inputs: Any) -> None:
            array = (_INPUT * len(inputs))(*inputs)
            sent = int(self._user32.SendInput(len(inputs), array, ctypes.sizeof(_INPUT)))
            if sent != len(inputs):
                raise InputError(
                    "INPUT_REJECTED",
                    f"SendInput 只接受了 {sent}/{len(inputs)} 个事件（目标窗口可能以更高权限运行）。",
                )

        @staticmethod
        def _mouse(flags: int, data: int = 0) -> Any:
            return _INPUT(type=_INPUT_MOUSE, mi=_MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0))

        @staticmethod
        def _key(vk: int, scan: int, flags: int) -> Any:
            return _INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(vk, scan, flags, 0, 0))

        def click(self) -> None:
            self._send(self._mouse(_MOUSEEVENTF_LEFTDOWN), self._mouse(_MOUSEEVENTF_LEFTUP))

        def send_unicode(self, unit: int) -> None:
            self._send(
                self._key(0, unit, _KEYEVENTF_UNICODE),
                self._key(0, unit, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP),
            )

        def send_key(self, vk: int, extended: bool) -> None:
            flags = _KEYEVENTF_EXTENDEDKEY if extended else 0
            self._send(self._key(vk, 0, flags), self._key(vk, 0, flags | _KEYEVENTF_KEYUP))

        def wheel(self, delta: int, horizontal: bool) -> None:
            flag = _MOUSEEVENTF_HWHEEL if horizontal else _MOUSEEVENTF_WHEEL
            self._send(self._mouse(flag, delta))

else:  # pragma: no cover - non-Windows

    class Win32InputBackend:  # type: ignore[no-redef]
        """Placeholder that fails loudly if the backend is used off Windows."""

        def __init__(self, observe_timeout: float = DEFAULT_OBSERVE_TIMEOUT) -> None:
            raise InputError("UNSUPPORTED_PLATFORM", "Windows 受控输入仅在 Windows 上可用。")
