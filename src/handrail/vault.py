"""Credential storage ports and adapters.

API keys are never written to SQLite, JSON settings, exports, logs, or browser
storage. v0.1 shipped only ``SessionVault`` (process memory). The optional
``WindowsCredentialVault`` adapter stores explicitly remembered keys in the
current Windows user's Credential Manager (generic credential, local machine
persistence). Other operating systems keep the session-memory fallback until
their backends have been implemented and verified.
"""

from __future__ import annotations

import ctypes
import os
import re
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


def default_credential_vault() -> CredentialVault:
    """Select the verified persistent backend when available, else memory."""

    if os.name == "nt":
        try:
            return WindowsCredentialVault()
        except CredentialVaultError:
            pass
    return SessionVault()
