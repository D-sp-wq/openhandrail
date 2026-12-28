"""Domain primitives shared by the control plane, drivers, and providers.

This module has no framework or I/O dependencies. Everything that crosses a
trust boundary (plans, actions, observations, provider capabilities) is
validated here before it reaches an adapter.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Mapping
from uuid import uuid4

MAX_PLAN_STEPS = 8  # 单段计划上限
MAX_TASK_STEPS = 32  # 长任务总预算：分段规划续跑，段间落检查点
MAX_RECOVERIES = 3
MAX_GOAL_LENGTH = 2000
MAX_TEXT_LENGTH = 2000
MAX_CLIPBOARD_LENGTH = 100_000  # 剪贴板写入内容长度上限（ADR 0027）

# 剪贴板写入敏感内容检测（ADR 0027）：命中即拒绝，避免把密钥/凭据写入系统剪贴板。
_SENSITIVE_CONTENT_PATTERN = re.compile(
    r"(密码|口令|密钥|私钥|凭据|身份证|银行卡|"
    r"\bpassword\b|\bpasswd\b|\bapi[\s_-]?key\b|\bsecret\b|\btoken\b|"
    r"\bcredential\b|\bprivate[\s_-]?key\b|\baccess[\s_-]?token\b|"
    r"sk-[A-Za-z0-9]{8,}|AKIA[0-9A-Z]{12,})",
    re.IGNORECASE,
)


def looks_sensitive_content(text: Any) -> bool:
    """True when ``text`` looks like it carries a secret/credential (ADR 0027).

    This is a conservative gate for the clipboard write path; it errs on the
    side of refusal and never echoes the matched text.
    """

    if not isinstance(text, str) or not text:
        return False
    return bool(_SENSITIVE_CONTENT_PATTERN.search(text))

ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")


class AppError(Exception):
    """Typed application error with a stable API code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}
        self.retryable = retryable


class RiskLevel(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    EXTERNAL_SIDE_EFFECT = "external_side_effect"
    IRREVERSIBLE = "irreversible"


class PolicyAction(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    PROHIBIT = "prohibit"


class ExecutionMode(StrEnum):
    ACT = "act"
    DRY_RUN = "dry_run"
    GUIDE = "guide"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


TERMINAL_STATUSES = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.STOPPED}
)


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    DRY_RUN = "dry_run"
    GUIDE_ONLY = "guide_only"
    NOT_APPLICABLE = "not_applicable"


class StepState(StrEnum):
    PENDING = "pending"
    PLANNED = "planned"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    APPROVED_ONCE = "approved_once"
    DONE = "done"
    FAILED = "failed"
    REJECTED = "rejected"
    GUIDE = "guide"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def isoformat(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def action_hash(task_id: str, step_seq: int, action: "Action") -> str:
    """Bind an approval to one exact action in one task step."""

    payload = {"v": 1, "task_id": task_id, "step_seq": step_seq, "action": action.to_dict()}
    return sha256_hex(canonical_json(payload))


class ActionType(StrEnum):
    OPEN_APP = "open_app"
    CLICK_ELEMENT = "click_element"
    TYPE_TEXT = "type_text"
    PRESS_KEY = "press_key"
    SCROLL = "scroll"
    WAIT = "wait"
    CLICK_AT = "click_at"
    # 剪贴板白名单动作（ADR 0027）：以动作建模受控读写，而非外部脚本。
    CLIPBOARD_READ = "clipboard_read"
    CLIPBOARD_WRITE = "clipboard_write"


ALLOWED_KEYS = frozenset({"ENTER", "ESC", "TAB", "SPACE", "BACKSPACE", "ARROW_UP", "ARROW_DOWN", "ARROW_LEFT", "ARROW_RIGHT"})
ALLOWED_SCROLL_DIRECTIONS = frozenset({"up", "down", "left", "right"})
ACTION_FIELDS = frozenset(
    {"type", "app", "element_id", "text", "key", "direction", "amount", "label", "x", "y", "content"}
)
_NON_COORDINATE_FIELDS = {"app", "element_id", "text", "key", "direction", "amount"}


@dataclass(frozen=True)
class Action:
    """A single allowlisted UI action. There is deliberately no shell or raw-HTTP action."""

    type: str
    app: str | None = None
    element_id: str | None = None
    text: str | None = None
    key: str | None = None
    direction: str | None = None
    amount: int | None = None
    label: str | None = None
    # Normalized 0–1 coordinates inside the authorized window's client area;
    # only valid for click_at (ADR 0018) and always approval-gated.
    x: float | None = None
    y: float | None = None
    # 剪贴板写入内容（ADR 0027）：仅存在于内存 Action，**不进入 to_dict**，
    # 因此不参与 action_hash、不落盘、不进任务 JSON。
    content: str | None = field(default=None, repr=False)

    @classmethod
    def from_dict(cls, raw: Any) -> "Action":
        if not isinstance(raw, Mapping):
            raise AppError("INVALID_ACTION", "动作必须是 JSON 对象。", status=422)
        extra = set(raw) - ACTION_FIELDS
        if extra:
            raise AppError(
                "INVALID_ACTION",
                f"动作包含不支持的字段：{', '.join(sorted(str(x) for x in extra))}",
                status=422,
            )
        action = cls(
            type=raw.get("type") if isinstance(raw.get("type"), str) else "",
            app=raw.get("app"),
            element_id=raw.get("element_id"),
            text=raw.get("text"),
            key=raw.get("key"),
            direction=raw.get("direction"),
            amount=raw.get("amount"),
            label=raw.get("label"),
            x=raw.get("x"),
            y=raw.get("y"),
            content=raw.get("content"),
        )
        action.validate()
        return action

    def validate(self) -> None:
        if self.type not in {item.value for item in ActionType}:
            raise AppError("INVALID_ACTION", f"不支持的动作类型：{self.type or '<empty>'}", status=422)
        if self.label is not None and (not isinstance(self.label, str) or len(self.label) > 120):
            raise AppError("INVALID_ACTION", "label 必须是不超过 120 字符的字符串。", status=422)
        if self.content is not None and self.type != ActionType.CLIPBOARD_WRITE:
            raise AppError("INVALID_ACTION", "该动作不允许字段：content", status=422)

        if self.type == ActionType.OPEN_APP:
            _require_id(self.app, "app")
            _reject_present(self, {"element_id", "text", "key", "direction", "amount", "x", "y"})
        elif self.type == ActionType.CLICK_ELEMENT:
            _require_id(self.element_id, "element_id")
            _reject_present(self, {"app", "text", "key", "direction", "amount", "x", "y"})
        elif self.type == ActionType.TYPE_TEXT:
            _require_id(self.element_id, "element_id")
            _reject_present(self, {"app", "key", "direction", "amount", "x", "y"})
            if not isinstance(self.text, str) or not 1 <= len(self.text) <= MAX_TEXT_LENGTH:
                raise AppError("INVALID_ACTION", f"text 长度必须在 1–{MAX_TEXT_LENGTH} 之间。", status=422)
            if any(ord(ch) < 32 and ch not in "\n\t" for ch in self.text):
                raise AppError("INVALID_ACTION", "text 不能包含控制字符。", status=422)
        elif self.type == ActionType.PRESS_KEY:
            _reject_present(self, {"app", "element_id", "text", "direction", "amount", "x", "y"})
            if not isinstance(self.key, str) or self.key.upper() not in ALLOWED_KEYS:
                raise AppError("INVALID_ACTION", "key 不在允许的按键白名单内。", status=422)
        elif self.type == ActionType.SCROLL:
            _reject_present(self, {"app", "element_id", "text", "key", "x", "y"})
            if self.direction not in ALLOWED_SCROLL_DIRECTIONS:
                raise AppError("INVALID_ACTION", "direction 必须是 up/down/left/right。", status=422)
            if isinstance(self.amount, bool) or not isinstance(self.amount, int) or not 1 <= self.amount <= 10:
                raise AppError("INVALID_ACTION", "amount 必须是 1–10 的整数。", status=422)
        elif self.type == ActionType.WAIT:
            _reject_present(self, {"app", "element_id", "text", "key", "direction", "x", "y"})
            if isinstance(self.amount, bool) or not isinstance(self.amount, int) or not 0 <= self.amount <= 5:
                raise AppError("INVALID_ACTION", "amount 必须是 0–5 的整数秒。", status=422)
        elif self.type == ActionType.CLICK_AT:
            _reject_present(self, _NON_COORDINATE_FIELDS)
            for name in ("x", "y"):
                value = getattr(self, name)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                    raise AppError("INVALID_ACTION", "click_at 的 x 与 y 必须是 0–1 之间的归一化数字。", status=422)
                if not 0.0 <= float(value) <= 1.0:
                    raise AppError("INVALID_ACTION", "click_at 的 x 与 y 必须在 0–1 之间（相对授权窗口客户区）。", status=422)
            if not isinstance(self.label, str) or not self.label.strip():
                raise AppError("INVALID_ACTION", "click_at 需要非空 label 说明点击目标。", status=422)
        elif self.type == ActionType.CLIPBOARD_READ:
            _reject_present(self, {"app", "element_id", "text", "key", "direction", "amount", "x", "y", "content"})
        elif self.type == ActionType.CLIPBOARD_WRITE:
            _reject_present(self, {"app", "element_id", "text", "key", "direction", "amount", "x", "y"})
            if not isinstance(self.content, str) or not 1 <= len(self.content) <= MAX_CLIPBOARD_LENGTH:
                raise AppError(
                    "INVALID_ACTION",
                    f"content 长度必须在 1–{MAX_CLIPBOARD_LENGTH} 之间。",
                    status=422,
                )
            if looks_sensitive_content(self.content):
                raise AppError("INVALID_ACTION", "content 命中敏感内容检测，拒绝写入剪贴板。", status=422)

    def normalized(self) -> "Action":
        if self.type == ActionType.PRESS_KEY and isinstance(self.key, str):
            return Action(**{**self.to_dict(), "key": self.key.upper()})
        if self.type == ActionType.CLICK_AT:
            return Action(**{**self.to_dict(), "x": round(float(self.x or 0.0), 5),
                             "y": round(float(self.y or 0.0), 5)})
        return self

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"type": self.type}
        for key in ("app", "element_id", "text", "key", "direction", "amount", "label", "x", "y"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data

    def describe(self) -> str:
        if self.type == ActionType.OPEN_APP:
            return f"打开 {self.app}"
        if self.type == ActionType.CLICK_ELEMENT:
            target = self.label or self.element_id
            return f"点击 [{target}]（{self.element_id}）"
        if self.type == ActionType.CLICK_AT:
            target = self.label or "未命名目标"
            return f"点击坐标 ({float(self.x or 0.0):.3f}, {float(self.y or 0.0):.3f}) [{target}]"
        if self.type == ActionType.TYPE_TEXT:
            preview = _preview(self.text or "")
            return f"向 {self.label or self.element_id} 输入「{preview}」"
        if self.type == ActionType.PRESS_KEY:
            return f"按下 {self.key}"
        if self.type == ActionType.SCROLL:
            names = {"up": "向上", "down": "向下", "left": "向左", "right": "向右"}
            return f"{names.get(self.direction or '', self.direction)}滚动 {self.amount} 格"
        if self.type == ActionType.WAIT:
            return f"等待 {self.amount} 秒"
        if self.type == ActionType.CLIPBOARD_READ:
            return "读取剪贴板（仅内存流转，不落盘）"
        if self.type == ActionType.CLIPBOARD_WRITE:
            return f"写入剪贴板（{len(self.content or '')} 字符，内容不记录）"
        return self.type


def _require_id(value: Any, field: str) -> None:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise AppError("INVALID_ACTION", f"{field} 必须是 1–64 位安全标识符。", status=422)


def _reject_present(action: Action, fields: set[str]) -> None:
    found = sorted(field for field in fields if getattr(action, field) is not None)
    if found:
        raise AppError("INVALID_ACTION", f"该动作不允许字段：{', '.join(found)}", status=422)


def _preview(text: str, limit: int = 36) -> str:
    compact = text.replace("\n", " ⏎ ").replace("\t", " ")
    return compact if len(compact) <= limit else compact[: limit - 1] + "…"


@dataclass(frozen=True)
class PlanStep:
    title: str
    action: Action

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "action": self.action.to_dict()}


@dataclass(frozen=True)
class Plan:
    summary: str
    steps: tuple[PlanStep, ...]
    replan: bool = False
    expected_effect: dict[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        result = {"summary": self.summary, "steps": [step.to_dict() for step in self.steps], "replan": self.replan}
        if self.expected_effect is not None:
            result["expected_effect"] = dict(self.expected_effect)
        return result


@dataclass(frozen=True)
class VisionFrame:
    """One in-memory screenshot frame attached to an ephemeral planning copy.

    Only the metadata goes to events; ``data_b64`` must never be persisted in
    checkpoints, SQLite, exports, logs or task responses (ADR 0017).
    """

    mime: str = "image/jpeg"
    data_b64: str = field(default="", repr=False)
    width: int = 0
    height: int = 0
    sha256: str = ""
    byte_size: int = 0
    app: str = ""

    def metadata(self) -> dict[str, Any]:
        return {
            "mime": self.mime,
            "width": self.width,
            "height": self.height,
            "sha256": self.sha256,
            "byte_size": self.byte_size,
            "app": self.app,
        }


@dataclass(frozen=True)
class Observation:
    driver_id: str
    platform: str
    app: str
    summary: str
    elements: tuple[dict[str, Any], ...] = ()
    state: dict[str, Any] | None = None
    untrusted_content: str = ""
    # Ephemeral planning-only screenshot frames (ADR 0017). Deliberately NOT
    # part of to_untrusted_dict(): digests, checkpoints and prompts stay text.
    frames: tuple[VisionFrame, ...] = ()

    def to_untrusted_dict(self) -> dict[str, Any]:
        return {
            "driver_id": self.driver_id,
            "platform": self.platform,
            "active_app": self.app,
            "summary": self.summary,
            "elements": list(self.elements),
            "state": self.state or {},
            "untrusted_screen_text": self.untrusted_content,
        }


@dataclass(frozen=True)
class ActionResult:
    executed: bool
    verified: bool
    summary: str
    error_code: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "executed": self.executed,
            "verified": self.verified,
            "summary": self.summary,
        }
        if self.error_code:
            data["error_code"] = self.error_code
        if self.error_message:
            data["error_message"] = self.error_message
        return data


@dataclass(frozen=True)
class DriverCapabilities:
    id: str
    display_name: str
    platform: str
    description: str
    real_input: bool
    perception: tuple[str, ...]
    actions: tuple[str, ...]
    verification: str
    experimental: bool = False
    # Source-driver annotation for doctor/system reporting (ADR 0026). Appended
    # with a default so existing constructors stay backward compatible.
    source_driver: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "platform": self.platform,
            "description": self.description,
            "real_input": self.real_input,
            "perception": list(self.perception),
            "actions": list(self.actions),
            "verification": self.verification,
            "experimental": self.experimental,
            "source_driver": self.source_driver,
        }


@dataclass(frozen=True)
class ProviderCapabilities:
    id: str
    display_name: str
    adapter: str
    description: str
    requires_api_key: bool
    supports_image_input: bool
    supports_structured_plan: bool
    supports_streaming: bool
    local_capable: bool
    default_base_url: str
    default_model: str = ""
    live_validated: bool = False
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "adapter": self.adapter,
            "description": self.description,
            "requires_api_key": self.requires_api_key,
            "supports_image_input": self.supports_image_input,
            "supports_structured_plan": self.supports_structured_plan,
            "supports_streaming": self.supports_streaming,
            "local_capable": self.local_capable,
            "default_base_url": self.default_base_url,
            "default_model": self.default_model,
            "live_validated": self.live_validated,
            "notes": self.notes,
        }
