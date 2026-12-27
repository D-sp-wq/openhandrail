"""SQLite persistence for tasks and append-only audit events.

The database intentionally stores no API keys, screenshots, audio, or provider
credentials. Task text entered by a user is persisted locally so it can be
reviewed, exported, and cleared from the console.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .domain import AppError, isoformat

_PROVIDER_SETTINGS_META_KEY = "provider_settings.v1"
_PRIVACY_MASK_META_KEY = "privacy_mask.v1"
_PROVIDER_SETTING_FIELDS = ("model", "base_url")


class Repository:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
            self._initialize_schema()

    def _initialize_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_updated ON tasks(updated_at DESC);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    ts TEXT NOT NULL,
                    type TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    UNIQUE(task_id, seq),
                    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, seq);
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    type TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workflow_templates (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    name TEXT NOT NULL,
                    data TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', '1')"
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def save_task(self, task: dict[str, Any]) -> None:
        data = json.dumps(task, ensure_ascii=False, separators=(",", ":"))
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO tasks(id, created_at, updated_at, status, data)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    status = excluded.status,
                    data = excluded.data
                """,
                (task["id"], task["created_at"], task["updated_at"], task["status"], data),
            )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT data FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM tasks ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def unfinished_tasks(self, *, include_recovery: bool = False) -> list[dict[str, Any]]:
        """Active tasks and explicit recovery offers cannot age out of the history page."""
        query = "SELECT data FROM tasks WHERE status NOT IN ('completed','failed','stopped')"
        if include_recovery:
            query += " OR (status='failed' AND json_extract(data, '$.can_recover')=1)"
        with self._lock:
            rows = self._conn.execute(query).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def append_event(
        self, task_id: str, event_type: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = payload or {}
        timestamp = isoformat()
        with self._lock, self._conn:
            exists = self._conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not exists:
                raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
            next_seq = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM events WHERE task_id = ?",
                (task_id,),
            ).fetchone()["next_seq"]
            cursor = self._conn.execute(
                "INSERT INTO events(task_id, seq, ts, type, payload) VALUES(?, ?, ?, ?, ?)",
                (
                    task_id,
                    int(next_seq),
                    timestamp,
                    event_type,
                    json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                ),
            )
        return {
            "seq": int(next_seq),
            "id": int(cursor.lastrowid),
            "type": event_type,
            "timestamp": timestamp,
            "payload": payload,
        }

    def list_events(
        self, task_id: str, after_seq: int = 0, limit: int = 500
    ) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 1000))
        with self._lock:
            exists = self._conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if not exists:
                raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
            rows = self._conn.execute(
                """
                SELECT seq, type, ts, payload FROM events
                WHERE task_id = ? AND seq > ?
                ORDER BY seq ASC LIMIT ?
                """,
                (task_id, int(after_seq), bounded),
            ).fetchall()
        return [
            {
                "seq": int(row["seq"]),
                "type": row["type"],
                "timestamp": row["ts"],
                "payload": json.loads(row["payload"]),
            }
            for row in rows
        ]

    def export_task(self, task_id: str) -> dict[str, Any]:
        task = self.get_task(task_id)
        if task is None:
            raise AppError("TASK_NOT_FOUND", "任务不存在。", status=404)
        return {
            "format_version": 1,
            "exported_at": isoformat(),
            "notice": "本地导出包含任务文本与动作记录，不包含 API Key 或凭据。",
            "task": task,
            "events": self.list_events(task_id, after_seq=0, limit=1000),
        }

    def load_provider_settings(self) -> dict[str, dict[str, str]]:
        """Load non-secret provider settings (model and Base URL only)."""

        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = ?", (_PROVIDER_SETTINGS_META_KEY,)
            ).fetchone()
        if not row:
            return {}
        try:
            raw = json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        settings: dict[str, dict[str, str]] = {}
        for provider_id, item in raw.items():
            if not isinstance(provider_id, str) or not isinstance(item, dict):
                continue
            clean = {
                field: item[field]
                for field in _PROVIDER_SETTING_FIELDS
                if isinstance(item.get(field), str)
            }
            if clean:
                settings[provider_id] = clean
        return settings

    def save_provider_settings(self, settings: dict[str, dict[str, str]]) -> None:
        """Persist only non-secret provider settings; keys are always dropped."""

        safe: dict[str, dict[str, str]] = {}
        for provider_id, item in settings.items():
            if not isinstance(provider_id, str) or not isinstance(item, dict):
                continue
            clean = {
                field: item[field]
                for field in _PROVIDER_SETTING_FIELDS
                if isinstance(item.get(field), str)
            }
            if clean:
                safe[provider_id] = clean
        serialized = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO meta(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (_PROVIDER_SETTINGS_META_KEY, serialized),
            )

    # ------------------------------------------------------ workflow templates
    def save_workflow_template(self, template: dict[str, Any]) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO workflow_templates(id, created_at, name, data) VALUES(?, ?, ?, ?)",
                (template["id"], template["created_at"], template["name"],
                 json.dumps(template, ensure_ascii=False, separators=(",", ":"))),
            )

    def get_workflow_template(self, template_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM workflow_templates WHERE id = ?", (template_id,)
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def list_workflow_templates(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM workflow_templates ORDER BY created_at DESC"
            ).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def delete_workflow_template(self, template_id: str) -> bool:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM workflow_templates WHERE id = ?", (template_id,)
            )
        return cursor.rowcount > 0

    # ------------------------------------------------------ privacy mask / audit
    def load_privacy_mask(self) -> dict[str, Any]:
        """Load persisted per-app mask rules (non-secret configuration)."""

        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = ?", (_PRIVACY_MASK_META_KEY,)
            ).fetchone()
        if not row:
            return {}
        try:
            raw = json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def save_privacy_mask(self, config: dict[str, Any]) -> None:
        serialized = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO meta(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (_PRIVACY_MASK_META_KEY, serialized),
            )

    def append_audit(self, event_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Append a task-independent audit event (mask decisions/config)."""

        timestamp = isoformat()
        body = payload or {}
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT INTO audit_events(ts, type, payload) VALUES(?, ?, ?)",
                (timestamp, event_type,
                 json.dumps(body, ensure_ascii=False, separators=(",", ":"))),
            )
        return {"id": int(cursor.lastrowid), "type": event_type,
                "timestamp": timestamp, "payload": body}

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 1000))
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, type, payload FROM audit_events ORDER BY id DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        return [
            {"id": int(row["id"]), "type": row["type"], "timestamp": row["ts"],
             "payload": json.loads(row["payload"])}
            for row in reversed(rows)
        ]

    def clear_all(self) -> int:
        with self._lock, self._conn:
            count = int(self._conn.execute("SELECT COUNT(*) AS n FROM tasks").fetchone()["n"])
            self._conn.execute("DELETE FROM events")
            self._conn.execute("DELETE FROM audit_events")
            self._conn.execute("DELETE FROM tasks")
        return count
