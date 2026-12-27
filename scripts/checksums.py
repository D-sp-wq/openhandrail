#!/usr/bin/env python3
"""为 Release 附件生成 / 校验 SHA256 清单（标准库实现，跨平台）。

背景：当前没有代码签名（Windows）/ 公证（macOS）的安装包，发布附件的
完整性靠 SHA256 清单兜底：维护者在发布时生成 `SHA256SUMS` 随附件一起
上传，用户下载后校验，确认文件未被篡改或损坏。校验和不能替代签名，
只能证明「与维护者发布的文件一致」。

用法：
    # 生成（维护者）：把附件路径列在后面，清单写到当前目录 SHA256SUMS
    python scripts/checksums.py generate dist/openhandrail-0.3.0.zip
    python scripts/checksums.py generate --output SHA256SUMS file1 file2

    # 校验（用户）：在附件所在目录运行
    python scripts/checksums.py verify SHA256SUMS

清单格式与 GNU coreutils `sha256sum` 兼容（``<hex>  <文件名>``），
也可以用系统命令交叉校验：``sha256sum -c SHA256SUMS``（Linux）、
``shasum -a 256 -c SHA256SUMS``（macOS）、
``Get-FileHash <文件> -Algorithm SHA256``（Windows PowerShell）。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

_CHUNK = 1024 * 1024


def _report(message: str, *, error: bool = False) -> None:
    stream = sys.stderr if error else sys.stdout
    try:
        print(message, file=stream)
    except UnicodeEncodeError:
        # Windows 重定向输出可能使用 cp1252。只转义无法显示的字符，不改清单或全局编码。
        encoding = stream.encoding or "ascii"
        print(message.encode(encoding, "backslashreplace").decode(encoding), file=stream)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate(files: list[Path], output: Path) -> int:
    lines: list[str] = []
    for file in files:
        if not file.is_file():
            _report(f"错误：文件不存在：{file}", error=True)
            return 2
        # 清单只记文件名，方便用户在附件目录直接校验。
        lines.append(f"{sha256_of(file)}  {file.name}")
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _report(f"已写入 {output}（{len(lines)} 个文件）")
    for line in lines:
        _report(line)
    return 0


def verify(manifest: Path) -> int:
    if not manifest.is_file():
        _report(f"错误：清单不存在：{manifest}", error=True)
        return 2
    base = manifest.resolve().parent
    failures = 0
    checked = 0
    for raw in manifest.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            _report(f"无法解析的行：{raw}", error=True)
            failures += 1
            continue
        expected, name = parts[0].lower(), parts[1].lstrip("*").strip()
        target = base / name
        checked += 1
        if not target.is_file():
            _report(f"{name}: 缺失")
            failures += 1
        elif sha256_of(target) == expected:
            _report(f"{name}: OK")
        else:
            _report(f"{name}: 校验失败（文件与发布版本不一致，不要运行）")
            failures += 1
    if checked == 0:
        _report("错误：清单里没有可校验的条目。", error=True)
        return 2
    if failures:
        _report(f"校验未通过：{failures}/{checked} 个文件有问题。", error=True)
        return 1
    _report(f"全部 {checked} 个文件校验通过。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 / 校验 Release 附件的 SHA256 清单")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="为附件生成 SHA256SUMS 清单")
    gen.add_argument("files", nargs="+", type=Path, help="要纳入清单的附件文件")
    gen.add_argument("--output", type=Path, default=Path("SHA256SUMS"), help="清单输出路径（默认 ./SHA256SUMS）")

    ver = sub.add_parser("verify", help="按清单校验当前目录的附件")
    ver.add_argument("manifest", type=Path, help="SHA256SUMS 清单路径")

    args = parser.parse_args(argv)
    if args.command == "generate":
        return generate(args.files, args.output)
    return verify(args.manifest)


if __name__ == "__main__":
    raise SystemExit(main())
