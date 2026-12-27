"""Fused read-only perception observation (preview, default off).

Combines the two existing read-only sources — the Windows UIA control tree
(``windows_uia_driver``) and the one-shot foreground capture helper
(``windows_vision``) — into one ``Observation``-shaped structure with source
labels, foreground app and timestamp.

Hard boundaries (see ADR 0013):
- Read-only: this module has no execute/input capability at all.
- Default off: ``FusedObserver`` refuses to observe unless explicitly
  enabled, and it only reads from source objects the caller already
  constructed under their own explicit opt-ins (driver selection,
  ``--capture-app`` allowlist). Fusion adds no new collection.
- Screenshots never persist and image bytes never enter the fused result:
  only capture metadata (size, mask count, OCR character count) is kept.
- Password elements are removed entirely (counted, not described).
- Per-app masking is a reserved interface (``MaskPolicy``): ``deny`` drops
  elements and capture metadata, ``mask_all`` blanks element names.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from typing import Any, Protocol

from .domain import AppError, Observation, isoformat

FUSED_SCHEMA = "openhandrail.fused-observation/v1"
_MASK = "••••••"
_MAX_VALUE_CHARS = 200
# 截图结果里绝不进入融合结构的字段（像素/编码数据与 OCR 全文）。
_CAPTURE_DROP_KEYS = frozenset(
    {"image", "data", "base64", "preview", "png", "jpeg", "pixels", "ocr_text", "text"}
)


class MaskPolicy(Protocol):
    """Per-app masking decision: ``allow`` / ``mask_all`` / ``deny``."""

    def decision(self, app: str) -> str:  # pragma: no cover - protocol
        ...


@dataclass(frozen=True)
class AppMaskRule:
    pattern: str  # fnmatch 模式，匹配进程名/应用 id（小写）
    mode: str  # allow | mask_all | deny

    def __post_init__(self) -> None:
        if self.mode not in {"allow", "mask_all", "deny"}:
            raise ValueError(f"未知遮罩模式：{self.mode}")


@dataclass(frozen=True)
class RuleMaskPolicy:
    """First matching rule wins; default is allow (sources already gated)."""

    rules: tuple[AppMaskRule, ...] = field(default_factory=tuple)

    def matched_rule(self, app: str) -> AppMaskRule | None:
        lowered = (app or "").lower()
        for rule in self.rules:
            if fnmatch.fnmatch(lowered, rule.pattern.lower()):
                return rule
        return None

    def decision(self, app: str) -> str:
        matched = self.matched_rule(app)
        return matched.mode if matched else "allow"


def _clean_element(element: dict[str, Any], *, mask_names: bool) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in element.items():
        if key == "value" and isinstance(value, str):
            value = value[:_MAX_VALUE_CHARS]
        cleaned[key] = value
    if mask_names:
        for key in ("name", "label", "value"):
            if cleaned.get(key):
                cleaned[key] = _MASK
    cleaned.setdefault("source", "uia")
    return cleaned


def _capture_metadata(capture: dict[str, Any] | None) -> dict[str, Any] | None:
    if not capture:
        return None
    metadata: dict[str, Any] = {"present": True, "persisted": False}
    for key in ("width", "height", "mask_count", "app"):
        if key in capture:
            metadata[key] = capture[key]
    ocr_text = capture.get("ocr_text") or capture.get("text") or ""
    if isinstance(ocr_text, str) and ocr_text:
        # 只保留长度：OCR 全文可能含敏感内容，不进入融合结构。
        metadata["ocr_chars"] = len(ocr_text)
    dropped = sorted(set(capture) & _CAPTURE_DROP_KEYS)
    if dropped:
        metadata["dropped_fields"] = dropped
    return metadata


def fuse_observations(
    *,
    uia: Observation | None = None,
    capture: dict[str, Any] | None = None,
    foreground: dict[str, Any] | None = None,
    captured_at: str | None = None,
    mask_policy: MaskPolicy | None = None,
) -> dict[str, Any]:
    """Pure fusion of already-collected read-only sources into one structure."""

    sources: list[str] = []
    if uia is not None:
        sources.append("uia_control_tree")
    if capture:
        sources.append("foreground_capture_metadata")
    if foreground:
        sources.append("foreground_window_metadata")

    app = ""
    if foreground:
        app = str(foreground.get("process") or foreground.get("app") or "")
    if not app and uia is not None:
        app = uia.app
    if not app and capture:
        app = str(capture.get("app") or "")

    decision = mask_policy.decision(app) if mask_policy else "allow"
    elements: list[dict[str, Any]] = []
    password_removed = 0
    truncated = False
    if uia is not None:
        truncated = bool((uia.state or {}).get("truncated"))
        for element in uia.elements:
            if element.get("is_password"):
                password_removed += 1
                continue
            elements.append(_clean_element(dict(element), mask_names=decision == "mask_all"))
    screenshot = _capture_metadata(capture)
    if decision == "deny":
        elements = []
        screenshot = None

    return {
        "schema": FUSED_SCHEMA,
        "captured_at": captured_at or isoformat(),
        "read_only": True,
        "foreground_app": app,
        "foreground": dict(foreground) if foreground else None,
        "sources": sources,
        "mask_decision": decision,
        "elements": elements,
        "element_count": len(elements),
        "password_elements_removed": password_removed,
        "truncated": truncated,
        "screenshot": screenshot,
        "summary": (
            f"融合只读观察（来源：{', '.join(sources) or '无'}）："
            f"前台应用 {app or '未知'}，元素 {len(elements)} 个"
            f"（密码元素剔除 {password_removed} 个），"
            f"截图{'仅元数据' if screenshot else '无'}，遮罩决策 {decision}。"
        ),
    }


class FusedObserver:
    """Explicitly-enabled wrapper; adds no collection of its own.

    ``uia_driver`` must already be an explicitly selected read-only driver
    and ``vision`` an explicitly allowlisted capture helper. Either may be
    ``None``. There is deliberately no ``execute`` method.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        uia_driver: Any | None = None,
        vision: Any | None = None,
        mask_policy: MaskPolicy | None = None,
        capture_ocr: bool = False,
    ) -> None:
        self.enabled = bool(enabled)
        self.uia_driver = uia_driver
        self.vision = vision
        self.mask_policy = mask_policy
        self.capture_ocr = bool(capture_ocr)

    def describe(self) -> dict[str, Any]:
        return {
            "schema": FUSED_SCHEMA,
            "enabled": self.enabled,
            "read_only": True,
            "sources": [
                name
                for name, present in (
                    ("uia_control_tree", self.uia_driver is not None),
                    ("foreground_capture_metadata", self.vision is not None),
                )
                if present
            ],
            "screenshots_persisted": False,
            "note": (
                "感知融合只读观察默认关闭；显式启用后仅融合已单独授权的"
                "UIA 只读控件树与单帧截图元数据，密码元素剔除、截图不落盘、"
                "不新增任何输入/执行能力。见 ADR 0013。"
            ),
        }

    def observe(self) -> dict[str, Any]:
        if not self.enabled:
            raise AppError(
                "PERCEPTION_FUSION_DISABLED",
                "感知融合观察默认关闭，需显式启用（见 ADR 0013）。",
                status=403,
            )
        uia_observation: Observation | None = None
        foreground: dict[str, Any] | None = None
        if self.uia_driver is not None:
            uia_observation = self.uia_driver.observe()
            window = (uia_observation.state or {}).get("window")
            if isinstance(window, dict):
                foreground = window
        capture: dict[str, Any] | None = None
        if self.vision is not None:
            capture = self.vision.capture(ocr=self.capture_ocr, preview=False)
        return fuse_observations(
            uia=uia_observation,
            capture=capture,
            foreground=foreground,
            mask_policy=self.mask_policy,
        )
