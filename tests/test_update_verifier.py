"""自动更新验签/校验单测（标准库 unittest，无 pytest）。

覆盖：合法安装、校验和不符、篡改包体、签名无效、缺签名、来源白名单、
非阻塞检查静默降级、结构化结果序列化。
"""

from __future__ import annotations

import hashlib
import hmac
import tempfile
import unittest
from pathlib import Path

from handrail.update import (
    UPDATE_CHECKSUM_MISMATCH,
    UPDATE_OK,
    UPDATE_SIGNATURE_INVALID,
    UPDATE_SOURCE_UNTRUSTED,
    UpdateVerifier,
)


class UpdateVerifierTests(unittest.TestCase):
    KEY = b"openhandrail-test-signing-key"
    SOURCE = "https://updates.openhandrail.dev"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.package = self.root / "OpenHandrail-0.4.0.exe"
        self.package.write_bytes(b"release-binary-v1")
        self.verifier = UpdateVerifier(signing_key=self.KEY, trusted_sources=(self.SOURCE,))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _checksum(self, data: bytes | None = None) -> str:
        return hashlib.sha256(self.package.read_bytes() if data is None else data).hexdigest()

    def _signature(self) -> str:
        return hmac.new(self.KEY, self.package.read_bytes(), hashlib.sha256).hexdigest()

    def test_valid_package_is_allowed(self) -> None:
        result = self.verifier.verify(self.package, self._checksum(), self._signature(), source=self.SOURCE)
        self.assertTrue(result.ok)
        self.assertTrue(result)
        self.assertEqual(result.code, UPDATE_OK)
        self.assertTrue(result.checksum_ok)
        self.assertTrue(result.signature_ok)

    def test_checksum_mismatch_is_rejected(self) -> None:
        result = self.verifier.verify(self.package, "0" * 64, self._signature(), source=self.SOURCE)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, UPDATE_CHECKSUM_MISMATCH)
        self.assertFalse(result.checksum_ok)
        self.assertFalse(result.signature_ok)

    def test_tampered_package_is_rejected(self) -> None:
        original = self._checksum()
        signature = self._signature()
        self.package.write_bytes(b"tampered-binary")
        result = self.verifier.verify(self.package, original, signature, source=self.SOURCE)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, UPDATE_CHECKSUM_MISMATCH)

    def test_invalid_signature_is_rejected(self) -> None:
        bad = hmac.new(b"wrong-key", self.package.read_bytes(), hashlib.sha256).hexdigest()
        result = self.verifier.verify(self.package, self._checksum(), bad, source=self.SOURCE)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, UPDATE_SIGNATURE_INVALID)
        self.assertTrue(result.checksum_ok)
        self.assertFalse(result.signature_ok)

    def test_missing_signature_is_rejected(self) -> None:
        result = self.verifier.verify(self.package, self._checksum(), None, source=self.SOURCE)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, UPDATE_SIGNATURE_INVALID)

    def test_missing_signing_key_rejects_even_valid_checksum(self) -> None:
        unverifiable = UpdateVerifier(signing_key=None, trusted_sources=(self.SOURCE,))
        result = unverifiable.verify(self.package, self._checksum(), self._signature(), source=self.SOURCE)
        self.assertFalse(result.ok)
        self.assertEqual(result.code, UPDATE_SIGNATURE_INVALID)

    def test_untrusted_source_is_rejected_before_install(self) -> None:
        result = self.verifier.verify(
            self.package, self._checksum(), self._signature(), source="https://evil.example/update")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, UPDATE_SOURCE_UNTRUSTED)
        self.assertTrue(self.verifier.is_trusted_source(self.SOURCE))
        self.assertFalse(self.verifier.is_trusted_source("https://evil.example"))
        self.assertFalse(self.verifier.is_trusted_source(None))

    def test_missing_package_is_rejected(self) -> None:
        result = self.verifier.verify(self.root / "nope.exe", self._checksum(), self._signature(), source=self.SOURCE)
        self.assertFalse(result.ok)
        self.assertTrue(result.checksum_ok is False)

    def test_check_for_update_never_raises(self) -> None:
        missing = self.root / "ghost.exe"
        result = self.verifier.check_for_update(missing, "x", None)
        self.assertFalse(result.ok)
        self.assertTrue(result.code)

        # 传入异常类型对象也不会抛出
        weird = self.verifier.check_for_update(object(), "x", None)
        self.assertFalse(weird.ok)

    def test_to_dict_marks_state(self) -> None:
        result = self.verifier.verify(self.package, self._checksum(), self._signature(), source=self.SOURCE)
        payload = result.to_dict()
        self.assertEqual(payload["code"], UPDATE_OK)
        self.assertIs(payload["checksum_ok"], True)
        self.assertIs(payload["signature_ok"], True)


if __name__ == "__main__":
    unittest.main()