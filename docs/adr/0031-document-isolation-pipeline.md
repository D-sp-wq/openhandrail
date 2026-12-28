# ADR 0031 文档隔离处理管线（原件只读 / 隔离子进程 / 拒宏 / 审批后另存）

状态：Preview。承接 [ADR 0025](0025-browser-office-dialogue.md) 的静态 Office 工作区，为 spec 5.6 文档无损编辑补齐隔离执行、diff 预览与审批后另存，覆盖 Office（DOCX/XLSX）、CSV/TSV 与 PDF。扩展 `src/handrail/office.py` 的静态解析边界（见 design.md §1.2.6），不改既有 `read_office`/`write_office` 纯函数契约。

## 背景

既有 `office.py` 只在内存中做 DOCX/XLSX 的静态读写：`_Tree` 在实体展开前拒绝 DTD，拒绝宏/外部链接/公式/嵌入对象，并设有解压、节点与尺寸上限。`workbench.write_file` 仅生成新的静态包，没有"读取真实原件 → 计算差异 → 审批后另存副本"的链路，也没有隔离进程与超时/超容保护，更没有 CSV/PDF。若直接在服务进程内解析任意用户原件，恶意文件（压缩炸弹、路径穿越、超大文件、宏文档）可能影响整个控制面进程。

## 决策

采用 **"原件只读 + 隔离子进程 + 拒宏 + 审批后另存"** 的文档隔离处理管线：

1. **原件只读**：`DocumentJobRunner.plan/save` 处理前后对原件计算 SHA-256 并断言不变；任何写入只落在独立的"另存副本"路径（导出目录），子进程若检测到输出路径等于原件路径一律拒绝（`DOC_SOURCE_CHANGED`）。原件字节永不被覆盖。
2. **隔离子进程**：解析与生成在独立子进程（`python -m handrail.documents _worker JOB OUT`）中执行，通过作业/结果 JSON 文件与父进程交互。父进程以**白名单环境变量**（`PATH`/`SYSTEMROOT`/`TEMP`/`PYTHONPATH` 等）构造 `env`，**剥离 API Key、Token、密码、私钥等敏感项**（匹配 `API_KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|PRIVATE_KEY|OPENAI|...`），子进程只能看到清洁环境。子进程回报其可见的敏感环境变量集合，供测试断言为空。
3. **拒宏**：宏扩展名（`.xlsm/.xltm/.xlam/.docm/.dotm/.pptm/.potm/.ppsm/.sldm`）在进入子进程前直接拒绝（`DOC_MACRO_REJECTED`）；OOXML 包内的 `vbaProject.bin/activeX/OLE/外链` 仍由 `office._Tree` 拒绝（`OFFICE_UNSAFE_CONTENT`）。
4. **限时限容**：单文件 30 秒 / 50 MB 上限。超时由父进程 `subprocess.run(timeout=...)` 强制终止并映射 `DOC_PROCESS_TIMEOUT`；超容在读取前返回 `DOC_LIMIT_EXCEEDED`。
5. **审批后另存**：`plan` 生成 `job_id` 与一次性审批令牌（`secrets.token_urlsafe`，默认 TTL 300s）；`save(job_id, approved, approval)` 必须 `approved is True` 且令牌匹配且未过期，否则 `APPROVAL_REQUIRED`。审批只在本地控制台由用户逐次完成，外发类草稿仅生成不自动发送。
6. **格式白名单扩展**：`office.py` 新增独立白名单 `_DOCUMENT_FORMATS` 与 `read_document/write_document` 分发，新增 `CsvDocument`（标准库 `csv`，编码容错 `utf-8-sig/utf-8/gb18030/latin-1`，行列/单元格上限，受限另存 UTF-8-SIG）与 `PdfDocument`（仅标准库极简文本抽取：`zlib` 解压 FlateDecode 后读取 `BT/ET` 文本块；无法抽取或加密时明确降级 `PDF_PARSE_UNAVAILABLE`）。`_MAIN` 仍仅承载 OOXML 主部件映射，`read_office/write_office` 行为不变。
7. **diff 预览**：`DocumentDiff.compute(source, target)` 输出单元格/段落级变更数量与中文摘要 `DiffSummary`，供控制台"批准另存"前预览；`plan` 返回 `{diff, job_id, macro_free, approval_token}`，`save` 返回 `{output_path}`。
8. **服务层审批令牌**：为控制集成成本，审批语义由服务层 `DocumentJobRunner` 实现（令牌 + TTL），复用与 `ControlPlane` 一致的"逐次审批、过期失效"风格，不侵入任务审批管线；如后续需与 `ControlPlane` 审批账本统一，可在保持端点契约不变的前提下替换为 `create_task` 风格。

## 影响

- 新增 `src/handrail/documents.py`（`DocumentJobRunner`、`DocumentDiff`、隔离子进程 worker）与端点 `POST /api/v1/documents/plan`、`POST /api/v1/documents/save`（实验态）；`server.py` 仅在路由层追加，不改变既有端点行为。
- `office.py` 仅**追加** `CsvDocument`/`PdfDocument`/`read_document`/`write_document`/`_DOCUMENT_FORMATS`，既有 `read_office`/`write_office` 与全部既有测试保持不变；不引入任何第三方运行时依赖。
- PDF 为只读：diff 仅基于抽取文本，另存为原件副本（无损复制），不回写文本；扫描件/加密 PDF 明确返回 `PDF_PARSE_UNAVAILABLE`，不静默假装成功。
- 内存上传（Web）临时原件在 `save` 结束或超时后清理；导出副本集中在独立临时导出目录，绝不与原件同路径。

## 验证

`tests/test_office.py` 扩展 `CsvDocument`/`PdfDocument`/`read_document` 的只读解析、编码容错、行列截断与 PDF 降级；`tests/test_documents.py` 覆盖 `DocumentDiff.compute` 计数、宏拒绝 `DOC_MACRO_REJECTED`、超容 `DOC_LIMIT_EXCEEDED`、超时 `DOC_PROCESS_TIMEOUT`、子进程剥离密钥环境断言（`sensitive_env == []`）、原件 SHA-256 不变、未审批不另存 `APPROVAL_REQUIRED`、审批后另存副本，以及 `POST /api/v1/documents/plan|save` 端点闭环。真实 Office/CSV/PDF 隔离处理与 PDF 文本抽取为 opt-in 集成用例。前端 `DocumentPanel.test.tsx` 断言 diff 预览与"批准另存"交互。