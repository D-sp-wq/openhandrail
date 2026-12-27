"""scripts/checksums.py 的生成/校验回归测试（Release 附件完整性）。"""

from __future__ import annotations

import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "checksums.py"
_spec = importlib.util.spec_from_file_location("checksums", _SCRIPT)
assert _spec and _spec.loader
checksums = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checksums)


class ChecksumsScriptTests(unittest.TestCase):
    def test_redirected_output_with_limited_encoding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "附件.zip"
            manifest = Path(tmp) / "SHA256SUMS"
            artifact.write_bytes(b"release")
            with io.TextIOWrapper(io.BytesIO(), encoding="cp1252", write_through=True) as stream:
                with redirect_stdout(stream), redirect_stderr(stream):
                    self.assertEqual(checksums.generate([artifact], manifest), 0)
                    self.assertIn("  附件.zip", manifest.read_text(encoding="utf-8"))
                    self.assertEqual(checksums.verify(manifest), 0)
                    artifact.unlink()
                    self.assertEqual(checksums.verify(manifest), 1)
                    self.assertEqual(checksums.generate([artifact], manifest), 2)
                self.assertIn(b".zip: OK", stream.buffer.getvalue())

    def test_generate_then_verify_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "openhandrail.zip"
            artifact.write_bytes(b"release-bytes")
            manifest = root / "SHA256SUMS"
            self.assertEqual(checksums.generate([artifact], manifest), 0)
            line = manifest.read_text(encoding="utf-8").strip()
            self.assertTrue(line.endswith("  openhandrail.zip"))
            self.assertEqual(len(line.split()[0]), 64)
            self.assertEqual(checksums.verify(manifest), 0)

    def test_verify_detects_tampering_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "app.bin"
            artifact.write_bytes(b"original")
            manifest = root / "SHA256SUMS"
            self.assertEqual(checksums.generate([artifact], manifest), 0)
            artifact.write_bytes(b"tampered")
            self.assertEqual(checksums.verify(manifest), 1)
            artifact.unlink()
            self.assertEqual(checksums.verify(manifest), 1)

    def test_missing_inputs_return_exit_code_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(checksums.generate([root / "nope.zip"], root / "SHA256SUMS"), 2)
            self.assertEqual(checksums.verify(root / "SHA256SUMS"), 2)


if __name__ == "__main__":
    unittest.main()
