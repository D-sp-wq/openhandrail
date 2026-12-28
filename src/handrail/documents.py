"""隔离的本地文档处理管线：只读原件、隔离子进程、拒宏、限时限容、审批后另存副本。

设计要点（详见 docs/adr/0031-document-isolation-pipeline.md）：
* 原件只读：处理前后对原件做 SHA-256 断言，任何写入只落在另存副本路径。
* 隔离子进程：解析/生成在独立子进程中执行，环境变量经白名单剥离 API Key 等敏感项。
* 拒宏：宏扩展名（.xlsm/.docm/.pptm 等）在进入子进程前直接拒绝（DOC_MACRO_REJECTED）。
* 限时限容：单文件 30 秒 / 50 MB 上限（DOC_PROCESS_TIMEOUT / DOC_LIMIT_EXCEEDED）。
* 审批后另存：未带有效审批令牌的 save 返回 APPROVAL_REQUIRED，绝不覆盖原件。

本模块仅依赖标准库与 handrail.office，不引入任何第三方运行时依赖。
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import office
from .domain import AppError, new_id

DOC_PROCESS_TIMEOUT = 30.0
DOC_MAX_BYTES = 50 * 1024 * 1024
DOC_APPROVAL_TTL_SECONDS = 300.0
DOC_MAX_ROWS = office.MAX_ROWS
DOC_MAX_COLS = office.MAX_COLS

_MACRO_SUFFIXES = frozenset({
    "xlsm", "xltm", "xlam", "docm", "dotm", "pptm", "potm", "ppsm", "sldm",
})
_SENSITIVE_ENV = re.compile(
    r"(API[_-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|PRIVATE[_-]?KEY|"
    r"ACCESS[_-]?KEY|OPENAI|ANTHROPIC|PROVIDER[_-]?KEY)",
    re.I,
)
_SAFE_ENV_KEYS = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "LANG",
    "LC_ALL", "LC_CTYPE", "PYTHONPATH", "PYTHONHOME", "PYTHONIOENCODING",
    "PYTHONUTF8", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
})


def _macro_rejected(suffix: str) -> AppError:
    return AppError(
        "DOC_MACRO_REJECTED",
        f"检测到启用宏的文档（.{suffix}），出于安全考虑已拒绝处理。"
        "请另存为不含宏的格式后重试。",
        status=422,
    )


def _limit_exceeded(limit: int) -> AppError:
    return AppError(
        "DOC_LIMIT_EXCEEDED",
        f"文档超过单文件 {limit // (1024 * 1024)} MB 处理上限。",
        status=413,
    )


def _process_timeout(seconds: float) -> AppError:
    return AppError(
        "DOC_PROCESS_TIMEOUT",
        f"文档处理超过 {int(seconds)} 秒上限，已终止并保留原件。",
        status=504,
    )


def _approval_required(message: str = "另存副本需要用户逐次审批。") -> AppError:
    return AppError("APPROVAL_REQUIRED", message, status=403)


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _suffix_of(filename: str) -> str:
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    _, dot, ext = name.rpartition(".")
    return ext.lower() if dot else ""


def _reject_macro(filename: str) -> str:
    suffix = _suffix_of(filename)
    if suffix in _MACRO_SUFFIXES:
        raise _macro_rejected(suffix)
    if not suffix:
        raise office._unsupported("无法识别文档扩展名，请提供 DOCX、XLSX、CSV、TSV 或 PDF 文件。")
    return suffix


def _safe_env() -> dict[str, str]:
    """白名单构造子进程环境，剔除 API Key 等敏感变量，并保留可导入 handrail 的路径。"""
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key in _SAFE_ENV_KEYS or key.upper() in {item.upper() for item in _SAFE_ENV_KEYS}:
            env[key] = value
    src_root = str(Path(__file__).resolve().parents[1])
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join([src_root] + ([existing] if existing else []))
    return env


def _apply_edits(model: dict, edits: dict | None) -> dict:
    result = {
        "title": model.get("title", ""),
        "text": model.get("text", ""),
        "rows": model.get("rows", []),
    }
    if isinstance(edits, dict):
        if isinstance(edits.get("title"), str):
            result["title"] = edits["title"]
        if isinstance(edits.get("text"), str):
            result["text"] = edits["text"]
        if isinstance(edits.get("rows"), list):
            result["rows"] = edits["rows"]
    return result


def _cell(value) -> str:
    if isinstance(value, str):
        return value
    return "" if value is None else str(value)


class DocumentDiff:
    """比较两份结构化文档模型，输出单元格/段落级变更数量与摘要。"""

    @staticmethod
    def compute(source: dict, target: dict) -> dict:
        src_rows = source.get("rows") or []
        tgt_rows = target.get("rows") or []
        width = max([len(row) for row in (*src_rows, *tgt_rows)] + [0])
        cells_changed = 0
        max_rows = max(len(src_rows), len(tgt_rows))
        for index in range(max_rows):
            src_row = src_rows[index] if index < len(src_rows) else []
            tgt_row = tgt_rows[index] if index < len(tgt_rows) else []
            for col in range(width):
                left = _cell(src_row[col]) if col < len(src_row) else ""
                right = _cell(tgt_row[col]) if col < len(tgt_row) else ""
                if left != right:
                    cells_changed += 1

        src_paras = (source.get("text") or "").split("\n")
        tgt_paras = (target.get("text") or "").split("\n")
        paragraphs_changed = 0
        for index in range(max(len(src_paras), len(tgt_paras))):
            left = src_paras[index] if index < len(src_paras) else ""
            right = tgt_paras[index] if index < len(tgt_paras) else ""
            if left != right:
                paragraphs_changed += 1

        rows_added = max(0, len(tgt_rows) - len(src_rows))
        rows_removed = max(0, len(src_rows) - len(tgt_rows))
        title_changed = (source.get("title") or "") != (target.get("title") or "")
        if cells_changed or paragraphs_changed or rows_added or rows_removed or title_changed:
            summary = (
                f"单元格变更 {cells_changed} 处，段落变更 {paragraphs_changed} 处，"
                f"新增 {rows_added} 行，删除 {rows_removed} 行"
                + ("，标题已修改。" if title_changed else "。")
            )
        else:
            summary = "未检测到内容变更。"
        return {
            "cells_changed": cells_changed,
            "paragraphs_changed": paragraphs_changed,
            "rows_added": rows_added,
            "rows_removed": rows_removed,
            "title_changed": title_changed,
            "summary": summary,
        }


class DocumentJobRunner:
    """文档处理作业：plan 生成只读 diff 与审批令牌，save 在审批后另存副本。"""

    def __init__(
        self,
        *,
        timeout: float = DOC_PROCESS_TIMEOUT,
        max_bytes: int = DOC_MAX_BYTES,
        ttl_seconds: float = DOC_APPROVAL_TTL_SECONDS,
    ) -> None:
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self.ttl_seconds = float(ttl_seconds)
        self._jobs: dict[str, dict] = {}
        self._export_dir: Path | None = None
        self.last_worker_sensitive_env: list[str] = []

    # ------------------------------------------------------------------ public
    def plan(self, source, edits: dict | None = None) -> dict:
        path, filename, cleanup = self._materialize_source(source)
        try:
            suffix = _reject_macro(filename)
            if not path.is_file():
                raise AppError("DOC_SOURCE_NOT_FOUND", "找不到待处理的原件。", status=404)
            size = path.stat().st_size
            if size > self.max_bytes:
                raise _limit_exceeded(self.max_bytes)
            sha_before = _sha256(path)
            report = self._run({"action": "plan", "source_path": str(path), "filename": filename,
                                "format": suffix, "edits": edits or {}})
            if _sha256(path) != sha_before:
                raise AppError("DOC_SOURCE_CHANGED", "原件在处理过程中被修改，已中止。", status=409)
            self.last_worker_sensitive_env = list(report.get("sensitive_env", []))
            job_id = new_id("docjob")
            token = secrets.token_urlsafe(24)
            self._jobs[job_id] = {
                "source_path": str(path),
                "filename": filename,
                "format": suffix,
                "edits": edits or {},
                "sha256": sha_before,
                "token": token,
                "created": time.monotonic(),
                "cleanup": cleanup,
            }
            cleanup = None  # 所有权移交作业记录
            return {
                "job_id": job_id,
                "diff": report["diff"],
                "macro_free": True,
                "approval_token": token,
            }
        finally:
            if cleanup is not None:
                try:
                    Path(cleanup).unlink()
                except OSError:
                    pass

    def save(self, job_id: str, approved: bool = False, *, approval: str | None = None) -> str:
        record = self._jobs.get(job_id)
        if record is None:
            raise _approval_required("未找到待审批的文档作业，请先分析变更。")
        if (approved is not True or not isinstance(approval, str)
                or not secrets.compare_digest(approval, record["token"])):
            raise _approval_required()
        if time.monotonic() - record["created"] > self.ttl_seconds:
            self._drop(job_id)
            raise _approval_required("审批已过期，请重新分析变更。")

        path = Path(record["source_path"])
        if not path.is_file():
            self._drop(job_id)
            raise AppError("DOC_SOURCE_CHANGED", "原件已不存在，请重新分析。", status=409)
        if _sha256(path) != record["sha256"]:
            self._drop(job_id)
            raise AppError(
                "DOC_SOURCE_CHANGED", "原件在审批前已变更，请重新分析后再另存。", status=409
            )

        output = self._unique_output(record["filename"])
        report = self._run({"action": "save", "source_path": str(path), "filename": record["filename"],
                            "format": record["format"], "edits": record["edits"],
                            "output_path": str(output)})
        if _sha256(path) != record["sha256"]:
            try:
                output.unlink()
            except OSError:
                pass
            self._drop(job_id)
            raise AppError(
                "DOC_SOURCE_CHANGED", "原件在处理过程中被修改，已中止并保留原件。", status=409
            )
        self.last_worker_sensitive_env = list(report.get("sensitive_env", []))
        self._drop(job_id)
        return str(output)

    def plan_from_body(self, body: dict) -> dict:
        """从 HTTP 请求体构造 plan：支持 source_path（桌面）或 data（Web base64）两种来源。"""
        if not isinstance(body, dict):
            raise AppError("DOC_INVALID_SOURCE", "请提供合法的 JSON 请求体。", status=422)
        source: dict = {}
        source_path = body.get("source_path")
        data = body.get("data")
        if source_path is not None:
            if not isinstance(source_path, str) or not source_path.strip():
                raise AppError("DOC_INVALID_SOURCE", "source_path 必须是非空字符串。", status=422)
            source["path"] = source_path
        elif data is not None:
            if not isinstance(data, str) or not data:
                raise AppError("DOC_INVALID_SOURCE", "data 必须是非空 base64 字符串。", status=422)
            source["data"] = data
        else:
            raise AppError("DOC_INVALID_SOURCE", "请提供 source_path 或 data。", status=422)
        filename = body.get("filename")
        if filename is not None:
            if not isinstance(filename, str) or not filename:
                raise AppError("DOC_INVALID_SOURCE", "filename 必须是非空字符串。", status=422)
            source["filename"] = filename
        edits = body.get("edits")
        if edits is not None and not isinstance(edits, dict):
            raise AppError("DOC_INVALID_EDITS", "edits 必须是对象。", status=422)
        return self.plan(source, edits)

    def close(self) -> None:
        for job_id in list(self._jobs):
            self._drop(job_id)
        if self._export_dir is not None:
            shutil.rmtree(self._export_dir, ignore_errors=True)
            self._export_dir = None

    # ----------------------------------------------------------------- helpers
    def _materialize_source(self, source) -> tuple[Path, str, Path | None]:
        if isinstance(source, (str, os.PathLike)):
            path = Path(source)
            return path, path.name, None
        if isinstance(source, dict):
            filename = source.get("filename")
            if filename is not None and not isinstance(filename, str):
                raise AppError("DOC_INVALID_SOURCE", "filename 必须是字符串。", status=422)
            if source.get("path"):
                if not isinstance(source["path"], str):
                    raise AppError("DOC_INVALID_SOURCE", "source_path 必须是字符串。", status=422)
                path = Path(source["path"])
                return path, filename or path.name, None
            raw = source.get("data")
            if isinstance(raw, str) and raw:
                if not filename:
                    raise AppError("DOC_INVALID_SOURCE", "内存上传需要提供 filename。", status=422)
                try:
                    payload = base64.b64decode(raw, validate=True)
                except ValueError as exc:
                    raise AppError("DOC_INVALID_SOURCE", "无法解码文件内容。", status=422) from exc
                if len(payload) > self.max_bytes:
                    raise _limit_exceeded(self.max_bytes)
                suffix = _suffix_of(filename)
                temp_suffix = ("." + suffix) if suffix else ".bin"
                handle = tempfile.NamedTemporaryFile(
                    prefix="handrail-doc-src-", suffix=temp_suffix, delete=False
                )
                handle.write(payload)
                handle.close()
                return Path(handle.name), filename, Path(handle.name)
        raise AppError("DOC_INVALID_SOURCE", "请提供原件路径或内存文件内容。", status=422)

    def _export_directory(self) -> Path:
        if self._export_dir is None:
            self._export_dir = Path(tempfile.mkdtemp(prefix="handrail-doc-exports-"))
        return self._export_dir

    def _unique_output(self, filename: str) -> Path:
        stem, dot, ext = filename.rpartition(".")
        base = (stem if dot else filename) or "document"
        suffix = ("." + ext) if dot else ""
        directory = self._export_directory()
        candidate = directory / f"{base}.edited{suffix}"
        counter = 1
        while candidate.exists():
            candidate = directory / f"{base}.edited-{counter}{suffix}"
            counter += 1
        return candidate

    def _drop(self, job_id: str) -> None:
        record = self._jobs.pop(job_id, None)
        if record and record.get("cleanup"):
            try:
                Path(record["cleanup"]).unlink()
            except OSError:
                pass

    def _run(self, job: dict) -> dict:
        workdir = Path(tempfile.mkdtemp(prefix="handrail-doc-job-"))
        try:
            job_file = workdir / "job.json"
            out_file = workdir / "result.json"
            job_file.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
            try:
                subprocess.run(
                    [sys.executable, "-m", "handrail.documents", "_worker", str(job_file), str(out_file)],
                    env=_safe_env(),
                    timeout=self.timeout,
                    capture_output=True,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise _process_timeout(self.timeout) from None
            if not out_file.is_file():
                raise AppError("DOC_PROCESS_FAILED", "文档处理子进程未返回结果。", status=500)
            result = json.loads(out_file.read_text(encoding="utf-8"))
            if "error" in result:
                error = result["error"]
                raise AppError(
                    error.get("code", "DOC_PROCESS_FAILED"),
                    error.get("message", "文档处理失败。"),
                    status=int(error.get("status", 500)),
                )
            return result
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 隔离子进程工作入口：python -m handrail.documents _worker JOB OUT
# ---------------------------------------------------------------------------

def _do_work(job: dict) -> dict:
    source = Path(job["source_path"])
    filename = job.get("filename") or source.name
    fmt = job.get("format") or _suffix_of(filename)
    data = source.read_bytes()
    model = office.read_document(data, filename)
    sensitive = sorted(key for key in os.environ if _SENSITIVE_ENV.search(key))

    if job.get("action") == "save":
        target = _apply_edits(model, job.get("edits"))
        if fmt == "pdf":
            payload = data  # PDF 只读：受限另存即无损复制原件
        else:
            payload = office.write_document(fmt, target)
        output = Path(job["output_path"])
        if output.resolve() == source.resolve():
            raise AppError("DOC_SOURCE_CHANGED", "拒绝覆盖原件。", status=409)
        output.write_bytes(payload)
        return {
            "output_path": str(output),
            "written": len(payload),
            "source_sha256": _sha256(source),
            "sensitive_env": sensitive,
        }

    target = _apply_edits(model, job.get("edits")) if job.get("edits") else model
    return {
        "diff": DocumentDiff.compute(model, target),
        "macro_free": True,
        "source_sha256": _sha256(source),
        "sensitive_env": sensitive,
    }


def _worker_entry(job_path: str, out_path: str) -> None:
    try:
        job = json.loads(Path(job_path).read_text(encoding="utf-8"))
        result = _do_work(job)
    except AppError as exc:
        result = {"error": {"code": exc.code, "message": exc.message, "status": exc.status}}
    except Exception:  # pragma: no cover - defensive containment in child
        result = {"error": {"code": "DOC_PROCESS_FAILED", "message": "文档处理失败。", "status": 500}}
    Path(out_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def _main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) >= 3 and args[0] == "_worker":
        _worker_entry(args[1], args[2])
        return 0
    sys.stderr.write("usage: python -m handrail.documents _worker JOB OUT\n")
    return 2


if __name__ == "__main__":  # pragma: no cover - module entry for isolation worker
    raise SystemExit(_main())