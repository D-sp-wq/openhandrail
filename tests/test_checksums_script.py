"""scripts/checksums.py 的生成/校验回归测试（Release 附件完整性）。"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apps.desktop import build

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


class ReleaseArtifactAndBuildTests(unittest.TestCase):
    """build.py 三平台流水线：ReleaseArtifact 状态标注、签名/公证缺工具链为未签名、清单生成。"""

    def test_release_artifact_marks_unsigned_and_unnotarized(self) -> None:
        artifact = build.ReleaseArtifact(
            platform="win", version="9.9.9", signed=False, notarized=False,
            checksum="", artifact_path="dist/OpenHandrail.exe", target="win",
        )
        payload = artifact.to_dict()
        self.assertEqual(payload["platform"], "win")
        self.assertIs(payload["signed"], False)
        self.assertIs(payload["notarized"], False)
        self.assertIn("checksum", payload)
        self.assertIn("artifact_path", payload)

    def test_parse_args_accepts_three_platforms_and_flags(self) -> None:
        args = build.parse_args(["--target", "linux", "--sign", "--notarize", "--out", "outdir"])
        self.assertEqual(args.target, "linux")
        self.assertTrue(args.sign)
        self.assertTrue(args.notarize)
        self.assertEqual(args.out, Path("outdir"))
        self.assertEqual(build.parse_args([]).target, build.default_target())
        with self.assertRaises(SystemExit):
            build.parse_args(["--target", "solaris"])

    def test_sign_windows_without_toolchain_is_unsigned(self) -> None:
        ok, note = build.sign_windows("pkg.exe", env={}, which=lambda name: None)
        self.assertFalse(ok)
        self.assertIn("signed=false", note)
        ok, note = build.sign_windows("pkg.exe", env={}, which=lambda name: "signtool")
        self.assertFalse(ok)
        self.assertIn("signed=false", note)

    def test_sign_windows_happy_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cert = Path(tmp) / "cert.pfx"
            cert.write_bytes(b"cert")
            ok, _ = build.sign_windows(
                "pkg.exe", env={"OPENHANDRAIL_WIN_CERT": str(cert)},
                which=lambda name: "signtool",
                runner=Mock(return_value=SimpleNamespace(returncode=0)),
            )
            self.assertTrue(ok)

    def test_macos_sign_and_notarize_without_toolchain_are_unsigned(self) -> None:
        self.assertFalse(build.sign_macos("pkg.dmg", env={}, which=lambda name: None)[0])
        self.assertFalse(build.sign_macos("pkg.dmg", env={}, which=lambda name: "codesign")[0])
        self.assertFalse(build.notarize_macos("pkg.dmg", env={}, which=lambda name: None)[0])
        self.assertFalse(build.notarize_macos("pkg.dmg", env={}, which=lambda name: "xcrun")[0])

    def test_apply_signing_keeps_unsigned_flags_on_missing_credentials(self) -> None:
        artifact = build.ReleaseArtifact(
            platform="win", version="9.9.9", signed=False, notarized=False, checksum="",
            artifact_path="dist/OpenHandrail.exe", target="win",
        )
        build.apply_signing(artifact, sign=True, notarize=False, env={}, which=lambda name: None)
        self.assertFalse(artifact.signed)
        self.assertFalse(artifact.notarized)
        self.assertIn("signed=false", artifact.notes)

    def test_write_release_manifest_emits_json_and_sha256sums(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            target = out / "OpenHandrail-preview-Windows-AMD64.zip"
            target.write_bytes(b"release-bytes")
            artifact = build.ReleaseArtifact(
                platform="win", version="9.9.9", signed=False, notarized=False, checksum="",
                artifact_path=str(target), target="win", method="portable-zip",
            )
            manifest = build.write_release_manifest([artifact], out)
            self.assertEqual(manifest["schema"], "handrail.release_manifest/v1")
            expected = hashlib.sha256(b"release-bytes").hexdigest()
            self.assertEqual(manifest["artifacts"][0]["checksum"], expected)
            on_disk = json.loads((out / "release-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(on_disk["artifacts"][0]["checksum"], expected)
            sums_line = (out / "SHA256SUMS").read_text(encoding="utf-8").strip()
            self.assertEqual(sums_line, f"{expected}  {target.name}")

    def test_non_target_platform_builds_fail_loudly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(build.platform, "system", return_value="Windows"):
            with self.assertRaises(build.BuildError):
                build.build_macos(tmp)
            with self.assertRaises(build.BuildError):
                build.build_linux(tmp)
            with redirect_stderr(io.StringIO()):
                self.assertEqual(build.run(target="mac", sign=True, notarize=True, out=Path(tmp)), 2)


if __name__ == "__main__":
    unittest.main()
