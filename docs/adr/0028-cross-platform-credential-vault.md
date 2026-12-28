# ADR 0028：跨平台凭据安全存储（macOS Keychain / Linux Secret Service）

- 状态：Accepted
- 日期：2026-12-28
- 相关：[ADR 0004](0004-session-memory-credentials.md)（会话内存凭据）、[ADR 0006](0006-windows-credential-manager.md)（Windows 凭据管理器显式持久化）

## 背景

[ADR 0006](0006-windows-credential-manager.md) 仅为 Windows 交付了真实的系统凭据库适配器 `WindowsCredentialVault`，macOS 与 Linux 仍统一回退 `SessionVault`，并在 `system_info` 中如实报告 backend。这带来两个缺口：

1. macOS/Linux 用户每次重启 `handrail serve` 都要重新输入 API Key；
2. `CredentialVault` 端口已抽象，但平台后端缺失，能力矩阵与 `doctor` 只能显示"路线图中"。

本 ADR 在**不改变 `CredentialVault` 端口契约、不降低默认安全边界、禁止明文回退**的前提下，补齐 macOS Keychain 与 Linux Secret Service 后端，并让平台探测如实上报当前后端与降级原因。

## 决策

1. **端口不变、平台后端替换**：`CredentialVault` 的四方法契约（`get/set/delete/backend_name`）与 `persistent`/`label` 类属性零改动。新增两个纯实现替换：
   - `MacKeychainVault`：`backend_name()="macos-keychain"`、`persistent=True`，经 macOS `security` 命令行（`add-generic-password` / `find-generic-password` / `delete-generic-password`）访问登录钥匙串。
   - `LinuxSecretServiceVault`：`backend_name()="linux-secret-service"`、`persistent=True`，经 D-Bus Secret Service（优先 `secret-tool` 命令行 `store`/`lookup`/`clear`）访问。
2. **命名空间与校验对齐 Windows**：目标名统一为 `OpenHandrail/provider/v1/<provider_id>`（Provider ID 白名单校验，防任意 target）。空密钥、含空字符 `\x00`、无法编码的字符与超过 2560 字节（约 1280 个 ASCII 字符）的内容一律拒绝，错误码对齐既有实现：`INVALID_CREDENTIAL_TARGET` / `INVALID_CREDENTIAL` / `CREDENTIAL_TOO_LONG`。错误消息只含稳定错误码与中文说明，**绝不回显密钥**。
3. **子进程层可注入、可 mock**：两个后端在构造时可注入 `runner`（提供 `run(args, *, input_text=None) -> {returncode, stdout, stderr}`）。生产默认使用 `_SubprocessRunner`（`subprocess.run`，有限超时），测试注入内存 fake，因此 `import handrail.vault` 与单元测试在所有平台安全，不会触发真实 Keychain/Secret Service 调用。
4. **可用性探测**：`keychain_available()` 仅在 macOS 且 `security` 在 PATH 时返回 True；`secret_service_available()` 仅在 Linux 且 `secret-tool` 在 PATH、并存在 `DBUS_SESSION_BUS_ADDRESS` 或 `XDG_RUNTIME_DIR` 时返回 True。无 `secret-tool` 或无 D-Bus 会话即视为不可用。
5. **无后端降级会话内存**：`default_credential_vault()` 按 `platform.system()` 选择：`Windows→WindowsCredentialVault`、`Darwin→MacKeychainVault`、`Linux→LinuxSecretServiceVault`、其它或探测失败→`SessionVault`（`persistent=False`）。该函数**永不抛异常**，任何加载/构造失败都降级为 `SessionVault`，确保 `handrail serve` 不因凭据后端缺失而启动失败；系统库锁定/不可用时对应操作返回 `CREDENTIAL_VAULT_UNAVAILABLE`（503），并提示仅会话内存。
6. **显式 opt-in 与边界**：仅 `remember_key: true` 才写入系统凭据库；未勾选时密钥仅保留在服务进程内存。`clear_api_key` 同时删除会话内存密钥与系统凭据条目（双删）。保存 Provider 配置时经白名单（`model`/`base_url`）强制剥离 `api_key`，数据库/导出/响应中始终无密钥明文。
7. **如实上报**：`doctor` 与 `/api/v1/system` 的 `credential_vault` 结构在既有字段（`backend`/`label`/`default`/`persistent_keyring_enabled`/`remember_key_supported`/`note`）基础上**只追加** `degraded` 与 `degraded_reason`，便于控制台与运维如实展示当前后端与降级原因。

## 验证

- 单元测试（跨平台、标准库 `unittest`）：`tests/test_vault.py` 使用可注入 fake runner 验证命名空间、CRUD、参数/长度/NUL 校验、错误映射与不泄露密钥；`default_credential_vault()` 以 `mock.patch` 覆盖 Windows/Darwin/Linux/未知平台分支与可用性开关、无后端降级与构造失败降级；`clear_api_key` 双删；`api_key` 不进入 SQLite/导出/响应断言。
- 真机集成测试（显式 opt-in）：macOS Keychain 与 Linux Secret Service 的真实存取、覆盖、删除为 opt-in 集成用例，未纳入默认单测；未进行第三方渗透、企业密钥策略与锁屏/会话锁定场景的实测。
- 统一命令：`PYTHONPATH=src python -m unittest tests.test_vault tests.test_server -v`。

## 后果

- 正面的：macOS/Linux 用户可显式选择安全持久化 API Key，重启后仍可用；默认仍是内存；能力矩阵与 `doctor` 如实反映后端；`serve` 不会因后端缺失启动失败。
- 代价与约束：仅限当前用户与当前机器，不跨设备同步；任何能以该用户身份运行代码的进程都可能读取系统凭据库条目（系统凭据库信任模型的一部分）；`security` 在传参时会短暂出现在进程命令行，属于该 CLI 的固有特性。
- 未实现的自动回退：**禁止**用明文文件、环境变量或任何非系统凭据库的方式自动回退；无可用后端时只降级为会话内存，并在 UI/`doctor` 中显式标注"仅会话内存"。