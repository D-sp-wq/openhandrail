from __future__ import annotations

import json
import os
import platform
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

from handrail.storage import Repository
from handrail.vault import (
    CredentialVault,
    CredentialVaultError,
    LinuxSecretServiceVault,
    MacKeychainVault,
    SessionVault,
    WindowsCredentialVault,
    default_credential_vault,
    keychain_available,
    secret_service_available,
)

SECRET = "sk-vault-secret-abcdef1234567890"


def _result(returncode: int, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class FakeKeychainRunner:
    """In-memory stand-in for the macOS ``security`` CLI (no real keyring)."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.calls: list[tuple[list[str], str | None]] = []

    def run(self, args: list[str], *, input_text: str | None = None) -> SimpleNamespace:
        self.calls.append((list(args), input_text))
        action = args[1]
        target = args[args.index("-s") + 1]
        if action == "add-generic-password":
            self.items[target] = args[args.index("-w") + 1]
            return _result(0)
        if action == "find-generic-password":
            value = self.items.get(target)
            if value is None:
                return _result(44, "", "could not be found")
            return _result(0, value + "\n")
        if action == "delete-generic-password":
            if self.items.pop(target, None) is None:
                return _result(44, "", "not found")
            return _result(0)
        return _result(1, "", "unknown command")


class FakeSecretToolRunner:
    """In-memory stand-in for the Linux ``secret-tool`` CLI (no real D-Bus)."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.calls: list[tuple[list[str], str | None]] = []

    def run(self, args: list[str], *, input_text: str | None = None) -> SimpleNamespace:
        self.calls.append((list(args), input_text))
        action = args[1]
        target = args[args.index("target") + 1]
        if action == "store":
            self.items[target] = input_text or ""
            return _result(0)
        if action == "lookup":
            value = self.items.get(target)
            if value is None:
                return _result(1, "")
            return _result(0, value + "\n")
        if action == "clear":
            self.items.pop(target, None)
            return _result(0)
        return _result(1, "", "unknown command")


class RecordingVault(CredentialVault):
    """Persistent in-memory vault that records delete calls for double-delete tests."""

    persistent = True
    label = "测试记录凭据库"

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.deletes: list[str] = []

    def get(self, provider_id: str) -> str | None:
        return self.values.get(provider_id)

    def set(self, provider_id: str, secret: str) -> None:
        self.values[provider_id] = secret

    def delete(self, provider_id: str) -> None:
        self.deletes.append(provider_id)
        self.values.pop(provider_id, None)

    def backend_name(self) -> str:
        return "test-recording"


class FakeCredentialApi:
    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []

    def read(self, target: str) -> str | None:
        self.calls.append(("read", target))
        return self.items.get(target)

    def write(self, target: str, secret: str) -> None:
        self.calls.append(("write", target))
        self.items[target] = secret

    def delete(self, target: str) -> None:
        self.calls.append(("delete", target))
        self.items.pop(target, None)


class SessionVaultTests(unittest.TestCase):
    def test_memory_vault_roundtrip_and_metadata(self) -> None:
        vault = SessionVault()
        self.assertFalse(vault.persistent)
        self.assertEqual(vault.backend_name(), "session-memory")
        self.assertEqual(vault.label, "当前服务进程内存")
        self.assertIsNone(vault.get("openai"))
        vault.set("openai", SECRET)
        self.assertEqual(vault.get("openai"), SECRET)
        self.assertNotIn(SECRET, repr(vault))
        vault.delete("openai")
        self.assertIsNone(vault.get("openai"))
        vault.delete("openai")


class WindowsCredentialVaultUnitTests(unittest.TestCase):
    def test_roundtrip_uses_namespaced_generic_credential_targets(self) -> None:
        api = FakeCredentialApi()
        vault = WindowsCredentialVault(api=api)
        self.assertTrue(vault.persistent)
        self.assertEqual(vault.backend_name(), "windows-credential-manager")
        self.assertEqual(vault.label, "Windows 凭据管理器")
        self.assertNotIn(SECRET, repr(vault))

        vault.set("openai", SECRET)
        self.assertEqual(api.items, {"OpenHandrail/provider/v1/openai": SECRET})
        self.assertEqual(vault.get("openai"), SECRET)
        self.assertIsNone(vault.get("anthropic"))
        vault.delete("openai")
        self.assertIsNone(vault.get("openai"))
        vault.delete("openai")
        self.assertEqual(
            api.calls,
            [
                ("write", "OpenHandrail/provider/v1/openai"),
                ("read", "OpenHandrail/provider/v1/openai"),
                ("read", "OpenHandrail/provider/v1/anthropic"),
                ("delete", "OpenHandrail/provider/v1/openai"),
                ("read", "OpenHandrail/provider/v1/openai"),
                ("delete", "OpenHandrail/provider/v1/openai"),
            ],
        )

    def test_rejects_invalid_provider_ids_before_touching_the_backend(self) -> None:
        api = FakeCredentialApi()
        vault = WindowsCredentialVault(api=api)
        for bad in ("", "../openai", "OpenAI", "openai key", "openai/other", "a" * 65):
            with self.subTest(provider_id=bad):
                with self.assertRaises(CredentialVaultError) as ctx:
                    vault.set(bad, SECRET)
                self.assertEqual(ctx.exception.code, "INVALID_CREDENTIAL_TARGET")
                self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(api.calls, [])
        self.assertEqual(api.items, {})

    def test_rejects_empty_nul_and_oversized_secrets_before_writing(self) -> None:
        api = FakeCredentialApi()
        vault = WindowsCredentialVault(api=api)
        for bad, code in (("", "INVALID_CREDENTIAL"), ("abc\x00def", "INVALID_CREDENTIAL")):
            with self.assertRaises(CredentialVaultError) as ctx:
                vault.set("openai", bad)
            self.assertEqual(ctx.exception.code, code)
        with self.assertRaises(CredentialVaultError) as ctx:
            vault.set("openai", "a" * 1281)
        self.assertEqual(ctx.exception.code, "CREDENTIAL_TOO_LONG")
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(api.calls, [])

        vault.set("openai", "a" * 1280)
        self.assertEqual(api.items["OpenHandrail/provider/v1/openai"], "a" * 1280)

    def test_backend_failures_are_typed_and_never_include_the_secret(self) -> None:
        class BrokenApi:
            def read(self, target: str) -> str | None:
                raise RuntimeError(f"backend saw {SECRET}")

            def write(self, target: str, secret: str) -> None:
                raise RuntimeError(f"backend saw {secret}")

            def delete(self, target: str) -> None:
                raise RuntimeError("backend delete broke")

        vault = WindowsCredentialVault(api=BrokenApi())
        for operation in (
            lambda: vault.get("openai"),
            lambda: vault.set("openai", SECRET),
            lambda: vault.delete("openai"),
        ):
            with self.assertRaises(CredentialVaultError) as ctx:
                operation()
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")
            self.assertEqual(ctx.exception.status, 503)
            self.assertNotIn(SECRET, ctx.exception.message)

    def test_typed_backend_errors_propagate_and_corrupt_values_are_rejected(self) -> None:
        class LockedApi(FakeCredentialApi):
            def write(self, target: str, secret: str) -> None:
                raise CredentialVaultError("凭据库已锁定。", code="CREDENTIAL_VAULT_LOCKED")

        locked = WindowsCredentialVault(api=LockedApi())
        with self.assertRaises(CredentialVaultError) as ctx:
            locked.set("openai", SECRET)
        self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_LOCKED")

        for corrupted in ("", 123, None):
            with self.subTest(corrupted=corrupted):
                api = FakeCredentialApi()
                api.items["OpenHandrail/provider/v1/openai"] = corrupted  # type: ignore[assignment]
                vault = WindowsCredentialVault(api=api)
                if corrupted is None:
                    self.assertIsNone(vault.get("openai"))
                else:
                    with self.assertRaises(CredentialVaultError) as ctx:
                        vault.get("openai")
                    self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_CORRUPT")

    def test_windows_adapter_requires_windows_unless_backend_is_injected(self) -> None:
        if os.name != "nt":
            with self.assertRaises(CredentialVaultError) as ctx:
                WindowsCredentialVault()
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")

    def test_default_vault_selects_platform_backend(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Windows"):
            vault = default_credential_vault()
        if os.name == "nt":
            self.assertIsInstance(vault, WindowsCredentialVault)
            self.assertTrue(vault.persistent)
        else:
            self.assertIsInstance(vault, SessionVault)
            self.assertFalse(vault.persistent)


@unittest.skipUnless(
    os.name == "nt" and os.environ.get("OPENHANDRAIL_TEST_OS_VAULT") == "1",
    "真实 Windows 凭据管理器集成测试默认跳过（需显式设置 OPENHANDRAIL_TEST_OS_VAULT=1）",
)
class WindowsCredentialManagerIntegrationTests(unittest.TestCase):
    """Opt-in live test: writes only a random temporary entry and always removes it."""

    def test_live_roundtrip_overwrite_and_delete(self) -> None:
        vault = WindowsCredentialVault()
        provider_id = f"openrail-selftest-{uuid.uuid4().hex[:12]}"
        secret_one = f"sk-selftest-{uuid.uuid4().hex}"
        secret_two = f"sk-selftest-{uuid.uuid4().hex}"
        try:
            self.assertIsNone(vault.get(provider_id))
            vault.set(provider_id, secret_one)
            self.assertEqual(vault.get(provider_id), secret_one)
            vault.set(provider_id, secret_two)
            self.assertEqual(vault.get(provider_id), secret_two)
            vault.delete(provider_id)
            self.assertIsNone(vault.get(provider_id))
            vault.delete(provider_id)
        finally:
            vault.delete(provider_id)


class MacKeychainVaultUnitTests(unittest.TestCase):
    def test_metadata_and_namespaced_target(self) -> None:
        runner = FakeKeychainRunner()
        vault = MacKeychainVault(runner=runner)
        self.assertTrue(vault.persistent)
        self.assertEqual(vault.backend_name(), "macos-keychain")
        self.assertEqual(vault.label, "macOS 钥匙串")
        self.assertNotIn(SECRET, repr(vault))

        vault.set("openai", SECRET)
        self.assertEqual(runner.items, {"OpenHandrail/provider/v1/openai": SECRET})
        self.assertEqual(vault.get("openai"), SECRET)
        self.assertIsNone(vault.get("anthropic"))
        vault.delete("openai")
        self.assertIsNone(vault.get("openai"))
        vault.delete("openai")
        self.assertEqual(runner.calls[0][0][:2], ["security", "add-generic-password"])

    def test_rejects_invalid_provider_ids_before_backend(self) -> None:
        runner = FakeKeychainRunner()
        vault = MacKeychainVault(runner=runner)
        for bad in ("", "../openai", "OpenAI", "openai key", "openai/other", "a" * 65):
            with self.subTest(provider_id=bad):
                with self.assertRaises(CredentialVaultError) as ctx:
                    vault.set(bad, SECRET)
                self.assertEqual(ctx.exception.code, "INVALID_CREDENTIAL_TARGET")
                self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(runner.calls, [])

    def test_rejects_empty_nul_and_oversized_secrets(self) -> None:
        runner = FakeKeychainRunner()
        vault = MacKeychainVault(runner=runner)
        for bad, code in (("", "INVALID_CREDENTIAL"), ("abc\x00def", "INVALID_CREDENTIAL")):
            with self.subTest(secret=repr(bad)):
                with self.assertRaises(CredentialVaultError) as ctx:
                    vault.set("openai", bad)
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(CredentialVaultError) as ctx:
            vault.set("openai", "a" * 1281)
        self.assertEqual(ctx.exception.code, "CREDENTIAL_TOO_LONG")
        self.assertEqual(runner.calls, [])

    def test_backend_failures_are_typed_and_never_leak_secret(self) -> None:
        class BrokenRunner:
            def run(self, args: list[str], *, input_text: str | None = None) -> SimpleNamespace:
                raise RuntimeError(f"backend saw {SECRET}")

        vault = MacKeychainVault(runner=BrokenRunner())
        for operation in (
            lambda: vault.get("openai"),
            lambda: vault.set("openai", SECRET),
            lambda: vault.delete("openai"),
        ):
            with self.assertRaises(CredentialVaultError) as ctx:
                operation()
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")
            self.assertEqual(ctx.exception.status, 503)
            self.assertNotIn(SECRET, ctx.exception.message)

    def test_corrupt_empty_value_is_rejected(self) -> None:
        class EmptyRunner:
            def run(self, args: list[str], *, input_text: str | None = None) -> SimpleNamespace:
                return _result(0, "\n")

        vault = MacKeychainVault(runner=EmptyRunner())
        with self.assertRaises(CredentialVaultError) as ctx:
            vault.get("openai")
        self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_CORRUPT")

    def test_requires_macos_unless_runner_is_injected(self) -> None:
        if platform.system() != "Darwin":
            with self.assertRaises(CredentialVaultError) as ctx:
                MacKeychainVault()
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")


class LinuxSecretServiceVaultUnitTests(unittest.TestCase):
    def test_metadata_and_target_attribute(self) -> None:
        runner = FakeSecretToolRunner()
        vault = LinuxSecretServiceVault(runner=runner)
        self.assertTrue(vault.persistent)
        self.assertEqual(vault.backend_name(), "linux-secret-service")
        self.assertNotIn(SECRET, repr(vault))

        vault.set("openai", SECRET)
        self.assertEqual(runner.items, {"OpenHandrail/provider/v1/openai": SECRET})
        self.assertEqual(vault.get("openai"), SECRET)
        self.assertIsNone(vault.get("anthropic"))
        vault.delete("openai")
        self.assertIsNone(vault.get("openai"))
        expected_store_call = (
            [
                "secret-tool", "store", "--label", "OpenHandrail provider API key (v1)",
                "target", "OpenHandrail/provider/v1/openai",
            ],
            SECRET,
        )
        self.assertEqual(runner.calls[0], expected_store_call)

    def test_rejects_invalid_provider_ids_before_backend(self) -> None:
        runner = FakeSecretToolRunner()
        vault = LinuxSecretServiceVault(runner=runner)
        for bad in ("", "../openai", "OpenAI", "openai key", "a" * 65):
            with self.subTest(provider_id=bad):
                with self.assertRaises(CredentialVaultError) as ctx:
                    vault.set(bad, SECRET)
                self.assertEqual(ctx.exception.code, "INVALID_CREDENTIAL_TARGET")
        self.assertEqual(runner.calls, [])

    def test_rejects_empty_nul_and_oversized_secrets(self) -> None:
        runner = FakeSecretToolRunner()
        vault = LinuxSecretServiceVault(runner=runner)
        for bad, code in (("", "INVALID_CREDENTIAL"), ("abc\x00def", "INVALID_CREDENTIAL")):
            with self.subTest(secret=repr(bad)):
                with self.assertRaises(CredentialVaultError) as ctx:
                    vault.set("openai", bad)
                self.assertEqual(ctx.exception.code, code)
        with self.assertRaises(CredentialVaultError) as ctx:
            vault.set("openai", "a" * 1281)
        self.assertEqual(ctx.exception.code, "CREDENTIAL_TOO_LONG")
        self.assertEqual(runner.calls, [])

    def test_backend_failures_are_typed_and_never_leak_secret(self) -> None:
        class BrokenRunner:
            def run(self, args: list[str], *, input_text: str | None = None) -> SimpleNamespace:
                raise RuntimeError(f"boom {SECRET}")

        vault = LinuxSecretServiceVault(runner=BrokenRunner())
        for operation in (
            lambda: vault.get("openai"),
            lambda: vault.set("openai", SECRET),
            lambda: vault.delete("openai"),
        ):
            with self.assertRaises(CredentialVaultError) as ctx:
                operation()
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")
            self.assertNotIn(SECRET, ctx.exception.message)

    def test_requires_linux_unless_runner_is_injected(self) -> None:
        if platform.system() != "Linux":
            with self.assertRaises(CredentialVaultError) as ctx:
                LinuxSecretServiceVault()
            self.assertEqual(ctx.exception.code, "CREDENTIAL_VAULT_UNAVAILABLE")


class DefaultCredentialVaultBranchTests(unittest.TestCase):
    def test_windows_branch_selects_windows_or_degrades(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Windows"):
            vault = default_credential_vault()
        if os.name == "nt":
            self.assertIsInstance(vault, WindowsCredentialVault)
        else:
            self.assertIsInstance(vault, SessionVault)
            self.assertFalse(vault.persistent)

    def test_darwin_with_keychain_selects_keychain(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Darwin"), \
                mock.patch("handrail.vault.keychain_available", return_value=True), \
                mock.patch("handrail.vault.MacKeychainVault") as mac_cls:
            sentinel = object()
            mac_cls.return_value = sentinel
            vault = default_credential_vault()
        self.assertIs(vault, sentinel)
        mac_cls.assert_called_once_with()

    def test_darwin_without_keychain_degrades_to_session(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Darwin"), \
                mock.patch("handrail.vault.keychain_available", return_value=False):
            vault = default_credential_vault()
        self.assertIsInstance(vault, SessionVault)
        self.assertFalse(vault.persistent)

    def test_darwin_constructor_failure_degrades_to_session(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Darwin"), \
                mock.patch("handrail.vault.keychain_available", return_value=True), \
                mock.patch(
                    "handrail.vault.MacKeychainVault",
                    side_effect=CredentialVaultError("库已锁定。"),
                ):
            vault = default_credential_vault()
        self.assertIsInstance(vault, SessionVault)

    def test_linux_with_secret_service_selects_backend(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Linux"), \
                mock.patch("handrail.vault.secret_service_available", return_value=True), \
                mock.patch("handrail.vault.LinuxSecretServiceVault") as linux_cls:
            sentinel = object()
            linux_cls.return_value = sentinel
            vault = default_credential_vault()
        self.assertIs(vault, sentinel)
        linux_cls.assert_called_once_with()

    def test_linux_without_secret_service_degrades_to_session(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Linux"), \
                mock.patch("handrail.vault.secret_service_available", return_value=False):
            vault = default_credential_vault()
        self.assertIsInstance(vault, SessionVault)
        self.assertFalse(vault.persistent)

    def test_unknown_platform_uses_session_memory(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="FreeBSD"):
            vault = default_credential_vault()
        self.assertIsInstance(vault, SessionVault)
        self.assertFalse(vault.persistent)

    def test_availability_probes_false_on_non_target_platforms(self) -> None:
        with mock.patch("handrail.vault.platform.system", return_value="Linux"):
            self.assertFalse(keychain_available())
        with mock.patch("handrail.vault.platform.system", return_value="Darwin"):
            self.assertFalse(secret_service_available())


class ClearApiKeyDoubleDeleteTests(unittest.TestCase):
    def test_clear_api_key_removes_session_key_and_keyring_entry(self) -> None:
        from handrail.runtime import ControlPlane

        vault = RecordingVault()
        plane = ControlPlane(Repository(":memory:"), vault=vault)
        plane.configure_provider(
            "openai",
            model="gpt-test",
            base_url="https://api.openai.com/v1",
            api_key=SECRET,
            remember_key=True,
        )
        self.assertEqual(vault.values.get("openai"), SECRET)

        plane.configure_provider("openai", clear_api_key=True)
        self.assertNotIn("openai", vault.values)
        self.assertEqual(vault.deletes, ["openai"])
        self.assertIsNone(plane._provider_state["openai"]["api_key"])
        self.assertFalse(plane._provider_state["openai"]["configured"])

        info = plane._credential_vault_info()
        self.assertTrue(info["persistent_keyring_enabled"])
        self.assertFalse(info["degraded"])
        self.assertIsNone(info["degraded_reason"])


class ProviderSettingsSecretBoundaryTests(unittest.TestCase):
    def test_api_key_is_stripped_from_sqlite_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "openhandrail.db")
            repo = Repository(db_path)
            try:
                repo.save_provider_settings(
                    {
                        "openai": {
                            "model": "gpt-test",
                            "base_url": "https://api.openai.com/v1",
                            "api_key": SECRET,
                        }
                    }
                )
                loaded = repo.load_provider_settings()
                self.assertEqual(
                    loaded["openai"],
                    {"model": "gpt-test", "base_url": "https://api.openai.com/v1"},
                )
                self.assertNotIn("api_key", loaded["openai"])

                repo.save_task(
                    {
                        "id": "task-1",
                        "created_at": "2026-12-28T00:00:00+00:00",
                        "updated_at": "2026-12-28T00:00:00+00:00",
                        "status": "completed",
                    }
                )
                exported = repo.export_task("task-1")
                self.assertNotIn(SECRET, json.dumps(exported, ensure_ascii=False))
                self.assertNotIn('"api_key"', json.dumps(exported, ensure_ascii=False))
            finally:
                repo.close()

            blob = b""
            for name in os.listdir(tmp):
                with open(os.path.join(tmp, name), "rb") as handle:
                    blob += handle.read()
            self.assertNotIn(SECRET.encode("utf-8"), blob)


if __name__ == "__main__":
    unittest.main()
