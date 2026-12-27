"""免 Key 演示测试：全闭环、审批拒绝、硬拦截与 CLI。"""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout

from handrail.cli import main
from handrail.demo import DEMO_GOAL, format_demo, run_demo


class DemoTests(unittest.TestCase):
    def test_demo_completes_full_loop_and_blocks_danger(self) -> None:
        lines: list[str] = []
        report = run_demo(emit=lines.append)
        self.assertTrue(report["passed"])
        self.assertTrue(report["demo"])
        main_scene, blocked = report["scenes"]
        self.assertEqual(main_scene["goal"], DEMO_GOAL)
        self.assertEqual(main_scene["status"], "completed")
        self.assertEqual(main_scene["verification"], "verified")
        self.assertEqual(len(main_scene["approvals"]), 1)
        self.assertEqual(main_scene["approvals"][0]["decision"], "approve_once")
        self.assertTrue(all(step["state"] == "done" for step in main_scene["steps"]))
        self.assertEqual(blocked["status"], "failed")
        self.assertEqual(blocked["error_code"], "POLICY_PROHIBITED")
        self.assertEqual(blocked["approvals"], [])
        text = "\n".join(lines)
        self.assertIn("计划", text)
        self.assertIn("审批", text)
        self.assertIn("不联网", text)

    def test_demo_rejected_approval_does_not_send(self) -> None:
        report = run_demo(approve=lambda pending: False)
        main_scene = report["scenes"][0]
        self.assertEqual(main_scene["approvals"][0]["decision"], "reject")
        self.assertNotEqual(main_scene["status"], "completed")
        self.assertFalse(report["passed"])

    def test_format_demo_mentions_disclaimer_and_next_steps(self) -> None:
        text = format_demo(run_demo())
        self.assertIn("免 Key 演示", text)
        self.assertIn("handrail serve", text)

    def test_cli_demo_yes_and_json(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["demo", "--yes"])
        self.assertEqual(code, 0)
        self.assertIn("演示完成", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["demo", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["provider"], "demo")


if __name__ == "__main__":
    unittest.main()
