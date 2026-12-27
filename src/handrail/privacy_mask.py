"""User-configurable per-app privacy masking (ADR 0015).

Borrowed principle (Valen-Team/open-skydive, Apache-2.0): mask sensitive
apps at the observation layer instead of filtering text afterwards. This is
an independent implementation; no competitor code is reused.

Rules are ``pattern -> deny|mask_all|allow`` (fnmatch on the lower-cased
process/app name, first match wins). Suggested rules for banking / password
manager apps are *suggestions only*: they take effect only after the user
explicitly applies them (console button or ``handrail mask
apply-suggestions``). Masking never widens any capability: it only removes
or blanks observation content before planning, capture preview or fusion.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .domain import AppError, Observation
from .perception import AppMaskRule, RuleMaskPolicy

MASK_SCHEMA = "openhandrail.privacy-mask/v1"
MASK_MODES = ("allow", "mask_all", "deny")
_MAX_RULES = 100
_MAX_PATTERN_CHARS = 128
_MASK = "••••••"

# 仅建议、默认不生效：用户确认后才写入配置（见 ADR 0015）。
SUGGESTED_MASK_RULES: tuple[dict[str, str], ...] = (
    {"pattern": "*bank*", "mode": "deny", "category": "银行/金融",
     "reason": "进程名含 bank 的银行客户端默认建议完全遮罩"},
    {"pattern": "*1password*", "mode": "deny", "category": "密码管理器",
     "reason": "1Password 进程默认建议完全遮罩"},
    {"pattern": "*bitwarden*", "mode": "deny", "category": "密码管理器",
     "reason": "Bitwarden 进程默认建议完全遮罩"},
    {"pattern": "*keepass*", "mode": "deny", "category": "密码管理器",
     "reason": "KeePass 进程默认建议完全遮罩"},
    {"pattern": "*lastpass*", "mode": "deny", "category": "密码管理器",
     "reason": "LastPass 进程默认建议完全遮罩"},
    {"pattern": "*dashlane*", "mode": "deny", "category": "密码管理器",
     "reason": "Dashlane 进程默认建议完全遮罩"},
    {"pattern": "*password*", "mode": "deny", "category": "密码管理器",
     "reason": "进程名含 password 的应用默认建议完全遮罩"},
    {"pattern": "*authenticator*", "mode": "mask_all", "category": "验证码/令牌",
     "reason": "验证器应用默认建议抹除元素名称与值"},
    {"pattern": "*wallet*", "mode": "mask_all", "category": "钱包/支付",
     "reason": "钱包类应用默认建议抹除元素名称与值"},
)


def parse_mask_rules(raw: Any) -> tuple[AppMaskRule, ...]:
    """Validate a rule list from JSON/config/API; fail closed on bad input."""

    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise AppError("INVALID_MASK_RULES", "遮罩规则必须是数组。", status=422)
    if len(raw) > _MAX_RULES:
        raise AppError("INVALID_MASK_RULES", f"遮罩规则最多 {_MAX_RULES} 条。", status=422)
    rules: list[AppMaskRule] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise AppError("INVALID_MASK_RULES", "每条遮罩规则必须是对象。", status=422)
        pattern = item.get("pattern")
        mode = item.get("mode")
        if not isinstance(pattern, str) or not pattern.strip():
            raise AppError("INVALID_MASK_RULES", "遮罩规则 pattern 必须是非空字符串。", status=422)
        pattern = pattern.strip().lower()
        if len(pattern) > _MAX_PATTERN_CHARS:
            raise AppError("INVALID_MASK_RULES", "遮罩规则 pattern 过长。", status=422)
        if mode not in MASK_MODES:
            raise AppError(
                "INVALID_MASK_RULES",
                f"遮罩模式必须是 {'|'.join(MASK_MODES)}，收到：{mode!r}。",
                status=422,
            )
        if pattern in seen:
            continue  # 首个命中生效，重复 pattern 忽略后续
        seen.add(pattern)
        rules.append(AppMaskRule(pattern=pattern, mode=mode))
    return tuple(rules)


def rules_to_json(rules: tuple[AppMaskRule, ...]) -> list[dict[str, str]]:
    return [{"pattern": rule.pattern, "mode": rule.mode} for rule in rules]


@dataclass(frozen=True)
class MaskConfig:
    rules: tuple[AppMaskRule, ...] = field(default_factory=tuple)
    source: str = "none"  # none | console | config_file | cli

    @property
    def policy(self) -> RuleMaskPolicy:
        return RuleMaskPolicy(self.rules)

    def decision_detail(self, app: str) -> dict[str, Any]:
        matched = self.policy.matched_rule(app)
        return {
            "app": app or "",
            "decision": matched.mode if matched else "allow",
            "matched_pattern": matched.pattern if matched else None,
            "source": self.source,
        }

    def describe(self) -> dict[str, Any]:
        applied = {rule.pattern for rule in self.rules}
        return {
            "schema": MASK_SCHEMA,
            "source": self.source,
            "rules": rules_to_json(self.rules),
            "rule_count": len(self.rules),
            "suggestions": [
                {**item, "applied": item["pattern"] in applied}
                for item in SUGGESTED_MASK_RULES
            ],
            "note": (
                "按应用隐私遮罩：deny 丢弃元素与截图预览，mask_all 抹除元素名称/值"
                "并丢弃截图预览，allow 放行（首个命中生效）。建议清单默认不生效，"
                "需用户确认应用；遮罩决策与配置变更写入本地审计。见 ADR 0015。"
            ),
        }


def with_suggestions(config: MaskConfig) -> MaskConfig:
    """Append not-yet-present suggested rules (explicit user confirmation)."""

    existing = {rule.pattern for rule in config.rules}
    extra = tuple(
        AppMaskRule(pattern=item["pattern"], mode=item["mode"])
        for item in SUGGESTED_MASK_RULES
        if item["pattern"] not in existing
    )
    return MaskConfig(rules=config.rules + extra, source=config.source)


def load_mask_config_file(path: Path) -> MaskConfig:
    """Load ``{"rules": [{"pattern": ..., "mode": ...}]}``; missing -> empty."""

    if not path.is_file():
        return MaskConfig(source="config_file")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AppError(
            "INVALID_MASK_CONFIG", f"遮罩配置文件无法解析：{path}（{exc}）。", status=422
        ) from exc
    if not isinstance(raw, dict):
        raise AppError("INVALID_MASK_CONFIG", "遮罩配置文件必须是 JSON 对象。", status=422)
    return MaskConfig(rules=parse_mask_rules(raw.get("rules")), source="config_file")


def save_mask_config_file(path: Path, config: MaskConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": MASK_SCHEMA, "rules": rules_to_json(config.rules)}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def apply_mask_to_observation(
    observation: Observation, config: MaskConfig
) -> tuple[Observation, dict[str, Any]]:
    """Blank an observation copy per decision; the driver state is untouched."""

    detail = config.decision_detail(observation.app)
    decision = detail["decision"]
    if decision == "allow":
        return observation, detail
    state = dict(observation.state or {})
    window = state.get("window")
    if isinstance(window, dict):
        state["window"] = {**window, "title": _MASK}
    state.pop("ocr_text", None)
    if decision == "deny":
        masked = replace(
            observation,
            summary=f"前台应用 {observation.app or '未知'} 已按隐私遮罩完全遮蔽（deny），元素与文字不进入规划。",
            elements=(),
            state=state,
            untrusted_content="",
        )
        return masked, detail
    elements = []
    for element in observation.elements:
        cleaned = dict(element)
        for key in ("name", "label", "value"):
            if cleaned.get(key):
                cleaned[key] = _MASK
        elements.append(cleaned)
    masked = replace(
        observation,
        summary=f"前台应用 {observation.app or '未知'} 已按隐私遮罩抹除元素名称与值（mask_all）。",
        elements=tuple(elements),
        state=state,
        untrusted_content="",
    )
    return masked, detail


def apply_mask_to_capture(
    result: dict[str, Any], config: MaskConfig
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Discard screenshot preview/OCR text for deny and mask_all apps.

    Pixels cannot be partially blanked without an image pipeline, so both
    non-allow decisions drop the preview entirely (fail closed).
    """

    app = str(result.get("app") or "")
    detail = config.decision_detail(app)
    if detail["decision"] == "allow":
        return result, detail
    masked = {
        **result,
        "width": 0,
        "height": 0,
        "jpeg": "",
        "text": "",
        "status": "masked",
        "mask_decision": detail["decision"],
        "matched_pattern": detail["matched_pattern"],
    }
    return masked, detail
