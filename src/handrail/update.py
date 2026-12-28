"""自动更新验签与校验（标准库实现，供构建与桌面壳共用，见 ADR 0033）。

更新包只能从受信通道拉取（来源 URL 白名单），安装前必须同时通过两道检查：

1. **校验和（SHA-256）比对**——证明包体与维护者发布的一致、未被篡改/损坏；
2. **清单签名（HMAC-SHA256）验签**——证明包体确由持有签名密钥的维护者签发。

任一失败即拒绝安装并保留当前版本，返回结构化结果、绝不抛出异常：

- 验签失败 → ``UPDATE_SIGNATURE_INVALID``；
- 校验和不符 → ``UPDATE_CHECKSUM_MISMATCH``；
- 来源不在白名单 → ``UPDATE_SOURCE_UNTRUSTED``。

更新检查本身不阻塞主流程：``check_for_update`` 在内部吞掉任何异常并返回降级的
结构化结果，调用方据此决定是否提示，绝不影响正在运行的任务。
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from pathlib import Path

UPDATE_OK = "UPDATE_OK"
UPDATE_CHECKSUM_MISMATCH = "UPDATE_CHECKSUM_MISMATCH"
UPDATE_SIGNATURE_INVALID = "UPDATE_SIGNATURE_INVALID"
UPDATE_SOURCE_UNTRUSTED = "UPDATE_SOURCE_UNTRUSTED"
UPDATE_PACKAGE_MISSING = "UPDATE_PACKAGE_MISSING"
UPDATE_CHECK_FAILED = "UPDATE_CHECK_FAILED"

_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class UpdateVerificationResult:
    """更新包验签/校验的结构化结果（``ok`` 为真才允许安装）。"""

    ok: bool
    code: str
    message: str
    checksum_ok: bool = False
    signature_ok: bool = False

    def __bool__(self) -> bool:
        return self.ok

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "code": self.code,
            "message": self.message,
            "checksum_ok": self.checksum_ok,
            "signature_ok": self.signature_ok,
        }


def _read_signature(signature) -> str | None:
    """把签名参数归一化为十六进制字符串：Path/bytes 读内容，str 既可能是路径也可能是值。"""

    if signature is None:
        return None
    if isinstance(signature, (bytes, bytearray)):
        return bytes(signature).decode("ascii", "ignore").strip() or None
    if isinstance(signature, Path):
        try:
            return signature.read_text(encoding="ascii").strip() or None
        except OSError:
            return None
    if isinstance(signature, str):
        candidate = Path(signature)
        try:
            if candidate.is_file():
                return candidate.read_text(encoding="ascii").strip() or None
        except OSError:
            pass
        return signature.strip() or None
    return None


class UpdateVerifier:
    """校验更新包来源、校验和与清单签名；失败一律拒绝安装、保留当前版本。"""

    def __init__(self, *, signing_key: bytes | None = None, trusted_sources: tuple[str, ...] = ()):
        self.signing_key = signing_key
        self.trusted_sources = tuple(source.strip().lower().rstrip("/") for source in trusted_sources)

    # ---------------------------------------------------------------- 来源白名单
    def is_trusted_source(self, source: str | None) -> bool:
        if not source or not self.trusted_sources:
            return False
        normalized = source.strip().lower().rstrip("/")
        return any(
            normalized == allowed or normalized.startswith(allowed + "/")
            for allowed in self.trusted_sources
        )

    # ---------------------------------------------------------------- 校验和 / 签名
    def compute_checksum(self, package) -> str:
        digest = hashlib.sha256()
        with Path(package).open("rb") as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def compute_signature(self, package) -> str | None:
        if not self.signing_key:
            return None
        digest = hmac.new(self.signing_key, digestmod=hashlib.sha256)
        with Path(package).open("rb") as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                digest.update(chunk)
        return digest.hexdigest()

    # ---------------------------------------------------------------- 校验主逻辑
    def verify(self, package, checksum: str, signature, *, source: str | None = None) -> UpdateVerificationResult:
        if source is not None and not self.is_trusted_source(source):
            return UpdateVerificationResult(
                False, UPDATE_SOURCE_UNTRUSTED,
                f"更新来源不在受信白名单，已拒绝安装并保留当前版本。",
            )
        path = Path(package)
        if not path.is_file():
            return UpdateVerificationResult(
                False, UPDATE_PACKAGE_MISSING, "更新包不存在，已拒绝安装并保留当前版本。")

        actual = self.compute_checksum(path)
        expected = (checksum or "").strip().lower()
        if not expected or not hmac.compare_digest(actual, expected):
            return UpdateVerificationResult(
                False, UPDATE_CHECKSUM_MISMATCH,
                "校验和不符，更新包可能被篡改或损坏，已拒绝安装并保留当前版本。",
            )

        provided = _read_signature(signature)
        if not provided or not self.signing_key:
            return UpdateVerificationResult(
                False, UPDATE_SIGNATURE_INVALID,
                "更新包缺少有效签名或未配置验签密钥，已拒绝安装并保留当前版本。",
                checksum_ok=True,
            )
        expected_signature = self.compute_signature(path)
        if not expected_signature or not hmac.compare_digest(expected_signature, provided.lower()):
            return UpdateVerificationResult(
                False, UPDATE_SIGNATURE_INVALID,
                "验签失败，更新包签名无效，已拒绝安装并保留当前版本。",
                checksum_ok=True,
            )
        return UpdateVerificationResult(
            True, UPDATE_OK, "校验和与签名均通过，允许安装更新。", checksum_ok=True, signature_ok=True)

    # ---------------------------------------------------------------- 非阻塞检查
    def check_for_update(self, package, checksum: str, signature, *,
                         source: str | None = None) -> UpdateVerificationResult:
        """供壳/后台调用：任何异常都静默降级为结构化结果，绝不抛出、不阻塞主流程。"""

        try:
            return self.verify(package, checksum, signature, source=source)
        except Exception:  # noqa: BLE001 - 更新检查失败不得影响主流程
            return UpdateVerificationResult(
                False, UPDATE_CHECK_FAILED, "更新检查失败，已静默降级并保留当前版本。")