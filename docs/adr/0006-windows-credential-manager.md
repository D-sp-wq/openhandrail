# ADR 0006：Windows 凭据管理器显式持久化 API Key

- 状态：Accepted
- 日期：2026-12-26
- 取代/修订：[ADR 0004](0004-session-memory-credentials.md) 在 Windows 平台上的“仅内存”部分；`SessionVault` 仍是默认回退与测试后端。

## 背景

v0.1 将 API Key 仅保存在服务进程内存，`remember_key: true` 一律返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`。这避免了明文落盘与虚假的钥匙串支持，但用户每次重启 `handrail serve` 都要重新输入密钥。v0.2 的第一个增量是在不引入第三方运行时依赖、不降低默认安全边界的前提下，交付一个真实可验证的系统凭据库适配器。

## 决策

1. **先交付并实测 Windows**：新增 `WindowsCredentialVault`，通过 Python 标准库 `ctypes` 调用 `advapi32` 的 `CredWriteW` / `CredReadW` / `CredDeleteW` / `CredFree`，不新增运行时依赖。macOS Keychain 与 Linux Secret Service 尚未实现，继续使用 `SessionVault`，并在 `system_info` 中如实报告 backend。
2. **显式 opt-in**：保存配置时只有 `remember_key: true` 才写入系统凭据库；未勾选时密钥仅保留在服务进程内存。`remember_key: true` 但后端不支持持久化时继续返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`，绝不静默改为内存或明文文件。
3. **存储边界**：
   - 类型：`CRED_TYPE_GENERIC`；持久性：`CRED_PERSIST_LOCAL_MACHINE`（当前 Windows 用户凭据库）。
   - TargetName：`OpenHandrail/provider/v1/<provider_id>`（Provider ID 白名单校验，防止任意 target）。
   - Blob：UTF-16LE，拒绝空值、NUL 与超过 2560 字节上限的内容（超过约 1280 个 ASCII 字符时提示改短或仅会话保存）。
   - 错误只返回稳定错误码/Windows 错误码，不包含密钥；日志不记录密钥。
4. **非敏感配置单独持久化**：启用持久化后端时，将 `model` 与 `base_url` 写入 SQLite `meta` 表的 `provider_settings.v1`；`Repository.save_provider_settings` 显式只接受这两个字段，即使调用方误传 `api_key` 也会丢弃。数据库始终不包含 Key 明文。
5. **状态转换**：
   - 启动时若后端持久化，读取非敏感配置并用白名单校验；随后逐个 Provider 从系统凭据库读取密钥并校验格式，恢复 `key_source = "keyring"` 与 `configured`。读取/格式失败只记录 Provider ID 与错误码，不崩溃、不使用无效 Key。
   - 新 Key 带 `remember_key=true` → 校验配置后写入系统凭据库，再更新内存状态；写入失败时状态保持不变。
   - 新 Key 不带 `remember_key` 会替换为会话密钥；若此前保存过系统凭据，先删除旧条目。删除失败则报错且不声称替换成功。
   - 已有会话 Key 可再次保存并勾选 `remember_key=true`（输入框留空）提升为系统凭据库保存；已有 `keyring` Key 在修改模型/Base URL 且留空时会继续保留。
   - `clear_api_key=true` 删除会话 Key，并在持久化后端存在时删除系统凭据条目；`remember_key` 与 `clear_api_key` 同时为 true 返回 422。
6. **默认依赖注入**：`ControlPlane(repo)` 默认仍使用 `SessionVault`（保证测试隔离与嵌入式调用的最小权限）；CLI `handrail serve` / `doctor` 使用 `default_credential_vault()`，在 Windows 上自动选择 `WindowsCredentialVault`，其他平台或加载失败时回退 `SessionVault`。
7. **UI/API 如实声明**：`/api/v1/system.credential_vault` 返回 `backend`、`label`、`persistent_keyring_enabled`、`remember_key_supported`、`note`；控制台仅当 `remember_key_supported` 为 true 时显示“记住密钥”复选框与对应说明，Key 来源徽标显示“当前会话”或“系统凭据库”。

## 验证

- 单元测试（跨平台）：`tests/test_vault.py` 使用可注入 fake 后端验证命名空间、CRUD、参数/长度校验、错误映射与不泄露密钥；`tests/test_runtime.py` 验证跨重启恢复、提升/替换/清除、写入/删除失败不改变状态、持久化配置仅含非敏感字段。
- Windows 实机集成测试（显式 opt-in）：`OPENHANDRAIL_TEST_OS_VAULT=1 python -m unittest tests.test_vault.WindowsCredentialManagerIntegrationTests` 写入随机临时条目、覆盖、读取、删除并确认不存在；另执行过 ControlPlane + 临时 SQLite + 真实 Windows 凭据管理器的保存/重启恢复/清除端到端验证。测试不打印密钥，失败时清理临时条目。
- 未进行第三方渗透测试、企业 GPO/漫游配置兼容性测试、Windows ARM32 测试。

## 后果

- 正面的：Windows 用户可以显式选择安全持久化 API Key，重启后仍可用；默认仍是内存；能力矩阵与 UI 如实反映后端。
- 代价与约束：仅限当前 Windows 用户与当前机器，不跨设备同步；任何能以该用户身份运行代码的进程/恶意软件都可能调用凭据管理器读取条目，这是系统凭据库信任模型的一部分；没有主密码、硬件密钥或企业密钥策略。
- macOS/Linux 适配器必须按本 ADR 的边界另行实现并验证（Issue #5 跟踪），不得用明文文件或环境变量自动回退。
