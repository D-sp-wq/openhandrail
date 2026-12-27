"""Long-task segments/checkpoints and workflow compile-replay (v7)."""
from __future__ import annotations

import unittest

from handrail.domain import Action, AppError, Plan, PlanStep
from handrail.providers import ProviderError
from handrail.runtime import ControlPlane
from handrail.workflow_templates import compile_template, render_steps
from tests.helpers import approve, event_types, new_plane, wait_for

WORKFLOW = "在便签写入“周五复盘”并保存草稿，然后给团队发送消息：周五复盘"


def segment(*actions, more=False):
    return Plan("段", tuple(PlanStep(a["type"], Action.from_dict(a)) for a in actions), replan=more)


WAIT = {"type": "wait", "amount": 0}
OPEN = {"type": "open_app", "app": "notes"}


class Sequence:
    def __init__(self, *items):
        self.items = list(items)

    def plan(self, goal, observation):
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class LongTaskTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)

    def test_long_task_runs_beyond_eight_steps_in_segments(self):
        provider = Sequence(*[segment(WAIT, more=True) for _ in range(12)],
                            segment(WAIT))
        self.plane._provider_locked = lambda _: provider
        tid = self.plane.create_task(goal="长任务")["id"]
        done = wait_for(self.plane, tid, {"completed"})
        self.assertEqual(done["current_step"], 13)
        self.assertEqual(done["verification"], "verified")
        cp = done["checkpoint"]
        self.assertEqual(cp["completed_steps"], 13)
        self.assertEqual(cp["verified_steps"], 13)
        self.assertEqual(cp["segment_index"], 1)
        self.assertEqual(cp["remaining_step_budget"], 19)
        self.assertEqual(cp["remaining_goal"], "长任务")
        events = event_types(self.plane, tid)
        self.assertEqual(events.count("checkpoint.saved"), 13)
        listed = self.plane.list_checkpoints()
        self.assertEqual(listed[0]["task_id"], tid)
        self.assertTrue(listed[0]["checkpoint"]["verified"])

    def test_restart_recovery_resumes_without_replaying_verified_steps(self):
        provider = Sequence(
            segment(OPEN, more=True),
            ProviderError("PROVIDER_TIMEOUT", "暂时超时"),
        )
        self.plane._provider_locked = lambda _: provider
        tid = self.plane.create_task(goal="测试")["id"]
        failed = wait_for(self.plane, tid, {"failed"})
        self.assertTrue(failed["can_recover"])
        executed_before = self.plane.driver.snapshot()["executed_count"]
        # Simulate restart: new plane, same repository and same driver state.
        restarted = ControlPlane(self.plane.repo, driver=self.plane.driver)
        self.addCleanup(restarted.shutdown)
        latest = restarted.get_task(tid)
        self.assertTrue(latest["can_recover"])
        self.assertIsNone(latest["pending_approval"])
        resume_provider = Sequence(segment(
            {"type": "type_text", "element_id": "note-input", "text": "复盘"},
            {"type": "click_element", "element_id": "save-draft"},
        ))
        restarted._provider_locked = lambda _: resume_provider
        restarted.recover_task(tid, latest["version"])
        done = wait_for(restarted, tid, {"completed"})
        self.assertEqual(done["verification"], "verified")
        self.assertEqual(done["plan"][0]["action"], OPEN)
        # Only the two new steps executed; verified prefix not replayed.
        self.assertEqual(
            restarted.driver.snapshot()["executed_count"], executed_before + 2)
        self.assertEqual(restarted.driver.snapshot()["note"]["saved"], "复盘")


class WorkflowTemplateTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)

    def _completed_workflow_task(self):
        tid = self.plane.create_task(goal=WORKFLOW)["id"]
        waiting = wait_for(self.plane, tid, {"waiting_approval"})
        approve(self.plane, waiting)
        done = wait_for(self.plane, tid, {"completed"})
        self.assertEqual(done["verification"], "verified")
        return done

    def test_compile_parameterizes_text_and_replay_requires_fresh_approval(self):
        done = self._completed_workflow_task()
        template = self.plane.compile_workflow(done["id"], "周五复盘流程")
        self.assertEqual(template["receipt"]["verified_steps"], 6)
        self.assertEqual(set(template["variables"]), {"text_1", "text_2"})
        self.assertIn("不是免审批", template["notice"])
        self.assertEqual([w["id"] for w in self.plane.list_workflows()],
                         [template["id"]])

        replay = self.plane.replay_workflow(
            template["id"], {"text_1": "周六计划", "text_2": "周六计划"})
        waiting = wait_for(self.plane, replay["id"], {"waiting_approval"})
        # External side effect still needs a fresh per-action approval.
        self.assertEqual(waiting["pending_approval"]["step_seq"], 5)
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"],
                         ["周五复盘"])
        approve(self.plane, waiting)
        done2 = wait_for(self.plane, replay["id"], {"completed"})
        self.assertEqual(done2["verification"], "verified")
        self.assertEqual(self.plane.driver.snapshot()["note"]["saved"], "周六计划")
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"],
                         ["周五复盘", "周六计划"])

        self.assertEqual(self.plane.delete_workflow(template["id"]),
                         {"deleted": template["id"]})
        self.assertEqual(self.plane.list_workflows(), [])
        with self.assertRaises(AppError):
            self.plane.replay_workflow(template["id"])

    def test_compile_rejects_unverified_and_render_rejects_unknown_params(self):
        tid = self.plane.create_task(goal="计算 123+456")["id"]
        failed = wait_for(self.plane, tid, {"failed"})
        with self.assertRaises(AppError) as ctx:
            self.plane.compile_workflow(failed["id"], "坏模板")
        self.assertEqual(ctx.exception.code, "WORKFLOW_NOT_VERIFIED")

        done = self._completed_workflow_task()
        template = compile_template(done, "模板")
        with self.assertRaises(AppError):
            render_steps(template, {"nope": "x"})
        with self.assertRaises(AppError):
            render_steps(template, {"text_1": ""})
        rendered = render_steps(template, {"text_2": "新消息"})
        texts = [s["action"].get("text") for s in rendered
                 if s["action"]["type"] == "type_text"]
        self.assertEqual(texts, ["周五复盘", "新消息"])


if __name__ == "__main__":
    unittest.main()
