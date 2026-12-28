"""Local UI Automation evidence for a single approved visual click."""

from __future__ import annotations

from .domain import Observation


# Restrict postconditions to named controls. Never accept a generic screen
# difference, text expression, executable predicate or model success flag.
EFFECT_ROLES = (
    "button", "check_box", "combo_box", "document", "edit", "hyperlink",
    "list_item", "menu_item", "radio_button", "split_button", "status_bar",
    "tab_item", "text", "tree_item",
)


def valid_effect(effect: object) -> bool:
    if not isinstance(effect, dict) or set(effect) != {"kind", "role", "name"}:
        return False
    name = effect["name"]
    return (
        effect["kind"] in ("appears", "disappears")
        and effect["role"] in EFFECT_ROLES
        and isinstance(name, str) and name.isprintable() and 1 <= len(name) <= 120
        and name == name.strip()
    )


def _window(frame: Observation) -> tuple | None:
    state = frame.state or {}
    window = state.get("window") or {}
    if (state.get("truncated") or not frame.elements or not frame.app
            or any(element.get("is_password") for element in frame.elements)
            or not isinstance(window, dict) or window.get("minimized")
            or any(type(window.get(k)) is not int or window[k] <= 0 for k in ("hwnd", "pid"))):
        return None
    return (frame.driver_id, frame.app, window["hwnd"], window["pid"], window.get("runtime_id"))


def _count(effect: dict[str, str], frame: Observation) -> int:
    return sum(
        not element.get("offscreen")
        and element.get("role") == effect["role"]
        and element.get("name") == effect["name"]
        for element in frame.elements
    )


def effect_possible(effect: dict[str, str] | None, before: Observation) -> bool:
    """Require a unique starting point for the proposed UI change."""
    if not valid_effect(effect) or _window(before) is None:
        return False
    return _count(effect, before) == (1 if effect["kind"] == "disappears" else 0)


def verify_effect(effect: dict[str, str] | None, before: Observation, after: Observation) -> bool:
    """Check a specific visible transition, without asserting business success."""
    if not effect_possible(effect, before) or _window(before) != _window(after):
        return False
    return _count(effect, after) == (1 if effect["kind"] == "appears" else 0)
