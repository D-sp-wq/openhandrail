"""Browser DOM read-only observation (preview, default off, ADR 0015).

Borrowed principle (browser-use, MIT): structured DOM/accessibility
observation is cheaper and more reliable than screenshot clicking for web
pages. Independent implementation; no competitor code is reused, and the
model-writes-code execution model is explicitly not adopted.

Boundaries:
- Read-only: this module only sanitizes a DOM snapshot the caller already
  obtained under their own explicit opt-in. There is no click/type/navigate
  capability at all.
- Default off: ``BrowserDomObserver`` refuses unless explicitly enabled.
- Password and one-time-code / payment fields are removed entirely;
  other input values are masked; URLs lose credentials, query and fragment.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .domain import AppError, isoformat

DOM_SCHEMA = "openhandrail.browser-dom-observation/v1"
_MASK = "••••••"
_MAX_ELEMENTS = 200
_MAX_TEXT_CHARS = 120
_INTERACTIVE_TAGS = frozenset({"a", "button", "input", "select", "textarea", "summary"})
_INTERACTIVE_ROLES = frozenset(
    {"button", "link", "textbox", "checkbox", "radio", "combobox", "menuitem", "tab", "switch"}
)
_SENSITIVE_AUTOCOMPLETE = frozenset(
    {"current-password", "new-password", "one-time-code",
     "cc-number", "cc-csc", "cc-exp", "cc-exp-month", "cc-exp-year"}
)


def _clean_url(raw: Any) -> str:
    if not isinstance(raw, str) or not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"}:
        return ""
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path or "/", "", ""))


def _truncate(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    return text[:_MAX_TEXT_CHARS]


def _is_password(element: dict[str, Any]) -> bool:
    if str(element.get("type") or "").lower() == "password":
        return True
    autocomplete = str(element.get("autocomplete") or "").lower()
    return autocomplete in _SENSITIVE_AUTOCOMPLETE


def _is_interactive(element: dict[str, Any]) -> bool:
    tag = str(element.get("tag") or "").lower()
    role = str(element.get("role") or "").lower()
    return tag in _INTERACTIVE_TAGS or role in _INTERACTIVE_ROLES


def sanitize_dom_snapshot(
    raw: Any, *, captured_at: str | None = None
) -> dict[str, Any]:
    """Pure sanitization of an already-collected DOM snapshot dict."""

    if not isinstance(raw, dict):
        raise AppError("INVALID_DOM_SNAPSHOT", "DOM 快照必须是对象。", status=422)
    raw_elements = raw.get("elements")
    if raw_elements is None:
        raw_elements = []
    if not isinstance(raw_elements, list):
        raise AppError("INVALID_DOM_SNAPSHOT", "DOM 快照 elements 必须是数组。", status=422)

    elements: list[dict[str, Any]] = []
    password_removed = 0
    skipped_non_interactive = 0
    truncated = False
    for item in raw_elements:
        if not isinstance(item, dict):
            continue
        if _is_password(item):
            password_removed += 1
            continue
        if not _is_interactive(item):
            skipped_non_interactive += 1
            continue
        if len(elements) >= _MAX_ELEMENTS:
            truncated = True
            break
        tag = str(item.get("tag") or "").lower()
        element: dict[str, Any] = {
            "index": len(elements),
            "tag": tag,
            "role": _truncate(item.get("role")),
            "name": _truncate(item.get("name") or item.get("text") or item.get("aria_label")),
            "source": "browser_dom",
        }
        input_type = str(item.get("type") or "").lower()
        if input_type:
            element["type"] = input_type
        if item.get("value"):
            # 输入值一律抹除：只保留“已有值”这一事实。
            element["value"] = _MASK
            element["has_value"] = True
        href = _clean_url(item.get("href"))
        if href:
            element["href"] = href
        for flag in ("visible", "disabled", "checked"):
            if isinstance(item.get(flag), bool):
                element[flag] = item[flag]
        elements.append(element)

    url = _clean_url(raw.get("url"))
    return {
        "schema": DOM_SCHEMA,
        "captured_at": captured_at or isoformat(),
        "read_only": True,
        "url": url,
        "title": _truncate(raw.get("title")),
        "elements": elements,
        "element_count": len(elements),
        "password_fields_removed": password_removed,
        "skipped_non_interactive": skipped_non_interactive,
        "truncated": truncated,
        "summary": (
            f"浏览器 DOM 只读观察：{url or '未知页面'}，可交互元素 {len(elements)} 个"
            f"（密码/验证码/支付字段剔除 {password_removed} 个），输入值已抹除，"
            "URL 已去除凭据与查询参数。无点击/输入能力。"
        ),
    }


class BrowserDomObserver:
    """Explicitly-enabled wrapper around a caller-provided snapshot source."""

    def __init__(self, *, enabled: bool = False, source: Any | None = None) -> None:
        self.enabled = bool(enabled)
        self.source = source

    def describe(self) -> dict[str, Any]:
        return {
            "schema": DOM_SCHEMA,
            "enabled": self.enabled,
            "read_only": True,
            "note": (
                "浏览器 DOM 只读观察默认关闭；显式启用后仅脱敏调用方已取得的 DOM 快照"
                "（标题/可交互元素摘要，密码字段剔除、输入值抹除、URL 去查询参数），"
                "不新增点击/输入/导航能力。见 ADR 0015。"
            ),
        }

    def observe(self) -> dict[str, Any]:
        if not self.enabled:
            raise AppError(
                "BROWSER_DOM_DISABLED",
                "浏览器 DOM 观察默认关闭，需显式启用（见 ADR 0015）。",
                status=403,
            )
        if self.source is None:
            raise AppError(
                "BROWSER_DOM_NO_SOURCE",
                "未提供 DOM 快照来源，无法观察（本模块不自行连接浏览器）。",
                status=503,
            )
        raw = self.source() if callable(self.source) else self.source
        return sanitize_dom_snapshot(raw)
