"""A single consumer, short-lived primary monitor session with local consent."""
import base64
import secrets
import struct
import subprocess
import threading
import time

from ..domain import AppError
from .windows_vision import helper_path, parse_mask


class DesktopStream:
    def __init__(self, masks=(), *, launch=None):
        self.helper = helper_path()
        if not launch and not self.helper.is_file():
            raise ValueError("请先编译 Windows 截图助手。")
        self.launch = launch or subprocess.Popen
        self.masks = [parse_mask(value) for value in masks]
        if len(self.masks) > 32:
            raise ValueError("主屏遮罩最多 32 个。")
        self.lock = threading.RLock()
        self.owner = self.process = self.latest = None
        self.next_start = 0

    def start(self, device):
        with self.lock:
            self.expire()
            now = time.monotonic()
            if self.owner or now < self.next_start:
                raise AppError("STREAM_BUSY", "屏幕共享正在使用或冷却中，请稍后再试。", status=409)
            args = [str(self.helper), "desktop", device.key[:16], *(str(i) for m in self.masks for i in m)]
            try:
                proc = self.launch(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as exc:
                raise AppError("STREAM_FAILED", "无法打开共享确认窗口。", status=503) from exc
            self.process, self.owner = proc, device.id
            self.token = secrets.token_hex(16)
            self.last = now
            self.deadline = now + 330
            self.next_start = now + 10
            self.sequence = 0
            self.sent = None
            threading.Thread(target=self._receive, args=(proc,), daemon=True).start()
            return {"stream": self.token, "interval_ms": 350}

    def _receive(self, proc):
        try:
            with proc.stdout as source:
                while True:
                    width, height, size = struct.unpack("<III", source.read(12))
                    if not (0 < width <= 1280 and 0 < height <= 1280 and 4 <= size <= 1200000):
                        break
                    jpeg = source.read(size)
                    if len(jpeg) != size or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
                        break
                    payload = base64.b64encode(jpeg).decode("ascii")
                    with self.lock:
                        if self.process is not proc:
                            break
                        self.sequence += 1
                        self.latest = dict(width=width, height=height, jpeg=payload, seq=self.sequence)
        except (OSError, struct.error):
            pass
        finally:
            with self.lock:
                if self.process is proc:
                    self.stop()
            proc.wait()

    def expire(self):
        with self.lock:
            now = time.monotonic()
            if self.owner and (now - self.last >= 6 or now >= self.deadline or self.process.poll() is not None):
                self.stop()

    def pull(self, owner, token, after, *, end=False):
        with self.lock:
            self.expire()
            if not self.owner or self.owner != owner or self.token != token:
                raise AppError("STREAM_ENDED", "共享已拒绝、已结束或连接超时。", status=409)
            if end:
                self.stop()
                return {"stopped": True}
            now = time.monotonic()
            if self.sent is not None and now - self.sent < 0.30:
                raise AppError("RATE_LIMITED", "请求画面过快。", status=429)
            self.last = self.sent = now
            if self.latest and self.sequence > after:
                return self.latest
            return {"seq": self.sequence}

    def stop(self, owner=None):
        with self.lock:
            if not self.owner or (owner and owner != self.owner):
                return
            proc = self.process
            self.process = self.owner = self.latest = None
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
