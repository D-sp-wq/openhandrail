from __future__ import annotations

import json
import unittest

from handrail.clipboard import (
    ApprovalRef,
    ClipboardError,
    ClipboardService,
    InMemoryClipboardBackend,
    classify,
)
from handrail.domain import MAX_CLIPBOARD_LENGTH


class RecordingBackend:
    def __init__(self, initial: str = "") -> None:
        self.buffer = initial
        self.writes: list[str] = []

    def read(self) -> str:
        return self.buffer

    def write(self, content: str) -> None:
        self.writes.append(content)
        self.buffer = content


class ClipboardServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.audited: list[tuple[str, dict]] = []

    def _audit(self, event_type: str, payload: dict) -> None:
        self.audited.append((event_type, payload))

    def test_disabled_service_rejects_read_and_write(self) -> None:
        service = ClipboardService(enabled=False)
        with self.assertRaises(ClipboardError) as read_ctx:
            service.read()
        self.assertEqual(read_ctx.exception.code, "CLIPBOARD_DISABLED")
        with self.assertRaises(ClipboardError) as write_ctx:
            service.write("hello", approval=ApprovalRef(granted=True))
        self.assertEqual(write_ctx.exception.code, "CLIPBOARD_DISABLED")

    def test_write_requires_approval(self) -> None:
        service = ClipboardService(enabled=True)
        with self.assertRaises(ClipboardError) as missing:
            service.write("hello")
        self.assertEqual(missing.exception.code, "APPROVAL_REQUIRED")
        with self.assertRaises(ClipboardError) as denied:
            service.write("hello", approval=ApprovalRef(granted=False))
        self.assertEqual(denied.exception.code, "APPROVAL_REQUIRED")

    def test_write_blocks_sensitive_content(self) -> None:
        service = ClipboardService(enabled=True)
        with self.assertRaises(ClipboardError) as ctx:
            service.write("api_key=sk-abcdef123456", approval=ApprovalRef(granted=True))
        self.assertEqual(ctx.exception.code, "CLIPBOARD_SENSITIVE_BLOCKED")

    def test_write_blocks_too_long_content(self) -> None:
        service = ClipboardService(enabled=True)
        too_long = "a" * (MAX_CLIPBOARD_LENGTH + 1)
        with self.assertRaises(ClipboardError) as ctx:
            service.write(too_long, approval=ApprovalRef(granted=True))
        self.assertEqual(ctx.exception.code, "CLIPBOARD_TOO_LONG")

    def test_write_success_and_audit_records_only_length_and_category(self) -> None:
        backend = RecordingBackend()
        service = ClipboardService(enabled=True, backend=backend, audit=self._audit)
        secret_free = "这是一段普通文本"
        result = service.write(secret_free, approval=ApprovalRef(granted=True))
        self.assertTrue(result.executed)
        self.assertEqual(backend.buffer, secret_free)
        self.assertEqual(backend.writes, [secret_free])
        self.assertEqual(len(self.audited), 1)
        event_type, payload = self.audited[0]
        self.assertEqual(event_type, "clipboard.write")
        self.assertEqual(set(payload), {"length", "category"})
        # 审计绝不包含原文
        self.assertNotIn(secret_free, json.dumps(payload, ensure_ascii=False))

    def test_read_returns_content_but_public_shape_omits_it(self) -> None:
        backend = RecordingBackend(initial="https://example.com")
        service = ClipboardService(enabled=True, backend=backend, audit=self._audit)
        result = service.read()
        self.assertEqual(result.content, "https://example.com")
        self.assertEqual(result.length, len("https://example.com"))
        self.assertEqual(result.category, "url")
        self.assertEqual(result.public_dict(), {"length": len("https://example.com"), "category": "url"})
        self.assertNotIn("content", result.public_dict())
        self.assertEqual(self.audited[0][0], "clipboard.read")
        self.assertEqual(set(self.audited[0][1]), {"length", "category"})

    def test_default_backend_is_in_memory(self) -> None:
        service = ClipboardService(enabled=True)
        self.assertIsInstance(service._backend, InMemoryClipboardBackend)
        service.write("hello", approval=ApprovalRef(granted=True))
        self.assertEqual(service.read().content, "hello")

    def test_status_and_classify(self) -> None:
        disabled = ClipboardService(enabled=False).describe()
        self.assertFalse(disabled["enabled"])
        self.assertEqual(disabled["mode"], "disabled")
        self.assertFalse(disabled["content_persisted"])
        self.assertEqual(disabled["limits"]["max_length"], MAX_CLIPBOARD_LENGTH)
        self.assertEqual(classify(""), "empty")
        self.assertEqual(classify("http://a"), "url")
        self.assertEqual(classify("a\nb"), "multiline")
        self.assertEqual(classify("a"), "text")


if __name__ == "__main__":
    unittest.main()