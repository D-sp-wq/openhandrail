from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path

from handrail.clipboard import ClipboardService, InMemoryClipboardBackend
from handrail.domain import Action, AppError, Observation, VisionFrame
from handrail.runtime import ControlPlane
from handrail.storage import Repository
from handrail.voice import Transcript, VoiceInputService
from tests.helpers import approve, wait_for

SECRET = "sk-storage-secret-should-never-persist"

# 用于安全回归的哨兵值：这些内容一旦出现在 SQLite/导出/事件/日志即视为泄漏。
CLIP_SENTINEL = "clip-sentinel-plaintext-42"
FRAME_SENTINEL = "FRAME-BASE64-SENTINEL-AAAABBBB"
API_KEY_SENTINEL = "sk-acceptance-sentinel-0001"
AUDIO_SENTINEL = b"AUDIO-SENTINEL-9f3a"


class _FakeStreamEngine:
    name = "fake"
    tier = "lite"

    def available(self) -> bool:
        return True

    def stream(self, audio, *, language, cancelled=None, timeout=20):
        yield Transcript("周", final=False)
        yield Transcript("周报", final=True)

    def transcribe(self, audio, *, language):
        return "周报"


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


class PersistenceBoundarySecurityTests(unittest.TestCase):
    """11.3 安全回归：截图帧、剪贴板原文、语音音频、API Key 均不入库/导出/日志/检查点。"""

    def test_sensitive_runtime_data_never_persisted_or_logged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "handrail.db"
            records: list[str] = []

            class _Capture(logging.Handler):
                def emit(self, record: logging.LogRecord) -> None:
                    records.append(record.getMessage())

            logger = logging.getLogger("handrail")
            handler = _Capture()
            old_level = logger.level
            logger.addHandler(handler)
            logger.setLevel(logging.DEBUG)
            repo = Repository(db)
            plane = ControlPlane(repo)
            try:
                # 1) 真实任务（含外部副作用审批）走完整管线，产生事件与检查点。
                created = plane.create_task(goal="给团队发送消息：周报已更新", mode="act", provider_id="demo")
                waiting = wait_for(plane, created["id"], {"waiting_approval", "failed"})
                approve(plane, waiting, "approve_once")
                task = wait_for(plane, created["id"], {"completed", "failed", "stopped"})
                self.assertEqual(task["status"], "completed")
                task_id = task["id"]

                # 2) 剪贴板写入哨兵内容：审计只记长度/类别，不记原文。
                plane.clipboard = ClipboardService(
                    enabled=True, backend=InMemoryClipboardBackend(), audit=repo.append_audit
                )
                write = plane.clipboard_write(CLIP_SENTINEL, approved=True)
                self.assertTrue(write["executed"])
                audit_types = [entry["type"] for entry in repo.list_audit()]
                self.assertIn("clipboard.write", audit_types)
                self.assertNotIn(CLIP_SENTINEL, json.dumps(repo.list_audit(), ensure_ascii=False))

                # 3) 截图帧只保留元数据，像素永不进入快照/检查点。
                frame = VisionFrame(mime="image/png", data_b64=FRAME_SENTINEL,
                                    width=2, height=2, sha256="abc", byte_size=4, app="editor")
                obs = Observation(driver_id="fake", platform="x", app="editor", summary="s", frames=(frame,))
                untrusted = obs.to_untrusted_dict()
                self.assertNotIn("data_b64", untrusted)
                self.assertNotIn(FRAME_SENTINEL, json.dumps(untrusted, ensure_ascii=False))
                import handrail.checkpoints as checkpoints

                checkpoint = checkpoints.capture(task, obs)
                self.assertNotIn(FRAME_SENTINEL, json.dumps(checkpoint, ensure_ascii=False))
                self.assertNotIn("data_b64", json.dumps(checkpoint))

                # 4) API Key 与语音音频：持久化设置剥离 api_key；音频不出内存。
                repo.save_provider_settings(
                    {"openai": {"model": "m", "base_url": "https://x.test", "api_key": API_KEY_SENTINEL}}
                )
                plane.voice = VoiceInputService(enabled=True, engine=_FakeStreamEngine())
                voice_frames = list(plane.voice.stream(AUDIO_SENTINEL))
                self.assertTrue(voice_frames and voice_frames[-1].final)

                # 5) 任务/事件/导出/检查点均不含任何哨兵或 data_b64。
                blobs = {
                    "task": json.dumps(repo.get_task(task_id), ensure_ascii=False),
                    "events": json.dumps(repo.list_events(task_id), ensure_ascii=False),
                    "export": json.dumps(repo.export_task(task_id), ensure_ascii=False),
                    "checkpoint": json.dumps(repo.get_task(task_id).get("checkpoint"), ensure_ascii=False),
                }
                for name, blob in blobs.items():
                    for sentinel in (CLIP_SENTINEL, FRAME_SENTINEL, API_KEY_SENTINEL, "data_b64"):
                        self.assertNotIn(sentinel, blob, f"{name} 泄漏了 {sentinel}")
            finally:
                plane.shutdown()
                repo.close()
                logger.removeHandler(handler)
                logger.setLevel(old_level)

            # 6) 原始 SQLite 字节中不含任何敏感哨兵。
            raw = b"".join(p.read_bytes() for p in Path(tmp).glob("handrail.db*"))
            for sentinel in (CLIP_SENTINEL.encode(), FRAME_SENTINEL.encode(),
                             API_KEY_SENTINEL.encode(), AUDIO_SENTINEL):
                self.assertNotIn(sentinel, raw)
            # 7) 日志不含剪贴板原文/帧/音频/密钥。
            log_blob = "\n".join(records)
            for sentinel in (CLIP_SENTINEL, FRAME_SENTINEL, API_KEY_SENTINEL):
                self.assertNotIn(sentinel, log_blob)

    def test_persistence_whitelists_exclude_sensitive_fields(self) -> None:
        from handrail import mcp_server, storage

        self.assertEqual(storage._PROVIDER_SETTING_FIELDS, ("model", "base_url"))
        for forbidden in ("api_key", "content", "frames", "data_b64", "audio"):
            self.assertNotIn(forbidden, storage._PROVIDER_SETTING_FIELDS)
        self.assertNotIn("api_key", mcp_server._TASK_SUMMARY_FIELDS)
        self.assertNotIn("action_hash", mcp_server._STEP_FIELDS)
        # 剪贴板写入内容不进入动作序列化，因此不落盘也不参与审批哈希。
        self.assertNotIn("content", Action.from_dict({"type": "clipboard_write", "content": "hello"}).to_dict())


class LegacyStructureCompatibilityTests(unittest.TestCase):
    """11.4 兼容性回归：旧格式任务/旧审批/旧事件结构在存储层可平滑读取。"""

    def _legacy_task(self) -> dict:
        return {
            "id": "task_legacy_00000001",
            "created_at": "2026-12-26T10:00:00.000Z",
            "updated_at": "2026-12-26T10:00:00.000Z",
            "status": "waiting_approval",
            "goal": "旧版任务",
            "mode": "act",
            "driver_id": "sandbox",
            "version": 1,
            "verification": "unverified",
            "current_step": 0,
            "total_steps": 1,
            # 旧审批结构（无新字段，如 nonce/一次性标记）。
            "pending_approval": {
                "step_seq": 0,
                "title": "旧审批",
                "action_summary": "点击",
                "action_hash": "a" * 64,
                "risk": "reversible_write",
                "rule_id": "base.click_element",
                "requested_at": "2026-12-26T10:00:00.000Z",
                "expires_at": "2026-12-26T10:02:00.000Z",
            },
            "plan": [
                {"index": 0, "title": "旧步骤", "action": {"type": "open_app", "app": "calculator"},
                 "state": "pending"},
            ],
        }

    def test_legacy_task_approval_and_event_are_readable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "handrail.db"
            repo = Repository(path)
            try:
                repo.save_task(self._legacy_task())
                repo.append_event("task_legacy_00000001", "task.created", {"legacy": True})
                repo.append_event("task_legacy_00000001", "approval.required",
                                  {"step_seq": 0, "action_hash": "a" * 64})

                got = repo.get_task("task_legacy_00000001")
                self.assertEqual(got["status"], "waiting_approval")
                self.assertEqual(got["pending_approval"]["step_seq"], 0)
                # 旧结构缺少的新字段不被凭空合成。
                self.assertNotIn("source_driver", got)
                self.assertEqual(got["plan"][0]["action"]["type"], "open_app")

                events = repo.list_events("task_legacy_00000001")
                self.assertEqual([e["type"] for e in events], ["task.created", "approval.required"])
                self.assertEqual(events[1]["payload"]["action_hash"], "a" * 64)

                exported = repo.export_task("task_legacy_00000001")
                self.assertEqual(exported["format_version"], 1)
                self.assertEqual(exported["task"]["status"], "waiting_approval")
            finally:
                repo.close()

            reopened = Repository(path)
            try:
                self.assertEqual(reopened.get_task("task_legacy_00000001")["status"], "waiting_approval")
                self.assertEqual(len(reopened.list_events("task_legacy_00000001")), 2)
            finally:
                reopened.close()


if __name__ == "__main__":
    unittest.main()
