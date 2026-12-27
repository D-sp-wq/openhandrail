"""Desktop-only registrations. A task can reference an alias, never a path or HWND."""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import subprocess
from pathlib import Path

from .windows_input import SYSTEM_APPS, InputError
from .windows_uia import _process_name


class Program:
    def __init__(self, value):
        path = Path(value)
        if not path.is_absolute() or value.startswith(("\\\\", "//")) or not path.is_file():
            raise ValueError("请指定本地完整 EXE 路径，不允许参数或网络路径。")
        self.path = path.resolve(strict=True)
        if self.path.suffix.lower() != ".exe" or str(self.path).startswith("\\\\"):
            raise ValueError("只支持本地 EXE 文件。")
        self.name = self.path.name.lower()
        self.digest = self._digest()

    def _digest(self):
        with self.path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").digest()

    def activate(self, cancel):
        if self.path.resolve(strict=True) != self.path or self._digest() != self.digest or cancel.is_set():
            raise InputError("APP_CHANGED", "程序已变更或任务已取消，未启动。")
        return subprocess.Popen([str(self.path)], cwd=self.path.parent, shell=False)


class Window:
    """Pin a visible top-level window to a running process for this session."""
    def __init__(self, value):
        if os.name != "nt" or not re.fullmatch(r"[1-9][0-9]{0,9}", value) or int(value) > 0xffffffff:
            raise ValueError("请用十进制指定 Windows 主窗口句柄。")
        self.hwnd = int(value)
        self.user = ctypes.WinDLL("user32")
        self.kernel = ctypes.WinDLL("kernel32")
        self.kernel.OpenProcess.restype = ctypes.c_void_p
        self.user.GetAncestor.restype = ctypes.c_void_p
        self.pid = self.owner()
        self.name = _process_name(self.pid).lower() if self.pid else ""
        if not self.name or self.user.GetAncestor(ctypes.c_void_p(self.hwnd), 2) != self.hwnd:
            raise ValueError("目标必须是可见的应用主窗口。")
        self.handle = self.kernel.OpenProcess(0x100000, False, self.pid)
        if not self.handle:
            raise ValueError("无法验证目标进程。")

    def __del__(self):
        if getattr(self, "handle", None):
            self.kernel.CloseHandle(ctypes.c_void_p(self.handle))

    def owner(self):
        pid = ctypes.c_ulong()
        hwnd = ctypes.c_void_p(self.hwnd)
        if self.user.IsWindowVisible(hwnd):
            self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def poll(self):
        alive = self.kernel.WaitForSingleObject(ctypes.c_void_p(self.handle), 0) == 258
        return None if alive and self.owner() == self.pid else 1

    def activate(self, cancel):
        hwnd = ctypes.c_void_p(self.hwnd)
        if self.poll() is not None or cancel.is_set():
            raise InputError("TARGET_WINDOW_CHANGED", "已授权窗口关闭或任务已取消。")
        if self.user.IsIconic(hwnd):
            self.user.ShowWindowAsync(hwnd, 9)
        self.user.SetForegroundWindow(hwnd)
        return self


def registrations(programs, windows):
    result = {}
    for entries, factory in ((programs, Program), (windows, Window)):
        for item in entries:
            alias, sep, value = item.partition("=")
            if (not sep or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", alias)
                    or alias in SYSTEM_APPS or alias in result):
                raise ValueError("请使用不重复的小写应用别名，例如 editor=目标。")
            try:
                result[alias] = factory(value)
            except OSError as error:
                raise ValueError(f"无法验证应用 {alias}。") from error
    return result
