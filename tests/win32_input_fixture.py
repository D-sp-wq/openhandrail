"""Native Win32 window used only by the opt-in real-input integration test.

It hosts an EDIT control, a password EDIT control and a BUTTON, and runs its
own message loop on a background thread so the test thread can inject input
with SendInput while messages are still pumped. Text is read back with
WM_GETTEXT and button clicks with WM_COMMAND (no clipboard, no screenshot).

This module is imported lazily by the live test; it must not be imported on
non-Windows platforms.
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_SETTEXT = 0x000C

BN_CLICKED = 0
EN_SETFOCUS = 0x0100

WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_BORDER = 0x00800000
WS_TABSTOP = 0x00010000
WS_DISABLED = 0x08000000
ES_AUTOHSCROLL = 0x0080
ES_PASSWORD = 0x0020
SW_RESTORE = 9
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040

ID_EDIT = 101
ID_BUTTON = 102
ID_PASSWORD = 103
ID_DISABLED_BUTTON = 104

user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.HideCaret.argtypes = [wintypes.HWND]
user32.RegisterClassExW.argtypes = [ctypes.c_void_p]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UpdateWindow.argtypes = [wintypes.HWND]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = LRESULT
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.SetFocus.argtypes = [wintypes.HWND]
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class InputFixtureWindow:
    """Top-level window with edit, password edit and button controls."""

    TITLE = "OpenHandrail 输入测试窗口"
    CLASS_NAME = "OpenHandrailInputFixtureWindow"

    def __init__(self, *, include_password: bool = True, hide_caret: bool = False) -> None:
        self.hide_caret = hide_caret
        self.include_password = include_password
        self.hwnd = 0
        self.edit = 0
        self.password = 0
        self.button = 0
        self.disabled_button = 0
        self.clicks = 0
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread: threading.Thread | None = None
        self._proc = WNDPROC(self._wndproc)

    # ---------------------------------------------------------- window proc
    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_COMMAND:
            control_id = int(wparam) & 0xFFFF
            code = (int(wparam) >> 16) & 0xFFFF
            if self.hide_caret and control_id == ID_EDIT and code == EN_SETFOCUS and lparam == self.edit:
                # Keep the test window static across byte-for-byte preview checks.
                user32.HideCaret(self.edit)
            if control_id == ID_BUTTON and code == BN_CLICKED:
                with self._lock:
                    self.clicks += 1
                return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    # -------------------------------------------------------------- lifecycle
    def start(self, timeout: float = 5.0) -> "InputFixtureWindow":
        self._thread = threading.Thread(target=self._run, name="handrail-input-fixture", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise AssertionError("Win32 fixture window was not created in time")
        if self._error is not None:
            raise AssertionError(f"Win32 fixture window failed: {self._error!r}")
        return self

    def _run(self) -> None:
        try:
            hinstance = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinstance
            wc.hCursor = user32.LoadCursorW(None, ctypes.cast(32512, wintypes.LPCWSTR))  # IDC_ARROW
            wc.hbrBackground = wintypes.HBRUSH(6)  # COLOR_WINDOW + 1
            # Each fixture has its own ctypes callback. Reusing a registered
            # class can dispatch messages to a previous, freed callback.
            class_name = f"{self.CLASS_NAME}_{id(self)}"
            wc.lpszClassName = class_name
            if not user32.RegisterClassExW(ctypes.byref(wc)):
                raise OSError(f"RegisterClassExW failed: {ctypes.get_last_error()}")
            self.hwnd = int(
                user32.CreateWindowExW(
                    0, class_name, self.TITLE, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                    260, 160, 720, 420, None, None, hinstance, None,
                )
                or 0
            )
            if not self.hwnd:
                raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")
            self.edit = int(
                user32.CreateWindowExW(
                    0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | ES_AUTOHSCROLL | WS_TABSTOP,
                    20, 20, 420, 28, self.hwnd, wintypes.HMENU(ID_EDIT), hinstance, None,
                )
                or 0
            )
            if self.include_password:
                self.password = int(
                    user32.CreateWindowExW(
                        0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER | ES_PASSWORD | WS_TABSTOP,
                        20, 60, 420, 28, self.hwnd, wintypes.HMENU(ID_PASSWORD), hinstance, None,
                    )
                    or 0
                )
            self.button = int(
                user32.CreateWindowExW(
                    0, "BUTTON", "确定", WS_CHILD | WS_VISIBLE | WS_TABSTOP,
                    20, 100, 120, 32, self.hwnd, wintypes.HMENU(ID_BUTTON), hinstance, None,
                )
                or 0
            )
            self.disabled_button = int(
                user32.CreateWindowExW(
                    0, "BUTTON", "不可用", WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_DISABLED,
                    160, 100, 120, 32, self.hwnd, wintypes.HMENU(ID_DISABLED_BUTTON), hinstance, None,
                )
                or 0
            )
            if not (self.edit and (self.password or not self.include_password) and self.button and self.disabled_button):
                raise OSError(f"child control creation failed: {ctypes.get_last_error()}")
            user32.ShowWindow(self.hwnd, SW_RESTORE)
            user32.UpdateWindow(self.hwnd)
        except BaseException as exc:  # pragma: no cover - only on broken desktops
            self._error = exc
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnregisterClassW(class_name, hinstance)

    def close(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    # ----------------------------------------------------------- interaction
    def bring_to_front(self) -> bool:
        """Best-effort foreground activation; returns False when Windows refuses."""

        if not self.hwnd:
            return False
        user32.ShowWindow(self.hwnd, SW_RESTORE)
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.SetWindowPos(self.hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if int(user32.GetForegroundWindow() or 0) == self.hwnd:
                return True
            user32.SetForegroundWindow(self.hwnd)
            if int(user32.GetForegroundWindow() or 0) == self.hwnd:
                return True
            foreground = user32.GetForegroundWindow()
            if foreground:
                fg_thread = user32.GetWindowThreadProcessId(foreground, None)
                current = kernel32.GetCurrentThreadId()
                if fg_thread and fg_thread != current:
                    user32.AttachThreadInput(current, fg_thread, True)
                    try:
                        user32.BringWindowToTop(self.hwnd)
                        user32.SetForegroundWindow(self.hwnd)
                        user32.SetFocus(self.hwnd)
                    finally:
                        user32.AttachThreadInput(current, fg_thread, False)
            if int(user32.GetForegroundWindow() or 0) == self.hwnd:
                return True
            # A synthetic Alt tap clears the foreground lock in many session states.
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 0x0002, 0)
            user32.SetForegroundWindow(self.hwnd)
            time.sleep(0.05)
        return int(user32.GetForegroundWindow() or 0) == self.hwnd

    def _text_of(self, control: int) -> str:
        length = int(user32.SendMessageW(control, WM_GETTEXTLENGTH, 0, 0))
        buffer = ctypes.create_unicode_buffer(length + 2)
        user32.SendMessageW(control, WM_GETTEXT, length + 1, ctypes.addressof(buffer))
        return buffer.value

    def text(self) -> str:
        return self._text_of(self.edit)

    def password_text(self) -> str:
        return self._text_of(self.password)

    def click_count(self) -> int:
        with self._lock:
            return self.clicks

    def set_button_text(self, text: str) -> None:
        """Rename the enabled button (used to prove runtime-id identity survives a rename)."""
        buffer = ctypes.create_unicode_buffer(text)
        user32.SendMessageW(self.button, WM_SETTEXT, 0, ctypes.addressof(buffer))

    def clear(self) -> None:
        empty = ctypes.create_unicode_buffer("")
        user32.SendMessageW(self.edit, WM_SETTEXT, 0, ctypes.addressof(empty))
        user32.SendMessageW(self.password, WM_SETTEXT, 0, ctypes.addressof(empty))
        with self._lock:
            self.clicks = 0
