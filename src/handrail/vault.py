"""Credential storage port.

v0.1 keeps provider keys in process memory only. No persistence adapter is
shipped yet; OS keychain integration is roadmap work. Keys are never written to
SQLite, JSON settings, exports, logs, or browser storage.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from .domain import AppError


class CredentialVault(ABC):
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
    """In-memory only. Useful for tests and the default v0.1 mode."""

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


class PersistentCredentialVault(CredentialVault):
    """Reserved port for future OS keychain integration (not implemented)."""

    def __init__(self) -> None:
        raise AppError(
            "CREDENTIAL_VAULT_UNAVAILABLE",
            "v0.1 仅支持当前服务会话内存；系统钥匙串持久化尚未实现。",
            status=503,
        )

    def get(self, provider_id: str) -> str | None:  # pragma: no cover - constructor raises
        raise NotImplementedError

    def set(self, provider_id: str, secret: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def delete(self, provider_id: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def backend_name(self) -> str:  # pragma: no cover
        return "unavailable"
