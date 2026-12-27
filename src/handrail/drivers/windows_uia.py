"""UI Automation (UIA) read-only observer for the foreground window.

Standard library only: ``ctypes`` calls the Windows ``UIAutomationCore`` COM
interfaces directly. Tree observation reads properties and the runtime id
only (ControlType, Name, AutomationId, IsPassword, IsEnabled, IsOffscreen,
BoundingRectangle, GetRuntimeId) and caps both depth and element count. The single control-pattern call is
``read_focused_value``: an opt-in, read-only ``ValuePattern`` text read of
the focused control (never ``SetValue``, never password fields) used by the
controlled-input driver to check typed text. This module never invokes
Invoke/SetFocus and never injects input. Reads run on a worker thread and
are bounded by a timeout, because a cross-process UIA call can block when
the target application hangs.

Vtable slot numbers were verified against the UIAutomationCore type library
(``IUIAutomationTreeWalker`` starts with ``GetParentElement`` at slot 3, NOT
``GetFirstChildElement``; ``IUIAutomationElement.get_CurrentName`` is slot 23,
``get_CurrentIsEnabled`` is slot 28, ``get_CurrentIsOffscreen`` is slot 38,
``get_CurrentBoundingRectangle`` is slot 43, ``GetCurrentPattern`` is slot 16;
``IUIAutomationValuePattern.get_CurrentValue`` is slot 4 and
``IUIAutomation.GetFocusedElement`` is slot 8).
"""

from __future__ import annotations

import ctypes
import sys
import threading
import uuid
from typing import Any, Callable, TypeVar

IS_WINDOWS = sys.platform == "win32"

T = TypeVar("T")

DEFAULT_OBSERVE_TIMEOUT = 3.0


def run_with_timeout(fn: Callable[[], T], timeout: float | None) -> T:
    """Run ``fn`` on a daemon thread and wait at most ``timeout`` seconds.

    Raises ``TimeoutError`` when the callable does not finish in time. The
    worker thread is abandoned (a hung cross-process COM call cannot be
    cancelled cooperatively) and exits on its own once the call returns.
    ``timeout`` of ``None`` or a non-positive value runs ``fn`` inline.
    """

    if timeout is None or timeout <= 0:
        return fn()
    outcome: dict[str, Any] = {}

    def runner() -> None:
        try:
            outcome["value"] = fn()
        except BaseException as exc:  # re-raised in the calling thread
            outcome["error"] = exc

    worker = threading.Thread(target=runner, name="handrail-uia-observe", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"观察未在 {timeout:g} 秒内完成。")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


class UiaError(RuntimeError):
    """Raised when UIA cannot be initialised or queried."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


CLSID_CUIAutomation = "{ff48dba4-60ef-4201-aa87-54103eef594e}"
IID_IUIAutomation = "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"

# UIA_ControlTypeId values -> stable snake_case role names.
CONTROL_TYPE_NAMES: dict[int, str] = {
    50000: "button", 50001: "calendar", 50002: "check_box", 50003: "combo_box",
    50004: "edit", 50005: "hyperlink", 50006: "image", 50007: "list_item",
    50008: "list", 50009: "menu", 50010: "menu_bar", 50011: "menu_item",
    50012: "progress_bar", 50013: "radio_button", 50014: "scroll_bar",
    50015: "slider", 50016: "spinner", 50017: "status_bar", 50018: "tab",
    50019: "tab_item", 50020: "text", 50021: "tool_bar", 50022: "tool_tip",
    50023: "tree", 50024: "tree_item", 50025: "custom", 50026: "group",
    50027: "thumb", 50028: "data_grid", 50029: "data_item", 50030: "document",
    50031: "split_button", 50032: "window", 50033: "pane", 50034: "header",
    50035: "header_item", 50036: "table", 50037: "title_bar", 50038: "separator",
    50039: "semantic_zoom", 50040: "app_bar",
}

# Containers without a name add noise to the model prompt; they are kept only
# when they carry a name (e.g. a named group).
_NAMED_ONLY_CONTAINERS = frozenset({"group", "pane", "custom", "title_bar"})

_MAX_NAME = 160
_MAX_AUTOMATION_ID = 64
_MAX_RUNTIME_ID = 64
_MAX_RUNTIME_ID_INTS = 8
_MAX_VALUE_CHARS = 4000
_PASSWORD_MASK = "••••••"
UIA_VALUE_PATTERN_ID = 10002


def sanitize_element(raw: dict[str, Any]) -> dict[str, Any]:
    """Apply length limits and hide password-field names (pure, testable)."""

    role = str(raw.get("role") or "custom")
    is_password = bool(raw.get("is_password"))
    name = str(raw.get("name") or "")
    if is_password:
        name = _PASSWORD_MASK
    bounds = raw.get("bounds")
    clean_bounds = None
    if isinstance(bounds, dict):
        cleaned: dict[str, int] = {}
        for key in ("left", "top", "right", "bottom"):
            value = bounds.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                cleaned = {}
                break
            cleaned[key] = value
        if len(cleaned) == 4:
            clean_bounds = cleaned
    return {
        "role": role,
        "name": name[:_MAX_NAME],
        "automation_id": str(raw.get("automation_id") or "")[:_MAX_AUTOMATION_ID],
        "runtime_id": str(raw.get("runtime_id") or "")[:_MAX_RUNTIME_ID],
        "is_password": is_password,
        "enabled": bool(raw.get("enabled", True)),
        "offscreen": bool(raw.get("offscreen", False)),
        "depth": int(raw.get("depth", 0)),
        "bounds": clean_bounds,
    }


def shape_elements(
    elements: list[dict[str, Any]], *, max_elements: int = 80
) -> tuple[list[dict[str, Any]], bool]:
    """Drop unnamed containers, assign per-frame IDs ``uia-<n>``, cap output."""

    kept: list[dict[str, Any]] = []
    truncated = False
    for element in elements:
        if element.get("role") in _NAMED_ONLY_CONTAINERS and not element.get("name"):
            continue
        if len(kept) >= max_elements:
            truncated = True
            break
        kept.append({"id": f"uia-{len(kept)}", **element})
    return kept, truncated


def is_expected_readback_target(info: dict[str, Any], fingerprint: tuple[str, str, str]) -> bool:
    """True only for a non-password control whose fingerprint equals ``fingerprint``.

    ``info`` is a sanitized element description (as produced by
    ``sanitize_element``). Password fields are never an acceptable readback
    target, even when the caller-supplied fingerprint matches.
    """

    if info.get("is_password"):
        return False
    return (info.get("role"), info.get("name"), info.get("automation_id")) == tuple(fingerprint)


def screen_summary(elements: list[dict[str, Any]], *, max_chars: int = 800) -> str:
    """Build untrusted text for prompt-injection scanning (not a model prompt)."""

    parts = [str(e.get("name", "")) for e in elements if e.get("name")]
    return "\n".join(parts)[:max_chars]


def walk_tree(
    root: T,
    *,
    describe: Callable[[T], dict[str, Any]],
    children: Callable[[T], list[T]],
    release: Callable[[T], None],
    max_depth: int,
    max_elements: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Pre-order walk of a control tree with hard depth/element caps.

    ``root`` itself is not included in the result; its descendants are
    returned with ``depth`` starting at 1. Every child handle is released
    exactly once, including children found below the depth limit (used only
    to report truncation honestly) and handles left on the stack when the
    element cap is reached.
    """

    elements: list[dict[str, Any]] = []
    truncated = False
    stack: list[tuple[T, int, bool]] = [(root, 0, False)]
    while stack:
        element, depth, owned = stack.pop()
        try:
            if depth > 0:
                if len(elements) >= max_elements:
                    truncated = True
                    continue
                entry = describe(element)
                entry["depth"] = depth
                elements.append(entry)
            if depth < max_depth:
                kids = children(element)
                if kids:
                    for kid in reversed(kids):
                        stack.append((kid, depth + 1, True))
            elif depth > 0:
                boundary = children(element)
                if boundary:
                    truncated = True
                    for kid in boundary:
                        release(kid)
        finally:
            if owned:
                release(element)
    return elements, truncated


# ---------------------------------------------------------------------------
# Windows implementation (ctypes, standard library only)
# ---------------------------------------------------------------------------
# Vtable slots verified against the UIAutomationCore type library:
#   IUIAutomation:            5 GetRootElement, 6 ElementFromHandle,
#                             8 GetFocusedElement, 14 get_ControlViewWalker,
#                             21 CreateTrueCondition
#   IUIAutomationTreeWalker:  3 GetParentElement, 4 GetFirstChildElement,
#                             6 GetNextSiblingElement
#   IUIAutomationElement:     4 GetRuntimeId, 6 FindAll, 16 GetCurrentPattern,
#                             20 get_CurrentProcessId,
#                             21 get_CurrentControlType, 22 LocalizedControlType,
#                             23 get_CurrentName, 29 get_CurrentAutomationId,
#                             30 get_CurrentClassName, 28 get_CurrentIsEnabled,
#                             35 get_CurrentIsPassword, 38 get_CurrentIsOffscreen,
#                             43 get_CurrentBoundingRectangle
#   IUIAutomationValuePattern: 4 get_CurrentValue (read-only; SetValue is
#                             never called, and only non-password controls are read)

_UIA_GET_ROOT_ELEMENT = 5
_UIA_ELEMENT_FROM_HANDLE = 6
_UIA_GET_CONTROL_VIEW_WALKER = 14

_WALKER_GET_FIRST_CHILD = 4
_WALKER_GET_NEXT_SIBLING = 6

_ELEM_GET_CURRENT_CONTROL_TYPE = 21
_ELEM_GET_CURRENT_NAME = 23
_ELEM_GET_CURRENT_AUTOMATION_ID = 29
_ELEM_GET_CURRENT_IS_ENABLED = 28
_ELEM_GET_CURRENT_IS_PASSWORD = 35
_ELEM_GET_CURRENT_IS_OFFSCREEN = 38
_ELEM_GET_CURRENT_BOUNDING_RECTANGLE = 43

_UIA_GET_FOCUSED_ELEMENT = 8
_ELEM_GET_RUNTIME_ID = 4
_ELEM_GET_CURRENT_PATTERN = 16
_VALUE_PATTERN_GET_CURRENT_VALUE = 4


def _guid(text: str) -> Any:
    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def _rect_dict(rect: tuple[int, int, int, int] | None) -> dict[str, int] | None:
    if rect is None:
        return None
    return {"left": rect[0], "top": rect[1], "right": rect[2], "bottom": rect[3]}


def _process_name(pid: int) -> str:
    """Best-effort process image base name (never raises)."""

    if not IS_WINDOWS or pid <= 0:
        return ""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            size = ctypes.c_uint32(520)
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return buffer.value.replace("\\", "/").rsplit("/", 1)[-1].lower()
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


if IS_WINDOWS:  # pragma: no cover - Windows only

    class _SAFEARRAYBOUND(ctypes.Structure):
        _fields_ = [("cElements", ctypes.c_ulong), ("lLbound", ctypes.c_long)]

    class _SAFEARRAY(ctypes.Structure):
        _fields_ = [
            ("cDims", ctypes.c_ushort),
            ("fFeatures", ctypes.c_ushort),
            ("cbElements", ctypes.c_ulong),
            ("cLocks", ctypes.c_ulong),
            ("pvData", ctypes.c_void_p),
            ("rgsabound", _SAFEARRAYBOUND * 1),
        ]

    def _api() -> Any:
        ole32 = ctypes.OleDLL("ole32")
        oleaut32 = ctypes.OleDLL("oleaut32")
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        oleaut32.SysStringLen.argtypes = [ctypes.c_void_p]
        oleaut32.SysStringLen.restype = ctypes.c_uint32
        oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
        oleaut32.SysFreeString.restype = None
        oleaut32.SafeArrayDestroy.argtypes = [ctypes.c_void_p]
        oleaut32.SafeArrayDestroy.restype = ctypes.c_long
        return ole32, oleaut32, user32

    def _call(ptr: int, index: int, restype: Any, *argtypes: Any) -> Any:
        vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])

    def _release(ptr: int) -> None:
        if not ptr:
            return
        vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(ptr)

    def _check(hr: int, where: str) -> None:
        hr &= 0xFFFFFFFF
        if hr & 0x80000000:
            raise UiaError("UIA_CALL_FAILED", f"{where} 失败（HRESULT 0x{hr:08X}）。")

    def _foreground_window(user32: Any) -> tuple[int, str]:
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        hwnd = user32.GetForegroundWindow()
        title = ""
        if hwnd:
            length = max(0, min(_MAX_NAME, user32.GetWindowTextLengthW(hwnd)))
            if length:
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                title = buffer.value[:_MAX_NAME]
        return int(hwnd or 0), title

    class _Session:
        """One COM apartment session that walks the foreground window's control view."""

        def __init__(self) -> None:
            self._ole32, self._oleaut32, _ = _api()
            self._com_initialised = False
            self._uia = 0
            self._walker = 0
            try:
                hr = self._ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
                self._com_initialised = hr in (0, 1)
                instance = ctypes.c_void_p()
                cls = _guid(CLSID_CUIAutomation)
                itf = _guid(IID_IUIAutomation)
                hr = self._ole32.CoCreateInstance(
                    ctypes.byref(cls), None, 1, ctypes.byref(itf), ctypes.byref(instance)
                )
                _check(hr, "CoCreateInstance(CUIAutomation)")
                self._uia = int(instance.value)
                walker = ctypes.c_void_p()
                hr = _call(
                    self._uia, _UIA_GET_CONTROL_VIEW_WALKER, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p)
                )(self._uia, ctypes.byref(walker))
                _check(hr, "get_ControlViewWalker")
                self._walker = int(walker.value)
            except Exception:
                self.__exit__()
                raise

        def __enter__(self) -> "_Session":
            return self

        def __exit__(self, *exc: Any) -> None:
            _release(self._walker)
            self._walker = 0
            _release(self._uia)
            self._uia = 0
            if self._com_initialised:
                self._ole32.CoUninitialize()
                self._com_initialised = False

        def _bstr(self, element: int, index: int) -> str:
            out = ctypes.c_void_p()
            hr = _call(element, index, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(element, ctypes.byref(out))
            if hr < 0 or not out.value:
                return ""
            ptr = int(out.value)
            try:
                length = int(self._oleaut32.SysStringLen(ptr))
                return ctypes.wstring_at(ptr, min(length, 4096)) if length > 0 else ""
            finally:
                self._oleaut32.SysFreeString(ptr)

        def _int(self, element: int, index: int) -> int | None:
            out = ctypes.c_int()
            hr = _call(element, index, ctypes.c_long, ctypes.POINTER(ctypes.c_int))(element, ctypes.byref(out))
            return int(out.value) if hr >= 0 else None

        def _rect(self, element: int) -> tuple[int, int, int, int] | None:
            out = (ctypes.c_long * 4)()
            hr = _call(element, _ELEM_GET_CURRENT_BOUNDING_RECTANGLE, ctypes.c_long, ctypes.c_void_p)(
                element, ctypes.byref(out)
            )
            if hr < 0:
                return None
            return (int(out[0]), int(out[1]), int(out[2]), int(out[3]))

        def runtime_id(self, element: int) -> str:
            """Runtime id as a dotted string; stable for the control's lifetime in a session.

            Returns "" when the provider exposes no runtime id or the SAFEARRAY
            is not a 1-D array of 32-bit integers.
            """

            psa = ctypes.POINTER(_SAFEARRAY)()
            hr = _call(
                element, _ELEM_GET_RUNTIME_ID, ctypes.c_long, ctypes.POINTER(ctypes.POINTER(_SAFEARRAY))
            )(element, ctypes.byref(psa))
            if hr < 0 or not psa:
                return ""
            try:
                array = psa.contents
                if array.cDims != 1 or array.cbElements != 4 or not array.pvData:
                    return ""
                count = min(int(array.rgsabound[0].cElements), _MAX_RUNTIME_ID_INTS)
                if count <= 0:
                    return ""
                values = ctypes.cast(array.pvData, ctypes.POINTER(ctypes.c_int32))
                return ".".join(str(int(values[i])) for i in range(count))[:_MAX_RUNTIME_ID]
            except Exception:
                return ""
            finally:
                self._oleaut32.SafeArrayDestroy(ctypes.cast(psa, ctypes.c_void_p))

        def describe(self, element: int) -> dict[str, Any]:
            control_type = self._int(element, _ELEM_GET_CURRENT_CONTROL_TYPE)
            enabled = self._int(element, _ELEM_GET_CURRENT_IS_ENABLED)
            return sanitize_element(
                {
                    "role": CONTROL_TYPE_NAMES.get(control_type or 0, "custom"),
                    "name": self._bstr(element, _ELEM_GET_CURRENT_NAME),
                    "automation_id": self._bstr(element, _ELEM_GET_CURRENT_AUTOMATION_ID),
                    "runtime_id": self.runtime_id(element),
                    # A failed privacy-property read must neither expose a name
                    # nor authorize ValuePattern reads or keyboard input.
                    "is_password": self._int(element, _ELEM_GET_CURRENT_IS_PASSWORD) != 0,
                    # A failed property read defaults to "enabled" so that a
                    # transient read error does not hide a control; the input
                    # driver still re-checks bounds, window and cursor.
                    "enabled": True if enabled is None else bool(enabled),
                    "offscreen": bool(self._int(element, _ELEM_GET_CURRENT_IS_OFFSCREEN)),
                    "depth": 0,
                    "bounds": _rect_dict(self._rect(element)),
                }
            )

        def focused_element(self) -> int | None:
            """Currently focused element (caller owns it and must release it)."""

            out = ctypes.c_void_p()
            hr = _call(
                self._uia, _UIA_GET_FOCUSED_ELEMENT, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p)
            )(self._uia, ctypes.byref(out))
            if hr < 0 or not out.value:
                return None
            return int(out.value)

        def value_of(self, element: int, max_chars: int = _MAX_VALUE_CHARS) -> str | None:
            """Read-only ValuePattern text of ``element`` (``None`` if unavailable).

            Returns ``None`` when the element exposes no ValuePattern, the read
            fails, or the text is longer than ``max_chars``. Never calls
            ``SetValue``; the caller must already have established that the
            element is not a password field.
            """

            pattern = ctypes.c_void_p()
            hr = _call(
                element, _ELEM_GET_CURRENT_PATTERN, ctypes.c_long, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(element, UIA_VALUE_PATTERN_ID, ctypes.byref(pattern))
            if hr < 0 or not pattern.value:
                return None
            ptr = int(pattern.value)
            try:
                out = ctypes.c_void_p()
                hr = _call(
                    ptr, _VALUE_PATTERN_GET_CURRENT_VALUE, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p)
                )(ptr, ctypes.byref(out))
                if hr < 0:
                    return None
                if not out.value:
                    return ""
                bstr = int(out.value)
                try:
                    length = int(self._oleaut32.SysStringLen(bstr))
                    if length > max_chars:
                        return None
                    return ctypes.wstring_at(bstr, length) if length > 0 else ""
                finally:
                    self._oleaut32.SysFreeString(bstr)
            finally:
                _release(ptr)

        def _next(self, element: int, index: int) -> int | None:
            out = ctypes.c_void_p()
            hr = _call(
                self._walker, index, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(self._walker, element, ctypes.byref(out))
            if hr < 0 or not out.value:
                return None
            return int(out.value)

        def children(self, element: int) -> list[int]:
            """Immediate control-view children (caller owns and releases them)."""

            kids: list[int] = []
            child = self._next(element, _WALKER_GET_FIRST_CHILD)
            while child and len(kids) < 500:
                kids.append(child)
                child = self._next(child, _WALKER_GET_NEXT_SIBLING)
            if child:
                _release(child)
            return kids

        def window_element(self, hwnd: int) -> int:
            if hwnd:
                out = ctypes.c_void_p()
                hr = _call(
                    self._uia, _UIA_ELEMENT_FROM_HANDLE, ctypes.c_long,
                    ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                )(self._uia, ctypes.c_void_p(hwnd), ctypes.byref(out))
                if hr >= 0 and out.value:
                    return int(out.value)
            root = ctypes.c_void_p()
            hr = _call(
                self._uia, _UIA_GET_ROOT_ELEMENT, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p)
            )(self._uia, ctypes.byref(root))
            if hr >= 0 and root.value:
                return int(root.value)
            raise UiaError("UIA_NO_ROOT", "无法取得 UIA 窗口元素。")

    def _observe_foreground_now(max_depth: int, max_elements: int) -> dict[str, Any]:
        """Read a bounded, redacted control tree of the foreground window.

        Raises ``UiaError`` with a stable code when UIA is unavailable.
        """

        max_depth = max(1, min(int(max_depth), 12))
        max_elements = max(1, min(int(max_elements), 200))
        _, _, user32 = _api()
        hwnd, title = _foreground_window(user32)
        screen = {
            "width": int(user32.GetSystemMetrics(0)),
            "height": int(user32.GetSystemMetrics(1)),
        }
        try:
            with _Session() as session:
                window = session.window_element(hwnd)
                try:
                    root_info = session.describe(window)
                    raw_elements, truncated = walk_tree(
                        window,
                        describe=session.describe,
                        children=session.children,
                        release=_release,
                        max_depth=max_depth,
                        max_elements=max_elements,
                    )
                finally:
                    _release(window)
        except UiaError:
            raise
        except OSError as exc:
            raise UiaError("UIA_UNAVAILABLE", f"UIA 会话不可用：{exc}") from exc
        elements, shaped_truncated = shape_elements(raw_elements, max_elements=max_elements)
        pid = 0
        if hwnd:
            user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            user32.GetWindowThreadProcessId.restype = ctypes.c_uint32
            pid_box = ctypes.c_uint32()
            user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid_box))
            pid = int(pid_box.value)
        return {
            "hwnd": hwnd,
            "title": title,
            "pid": pid,
            "process": _process_name(pid),
            "screen": screen,
            "root": root_info,
            "elements": elements,
            "truncated": bool(truncated or shaped_truncated),
        }

    def observe_foreground(
        max_depth: int = 10, max_elements: int = 80, timeout: float | None = DEFAULT_OBSERVE_TIMEOUT
    ) -> dict[str, Any]:
        """Bounded read with a wall-clock timeout (``UIA_TIMEOUT`` on expiry)."""

        try:
            return run_with_timeout(lambda: _observe_foreground_now(max_depth, max_elements), timeout)
        except TimeoutError as exc:
            raise UiaError(
                "UIA_TIMEOUT",
                f"UI Automation 观察超时（{timeout:g} 秒）：目标应用可能无响应，已放弃本次观察。",
            ) from exc

    def read_focus(timeout: float = DEFAULT_OBSERVE_TIMEOUT) -> dict[str, Any] | None:
        """Identity only. Never reads ValuePattern, even on editable fields."""
        def read():
            with _Session() as session:
                element = session.focused_element()
                if not element:
                    return None
                try:
                    return session.describe(element)
                finally:
                    _release(element)
        try:
            return run_with_timeout(read, timeout)
        except TimeoutError as exc:
            raise UiaError("UIA_TIMEOUT", "焦点读取超时。") from exc
        except OSError as exc:
            raise UiaError("UIA_UNAVAILABLE", "焦点读取失败。") from exc

    def _read_focused_value_now(fingerprint: tuple[str, str, str], max_chars: int) -> str | None:
        with _Session() as session:
            element = session.focused_element()
            if not element:
                return None
            try:
                info = session.describe(element)
                if not is_expected_readback_target(info, fingerprint):
                    return None
                return session.value_of(element, max_chars)
            finally:
                _release(element)

    def read_focused_value(
        fingerprint: tuple[str, str, str],
        *,
        max_chars: int = _MAX_VALUE_CHARS,
        timeout: float | None = DEFAULT_OBSERVE_TIMEOUT,
    ) -> str | None:
        """Read-only ValuePattern text of the focused control, or ``None``.

        ``None`` means "cannot verify": the focused control is not the expected
        element (role, name, automation_id), is a password field, exposes no
        ValuePattern, its text is longer than ``max_chars``, or the read failed
        or timed out. The text is returned to the caller only; it is never
        logged and never part of an exception message.
        """

        try:
            return run_with_timeout(lambda: _read_focused_value_now(fingerprint, max_chars), timeout)
        except Exception:
            return None

else:  # pragma: no cover - non-Windows

    def observe_foreground(
        max_depth: int = 10, max_elements: int = 80, timeout: float | None = DEFAULT_OBSERVE_TIMEOUT
    ) -> dict[str, Any]:
        raise UiaError("UNSUPPORTED_PLATFORM", "Windows UIA 观察仅在 Windows 上可用。")

    def read_focused_value(
        fingerprint: tuple[str, str, str],
        *,
        max_chars: int = _MAX_VALUE_CHARS,
        timeout: float | None = DEFAULT_OBSERVE_TIMEOUT,
    ) -> str | None:
        return None
