"""Skill packs: read-only discovery of local, declarative skill manifests.

生态扩展的第一级（见 docs/ecosystem.md、ADR 0017）：技能包只是本地目录里
的一份 manifest JSON（名称/描述/触发词/工作流模板引用/所需权限声明），
不含代码、不含动作、不含审批凭证。发现与列举全程只读；真正执行时仍走
既有工作流回放管线（ControlPlane.replay_workflow）：策略重新分级、外部
副作用逐次审批、硬禁止仍拦截。技能包声明的权限只是「我需要什么」的
透明声明，不能放大权限、不能绕过策略——manifest 里出现任何试图声明
免审批/绕过/可执行内容的字段都会被整体拒绝（fail-closed）。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable

from .domain import AppError

SKILL_SCHEMA = "openhandrail.skill-pack/v1"
MANIFEST_NAME = "skill.json"
MAX_MANIFEST_BYTES = 64 * 1024
MAX_SKILL_PACKS = 100

# 权限声明白名单：与既有风险分级对齐，只是声明、不是授权。
ALLOWED_PERMISSIONS = frozenset({
    "read_only",            # 只观察/读取
    "reversible_write",     # 可逆写入（如在便签写草稿）
    "external_side_effect", # 外部副作用（发送/提交，执行时仍逐次审批）
    "workflow_replay",      # 引用并回放工作流模板
    "watch_notify",         # 事件驱动 watch 只通知
})

_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,63}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_TEMPLATE_REF_RE = re.compile(r"^[^\s]{1,120}$")

_ALLOWED_FIELDS = frozenset({
    "schema", "id", "name", "description", "version", "author",
    "triggers", "workflow_template", "permissions", "homepage",
})
# 出现即拒绝：任何可执行内容或绕过语义都不属于技能包格式。
_FORBIDDEN_FIELDS = frozenset({
    "command", "script", "code", "executable", "entrypoint", "actions",
    "steps", "approval", "approve", "bypass", "skip_approval",
    "auto_approve", "policy", "shell", "url", "download",
})


def _invalid(message: str) -> AppError:
    return AppError("INVALID_SKILL_PACK", message, status=422)


def validate_manifest(data: Any) -> dict[str, Any]:
    """Validate one manifest strictly; return a normalized copy.

    Unknown fields are rejected rather than ignored: a future field that
    smuggles execution semantics must fail loudly on old versions.
    """
    if not isinstance(data, dict):
        raise _invalid("技能包 manifest 必须是 JSON 对象。")
    keys = set(data)
    forbidden = keys & _FORBIDDEN_FIELDS
    if forbidden:
        raise _invalid(
            f"技能包不得声明可执行/绕过字段：{', '.join(sorted(forbidden))}。"
            "技能包只是声明，执行走工作流回放与审批管线。"
        )
    unknown = keys - _ALLOWED_FIELDS
    if unknown:
        raise _invalid(f"技能包 manifest 含未知字段：{', '.join(sorted(unknown))}。")
    if data.get("schema") != SKILL_SCHEMA:
        raise _invalid(f"技能包 schema 必须是 {SKILL_SCHEMA}。")

    skill_id = data.get("id")
    if not isinstance(skill_id, str) or not _ID_RE.fullmatch(skill_id):
        raise _invalid("技能包 id 必须是小写字母开头的 slug（2–64 字符）。")
    name = data.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise _invalid("技能包 name 必须是 1–80 字符。")
    description = data.get("description", "")
    if not isinstance(description, str) or len(description) > 500:
        raise _invalid("技能包 description 必须是 500 字符以内的字符串。")
    version = data.get("version", "0.1.0")
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        raise _invalid("技能包 version 必须是语义化版本（如 0.1.0）。")
    author = data.get("author", "")
    if not isinstance(author, str) or len(author) > 80:
        raise _invalid("技能包 author 必须是 80 字符以内的字符串。")
    homepage = data.get("homepage", "")
    if not isinstance(homepage, str) or len(homepage) > 200 or (
        homepage and not homepage.startswith("https://")
    ):
        raise _invalid("技能包 homepage 如填写必须是 https:// 链接。")

    triggers = data.get("triggers", [])
    if (
        not isinstance(triggers, list)
        or len(triggers) > 20
        or any(not isinstance(t, str) or not 1 <= len(t.strip()) <= 60 for t in triggers)
    ):
        raise _invalid("技能包 triggers 必须是至多 20 条、每条 1–60 字符的字符串列表。")

    template = data.get("workflow_template")
    if template is not None and (
        not isinstance(template, str) or not _TEMPLATE_REF_RE.fullmatch(template.strip())
    ):
        raise _invalid("workflow_template 必须是工作流模板 id 或名称（无空白，≤120 字符）。")

    permissions = data.get("permissions", [])
    if not isinstance(permissions, list) or any(
        not isinstance(p, str) for p in permissions
    ):
        raise _invalid("技能包 permissions 必须是字符串列表。")
    undeclared = set(permissions) - ALLOWED_PERMISSIONS
    if undeclared:
        raise _invalid(
            f"技能包声明了未知权限：{', '.join(sorted(undeclared))}。"
            f"允许的声明：{', '.join(sorted(ALLOWED_PERMISSIONS))}。"
        )
    if template and "workflow_replay" not in permissions:
        raise _invalid("引用工作流模板的技能包必须声明 workflow_replay 权限。")

    return {
        "schema": SKILL_SCHEMA,
        "id": skill_id,
        "name": name.strip(),
        "description": description.strip(),
        "version": version,
        "author": author.strip(),
        "homepage": homepage,
        "triggers": [t.strip() for t in triggers],
        "workflow_template": template.strip() if isinstance(template, str) else None,
        "permissions": sorted(set(permissions)),
        "notice": "技能包仅为声明：执行走工作流回放管线，策略重新分级、外部副作用逐次审批、硬禁止仍拦截；权限声明不是授权。",
    }


def load_manifest(path: Path) -> dict[str, Any]:
    """Load and validate one manifest file (size-capped, no symlink escape)."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise _invalid(f"无法读取技能包 manifest：{exc.strerror or exc}。") from exc
    if len(raw) > MAX_MANIFEST_BYTES:
        raise _invalid(f"技能包 manifest 超过 {MAX_MANIFEST_BYTES} 字节上限。")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _invalid("技能包 manifest 不是合法的 UTF-8 JSON。") from exc
    return validate_manifest(data)


def default_skill_dirs(data_dir: Path | None = None) -> list[Path]:
    """Discovery roots: env override, then <data_dir>/skills, then ./skills."""
    roots: list[Path] = []
    override = os.environ.get("OPENHANDRAIL_SKILLS_DIR")
    if override:
        roots.append(Path(override).expanduser())
    if data_dir is not None:
        roots.append(Path(data_dir) / "skills")
    roots.append(Path.cwd() / "skills")
    seen: set[Path] = set()
    unique: list[Path] = []
    for root in roots:
        resolved = root.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def discover_skill_packs(roots: Iterable[Path]) -> dict[str, Any]:
    """Read-only discovery: valid packs listed, invalid ones reported, none run."""
    packs: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    scanned: list[str] = []
    for root in roots:
        root = Path(root)
        scanned.append(str(root))
        if not root.is_dir():
            continue
        for manifest_path in sorted(root.glob(f"*/{MANIFEST_NAME}")):
            if len(packs) + len(errors) >= MAX_SKILL_PACKS:
                errors.append({"path": str(root), "error": f"技能包数量超过 {MAX_SKILL_PACKS} 上限，其余未扫描。"})
                break
            # 拒绝符号链接逃逸：manifest 必须真实位于扫描根目录之内。
            try:
                manifest_path.resolve().relative_to(root.resolve())
            except (OSError, ValueError):
                errors.append({"path": str(manifest_path), "error": "manifest 路径逃逸扫描目录，已拒绝。"})
                continue
            try:
                pack = load_manifest(manifest_path)
            except AppError as exc:
                errors.append({"path": str(manifest_path), "error": exc.message})
                continue
            if pack["id"] in seen_ids:
                errors.append({"path": str(manifest_path), "error": f"技能包 id 重复：{pack['id']}，已跳过后者。"})
                continue
            seen_ids.add(pack["id"])
            pack["source_dir"] = str(manifest_path.parent)
            packs.append(pack)
    return {
        "schema": "openhandrail.skill-packs/v1",
        "read_only": True,
        "executes_on_discovery": False,
        "roots": scanned,
        "packs": packs,
        "errors": errors,
        "note": "发现与列举只读；执行技能包引用的工作流模板仍走回放管线与逐次审批。",
    }


def match_triggers(packs: Iterable[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """Suggest packs whose trigger phrase appears in the user's message.

    Suggestion only: matching never creates, approves or executes a task.
    """
    needle = (text or "").strip().lower()
    if not needle:
        return []
    matched = []
    for pack in packs:
        hits = [t for t in pack.get("triggers", []) if t.lower() in needle]
        if hits:
            matched.append({"id": pack["id"], "name": pack["name"], "matched_triggers": hits})
    return matched
