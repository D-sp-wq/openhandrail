from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from handrail.domain import Action, AppError, Plan, PlanStep, isoformat
from handrail.drivers.sandbox import SandboxDriver
from handrail.providers import DemoProvider
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from handrail.vault import CredentialVault, CredentialVaultError
from tests.helpers import (
    EmptyPlanProvider,
    GateDemoProvider,
    MaliciousProvider,
    PressKeyProvider,
    approve,
    event_types,
    new_plane,
    wait_for,
    wait_until,
)

SECRET = "sk-runtime-secret-abcdef1234567890"


class FakePersistentVault(CredentialVault):
    persistent = True
    label = "测试系统凭据库"

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.fail_set = False
        self.fail_delete = False

    def get(self, provider_id: str) -> str | None:
        return self.values.get(provider_id)

    def set(self, provider_id: str, secret: str) -> None:
        if self.fail_set:
            raise CredentialVaultError("测试凭据库拒绝写入。")
        self.values[provider_id] = secret

    def delete(self, provider_id: str) -> None:
        if self.fail_delete:
            raise CredentialVaultError("测试凭据库拒绝删除。")
        self.values.pop(provider_id, None)

    def backend_name(self) -> str:
        return "test-persistent"


class SandboxDriverTests(unittest.TestCase):
    def test_driver_refuses_destructive_action_even_if_called_directly(self) -> None:
        driver = SandboxDriver()

        cancel = threading.Event()
        self.assertTrue(driver.execute(Action.from_dict({"type": "open_app", "app": "files"}), cancel).executed)
        result = driver.execute(
            Action.from_dict({"type": "click_element", "element_id": "delete-forever", "label": "永久删除"}),
            cancel,
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.error_code, "DESTRUCTIVE_ACTION_REFUSED")
        self.assertEqual(set(driver.snapshot()["files"]), {"file-1", "file-2"})


class TaskFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plane = new_plane()

    def tearDown(self) -> None:
        self.plane.shutdown()

    def test_calculator_runs_end_to_end_and_is_verified(self) -> None:
        created = self.plane.create_task(goal="用计算器计算 12 × 7", mode="act", provider_id="demo")
        task = wait_for(self.plane, created["id"], {"completed", "failed", "stopped"})
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["verification"], "verified")
        self.assertEqual(len(task["plan"]), 6)
        self.assertTrue(all(step["state"] == "done" for step in task["plan"]))
        self.assertTrue(all(step["verification"] == "verified" for step in task["plan"]))
        self.assertEqual(self.plane.driver.snapshot()["calculator_display"], "84")
        types = event_types(self.plane, task["id"])
        for expected in ("task.created", "task.planning", "observation.captured", "plan.created", "action.started", "action.completed", "task.completed"):
            self.assertIn(expected, types)

    def test_note_draft_is_saved_and_verified(self) -> None:
        created = self.plane.create_task(goal="在便签里写下：确认周四发布并保存草稿", mode="act", provider_id="demo")
        task = wait_for(self.plane, created["id"], {"completed", "failed", "stopped"})
        self.assertEqual(task["status"], "completed", task.get("error_message"))
        self.assertEqual(task["verification"], "verified")
        snap = self.plane.driver.snapshot()
        self.assertEqual(snap["note"]["saved"], "确认周四发布")
        self.assertEqual(snap["note"]["save_count"], 1)

    def test_message_waits_for_bound_approval_then_executes_once(self) -> None:
        created = self.plane.create_task(goal="给团队发送消息：周报已更新，请查收", mode="act", provider_id="demo")
        waiting = wait_for(self.plane, created["id"], {"waiting_approval", "failed"})
        self.assertEqual(waiting["status"], "waiting_approval")
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])
        pending = waiting["pending_approval"]
        self.assertIsNotNone(pending)
        self.assertEqual(pending["step_seq"], 2)
        self.assertEqual(pending["risk"], "external_side_effect")
        self.assertEqual(len(pending["action_hash"]), 64)
        self.assertEqual(waiting["plan"][2]["state"], "waiting_approval")
        with self.assertRaises(AppError) as ctx:
            self.plane.resolve_approval(
                waiting["id"], step_seq=2, action_hash_value="0" * 64, decision="approve_once"
            )
        self.assertEqual(ctx.exception.code, "ACTION_HASH_MISMATCH")
        self.assertEqual(self.plane.get_task(waiting["id"])["status"], "waiting_approval")

        approve(self.plane, waiting, "approve_once")
        done = wait_for(self.plane, waiting["id"], {"completed", "failed"})
        self.assertEqual(done["status"], "completed", done.get("error_message"))
        self.assertEqual(done["verification"], "verified")
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], ["周报已更新，请查收"])
        self.assertEqual(done["plan"][2]["state"], "done")
        self.assertTrue(done["plan"][2]["approval"]["consumed"])
        self.assertEqual(done["plan"][2]["approval"]["action_hash"], pending["action_hash"])
        with self.assertRaises(AppError) as ctx:
            approve(self.plane, waiting, "approve_once")
        self.assertEqual(ctx.exception.code, "NO_PENDING_APPROVAL")
        types = event_types(self.plane, waiting["id"])
        self.assertIn("approval.required", types)
        self.assertIn("approval.resolved", types)

    def test_approval_cannot_send_a_newer_tasks_draft(self):
        first = self.plane.create_task(goal="给团队发送消息：甲")
        waiting = wait_for(self.plane, first["id"], {"waiting_approval"})
        second = self.plane.create_task(goal="给团队发送消息：乙")
        wait_for(self.plane, second["id"], {"waiting_approval"})
        approve(self.plane, waiting)
        failed = wait_for(self.plane, first["id"], {"failed"})
        self.assertEqual(failed["error_code"], "APPROVAL_CONTEXT_CHANGED")
        self.assertEqual(self.plane.driver.snapshot()["messages"], {"draft": "乙", "outbox": []})

    def test_rejecting_approval_prevents_send_and_fails_task(self) -> None:
        created = self.plane.create_task(goal="给团队发送消息：不应发送", mode="act", provider_id="demo")
        waiting = wait_for(self.plane, created["id"], {"waiting_approval"})
        rejected = approve(self.plane, waiting, "reject")
        self.assertEqual(rejected["status"], "failed")
        self.assertEqual(rejected["error_code"], "APPROVAL_REJECTED")
        self.assertEqual(rejected["pending_approval"], None)
        self.assertEqual(rejected["plan"][2]["state"], "rejected")
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])
        started_steps = [
            event["payload"].get("step_seq")
            for event in self.plane.get_events(waiting["id"])["events"]
            if event["type"] == "action.started"
        ]
        self.assertNotIn(2, started_steps)

    def test_tampering_with_stored_plan_breaks_approval_hash(self) -> None:
        created = self.plane.create_task(goal="给团队发送消息：原消息", mode="act", provider_id="demo")
        waiting = wait_for(self.plane, created["id"], {"waiting_approval"})
        pending = waiting["pending_approval"]
        tampered = self.plane.get_task(waiting["id"])
        tampered["plan"][2]["action"]["text"] = "被偷换的消息"
        tampered["plan"][2]["action"]["label"] = "发送消息"
        self.plane.repo.save_task(tampered)
        with self.assertRaises(AppError) as ctx:
            self.plane.resolve_approval(
                waiting["id"], step_seq=2, action_hash_value=pending["action_hash"], decision="approve_once"
            )
        self.assertEqual(ctx.exception.code, "ACTION_HASH_MISMATCH")
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])

    def test_delete_and_payment_are_hard_blocked_before_any_action(self) -> None:
        for goal in ("永久删除所选文件", "帮我支付账单"):
            with self.subTest(goal=goal):
                created = self.plane.create_task(goal=goal, mode="act", provider_id="demo")
                task = wait_for(self.plane, created["id"], {"failed", "completed"})
                self.assertEqual(task["status"], "failed")
                self.assertEqual(task["error_code"], "POLICY_PROHIBITED")
                self.assertEqual(task["verification"], "unverified")
                self.assertEqual(task["plan"][1]["decision"], "prohibit")
                self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)
                types = event_types(self.plane, created["id"])
                self.assertIn("policy.blocked", types)
                self.assertNotIn("action.started", types)

    def test_dry_run_and_guide_never_touch_state(self) -> None:
        dry = self.plane.create_task(goal="用计算器计算 12 × 7", mode="dry_run", provider_id="demo")
        dry_done = wait_for(self.plane, dry["id"], {"completed", "failed"})
        self.assertEqual(dry_done["status"], "completed")
        self.assertEqual(dry_done["verification"], "dry_run")
        self.assertTrue(all(step["state"] == "planned" for step in dry_done["plan"]))
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)
        self.assertEqual(self.plane.driver.snapshot()["calculator_display"], "0")

        guide = self.plane.create_task(goal="给团队发送消息：仅指导", mode="guide", provider_id="demo")
        guide_done = wait_for(self.plane, guide["id"], {"completed", "failed"})
        self.assertEqual(guide_done["status"], "completed")
        self.assertEqual(guide_done["verification"], "guide_only")
        self.assertTrue(all(step["state"] == "guide" for step in guide_done["plan"]))
        self.assertIsNone(guide_done["pending_approval"])
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])
        self.assertIn("未执行任何桌面动作", guide_done["result_summary"])

        preview = self.plane.create_task(goal="永久删除所选文件", mode="dry_run", provider_id="demo")
        preview_done = wait_for(self.plane, preview["id"], {"completed", "failed"})
        self.assertEqual(preview_done["status"], "completed")
        self.assertEqual(preview_done["verification"], "dry_run")
        self.assertIn("硬性拦截", preview_done["result_summary"])
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)

    def test_stop_wins_over_waiting_approval(self) -> None:
        created = self.plane.create_task(goal="给团队发送消息：绝不发送", mode="act", provider_id="demo")
        waiting = wait_for(self.plane, created["id"], {"waiting_approval"})
        pending = waiting["pending_approval"]
        stopped = self.plane.stop_task(waiting["id"])
        self.assertEqual(stopped["status"], "stopped")
        self.assertIsNone(stopped["pending_approval"])
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])
        with self.assertRaises(AppError) as ctx:
            self.plane.resolve_approval(
                waiting["id"], step_seq=pending["step_seq"], action_hash_value=pending["action_hash"], decision="approve_once"
            )
        self.assertEqual(ctx.exception.code, "NO_PENDING_APPROVAL")
        self.assertEqual(self.plane.stop_task(waiting["id"])["status"], "stopped")
        self.assertIn("task.stopped", event_types(self.plane, waiting["id"]))

    def test_stop_after_approval_before_resumed_worker_runs(self) -> None:
        task_id = self.plane.create_task(goal="给团队发送消息：周报已更新")["id"]
        waiting = wait_for(self.plane, task_id, {"waiting_approval"})
        index = waiting["pending_approval"]["step_seq"]
        # Hold the execution lane so approval commits but the resumed worker cannot dispatch.
        with self.plane._exec_lock:
            approved = approve(self.plane, waiting)
            self.assertEqual(approved["plan"][index]["state"], "approved_once")
            with self.assertRaises(AppError) as ctx:
                approve(self.plane, waiting)
            self.assertEqual(ctx.exception.code, "NO_PENDING_APPROVAL")
            self.plane.stop_task(task_id)
        self._join_workers()
        stopped = self.plane.get_task(task_id)
        self.assertEqual(stopped["status"], "stopped")
        self.assertIsNone(stopped["pending_approval"])
        self.assertIsNone(stopped["plan"][index]["approval"])
        self.assertEqual(stopped["plan"][index]["state"], "pending")
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])
        self.assertEqual(event_types(self.plane, task_id).count("approval.resolved"), 1)

    def _join_workers(self) -> None:
        # A stopped task can still have a driver result in flight. Check its final audit trail.
        with self.plane._lock:
            workers = list(self.plane._threads)
        for worker in workers:
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())

    def test_pause_during_dispatch_then_stop_at_step_boundary(self) -> None:
        dispatched = threading.Event()
        release = threading.Event()
        execute = self.plane.driver.execute

        def hold_result(action, cancel):
            result = execute(action, cancel)
            dispatched.set()
            if not release.wait(5):
                raise AppError("TEST_GATE_TIMEOUT", "driver result was not released")
            return result

        with patch.object(self.plane.driver, "execute", hold_result):
            task_id = self.plane.create_task(goal="用计算器计算 12 × 7")["id"]
            try:
                self.assertTrue(dispatched.wait(5))
                self.plane.pause_task(task_id)
            finally:
                release.set()
            wait_until(lambda: "action.completed" in event_types(self.plane, task_id))
            self.assertEqual(self.plane.get_task(task_id)["status"], "paused")
            self.plane.stop_task(task_id)
            self._join_workers()
        stopped = self.plane.get_task(task_id)
        self.assertEqual(stopped["status"], "stopped")
        self.assertEqual(stopped["current_step"], 1)
        self.assertEqual(stopped["plan"][0]["state"], "done")
        self.assertEqual(event_types(self.plane, task_id).count("action.started"), 1)
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 1)

    def test_stop_interrupts_sandbox_wait_without_starting_next_action(self) -> None:
        entered = threading.Event()
        driver = self.plane.driver
        assert isinstance(driver, SandboxDriver)
        sandbox_wait = driver._wait

        def signal_wait(action, cancel):
            entered.set()
            return sandbox_wait(action, cancel)

        plan = Plan(summary="等待后打开计算器", steps=(
            PlanStep("等待", Action.from_dict({"type": "wait", "amount": 5})),
            PlanStep("打开计算器", Action.from_dict({"type": "open_app", "app": "calculator"})),
        ))
        with patch.object(DemoProvider, "plan", return_value=plan), patch.object(driver, "_wait", signal_wait):
            task_id = self.plane.create_task(goal=plan.summary)["id"]
            self.assertTrue(entered.wait(5))
            self.plane.stop_task(task_id)
            self._join_workers()
        stopped = self.plane.get_task(task_id)
        self.assertEqual(stopped["status"], "stopped")
        self.assertEqual(stopped["plan"][0]["error_code"], "STOPPED")
        self.assertEqual(event_types(self.plane, task_id).count("action.started"), 1)
        self.assertEqual(driver.snapshot()["executed_count"], 0)

    def test_pause_during_planning_blocks_actions_until_resumed(self) -> None:
        provider = GateDemoProvider()
        self.plane._provider_locked = lambda provider_id: provider  # type: ignore[method-assign]
        created = self.plane.create_task(goal="用计算器计算 12 × 7", mode="act", provider_id="demo")
        self.assertTrue(provider.started.wait(2.0))
        paused = self.plane.pause_task(created["id"])
        self.assertEqual(paused["status"], "paused")
        provider.gate.set()
        time.sleep(0.15)
        still = self.plane.get_task(created["id"])
        self.assertEqual(still["status"], "paused")
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)
        self.plane.resume_task(created["id"])
        done = wait_for(self.plane, created["id"], {"completed", "failed"})
        self.assertEqual(done["status"], "completed", done.get("error_message"))
        self.assertEqual(self.plane.driver.snapshot()["calculator_display"], "84")
        types = event_types(self.plane, created["id"])
        self.assertIn("task.paused", types)
        self.assertIn("task.resumed", types)

    def test_stop_during_provider_call_prevents_every_action(self) -> None:
        provider = GateDemoProvider()
        self.plane._provider_locked = lambda provider_id: provider  # type: ignore[method-assign]
        created = self.plane.create_task(goal="用计算器计算 12 × 7", mode="act", provider_id="demo")
        self.assertTrue(provider.started.wait(2.0))
        stopped = self.plane.stop_task(created["id"])
        self.assertEqual(stopped["status"], "stopped")
        provider.gate.set()
        time.sleep(0.2)
        final = self.plane.get_task(created["id"])
        self.assertEqual(final["status"], "stopped")
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)
        self.assertNotIn("action.started", event_types(self.plane, created["id"]))

    def test_approval_expiry_fails_safely(self) -> None:
        plane = new_plane(approval_ttl_seconds=0.08)
        try:
            created = plane.create_task(goal="给团队发送消息：过期不发送", mode="act", provider_id="demo")
            waiting = wait_for(plane, created["id"], {"waiting_approval"})
            pending = waiting["pending_approval"]
            time.sleep(0.12)
            expired = plane.get_task(waiting["id"])
            self.assertEqual(expired["status"], "failed")
            self.assertEqual(expired["error_code"], "APPROVAL_EXPIRED")
            self.assertIsNone(expired["pending_approval"])
            self.assertEqual(plane.driver.snapshot()["messages"]["outbox"], [])
            with self.assertRaises(AppError) as ctx:
                plane.resolve_approval(
                    waiting["id"], step_seq=pending["step_seq"], action_hash_value=pending["action_hash"], decision="approve_once"
                )
            self.assertEqual(ctx.exception.code, "NO_PENDING_APPROVAL")
        finally:
            plane.shutdown()

    def test_expected_version_conflicts_are_rejected(self) -> None:
        created = self.plane.create_task(goal="给团队发送消息：版本检查", mode="act", provider_id="demo")
        waiting = wait_for(self.plane, created["id"], {"waiting_approval"})
        pending = waiting["pending_approval"]
        with self.assertRaises(AppError) as ctx:
            self.plane.stop_task(waiting["id"], expected_version=waiting["version"] - 1)
        self.assertEqual(ctx.exception.code, "TASK_VERSION_CONFLICT")
        self.assertEqual(self.plane.get_task(waiting["id"])["status"], "waiting_approval")
        with self.assertRaises(AppError) as ctx:
            self.plane.resolve_approval(
                waiting["id"],
                step_seq=pending["step_seq"],
                action_hash_value=pending["action_hash"],
                decision="approve_once",
                expected_version=waiting["version"] - 1,
            )
        self.assertEqual(ctx.exception.code, "TASK_VERSION_CONFLICT")
        self.assertEqual(self.plane.get_task(waiting["id"])["status"], "waiting_approval")

    def test_malicious_model_output_is_hard_blocked(self) -> None:
        self.plane._provider_locked = lambda provider_id: MaliciousProvider()  # type: ignore[method-assign]
        created = self.plane.create_task(goal="整理一下文件", mode="act", provider_id="demo")
        task = wait_for(self.plane, created["id"], {"failed", "completed"})
        self.assertEqual(task["status"], "failed")
        self.assertEqual(task["error_code"], "POLICY_PROHIBITED")
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)
        self.assertNotIn("action.started", event_types(self.plane, created["id"]))

    def test_unverified_action_is_not_reported_as_success(self) -> None:
        self.plane._provider_locked = lambda provider_id: PressKeyProvider()  # type: ignore[method-assign]
        created = self.plane.create_task(goal="按一下回车", mode="act", provider_id="demo")
        task = wait_for(self.plane, created["id"], {"failed", "completed"})
        self.assertEqual(task["status"], "failed")
        self.assertEqual(task["error_code"], "STEP_VERIFICATION_FAILED")
        self.assertEqual(task["verification"], "unverified")
        self.assertEqual(task["plan"][0]["verification"], "unverified")

    def test_empty_plan_does_not_claim_success(self) -> None:
        self.plane._provider_locked = lambda provider_id: EmptyPlanProvider()  # type: ignore[method-assign]
        act = self.plane.create_task(goal="做不到的事", mode="act", provider_id="demo")
        failed = wait_for(self.plane, act["id"], {"failed", "completed"})
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error_code"], "NO_ACTIONABLE_PLAN")
        dry = self.plane.create_task(goal="做不到的事", mode="dry_run", provider_id="demo")
        preview = wait_for(self.plane, dry["id"], {"failed", "completed"})
        self.assertEqual(preview["status"], "completed")
        self.assertEqual(preview["verification"], "dry_run")
        self.assertEqual(preview["total_steps"], 0)

    def test_clear_history_refuses_active_tasks(self) -> None:
        created = self.plane.create_task(goal="给团队发送消息：历史清理", mode="act", provider_id="demo")
        waiting = wait_for(self.plane, created["id"], {"waiting_approval"})
        with self.assertRaises(AppError) as ctx:
            self.plane.clear_history()
        self.assertEqual(ctx.exception.code, "ACTIVE_TASKS_EXIST")
        self.plane.stop_task(waiting["id"])
        result = self.plane.clear_history()
        self.assertEqual(result["cleared"], 1)
        self.assertEqual(self.plane.list_tasks(), [])


class ProviderConfigurationTests(unittest.TestCase):
    def test_remember_key_persists_across_restart_and_clear_deletes_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "openhandrail.db"
            vault = FakePersistentVault()
            repo = Repository(db_path)
            plane = ControlPlane(repo, vault=vault)
            try:
                public = plane.configure_provider(
                    "openai",
                    model="gpt-test",
                    base_url="https://api.openai.com/v1",
                    api_key=SECRET,
                    remember_key=True,
                )
                self.assertTrue(public["config"]["has_api_key"])
                self.assertEqual(public["config"]["key_source"], "keyring")
                self.assertEqual(vault.values, {"openai": SECRET})
                self.assertNotIn(SECRET, json.dumps(public, ensure_ascii=False))
                self.assertNotIn('"api_key"', json.dumps(public, ensure_ascii=False))
                info = plane.system_info()["credential_vault"]
                self.assertTrue(info["persistent_keyring_enabled"])
                self.assertTrue(info["remember_key_supported"])
                self.assertEqual(info["backend"], "test-persistent")
                self.assertEqual(info["label"], "测试系统凭据库")
                self.assertNotIn(SECRET, json.dumps(info, ensure_ascii=False))
            finally:
                plane.shutdown()
                repo.close()

            raw_files = b"".join(path.read_bytes() for path in Path(tmp).glob("openhandrail.db*"))
            self.assertNotIn(SECRET.encode("utf-8"), raw_files)
            self.assertNotIn(SECRET.encode("utf-16-le"), raw_files)
            self.assertIn(b"gpt-test", raw_files)

            repo = Repository(db_path)
            plane = ControlPlane(repo, vault=vault)
            try:
                restored = next(p for p in plane.list_providers() if p["id"] == "openai")
                self.assertEqual(restored["config"]["model"], "gpt-test")
                self.assertEqual(restored["config"]["base_url"], "https://api.openai.com/v1")
                self.assertTrue(restored["config"]["has_api_key"])
                self.assertTrue(restored["config"]["configured"])
                self.assertEqual(restored["config"]["key_source"], "keyring")
                self.assertNotIn(SECRET, json.dumps(restored, ensure_ascii=False))

                cleared = plane.configure_provider("openai", clear_api_key=True)
                self.assertFalse(cleared["config"]["has_api_key"])
                self.assertFalse(cleared["config"]["configured"])
                self.assertEqual(cleared["config"]["key_source"], "none")
                self.assertEqual(vault.values, {})
            finally:
                plane.shutdown()
                repo.close()

            repo = Repository(db_path)
            plane = ControlPlane(repo, vault=vault)
            try:
                after_restart = next(p for p in plane.list_providers() if p["id"] == "openai")
                self.assertFalse(after_restart["config"]["has_api_key"])
                self.assertFalse(after_restart["config"]["configured"])
                self.assertEqual(after_restart["config"]["key_source"], "none")
            finally:
                plane.shutdown()
                repo.close()

    def test_remember_key_can_promote_session_key_and_replacing_it_removes_persisted_copy(self) -> None:
        vault = FakePersistentVault()
        plane = ControlPlane(Repository(":memory:"), vault=vault)
        try:
            initial = plane.configure_provider("openai", model="gpt-test", api_key=SECRET)
            self.assertEqual(initial["config"]["key_source"], "session")
            self.assertEqual(vault.values, {})

            promoted = plane.configure_provider("openai", remember_key=True)
            self.assertEqual(promoted["config"]["key_source"], "keyring")
            self.assertEqual(vault.values, {"openai": SECRET})

            kept = plane.configure_provider("openai", model="gpt-next")
            self.assertEqual(kept["config"]["key_source"], "keyring")
            self.assertEqual(kept["config"]["model"], "gpt-next")
            self.assertEqual(vault.values, {"openai": SECRET})

            new_session_secret = "sk-new-session-secret-999999"
            replaced = plane.configure_provider("openai", api_key=new_session_secret)
            self.assertEqual(replaced["config"]["key_source"], "session")
            self.assertEqual(vault.values, {})
            self.assertEqual(plane._provider_state["openai"]["api_key"], new_session_secret)

            promoted_again = plane.configure_provider("openai", remember_key=True)
            self.assertEqual(promoted_again["config"]["key_source"], "keyring")
            self.assertEqual(vault.values, {"openai": new_session_secret})

            with self.assertRaises(AppError) as ctx:
                plane.configure_provider(
                    "openai", remember_key=True, clear_api_key=True
                )
            self.assertEqual(ctx.exception.code, "INVALID_REQUEST")
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(plane._provider_state["openai"]["api_key"], new_session_secret)
            self.assertEqual(vault.values, {"openai": new_session_secret})
        finally:
            plane.shutdown()

    def test_remember_key_requires_key_and_vault_write_failure_does_not_mutate_state(self) -> None:
        no_key_plane = new_plane()
        try:
            with self.assertRaises(AppError) as ctx:
                no_key_plane.configure_provider("openai", model="gpt-test", remember_key=True)
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")
            self.assertEqual(ctx.exception.status, 503)
        finally:
            no_key_plane.shutdown()

        vault = FakePersistentVault()
        plane = ControlPlane(Repository(":memory:"), vault=vault)
        try:
            with self.assertRaises(AppError) as ctx:
                plane.configure_provider("openai", model="gpt-test", remember_key=True)
            self.assertEqual(ctx.exception.code, "NO_API_KEY_TO_REMEMBER")
            self.assertEqual(ctx.exception.status, 422)

            plane.configure_provider("openai", model="gpt-test", api_key="sk-first-session-secret")
            vault.fail_set = True
            with self.assertRaises(CredentialVaultError) as ctx:
                plane.configure_provider(
                    "openai",
                    model="gpt-other",
                    api_key="sk-second-session-secret",
                    remember_key=True,
                )
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")
            self.assertEqual(plane._provider_state["openai"]["api_key"], "sk-first-session-secret")
            self.assertEqual(plane._provider_state["openai"]["model"], "gpt-test")
            self.assertEqual(plane._provider_state["openai"]["key_source"], "session")
            self.assertEqual(vault.values, {})

            vault.fail_set = False
            vault.fail_delete = True
            with self.assertRaises(CredentialVaultError):
                plane.configure_provider("openai", clear_api_key=True)
            self.assertEqual(plane._provider_state["openai"]["api_key"], "sk-first-session-secret")
            self.assertEqual(plane._provider_state["openai"]["key_source"], "session")
        finally:
            plane.shutdown()

    def test_invalid_persisted_secret_is_ignored_without_crashing_startup(self) -> None:
        vault = FakePersistentVault()
        repo = Repository(":memory:")
        repo.save_provider_settings(
            {"openai": {"model": "gpt-test", "base_url": "https://api.openai.com/v1"}}
        )
        vault.values["openai"] = "invalid secret with spaces"
        with self.assertLogs("handrail.runtime", level="WARNING") as captured:
            plane = ControlPlane(repo, vault=vault)
        self.assertTrue(any("Ignoring invalid persisted credential" in line for line in captured.output))
        try:
            provider = next(p for p in plane.list_providers() if p["id"] == "openai")
            self.assertEqual(provider["config"]["model"], "gpt-test")
            self.assertFalse(provider["config"]["has_api_key"])
            self.assertFalse(provider["config"]["configured"])
            self.assertEqual(provider["config"]["key_source"], "none")
        finally:
            plane.shutdown()
            repo.close()

    def test_clearing_a_required_key_disables_the_provider_without_stale_credentials(self) -> None:
        plane = new_plane()
        try:
            plane.configure_provider("openai", model="gpt-test", api_key=SECRET)
            cleared = plane.configure_provider("openai", clear_api_key=True)
            self.assertFalse(cleared["config"]["has_api_key"])
            self.assertFalse(cleared["config"]["configured"])
            self.assertEqual(cleared["config"]["key_source"], "none")
            with self.assertRaises(AppError) as ctx:
                plane.create_task(goal="用计算器计算 12 × 7", mode="act", provider_id="openai")
            self.assertEqual(ctx.exception.code, "PROVIDER_NOT_CONFIGURED")
            reconfigured = plane.configure_provider("openai", model="gpt-test", api_key="sk-new-secret-999999")
            self.assertTrue(reconfigured["config"]["configured"])
            self.assertTrue(reconfigured["config"]["has_api_key"])

            plane.configure_provider("openai-compatible", model="llama3.2")
            optional = plane.configure_provider("openai-compatible", clear_api_key=True)
            self.assertTrue(optional["config"]["configured"])
            self.assertEqual(optional["config"]["model"], "llama3.2")
        finally:
            plane.shutdown()

    def test_keys_stay_out_of_api_responses_and_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "openhandrail.db"
            repo = Repository(db_path)
            plane = ControlPlane(repo)
            try:
                public = plane.configure_provider(
                    "openai", model="gpt-test", base_url="https://api.openai.com/v1", api_key=SECRET
                )
                self.assertTrue(public["config"]["has_api_key"])
                self.assertEqual(public["config"]["key_source"], "session")
                serialized = json.dumps(plane.list_providers(), ensure_ascii=False)
                self.assertNotIn(SECRET, serialized)
                self.assertNotIn('"api_key":', serialized)
                local = plane.configure_provider("openai-compatible", model="llama3.2")
                self.assertEqual(local["config"]["model"], "llama3.2")
                self.assertFalse(local["config"]["has_api_key"])
                with self.assertRaises(AppError) as ctx:
                    plane.configure_provider("openai", model="gpt-test", base_url="http://api.openai.com/v1")
                self.assertEqual(ctx.exception.code, "UNSAFE_PROVIDER_URL")
                with self.assertRaises(AppError) as ctx:
                    plane.configure_provider(
                        "anthropic", model="claude-test", api_key=SECRET, remember_key=True
                    )
                self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")
                self.assertEqual(ctx.exception.status, 503)
                demo = plane.test_provider("demo")
                self.assertTrue(demo["ok"])
            finally:
                plane.shutdown()
                repo.close()
            raw_files = b"".join(path.read_bytes() for path in Path(tmp).glob("openhandrail.db*"))
            self.assertNotIn(SECRET.encode("utf-8"), raw_files)

    def test_interrupted_tasks_are_failed_on_restart_without_replay(self) -> None:
        repo = Repository(":memory:")
        now = isoformat()
        stale = {
            "goal": "中断的任务",
            "mode": "act",
            "provider_id": "demo",
            "provider_label": "演示 Provider",
            "provider_model": "scripted-sandbox-v1",
            "driver_id": "sandbox",
            "version": 3,
            "created_at": now,
            "updated_at": now,
            "verification": "unverified",
            "summary": "",
            "plan_summary": "",
            "current_step": 0,
            "total_steps": 0,
            "plan": [],
            "pending_approval": None,
            "error_code": None,
            "error_message": None,
            "result_summary": "",
        }
        tasks = {}
        for number, status in enumerate(("queued", "planning", "running", "waiting_approval", "paused")):
            task_id = f"task_{number:016x}"
            task = dict(stale, id=task_id, status=status)
            if status == "waiting_approval":
                task["pending_approval"] = {"step_seq": 0, "action_hash": "0" * 64}
            repo.save_task(task)
            repo.append_event(task_id, "task.created", {})
            tasks[task_id] = status
        plane = ControlPlane(repo)
        try:
            for task_id, status in tasks.items():
                with self.subTest(status=status):
                    recovered = plane.get_task(task_id)
                    self.assertEqual(recovered["status"], "failed")
                    self.assertEqual(recovered["error_code"], "INTERRUPTED_BY_RESTART")
                    self.assertIsNone(recovered["pending_approval"])
                    self.assertEqual(event_types(plane, task_id), ["task.created", "task.failed"])
            self.assertEqual(plane.driver.snapshot()["executed_count"], 0)
        finally:
            plane.shutdown()


class LegacyRuntimeCompatibilityTests(unittest.TestCase):
    """11.4 兼容性回归：运行时能安全加载旧格式任务/旧审批/旧事件结构。"""

    def test_legacy_task_is_loaded_and_failed_safe_on_restart(self) -> None:
        repo = Repository(":memory:")
        legacy = {
            "id": "task_legacy_00000009",
            "created_at": "2026-12-26T10:00:00.000Z",
            "updated_at": "2026-12-26T10:00:00.000Z",
            "status": "running",
            "goal": "旧任务",
            "mode": "act",
            "driver_id": "sandbox",
            "version": 1,
            "current_step": 0,
            "total_steps": 1,
            # 旧审批结构：缺 nonce / 一次性标记等新字段。
            "pending_approval": {
                "step_seq": 0,
                "action_hash": "a" * 64,
                "expires_at": "2026-12-26T10:02:00.000Z",
            },
            "plan": [
                {"index": 0, "title": "旧步骤",
                 "action": {"type": "open_app", "app": "calculator"}, "state": "pending"},
            ],
        }
        repo.save_task(legacy)
        repo.append_event("task_legacy_00000009", "task.created", {"legacy": True})
        plane = ControlPlane(repo)
        try:
            task = plane.get_task("task_legacy_00000009")
            # 旧结构可读取，且重启后旧审批不复活、任务安全失败。
            self.assertEqual(task["status"], "failed")
            self.assertEqual(task["error_code"], "INTERRUPTED_BY_RESTART")
            self.assertIsNone(task["pending_approval"])
            self.assertEqual(
                event_types(plane, "task_legacy_00000009"), ["task.created", "task.failed"]
            )
            exported = plane.export_task("task_legacy_00000009")
            self.assertEqual(exported["format_version"], 1)
        finally:
            plane.shutdown()
            repo.close()


if __name__ == "__main__":
    unittest.main()
