"""Global hotkeys (Windows ``RegisterHotKey``): emergency stop and summon.

Two local controls share one listener implementation:

* Emergency stop (deny-only): pressing the hotkey invokes
  ``ControlPlane.emergency_stop()``, which stops every active task
  immediately. It can never start, resume, approve or type anything
  (``docs/adr/0009-emergency-stop-hotkey.md``).
* Summon: pressing the hotkey only opens the local console overlay page
  (``http://127.0.0.1:<port>/?overlay=1``) in the default browser. It can
  never create, approve or execute a task; every action still happens
  through the console UI and its existing approval flow
  (``docs/adr/0011-summon-hotkey-overlay.md``).

* ``user32.RegisterHotKey(NULL, id, mods | MOD_NOREPEAT, vk)`` is registered on
  a dedicated thread that owns the message loop; ``WM_HOTKEY`` is delivered to
  that thread's queue. No window is created, no keyboard hook is installed and
  no administrator rights are requested.
* Registration failure (for example another program already owns the
  combination) is reported in ``status()``; the server keeps running without a
  shortcut and never silently picks a different combination.
* ``stop()`` posts ``WM_QUIT`` to the listener thread; the thread unregisters
  the hotkey in its ``finally`` block before exiting.

Pure helpers (``parse_hotkey``, ``Hotkey``) are platform independent so they
can be unit-tested on any host. The listener and ``probe_hotkey`` only run on
Windows and fail with ``UNSUPPORTED_PLATFORM`` elsewhere.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import webbrowser
from abc import ABC, abstractmethod
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, Callable

from .domain import isoformat

logger = logging.getLogger("handrail.hotkey")

IS_WINDOWS = sys.platform == "win32"

DEFAULT_HOTKEY = "ctrl+alt+shift+escape"
DEFAULT_SUMMON_HOTKEY = "ctrl+alt+space"
OFF_VALUES = frozenset({"off", "none", "disabled"})

# Win32 constants (RegisterHotKey / message loop).
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
PM_NOREMOVE = 0x0000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

# Per-thread hotkey ids (hwnd is NULL, so ids only need to be unique per thread;
# the probe uses a different id so it can never be confused with a listener).
_LISTENER_HOTKEY_ID = 0x4A52
_SUMMON_HOTKEY_ID = 0x4A54
_PROBE_HOTKEY_ID = 0x4A53

MODIFIER_ORDER = ("ctrl", "alt", "shift")
_MODIFIER_ALIASES = {"control": "ctrl"}
_UNSUPPORTED_MODIFIERS = frozenset({"win", "meta", "super"})
_KEY_ALIASES = {"esc": "escape"}


def _build_key_vk() -> dict[str, int]:
    table: dict[str, int] = {}
    for letter in "abcdefghijklmnopqrstuvwxyz":
        table[letter] = ord(letter.upper())
    for digit in "0123456789":
        table[digit] = ord(digit)
    for index in range(1, 12):  # F1–F11; F12 is reserved for the debugger.
        table[f"f{index}"] = 0x70 + index - 1
    table["escape"] = 0x1B
    table["space"] = 0x20
    return table


KEY_VK: dict[str, int] = _build_key_vk()
_ALLOWED_KEYS_TEXT = "A–Z、0–9、F1–F11、Escape、Space"


class HotkeyError(ValueError):
    """Typed refusal for hotkey parsing or registration."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def hotkey_supported() -> bool:
    """True when the standard-library RegisterHotKey listener can run here."""

    return IS_WINDOWS


@dataclass(frozen=True)
class Hotkey:
    """One parsed global shortcut: at least one modifier and exactly one key."""

    modifiers: frozenset[str]
    key: str

    @property
    def spec(self) -> str:
        """Canonical lowercase spec, e.g. ``ctrl+alt+shift+escape``."""

        ordered = [name for name in MODIFIER_ORDER if name in self.modifiers]
        return "+".join([*ordered, self.key])

    @property
    def display(self) -> str:
        """Human-readable label, e.g. ``Ctrl+Alt+Shift+Escape``."""

        names = {"escape": "Escape", "space": "Space"}
        parts = [name.capitalize() for name in MODIFIER_ORDER if name in self.modifiers]
        parts.append(names.get(self.key, self.key.upper()))
        return "+".join(parts)

    @property
    def win32_modifiers(self) -> int:
        value = 0
        if "ctrl" in self.modifiers:
            value |= MOD_CONTROL
        if "alt" in self.modifiers:
            value |= MOD_ALT
        if "shift" in self.modifiers:
            value |= MOD_SHIFT
        return value

    @property
    def win32_vk(self) -> int:
        return KEY_VK[self.key]


def parse_hotkey(spec: Any) -> Hotkey:
    """Parse a ``+``-separated hotkey spec such as ``ctrl+alt+shift+escape``.

    At least one of ctrl/alt/shift is required and exactly one key from
    A–Z, 0–9, F1–F11, Escape or Space must be present. Order and case do not
    matter; the canonical ``Hotkey.spec`` is deterministic.
    """

    if not isinstance(spec, str) or not spec.strip():
        raise HotkeyError(
            "INVALID_HOTKEY",
            f"热键格式无效；示例：{DEFAULT_HOTKEY}（修饰键 ctrl/alt/shift + 按键 {_ALLOWED_KEYS_TEXT}）。",
        )
    tokens = [token.strip().lower() for token in spec.split("+")]
    if any(not token for token in tokens):
        raise HotkeyError("INVALID_HOTKEY", f"热键格式无效：存在空的键位分段；示例：{DEFAULT_HOTKEY}。")
    modifiers: set[str] = set()
    keys: list[str] = []
    for token in tokens:
        if token in _UNSUPPORTED_MODIFIERS:
            raise HotkeyError("INVALID_HOTKEY", "不支持 win/meta 修饰键；可用修饰键：ctrl、alt、shift。")
        token = _MODIFIER_ALIASES.get(token, token)
        if token in MODIFIER_ORDER:
            if token in modifiers:
                raise HotkeyError("INVALID_HOTKEY", f"修饰键重复：{token}。")
            modifiers.add(token)
            continue
        normalized = _KEY_ALIASES.get(token, token)
        if normalized not in KEY_VK:
            raise HotkeyError(
                "INVALID_HOTKEY",
                f"不支持的按键：{token}；可用按键：{_ALLOWED_KEYS_TEXT}。",
            )
        keys.append(normalized)
    if not modifiers:
        raise HotkeyError("INVALID_HOTKEY", "热键至少需要一个修饰键（ctrl / alt / shift）。")
    if len(keys) != 1:
        raise HotkeyError("INVALID_HOTKEY", "热键必须且只能包含一个非修饰键。")
    return Hotkey(modifiers=frozenset(modifiers), key=keys[0])


def parse_hotkey_setting(value: str) -> Hotkey | None:
    """Parse a CLI setting: ``off``/``none``/``disabled`` disables the listener."""

    if isinstance(value, str) and value.strip().lower() in OFF_VALUES:
        return None
    return parse_hotkey(value)


def _registration_failure(
    error_code: int, fallback: str = "仍可从控制台停止任务"
) -> tuple[str, str]:
    if error_code == ERROR_HOTKEY_ALREADY_REGISTERED:
        return (
            "HOTKEY_ALREADY_REGISTERED",
            f"该组合键已被其他程序注册占用（Win32 1409）；未注册全局热键，{fallback}。",
        )
    return (
        "HOTKEY_REGISTRATION_FAILED",
        f"RegisterHotKey 失败（Win32 错误 {error_code}）；未注册全局热键，{fallback}。",
    )


def validate_hotkey_pair(stop: Hotkey | None, summon: Hotkey | None) -> None:
    """Refuse identical stop/summon combinations before either is registered.

    The two controls must never share one combination: a press could not be
    attributed to a single intent, and the second ``RegisterHotKey`` would
    fail with Win32 1409 anyway. Either side may be ``None`` (disabled).
    """

    if stop is not None and summon is not None and stop.spec == summon.spec:
        raise HotkeyError(
            "HOTKEY_CONFLICT",
            f"紧急停止热键与唤起热键不能相同（均为 {stop.display}）；"
            "请用 --stop-hotkey 或 --summon-hotkey 改成不同组合，或用 off 关闭其一。",
        )


def overlay_url(port: int) -> str:
    """Loopback console overlay URL opened by the summon hotkey."""

    return f"http://127.0.0.1:{int(port)}/?overlay=1"


def open_overlay(port: int, opener: Callable[[str], Any] | None = None) -> str:
    """Open the local overlay page; the summon hotkey's only effect.

    This never creates, approves or executes a task: it hands one loopback
    URL to the default browser (``webbrowser.open`` unless a test injects an
    opener) and returns that URL.
    """

    url = overlay_url(port)
    (opener or webbrowser.open)(url)
    return url


if IS_WINDOWS:  # pragma: no cover - Windows-only ctypes bindings

    def _load_user32() -> Any:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        user32.RegisterHotKey.restype = ctypes.c_int
        user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.UnregisterHotKey.restype = ctypes.c_int
        user32.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        user32.PeekMessageW.restype = ctypes.c_int
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        user32.GetMessageW.restype = ctypes.c_int
        user32.PostThreadMessageW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.PostThreadMessageW.restype = ctypes.c_int
        return user32

    def _current_thread_id() -> int:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentThreadId.restype = ctypes.c_uint
        return int(kernel32.GetCurrentThreadId())


class HotkeyBackend(ABC):
    """Port for a global-hotkey backend (ADR 0027, spec 5.2).

    Concrete implementations register a global shortcut and report registration
    status honestly. The two controls built on this port stay deny-only for the
    emergency stop: a press can stop tasks but can never start, resume, approve
    or type anything.
    """

    @abstractmethod
    def start(self, wait_timeout: float = 2.0) -> bool:
        """Register the shortcut; return True only when it is active."""

        raise NotImplementedError

    @abstractmethod
    def stop(self, timeout: float = 2.0) -> None:
        """Release the registration (idempotent, safe before ``start``)."""

        raise NotImplementedError

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Report support/enabled/registration error honestly (never raises)."""

        raise NotImplementedError


class GlobalHotkey(HotkeyBackend):
    """Register one global hotkey on Windows and call ``on_trigger`` when pressed.

    Shared listener for the emergency-stop and summon controls. The callback
    is fixed at construction; subclasses pin down what a press may do.
    """

    def __init__(
        self,
        hotkey: str | Hotkey,
        on_trigger: Callable[[], Any] | None = None,
        *,
        label: str = "全局热键",
        fallback: str = "仍可从控制台停止任务",
        thread_name: str = "handrail-hotkey",
        hotkey_id: int = _LISTENER_HOTKEY_ID,
        callback_error_message: str = "热键回调执行失败；详情见本地日志。",
    ) -> None:
        self.hotkey = parse_hotkey(hotkey) if isinstance(hotkey, str) else hotkey
        self._on_trigger = on_trigger
        self._label = label
        self._fallback = fallback
        self._thread_name = thread_name
        self._hotkey_id = hotkey_id
        self._callback_error_message = callback_error_message
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._active = False
        self._trigger_count = 0
        self._last_triggered_at: str | None = None
        self._error_code: str | None = None
        self._error_message: str | None = None
        self._callback_error: str | None = None

    # --------------------------------------------------------------- lifecycle
    def start(self, wait_timeout: float = 2.0) -> bool:
        """Register the hotkey on a dedicated listener thread; True when active."""

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._active
            self._error_code = None
            self._error_message = None
            self._callback_error = None
            if not IS_WINDOWS:
                self._error_code = "UNSUPPORTED_PLATFORM"
                self._error_message = f"{self._label}当前仅支持 Windows。"
                return False
            self._ready.clear()
            thread = threading.Thread(target=self._listen, name=self._thread_name, daemon=True)
            self._thread = thread
            thread.start()
        self._ready.wait(wait_timeout)
        with self._lock:
            return self._active

    def stop(self, timeout: float = 2.0) -> None:
        """Ask the listener thread to exit (WM_QUIT) and wait for it to unregister."""

        with self._lock:
            thread = self._thread
            thread_id = self._thread_id
            self._thread = None
        if thread is None:
            return
        if thread.is_alive() and thread_id and IS_WINDOWS:
            try:
                user32 = _load_user32()
                user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            except Exception:  # pragma: no cover - defensive containment
                logger.warning("Could not post WM_QUIT to the hotkey listener thread")
        if thread is not threading.current_thread():
            thread.join(timeout)
        with self._lock:
            self._active = False

    # ---------------------------------------------------------------- trigger
    def trigger(self) -> None:
        """Record one hotkey press and invoke the callback; never raises.

        The listener calls this on ``WM_HOTKEY``; tests (and any future
        alternate backend) drive the same code path directly.
        """

        callback = self._on_trigger
        with self._lock:
            self._trigger_count += 1
            self._last_triggered_at = isoformat()
        if callback is None:
            return
        try:
            callback()
        except Exception:
            logger.exception("Global hotkey callback failed (%s)", self._label)
            with self._lock:
                self._callback_error = self._callback_error_message
        else:
            with self._lock:
                self._callback_error = None

    # ----------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "supported": IS_WINDOWS,
                "enabled": self._active,
                "hotkey": self.hotkey.spec,
                "hotkey_label": self.hotkey.display,
                "trigger_count": self._trigger_count,
                "last_triggered_at": self._last_triggered_at,
                "error_code": self._error_code,
                "error_message": self._callback_error or self._error_message,
            }

    # ---------------------------------------------------------------- internal
    def _listen(self) -> None:  # pragma: no cover - Windows-only thread body
        user32 = _load_user32()
        msg = wintypes.MSG()
        # Create this thread's message queue before anyone posts to it.
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        with self._lock:
            self._thread_id = _current_thread_id()
        registered = bool(
            user32.RegisterHotKey(
                None,
                self._hotkey_id,
                self.hotkey.win32_modifiers | MOD_NOREPEAT,
                self.hotkey.win32_vk,
            )
        )
        if not registered:
            code, message = _registration_failure(int(ctypes.get_last_error()), self._fallback)
            with self._lock:
                self._active = False
                self._error_code = code
                self._error_message = message
            self._ready.set()
            return
        with self._lock:
            self._active = True
        self._ready.set()
        try:
            while True:
                result = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if result <= 0:  # 0 = WM_QUIT, -1 = error
                    break
                if int(msg.message) == WM_HOTKEY and int(msg.wParam) == self._hotkey_id:
                    self.trigger()
        finally:
            user32.UnregisterHotKey(None, self._hotkey_id)
            with self._lock:
                self._active = False


class EmergencyHotkey(GlobalHotkey):
    """Deny-only emergency stop: a press can only stop tasks, never start one."""

    def __init__(self, hotkey: str | Hotkey = DEFAULT_HOTKEY, on_trigger: Callable[[], Any] | None = None) -> None:
        super().__init__(
            hotkey,
            on_trigger,
            label="全局紧急停止热键",
            fallback="仍可从控制台停止任务",
            thread_name="handrail-hotkey",
            hotkey_id=_LISTENER_HOTKEY_ID,
            callback_error_message="紧急停止回调执行失败；详情见本地日志。",
        )


class SummonHotkey(GlobalHotkey):
    """Summon overlay: a press only opens the local console overlay page.

    The callback is wired by the CLI to ``open_overlay(port)``; this class
    itself has no access to the control plane, so it cannot create, approve
    or execute a task.
    """

    def __init__(self, hotkey: str | Hotkey = DEFAULT_SUMMON_HOTKEY, on_trigger: Callable[[], Any] | None = None) -> None:
        super().__init__(
            hotkey,
            on_trigger,
            label="全局唤起热键",
            fallback="仍可手动打开本机控制台",
            thread_name="handrail-summon-hotkey",
            hotkey_id=_SUMMON_HOTKEY_ID,
            callback_error_message="唤起悬浮窗回调执行失败；详情见本地日志。",
        )


def probe_hotkey(hotkey: str | Hotkey = DEFAULT_HOTKEY) -> dict[str, Any]:
    """Check whether the combination can be registered right now (register + unregister).

    Used by ``handrail doctor``. The check is brief and leaves no registration
    behind; a combination held by another program (including a running
    ``handrail serve``) reports ``HOTKEY_ALREADY_REGISTERED``.
    """

    parsed = parse_hotkey(hotkey) if isinstance(hotkey, str) else hotkey
    result: dict[str, Any] = {
        "hotkey": parsed.spec,
        "supported": IS_WINDOWS,
        "available": False,
        "error_code": None,
        "error_message": None,
    }
    if not IS_WINDOWS:
        result["error_code"] = "UNSUPPORTED_PLATFORM"
        result["error_message"] = "全局紧急停止热键当前仅支持 Windows。"
        return result
    user32 = _load_user32()
    msg = wintypes.MSG()
    user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
    registered = bool(
        user32.RegisterHotKey(
            None,
            _PROBE_HOTKEY_ID,
            parsed.win32_modifiers | MOD_NOREPEAT,
            parsed.win32_vk,
        )
    )
    if not registered:
        code, message = _registration_failure(int(ctypes.get_last_error()))
        result["error_code"] = code
        result["error_message"] = message
        return result
    user32.UnregisterHotKey(None, _PROBE_HOTKEY_ID)
    result["available"] = True
    return result

class _StubHotkeyBackend(HotkeyBackend):
    """Honest stub for a platform whose global-hotkey backend is not shipping yet.

    It never claims a registration it does not have: on the target platform it
    reports ``HOTKEY_BACKEND_UNAVAILABLE`` (backend not implemented/validated);
    on any other platform it reports ``UNSUPPORTED_PLATFORM``. ``start`` always
    returns ``False`` so callers fall back to the console.
    """

    platform_label = "该平台"

    def __init__(
        self,
        hotkey: str | Hotkey = DEFAULT_HOTKEY,
        on_trigger: Callable[[], Any] | None = None,
        *,
        label: str = "全局热键",
    ) -> None:
        self.hotkey = parse_hotkey(hotkey) if isinstance(hotkey, str) else hotkey
        self._on_trigger = on_trigger
        self._label = label
        self._enabled = False
        self._trigger_count = 0
        self._last_triggered_at: str | None = None
        self._error_code: str | None = None
        self._error_message: str | None = None

    def _on_target_platform(self) -> bool:
        raise NotImplementedError

    def start(self, wait_timeout: float = 2.0) -> bool:
        self._enabled = False
        if not self._on_target_platform():
            self._error_code = "UNSUPPORTED_PLATFORM"
            self._error_message = f"{self._label}当前仅支持 {self.platform_label}。"
            return False
        self._error_code = "HOTKEY_BACKEND_UNAVAILABLE"
        self._error_message = (
            f"{self._label}的 {self.platform_label}全局热键后端尚未实测/实现，无法注册；仍可从控制台停止任务。"
        )
        return False


    def stop(self, timeout: float = 2.0) -> None:
        self._enabled = False

    def status(self) -> dict[str, Any]:
        supported = self._on_target_platform()
        return {
            "supported": supported,
            "enabled": self._enabled,
            "hotkey": self.hotkey.spec,
            "hotkey_label": self.hotkey.display,
            "trigger_count": self._trigger_count,
            "last_triggered_at": self._last_triggered_at,
            "error_code": self._error_code,
            "error_message": self._error_message,
            "reason": self._error_message,
        }


class MacHotkey(_StubHotkeyBackend):
    """macOS global-hotkey backend stub (Carbon/EventTap, honest unavailable)."""

    platform_label = "macOS"

    def _on_target_platform(self) -> bool:
        return sys.platform == "darwin"


class LinuxHotkey(_StubHotkeyBackend):
    """Linux global-hotkey backend stub (X11 XGrabKey, honest unavailable)."""

    platform_label = "Linux"

    def _on_target_platform(self) -> bool:
        return sys.platform.startswith("linux")

