from __future__ import annotations

import os
import unittest
import uuid

from handrail.vault import (
    CredentialVaultError,
    SessionVault,
    WindowsCredentialVault,
    default_credential_vault,
)

SECRET = "sk-vault-secret-abcdef1234567890"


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


if __name__ == "__main__":
    unittest.main()
