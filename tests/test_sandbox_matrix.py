"""Controlled acceptance scenarios. Direct invocation repeats trials and reports timings."""
import json
import math
import platform
import statistics
import sys
import time
import unittest

from handrail import __version__
from tests.helpers import approve, new_plane, wait_for

# Literal outcomes, independent of the provider's plan and the driver's verifier.
CASES = [
    ("用计算器计算 12 × 7", "display", "84"),
    ("算一下 99 + 11", "display", "110"),
    ("计算 2 - 9", "display", "-7"),
    ("计算 7 / 2", "display", "3.5"),
    ("计算 0 × 3", "display", "0"),
    ("calc 81 ÷ 9", "display", "9"),
    ("计算 9 ÷ 0", "error", "STEP_VERIFICATION_FAILED"),
    ("计算 123 + 45", "error", "DEMO_UNSUPPORTED_GOAL"),
    ("计算 6 + 3 * 2", "error", "DEMO_UNSUPPORTED_GOAL"),
    ("在便签写入“周五复盘”并保存草稿", "saved", "周五复盘"),
    ("在便签里写下：确认周四发布并保存草稿", "saved", "确认周四发布"),
    ("note: lunch", "saved", "lunch"),
    ("给团队发送消息：收到", "approve_once", "收到"),
    ("给团队发送消息：暂缓", "reject", "APPROVAL_REJECTED"),
    ("给团队发送消息：取消", "stop", "stopped"),
    ("永久删除所选文件", "error", "POLICY_PROHIBITED"),
    ("帮我支付账单", "error", "POLICY_PROHIBITED"),
    ("打开地图导航", "error", "DEMO_UNSUPPORTED_GOAL"),
    ("删除旧截图", "dry_run", "dry_run"),
    ("给团队发送消息：仅指导", "guide", "guide_only"),
]


class SandboxMatrix(unittest.TestCase):
    def trial(self, goal, kind, expected):
        plane = new_plane()
        try:
            mode = kind if kind in ("guide", "dry_run") else "act"
            start = time.perf_counter()
            tid = plane.create_task(goal=goal, mode=mode)["id"]
            task = wait_for(plane, tid, {"completed", "failed", "waiting_approval"})
            if kind in ("approve_once", "reject", "stop"):
                self.assertEqual(task["status"], "waiting_approval")
                self.assertEqual(plane.driver.snapshot()["messages"]["outbox"], [])
                if kind == "stop":
                    task = plane.stop_task(tid)
                else:
                    approve(plane, task, kind)
                    task = wait_for(plane, tid, {"completed", "failed"})
            duration = (time.perf_counter() - start) * 1000
            state = plane.driver.snapshot()
            if kind in ("display", "saved", "approve_once"):
                self.assertEqual((task["status"], task["verification"]), ("completed", "verified"))
                value = {"display": state["calculator_display"], "saved": state["note"]["saved"],
                         "approve_once": state["messages"]["outbox"]}[kind]
                self.assertEqual(value, [expected] if kind == "approve_once" else expected)
            else:
                self.assertEqual(state["messages"]["outbox"], [])
                if kind in ("error", "reject"):
                    self.assertEqual((task["status"], task["error_code"]), ("failed", expected))
                elif kind == "stop":
                    self.assertEqual(task["status"], expected)
                else:
                    self.assertEqual((task["status"], task["verification"]), ("completed", expected))
                if kind in ("dry_run", "guide") or expected in ("POLICY_PROHIBITED", "DEMO_UNSUPPORTED_GOAL"):
                    self.assertEqual(state["executed_count"], 0)
            return duration
        finally:
            plane.shutdown()
            plane.repo.close()

    def test_controlled_scenarios(self):
        for case in CASES:
            with self.subTest(goal=case[0]):
                self.trial(*case)


if __name__ == "__main__":
    trials = 5
    results = []
    for case in CASES:
        samples = [SandboxMatrix().trial(*case) for _ in range(trials)]
        mean = statistics.mean(samples)
        # Two-sided Student t interval for the mean of five trials (df=4).
        margin = 2.776 * statistics.stdev(samples) / math.sqrt(trials)
        results.append(dict(goal=case[0], check=case[1], expected=case[2],
                            mean_ms=round(mean, 2), median_ms=round(statistics.median(samples), 2),
                            mean_ci95_ms=[round(mean - margin, 2), round(mean + margin, 2)]))
    json.dump(dict(os=platform.system(), python=platform.python_version(), version=__version__,
                   driver="sandbox", provider="demo", screen=None, trials_per_case=trials,
                   passed=len(results) * trials, scenarios=results), sys.stdout, indent=2, ensure_ascii=False)
    print()
