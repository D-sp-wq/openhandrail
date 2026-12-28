"""Credential storage ports and adapters.

API keys are never written to SQLite, JSON settings, exports, logs, or browser
storage. v0.1 shipped only ``SessionVault`` (process memory). Optional
persistent adapters store explicitly remembered keys in the platform keyring:

- ``WindowsCredentialVault`` — the current Windows user's Credential Manager
  (generic credential, local machine persistence) via ``ctypes``/advapi32.
- ``MacKeychainVault`` — the macOS login Keychain via the ``security`` CLI.
- ``LinuxSecretServiceVault`` — the Secret Service (D-Bus) via ``secret-tool``.

When no verified backend is available the port falls back to ``SessionVault``
and never silently writes a plaintext file. ``ADR 0028`` records the decision.
"""

from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import subprocess
from abc import ABC, abstractmethod
from typing import Any

from .domain import AppError

_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_CRED_BLOB_MAX_BYTES = 5 * 512
_ERROR_NOT_FOUND = 1168
_TARGET_PREFIX = "OpenHandrail/provider/v1/"
_USERNAME = "OpenHandrail"
_COMMENT = "OpenHandrail provider API key (v1)"


class CredentialVaultError(AppError):
    """Typed credential-storage failure that never contains the secret."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "CREDENTIAL_VAULT_UNAVAILABLE",
        status: int = 503,
    ) -> None:
        super().__init__(code, message, status=status)


class CredentialVault(ABC):
    persistent: bool = False
    label: str = "当前服务进程内存"

    @abstractmethod
    def get(self, provider_id: str) -> str | None:
        raise NotImplementedError

    @abstractmethod
    def set(self, provider_id: str, secret: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def delete(self, provider_id: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def backend_name(self) -> str:
        raise NotImplementedError


class SessionVault(CredentialVault):
    """In-memory only. Default fallback and test backend."""

    persistent = False
    label = "当前服务进程内存"

    def __init__(self) -> None:
        self._secrets: dict[str, str] = {}

    def get(self, provider_id: str) -> str | None:
        return self._secrets.get(provider_id)

    def set(self, provider_id: str, secret: str) -> None:
        self._secrets[provider_id] = secret

    def delete(self, provider_id: str) -> None:
        self._secrets.pop(provider_id, None)

    def backend_name(self) -> str:
        return "session-memory"

    def __repr__(self) -> str:
        return f"SessionVault(providers={len(self._secrets)})"


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", ctypes.c_uint32),
        ("dwHighDateTime", ctypes.c_uint32),
    ]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TargetName", ctypes.c_wchar_p),
        ("Comment", ctypes.c_wchar_p),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", ctypes.c_uint32),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", ctypes.c_uint32),
        ("AttributeCount", ctypes.c_uint32),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p),
        ("UserName", ctypes.c_wchar_p),
    ]


_PCREDENTIALW = ctypes.POINTER(_CREDENTIALW)
_PPCREDENTIALW = ctypes.POINTER(_PCREDENTIALW)


class _WinCredentialApi:
    """Thin ctypes wrapper over advapi32 Credential Manager APIs."""

    def __init__(self) -> None:
        win_dll = getattr(ctypes, "WinDLL", None)
        if os.name != "nt" or win_dll is None:
            raise CredentialVaultError("Windows 凭据管理器仅在 Windows 上可用。")
        try:
            advapi32 = win_dll("advapi32", use_last_error=True)
        except (OSError, AttributeError) as exc:
            raise CredentialVaultError("无法加载 Windows 凭据管理器组件。") from exc
        advapi32.CredReadW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            _PPCREDENTIALW,
        ]
        advapi32.CredReadW.restype = ctypes.c_int
        advapi32.CredWriteW.argtypes = [_PCREDENTIALW, ctypes.c_uint32]
        advapi32.CredWriteW.restype = ctypes.c_int
        advapi32.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        advapi32.CredDeleteW.restype = ctypes.c_int
        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        advapi32.CredFree.restype = None
        self._advapi32 = advapi32

    def read(self, target: str) -> str | None:
        credential = _PCREDENTIALW()
        ok = self._advapi32.CredReadW(
            target, _CRED_TYPE_GENERIC, 0, ctypes.byref(credential)
        )
        if not ok:
            error = int(ctypes.get_last_error())
            if error == _ERROR_NOT_FOUND:
                return None
            raise CredentialVaultError(
                f"无法读取 Windows 凭据管理器（错误码 {error}）。"
            )
        try:
            item = credential.contents
            size = int(item.CredentialBlobSize)
            if (
                size <= 0
                or size > _CRED_BLOB_MAX_BYTES
                or size % 2 != 0
                or not item.CredentialBlob
            ):
                raise CredentialVaultError(
                    "系统凭据库中的条目格式无效。", code="CREDENTIAL_VAULT_CORRUPT"
                )
            raw = ctypes.string_at(item.CredentialBlob, size)
        finally:
            self._advapi32.CredFree(ctypes.cast(credential, ctypes.c_void_p))
        try:
            secret = raw.decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise CredentialVaultError(
                "系统凭据库中的条目编码无效。", code="CREDENTIAL_VAULT_CORRUPT"
            ) from exc
        if not secret:
            raise CredentialVaultError(
                "系统凭据库中的条目为空。", code="CREDENTIAL_VAULT_CORRUPT"
            )
        return secret

    def write(self, target: str, secret: str) -> None:
        blob = secret.encode("utf-16-le")
        blob_buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        target_buffer = ctypes.create_unicode_buffer(target)
        comment_buffer = ctypes.create_unicode_buffer(_COMMENT)
        user_buffer = ctypes.create_unicode_buffer(_USERNAME)
        credential = _CREDENTIALW()
        credential.Flags = 0
        credential.Type = _CRED_TYPE_GENERIC
        credential.TargetName = ctypes.cast(target_buffer, ctypes.c_wchar_p)
        credential.Comment = ctypes.cast(comment_buffer, ctypes.c_wchar_p)
        credential.CredentialBlobSize = len(blob)
        credential.CredentialBlob = ctypes.cast(blob_buffer, ctypes.POINTER(ctypes.c_ubyte))
        credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
        credential.UserName = ctypes.cast(user_buffer, ctypes.c_wchar_p)
        ok = self._advapi32.CredWriteW(ctypes.byref(credential), 0)
        if not ok:
            error = int(ctypes.get_last_error())
            raise CredentialVaultError(
                f"无法写入 Windows 凭据管理器（错误码 {error}）。"
            )

    def delete(self, target: str) -> None:
        ok = self._advapi32.CredDeleteW(target, _CRED_TYPE_GENERIC, 0)
        if not ok:
            error = int(ctypes.get_last_error())
            if error == _ERROR_NOT_FOUND:
                return
            raise CredentialVaultError(
                f"无法从 Windows 凭据管理器删除密钥（错误码 {error}）。"
            )


class WindowsCredentialVault(CredentialVault):
    """Current-user Windows Credential Manager adapter.

    Keys are stored as generic credentials under
    ``OpenHandrail/provider/v1/<provider_id>`` with per-user Windows
    protection. ``remember_key`` must be explicitly requested by the user.
    """

    persistent = True
    label = "Windows 凭据管理器"

    def __init__(self, api: Any | None = None) -> None:
        if api is not None:
            self._api = api
        else:
            if os.name != "nt":
                raise CredentialVaultError("Windows 凭据管理器仅在 Windows 上可用。")
            self._api = _WinCredentialApi()

    def backend_name(self) -> str:
        return "windows-credential-manager"

    def _target(self, provider_id: str) -> str:
        if not isinstance(provider_id, str) or not _PROVIDER_ID_RE.fullmatch(provider_id):
            raise CredentialVaultError(
                "Provider 标识不适用于系统凭据库。",
                code="INVALID_CREDENTIAL_TARGET",
                status=400,
            )
        return f"{_TARGET_PREFIX}{provider_id}"

    def get(self, provider_id: str) -> str | None:
        target = self._target(provider_id)
        try:
            value = self._api.read(target)
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法读取系统凭据库。") from exc
        if value is None:
            return None
        if not isinstance(value, str) or not value:
            raise CredentialVaultError(
                "系统凭据库返回了无效的密钥格式。", code="CREDENTIAL_VAULT_CORRUPT"
            )
        return value

    def set(self, provider_id: str, secret: str) -> None:
        target = self._target(provider_id)
        if not isinstance(secret, str) or not secret:
            raise CredentialVaultError(
                "凭据不能为空。", code="INVALID_CREDENTIAL", status=400
            )
        if "\x00" in secret:
            raise CredentialVaultError(
                "凭据不能包含空字符。", code="INVALID_CREDENTIAL", status=400
            )
        try:
            encoded = secret.encode("utf-16-le")
        except UnicodeEncodeError as exc:
            raise CredentialVaultError(
                "凭据包含无法编码的字符。", code="INVALID_CREDENTIAL", status=400
            ) from exc
        if len(encoded) > _CRED_BLOB_MAX_BYTES:
            raise CredentialVaultError(
                "密钥超过 Windows 凭据管理器 2560 字节上限（最多约 1280 个 ASCII 字符）；"
                "请使用更短的密钥，或仅保存在本次会话。",
                code="CREDENTIAL_TOO_LONG",
                status=400,
            )
        try:
            self._api.write(target, secret)
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法写入系统凭据库。") from exc

    def delete(self, provider_id: str) -> None:
        target = self._target(provider_id)
        try:
            self._api.delete(target)
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法删除系统凭据库中的密钥。") from exc

    def __repr__(self) -> str:
        return "WindowsCredentialVault()"


def keychain_available() -> bool:
    """True only when running on macOS with the ``security`` CLI on PATH."""

    if platform.system() != "Darwin":
        return False
    return shutil.which("security") is not None


def secret_service_available() -> bool:
    """True only when a Linux Secret Service backend can be reached.

    Requires the ``secret-tool`` CLI plus a resolvable D-Bus session bus. Any
    missing piece means the backend is not available and the caller falls back
    to session memory (``persistent=False``).
    """

    if platform.system() != "Linux":
        return False
    if shutil.which("secret-tool") is None:
        return False
    if not (os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("XDG_RUNTIME_DIR")):
        return False
    return True


def _validate_provider_target(provider_id: str) -> str:
    """Validate a provider id and return its namespaced credential target."""

    if not isinstance(provider_id, str) or not _PROVIDER_ID_RE.fullmatch(provider_id):
        raise CredentialVaultError(
            "Provider 标识不适用于系统凭据库。",
            code="INVALID_CREDENTIAL_TARGET",
            status=400,
        )
    return f"{_TARGET_PREFIX}{provider_id}"


def _validate_secret(secret: str) -> None:
    """Reject empty, NUL-bearing, unencodable or oversize secrets."""

    if not isinstance(secret, str) or not secret:
        raise CredentialVaultError(
            "凭据不能为空。", code="INVALID_CREDENTIAL", status=400
        )
    if "\x00" in secret:
        raise CredentialVaultError(
            "凭据不能包含空字符。", code="INVALID_CREDENTIAL", status=400
        )
    try:
        encoded = secret.encode("utf-16-le")
    except UnicodeEncodeError as exc:
        raise CredentialVaultError(
            "凭据包含无法编码的字符。", code="INVALID_CREDENTIAL", status=400
        ) from exc
    if len(encoded) > _CRED_BLOB_MAX_BYTES:
        raise CredentialVaultError(
            "密钥超过系统凭据库 2560 字节上限（最多约 1280 个 ASCII 字符）；"
            "请使用更短的密钥，或仅保存在本次会话。",
            code="CREDENTIAL_TOO_LONG",
            status=400,
        )


class _CommandResult:
    """Normalized result of one CLI invocation."""

    __slots__ = ("returncode", "stdout", "stderr")

    def __init__(self, returncode: int, stdout: str, stderr: str) -> None:
        self.returncode = int(returncode)
        self.stdout = stdout or ""
        self.stderr = stderr or ""


class _SubprocessRunner:
    """Thin subprocess wrapper; injectable so tests never touch a real keyring."""

    def __init__(self, timeout: float = 20.0) -> None:
        self._timeout = float(timeout)

    def run(self, args: list[str], *, input_text: str | None = None) -> _CommandResult:
        try:
            proc = subprocess.run(
                args,
                input=input_text,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise CredentialVaultError("未找到系统凭据命令行工具。") from exc
        except subprocess.TimeoutExpired as exc:
            raise CredentialVaultError("系统凭据命令行工具响应超时。") from exc
        except OSError as exc:
            raise CredentialVaultError("无法调用系统凭据命令行工具。") from exc
        return _CommandResult(proc.returncode, proc.stdout, proc.stderr)


class MacKeychainVault(CredentialVault):
    """macOS login Keychain adapter backed by the ``security`` CLI.

    Keys are stored as generic passwords under
    ``OpenHandrail/provider/v1/<provider_id>`` with the account
    ``OpenHandrail``. ``remember_key`` must be explicitly requested by the user.
    """

    persistent = True
    label = "macOS 钥匙串"

    _NOT_FOUND_CODES = frozenset({44})  # errSecItemNotFound

    def __init__(self, runner: Any | None = None) -> None:
        if runner is not None:
            self._runner = runner
        else:
            if platform.system() != "Darwin":
                raise CredentialVaultError("macOS 钥匙串仅在 macOS 上可用。")
            if not keychain_available():
                raise CredentialVaultError(
                    "未检测到可用的 macOS 钥匙串（security 命令不可用）。"
                )
            self._runner = _SubprocessRunner()

    def backend_name(self) -> str:
        return "macos-keychain"

    def _target(self, provider_id: str) -> str:
        return _validate_provider_target(provider_id)

    def get(self, provider_id: str) -> str | None:
        target = self._target(provider_id)
        try:
            result = self._runner.run(
                ["security", "find-generic-password", "-a", _USERNAME, "-s", target, "-w"]
            )
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法读取 macOS 钥匙串。") from exc
        if result.returncode != 0:
            if result.returncode in self._NOT_FOUND_CODES:
                return None
            raise CredentialVaultError("无法读取 macOS 钥匙串。")
        value = result.stdout[:-1] if result.stdout.endswith("\n") else result.stdout
        if not value:
            raise CredentialVaultError(
                "macOS 钥匙串返回了无效的密钥格式。", code="CREDENTIAL_VAULT_CORRUPT"
            )
        return value

    def set(self, provider_id: str, secret: str) -> None:
        target = self._target(provider_id)
        _validate_secret(secret)
        try:
            result = self._runner.run(
                ["security", "add-generic-password", "-a", _USERNAME, "-s", target, "-w", secret, "-U"]
            )
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法写入 macOS 钥匙串。") from exc
        if result.returncode != 0:
            raise CredentialVaultError("无法写入 macOS 钥匙串。")

    def delete(self, provider_id: str) -> None:
        target = self._target(provider_id)
        try:
            result = self._runner.run(
                ["security", "delete-generic-password", "-a", _USERNAME, "-s", target]
            )
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法删除 macOS 钥匙串中的密钥。") from exc
        if result.returncode != 0 and result.returncode not in self._NOT_FOUND_CODES:
            raise CredentialVaultError("无法删除 macOS 钥匙串中的密钥。")

    def __repr__(self) -> str:
        return "MacKeychainVault()"


class LinuxSecretServiceVault(CredentialVault):
    """Linux Secret Service (D-Bus) adapter backed by the ``secret-tool`` CLI.

    Keys are stored under the attribute ``target=OpenHandrail/provider/v1/<provider_id>``.
    ``remember_key`` must be explicitly requested by the user. When no
    ``secret-tool`` or D-Bus session is reachable the constructor raises
    ``CREDENTIAL_VAULT_UNAVAILABLE`` so callers never silently fall back to disk.
    """

    persistent = True
    label = "Linux Secret Service（D-Bus）"

    def __init__(self, runner: Any | None = None) -> None:
        if runner is not None:
            self._runner = runner
        else:
            if platform.system() != "Linux":
                raise CredentialVaultError("Linux Secret Service 仅在 Linux 上可用。")
            if not secret_service_available():
                raise CredentialVaultError(
                    "未检测到可用的 Linux Secret Service（secret-tool 或 D-Bus 会话不可用）。"
                )
            self._runner = _SubprocessRunner()

    def backend_name(self) -> str:
        return "linux-secret-service"

    def _target(self, provider_id: str) -> str:
        return _validate_provider_target(provider_id)

    def get(self, provider_id: str) -> str | None:
        target = self._target(provider_id)
        try:
            result = self._runner.run(["secret-tool", "lookup", "target", target])
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法读取 Linux Secret Service。") from exc
        if result.returncode != 0:
            if result.returncode == 1 and not result.stdout.strip():
                return None
            raise CredentialVaultError("无法读取 Linux Secret Service。")
        value = result.stdout[:-1] if result.stdout.endswith("\n") else result.stdout
        if not value:
            raise CredentialVaultError(
                "Linux Secret Service 返回了无效的密钥格式。",
                code="CREDENTIAL_VAULT_CORRUPT",
            )
        return value

    def set(self, provider_id: str, secret: str) -> None:
        target = self._target(provider_id)
        _validate_secret(secret)
        try:
            result = self._runner.run(
                ["secret-tool", "store", "--label", _COMMENT, "target", target],
                input_text=secret,
            )
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法写入 Linux Secret Service。") from exc
        if result.returncode != 0:
            raise CredentialVaultError("无法写入 Linux Secret Service。")

    def delete(self, provider_id: str) -> None:
        target = self._target(provider_id)
        try:
            result = self._runner.run(["secret-tool", "clear", "target", target])
        except AppError:
            raise
        except Exception as exc:
            raise CredentialVaultError("无法删除 Linux Secret Service 中的密钥。") from exc
        if result.returncode != 0:
            raise CredentialVaultError("无法删除 Linux Secret Service 中的密钥。")

    def __repr__(self) -> str:
        return "LinuxSecretServiceVault()"


def default_credential_vault() -> CredentialVault:
    """Select the verified persistent backend when available, else memory.

    Never raises: a missing/unavailable platform keyring degrades to
    ``SessionVault`` (``persistent=False``) so ``handrail serve`` still starts.
    """

    system = platform.system()
    if system == "Windows":
        try:
            return WindowsCredentialVault()
        except CredentialVaultError:
            return SessionVault()
    if system == "Darwin":
        try:
            if keychain_available():
                return MacKeychainVault()
        except CredentialVaultError:
            pass
        return SessionVault()
    if system == "Linux":
        try:
            if secret_service_available():
                return LinuxSecretServiceVault()
        except CredentialVaultError:
            pass
        return SessionVault()
    return SessionVault()
