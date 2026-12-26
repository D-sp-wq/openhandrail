# ADR 0004：v0.1 凭据只保留在服务进程内存

- 状态：Accepted（Windows 持久化部分已由 [ADR 0006](0006-windows-credential-manager.md) 修订；SessionVault 仍为默认回退）
- 日期：2026-12-26

## 背景

立项书长期要求把 API Key 存入 OS Keychain / Credential Manager / Secret Service。但当前 v0.1 依赖为空，也没有在 Windows/macOS/Linux 上实际验证钥匙串后端、锁定/权限失败路径与降级行为。仅增加一个依赖并按“调用即成功”展示，会在未安装/后端不可用或静默降级时制造虚假的安全感。

## 决策

- v0.1 的 `SessionVault` 与 `ControlPlane` 只把 Provider Key 保存在当前服务进程内存；重启后必须重新输入。
- 不提供“记住密钥”的 UI 开关、不写入 SQLite/JSON/浏览器存储/导出/日志。
- API 的 `remember_key` 字段保留为显式拒绝：为 true 时返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`，避免客户端误以为已持久化；`clear_api_key` 清除内存密钥并将需要 Key 的 Provider 标为未配置。
- 删除未验证的 `keyring` 可选依赖与 `--remember-keys` 开关；`PersistentCredentialVault` 只是占位端口，构造即抛出明确错误（当前运行时不使用）。
- 系统钥匙串持久化列为 v0.2 路线图工作，必须补齐真实后端适配、权限/锁定/删除错误处理、无后端降级策略、自动化或可复现手动证据、UI/API 状态声明后再启用。

## 后果

- 正面的：不存在明文 Key 落盘或“假钥匙串”；密钥不进入响应与数据库由测试验证。
- 代价：用户体验上每次重启服务都要重新输入 Key；只能在当前进程生命周期内执行任务。
- 后端集成时不得将 Key 写回配置文件作为降级；如果无法使用系统凭据库，应保持会话内存模式并清晰告知用户。
