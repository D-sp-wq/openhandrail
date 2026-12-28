"""MCP 本地 IPC 写桥测试：会话管理、零监听端口、命名管道/Unix Socket 端到端。"""

from __future__ import annotations

import inspect
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from handrail.domain import AppError
from handrail import mcp_server
from handrail.mcp_server import (
    DEFAULT_WRITE_SCOPE,
    McpIpcTransport,
    McpSessionManager,
    McpWriteBridgeServer,
    ReadOnlyStore,
    SessionInvalid,
    normalize_ipc_endpoint,
)


class _FakePlane:
    def __init__(self) -> None:
        self.created: list[dict] = []

    def create_task(self, *, goal: str, mode: str = "act", **kwargs):
        task = {
            "id": "task-new", "goal": goal, "mode": mode,
            "provider_id": "demo", "provider_label": "演示", "driver_id": "sandbox",
            "status": "queued", "version": 0, "verification": "unverified",
            "created_at": "2026-12-28T00:00:00Z", "updated_at": "2026-12-28T00:00:00Z",
            "current_step": 0, "total_steps": 0, "error_code": None,
            "result_summary": "", "plan": [], "pending_approval": None,
            "api_key": "sk-ipc-secret",
        }
        self.created.append(task)
        return task

    def get_task(self, task_id: str):
        if task_id != "task-1":
            raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
        return {
            "id": "task-1", "goal": "g", "mode": "dry_run", "provider_id": "demo",
            "status": "queued", "version": 1, "verification": "unverified",
            "created_at": "x", "updated_at": "x", "current_step": 0, "total_steps": 1,
            "error_code": None, "result_summary": None,
            "pending_approval": {"title": "t", "risk": "r", "rule_id": "rid",
                                 "action_hash": "deadbeef", "expires_at": "z"},
            "plan": [{"index": 0, "title": "步骤", "action_summary": "a", "risk": "r",
                      "decision": "approve", "rule_id": "rid", "state": "pending",
                      "verification": "unverified", "result_summary": None,
                      "error_code": None, "action": {"type": "click"}}],
            "api_key": "sk-ipc-secret",
        }


class McpSessionManagerTests(unittest.TestCase):
    def test_open_validate_scope_and_close(self) -> None:
        sessions = McpSessionManager(default_ttl=30.0)
        session = sessions.open("agent-1")
        self.assertFalse(session.is_expired)
        self.assertEqual(session.scope, DEFAULT_WRITE_SCOPE)
        self.assertTrue(session.allows("create_task"))
        self.assertTrue(session.allows("get_task_status"))
        self.assertFalse(session.allows("approve"))
        self.assertIn("expires_at", session.describe())

        validated = sessions.validate(session.token)
        self.assertIs(validated, session)
        sessions.close(session.token)
        with self.assertRaises(SessionInvalid) as ctx:
            sessions.validate(session.token)
        self.assertEqual(ctx.exception.code, "SESSION_INVALID")

    def test_expired_and_invalid_sessions(self) -> None:
        sessions = McpSessionManager()
        expired = sessions.open("agent", ttl=-1)
        self.assertTrue(expired.is_expired)
        with self.assertRaises(SessionInvalid):
            sessions.validate(expired.token)
        # validate 顺带清理；再用一个过期会话验证 sweep 计数。
        expired2 = sessions.open("agent-2", ttl=-1)
        self.assertEqual(sessions.sweep(), 1)
        with self.assertRaises(SessionInvalid):
            sessions.validate("not-a-token")
        with self.assertRaises(SessionInvalid):
            sessions.open("")
        with self.assertRaises(SessionInvalid):
            sessions.open("   ")


class ZeroTcpPortTests(unittest.TestCase):
    def test_implementation_never_binds_tcp(self) -> None:
        source = inspect.getsource(mcp_server)
        self.assertNotIn("AF_INET", source)
        self.assertNotIn("socket.bind", source)
        # 只用命名管道 / AF_UNIX family。
        self.assertIn("AF_PIPE", source)
        self.assertIn("AF_UNIX", source)

    def test_endpoint_normalization_is_local_ipc(self) -> None:
        endpoint = normalize_ipc_endpoint("openhandrail-test-name")
        if os.name == "nt":
            self.assertTrue(endpoint.startswith("\\\\.\\pipe\\"))
        else:
            self.assertTrue(endpoint.endswith(".sock"))
        with self.assertRaises(ValueError):
            normalize_ipc_endpoint("   ")


class McpIpcEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "openhandrail.db"
        self.sessions = McpSessionManager()
        self.plane = _FakePlane()
        self.server = McpWriteBridgeServer(
            ReadOnlyStore(self.db), self.plane, self.sessions
        )
        self.transport = McpIpcTransport(self.server, self.sessions)

    def tearDown(self) -> None:
        self.transport.stop()
        self.tmp.cleanup()

    def _connect(self, endpoint: str, timeout: float = 5.0):
        from multiprocessing.connection import Client
        family = "AF_PIPE" if os.name == "nt" else "AF_UNIX"
        deadline = time.time() + timeout
        last_error: Exception | None = None
        while time.time() < deadline:
            try:
                return Client(endpoint, family=family)
            except (FileNotFoundError, ConnectionError, OSError) as exc:  # pipe 未就绪
                last_error = exc
                time.sleep(0.05)
        raise last_error if last_error else TimeoutError("无法连接 IPC 端点")

    def test_named_pipe_round_trip_and_cleanup(self) -> None:
        endpoint = normalize_ipc_endpoint(
            f"oh-mcp-e2e-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        thread = threading.Thread(
            target=self.transport.serve_once, args=(endpoint,), daemon=True
        )
        thread.start()
        try:
            conn = self._connect(endpoint)
        except OSError as exc:  # 平台不支持时跳过
            self.transport.stop()
            self.skipTest(f"当前平台不支持本地 IPC 端点：{exc}")

        try:
            conn.send({"jsonrpc": "2.0", "id": 1, "method": "session/open",
                       "params": {"identity": "e2e-agent"}})
            opened = conn.recv()
            self.assertIn("token", opened["result"])
            token = opened["result"]["token"]

            conn.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                       "params": {"session": token, "name": "create_task",
                                  "arguments": {"goal": "打开计算器", "mode": "dry_run"}}})
            created = conn.recv()["result"]
            self.assertFalse(created["isError"])
            self.assertEqual(created["structuredContent"]["id"], "task-new")
            self.assertNotIn("api_key", str(created["structuredContent"]))

            conn.send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                       "params": {"session": token, "name": "get_task_status",
                                  "arguments": {"task_id": "task-1"}}})
            status = conn.recv()["result"]
            self.assertEqual(status["structuredContent"]["id"], "task-1")
            self.assertNotIn("deadbeef", str(status["structuredContent"]))

            conn.send({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                       "params": {"session": token, "name": "approve",
                                  "arguments": {}}})
            violated = conn.recv()["result"]
            self.assertEqual(
                violated["structuredContent"]["error"]["code"], "WRITE_SCOPE_VIOLATION"
            )

            conn.send({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                       "params": {"session": token, "name": "create_task",
                                  "arguments": {"goal": "g"}}})
            self.assertFalse(conn.recv()["result"]["isError"])
        finally:
            conn.close()

        thread.join(timeout=3.0)
        self.assertFalse(thread.is_alive())
        deadline = time.time() + 2.0
        while self.sessions.active_count() and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.sessions.active_count(), 0)


if __name__ == "__main__":
    unittest.main()