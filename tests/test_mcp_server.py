"""MCP 只读服务测试：协议、只读工具、写工具不存在、脱敏与只读打开。"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from handrail.mcp_server import McpReadOnlyServer, ReadOnlyStore, serve_stdio
from handrail.storage import Repository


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

    def test_write_and_unknown_tools_are_rejected(self) -> None:
        for name in ("create_task", "approve", "resolve_approval", "stop_task",
                     "emergency_stop", "execute", "nope"):
            result = tool_call(self.server, name)
            self.assertTrue(result["isError"], name)
            self.assertIn("只读", result["content"][0]["text"])

    def test_unknown_method_and_notification(self) -> None:
        response = call(self.server, "resources/list")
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
        self.assertEqual(payload["metrics"]["total_cases"], 9)
        self.assertEqual(payload["metrics"]["task_success_rate"], 1.0)
        self.assertIn("不代表真实桌面", payload["disclaimer"])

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


if __name__ == "__main__":
    unittest.main()
