"""Shared helpers for the read-only cross-platform accessibility observers.

Both the macOS Accessibility (AX) and Linux AT-SPI2 drivers map their native
accessibility tree into the *same* normalized element structure and apply the
same bounded-walk / password-masking / count-capping rules. Keeping these in
one place means the two adapters cannot drift apart, and privacy truncation is
implemented once (mirrors the field naming of ``windows_uia.sanitize_element``).

This module performs no OS calls and is safe to import on any platform.
"""

from __future__ import annotations

from typing import Any

from .windows_uia import run_with_timeout  # shared bounded-timeout helper (safe import)

DEFAULT_MAX_DEPTH = 10
DEFAULT_MAX_ELEMENTS = 80
MAX_NAME = 160
MAX_IDENTIFIER = 128
PASSWORD_MASK = "••••••"


def clean_bounds(raw: Any) -> dict[str, int] | None:
    """Return a normalized ``{left, top, right, bottom}`` or ``None``."""

    if not isinstance(raw, dict):
        return None
    cleaned: dict[str, int] = {}
    for key in ("left", "top", "right", "bottom"):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        cleaned[key] = value
    return cleaned


def sanitize_element(raw: dict[str, Any]) -> dict[str, Any]:
    """Map one native node into the normalized, redacted element structure.

    Fields mirror ``windows_uia.sanitize_element`` (role/name/identifier/
    is_password/enabled/offscreen/depth/bounds). Password fields have their
    name replaced by a mask and never carry a value; the value itself is never
    read for read-only observation.
    """

    role = str(raw.get("role") or "custom")
    is_password = bool(raw.get("is_password"))
    name = str(raw.get("name") or "")
    if is_password:
        name = PASSWORD_MASK
    identifier = raw.get("identifier")
    if identifier in (None, ""):
        identifier = raw.get("automation_id")
    return {
        "role": role,
        "name": name[:MAX_NAME],
        "identifier": str(identifier or "")[:MAX_IDENTIFIER],
        "is_password": is_password,
        "enabled": bool(raw.get("enabled", True)),
        "offscreen": bool(raw.get("offscreen", False)),
        "depth": int(raw.get("depth", 0)),
        "bounds": clean_bounds(raw.get("bounds")),
    }


def role_to_snake(role: str) -> str:
    """Normalize an AX/AT-SPI role name (e.g. ``AXButton`` -> ``button``)."""

    text = (role or "").strip()
    if len(text) > 2 and text[:2] == "AX":
        text = text[2:]
    out: list[str] = []
    for index, char in enumerate(text):
        if char in " -_/":
            if out and out[-1] != "_":
                out.append("_")
        elif char.isupper():
            if index and not text[index - 1].isupper():
                out.append("_")
            out.append(char.lower())
        else:
            out.append(char.lower())
    return "".join(out).strip("_") or "custom"


def walk_tree(
    root: Any,
    *,
    describe,
    children,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_elements: int = DEFAULT_MAX_ELEMENTS,
) -> tuple[list[dict[str, Any]], bool]:
    """Pre-order bounded walk. ``root`` is excluded; descendants start at depth 1."""

    max_depth = max(1, min(int(max_depth), 12))
    max_elements = max(1, min(int(max_elements), 200))
    elements: list[dict[str, Any]] = []
    truncated = False
    stack: list[tuple[Any, int]] = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > 0:
            if len(elements) >= max_elements:
                truncated = True
                continue
            entry = describe(node)
            entry["depth"] = depth
            elements.append(entry)
        if depth < max_depth:
            kids = children(node)
            for kid in reversed(kids):
                stack.append((kid, depth + 1))
        elif depth > 0:
            if children(node):
                truncated = True
    return elements, truncated


def shape_elements(
    elements: list[dict[str, Any]], *, prefix: str, max_elements: int = DEFAULT_MAX_ELEMENTS
) -> tuple[list[dict[str, Any]], bool]:
    """Assign per-frame ``<prefix>-<n>`` IDs and hard-cap the final element count."""

    kept: list[dict[str, Any]] = []
    truncated = False
    for element in elements:
        if len(kept) >= max_elements:
            truncated = True
            break
        kept.append({"id": f"{prefix}-{len(kept)}", **element})
    return kept, truncated