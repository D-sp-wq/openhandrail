"""One-shot local foreground capture. The .NET helper owns all unmasked pixels."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from ..domain import AppError, VisionFrame
from .windows_uia import UiaError, observe_foreground

# 视觉输入帧上限（ADR 0017）：助手已把预览长边缩到 1280，这里限制单帧解码字节数与每任务帧数。
VISION_FRAME_MAX_EDGE = 1280
MAX_VISION_FRAME_BYTES = 400 * 1024
MAX_VISION_FRAMES_PER_TASK = 8
_JPEG_MAGIC = b"\xff\xd8\xff"


def build_vision_frame(result: dict[str, Any], *, app: str = "") -> tuple[VisionFrame | None, str]:
    """Decode the helper's in-memory JPEG preview into a bounded VisionFrame.

    Fail closed: missing, malformed, non-JPEG or oversize frames return
    ``(None, reason)`` so planning degrades to no-image instead of failing.
    """

    raw_b64 = result.get("jpeg")
    if not isinstance(raw_b64, str) or not raw_b64:
        return None, "FRAME_EMPTY"
    try:
        raw = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError):
        return None, "FRAME_INVALID"
    if not raw.startswith(_JPEG_MAGIC):
        return None, "FRAME_INVALID"
    if len(raw) > MAX_VISION_FRAME_BYTES:
        return None, "FRAME_TOO_LARGE"
    width, height = result.get("width"), result.get("height")
    for value in (width, height):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= 16384:
            return None, "FRAME_INVALID"
    return (
        VisionFrame(
            mime="image/jpeg",
            data_b64=raw_b64,
            width=width,
            height=height,
            sha256=hashlib.sha256(raw).hexdigest(),
            byte_size=len(raw),
            app=app,
        ),
        "ok",
    )


def helper_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "WindowVision.exe"
    return Path(__file__).resolve().parents[3] / "build/vision/WindowVision.exe"


def parse_mask(value: str) -> tuple[int, int, int, int]:
    if not re.fullmatch(r"\d{1,4}(,\d{1,4}){3}", value, re.ASCII):
        raise ValueError("遮罩格式为 x,y,宽,高，使用客户区像素。")
    x, y, width, height = map(int, value.split(","))
    if not width or not height:
        raise ValueError("遮罩宽高必须大于零。")
    return x, y, width, height


class WindowVision:
    def __init__(self, apps, masks=(), *, context=False, vision=False, helper=None):
        self.apps = sorted({app.lower() for app in apps})
        if not self.apps or not all(re.fullmatch(r"[\w .-]{1,100}\.exe", app) for app in self.apps):
            raise ValueError("请用 --capture-app 指定允许截取的进程文件名，例如 notepad.exe。")
        self.masks = [parse_mask(mask) for mask in masks]
        if len(self.masks) > 32:
            raise ValueError("最多可配置 32 个遮罩。")
        self.context = context
        self.vision = bool(vision)
        self.helper = helper or helper_path()
        if not self.helper.is_file():
            raise ValueError("缺少截图助手，请先运行 python apps/desktop/vision/build.py。")
        self._slot = threading.Lock()

    def describe(self):
        return {
            "apps": self.apps,
            "mask_count": len(self.masks),
            "ocr_context": self.context,
            "vision_input": self.vision,
            "frames_persisted": False,
        }

    def _inspect(self):
        try:
            frame = observe_foreground(max_depth=12, max_elements=200, timeout=2.0)
        except UiaError as exc:
            raise AppError("CAPTURE_UNAVAILABLE", "无法检查前台窗口，已拒绝截图。", status=409) from exc
        if not frame.get("hwnd") or not frame.get("pid") or frame.get("process", "").lower() not in self.apps:
            raise AppError("CAPTURE_NOT_ALLOWED", "前台应用未获截图授权。", status=403)
        root = frame.get("root") or {}
        if (not root or frame.get("truncated") or root.get("is_password")
                or any(item.get("is_password") for item in frame["elements"])):
            raise AppError("CAPTURE_PRIVATE", "发现密码字段或控件树不完整，已拒绝截图。", status=403)
        return (frame["hwnd"], frame["pid"], frame["process"].lower(), root.get("runtime_id"), frame.get("title"))

    def capture(self, *, ocr=True, preview=True, expected=None):
        if not self._slot.acquire(blocking=False):
            raise AppError("CAPTURE_BUSY", "正在处理另一张截图，请稍后重试。", status=429)
        try:
            before = self._inspect()
            if expected and (before[:3] != (expected["hwnd"], expected["pid"], expected["process"].lower())
                             or before[4] != expected["title"]
                             or (expected.get("runtime_id") and before[3] != expected["runtime_id"])):
                raise AppError("TARGET_WINDOW_CHANGED", "目标窗口已变化。", status=409)
            args = [str(self.helper), str(before[0]), str(before[1]), "ocr" if ocr else "skip",
                    "preview" if preview else "skip", *(str(n) for mask in self.masks for n in mask)]
            try:
                proc = subprocess.run(args, check=True, timeout=5, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                result = json.loads(proc.stdout)
            except (subprocess.SubprocessError, OSError, ValueError) as exc:
                raise AppError("CAPTURE_FAILED", "窗口切换、截图超时或应用不支持截图。", status=409) from exc
            if self._inspect() != before:
                raise AppError("TARGET_WINDOW_CHANGED", "窗口发生变化，图像已丢弃。", status=409)
            return {**result, "app": before[2], "mask_count": len(self.masks)}
        finally:
            self._slot.release()
