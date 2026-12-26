from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from handrail.domain import AppError
from handrail.storage import Repository

SECRET = "sk-storage-secret-should-never-persist"


def task_record(task_id: str, *, updated_at: str = "2026-12-26T10:00:00.000Z") -> dict:
    return {
        "id": task_id,
        "created_at": updated_at,
        "updated_at": updated_at,
        "status": "queued",
        "goal": "demo",
        "mode": "act",
    }


class RepositoryTests(unittest.TestCase):
    def test_tasks_events_cursor_export_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "handrail.db"
            repo = Repository(path)
            repo.save_task(task_record("task_0000000000000001", updated_at="2026-12-26T10:00:00.000Z"))
            repo.save_task(task_record("task_0000000000000002", updated_at="2026-12-26T11:00:00.000Z"))
            self.assertEqual([t["id"] for t in repo.list_tasks()], ["task_0000000000000002", "task_0000000000000001"])

            first = repo.append_event("task_0000000000000001", "task.created", {"n": 1})
            second = repo.append_event("task_0000000000000001", "plan.created", {"n": 2})
            third = repo.append_event("task_0000000000000001", "task.completed", {"n": 3})
            self.assertEqual([first["seq"], second["seq"], third["seq"]], [1, 2, 3])
            self.assertEqual([e["seq"] for e in repo.list_events("task_0000000000000001", after_seq=1)], [2, 3])
            self.assertEqual([e["seq"] for e in repo.list_events("task_0000000000000001", after_seq=1, limit=1)], [2])

            updated = repo.get_task("task_0000000000000001")
            updated["status"] = "completed"
            repo.save_task(updated)
            exported = repo.export_task("task_0000000000000001")
            self.assertEqual(exported["format_version"], 1)
            self.assertEqual(exported["task"]["status"], "completed")
            self.assertEqual(len(exported["events"]), 3)
            repo.close()

            reopened = Repository(path)
            try:
                self.assertEqual(reopened.get_task("task_0000000000000001")["status"], "completed")
                self.assertEqual(len(reopened.list_events("task_0000000000000001")), 3)
            finally:
                reopened.close()

    def test_clear_cascades_events_and_missing_task_is_typed(self) -> None:
        repo = Repository(":memory:")
        try:
            repo.save_task(task_record("task_0000000000000001"))
            repo.append_event("task_0000000000000001", "task.created", {})
            self.assertEqual(repo.clear_all(), 1)
            self.assertIsNone(repo.get_task("task_0000000000000001"))
            with self.assertRaises(AppError) as ctx:
                repo.list_events("task_0000000000000001")
            self.assertEqual(ctx.exception.code, "TASK_NOT_FOUND")
            with self.assertRaises(AppError):
                repo.append_event("task_0000000000000001", "task.created", {})
        finally:
            repo.close()


    def test_provider_settings_persist_only_non_secret_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "handrail.db"
            repo = Repository(path)
            try:
                self.assertEqual(repo.load_provider_settings(), {})
                repo.save_provider_settings(
                    {
                        "openai": {
                            "model": "gpt-test",
                            "base_url": "https://api.openai.com/v1",
                            "api_key": SECRET,
                            "unknown": "ignored",
                        },
                        "demo": "not-a-dict",  # type: ignore[dict-item]
                        "bad": {"api_key": SECRET},
                    }
                )
                self.assertEqual(
                    repo.load_provider_settings(),
                    {
                        "openai": {
                            "model": "gpt-test",
                            "base_url": "https://api.openai.com/v1",
                        }
                    },
                )
                repo.save_provider_settings(
                    {"openai": {"model": "gpt-next", "base_url": "https://api.openai.com/v1"}}
                )
                self.assertEqual(repo.load_provider_settings()["openai"]["model"], "gpt-next")
            finally:
                repo.close()
            raw_files = b"".join(p.read_bytes() for p in Path(tmp).glob("handrail.db*"))
            self.assertNotIn(SECRET.encode("utf-8"), raw_files)

            reopened = Repository(path)
            try:
                self.assertEqual(reopened.load_provider_settings()["openai"]["model"], "gpt-next")
            finally:
                reopened.close()

    def test_corrupt_provider_settings_are_ignored(self) -> None:
        repo = Repository(":memory:")
        try:
            with repo._conn:
                repo._conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('provider_settings.v1', ?)",
                    ("not-json",),
                )
            self.assertEqual(repo.load_provider_settings(), {})
            with repo._conn:
                repo._conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('provider_settings.v1', ?)",
                    ('{"openai":"bad","other":{"model":5,"base_url":"https://example.test"}}',),
                )
            self.assertEqual(
                repo.load_provider_settings(),
                {"other": {"base_url": "https://example.test"}},
            )
        finally:
            repo.close()


if __name__ == "__main__":
    unittest.main()
