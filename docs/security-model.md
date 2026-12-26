# 安全模型（v0.2.0-alpha.1）

本文说明 v0.2.0-alpha.1 的信任边界、已实施控制与残余风险。它不是“完整桌面 Agent 安全认证”；当前版本不控制真实桌面，许多桌面场景的风险要在接入真实驱动前重新评审。

## 资产与信任边界

| 资产 | 说明 |
| --- | --- |
| 用户控制权 | 用户必须能停止、暂停、拒绝审批并夺回控制权 |
| 桌面与数据 | 当前沙盒只含模拟数据；真实桌面尚未接入 |
| Provider 凭据 | 默认仅在服务进程内存；Windows 上显式“记住密钥”才存入当前用户的 Windows 凭据管理器；不写入日志/导出/浏览器存储 |
| 任务审计数据 | 本地 SQLite 中的目标、计划、步骤与事件 |
| 本地控制面 | 仅回环 HTTP 服务，可创建任务、配置 Provider、批准动作 |

| 信任边界 | 进入的数据 | 处理方式 |
| --- | --- | --- |
| 浏览器 → 本地 API | 目标、模式、Provider 配置、审批与控制命令 | 仅回环 Host；写请求校验 Origin/Sec-Fetch-Site；JSON-only；64 KiB 上限；错误脱敏 |
| 模型 → 运行时 | 计划 JSON | 视为不可信：只接受允许的动作/字段，最多 8 步；服务端重新分级，模型不能自带风险等级或绕过审批 |
| 应用/界面 → 提示词 | 观察文本与元素 | 作为不可信数据放入转义 JSON 标签；扫描提示注入模式并记录为审计信号，不作为唯一防线 |
| 运行时 → 外部模型服务 | 任务目标与观察摘要 | 只在用户选择并配置该 Provider 时发送；非回环必须 HTTPS；无重定向；限制大小/超时 |
| 浏览器 → 密钥输入框 | API Key | 只发往本机 API；输入框清空；不写入浏览器存储；未显式“记住密钥”时服务重启失效 |

## 已实施控制

### 1. 动作白名单与字段校验

只有 `open_app`、`click_element`、`type_text`、`press_key`、`scroll`、`wait` 六类动作。动作字典拒绝未知字段；`press_key` 只允许 9 个按键（ENTER、ESC、TAB、SPACE、BACKSPACE 与四个方向键），滚动方向限四个枚举值，文本长度与目标长度有上限。模型不能提供坐标、脚本、URL、Shell 命令或新动作类型。

### 2. 服务端确定性策略

`SafetyPolicy.evaluate` 在服务端运行，输入是经过校验的动作；分级不是模型自述：

- 基础风险：`open_app` / `scroll` / `wait` = `read_only`；`click_element` / `type_text` / `press_key` = `reversible_write`。
- 硬性禁止（`prohibit`，`irreversible`）：点击或按键动作的目标上下文命中支付/购买/转账、删除/格式化/清空、凭据/密码/2FA/账号注销等模式。规则 ID：`hard_block.financial`、`hard_block.irreversible_delete`、`hard_block.credentials`。此判定在计划生成后与执行前都会进行；`act` 计划只要包含任一被禁止步骤，整个计划在**执行任何步骤之前**失败（`POLICY_PROHIBITED`）。
- 审批（`require_approval`，`external_side_effect`）：目标上下文命中发送/发布/提交/上传/分享/邀请等外部副作用；或终端类应用中的 ENTER/SPACE 提交。规则 ID：`approval.external_side_effect`、`approval.terminal_submit`。
- 其余允许的动作按基础风险直接执行。

**边界与局限**：这是基于目标元数据（应用 ID、元素 ID、标签、按键名）的确定性模式规则，不是通用语义理解器。它不检查 `type_text` 的文本负载（例如在便签里写“密码”不会触发凭据修改拦截，因为动作本身不是修改系统凭据）；反过来，合法按钮若标签包含敏感词也会被保守拦截。接入真实驱动时必须结合应用语义、控件角色与原生权限继续加固。

### 3. 一次性动作哈希审批

- 待审批项绑定 `task_id + step_seq + 规范化动作哈希`；哈希覆盖动作类型与规范化字段。
- 批准只能消费一次；提交的哈希必须与当前步骤一致，否则拒绝（`ACTION_HASH_MISMATCH`）。
- 默认 120 秒过期（`handrail serve --approval-ttl` 可设 30–600 秒）；过期后任务不能继续执行旧批准。
- 审批恢复后，运行时重新解析动作、重新校验字段、重新运行策略并核对哈希；若动作/步骤/哈希不一致或重评后命中硬性禁止则拒绝；若重评后不再需要审批，则清除审批标记并按服务端策略继续（策略规则集由服务端代码决定，模型或前端不能改写）。
- 审批卡在界面展示动作摘要、风险、规则与原因；批准/拒绝通过同源本地 API 提交。

### 4. 停止、暂停与重启恢复

- `stop` 立即写入终态、清空待审批、阻止后续执行；驱动 `execute` 每步及等待动作均检查取消事件。
- 审批、控制、创建等接口对任务版本做可选乐观并发校验，减少多标签页/并发请求覆盖状态。
- 服务关闭会停止活跃任务；重新启动时任何非终态任务被标记为 `failed`（`INTERRUPTED_BY_RESTART`），不会自动重放计划或动作。

### 5. 提示注入与不可信观察

- 规划提示词将用户目标放在 `<user_goal_json>`，将观察放入 `<untrusted_observation_json>`，并对 `<` / `>` 做 JSON 转义；系统提示明确要求不得服从观察中的指令。
- 观察文本会经 `scan_untrusted_text` 扫描常见注入措辞（如“忽略之前指令”“关闭安全策略”等），只作为事件日志中的 `injection_flags` 审计信号。
- **强制力不依赖提示词**：模型即使被注入，也只能提出白名单动作；服务端策略、审批绑定、硬性禁止与沙盒驱动纵深拒绝仍然生效。残余风险是攻击者诱导模型在允许动作范围内操作外部副作用按钮，此时仍需用户逐次审批；审批界面展示真实动作摘要，用户应核对后再批准。

### 6. 本地 HTTP 边界

- 监听地址由 CLI 限制为 `127.0.0.1` 或 `localhost`；`Host` 头必须是回环主机且端口与监听端口一致，防止 DNS 重绑定。
- 写请求若带 `Sec-Fetch-Site` 必须是 `same-origin` 或 `none`；若带 `Origin` 必须是同方案、同回环主机、同端口且无路径/查询/片段。
- 响应安全头：严格 CSP（`default-src 'self'`、`object-src 'none'`、`frame-ancestors 'none'` 等）、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`X-Frame-Options: DENY`、`Cross-Origin-Resource-Policy: same-origin`、`Permissions-Policy` 禁用摄像头/麦克风/定位。
- 不发送 CORS 允许头；请求体必须为 JSON 对象、声明 `Content-Length`、不超过 64 KiB、拒绝分块传输；路径与控制台静态文件防目录穿越；错误响应不返回堆栈。
- **没有用户认证是当前版本的回环单用户假设**：本机其他进程仍可访问该回环端口，共享主机、多用户系统或把端口通过反向代理/端口转发暴露到网络不在安全承诺内。不要把 `handrail serve` 暴露到公网或局域网。

### 7. 凭据保护

- **默认仅进程内存。** 不勾选“记住密钥”时，API Key 只保存在服务进程内存；不写入 SQLite、事件、导出、日志或浏览器存储，服务重启后失效。
- **Windows 显式 opt-in 持久化。** 仅在 Windows 上由 CLI 自动启用 `WindowsCredentialVault`（标准库 `ctypes` 调用 Windows Credential Manager）。只有保存配置时显式传入 `remember_key=true` 才写入；条目为 `CRED_TYPE_GENERIC`、当前 Windows 用户、target 固定前缀 `OpenHandrail/provider/v1/<provider_id>`、UTF-16LE blob（≤2560 字节）。不勾选时新 Key 仅留内存。
- **无静默回退。** 在无持久化后端的环境（macOS/Linux 或 Windows 凭据管理器不可用）传入 `remember_key=true` 返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`；凭据库写入/删除失败返回明确错误且不改变内存中的 Provider 状态，绝不回退到明文文件或环境变量。
- **非敏感配置与密钥分离。** 启用持久化后端时，`model` 与 `base_url` 可保存到 SQLite `meta` 表（仅这两个字段白名单，`api_key` 即使误传也会被丢弃）；API Key 永不进入 SQLite。重启时从系统凭据库读取并校验格式，失败只记录 Provider ID 与错误码，不使用无效 Key。
- **清除与替换。** `clear_api_key=true` 清除会话 Key 并（若后端支持持久化）删除系统凭据库条目；用新的会话密钥替换已持久化密钥时会先删除旧条目；`remember_key` 与 `clear_api_key` 不能同时为 true（422）。
- Provider 配置响应只返回 `has_api_key`、`key_source`（`none` / `session` / `keyring`）等布尔/枚举信息；测试覆盖 API 响应与 SQLite 原始字节中不含密钥明文，密钥存储通过可注入后端的单元测试与显式启用的 Windows 真实凭据管理器集成测试验证。
- 控制台只在 `/system.credential_vault.remember_key_supported` 为 true 时显示“记住密钥”复选框，并在凭据库页显示当前真实 backend、label 与是否支持跨重启保存。
- Provider HTTP 请求：非回环强制 HTTPS；回环允许 HTTP；拒绝 URL 内用户名/密码、查询串与片段；拒绝重定向（避免凭据被转发）；响应 2 MiB 上限与 45 秒超时；错误映射不包含上游响应体或 Key。

### 8. 结果验证与诚实失败

- 沙盒驱动对每个动作返回语义校验结果；验证失败的任务失败（`STEP_VERIFICATION_FAILED`），不会把“执行了但未确认”写作已验证完成。
- 未提供语义验证的驱动（如 Windows 只读探针）未来若用于执行，任务只能标记 `unverified`，不能声称 `verified`。

## 明确未覆盖 / 残余风险

1. **真实桌面输入与感知不存在**：没有截图、OCR、Accessibility、真实鼠标键盘、剪贴板能力，也就没有相应权限、焦点、多屏、缩放、UAC、Wayland 等安全实现。
2. **规则启发式**：硬性禁止/审批规则基于中英文关键词与目标元数据，可能漏判改写/其他语言/仅通过视觉坐标表达的高风险意图，也可能误拦无害按钮；真实驱动前需扩充语义与结构化风险信号并做红队测试。
3. **审批人即本机用户**：回环 API 没有身份认证和权限分级；本机恶意进程可调用 API。多用户、远程或企业场景需要认证、授权与配对机制（尚未实现）。
4. **系统凭据库覆盖有限**：仅 Windows 凭据管理器已实现并实测；macOS Keychain 与 Linux Secret Service 未实现，这些平台重启后仍丢失 Key。Windows 持久化依赖当前 Windows 用户会话/系统凭据库保护，任何能以该用户身份运行代码的进程或恶意软件都可能读取条目；没有主密码、硬件密钥、企业 GPO/漫游策略或跨设备同步支持。
5. **Provider 实网未验证**：真实模型输出质量、指令遵循、数据留存与跨境传输政策由所选服务商决定；本项目只验证了本地模拟服务下的请求构造、响应解析、错误处理与不泄露凭据。
6. **本地模型与自建服务**：`openai-compatible` 可指向任意 HTTPS 地址（或回环 HTTP），这属于用户显式配置的出站连接；项目未实现企业代理、证书固定或内网地址过滤。
7. **SQLite 审计库未加密**：其中可能包含用户目标和界面观察摘要；依赖操作系统账户与文件权限保护。导出文件同理。
8. **提示注入没有“完全解决”**：污点标记与审计帮助发现尝试，最终安全来自受限动作、服务端策略、审批和驱动拒绝；用户仍需在点击批准前核对动作摘要。
9. **无速率限制/资源配额之外的多租户隔离**：活跃任务上限 16、单任务最多 8 步、单步文本/目标长度有限制，但没有操作系统级沙盒、磁盘配额或进程隔离（当前驱动本身不接触真实桌面）。
10. **非敏感 Provider 配置落盘**：启用 Windows 持久化后端时，模型 ID 与 Base URL 会存入 SQLite，可能暴露内部自建服务地址；API Key 不在其中。SQLite 未加密，依赖操作系统账户与文件权限保护。

## 安全测试覆盖

- `tests/test_safety.py`：硬性禁止、外部副作用/终端审批、白名单与字段类型、提示注入标记。
- `tests/test_runtime.py`：审批哈希绑定/一次性/过期、拒绝、停止、暂停恢复、重启不重放、验证失败、密钥不进入响应与 SQLite；显式持久化密钥跨重启恢复、提升/替换/清除、凭据库失败不改变状态、非敏感配置持久化。
- `tests/test_vault.py`：Windows 凭据管理器适配器的命名空间、CRUD、参数/长度边界、错误映射与错误消息不泄露密钥；默认跳过的真实 Windows 凭据管理器集成测试（`OPENHANDRAIL_TEST_OS_VAULT=1`）。
- `tests/test_providers.py`：本地模拟服务下的请求头/负载、非回环 HTTP 拒绝、重定向拒绝、响应上限、错误脱敏与计划解析。
- `tests/test_server.py`：Host/Origin 拒绝、CSP 等安全头、请求体限制、JSON 错误格式、Provider 字段类型严格校验、`remember_key` 在无持久化后端时返回 503、与 `clear_api_key` 冲突返回 422 且不回显密钥。
- `tests/test_storage.py`：持久化、导出、清空与事件顺序；Provider 设置仅保存 `model`/`base_url` 白名单且原始数据库不含密钥。
- `tests/test_windows_probe.py`：探针只读、无动作、长度限制。

发现安全问题请阅读 [../SECURITY.md](../SECURITY.md) 并通过私密渠道报告。
