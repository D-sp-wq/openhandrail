"""MCP 只读服务测试：协议、只读工具、写工具不存在、脱敏与只读打开。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from handrail.domain import AppError
from handrail.mcp_server import (
    McpReadOnlyServer,
    McpSessionManager,
    McpWriteBridgeServer,
    ReadOnlyStore,
    serve_stdio,
)
from handrail.storage import Repository


class _FakePlane:
    """Minimal ControlPlane stand-in for write-bridge tests (no worker threads)."""

    def __init__(self, tasks: dict | None = None) -> None:
        self.tasks = dict(tasks or {})
        self.created: list[dict] = []

    def create_task(self, *, goal: str, mode: str = "act", **kwargs):
        task = {
            "id": "task-new", "goal": goal, "mode": mode,
            "provider_id": "demo", "provider_label": "演示", "driver_id": "sandbox",
            "status": "queued", "version": 0, "verification": "unverified",
            "created_at": "2026-12-28T00:00:00Z", "updated_at": "2026-12-28T00:00:00Z",
            "current_step": 0, "total_steps": 0, "error_code": None,
            "result_summary": "", "plan": [], "pending_approval": None,
            "api_key": "sk-should-not-leak",
        }
        self.created.append(task)
        self.tasks[task["id"]] = task
        return task

    def get_task(self, task_id: str):
        task = self.tasks.get(task_id)
        if task is None:
            raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
        return task


def _task_detail_fixture() -> dict:
    return {
        "id": "task-1", "goal": "点击发送", "mode": "dry_run",
        "provider_id": "demo", "provider_label": "演示", "driver_id": "sandbox",
        "status": "waiting_approval", "version": 3, "verification": "unverified",
        "created_at": "2026-12-27T00:00:00Z", "updated_at": "2026-12-27T00:01:00Z",
        "current_step": 1, "total_steps": 2, "error_code": None,
        "result_summary": None, "summary": "s", "plan_summary": "p", "error_message": None,
        "plan": [{
            "index": 0, "title": "点击发送", "action_summary": "点击 [发送]",
            "risk": "external_side_effect", "decision": "approve",
            "rule_id": "approval.external_side_effect", "state": "pending",
            "verification": "unverified", "result_summary": None, "error_code": None,
            "action": {"type": "click_element", "raw": "SECRET_ACTION_BODY"},
        }],
        "pending_approval": {
            "title": "点击发送", "risk": "external_side_effect",
            "rule_id": "approval.external_side_effect",
            "action_hash": "deadbeef", "expires_at": "2026-12-27T00:03:00Z",
            "screen_text": "未共享屏幕正文SECRET",
        },
        "api_key": "sk-secret-must-not-leak",
        "screen_text": "未共享屏幕正文TOP",
    }


def call(server: McpReadOnlyServer, method: str, params: dict | None = None, rid: int = 1):
    return server.handle(
        {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
    )


def tool_call(server: McpReadOnlyServer, name: str, arguments: dict | None = None):
    response = call(server, "tools/call", {"name": name, "arguments": arguments or {}})
    return response["result"]


class McpProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "openhandrail.db"
        self.server = McpReadOnlyServer(ReadOnlyStore(self.db))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_initialize_negotiates_version_and_declares_read_only(self) -> None:
        result = call(
            self.server, "initialize", {"protocolVersion": "2024-11-05"}
        )["result"]
        self.assertEqual(result["protocolVersion"], "2024-11-05")
        self.assertEqual(result["serverInfo"]["name"], "openhandrail")
        self.assertIn("只读", result["instructions"])
        fallback = call(self.server, "initialize", {"protocolVersion": "1999-01-01"})["result"]
        self.assertEqual(fallback["protocolVersion"], "2025-03-26")

    def test_tools_list_only_read_only_tools(self) -> None:
        tools = call(self.server, "tools/list")["result"]["tools"]
        self.assertEqual(
            [tool["name"] for tool in tools],
            ["system_info", "list_tasks", "get_task", "benchmark_summary"],
        )
        for tool in tools:
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertTrue(tool["annotations"]["idempotentHint"])
            self.assertFalse(tool["annotations"]["openWorldHint"])
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
            # outputSchema 规范化：每个工具都声明结构化输出。
            self.assertEqual(tool["outputSchema"]["type"], "object")
            self.assertTrue(tool["outputSchema"]["required"])

    def test_write_and_unknown_tools_are_rejected(self) -> None:
        for name in ("create_task", "approve", "resolve_approval", "stop_task",
                     "emergency_stop", "execute", "nope"):
            result = tool_call(self.server, name)
            self.assertTrue(result["isError"], name)
            self.assertIn("只读", result["content"][0]["text"])

    def test_unknown_method_and_notification(self) -> None:
        response = call(self.server, "resources/subscribe")
        self.assertEqual(response["error"]["code"], -32601)
        self.assertIsNone(
            self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )
        self.assertEqual(call(self.server, "ping")["result"], {})

    def test_system_info_has_no_credentials(self) -> None:
        result = tool_call(self.server, "system_info")
        self.assertFalse(result["isError"])
        payload = result["structuredContent"]
        self.assertEqual(payload["driver"]["id"], "sandbox")
        self.assertFalse(payload["driver"]["real_input"])
        self.assertTrue(payload["mcp"]["read_only"])
        self.assertNotIn("api_key", json.dumps(payload).lower())

    def test_list_and_get_task_read_only_and_scrubbed(self) -> None:
        # 数据库不存在：返回空且不创建文件。
        self.assertEqual(tool_call(self.server, "list_tasks")["structuredContent"], {"tasks": []})
        self.assertFalse(self.db.exists())

        repo = Repository(self.db)
        repo.save_task({
            "id": "task-1", "goal": "计算 12+34", "mode": "act",
            "provider_id": "demo", "provider_label": "演示", "driver_id": "sandbox",
            "status": "waiting_approval", "version": 3, "verification": "unverified",
            "created_at": "2026-12-27T00:00:00Z", "updated_at": "2026-12-27T00:01:00Z",
            "current_step": 1, "total_steps": 2, "error_code": None,
            "result_summary": None, "summary": "s", "plan_summary": "p",
            "error_message": None,
            "plan": [{
                "index": 0, "title": "点击发送", "action_summary": "点击 [发送]",
                "risk": "external_side_effect", "decision": "approve",
                "rule_id": "approval.external_side_effect", "state": "pending",
                "verification": "unverified", "result_summary": None, "error_code": None,
                "action": {"type": "click_element", "element_id": "send"},
            }],
            "pending_approval": {
                "title": "点击发送", "risk": "external_side_effect",
                "rule_id": "approval.external_side_effect",
                "action_hash": "deadbeef", "expires_at": "2026-12-27T00:03:00Z",
            },
            "api_key": "sk-should-never-leak",
        })
        repo.close()

        listed = tool_call(self.server, "list_tasks", {"limit": 10})["structuredContent"]
        self.assertEqual([task["id"] for task in listed["tasks"]], ["task-1"])
        detail = tool_call(self.server, "get_task", {"task_id": "task-1"})["structuredContent"]
        self.assertEqual(detail["steps"][0]["title"], "点击发送")
        self.assertNotIn("action", detail["steps"][0])
        self.assertEqual(detail["pending_approval"]["risk"], "external_side_effect")
        dumped = json.dumps(detail)
        self.assertNotIn("deadbeef", dumped)
        self.assertNotIn("sk-should-never-leak", dumped)
        self.assertNotIn("action_hash", dumped)

        missing = tool_call(self.server, "get_task", {"task_id": "nope"})
        self.assertTrue(missing["isError"])
        bad_limit = tool_call(self.server, "list_tasks", {"limit": "x"})
        self.assertTrue(bad_limit["isError"])

    def test_benchmark_summary_metrics(self) -> None:
        payload = tool_call(self.server, "benchmark_summary")["structuredContent"]
        self.assertEqual(payload["metrics"]["total_cases"], 12)
        self.assertEqual(payload["metrics"]["task_success_rate"], 1.0)
        self.assertIn("不代表真实桌面", payload["disclaimer"])

    def test_initialize_declares_resources_prompts_and_instructions(self) -> None:
        result = call(self.server, "initialize", {"protocolVersion": "2025-03-26"})["result"]
        self.assertIn("resources", result["capabilities"])
        self.assertIn("prompts", result["capabilities"])
        self.assertIn("不可代批", result["instructions"])

    def test_resources_and_prompts_are_read_only(self) -> None:
        resources = call(self.server, "resources/list")["result"]["resources"]
        uris = [r["uri"] for r in resources]
        self.assertIn("openhandrail://benchmark/summary", uris)
        self.assertIn("openhandrail://system/info", uris)
        read = call(self.server, "resources/read",
                    {"uri": "openhandrail://benchmark/summary"})["result"]
        payload = json.loads(read["contents"][0]["text"])
        self.assertEqual(payload["metrics"]["false_completion_rate"], 0.0)
        missing = call(self.server, "resources/read", {"uri": "openhandrail://nope"})
        self.assertEqual(missing["error"]["code"], -32002)
        prompts = call(self.server, "prompts/list")["result"]["prompts"]
        self.assertEqual([p["name"] for p in prompts], ["explain_read_only_boundary"])
        got = call(self.server, "prompts/get",
                   {"name": "explain_read_only_boundary"})["result"]
        self.assertIn("只读", got["messages"][0]["content"]["text"])
        bad = call(self.server, "prompts/get", {"name": "nope"})
        self.assertEqual(bad["error"]["code"], -32602)

    def test_argument_validation_and_structured_errors(self) -> None:
        unknown_arg = tool_call(self.server, "system_info", {"surprise": 1})
        self.assertTrue(unknown_arg["isError"])
        self.assertEqual(
            unknown_arg["structuredContent"]["error"]["code"], "INVALID_ARGUMENTS")
        missing = tool_call(self.server, "get_task", {})
        self.assertEqual(
            missing["structuredContent"]["error"]["code"], "INVALID_ARGUMENTS")
        out_of_range = tool_call(self.server, "list_tasks", {"limit": 999})
        self.assertTrue(out_of_range["isError"])
        unknown_tool = tool_call(self.server, "create_task")
        self.assertEqual(
            unknown_tool["structuredContent"]["error"]["code"], "UNKNOWN_TOOL")

    def test_serve_stdio_round_trip(self) -> None:
        requests = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-03-26"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            "not json",
        ]) + "\n"
        out = io.StringIO()
        code = serve_stdio(ReadOnlyStore(self.db), stdin=io.StringIO(requests), stdout=out)
        self.assertEqual(code, 0)
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([line.get("id") for line in lines], [1, 2, None])
        self.assertEqual(lines[2]["error"]["code"], -32700)


class McpWriteBridgeTests(unittest.TestCase):
    """写桥：会话、越权拒绝、脱敏、受限工具白名单、默认关闭。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "openhandrail.db"
        self.sessions = McpSessionManager()
        self.plane = _FakePlane({"task-1": _task_detail_fixture()})
        self.server = McpWriteBridgeServer(
            ReadOnlyStore(self.db), self.plane, self.sessions
        )
        self.token = self.sessions.open("agent-1").token

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def tool(self, name, arguments=None, token=None):
        params: dict = {"name": name, "arguments": arguments or {}}
        if token is not None:
            params["session"] = token
        return call(self.server, "tools/call", params)["result"]

    @staticmethod
    def error_code(result: dict) -> str:
        return result["structuredContent"]["error"]["code"]

    def test_tools_list_whitelists_only_create_and_query(self) -> None:
        tools = call(self.server, "tools/list")["result"]["tools"]
        names = [tool["name"] for tool in tools]
        self.assertEqual(
            names,
            ["system_info", "list_tasks", "get_task", "benchmark_summary",
             "create_task", "get_task_status"],
        )
        for forbidden in ("approve", "resolve_approval", "execute", "stop_task",
                          "emergency_stop"):
            self.assertNotIn(forbidden, names)
        create = next(tool for tool in tools if tool["name"] == "create_task")
        self.assertFalse(create["annotations"]["readOnlyHint"])

    def test_session_open_handshake_over_handle(self) -> None:
        opened = self.server.handle({
            "jsonrpc": "2.0", "id": 7, "method": "session/open",
            "params": {"identity": "agent-x"},
        })["result"]
        self.assertIn("token", opened)
        self.assertEqual(sorted(opened["scope"]), ["create_task", "get_task_status"])
        self.assertEqual(opened["identity"], "agent-x")
        bad = self.server.handle({
            "jsonrpc": "2.0", "id": 8, "method": "session/open",
            "params": {"identity": ""},
        })
        self.assertEqual(bad["error"]["code"], -32001)

    def test_write_tools_require_valid_session(self) -> None:
        missing = self.tool("create_task", {"goal": "算数"})
        self.assertTrue(missing["isError"])
        self.assertEqual(self.error_code(missing), "SESSION_INVALID")
        # 只读工具在写桥上同样要求会话（写桥为会话级通道）。
        no_session_read = self.tool("list_tasks")
        self.assertEqual(self.error_code(no_session_read), "SESSION_INVALID")

    def test_expired_session_is_rejected(self) -> None:
        expired = self.sessions.open("agent-2", ttl=-1)
        self.assertTrue(expired.is_expired)
        result = self.tool("get_task_status", {"task_id": "task-1"}, token=expired.token)
        self.assertEqual(self.error_code(result), "SESSION_INVALID")

    def test_create_task_reuses_plane_and_scrubs(self) -> None:
        result = self.tool(
            "create_task", {"goal": "计算 12+34", "mode": "dry_run"}, token=self.token
        )
        self.assertFalse(result["isError"])
        payload = result["structuredContent"]
        self.assertEqual(payload["id"], "task-new")
        self.assertEqual(payload["status"], "queued")
        self.assertIn("note", payload)
        self.assertEqual(self.plane.created[0]["goal"], "计算 12+34")
        dumped = json.dumps(payload)
        self.assertNotIn("sk-should-not-leak", dumped)
        self.assertNotIn("api_key", dumped)

    def test_get_task_status_scrubbed(self) -> None:
        payload = self.tool(
            "get_task_status", {"task_id": "task-1"}, token=self.token
        )["structuredContent"]
        self.assertEqual(payload["id"], "task-1")
        self.assertEqual(payload["pending_approval"]["risk"], "external_side_effect")
        dumped = json.dumps(payload)
        self.assertNotIn("deadbeef", dumped)
        self.assertNotIn("action_hash", dumped)
        self.assertNotIn("sk-secret-must-not-leak", dumped)
        self.assertNotIn("未共享屏幕正文", dumped)
        self.assertNotIn("SECRET_ACTION_BODY", dumped)
        self.assertNotIn("action", payload["steps"][0])

    def test_approval_and_execution_are_scope_violations(self) -> None:
        for name in ("approve", "resolve_approval", "execute", "stop_task",
                     "emergency_stop"):
            result = self.tool(name, {}, token=self.token)
            self.assertTrue(result["isError"], name)
            self.assertEqual(self.error_code(result), "WRITE_SCOPE_VIOLATION", name)
            self.assertIn("控制台", result["content"][0]["text"])

    def test_unknown_tool_and_invalid_arguments(self) -> None:
        unknown = self.tool("nope", {}, token=self.token)
        self.assertEqual(self.error_code(unknown), "UNKNOWN_TOOL")
        missing_goal = self.tool("create_task", {}, token=self.token)
        self.assertEqual(self.error_code(missing_goal), "INVALID_ARGUMENTS")
        bad_mode = self.tool("create_task", {"goal": "g", "mode": "boom"}, token=self.token)
        self.assertEqual(self.error_code(bad_mode), "INVALID_ARGUMENTS")
        missing_id = self.tool("get_task_status", {}, token=self.token)
        self.assertEqual(self.error_code(missing_id), "INVALID_ARGUMENTS")
        not_found = self.tool("get_task_status", {"task_id": "nope"}, token=self.token)
        self.assertEqual(self.error_code(not_found), "TASK_NOT_FOUND")

    def test_read_only_tools_work_with_session(self) -> None:
        payload = self.tool("list_tasks", {}, token=self.token)["structuredContent"]
        self.assertEqual(payload, {"tasks": []})

    def test_disabled_bridge_hides_and_blocks_write_tools(self) -> None:
        disabled = McpWriteBridgeServer(
            ReadOnlyStore(self.db), self.plane, self.sessions, enabled=False
        )
        names = [tool["name"] for tool in call(disabled, "tools/list")["result"]["tools"]]
        self.assertNotIn("create_task", names)
        self.assertNotIn("get_task_status", names)
        result = disabled.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"session": self.token, "name": "create_task",
                       "arguments": {"goal": "g"}},
        })["result"]
        self.assertEqual(self.error_code(result), "WRITE_DISABLED")


if __name__ == "__main__":
    unittest.main()
