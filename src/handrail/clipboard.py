"""Controlled clipboard read/write service (ADR 0027, spec 5.2.4).

The clipboard is modeled as an **allowlisted action over an in-memory service**
instead of a plugin/external script, keeping OpenHandrail's "no shell/no raw
script" security model intact (ADR 0027). It is **default off** and must be
explicitly enabled.

* ``read`` 返回内容但不落盘，审计只记录长度与类别。
* ``write`` 是外部副作用，必须逐次审批（``APPROVAL_REQUIRED``）；敏感内容
  (``CLIPBOARD_SENSITIVE_BLOCKED``) 与超长内容 (``CLIPBOARD_TOO_LONG``) 一律拒绝。
* 内容仅在服务内存与调用方之间流转；审计、日志均只记 ``length`` 与 ``category``，
  **永不记录原文**。

后端可注入（默认进程内内存剪贴板），便于测试与未来接入真实平台剪贴板。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol

from .domain import ActionResult, AppError, MAX_CLIPBOARD_LENGTH, looks_sensitive_content

AuditFn = Callable[[str, dict[str, Any]], None]


class ClipboardError(AppError):
    """Typed clipboard refusal carrying a stable API code."""


@dataclass(frozen=True)
class ApprovalRef:
    """A per-action approval reference for a clipboard write (external effect)."""

    granted: bool
    reference: str = ""


@dataclass(frozen=True)
class ClipboardReadResult:
    """In-memory clipboard read result; ``content`` must never be persisted."""

    content: str = ""
    length: int = 0
    category: str = ""

    def public_dict(self) -> dict[str, Any]:
        """Return the safe shape for API/audit consumers (never the raw text)."""

        return {"length": self.length, "category": self.category}


class ClipboardBackend(Protocol):
    def read(self) -> str: ...

    def write(self, content: str) -> None: ...


class InMemoryClipboardBackend:
    """Default process-local in-memory clipboard backend (never touches disk)."""

    def __init__(self) -> None:
        self._buffer = ""

    def read(self) -> str:
        return self._buffer

    def write(self, content: str) -> None:
        self._buffer = content


def classify(content: str) -> str:
    """Coarse category label recorded in place of the raw clipboard text."""

    if not content:
        return "empty"
    if content.strip().lower().startswith(("http://", "https://")):
        return "url"
    if "\n" in content:
        return "multiline"
    return "text"


class ClipboardService:
    """Default-off controlled clipboard with per-write approval (ADR 0027)."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        backend: ClipboardBackend | None = None,
        audit: AuditFn | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self._backend: ClipboardBackend = backend or InMemoryClipboardBackend()
        self._audit = audit

    # ------------------------------------------------------------------ status
    def describe(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "mode": "enabled" if self.enabled else "disabled",
            "content_persisted": False,
            "limits": {"max_length": MAX_CLIPBOARD_LENGTH},
            "note": (
                "剪贴板受控读写默认关闭（--enable-clipboard 显式启用）：内容仅内存流转、不落盘、不进日志；"
                "写入为外部副作用，需逐次审批；敏感/超长内容一律拒绝。"
            ),
        }

    # -------------------------------------------------------------------- read
    def read(self, *, approval: ApprovalRef | None = None) -> ClipboardReadResult:
        if not self.enabled:
            raise ClipboardError("CLIPBOARD_DISABLED", "剪贴板服务未启用，拒绝读取。", status=409)
        content = self._backend.read()
        if not isinstance(content, str):
            content = ""
        length = len(content)
        category = classify(content)
        self._record("clipboard.read", length, category)
        return ClipboardReadResult(content=content, length=length, category=category)

    # ------------------------------------------------------------------- write
    def write(self, content: str, *, approval: ApprovalRef | None = None) -> ActionResult:
        if not self.enabled:
            raise ClipboardError("CLIPBOARD_DISABLED", "剪贴板服务未启用，拒绝写入。", status=409)
        if approval is None or not approval.granted:
            raise ClipboardError(
                "APPROVAL_REQUIRED",
                "写入剪贴板是外部副作用，需在控制台逐次批准后才能写入。",
                status=403,
            )
        if not isinstance(content, str):
            raise ClipboardError("CLIPBOARD_INVALID_CONTENT", "剪贴板内容必须是字符串。", status=422)
        if len(content) > MAX_CLIPBOARD_LENGTH:
            raise ClipboardError(
                "CLIPBOARD_TOO_LONG",
                f"剪贴板内容超过长度上限（{MAX_CLIPBOARD_LENGTH} 字符），已拒绝。",
                status=422,
            )
        if looks_sensitive_content(content):
            raise ClipboardError(
                "CLIPBOARD_SENSITIVE_BLOCKED",
                "内容命中敏感检测（疑似凭据/密钥），拒绝写入剪贴板。",
                status=403,
            )
        self._backend.write(content)
        length = len(content)
        category = classify(content)
        self._record("clipboard.write", length, category)
        return ActionResult(
            True,
            False,
            f"已写入剪贴板（{length} 字符，类别 {category}）；内容不记录，未做业务校验。",
        )

    # ---------------------------------------------------------------- internal
    def _record(self, event_type: str, length: int, category: str) -> None:
        # 审计只记长度与类别，绝不记录原文。
        if self._audit is None:
            return
        self._audit(event_type, {"length": length, "category": category})