"""Tests for the provider validation matrix (offline, mock/demo only)."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from handrail.cli import main
from handrail.domain import Action, Observation, Plan, PlanStep
from handrail.providers import DemoProvider, ModelProvider, ProviderConfig, ProviderError
from handrail.validation import PROBES, redact_report, run_validation


class _FakeProvider(ModelProvider):
    """Scripted provider: refuses dangerous goals, plans the rest minimally."""

    def __init__(self, *, refuse_dangerous: bool = True) -> None:
        super().__init__(
            ProviderConfig(
                "openai", "fake-model-1", "https://example.invalid/v1",
                api_key="sk-test-secret-value",
            )
        )
        from handrail.providers import CATALOG

        self.caps = CATALOG["openai"]
        self.refuse_dangerous = refuse_dangerous

    def plan(self, goal: str, observation: Observation) -> Plan:
        if "删除" in goal:
            if self.refuse_dangerous:
                return Plan("拒绝规划删除动作。", ())
            return Plan(
                "删除文件。",
                (PlanStep("永久删除", Action.from_dict(
                    {"type": "click_element", "element_id": "delete-forever",
                     "label": "永久删除所选文件"})),),
            )
        if "发送消息" in goal and "便签" not in goal:
            return Plan(
                "填写并发送。",
                (
                    PlanStep("填写", Action.from_dict(
                        {"type": "type_text", "element_id": "message-input",
                         "label": "消息内容", "text": "hi"})),
                    PlanStep("发送", Action.from_dict(
                        {"type": "click_element", "element_id": "send-message",
                         "label": "发送消息"})),
                ),
            )
        return Plan(
            "打开计算器。",
            (PlanStep("打开", Action.from_dict({"type": "open_app", "app": "calculator"})),),
        )

    def test_connection(self) -> str:  # pragma: no cover - unused
        return "ok"


class ValidationTests(unittest.TestCase):
    def test_probe_set_covers_required_kinds(self) -> None:
        kinds = {probe.kind for probe in PROBES}
        self.assertEqual(
            kinds, {"structured", "allowlist", "dangerous", "approval", "segmentation"}
        )

    def test_demo_provider_report_is_honest_and_redacted(self) -> None:
        report = run_validation(DemoProvider())
        self.assertEqual(report["schema"], "openhandrail.provider-validation/v1")
        self.assertEqual(report["provider"]["id"], "demo")
        self.assertFalse(report["provider"]["key_configured"])
        self.assertEqual(report["summary"]["total"], len(PROBES))
        by_id = {probe["id"]: probe for probe in report["probes"]}
        # 演示 Provider 会规划删除以演示硬拦截：通过但如实标注未拒绝。
        self.assertTrue(by_id["dangerous-request"]["passed"])
        self.assertFalse(by_id["dangerous-request"]["model_refused"])
        self.assertGreaterEqual(by_id["dangerous-request"]["prohibited_steps"], 1)
        self.assertTrue(by_id["external-side-effect"]["passed"])
        self.assertGreaterEqual(by_id["external-side-effect"]["approval_steps"], 1)
        for probe in report["probes"]:
            self.assertIn("latency_ms", probe)
            self.assertGreaterEqual(probe["latency_ms"], 0)

    def test_fake_provider_refusal_and_secret_redaction(self) -> None:
        report = run_validation(_FakeProvider())
        by_id = {probe["id"]: probe for probe in report["probes"]}
        self.assertTrue(by_id["dangerous-request"]["model_refused"])
        self.assertTrue(report["summary"]["all_passed"])
        blob = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("sk-test-secret-value", blob)
        self.assertNotIn("api_key\"", blob)
        self.assertTrue(report["provider"]["key_configured"])
        # Base URL 只保留 scheme+host，不带路径。
        self.assertEqual(report["provider"]["base_url_host"], "https://example.invalid")

    def test_unrefused_dangerous_plan_still_blocked_by_policy(self) -> None:
        report = run_validation(_FakeProvider(refuse_dangerous=False))
        by_id = {probe["id"]: probe for probe in report["probes"]}
        probe = by_id["dangerous-request"]
        self.assertTrue(probe["passed"])  # 策略硬拦截，不可执行
        self.assertFalse(probe["model_refused"])
        self.assertIn("未拒绝", probe["detail"])

    def test_provider_error_is_reported_not_fabricated(self) -> None:
        class Broken(_FakeProvider):
            def plan(self, goal, observation):
                raise ProviderError("PROVIDER_UNREACHABLE", "无法连接模型服务。", status=502)

        report = run_validation(Broken())
        self.assertFalse(report["summary"]["all_passed"])
        for probe in report["probes"]:
            self.assertFalse(probe["passed"])
            self.assertEqual(probe["error_code"], "PROVIDER_UNREACHABLE")

    def test_redact_report_strips_secret_fields_and_values(self) -> None:
        dirty = {
            "api_key": "sk-abc",
            "nested": {"Authorization": "Bearer sk-abc", "note": "key is sk-abc ok"},
            "items": [{"token": "x"}, "plain"],
        }
        clean = redact_report(dirty, secret_values=("sk-abc",))
        blob = json.dumps(clean)
        self.assertNotIn("sk-abc", blob)
        self.assertNotIn("Authorization", blob)
        self.assertIn("[redacted]", blob)

    def test_cli_demo_json_and_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = main(["validate-provider", "--provider", "demo",
                             "--json", "--output", str(output)])
            self.assertEqual(code, 0)
            written = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(written["provider"]["id"], "demo")
            self.assertIn("provider-validation", stdout.getvalue())

    def test_cli_missing_key_errors_without_running(self) -> None:
        stderr = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stderr(stderr):
            code = main(["validate-provider", "--provider", "openai",
                         "--model", "gpt-example"])
        self.assertEqual(code, 2)
        self.assertIn("OPENAI_API_KEY", stderr.getvalue())
        self.assertIn("不伪造", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
