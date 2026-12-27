"""MCP 只读服务（stdio，JSON-RPC 2.0，标准库实现）。

只读先行（见 ADR 0012）：只暴露 ``system_info`` / ``list_tasks`` /
``get_task`` / ``benchmark_summary`` 四个只读工具，让 Claude Code、WorkBuddy
等 MCP 客户端能观察 OpenHandrail 的能力与任务状态。**不提供**创建任务、
批准、执行、停止等任何写工具；写工具的引入需单独 ADR 评审。

实现要点：

* 不构造 ``ControlPlane``：其初始化会恢复中断任务并加载凭据，与只读定位
  冲突。任务数据直接以 SQLite ``mode=ro`` 打开用户数据目录的数据库读取，
  数据库不存在时返回空列表且不创建任何文件。
* 任务输出走字段白名单，并递归剔除疑似凭据字段；不回显 API Key、
  审批动作哈希等敏感内容。
* stdout 只输出 JSON-RPC 消息（一行一条），诊断信息走 stderr。
"""

from __future__ import annotations

import json
import platform
import sqlite3
import sys
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .benchmark import run_benchmark
from .domain import MAX_GOAL_LENGTH, MAX_PLAN_STEPS
from .runtime import MAX_ACTIVE_TASKS
from .drivers.sandbox import SandboxDriver
from .drivers.windows_input_driver import input_supported
from .drivers.windows_probe import probe_supported
from .drivers.windows_uia_driver import uia_supported
from .hotkey import DEFAULT_HOTKEY, DEFAULT_SUMMON_HOTKEY, hotkey_supported
from .safety import SafetyPolicy

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
SERVER_NAME = "openhandrail"
READ_ONLY_NOTE = (
    "只读 MCP 服务：仅观察系统能力、任务状态与沙盒基准，"
    "不提供创建/批准/执行/停止等写操作。"
)

# 任务摘要白名单（与 runtime._task_summary 一致）。
_TASK_SUMMARY_FIELDS = (
    "id", "goal", "mode", "provider_id", "provider_label", "driver_id",
    "status", "version", "verification", "created_at", "updated_at",
    "current_step", "total_steps", "error_code", "result_summary",
)
# 计划步骤白名单：不含动作原文与审批哈希。
_STEP_FIELDS = (
    "index", "title", "action_summary", "risk", "decision", "rule_id",
    "state", "verification", "result_summary", "error_code",
)
_SENSITIVE_MARKERS = ("api_key", "secret", "token", "password", "credential", "action_hash")


def _scrub(value: Any) -> Any:
    """Recursively drop credential-looking keys from outgoing payloads."""

    if isinstance(value, dict):
        return {
            key: _scrub(item)
            for key, item in value.items()
            if not any(marker in key.lower() for marker in _SENSITIVE_MARKERS)
        }
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _task_summary(task: dict[str, Any]) -> dict[str, Any]:
    return {key: task.get(key) for key in _TASK_SUMMARY_FIELDS}


def _task_detail(task: dict[str, Any]) -> dict[str, Any]:
    detail = _task_summary(task)
    detail["summary"] = task.get("summary")
    detail["plan_summary"] = task.get("plan_summary")
    detail["error_message"] = task.get("error_message")
    detail["steps"] = [
        {key: step.get(key) for key in _STEP_FIELDS}
        for step in task.get("plan", [])
        if isinstance(step, dict)
    ]
    pending = task.get("pending_approval")
    detail["pending_approval"] = (
        {
            "title": pending.get("title"),
            "risk": pending.get("risk"),
            "rule_id": pending.get("rule_id"),
            "expires_at": pending.get("expires_at"),
            "note": "审批只能由用户在控制台逐次确认，MCP 只读服务不能批准。",
        }
        if isinstance(pending, dict)
        else None
    )
    return _scrub(detail)


class ReadOnlyStore:
    """Read task history straight from SQLite in ``mode=ro``; never writes."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection | None:
        if not self.db_path.is_file():
            return None
        uri = self.db_path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 200))
        conn = self._connect()
        if conn is None:
            return []
        try:
            rows = conn.execute(
                "SELECT data FROM tasks ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        except sqlite3.Error:
            return []
        finally:
            conn.close()
        tasks = []
        for row in rows:
            try:
                tasks.append(_task_summary(json.loads(row["data"])))
            except (ValueError, TypeError):
                continue
        return _scrub(tasks)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT data FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        except sqlite3.Error:
            return None
        finally:
            conn.close()
        if row is None:
            return None
        try:
            return _task_detail(json.loads(row["data"]))
        except (ValueError, TypeError):
            return None


def system_info() -> dict[str, Any]:
    """Capability snapshot without constructing a ControlPlane (no side effects)."""

    return {
        "name": "OpenHandrail",
        "version": __version__,
        "runtime": "python",
        "python": platform.python_version(),
        "platform": platform.system().lower(),
        "platform_detail": platform.platform(),
        "driver": SandboxDriver().capabilities().to_dict(),
        "native_probe": {"windows_supported": probe_supported(), "real_desktop_input": False},
        "uia_observer": {"supported": uia_supported(), "real_desktop_input": False},
        "input_control": {
            "supported": input_supported(),
            "enabled": False,
            "note": "真实输入默认关闭，需 handrail serve --driver windows-input 显式启用。",
        },
        "emergency_stop": {
            "supported": hotkey_supported(),
            "default_hotkey": DEFAULT_HOTKEY,
            "note": "只停不启；serve 运行时注册。",
        },
        "summon_hotkey": {
            "supported": hotkey_supported(),
            "default_hotkey": DEFAULT_SUMMON_HOTKEY,
            "note": "按下仅打开本机悬浮模式，不能创建/批准/执行任务。",
        },
        "safety": SafetyPolicy().describe(),
        "limits": {
            "max_goal_length": MAX_GOAL_LENGTH,
            "max_plan_steps": MAX_PLAN_STEPS,
            "max_active_tasks": MAX_ACTIVE_TASKS,
        },
        "mcp": {"read_only": True, "note": READ_ONLY_NOTE},
        "boundary": "local-stdio-only",
    }


TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "system_info",
        "description": "OpenHandrail 能力快照：版本、平台、默认沙盒驱动、热键与安全策略（只读）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_tasks",
        "description": "列出本地任务历史摘要（只读，不含凭据与审批哈希）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_task",
        "description": "按 id 读取单个任务详情与计划步骤状态（只读；待审批动作只能由用户在控制台确认）。",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "benchmark_summary",
        "description": "运行确定性沙盒基准并返回指标摘要（离线，不代表真实桌面成功率）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
)

_TOOL_NAMES = frozenset(tool["name"] for tool in TOOLS)


class McpReadOnlyServer:
    """Minimal MCP server over newline-delimited JSON-RPC 2.0 (stdio)."""

    def __init__(self, store: ReadOnlyStore) -> None:
        self.store = store
        self._benchmark_cache: dict[str, Any] | None = None

    # -------------------------------------------------------------- dispatch
    def handle(self, request: Any) -> dict[str, Any] | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return self._error(None, -32600, "Invalid Request")
        method = request.get("method")
        request_id = request.get("id")
        params = request.get("params") or {}
        if not isinstance(params, dict):
            return self._error(request_id, -32602, "Invalid params")
        if method == "initialize":
            return self._result(request_id, self._initialize(params))
        if isinstance(method, str) and method.startswith("notifications/"):
            return None
        if method == "ping":
            return self._result(request_id, {})
        if method == "tools/list":
            return self._result(request_id, {"tools": list(TOOLS)})
        if method == "tools/call":
            return self._result(request_id, self._call_tool(params))
        return self._error(request_id, -32601, f"Method not found: {method}")

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        version = (
            requested if requested in SUPPORTED_PROTOCOL_VERSIONS
            else SUPPORTED_PROTOCOL_VERSIONS[0]
        )
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": READ_ONLY_NOTE,
        }

    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return self._tool_error("arguments 必须是对象。")
        if name not in _TOOL_NAMES:
            return self._tool_error(
                f"未知工具：{name}。本服务只读，仅提供 "
                + "、".join(sorted(_TOOL_NAMES))
                + "；不提供创建/批准/执行/停止等写工具。"
            )
        try:
            payload = self._run_tool(name, arguments)
        except ValueError as exc:
            return self._tool_error(str(exc))
        return {
            "content": [
                {"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}
            ],
            "structuredContent": payload,
            "isError": False,
        }

    def _run_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if name == "system_info":
            return system_info()
        if name == "list_tasks":
            limit = arguments.get("limit", 50)
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise ValueError("limit 必须是整数。")
            return {"tasks": self.store.list_tasks(limit)}
        if name == "get_task":
            task_id = arguments.get("task_id")
            if not isinstance(task_id, str) or not task_id:
                raise ValueError("task_id 必须是非空字符串。")
            task = self.store.get_task(task_id)
            if task is None:
                raise ValueError(f"任务不存在：{task_id}")
            return task
        if name == "benchmark_summary":
            if self._benchmark_cache is None:
                report = run_benchmark()
                self._benchmark_cache = {
                    "schema": report["schema"],
                    "version": report["version"],
                    "disclaimer": report["disclaimer"],
                    "metrics": report["metrics"],
                }
            return self._benchmark_cache
        raise ValueError(f"未知工具：{name}")  # pragma: no cover - guarded above

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _result(request_id: Any, result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    @staticmethod
    def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    @staticmethod
    def _tool_error(message: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": message}], "isError": True}


def serve_stdio(
    store: ReadOnlyStore,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Serve MCP over stdio until EOF. Stdout carries JSON-RPC only."""

    source = stdin if stdin is not None else sys.stdin
    sink = stdout if stdout is not None else sys.stdout
    server = McpReadOnlyServer(store)
    print(f"OpenHandrail MCP 只读服务已启动（{READ_ONLY_NOTE}）", file=sys.stderr, flush=True)
    for line in source:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            response: dict[str, Any] | None = McpReadOnlyServer._error(
                None, -32700, "Parse error"
            )
        else:
            response = server.handle(request)
        if response is not None:
            sink.write(json.dumps(response, ensure_ascii=False) + "\n")
            sink.flush()
    return 0
