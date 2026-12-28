"""Skill-pack manifest validation and read-only discovery (ADR 0017)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from handrail.domain import AppError
from handrail.skill_packs import (
    discover_skill_packs,
    load_manifest,
    match_triggers,
    validate_manifest,
)

VALID = {
    "schema": "openhandrail.skill-pack/v1",
    "id": "weekly-note",
    "name": "周报便签",
    "description": "写周报草稿",
    "version": "0.1.0",
    "triggers": ["写周报"],
    "workflow_template": "周报便签",
    "permissions": ["reversible_write", "workflow_replay"],
}


class ValidateManifestTests(unittest.TestCase):
    def test_valid_manifest_normalizes(self) -> None:
        pack = validate_manifest(dict(VALID))
        self.assertEqual(pack["id"], "weekly-note")
        self.assertEqual(pack["permissions"], ["reversible_write", "workflow_replay"])
        self.assertIn("不是授权", pack["notice"])

    def test_rejects_executable_and_bypass_fields(self) -> None:
        for field in ("command", "script", "actions", "skip_approval", "auto_approve"):
            with self.subTest(field=field), self.assertRaises(AppError):
                validate_manifest({**VALID, field: "x"})

    def test_rejects_unknown_field_and_wrong_schema(self) -> None:
        with self.assertRaises(AppError):
            validate_manifest({**VALID, "surprise": True})
        with self.assertRaises(AppError):
            validate_manifest({**VALID, "schema": "other/v9"})

    def test_rejects_unknown_permission(self) -> None:
        with self.assertRaises(AppError):
            validate_manifest({**VALID, "permissions": ["root_access"]})

    def test_template_reference_requires_replay_permission(self) -> None:
        with self.assertRaises(AppError):
            validate_manifest({**VALID, "permissions": ["read_only"]})

    def test_rejects_bad_id_and_triggers(self) -> None:
        with self.assertRaises(AppError):
            validate_manifest({**VALID, "id": "../escape"})
        with self.assertRaises(AppError):
            validate_manifest({**VALID, "triggers": ["x" * 61]})


class DiscoveryTests(unittest.TestCase):
    def _write_pack(self, root: Path, dirname: str, manifest: dict) -> Path:
        pack_dir = root / dirname
        pack_dir.mkdir(parents=True)
        path = pack_dir / "skill.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        return path

    def test_discovery_lists_valid_and_reports_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_pack(root, "weekly-note", VALID)
            self._write_pack(root, "evil", {**VALID, "id": "evil", "command": "rm -rf /"})
            result = discover_skill_packs([root])
            self.assertTrue(result["read_only"])
            self.assertFalse(result["executes_on_discovery"])
            self.assertEqual([p["id"] for p in result["packs"]], ["weekly-note"])
            self.assertEqual(len(result["errors"]), 1)

    def test_discovery_missing_root_is_empty_not_error(self) -> None:
        result = discover_skill_packs([Path("/nonexistent/skills")])
        self.assertEqual(result["packs"], [])
        self.assertEqual(result["errors"], [])

    def test_duplicate_id_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_pack(root, "a", VALID)
            self._write_pack(root, "b", VALID)
            result = discover_skill_packs([root])
            self.assertEqual(len(result["packs"]), 1)
            self.assertEqual(len(result["errors"]), 1)

    def test_load_manifest_rejects_oversized_and_broken_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "skill.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(AppError):
                load_manifest(path)
            path.write_bytes(b" " * (64 * 1024 + 1))
            with self.assertRaises(AppError):
                load_manifest(path)

    def test_example_pack_is_valid(self) -> None:
        example = (
            Path(__file__).resolve().parents[1]
            / "examples" / "skills" / "weekly-note" / "skill.json"
        )
        pack = load_manifest(example)
        self.assertEqual(pack["id"], "weekly-note")

    def test_trigger_matching_is_suggestion_only(self) -> None:
        packs = [validate_manifest(dict(VALID))]
        self.assertEqual(match_triggers(packs, "帮我写周报吧")[0]["id"], "weekly-note")
        self.assertEqual(match_triggers(packs, "打开记事本"), [])
        self.assertEqual(match_triggers(packs, ""), [])


if __name__ == "__main__":
    unittest.main()
