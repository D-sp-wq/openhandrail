"""Beta 加固回归：版本号跨包一致、doctor 人类可读输出覆盖新能力。"""

from __future__ import annotations

import io
import json
import re
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from handrail import __version__
from handrail.cli import _doctor_payload, main

ROOT = Path(__file__).resolve().parents[1]


class VersionConsistencyTests(unittest.TestCase):
    def test_python_and_console_versions_match_beta(self) -> None:
        self.assertEqual(__version__, "0.4.0b1")
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "0.4.0b1"', pyproject)
        console = json.loads((ROOT / "apps/console/package.json").read_text(encoding="utf-8"))
        self.assertEqual(console["version"], "0.4.0-beta.1")
        lock = json.loads((ROOT / "apps/console/package-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["version"], "0.4.0-beta.1")
        self.assertEqual(lock["packages"][""]["version"], "0.4.0-beta.1")

    def test_no_stale_alpha_version_in_user_facing_sources(self) -> None:
        for rel in (
            "README.md",
            "SECURITY.md",
            "apps/console/src/test/fixtures.ts",
            "apps/console/src/components/HistorySidebar.tsx",
            "apps/console/src/components/SettingsDialog.tsx",
            "apps/console/src/components/TaskComposer.tsx",
            "apps/console/src/components/OnboardingCard.tsx",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("0.3.0a6", text, rel)
            # 历史版本叙述（如 README 的 v0.3 Alpha 交付史）合法；
            # 只禁止把当前状态标为 Alpha 的过期字样。
            self.assertNotIn("v0.3 Alpha Preview", text, rel)
            self.assertNotIn("v0.3 Alpha 实际状态", text, rel)
            self.assertNotIn("v0.3 Alpha 预览", text, rel)


class DoctorOutputTests(unittest.TestCase):
    def test_doctor_payload_release_channel_is_beta(self) -> None:
        payload = _doctor_payload(Path("."), Path("."))
        self.assertEqual(payload["release_channel"], "v0.4-beta")
        self.assertEqual(payload["version"], __version__)
        for key in ("perception_fusion", "privacy_mask", "voice", "browser_dom", "provider_validation"):
            self.assertIn(key, payload)

    def test_doctor_human_output_mentions_new_capabilities(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(["doctor"])
        self.assertEqual(code, 0)
        out = stdout.getvalue()
        for needle in ("感知融合", "隐私遮罩", "离线语音", "浏览器 DOM", "validate-provider"):
            self.assertIn(needle, out)
        self.assertTrue(re.search(r"OpenHandrail 0\.4\.0b1", out))


if __name__ == "__main__":
    unittest.main()
