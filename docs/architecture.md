# 架构（v0.4.0-beta.1）

本文描述 v0.4 Beta 预览架构。默认驱动为确定性沙盒。Windows 受控输入默认关闭，全局紧急停止热键默认开启。

[Electron 桌面壳](adr/0020-native-desktop-shell.md) 在 `apps/desktop/shell` 中实现。主进程管理单实例、托盘、置顶窗口和本地服务。服务默认为沙盒，Windows 可按 [ADR 0021](adr/0021-capsule-input-guide-revision.md) 授权真实桌面。高亮矩形由服务单向送至主进程，渲染器无权指定位置。胶囊与完整控制台共享同一个回环源，沿用 Python 的任务、审批与停止接口。浏览器悬浮模式仍可独立运行。

[ADR 0022](adr/0022-capsule-visual-planning.md) 扩展 Windows 胶囊。主进程解析窗口别名并分别确认桌面和视觉权限。服务把窗口绑定交给 `CapsuleInputDriver`，截图助手与输入驱动共用窗口检查。胶囊提交视觉目标时携带用户确认的模型配置版本，服务只发送当前窗口的画面和控件上下文。规划结果经过动作类型、可见目标与策略校验。执行模式复用审批预览接口，批准后本地复核画面，驱动只接受本次计划的一个动作。本地指令路径不调用截图助手或外部模型。

工作区还包括 [Windows 便携启动器、Expo 手机端与 Go 网关](MOBILE.md)。局域网网关默认关闭，单独监听 HTTPS，只接受签名的手机消息。每个手机任务使用独立沙盒。控制台仍在本机回环地址提供设备管理和任务审计。

## 设计目标与当前取舍

1. **安全强制点在服务端**：模型输出被视为不可信计划；动作字段校验、风险分级、审批绑定、停止与审计都在 `ControlPlane` / `SafetyPolicy` 内完成。
2. **先能在无风险环境完整演示闭环**：默认驱动仍是确定性沙盒（5 个模拟应用），覆盖观察、规划、策略、审批、执行与语义验证；Windows 另有只读探针、UIA 只读观察预览，以及需显式启用的受控输入预览（默认关闭）。
3. **模型可替换但能力显式化**：Provider 目录声明是否支持图像输入、流式输出、结构化计划与本地运行；当前所有适配器都是文本结构化规划，不能据此宣传“视觉桌面 Agent”。
4. **本地优先与最小暴露面**：本地 HTTP API 只监听回环地址；无遥测；桌面密钥默认保留在进程内存，可显式保存到 Windows 凭据库。
5. **诚实报告结果**：没有经过驱动状态验证的动作不会被汇总为 `verified`；服务重启时中断任务标记为失败且不重放。

## 代码结构

```text
src/handrail/
├─ domain.py            动作/计划/任务/事件的类型、白名单与规范化动作哈希
├─ safety.py            确定性策略引擎、硬性禁止规则、提示词封装与注入扫描
├─ providers.py         Provider 目录、能力声明、5 类适配器与演示 Provider、加固 HTTP 传输
├─ vault.py             CredentialVault 端口、WindowsCredentialVault、SessionVault（回退）
├─ runtime.py           ControlPlane：任务线程、规划、审批、暂停/继续/停止与显式恢复
├─ checkpoints.py       观察和前缀摘要、后续计划预算与重复动作检查
├─ storage.py           SQLite Repository：任务、步骤、事件、导出
├─ server.py            回环 HTTP API、Host/Origin 校验、安全响应头、静态控制台
├─ voice.py             可选 Vosk 模型与内存 PCM 转写，识别结果只返回浏览器草稿
├─ cli.py               `handrail serve` / `handrail doctor`
├─ hotkey.py            Windows 全局紧急停止热键（RegisterHotKey 独立线程消息循环，只停不启；probe 探针）
└─ drivers/
   ├─ base.py           DesktopDriver 端口
   ├─ sandbox.py        确定性内存沙盒（5 个模拟应用）
   ├─ windows_probe.py  Windows 只读探针（屏幕尺寸与前台窗口元数据）
   ├─ windows_uia.py    Windows UIA 只读观察器（ctypes 直调 UIAutomationCore，仅读控件树；单次观察 3 秒超时）
   ├─ windows_uia_driver.py  `windows-uia` 只读驱动适配器（actions=()，execute 拒绝）
   ├─ windows_input.py  Windows SendInput 原语与纯函数（元素身份/指纹解析、边界/前台/编码/可用性校验）
   ├─ windows_input_driver.py  `windows-input` 受控输入预览驱动（显式启用；type_text 只读 ValuePattern 读回校验，按需授权启动、焦点检查和等待计时）
   ├─ macos_probe.py / macos_ax.py / macos_ax_driver.py  `macos-probe`、`macos-ax` 只读驱动（CoreGraphics 窗口元数据、AXUIElement 只读控件树、TCC 权限报告；ADR 0023，未真机实测）
   ├─ linux_probe.py / linux_atspi.py / linux_atspi_driver.py  `linux-probe`、`linux-atspi` 只读驱动（会话/显示探针、AT-SPI2 只读控件树；ADR 0023，未真机实测）
   └─ a11y_tree.py      macOS/Linux 共享只读树形状化（深度/数量上限、密码掩码不下钻、无名容器过滤、超时守护）
apps/console/           React 19 + TypeScript + Tailwind CSS 4 + Vite 控制台
tests/                  Python 标准库 unittest 测试（策略、Provider、运行时、存储、服务端、探针、UIA 观察、受控输入）；可用 pytest 运行
docs/                   架构、安全模型、路线图、ADR 与截图
```

## 运行时数据流

```mermaid
flowchart LR
    UI["React 控制台"] -->|"同源 JSON / 仅 127.0.0.1"| API["server.py"]
    API --> CP["ControlPlane"]
    CP -->|"observe"| DRV["DesktopDriver\n(Sandbox / 只读探针 / UIA 观察 / 受控输入 Preview)"]
    DRV -->|"Observation（不可信内容）"| CP
    CP -->|"受限提示词"| PRV["ModelProvider"]
    PRV -->|"JSON 计划（最多 8 步）"| CP
    CP -->|"字段校验 + 本地策略判定"| SAFE["SafetyPolicy"]
    SAFE -->|"allow / require_approval / prohibit"| CP
    CP -->|"逐次审批事件"| UI
    UI -->|"decision + step_seq + action_hash"| CP
    CP -->|"execute(action, stop_event)"| DRV
    DRV -->|"observe_after / 目标身份与验证结果"| CP
    CP -->|"已验证前缀 + 新观察 + 剩余预算"| PRV
    CP -->|"任务 / 步骤 / 事件"| DB["SQLite Repository"]
    CP -->|"显式记住密钥（仅持久后端）"| VAULT["CredentialVault\n(Windows Credential Manager / SessionVault)"]
```

任务工作线程由 `ControlPlane` 管理，共享驱动同一时间只执行一个任务（`_exec_lock`）；活跃任务上限为 16。线程在步骤边界检查停止/暂停请求与审批状态，驱动 `execute` 也接收 `cancel_event`。另有一个独立的热键监听线程（`hotkey.py`）：Windows 上 `handrail serve` 默认注册 `Ctrl+Alt+Shift+Escape`，收到 `WM_HOTKEY` 后调用 `ControlPlane.emergency_stop()`，先给所有活跃会话 `stop_event.set()` 再落库停止任务（只停不启，见 [ADR 0009](adr/0009-emergency-stop-hotkey.md)）。

## 步骤间观察与规划

每个已派发动作后重新观察，包括最后一步。`bind_plan` 固定当前段的窗口和元素快照，普通观察不重置旧编号。动作后身份校验失败时保留 `action.completed` 的送达事实，写入 `observation.failed`，步骤 `done + unverified`，任务失败，不更新检查点。复核通过后记录 `observation.checked` 和 `checkpoint.saved`。

`open_app` 后还有动作，或段尾指定 `replan=true` 时，运行时保留已执行前缀，丢弃原后缀。仅当前缀全部验证通过，才把新观察和 `state.progress.completed / remaining_steps` 发给 Provider。新段重新做全段策略预检，索引从 `current_step` 开始，写入 `plan.replanned`。单段 ≤8 步、长任务总预算 32 步，预算包含之前的段，每步落检查点（ADR 0014）。首次计划与后续计划都受服务端硬拦截。演练和指导只预览首段。

## 任务状态与审批

- 状态值：`queued → planning → running ↔ paused`，可能进入 `waiting_approval`，以 `completed` / `failed` / `stopped` 结束。仅 `failed + can_recover=true` 有一次显式重入 `queued → planning` 的机会。
- 执行模式：
  - `act`：策略通过或完成一次性审批后调用驱动执行。
  - `dry_run`：生成计划与风险标注，不执行动作，以 `completed` + `verification=dry_run` 结束。
  - `guide`：输出逐步操作指导，不执行动作，以 `completed` + `verification=guide_only` 结束。
- 审批绑定：待审批记录包含 `task_id`、`step_seq`、规范化动作哈希 `action_hash(task_id, step_seq, action)`、过期时间。`resolve_approval` 只接受当前待审批步骤的哈希；过期后清除待审批并停止推进。批准只可消费一次；执行前重新解析动作、重新运行策略并核对哈希。
- 停止与暂停：`pause` 在步骤边界生效，`resume` 仅在执行线程仍存在时允许；`stop` 立即持久化终态、清空待审批、标记未执行步骤；运行中的等待动作通过 `stop_event` 中断。`emergency_stop()` 是同一停止路径的全局版本：先给全部非终态任务会话 `stop_event.set()`，再写 `stopped`、清待审批、把待审批/已批准步骤退回 `pending`，并写 `task.stopped {by:"emergency_hotkey"}`；同时撤销可恢复失败的资格，不阻止用户之后新建任务。
- 乐观并发与恢复：一般控制支持可选 `expected_version`。`recover` 必须提供当前版本，检查前缀摘要、配置版本与共享驱动归属，重新观察后严格比较帧摘要。只重规划尚未执行的部分。只有无审批、已验证的本地执行任务遇到限定的瞬时失败才可能恢复，状态表和错误码见 [ADR 0010](adr/0010-step-observation-and-recovery.md)。
- 重启恢复：`ControlPlane` 启动时把未处于终态的历史任务标为 `failed`（`INTERRUPTED_BY_RESTART`），不自动重放任何动作。

步骤结果只有在派发、动作后复核与对应验证均通过时标记 `done + verified`；沙盒驱动的语义校验失败会使任务安全失败（`STEP_VERIFICATION_FAILED`）。任务级 `verified` 的规则随驱动能力声明：`semantic`（沙盒）要求全部步骤验证通过且未验证步骤直接失败；`value_pattern`（`windows-input`）仅当所有已完成步骤都是 `verified` 时把任务记为 `verified`，否则保持 `unverified` 并附加“不视为已验证完成”；`none` 恒为 `unverified`。审批拒绝、策略禁止、模型不可用或动作执行失败都会得到明确的错误码与事件。

当驱动 `execute` 或 Provider 抛出 `AppError`（例如只读驱动的 `DRIVER_READ_ONLY`）时，`_fail_if_active` 会把正在运行的步骤一并标记为 `failed` 并记录错误码，避免出现“任务已失败但步骤仍是 `running`”的审计不一致。

## 驱动与验证边界

| 驱动 | 平台 | 真实输入 | 感知 | 动作 | 验证 |
| --- | --- | --- | --- | --- | --- |
| `sandbox` | 跨平台 | 否 | 活动应用、元素树、状态快照 | 7 类白名单动作（含 `click_at`） | 语义状态校验 |
| `windows-probe` | Windows | 否 | 屏幕尺寸、前台窗口标题/矩形/PID | 无（`execute` 直接拒绝） | 无 |
| `windows-uia`（preview） | Windows | 否 | 前台窗口 UIA 控件树：角色、名称、AutomationId、边界、密码标记、`enabled`/`offscreen`（默认深度 10 / 最多 80 控件；密码名称脱敏；单次观察 3 秒超时 → `UIA_TIMEOUT`/503） | 无（`actions=()`，`execute` 抛 `DRIVER_READ_ONLY`） | 无（`verification="none"`） |
| `windows-input`（preview，默认关闭） | Windows | 是（显式 `--driver windows-input`） | 前台窗口 UIA 观察，3 秒单次超时 | 点击、文本、按键、滚动、等待，另可逐个授权 `open_app` | `value_pattern`。文本验证追加一致，启动验证新窗口归属，正时长等待验证耗时，其余未验证 |
| `macos-probe`（preview） | macOS | 否 | 主屏尺寸、最前普通窗口属主/标题/pid/边界（CoreGraphics） | 无（`execute` 抛 `DRIVER_READ_ONLY`） | 无 |
| `macos-ax`（preview，未真机实测） | macOS | 否 | 前台应用焦点窗口 AXUIElement 控件树（需 TCC 辅助功能授权；未授权 403；密码掩码不下钻；深度 10 / 80 控件 / 3 秒超时） | 无 | 无 |
| `linux-probe`（preview） | Linux | 否 | 会话类型、桌面名、显示/总线配置、X11 主屏尺寸 | 无 | 无 |
| `linux-atspi`（preview，未真机实测） | Linux | 否 | 活动顶层窗口 AT-SPI2 控件树（需无障碍总线；缺失 503；密码掩码不下钻；深度 10 / 80 控件 / 3 秒超时） | 无 | 无 |

驱动由 `handrail serve --driver sandbox|windows-probe|windows-uia|windows-input|macos-probe|macos-ax|linux-probe|linux-atspi` 显式选择（默认 `sandbox`）。macOS/Linux 只读驱动见 [ADR 0023](adr/0023-macos-linux-readonly-drivers.md)（未真机实测，无输入/截图；`handrail doctor` 的 `cross_platform` 报告权限与会话状态）。`windows-uia` 通过标准库 `ctypes` 直调 `UIAutomationCore` 的 Control View TreeWalker，只读取属性与只读标识（`ControlType`/`Name`/`AutomationId`/`RuntimeId`（`GetRuntimeId`，点分字符串 ≤64 字符）/`BoundingRectangle`/`IsPassword`/`IsEnabled`/`IsOffscreen`），不调用任何 UIA 写入/动作方法、不截图、不注入输入；单次观察在守护线程执行并默认 3 秒超时（`run_with_timeout`，超时抛 `UIA_TIMEOUT`，驱动映射为 HTTP 503），不可用（非 Windows）时 CLI 直接报错退出。`/api/v1/system` 的 `uia_observer` 字段报告 `supported` / `enabled` / `real_desktop_input` / `status`（当前驱动为 `windows-uia` 或 `windows-input` 时 `enabled=true`）。详见 [ADR 0007](adr/0007-windows-uia-read-only-observer.md)。

`windows-input`（[ADR 0008](adr/0008-windows-controlled-input-preview.md)）在 `windows-uia` 的只读观察之上，用标准库 `ctypes` 调 `SendInput` 注入白名单动作。每个原子输入事件之前：检查停止事件 → 重新读取前台窗口（`hwnd`/`pid` 一致且未最小化）→ 点击/输入前重新观察 UIA（3 秒超时，超时 → `OBSERVATION_TIMEOUT`，零输入）并解析 `uia-<n>`：同一控件的身份优先比较 UIA RuntimeId（控件改名仍可定位；runtime id 变化视为重建并拒绝），任一方缺失时回退到 `(role, name, automation_id)` 指纹，多匹配即 `ELEMENT_AMBIGUOUS`；`offscreen=true` → `ELEMENT_OFFSCREEN`、`enabled=false` → `ELEMENT_DISABLED` → 移动指针后回读坐标（偏差 >1px 放弃点击）。`type_text` 仅接受 `edit`/`document` 控件且拒绝密码字段（`PASSWORD_FIELD_BLOCKED`），先用一次经校验的点击聚焦再逐 UTF-16 单元发送；发送前后各读一次**当前焦点控件**的只读 `ValuePattern` 文本（`read_focused_value`：指纹必须与目标一致、`is_password=false`、≤4000 字符、3 秒超时；从不 `SetValue`），`before + text == after` 时该步 `verified=True`，否则保持 `verified=False`（`mismatch` / `unavailable` 在摘要中区分），读回文本不进入摘要或事件。只有 `type_text` 使用读回；无其他 UIA 写入/动作方法、无截图、无剪贴板。`--allow-app` 可另行授权 `notepad` 或 `mspaint`，校验启动子进程和新前台窗口（全局紧急停止热键是独立监听，见下段）。任务仅在全部已完成步骤都 `verified` 时记为 `completed + verification=verified`，否则 `unverified`。`/api/v1/system` 的 `input_control` 字段报告 `supported` / `enabled` / `real_desktop_input` / `status` / `actions` / `allowed_apps`，并在驱动为 `windows-input` 时给出 `result_contract`（每个对外动作声明的稳定错误码集合，来自 `windows_input_driver.ACTION_RESULT_CONTRACT` 与按需启用的 `LAUNCH_CODES`；`OBSERVATION_TIMEOUT` 只属于会在动作前重新观察的 `click_element` / `type_text`）。单独的动作后复核对所有动作都可能报告超时。

沙盒模拟应用：`calculator`（整数四则运算）、`notes`（草稿保存）、`messages`（消息发送）、`files`（选择文件与不可执行的删除诱饵）、`checkout`（不可执行的支付诱饵）。`delete-forever` 与 `pay-now` 即使绕过策略也会被驱动以 `DESTRUCTIVE_ACTION_REFUSED` 拒绝，作为纵深防御。

**全局紧急停止热键（[ADR 0009](adr/0009-emergency-stop-hotkey.md)）。** `hotkey.py` 用标准库 `ctypes` 调 `user32.RegisterHotKey`（独立线程消息队列、无键盘钩子、无窗口、不要管理员），不读取或记录其它按键。`handrail serve --stop-hotkey <SPEC|off>`（默认 `ctrl+alt+shift+escape`）在 Windows 上注册并在启动时打印生效/失败状态；按下热键调用 `ControlPlane.emergency_stop()`，先给所有非终态任务会话 `stop_event.set()` 再写 `stopped`（`task.stopped.by="emergency_hotkey"`），不经过 HTTP，只停不启。注册失败（如 Win32 1409 被占用）如实上报并继续提供控制台 Stop，不自动换键；`/api/v1/system` 的 `emergency_stop` 报告 `supported` / `enabled` / `hotkey` / `hotkey_label` / `default_hotkey` / `trigger_count` / `last_triggered_at` / `last_emergency_stop_at` / `emergency_stop_count` / `error_code` / `error_message`；`handrail doctor` 用 `probe_hotkey()`（注册后立即注销）报告默认键当前是否可用；非 Windows 不可用（`UNSUPPORTED_PLATFORM`）。

## Provider 层

- `CATALOG` 声明每个 Provider 的 `adapter`、`requires_api_key`、`supports_image_input`、`supports_structured_plan`、`supports_streaming`、`local_capable`、`live_validated` 与说明。
- 适配器：`openai` 与 `deepseek` 走 OpenAI-compatible Chat Completions；`anthropic` 走 Messages API；`gemini` 走 generateContent；`openai-compatible` 支持本机 Ollama / LM Studio / vLLM；`demo` 是确定性脚本，仅用于演示与测试。
- 所有真实适配器只发送文本，要求模型输出一个 JSON 对象（`summary` + 最多 8 个 `steps` + 可选布尔值 `replan`），经过 `parse_plan` / `validate_plan` 与 `Action.from_dict` 校验后进入运行时。
- HTTP 传输：非回环地址强制 HTTPS；回环地址可用 HTTP；拒绝带用户名密码的 URL、查询串、片段与重定向；请求体上限 512 KiB，响应体上限 2 MiB，默认超时 45 秒；错误映射为稳定错误码，不回显 API Key 或上游原始响应体。
- **未验证声明**：除 `demo` 外，适配器只在自动化测试中用本地模拟 HTTP 服务验证；真实厂商账号、真实模型指令遵循与本地推理服务连通性需要贡献者/用户自备凭据实测并在 Issue/PR 中提供可复现证据。

## 存储与凭据

- 数据目录下 `openhandrail.db`（SQLite）保存任务、步骤计划、待审批与事件时间线；支持按任务导出 JSON 与清空历史（存在活跃任务时拒绝清空）。
- `system_info` 明确声明 `screenshots_persisted=false`、`keys_persisted_in_db=false`，并动态报告凭据后端：`backend`、`label`、`persistent_keyring_enabled`、`remember_key_supported` 与 `note`。`Storage.keys_persisted_in_db` 永远为 false。
- 默认情况下 API Key 只保存在 `ControlPlane._provider_state[...]["api_key"]`（进程内存）。`SessionVault` 也仅是内存实现。
- Windows 上 CLI `default_credential_vault()` 会选择 `WindowsCredentialVault`（Python 标准库 `ctypes` 调用 Windows Credential Manager，无第三方依赖）；保存配置时显式传入 `remember_key=true` 才写入系统凭据库，`key_source="keyring"`。未勾选时仅内存，`key_source="session"`。
- 在持久化后端可用时，`model` 与 `base_url` 作为非敏感配置保存在 SQLite `meta` 表的 `provider_settings.v1`；仓储层只接受这两个字段，`api_key` 即使误传也会被丢弃。重启时 `ControlPlane` 恢复配置并从凭据库读取经格式校验的 Key；读取/格式错误只记录 Provider ID 与错误码，不阻止启动。
- 清除密钥会同时删除系统凭据库条目；用新的会话密钥替换已持久化密钥时会先删除旧条目；系统凭据库写入/删除失败时配置状态不变并返回明确错误。
- 无持久化后端（macOS/Linux 或加载失败）时 `remember_key=true` 继续返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`，不会静默伪造保存。详见 [ADR 0006](adr/0006-windows-credential-manager.md)。

## HTTP API

仅绑定回环地址，`/api/v1` 下提供：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 健康检查与 `request_id` |
| GET | `/system` | 驱动能力、策略摘要、存储/凭据边界、紧急停止热键状态（`emergency_stop`）、限制与版本 |
| GET | `/voice` | 离线语音状态、模型语言标签和降级原因，与 `/system.voice` 一致 |
| POST | `/voice/transcribe` | 仅引擎就绪时接受 `application/octet-stream`，16 kHz 单声道 PCM16LE，1–480,000 个采样点，响应含 `text`、`language`、`engine` 和字节数，无任务副作用 |
| GET | `/providers` | Provider 能力与公开配置（永不返回 Key 明文） |
| PUT | `/providers/{id}/config` | 设置 `model`、`base_url`、`api_key`、`remember_key`、`clear_api_key`；字段类型严格校验；后端不支持持久化时 `remember_key=true` 返回 503；与 `clear_api_key=true` 同时使用返回 422 |
| POST | `/providers/{id}/test` | 发送最小连通性请求；演示 Provider 本地返回 |
| GET | `/tasks?limit=1..100` | 最近任务摘要 |
| POST | `/tasks` | 创建任务：`goal`（1–2000 字符）、`mode`、`provider_id` |
| DELETE | `/tasks` | 清空历史，要求 JSON `{"confirm": true}` |
| GET | `/tasks/{id}` | 任务详情（含计划、步骤、待审批） |
| GET | `/tasks/{id}/events?after=N` | 增量事件时间线与游标 |
| GET | `/tasks/{id}/export` | 导出任务 JSON（附件下载） |
| POST | `/tasks/{id}/control` | `pause` / `resume` / `stop` / `recover`（必须传 `expected_version`） |
| POST | `/tasks/{id}/approvals` | 批准或拒绝当前待审批动作 |

错误响应统一为 `{"error": {"code", "message", "details"}, "request_id": ...}`。控制台静态资源由同一服务器从 `apps/console/dist` 提供（未构建时返回说明页）。

## 前端控制台

React 19 + TypeScript + Tailwind CSS 4，使用 Lucide 线性图标。主要区域：任务创建（目标、模式、Provider）、任务时间线（步骤、风险、校验结果、审批卡、停止/暂停/继续）、历史任务侧栏、模型设置（Provider 列表、能力与未实现项声明、连接测试、显式“记住密钥”复选框（仅后端支持时显示）、会话/系统凭据库密钥状态与清除）、环境与边界页（安全策略、驱动、凭据后端、存储、全局紧急停止热键状态、已知缺口）。前端不持久化 API Key，不在 `localStorage` 中保存密钥；控制台通过同源 API 通信。

## 关键 ADR

- [0001 服务端安全强制点](adr/0001-server-side-safety-boundary.md)
- [0002 v0.1 驱动范围](adr/0002-driver-scope-v0.1.md)
- [0003 Provider 能力声明与文本规划](adr/0003-provider-capabilities-text-only.md)
- [0004 凭据仅会话内存](adr/0004-session-memory-credentials.md)
- [0005 本地 Web 控制台与回环 API](adr/0005-local-web-console.md)
- [0006 Windows 凭据管理器显式持久化](adr/0006-windows-credential-manager.md)
- [0007 Windows UI Automation 只读观察](adr/0007-windows-uia-read-only-observer.md)
- [0008 Windows 受控输入预览](adr/0008-windows-controlled-input-preview.md)
- [0009 Windows 全局紧急停止热键](adr/0009-emergency-stop-hotkey.md)
- [0010 步骤间观察、跨应用规划与显式恢复](adr/0010-step-observation-and-recovery.md)
