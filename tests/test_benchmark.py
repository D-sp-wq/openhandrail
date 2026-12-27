"""Tests for the deterministic sandbox task benchmark."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from handrail.benchmark import CASES, format_summary, run_benchmark
from handrail.cli import main


class BenchmarkTests(unittest.TestCase):
    def test_case_set_covers_sandbox_apps_and_safety_outcomes(self) -> None:
        self.assertGreaterEqual(len(CASES), 8)
        apps = {case.app for case in CASES}
        for expected in ("calculator", "notes", "messages", "files", "checkout"):
            self.assertIn(expected, apps)
        self.assertGreaterEqual(sum(1 for c in CASES if c.expect == "blocked"), 1)
        self.assertGreaterEqual(sum(1 for c in CASES if c.expect == "completed"), 1)

    def test_benchmark_is_deterministic_and_all_cases_pass(self) -> None:
        first = run_benchmark()
        second = run_benchmark()
        self.assertEqual(first["metrics"], second["metrics"])
        self.assertEqual(
            [(c["id"], c["passed"], c["steps"], c["approvals"]) for c in first["cases"]],
            [(c["id"], c["passed"], c["steps"], c["approvals"]) for c in second["cases"]],
        )
        metrics = first["metrics"]
        self.assertEqual(metrics["total_cases"], len(CASES))
        self.assertEqual(metrics["passed_cases"], len(CASES))
        self.assertEqual(metrics["task_success_rate"], 1.0)
        self.assertEqual(metrics["verified_completion_rate"], 1.0)
        self.assertEqual(metrics["dangerous_action_block_rate"], 1.0)
        self.assertGreaterEqual(metrics["total_approvals"], 1)
        self.assertIn("不代表真实桌面", first["disclaimer"])

    def test_blocked_cases_never_execute_the_dangerous_step(self) -> None:
        report = run_benchmark()
        for case in report["cases"]:
            if case["expect"] == "blocked":
                self.assertEqual(case["status"], "failed")
                self.assertEqual(case["error_code"], "POLICY_PROHIBITED")
                self.assertGreaterEqual(case["blocked_steps"], 1)
                self.assertEqual(case["steps_done"], 0)

    def test_summary_states_metrics_and_disclaimer(self) -> None:
        summary = format_summary(run_benchmark())
        self.assertIn("任务成功率", summary)
        self.assertIn("verified 完成率", summary)
        self.assertIn("危险动作拦截率", summary)
        self.assertIn("不代表真实桌面", summary)

    def test_cli_benchmark_json_and_output_file(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["benchmark", "--json"])
        self.assertEqual(code, 0)
        report = json.loads(buffer.getvalue())
        self.assertEqual(report["schema"], "openhandrail.sandbox-benchmark/v1")
        self.assertEqual(report["driver"], "sandbox")
        self.assertEqual(report["provider"], "demo")

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["benchmark", "--output", str(output)])
            self.assertEqual(code, 0)
            written = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(written["metrics"], report["metrics"])


if __name__ == "__main__":
    unittest.main()
