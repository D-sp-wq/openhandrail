"""Read-only screen guidance: numbered/grid annotations and point-and-speak.

This module implements spec 5.7 (design 2.1.3(6) / 2.2.2(H)) with a hard
read-only boundary (see ADR 0032):

- ``OverlayAnnotationService`` takes already-collected read-only observation
  elements (or coordinates) and returns numbered / grid / highlight
  annotations ``{element_id, index_or_grid, bbox, source, confidence}``. It
  never injects input and never captures anything on its own.
- ``PointAndSpeakResolver`` merges a pointer region and a spoken utterance into
  ranked candidate targets with confidence. Candidates must be confirmed by the
  user; the resolver never auto-executes and returns ``TARGET_UNRESOLVED``
  instead of guessing when it cannot locate a target reliably.
- ``CrossCheckProvider`` / ``CrossCheckResult`` is the optional second-model
  verification port (default off). A divergence must downgrade to per-step
  approval; it can never replace the server-side policy or bypass a hard block.

No I/O, no persistence, and no third-party dependencies live here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from .domain import AppError, Observation

OVERLAY_SCHEMA = "openhandrail.overlay-annotations/v1"
POINT_AND_SPEAK_SCHEMA = "openhandrail.point-and-speak/v1"
CROSSCHECK_DIVERGENCE = "CROSSCHECK_DIVERGENCE"

DEFAULT_CONFIDENCE_THRESHOLD = 0.6
DEFAULT_RESOLVE_THRESHOLD = 0.5
DEFAULT_MAX_CANDIDATES = 5
# 3x3 grid used for the ``grid`` annotation mode.
GRID_ROWS = 3
GRID_COLS = 3
_MAX_ELEMENTS = 200
_PASSWORD_NAME = "••••••"


@dataclass(frozen=True)
class OverlayAnnotation:
    element_id: str
    index_or_grid: str
    bbox: tuple[float, float, float, float]
    source: str
    confidence: float
    uncertain: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "element_id": self.element_id,
            "index_or_grid": self.index_or_grid,
            "bbox": [float(value) for value in self.bbox],
            "source": self.source,
            "confidence": round(float(self.confidence), 3),
            "uncertain": self.uncertain,
        }


@dataclass(frozen=True)
class CrossCheckResult:
    """Second-model verification outcome for one primary conclusion."""

    agree: bool
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"agree": bool(self.agree), "reason": self.reason}


class CrossCheckProvider(Protocol):
    """Optional second-model verifier (default off). Read-only, no side effects."""

    def verify(
        self,
        *,
        intent: str,
        coords: tuple[float, float] | None,
        risk: str,
        primary: dict[str, Any],
    ) -> CrossCheckResult:  # pragma: no cover - protocol
        ...


@dataclass(frozen=True)
class PointAndSpeakCandidate:
    element_id: str
    label: str
    confidence: float
    bbox: tuple[float, float, float, float] | None
    signals: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "element_id": self.element_id,
            "label": self.label,
            "confidence": round(float(self.confidence), 3),
            "bbox": [float(value) for value in self.bbox] if self.bbox else [],
            "signals": list(self.signals),
        }


def _element_id(element: dict[str, Any], index: int) -> str:
    for key in ("id", "element_id", "identifier", "automation_id"):
        value = element.get(key)
        if isinstance(value, str) and value:
            return value
    return f"element-{index}"


def _element_label(element: dict[str, Any]) -> str:
    for key in ("name", "label", "value"):
        value = element.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _coerce_bbox(element: dict[str, Any]) -> tuple[float, float, float, float] | None:
    """Normalize the many element-rect shapes into ``[x, y, width, height]``.

    Accepts ``bbox``/``bounds`` as a 4-item sequence or a
    ``{x,y,width,height}``/``{left,top,right,bottom}`` mapping, plus ``rect``.
    """

    for key in ("bbox", "bounds", "rect", "rect_norm"):
        raw = element.get(key)
        if raw is None:
            continue
        if isinstance(raw, dict):
            left = raw.get("left", raw.get("x"))
            top = raw.get("top", raw.get("y"))
            right = raw.get("right")
            bottom = raw.get("bottom")
            width = raw.get("width")
            height = raw.get("height")
            x = _as_float(left)
            y = _as_float(top)
            if x is None or y is None:
                continue
            if width is None and right is not None:
                r = _as_float(right)
                width = None if r is None else r - x
            if height is None and bottom is not None:
                b = _as_float(bottom)
                height = None if b is None else b - y
            w = _as_float(width)
            h = _as_float(height)
            if w is None or h is None:
                continue
            return (x, y, w, h)
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            values = [_as_float(item) for item in raw]
            if any(item is None for item in values):
                continue
            return (values[0], values[1], values[2], values[3])  # type: ignore[return-value]
    return None


def _clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, value))


class OverlayAnnotationService:
    """Pure, read-only annotation generator (no input, no capture, no I/O)."""

    def __init__(
        self,
        *,
        confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
        grid_rows: int = GRID_ROWS,
        grid_cols: int = GRID_COLS,
    ) -> None:
        self.confidence_threshold = float(confidence_threshold)
        self.grid_rows = max(1, min(int(grid_rows), 12))
        self.grid_cols = max(1, min(int(grid_cols), 12))

    def describe(self) -> dict[str, Any]:
        return {
            "schema": OVERLAY_SCHEMA,
            "read_only": True,
            "injects_input": False,
            "captures_screen": False,
            "modes": ["numbered", "grid"],
            "default_mode": "numbered",
            "confidence_threshold": self.confidence_threshold,
            "note": (
                "屏幕引导只读标注：输出编号/网格/高亮与来源、置信度；"
                "鼠标穿透、不抢焦点、永不注入输入或截图；低置信度标「不确定」。见 ADR 0032。"
            ),
        }

    def annotate(
        self,
        elements: Any,
        *,
        mode: str = "numbered",
        app: str = "",
        source: str = "perception",
    ) -> dict[str, Any]:
        if not isinstance(elements, (list, tuple)):
            raise AppError("INVALID_OVERLAY_REQUEST", "elements 必须是元素数组。", status=422)
        if mode not in {"numbered", "grid"}:
            raise AppError("INVALID_OVERLAY_REQUEST", "mode 必须是 numbered 或 grid。", status=422)

        clean: list[tuple[str, str, str, tuple[float, float, float, float] | None, float]] = []
        for index, raw in enumerate(elements):
            if not isinstance(raw, dict):
                continue
            if raw.get("is_password"):
                continue
            if len(clean) >= _MAX_ELEMENTS:
                break
            element_id = _element_id(raw, index)
            label = _element_label(raw)
            item_source = raw.get("source")
            item_source = item_source if isinstance(item_source, str) and item_source else source
            raw_conf = _as_float(raw.get("confidence"))
            confidence = _clamp_unit(raw_conf if raw_conf is not None else 1.0)
            clean.append((element_id, label, item_source, _coerce_bbox(raw), confidence))

        union = self._union_bbox([bbox for (_, _, _, bbox, _) in clean if bbox])
        annotations: list[OverlayAnnotation] = []
        for order, (element_id, _label, item_source, bbox, confidence) in enumerate(clean, start=1):
            if mode == "grid":
                index_or_grid = self._grid_label(bbox, union, order)
            else:
                index_or_grid = str(order)
            annotations.append(
                OverlayAnnotation(
                    element_id=element_id,
                    index_or_grid=index_or_grid,
                    bbox=bbox or (0.0, 0.0, 0.0, 0.0),
                    source=item_source,
                    confidence=confidence,
                    uncertain=confidence < self.confidence_threshold,
                )
            )

        uncertain = sum(1 for item in annotations if item.uncertain)
        return {
            "schema": OVERLAY_SCHEMA,
            "read_only": True,
            "injected": False,
            "captured": False,
            "app": app,
            "mode": mode,
            "annotations": [item.to_dict() for item in annotations],
            "count": len(annotations),
            "uncertain_count": uncertain,
            "confidence_threshold": self.confidence_threshold,
            "note": "只读标注，不注入输入；低置信度标记为「不确定」，绝不猜测点击。",
        }

    def annotate_observation(
        self,
        observation: Observation,
        *,
        mode: str = "numbered",
        app: str | None = None,
    ) -> dict[str, Any]:
        return self.annotate(
            list(observation.elements),
            mode=mode,
            app=app if app is not None else observation.app,
            source="perception",
        )

    def _union_bbox(
        self, bboxes: list[tuple[float, float, float, float]]
    ) -> tuple[float, float, float, float] | None:
        if not bboxes:
            return None
        min_x = min(b[0] for b in bboxes)
        min_y = min(b[1] for b in bboxes)
        max_x = max(b[0] + b[2] for b in bboxes)
        max_y = max(b[1] + b[3] for b in bboxes)
        return (min_x, min_y, max_x - min_x, max_y - min_y)

    def _grid_label(
        self,
        bbox: tuple[float, float, float, float] | None,
        union: tuple[float, float, float, float] | None,
        order: int,
    ) -> str:
        if bbox is not None and union is not None and union[2] > 0 and union[3] > 0:
            cx = bbox[0] + bbox[2] / 2
            cy = bbox[1] + bbox[3] / 2
            col = int((cx - union[0]) / union[2] * self.grid_cols)
            row = int((cy - union[1]) / union[3] * self.grid_rows)
            col = max(0, min(self.grid_cols - 1, col))
            row = max(0, min(self.grid_rows - 1, row))
            return f"r{row + 1}c{col + 1}"
        # No geometry available: fall back to a deterministic reading-order grid.
        col = (order - 1) % self.grid_cols
        row = ((order - 1) // self.grid_cols) % self.grid_rows
        return f"r{row + 1}c{col + 1}"


def _region_bbox(region: Any) -> tuple[float, float, float, float] | None:
    if region is None:
        return None
    if isinstance(region, dict):
        return _coerce_bbox({"rect": region})
    if isinstance(region, (list, tuple)) and len(region) == 4:
        return _coerce_bbox({"bbox": list(region)})
    return None


def _overlap_ratio(
    bbox: tuple[float, float, float, float],
    region: tuple[float, float, float, float],
) -> float:
    ax1, ay1, aw, ah = bbox
    bx1, by1, bw, bh = region
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    inter_w = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = inter_w * inter_h
    elem_area = aw * ah
    if elem_area > 0:
        return _clamp_unit(inter / elem_area)
    # Degenerate element box: treat a region containing its point as a hit.
    if bx1 <= ax1 <= bx2 and by1 <= ay1 <= by2:
        return 1.0
    return 0.0


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"\s+", "", text.lower())
    return {compact[i : i + 2] for i in range(len(compact) - 1)} if len(compact) >= 2 else set()


def _text_match(element: dict[str, Any], utterance: str) -> float:
    """Fuzzy 0–1 match between an element's label/name and a spoken utterance."""

    needle = (utterance or "").strip().lower()
    if not needle:
        return 0.0
    haystack = " ".join(
        str(element.get(key) or "") for key in ("name", "label", "value", "role")
    ).strip().lower()
    if not haystack:
        return 0.0
    if needle in haystack:
        return 1.0
    # The element's own short label appearing inside the utterance is a strong hit.
    for key in ("name", "label", "value"):
        value = str(element.get(key) or "").strip().lower()
        if len(value) >= 2 and value in needle:
            return 1.0
    needle_grams = _bigrams(needle)
    hay_grams = _bigrams(haystack)
    if needle_grams and hay_grams:
        overlap = len(needle_grams & hay_grams) / len(needle_grams)
        if overlap > 0:
            return _clamp_unit(overlap)
    return 0.0


class PointAndSpeakResolver:
    """Merge a pointer region + utterance into ranked candidate targets.

    Returns candidates only; the caller (console) must confirm one before it can
    enter the approval pipeline. Never guesses: an unreliable top score raises
    ``TARGET_UNRESOLVED``.
    """

    def __init__(
        self,
        *,
        confidence_threshold: float = DEFAULT_RESOLVE_THRESHOLD,
        max_candidates: int = DEFAULT_MAX_CANDIDATES,
    ) -> None:
        self.confidence_threshold = float(confidence_threshold)
        self.max_candidates = max(1, min(int(max_candidates), 20))

    def describe(self) -> dict[str, Any]:
        return {
            "schema": POINT_AND_SPEAK_SCHEMA,
            "read_only": True,
            "injects_input": False,
            "auto_executes": False,
            "requires_confirmation": True,
            "confidence_threshold": self.confidence_threshold,
            "note": "指向并口述只产出候选目标（含置信度），须用户确认后才进入审批；无法可靠定位返回 TARGET_UNRESOLVED，绝不猜测。",
        }

    def resolve(
        self,
        elements: Any,
        *,
        region: Any = None,
        utterance: str = "",
        app: str = "",
    ) -> dict[str, Any]:
        if not isinstance(elements, (list, tuple)):
            raise AppError("INVALID_OVERLAY_REQUEST", "elements 必须是元素数组。", status=422)
        if not isinstance(utterance, str):
            raise AppError("INVALID_OVERLAY_REQUEST", "utterance 必须是字符串。", status=422)
        region_rect = _region_bbox(region)

        candidates: list[PointAndSpeakCandidate] = []
        for index, raw in enumerate(elements):
            if not isinstance(raw, dict) or raw.get("is_password"):
                continue
            bbox = _coerce_bbox(raw)
            signals: list[str] = []
            score = 0.0
            if region_rect is not None and bbox is not None:
                overlap = _overlap_ratio(bbox, region_rect)
                if overlap > 0:
                    score += 0.6 * overlap
                    signals.append("region")
            text_score = _text_match(raw, utterance)
            if text_score > 0:
                score += 0.6 * text_score
                signals.append("utterance")
            if not signals:
                continue
            # Multiple independent signals agreeing on the same element are merged
            # into a single higher-confidence candidate (no duplicate entries).
            if len(set(signals)) > 1:
                score += 0.15
            confidence = _clamp_unit(score)
            label = _element_label(raw) or raw.get("role", "") or ""
            candidates.append(
                PointAndSpeakCandidate(
                    element_id=_element_id(raw, index),
                    label=str(label),
                    confidence=confidence,
                    bbox=bbox,
                    signals=tuple(dict.fromkeys(signals)),
                )
            )

        candidates.sort(key=lambda item: item.confidence, reverse=True)
        candidates = candidates[: self.max_candidates]
        top = candidates[0].confidence if candidates else 0.0
        if top < self.confidence_threshold:
            raise AppError(
                "TARGET_UNRESOLVED",
                "无法可靠定位目标，未做任何猜测；请更明确地指向或描述目标。",
                status=409,
                details={"candidates": [item.to_dict() for item in candidates]},
            )
        return {
            "schema": POINT_AND_SPEAK_SCHEMA,
            "read_only": True,
            "injected": False,
            "auto_executed": False,
            "requires_confirmation": True,
            "app": app,
            "region": region,
            "utterance": utterance,
            "candidates": [item.to_dict() for item in candidates],
            "note": "候选目标需用户确认后才进入审批；本接口只读，不注入输入、不自动执行。",
        }