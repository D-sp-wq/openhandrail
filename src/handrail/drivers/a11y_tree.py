"""Shared, platform-neutral helpers for read-only accessibility tree observers.

macOS AXUIElement and Linux AT-SPI2 drivers reuse this module for untrusted
tree shaping so both platforms apply the same hard limits as the Windows UIA
observer (ADR 0007 / ADR 0023):

- pre-order walk with depth and element caps, releasing handles exactly once;
- password fields masked to ``••••••`` and never descended into;
- names / identifiers clipped, unnamed containers dropped;
- per-frame element IDs ``<prefix>-<n>`` (never stable across frames).

Nothing here touches a real OS API; callers pass thin describe/children
callbacks, which keeps the security-relevant filtering unit-testable on any
platform.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, TypeVar

T = TypeVar("T")

DEFAULT_MAX_DEPTH = 10
DEFAULT_MAX_ELEMENTS = 80
DEFAULT_OBSERVE_TIMEOUT = 3.0
MAX_NAME_CHARS = 160
MAX_IDENTIFIER_CHARS = 64
MAX_SCREEN_SUMMARY = 1200
PASSWORD_MASK = "••••••"

# Containers without a name add noise to the model prompt; keep them only when named.
NAMED_ONLY_CONTAINERS = frozenset(
    {
        "group",
        "pane",
        "custom",
        "title_bar",
        "filler",
        "scroll_area",
        "split_group",
        "layout_area",
        "container",
    }
)


class A11yObserverError(RuntimeError):
    """Base typed error for read-only accessibility observers."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def run_with_timeout(fn: Callable[[], T], timeout: float | None, *, name: str = "handrail-a11y") -> T:
    """Run ``fn`` on a daemon thread and wait at most ``timeout`` seconds.

    Mirrors the Windows UIA observer: a hung cross-process accessibility call
    cannot be cancelled cooperatively, so the worker is abandoned and exits
    once the call returns. ``timeout`` None or <= 0 runs inline.
    """

    if timeout is None or timeout <= 0:
        return fn()
    outcome: dict[str, Any] = {}

    def runner() -> None:
        try:
            outcome["value"] = fn()
        except BaseException as exc:  # re-raised in the calling thread
            outcome["error"] = exc

    worker = threading.Thread(target=runner, name=name, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"观察未在 {timeout:g} 秒内完成。")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def clip_text(value: Any, limit: int) -> str:
    """Coerce to string and clip to ``limit`` characters (never raises)."""

    if value is None:
        return ""
    try:
        return str(value)[:limit]
    except Exception:  # pragma: no cover - defensive for hostile FFI values
        return ""


def clean_bounds(left: Any, top: Any, width: Any, height: Any) -> dict[str, int] | None:
    """Convert a top-left rect to ``{left, top, right, bottom}`` or None."""

    values = (left, top, width, height)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
        return None
    l, t, w, h = (int(round(float(v))) for v in values)
    if w < 0 or h < 0:
        return None
    return {"left": l, "top": t, "right": l + w, "bottom": t + h}


def screen_summary(elements: list[dict[str, Any]] | tuple[dict[str, Any], ...], *, max_chars: int = MAX_SCREEN_SUMMARY) -> str:
    """Untrusted text of visible names for prompt-injection scanning only."""

    parts = [str(e.get("name", "")) for e in elements if e.get("name") and e.get("name") != PASSWORD_MASK]
    return "\n".join(parts)[:max_chars]


def walk_a11y_tree(
    root: T,
    *,
    describe: Callable[[T], dict[str, Any]],
    children: Callable[[T], list[T]],
    release: Callable[[T], None],
    max_depth: int,
    max_elements: int,
    id_prefix: str,
) -> tuple[tuple[dict[str, Any], ...], bool]:
    """Pre-order walk of an accessibility subtree with hard caps.

    ``root`` itself is not included in the result; its descendants start at
    depth 1. Each child handle is released exactly once: after descending,
    when dropped as an unnamed container, below the depth limit (for honest
    truncation) and when left on the stack after the element cap is hit.
    Password elements are masked, their children are never read, and their
    handle is released immediately. Any exception raised while describing a
    node skips that node instead of failing the whole observation.
    """

    kept: list[dict[str, Any]] = []
    truncated = False
    stack: list[tuple[T, int, bool]] = [(root, 0, False)]
    while stack:
        element, depth, owned = stack.pop()
        try:
            if depth > 0:
                if len(kept) >= max_elements:
                    truncated = True
                    continue
                try:
                    raw = describe(element) or {}
                except Exception:
                    continue
                role = clip_text(raw.get("role"), 64) or "custom"
                is_password = bool(raw.get("is_password"))
                name = PASSWORD_MASK if is_password else clip_text(raw.get("name"), MAX_NAME_CHARS)
                identifier = "" if is_password else clip_text(raw.get("automation_id"), MAX_IDENTIFIER_CHARS)
                bounds = raw.get("bounds")
                clean_bounds_value = None
                if isinstance(bounds, dict) and all(
                    isinstance(bounds.get(k), (int, float)) and not isinstance(bounds.get(k), bool)
                    for k in ("left", "top", "right", "bottom")
                ):
                    clean_bounds_value = clean_bounds(
                        bounds["left"],
                        bounds["top"],
                        bounds["right"] - bounds["left"],
                        bounds["bottom"] - bounds["top"],
                    )
                keep = not (role in NAMED_ONLY_CONTAINERS and not name)
                if keep:
                    kept.append(
                        {
                            "id": f"{id_prefix}-{len(kept)}",
                            "role": role,
                            "name": name,
                            "automation_id": identifier,
                            "runtime_id": "",
                            "is_password": is_password,
                            "enabled": bool(raw.get("enabled", True)),
                            "offscreen": bool(raw.get("offscreen", False)),
                            "depth": depth,
                            "bounds": clean_bounds_value,
                        }
                    )
                if is_password:
                    continue
            if depth < max_depth:
                try:
                    kids = children(element)
                except Exception:
                    kids = []
                if kids:
                    for child in reversed(kids):
                        stack.append((child, depth + 1, True))
                    continue
        finally:
            if owned:
                try:
                    release(element)
                except Exception:
                    pass
    return tuple(kept), truncated
