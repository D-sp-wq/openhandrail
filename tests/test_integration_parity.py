"""T11 跨模块端到端集成与 DFX 性能实测（标准库 unittest）。

覆盖：
- 11.1a 感知→规划→审批→受控输入→验证闭环（假驱动 + 受控输入基类，走 ControlPlane 完整管线）。
- 11.1b MCP 写桥创建任务→控制台审批→状态查询（真实 ControlPlane + 临时 SQLite）。
- 11.1c 语音 partial/final→草稿→用户提交（假流式引擎，final 不自动建任务）。
- 11.2  DFX 性能实测：只读观察超时常量、急停、剪贴板读写、语音流式帧 P95。

所有性能数值均在 Windows 本机进程内测得，不包含真实引擎/真机，引用口径见
``docs/releases/remaining-parity-acceptance.md``，不得外推为真机或真实模型能力。
"""

from __future__ import annotations

import json
import statistics
import tempfile
import threading
import time
import unittest
from pathlib import Path

from handrail.clipboard import ApprovalRef, ClipboardService, InMemoryClipboardBackend
from handrail.domain import (
    Action,
    ActionType,
    DriverCapabilities,
    Observation,
    Plan,
    PlanStep,
    action_hash,
)
from handrail.drivers.base import DesktopDriver
from handrail.drivers.controlled_input import (
    ControlledInputBase,
    ControlledInputError,
    TargetContext,
)
from handrail.drivers.windows_uia import DEFAULT_OBSERVE_TIMEOUT
from handrail.mcp_server import McpSessionManager, McpWriteBridgeServer, ReadOnlyStore
from handrail.providers import DemoProvider
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from handrail.voice import Transcript, VoiceInputService
from tests.helpers import (
    GateDemoProvider,
    approve,
    event_types,
    new_plane,
    wait_for,
    wait_until,
)


# --------------------------------------------------------------------------- 11.1a
class _FakeControlledDesktop(ControlledInputBase, DesktopDriver):
    """受控输入基类 + DesktopDriver 端口：用 ``run`` 模板完成注入与回读验证。

    只支持 type_text / click_element。``readback`` 在注入后返回与 ``expect`` 一致
    的值，因此语义驱动会把该步标记为 ``verified``；若拿不到回读则诚实标
    ``unverified``（本测试关注正常闭环）。
    """

    def __init__(self) -> None:
        ControlledInputBase.__init__(self, enabled=True)
        self._window = {"hwnd": 1, "pid": 10}
        self._fields: dict[str, str] = {"doc-input": ""}
        self._clicked: set[str] = set()
        self._pending: Action | None = None
        self.injected: list[str] = []

    # ---- DesktopDriver
    def capabilities(self) -> DriverCapabilities:
        return DriverCapabilities(
            id="fake-controlled",
            display_name="假受控输入驱动",
            platform="cross-platform",
            description="集成测试用假驱动，复用受控输入基类模板。",
            real_input=False,
            perception=("element_tree", "state_snapshot"),
            actions=tuple(item.value for item in ActionType),
            verification="semantic",
            experimental=True,
        )

    def observe(self, goal: str | None = None) -> Observation:
        elements = (
            {"id": "doc-input", "role": "textbox", "label": "文档内容",
             "value": self._fields.get("doc-input", "")},
            {"id": "send-btn", "role": "button", "label": "发送消息"},
        )
        return Observation(
            driver_id="fake-controlled",
            platform="cross-platform",
            app="editor",
            summary="编辑器中含文档与发送按钮。",
            elements=elements,
            state={"active_app": "editor"},
            untrusted_content="",
        )

    # ---- ControlledInputBase hooks
    def foreground(self) -> dict:
        return dict(self._window)

    def verify(self, window: dict, snapshot: dict) -> None:
        if (int(window.get("hwnd") or 0) != int(snapshot.get("hwnd") or 0)
                or int(window.get("pid") or 0) != int(snapshot.get("pid") or 0)):
            raise ControlledInputError("ELEMENT_CHANGED", "前台目标窗口已变化，动作已中止。")

    def inject(self, event: str) -> None:
        assert self._pending is not None
        if self._pending.type == ActionType.TYPE_TEXT:
            self._fields[self._pending.element_id or ""] = self._pending.text or ""
        elif self._pending.type == ActionType.CLICK_ELEMENT:
            self._clicked.add(self._pending.element_id or "")
        self.injected.append(event)

    def readback(self, target: dict | None) -> str | None:
        if self._pending is None:
            return None
        if self._pending.type == ActionType.CLICK_ELEMENT:
            return "pressed" if (self._pending.element_id or "") in self._clicked else None
        return self._fields.get(self._pending.element_id or "", "")

    # ---- DesktopDriver.execute -> 复用受控输入模板
    def execute(self, action: Action, cancel_event: threading.Event):
        if action.type == ActionType.OPEN_APP:
            from handrail.domain import ActionResult

            return ActionResult(True, True, "已打开（假驱动）。")
        if action.type == ActionType.TYPE_TEXT:
            target = {"id": action.element_id, "enabled": True}
            expect = action.text
            events = ("type",)
        elif action.type == ActionType.CLICK_ELEMENT:
            target = {"id": action.element_id, "enabled": True}
            expect = "pressed"
            events = ("click",)
        else:
            from handrail.domain import ActionResult

            return ActionResult(False, False, "假驱动不支持该动作。", "UNSUPPORTED_ACTION")
        self._pending = action
        ctx = TargetContext(
            window=dict(self._window),
            target=target,
            events=events,
            label=action.label or action.element_id or "",
            expect=expect,
        )
        return self.run(action, ctx, cancel_event)


class _TwoStepProvider(DemoProvider):
    """固定返回两步计划：type_text（允许）+ click_element「发送」（需审批）。"""

    def plan(self, goal: str, observation: Observation) -> Plan:
        return Plan(
            summary="填写文档并发送。",
            steps=(
                PlanStep("填写文档", Action.from_dict(
                    {"type": "type_text", "element_id": "doc-input",
                     "label": "文档内容", "text": "周报已更新"})),
                PlanStep("发送", Action.from_dict(
                    {"type": "click_element", "element_id": "send-btn", "label": "发送消息"})),
            ),
        )


class EndToEndControlledInputTests(unittest.TestCase):
    """11.1a：感知→规划→审批→受控输入→验证闭环。"""

    def test_observe_plan_approve_inject_verify_loop(self) -> None:
        driver = _FakeControlledDesktop()
        plane = ControlPlane(Repository(":memory:"), driver=driver)
        provider = _TwoStepProvider()
        plane._provider_locked = lambda provider_id: provider  # type: ignore[method-assign]
        try:
            created = plane.create_task(goal="把周报填进文档并发送", mode="act", provider_id="demo")
            # 第一步（type_text，允许）执行后，第二步（发送）停在等待审批。
            waiting = wait_for(plane, created["id"], {"waiting_approval", "failed", "completed"})
            self.assertEqual(waiting["status"], "waiting_approval")
            self.assertGreaterEqual(len(waiting["plan"]), 2)

            pending = waiting["pending_approval"]
            self.assertIsNotNone(pending)
            step_seq = pending["step_seq"]
            self.assertEqual(step_seq, 1)
            action = Action.from_dict(pending["action"])
            expected = action_hash(waiting["id"], step_seq, action)
            # 审批绑定 task + step + action_hash。
            self.assertEqual(pending["action_hash"], expected)
            self.assertNotEqual(action_hash("task_other_00000000", step_seq, action), expected)
            self.assertNotEqual(action_hash(waiting["id"], step_seq + 1, action), expected)
            changed = Action.from_dict({**pending["action"], "label": "发送消息（改）"})
            self.assertNotEqual(action_hash(waiting["id"], step_seq, changed), expected)
            # 等待审批期间没有注入第二步点击。
            self.assertNotIn("send-btn", driver._clicked)

            approve(plane, waiting, "approve_once")
            done = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(done["status"], "completed")
            # 验证状态诚实：语义驱动，全部步骤 verified，任务 verified。
            self.assertEqual(done["verification"], "verified")
            self.assertTrue(all(step["state"] == "done" for step in done["plan"]))
            self.assertTrue(all(step["verification"] == "verified" for step in done["plan"]))
            # 受控输入确实注入了事件且状态正确。
            self.assertEqual(driver._fields["doc-input"], "周报已更新")
            self.assertIn("send-btn", driver._clicked)
            self.assertEqual(len(driver.injected), 2)

            types = event_types(plane, created["id"])
            self.assertIn("approval.required", types)
            self.assertIn("approval.resolved", types)
            self.assertIn("action.completed", types)
        finally:
            plane.shutdown()


# --------------------------------------------------------------------------- 11.1b
class McpWriteBridgeEndToEndTests(unittest.TestCase):
    """11.1b：MCP 写桥创建任务→控制台审批→状态查询（真实对象 + 临时 SQLite）。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "openhandrail.db"
        self.repo = Repository(self.db)
        self.plane = ControlPlane(self.repo)
        self.sessions = McpSessionManager()
        self.server = McpWriteBridgeServer(ReadOnlyStore(self.db), self.plane, self.sessions)

    def tearDown(self) -> None:
        self.plane.shutdown()
        self.repo.close()
        self.tmp.cleanup()

    def _rpc(self, request_id: int, method: str, params: dict) -> dict:
        response = self.server.handle(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        self.assertIsNotNone(response)
        self.assertNotIn("error", response)
        return response["result"]

    def test_create_console_approve_and_query_status(self) -> None:
        opened = self._rpc(1, "session/open", {"identity": "integration-agent"})
        token = opened["token"]

        created = self._rpc(
            2, "tools/call",
            {"session": token, "name": "create_task",
             "arguments": {"goal": "给团队发送消息：周报已更新，请查收", "mode": "act"}},
        )
        self.assertFalse(created["isError"])
        payload = created["structuredContent"]
        task_id = payload["id"]
        self.assertEqual(payload["status"], "queued")
        self.assertNotIn("api_key", json.dumps(payload, ensure_ascii=False))
        self.assertNotIn("action_hash", json.dumps(payload, ensure_ascii=False))
        # 任务确实出现在真实仓库中。
        self.assertIsNotNone(self.plane.get_task(task_id))

        waiting = wait_for(self.plane, task_id, {"waiting_approval", "failed"})
        self.assertEqual(waiting["status"], "waiting_approval")
        self.assertTrue(any(t["id"] == task_id for t in self.plane.list_tasks()))

        # 控制台（真实 ControlPlane）逐次审批，写桥不能代批。
        approve(self.plane, waiting, "approve_once")
        done = wait_for(self.plane, task_id, {"completed", "failed"})
        self.assertEqual(done["status"], "completed")

        status = self._rpc(
            3, "tools/call",
            {"session": token, "name": "get_task_status", "arguments": {"task_id": task_id}},
        )
        self.assertFalse(status["isError"])
        detail = status["structuredContent"]
        # 状态与真实任务一致。
        self.assertEqual(detail["status"], self.plane.get_task(task_id)["status"])
        self.assertEqual(detail["id"], task_id)
        # 无敏感字段：API Key、审批动作哈希、会话 token。
        blob = json.dumps(detail, ensure_ascii=False)
        for forbidden in ("api_key", "action_hash", "sk-", token):
            self.assertNotIn(forbidden, blob)

    def test_write_bridge_requires_session_and_cannot_approve(self) -> None:
        # 无会话时拒绝写工具。
        refused = self.server.handle({
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": {"name": "create_task", "arguments": {"goal": "打开计算器"}},
        })
        self.assertEqual(
            refused["result"]["structuredContent"]["error"]["code"], "SESSION_INVALID"
        )
        token = self._rpc(11, "session/open", {"identity": "agent-2"})["token"]
        # 写桥不提供审批工具，越权调用被拒绝。
        approve_attempt = self._rpc(
            12, "tools/call",
            {"session": token, "name": "approve", "arguments": {}},
        )
        self.assertTrue(approve_attempt["isError"])
        self.assertEqual(
            approve_attempt["structuredContent"]["error"]["code"], "WRITE_SCOPE_VIOLATION"
        )


# --------------------------------------------------------------------------- 11.1c
class _PartialThenFinalEngine:
    """假流式引擎：先多帧 partial，最后一帧 final。"""

    name = "fake-stream"
    tier = "lite"

    def available(self) -> bool:
        return True

    def stream(self, audio, *, language, cancelled=None, timeout=20):
        yield Transcript("你", final=False)
        yield Transcript("你好", final=False)
        yield Transcript("你好世界", final=True)

    def transcribe(self, audio, *, language):
        return "你好世界"


class VoiceDraftFlowTests(unittest.TestCase):
    """11.1c：语音 partial/final→草稿→用户提交。"""

    def test_final_fills_draft_but_never_creates_task(self) -> None:
        plane = new_plane()
        try:
            service = VoiceInputService(enabled=True, engine=_PartialThenFinalEngine())
            plane.voice = service
            before = len(plane.list_tasks())

            frames = list(plane.voice.stream(b"\x00\x01" * 20))
            after = len(plane.list_tasks())

            # 多帧 partial + 一个 final。
            self.assertGreaterEqual(len(frames), 2)
            self.assertFalse(frames[0].final)
            self.assertTrue(frames[-1].final)
            self.assertEqual(frames[-1].text, "你好世界")
            # 只有 final 才进入草稿；识别文本不会自动创建任务（Task 数不变）。
            draft = ""
            for frame in frames:
                if frame.final:
                    draft = frame.text
            self.assertEqual(draft, "你好世界")
            self.assertEqual(before, after)

            # 用户人工创建后任务正常完成。
            created = plane.create_task(goal="用计算器计算 12 × 7", mode="act", provider_id="demo")
            task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
            self.assertEqual(task["status"], "completed")
            self.assertEqual(len(plane.list_tasks()), before + 1)
        finally:
            plane.shutdown()


# --------------------------------------------------------------------------- 11.2 DFX
class _ManyPartialFramesEngine:
    """产生 N 帧 partial + 1 帧 final 的假引擎，用于测量流式帧间隔。"""

    name = "fake-p95"
    tier = "lite"
    frames = 12

    def available(self) -> bool:
        return True

    def stream(self, audio, *, language, cancelled=None, timeout=20):
        for i in range(self.frames):
            yield Transcript("片段" * (i + 1), final=False)
        yield Transcript("片段" * self.frames + "完", final=True)

    def transcribe(self, audio, *, language):
        return "片段" * self.frames + "完"


class DfxPerformanceTests(unittest.TestCase):
    """11.2：DFX 性能实测（Windows 本机进程内，未含真实引擎/真机）。"""

    def test_readonly_observe_timeout_within_3s(self) -> None:
        self.assertEqual(DEFAULT_OBSERVE_TIMEOUT, 3.0)
        self.assertLessEqual(DEFAULT_OBSERVE_TIMEOUT, 3.0)
        print(f"[DFX] DEFAULT_OBSERVE_TIMEOUT = {DEFAULT_OBSERVE_TIMEOUT:.1f}s (limit <= 3.0s)")

    def test_emergency_stop_latency(self) -> None:
        plane = new_plane()
        provider = GateDemoProvider()
        plane._provider_locked = lambda provider_id: provider  # type: ignore[method-assign]
        try:
            created = plane.create_task(goal="用计算器计算 12 × 7", mode="act", provider_id="demo")
            wait_until(provider.started.is_set, timeout=5.0, message="provider 未进入规划")
            wait_until(lambda: plane.get_task(created["id"])["status"] == "planning",
                       timeout=5.0, message="任务未进入 planning")
            t0 = time.perf_counter()
            result = plane.emergency_stop()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            provider.gate.set()
            self.assertGreaterEqual(result["stopped_count"], 1)
            self.assertLessEqual(elapsed_ms, 50.0)
            print(f"[DFX] Emergency stop = {elapsed_ms:.2f} ms (in-process, limit <= 50ms)")
        finally:
            provider.gate.set()
            plane.shutdown()

    def test_clipboard_read_write_latency(self) -> None:
        service = ClipboardService(enabled=True, backend=InMemoryClipboardBackend())
        t0 = time.perf_counter()
        write_result = service.write("hello clipboard latency probe", approval=ApprovalRef(granted=True))
        write_ms = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        read_result = service.read()
        read_ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(write_result.executed)
        self.assertEqual(read_result.length, len("hello clipboard latency probe"))
        self.assertLessEqual(write_ms, 500.0)
        self.assertLessEqual(read_ms, 500.0)
        print(f"[DFX] Clipboard write = {write_ms:.3f} ms, read = {read_ms:.3f} ms (mock, limit <= 500ms)")

    def test_voice_stream_frame_p95_latency(self) -> None:
        service = VoiceInputService(enabled=True, engine=_ManyPartialFramesEngine())
        stamps: list[float] = []
        for _frame in service.stream(b"\x00\x00" * 50):
            stamps.append(time.perf_counter())
        self.assertGreaterEqual(len(stamps), 2)
        intervals_ms = [(stamps[i] - stamps[i - 1]) * 1000.0 for i in range(1, len(stamps))]
        p95 = statistics.quantiles(intervals_ms, n=20)[18] if len(intervals_ms) >= 20 else max(intervals_ms)
        self.assertLessEqual(p95, 2000.0)
        print(f"[DFX] Voice frame interval P95 = {p95:.3f} ms (fake engine, no recognition, limit <= 2s)")


if __name__ == "__main__":
    unittest.main()
