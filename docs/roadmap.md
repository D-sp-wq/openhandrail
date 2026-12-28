# 产品路线图与当前缺口

本文把项目立项方向的 P0/P1/P2 能力与当前版本 v0.4.0-beta.1 的真实交付逐项对齐。状态只描述仓库中可验证的实现；没有代码、测试或实测证据的能力一律标为未实现或待验证。

## 工作区新增预览

- [网页、文档与分句对话](adr/0025-browser-office-dialogue.md) 已通过本地 Qwen 文本模型测试。桌面独立窗口支持逐步确认，Office 支持静态文件读写。尚未接管已有浏览器会话或直接操纵运行中的 Office。离线识别已用合成中文音频验证，真实麦克风和全双工语音仍待验证。

- [Windows 桌面胶囊](desktop.md) 支持授权应用启动、记事本输入、只读 UIA 高亮与停止后改口。视觉规划默认[单步](adr/0022-capsule-visual-planning.md)，可按任务开启[连续模式](adr/0024-continuous-vision.md)，在所选应用间逐步审批、验证和重新规划。已使用本机模拟模型测试，真实模型效果和跨应用兼容性待测。NSIS 未签名，干净机器安装卸载仍待验证。

- [步骤间观察与恢复](adr/0010-step-observation-and-recovery.md)已接入运行时和本地控制台。沙盒示例跨便签、消息共 6 步，在第 6 步等待审批。Windows 自建窗口测试已验证跨两个进程的启动、审批、输入与回读。系统应用的版本兼容性仍需实测。
- [便携桌面与手机伴侣](MOBILE.md)已有 Windows 便携构建、可选的浏览器本地听写、Go 局域网网关、扫码确认和设备撤销。手机端为 Expo 工程，支持独立文字与附件对话、桌面沙盒任务、前台事件轮询、逐次审批和控制。支持独立授权的 Windows 任务、单帧预览、限时主屏 JPEG 连续画面与自托管 Go 双向 TLS 中继。已在 Android 17 ARM64 真机安装启动，Android 15 模拟器验证手动配对输入与横屏。未完成真实公网、物理设备全链路、iOS 签名、推送与商店发布。
- [20 个受控场景](../tests/test_sandbox_matrix.py)覆盖状态读回、审批、拒绝、停止、硬拦截与无副作用模式。运行 `python -m tests.test_sandbox_matrix` 输出每项五次的均值、中位数和均值的近似 95% 置信区间。计时包含 10 ms 状态轮询和脚本审批，使用内存 SQLite 与确定性演示模型，不代表真实桌面或云模型延迟。

## 对标补全（M6/M7 + P0 收尾）交付状态

本轮 remaining_parity 把对标 Skydive 的剩余 8 个模块实现为**默认关闭、显式启用**的 Preview：跨平台感知、跨平台受控输入 + 剪贴板 + 热键端口、跨平台凭据、MCP 本地 IPC 写桥、语音流式 + TTS + 可打断、文档处理 CSV/PDF + diff + 隔离、屏幕引导 + 第二模型核验、三平台分发 + 更新验签。全部通过单元测试（全量 715 项，含 27 项平台条件跳过），架构决策见 [ADR 0026–0033](adr/README.md)，跨模块集成、DFX、安全与兼容证据见[验收报告](releases/remaining-parity-acceptance.md)。

> **口径**：下表的"已交付（单测）"仅指单元测试覆盖的逻辑路径；**单测通过 ≠ 真机实测通过**，所有真机 / 真实引擎 / 真实文件 / 三平台安装包项均未实测，逐项如实标注，不得据此外推真实能力。

| 模块 | ADR | 交付状态（单测） | 真机 / 真实引擎 |
| --- | --- | --- | --- |
| 跨平台桌面感知（`macos-ax` / `linux-atspi` 只读观察） | [0026](adr/0026-cross-platform-driver-registry.md) | 已交付：稳定 `DesktopDriver` 端口 + 分平台实现 + 显式注册表；非目标平台抛明确错误、禁止静默回退 | **未实测**（macOS TCC/AX 真机读取、Linux AT-SPI2/Wayland 受限面均未跑） |
| 跨平台受控输入 + 剪贴板受控读写 + 跨平台热键端口 | [0026](adr/0026-cross-platform-driver-registry.md) / [0027](adr/0027-clipboard-controlled-access.md) | 已交付：`ControlledInputBase` 平台无关基类与 macOS/Linux 输入后端；`clipboard_read`/`clipboard_write` 白名单动作（写入恒逐次审批、原文仅内存、审计只记长度与类别）；`HotkeyBackend` 端口与 Mac/Linux 热键桩（如实报告不可用） | **未实测**（真实桌面注入/回读、真实系统剪贴板 IPC、macOS/Linux 全局热键） |
| 跨平台凭据（macOS Keychain / Linux Secret Service） | [0028](adr/0028-cross-platform-credential-vault.md) | 已交付：`CredentialVault` 端口零改动，新增 `MacKeychainVault`/`LinuxSecretServiceVault`；无后端降级会话内存、不抛异常、`api_key` 不落盘 | **未实测**（Keychain / Secret Service 真机存取） |
| MCP 本地 IPC 写桥 | [0029](adr/0029-mcp-local-ipc-write-bridge.md) | 已交付：命名管道/Unix Socket 零监听端口、会话管理、受限写工具 `create_task`/`get_task_status`（不能代批，代批返回 `WRITE_SCOPE_VIOLATION`） | **未实测**（真实外部 MCP 客户端接入兼容性） |
| 语音流式 ASR + 本地 TTS + 可打断会话 | [0030](adr/0030-streaming-voice-tts.md) | 已交付：流式 partial/final 帧、`final` 仅填草稿不自动提交、`TtsService` 默认关且敏感内容不朗读、打断优先于模型输出 | **未实测**（真实离线 ASR 引擎、真实 TTS 播报与语音打断） |
| 文档处理（CSV/PDF + diff + 隔离子进程） | [0031](adr/0031-document-isolation-pipeline.md) | 已交付：原件只读（SHA-256 前后断言）、隔离子进程剥离密钥、拒宏、大小/超时上限、审批后另存副本、单元格/段落级 diff | **未实测**（真实 Office/PDF/CSV 文件处理） |
| 屏幕引导叠加 + 第二模型核验 | [0032](adr/0032-overlay-guidance-crosscheck.md) | 已交付：只读编号/网格/高亮标注、point-and-speak 候选合并（需确认才进审批）、第二模型核验默认关且分歧降级逐次审批 | **未实测**（叠加层真机鼠标穿透与焦点保持） |
| 三平台分发 + 自动更新验签 | [0033](adr/0033-native-distribution-auto-update.md) | 已交付：`build.py` 三平台流水线骨架、签名/公证可选项（缺证书如实标注 `signed=false`/`notarized=false`）、发布清单与 SHA-256、`UpdateVerifier` 受信来源 + 校验和 + HMAC 验签 | **未实测**（三平台安装包、代码签名、公证、自动更新、干净机安装卸载） |

## 立项书 P0 对照 v0.4.0-beta.1

| 立项书 P0 能力 | 当前状态 | 说明 |
| --- | --- | --- |
| 桌面客户端：对话、状态、设置、日志 | 部分完成 | 已有本地 Web 控制台和 [Electron 桌面胶囊](desktop.md)，可查看任务、审批、历史、模型设置和环境边界 |
| 统一平台驱动接口（截图、窗口、鼠标、键盘、滚动、剪贴板） | 部分完成 | 已有 `DesktopDriver` 抽象、确定性沙盒、Windows 只读探针、Windows UIA 只读观察与 **Windows 受控输入预览**（`windows-input`，SendInput 点击/输入/按键/滚动/等待，默认关闭、需显式启用，拒绝禁用/离屏控件）；新增跨平台驱动注册表 `macos-ax`/`linux-atspi`（只读）与 `macos-input`/`linux-input`（受控输入，Preview、默认关闭、显式启用、非目标平台报错不静默回退）、平台无关受控输入基类、`clipboard_read`/`clipboard_write` 剪贴板受控读写白名单动作与跨平台热键端口（macOS/Linux 为桩、如实不可用）；**macOS/Linux 驱动均未真机实测** |
| 屏幕感知（截图 + 活动窗口/应用；Accessibility Tree） | 部分完成 | 沙盒元素树、Windows 只读窗口元数据，以及 **Windows UI Automation 只读观察预览**（前台窗口控件树：角色/名称/AutomationId/边界/密码脱敏，深度与数量上限，含 `enabled`/`offscreen` 与 3 秒观察超时，仅 `--driver windows-uia` 显式启用）；可选 Windows 前台截图、矩形遮罩、本地 OCR 和模型文字上下文，已支持 Windows 授权窗口内的视觉坐标定位；新增 macOS AX / Linux AT-SPI2 只读观察驱动（`macos-ax`/`linux-atspi`，Preview、默认关闭、显式启用），**未真机实测** |
| Agent 循环（观察→规划→动作→状态复核，多步） | 沙盒已实现，Windows 部分完成 | 每步后重新观察，应用切换后重新规划剩余步骤，单段 ≤8 步、总预算 32 步分段续跑。已验证前缀的瞬时失败/重启可手动恢复（最多 3 次，ADR 0014）。Windows 支持受限启动、文本读回与等待计时。连续视觉任务可按审批时声明的控件变化验证点击效果，其它点击、按键和滚动保持 `unverified` |
| 模型 Provider（OpenAI、Anthropic、Gemini、DeepSeek、OpenAI-compatible） | 部分完成 | 5 类适配器 + 演示 Provider；当前仅文本结构化规划，图像/流式能力均未实现；商业 Provider 只用本地模拟服务测试，真实连通性待自备凭据验证 |
| 模型设置（Base URL、Key 安全保存、模型、连接测试、能力检测） | 部分完成 | Base URL/模型/连接测试/能力声明/清除密钥已有；**Windows 上已支持显式勾选“记住密钥”保存到 Windows 凭据管理器，并在重启后恢复模型/Base URL 与密钥**；新增 macOS Keychain / Linux Secret Service 凭据后端（Preview，无后端降级会话内存、不抛异常、`api_key` 不落盘），但**均未真机实测**；能力检测是静态声明 + 连通性测试，不是自动模型探针 |
| 语音输入基础版 | 预览 | `--dictation` 显式开启本地中文听写入口，需要浏览器支持、语言包和麦克风授权。未实测录音与转写质量 |
| 实时控制（暂停、继续、打断、停止） | 沙盒内完成；Windows 逐事件停止 + 全局紧急停止热键 | 暂停/继续/停止、审批拒绝与乐观并发已实现并测试；`windows-input` 在每个原子输入事件前检查停止（旧版取消延迟 2.0–3.9 ms，新增焦点复查后待重测）；**Windows 全局紧急停止热键**（默认 `Ctrl+Alt+Shift+Escape`，`--stop-hotkey` 可改、`off` 关闭）按下立即停止所有活跃任务（含排队/等待审批/暂停，只停不启；实测热键注入→驱动取消 5.6–6.6 ms）；无语音打断，不能在执行中修改目标（需要重新规划） |
| 安全审批（发送、提交、购买、删除、高风险命令） | 完成（当前动作模型内） | 服务端策略、硬性禁止、一次性哈希审批、TTL、审批后重校验、Stop 优先；购买/删除/凭据为不可审批绕过的硬禁止；`windows-input` 复用同一策略与审批并额外拒绝密码字段输入与禁用/离屏控件；真实桌面威胁模型见 [ADR 0008](adr/0008-windows-controlled-input-preview.md) |
| Dry-run / Guide 模式 | 完成 | 两者均不执行动作，并标注在 `act` 下会被审批或硬拦截的步骤 |
| 任务记录（时间线、工具调用、失败原因、验证结果） | 完成 | SQLite 任务/步骤/事件、导出 JSON、清空历史需确认、活跃任务不可清空 |
| 基础打包（三平台安装包与签名） | 部分完成 | Windows 便携构建与 NSIS 预览构建已验证；新增三平台分发流水线骨架、可选签名/公证与自动更新验签逻辑（`UpdateVerifier`：受信来源 + SHA-256 + HMAC，验签失败拒绝安装并保留现版本）。**三平台安装包、签名、公证、自动更新与干净机安装卸载均未实测** |

## Issue #10 差距清单对照（v0.4.0-beta.1）

P0（让普通人能用起来）：

- [x] 一键安装脚本与任务入口（`scripts/install.ps1` / `install.sh`、控制台直接进入任务工作区、SHA256 校验工具）；Tauri 原生安装包与签名/公证仍未做（见 #7）。
- [x] Windows 全局唤起悬浮模式。`Ctrl+Alt+Space` 在浏览器版打开紧凑悬浮页（ADR 0011），桌面版唤起单实例置顶胶囊（ADR 0020）。
- [ ] 演示视频/GIF 与 README 首屏效果图：未做（README 仍为控制台截图）。

P1（感知与任务成功率）：

- [~] 连续视觉感知已覆盖只读观察（ADR 0013）、授权窗口单帧输入（ADR 0017）、坐标点击预览和执行前画面复核（ADR 0018）。Windows 胶囊可[按步骤重新观察](adr/0024-continuous-vision.md)，每轮只发送一帧。持续视频流、OCR 全文入模与真实模型视觉定位准确率尚未验证，见[对标路线图](skydive-parity-roadmap.md) M1/M2。
- [x] 跨应用长任务：单段 ≤8 步、总预算 32 步分段续跑 + 检查点恢复（ADR 0014）；真实桌面长任务成功率未测。
- [x] 任务成功率基准：12 个固定沙盒任务 + 谎报/静默/审批负担/拦截精确性指标（沙盒口径，非真实桌面）。
- [~] 真实 Provider 验证矩阵（#8）：工具已交付（`handrail validate-provider`），真实模型实测报告待回填。

P2（生态与平台）：

- [~] MCP / 插件生态：MCP 只读版已交付（ADR 0012）；写工具与插件 SDK 未做，需单独评审。
- [ ] macOS Accessibility / Linux AT-SPI 驱动：未做。
- [~] 全双工语音已有[可选 Vosk 离线识别](adr/0019-offline-voice.md)，控制台和悬浮页支持按住说话、松开填草稿。真实模型准确率、流式 TTS 和语音打断待完成。
- [ ] 剪贴板受控读写：未做。

原则不变：安全边界不为体验让步；新感知/新动作先 ADR、默认关闭、显式启用；README 只声明已验证能力。

## v0.3.0-alpha.6 — 全局紧急停止热键（Windows RegisterHotKey）（2026-12-27，alpha.6 基线，以下为当时状态）

**目标**：补上 v0.3 路线图中“紧急停止与系统级快捷键的单独设计评审”这一安全闭环缺口——让用户在任何应用处于前台时都能立即停止所有活跃任务，而不必先切回浏览器控制台。

已交付：

- `hotkey.py`：`Hotkey` / `parse_hotkey` / `parse_hotkey_setting`（`off` 关闭）/ `HotkeyError` / `hotkey_supported` / `EmergencyHotkey`（独立守护线程 + 线程消息队列，`RegisterHotKey(NULL, id, mods|MOD_NOREPEAT, vk)`，不装键盘钩子、不建窗口、不要管理员；`WM_QUIT` 退出并在 `finally` 注销）/ `probe_hotkey`（注册后立即注销的可用性探针）。[ADR 0009](adr/0009-emergency-stop-hotkey.md)。
- `runtime.py`：`ControlPlane.emergency_stop()` —— 先给所有非终态任务会话 `stop_event.set()`，再把它们写为 `stopped`（清待审批、待审批步骤退回 `pending`、`result_summary` 写明紧急停止、事件 `task.stopped {by:"emergency_hotkey"}`）；提取共用 `_stop_task_locked()`；`attach_emergency_hotkey()` / `emergency_stop_info()`；`system_info()["emergency_stop"]`；`shutdown()` 先停热键监听。
- `cli.py`：`handrail serve --stop-hotkey <SPEC|off>`（默认 `ctrl+alt+shift+escape`，非法规格退出码 2）；Windows 上创建/启动/挂载并打印生效或失败警告，非 Windows 只提示；`handrail doctor` 增加 `emergency_stop`（`supported` / `default_hotkey` / `default_hotkey_available` / 错误码与说明）。
- 控制台：`/api/v1/system.emergency_stop` 类型与环境页展示（已启用显示组合键；失败显示原因；未启用/平台不支持如实说明）；夹具同步。
- 测试：新增 `tests/test_hotkey.py` 28 项（默认 22 passed / 6 skipped；`OPENHANDRAIL_TEST_HOTKEY=1` 时 26 passed / 2 skipped）——解析规范化与 15 个非法输入 subTest、状态机与回调异常隔离、非 Windows 降级、`ControlPlane` 8 项集成（运行中/排队/等待审批/暂停任务、空操作非闩锁、状态与 shutdown、trigger→emergency_stop）、CLI 3 项、真实 Windows 4 项（冲突 1409、SendInput 触发、probe、阻塞任务热键停止）；`tests/test_server.py` 的 `/system` 断言补充 `emergency_stop`；控制台 20 → 21 项。版本 `0.3.0a6` / `v0.3.0-alpha.6`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。
- **仍未达到 v0.3 退出标准**：无步骤间重新观察/重规划（跨应用多步，仍不支持 `open_app`）；`click_element` / `press_key` / `scroll` / `wait` 仍无输入后状态验证；无截图/OCR 与隐私区域；未在更多真实应用实测，未实测多屏/混合 DPI；热键仅 Windows，锁屏/UAC 安全桌面/其它会话收不到。

## v0.3.0-alpha.5 — 跨帧稳定元素标识（UIA RuntimeId）（2026-12-27，历史版本）

**目标**：让 `windows-input` 在同一桌面会话内按 UIA `RuntimeId` 识别控件，解决“控件改名后定位失败、同名控件歧义”的问题，同时保留指纹回退与既有的拒绝规则。

已交付：

- `windows_uia.py`：`_Session.runtime_id(element)` 调用 `GetRuntimeId`（vtable 槽位 4，经类型库核对），读取一维 `VT_I4` 的 `SAFEARRAY`（最多前 8 个整数）→ 点分十进制字符串（≤64 字符），读取失败或结构不符返回 `""`；`sanitize_element` 新增 `runtime_id` 字段。[ADR 0007](adr/0007-windows-uia-read-only-observer.md)、[ADR 0008](adr/0008-windows-controlled-input-preview.md) 更新节。
- `windows_input.py`：纯函数 `identity_matches(expected, candidate)`；`locate_element` 在双方都有 runtime id 时按 runtime id 匹配（改名仍定位、同名孪生可区分、runtime id 变化 → `ELEMENT_CHANGED`），否则回退 `(role, name, automation_id)` 指纹；`ELEMENT_AMBIGUOUS` 与错误码契约不变。
- 测试：`tests/test_windows_input.py` 85 → 91 项（`RuntimeIdentityTests` 4 项 + 真实 Windows 集成 7 → 9 项：runtime id 稳定且互不相同；按钮改名为“已改名”后仍按 runtime id 点击成功）；`tests/test_windows_uia.py` 43 → 44 项（`runtime_id` 清洗）；`tests/win32_input_fixture.py` 新增 `set_button_text`。本机实测：两次观察的 edit/button/password runtime id 非空、稳定且互不相同。版本 `0.3.0a5` / `v0.3.0-alpha.5`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。
- **仍未达到 v0.3 退出标准**：仍只有 `type_text` 有文本读回校验（`click_element` / `press_key` / `scroll` / `wait` 无输入后状态验证，混合计划任务保持 `unverified`）；无步骤间重新观察/重规划（跨应用多步，仍不支持 `open_app`）；无全局紧急热键；未在更多真实应用实测，未实测多屏/混合 DPI；runtime id 在非 Win32 Provider 上的稳定性未实测。

## v0.3.0-alpha.4 — `type_text` 的只读 ValuePattern 文本读回校验（2026-12-26，历史版本）

**目标**：为“Windows 受控输入恒为 `unverified`”补上第一条可验证路径：只用只读 `ValuePattern.get_Value` 读回当前焦点控件的文本，一致才把该步骤标为 `verified`，不一致或不可读回时保持 `unverified` 且不泄露读回内容。

已交付：

- `windows_uia.py`：`read_focused_value(fingerprint, *, max_chars=4000, timeout=3.0)` 与 `is_expected_readback_target(info, fingerprint)`；vtable 槽位 8（GetFocusedElement）/ 16（GetCurrentPattern）/ 4（get_CurrentValue）经类型库核对；只读焦点控件、指纹必须匹配、密码字段直接拒绝、≤4000 字符、3 秒超时，从不 `SetValue`。[ADR 0008](adr/0008-windows-controlled-input-preview.md)、[ADR 0007](adr/0007-windows-uia-read-only-observer.md) 更新节。
- `windows_input.py`：纯函数 `value_readback_verdict(before, typed, after)` → `match` / `mismatch` / `unavailable`；`Win32InputBackend.read_value(fingerprint)`。
- `windows_input_driver.py`：`type_text` 在聚焦后与发送后各读一次；`match` → `verified=True`，`mismatch` / `unavailable` → `verified=False`（摘要区分两种原因，读回文本不进摘要/事件）；`readback_wait`（默认 0.3 秒）内重读；`capabilities().verification` 改为 `value_pattern`。错误码契约 `ACTION_RESULT_CONTRACT` 不变。
- `runtime.py`：`_complete_success_locked` 对 `value_pattern` 驱动仅当所有已完成步骤都 `verified` 时把任务记为 `verified`，否则仍 `unverified`；`semantic` / `none` 行为不变。控制台环境页校验徽标显示“ValuePattern 文本读回（仅 type_text）”；`handrail doctor` 的 `input_control.note` 同步。
- 测试：`tests/test_windows_input.py` 71 → 85 项（其中真实 Windows 集成 5 → 7 项：换行丢弃的 `mismatch`、聚焦密码框读回为 `None`）；`tests/test_windows_uia.py` 40 → 43 项（`ReadbackTargetTests`）；控制台 19 → 20 项。本机实测：空 EDIT 键入 `AB` → `verified=True`；追加 `C` 仍一致；`A\nB`（单行 EDIT 丢弃换行）→ `mismatch`；聚焦密码框 → `None`。版本 `0.3.0a4` / `v0.3.0-alpha.4`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。
- **仍未达到 v0.3 退出标准**：只有 `type_text` 有文本读回校验（`click_element` / `press_key` / `scroll` / `wait` 仍无输入后状态验证，混合计划任务保持 `unverified`）；无步骤间重新观察/重规划（跨应用多步，仍不支持 `open_app`）；无全局紧急热键；未在更多真实应用实测，未实测多屏/混合 DPI。

## v0.3.0-alpha.3 — `ActionResult` 返回契约与观察超时回归（2026-12-26，历史版本）

**目标**：把 v0.3.0-alpha.2 引入的 `OBSERVATION_TIMEOUT` 从“某个失败分支会返回”提升为可枚举、可核对的 `ActionResult` 返回契约，并用驱动层与控制面回归测试锁定它的归属与任务级失败语义。

已交付：

- `windows_input_driver.py`：模块级 `ACTION_RESULT_CONTRACT`（`click_element` / `type_text` / `press_key` / `scroll` / `wait` → 稳定错误码 `frozenset`）与 `CROSS_ACTION_REJECTIONS = {UNSUPPORTED_ACTION, UNSUPPORTED_PLATFORM}`；`OBSERVATION_TIMEOUT` 只属于会重新观察的 `click_element` / `type_text`，`press_key` / `scroll` / `wait` 不重新观察、不声明也不会返回它。[ADR 0008](adr/0008-windows-controlled-input-preview.md) 更新节。
- `ControlPlane.system_info()["input_control"]["result_contract"]`：仅当驱动为 `windows-input` 时输出 `{动作: 排序后的错误码列表}`，其他驱动为 `{}`；控制台类型与夹具同步。
- 测试：`tests/test_windows_input.py` 62 → 71 项（新增 5 项驱动契约测试 + 4 项 `ControlPlane` 集成测试：重观察超时 → 任务 `failed` + `OBSERVATION_TIMEOUT` + `unverified`、零输入、`step_seq` 指向未执行步骤；第 2 步超时保留第 1 步 `done + unverified`；初始观察超时 `UIA_TIMEOUT` 在规划前失败；非 `windows-input` 驱动的 `result_contract` 为空）。默认 66 passed / 5 skipped，`OPENHANDRAIL_TEST_INPUT=1` 时 71 passed。版本 `0.3.0a3` / `v0.3.0-alpha.3`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。
- **仍未达到 v0.3 退出标准**：无 `ValuePattern` 文本读回与输入后状态验证；无步骤间重新观察/重规划（跨应用多步，仍不支持 `open_app`）；无全局紧急热键；未实测多屏/混合 DPI 与更多真实应用。

## v0.3.0-alpha.2 — UIA 观察属性与超时保护、输入前拒绝禁用/离屏控件（2026-12-26，历史版本）

**目标**：把 v0.3.0-alpha.1 遗留的两项直接风险——观察只有名称/边界、目标应用挂起时观察可能无限阻塞——做成可测试的增量，并让受控输入使用这些只读属性。

已交付：

- `windows_uia.py`：新增只读属性 `IsEnabled`（vtable 槽位 28）、`IsOffscreen`（38，均经 UIAutomationCore 类型库核对），元素输出新增 `enabled` / `offscreen` 布尔字段（读取失败时 `enabled` 默认 true、`offscreen` 默认 false）；仍无任何 UIA 控制模式、不读 `ValuePattern`。[ADR 0007](adr/0007-windows-uia-read-only-observer.md) 更新节。
- 超时保护：`run_with_timeout(fn, timeout)` + `DEFAULT_OBSERVE_TIMEOUT = 3.0`；`observe_foreground(..., timeout=3.0)` 在守护线程执行，超时 → `UiaError("UIA_TIMEOUT")` → 驱动 `AppError(503)`；`WindowsUiaObserverDriver(timeout=...)`、`WindowsInputDriver(observe_timeout=...)` 可配置；`windows-input` 动作前重观察超时 → `OBSERVATION_TIMEOUT`，未发送任何输入。被放弃的守护线程在目标响应后自行退出。
- `windows-input`：`ensure_actionable` —— `offscreen=true` → `ELEMENT_OFFSCREEN`，`enabled=false` → `ELEMENT_DISABLED`（点击/输入前拒绝，零输入）。
- 测试：`tests/test_windows_uia.py` 40 项（+7）；`tests/test_windows_input.py` 62 项（+5；其中 5 项默认跳过的真实 Windows 集成测试，`OPENHANDRAIL_TEST_INPUT=1`）；`tests/win32_input_fixture.py` 新增 `WS_DISABLED` 按钮，真实窗口验证 UIA 报告 `enabled=false` 并被 `ELEMENT_DISABLED` 拒绝；本机 `observe_foreground(timeout=3.0)` 约 67ms 返回 10 个控件（1 个 `offscreen=true`）。版本 `0.3.0a2` / `v0.3.0-alpha.2`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。
- **仍未达到 v0.3 退出标准**：无 `ValuePattern` 文本读回与输入后状态验证；无步骤间重新观察/重规划（跨应用多步，仍不支持 `open_app`）；无全局紧急热键；未实测多屏/混合 DPI 与更多真实应用。

## v0.3.0-alpha.1 — Windows 受控输入预览（2026-12-26，历史版本）

**目标**：在默认沙盒与“默认不注入真实输入”边界不变的前提下，交付第一版**显式启用、可复核、可停止、可测试**的 Windows 受控输入，并按 v0.3 准入条件留下安全评审记录。

已交付：

- `windows-input` 驱动（`src/handrail/drivers/windows_input.py`、`windows_input_driver.py`）：标准库 `ctypes` 调 `SendInput`（Unicode 字符、白名单虚拟键、鼠标左键、滚轮/横向滚轮）与 `SetCursorPos`，指针移动后回读坐标（偏差 >1px 放弃点击）；仅支持 `click_element`、`type_text`、`press_key`、`scroll`、`wait`，`open_app` 返回 `UNSUPPORTED_ACTION`；无截图、无剪贴板、无 UIA 控制模式。[ADR 0008](adr/0008-windows-controlled-input-preview.md)。
- 逐步复核：每个原子输入事件前检查停止事件并重新读取前台窗口（`hwnd`/`pid` 一致且未最小化）；点击/输入前重新做只读 UIA 观察，按 `(role, name, automation_id)` 指纹解析 `uia-<n>`（同 ID 同指纹或唯一指纹匹配，否则 `ELEMENT_CHANGED` / `ELEMENT_AMBIGUOUS`）；`type_text` 仅限 `edit`/`document`，**密码字段直接 `PASSWORD_FIELD_BLOCKED`**，先经一次校验过的点击聚焦再逐 UTF-16 单元发送；离屏/越界控件拒绝（主屏坐标）。
- 诚实结果：驱动 `verification="none"`、所有 `ActionResult.verified=False`，任务以 `completed + verification=unverified` 结束并附带“不视为已验证完成”；中途停止、前台切换或 `SendInput` 拒绝返回 `executed=False` 与错误码，并写明已发送 `k/N` 个 UTF-16 单元。
- CLI/系统信息：`handrail serve --driver sandbox|windows-probe|windows-uia|windows-input`（默认 `sandbox`，后三者仅 Windows 且显式选择）；`handrail doctor` 与 `/api/v1/system` 新增 `input_control`（supported / enabled / real_desktop_input / status / actions），`uia_observer.enabled` 在 `windows-uia` 与 `windows-input` 下均为 true；控制台环境页展示受控输入是否启用。
- 测试与实测：`tests/test_windows_input.py` 57 项（53 项全平台单测/集成 + 4 项默认跳过的真实 Windows 集成测试，`OPENHANDRAIL_TEST_INPUT=1` 显式启用）；真实集成测试用自建原生 Win32 窗口（EDIT + 密码 EDIT + BUTTON）验证真实键入并读回、`BACKSPACE`、点击命中、密码字段拒绝、取消延迟（6 次采样 2.0–3.9 ms，取消后 0 个额外字符）。版本 `0.3.0a1` / `v0.3.0-alpha.1`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。
- **仍是预览，未达到 v0.3 退出标准**：只支持单个前台窗口、单次观察规划（不能先 `open_app` 再操作新窗口）、无输入后状态验证、无 UIA 超时保护、无全局紧急热键、无多屏/混合 DPI 实测；未做更多真实应用（记事本、资源管理器、浏览器、Office）的输入实测矩阵。

## v0.2.0-alpha.2 — Windows UI Automation 只读观察预览（2026-12-26，历史版本）

**目标**：在默认沙盒与“不注入真实输入”边界不变的前提下，交付一个零运行时依赖、只读、可降级、可测试的 Windows 控件树观察能力。

已交付：

- `windows_uia.py`：Python 标准库 `ctypes` 直接调用 `UIAutomationCore`（`IUIAutomation` + Control View TreeWalker），只读读取前台窗口的 `ControlType`、`Name`、`AutomationId`、`BoundingRectangle`、`IsPassword`；不调用任何 UIA 控制模式、不截图、不注入输入。[ADR 0007](adr/0007-windows-uia-read-only-observer.md)。
- 隐私与资源上限：密码字段名称替换为 `••••••`；名称 ≤160 字符、AutomationId ≤64 字符；默认深度 10（上限 12）、最多 80 个控件（上限 200），截断时标记 `truncated`；无名称容器不进入模型上下文；单帧 ID 为 `uia-<n>`（不承诺跨帧稳定）。
- `WindowsUiaObserverDriver`（驱动 id `windows-uia`）：`real_input=false`、`actions=()`、`verification="none"`、`experimental=true`，`execute` 一律抛出 `DRIVER_READ_ONLY`；**默认不启用**，需 `handrail serve --driver windows-uia` 显式选择；`--driver` 无效或平台不支持时报错退出，不静默回退。
- CLI 与系统信息：`handrail serve --driver sandbox|windows-probe|windows-uia`；`handrail doctor` 与 `/api/v1/system` 新增 `uia_observer`（supported / enabled / real_desktop_input / status）；控制台环境页展示其状态。
- 测试：纯函数单测（脱敏、裁剪、长度上限、假控件树遍历/截断/句柄释放）+ 只读驱动与 `ControlPlane` 集成测试（`dry_run` 可规划、`act` 以 `DRIVER_READ_ONLY` 诚实失败）+ 默认跳过的真实 UIA 集成测试（`OPENHANDRAIL_TEST_UIA=1`，Windows 实测通过）。版本 `0.2.0a2` / `v0.2.0-alpha.2`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。

## v0.2.0-alpha.1 — Windows 系统凭据库预览（2026-12-26，历史版本）

**目标**：保持默认仅进程内存与沙盒边界不变，先交付一个可验证、无额外运行时依赖的系统凭据库适配器。

已交付：

- `WindowsCredentialVault`：标准库 `ctypes` 调用 Windows Credential Manager（`CredWriteW/CredReadW/CredDeleteW/CredFree`），每条记录命名空间 `OpenHandrail/provider/v1/<provider_id>`，当前 Windows 用户；无第三方依赖。[ADR 0006](adr/0006-windows-credential-manager.md)。
- 显式 `remember_key`：仅勾选并保存时才持久化；无持久化后端仍返回 503；支持已有会话密钥提升、修改模型时保留、用会话密钥替换时删除旧持久条目、`clear_api_key` 同步删除；写入/删除失败不改变状态。
- 非敏感配置持久化：启用持久化后端时 `model` / `base_url` 写入 SQLite `provider_settings.v1`，仓储层白名单强制丢弃 `api_key`；重启恢复并校验密钥格式。
- 控制台与 `/system` 动态能力声明：仅后端支持时显示“记住密钥”复选框；区分 `当前会话` / `系统凭据库` 徽标并展示真实 backend。
- 测试：单元测试（跨平台 fake 后端）+ 显式启用的 Windows 真实凭据管理器集成测试（写/读/覆盖/删）；版本 `0.2.0a1` / `v0.2.0-alpha.1`。详细信息见 [CHANGELOG.md](../CHANGELOG.md)。

## v0.1.0 — 基础预览（2026-12-26，历史版本）

**目标**：在没有真实桌面风险的前提下，把安全控制面、可审计任务闭环、模型中立的 Provider 接口与可用的本地控制台做扎实，为后续真实驱动提供可回归的基线。

已交付内容见 [CHANGELOG.md](../CHANGELOG.md)。

**v0.1.0 当时的主要缺口**：真实桌面感知/输入、系统钥匙串、真实模型实网验证、语音、桌面壳/安装包、MCP/插件、远程认证配对、移动端。其中 Windows 系统凭据库已在 v0.2.0-alpha.1 补上，Windows UIA 只读观察已在 v0.2.0-alpha.2 补上，Windows 受控输入预览已在 v0.3.0-alpha.1 补上（默认关闭）。

## 上一阶段：v0.2 — 可信凭据与 Windows 只读感知预览（已完成）

不做真实输入，先把“能看见”和“密钥不落明文”做成可评审的增量：

- **凭据持久化适配器**：Windows Credential Manager 已在 v0.2.0-alpha.1 交付；剩余 macOS Keychain / Linux Secret Service 适配器需要在对应平台实测（权限、锁定、删除、无后端降级），继续禁止明文回退；见 Issue #5。
- **Windows UI Automation 只读观察预览**：已在 v0.2.0-alpha.2 交付（角色/名称/AutomationId/边界/密码脱敏，深度与数量上限，显式选择，无控制模式）。下一轮增量：读取 Enabled/Offscreen 等更多属性、跨帧稳定元素 ID 设计、超时/挂起保护、更多真实应用（记事本、资源管理器、浏览器、Office）实测矩阵与触发的 prompt-injection 样本。（其中 Enabled/Offscreen 与 3 秒观察超时已在 v0.3.0-alpha.2 交付；RuntimeId 跨帧标识已在 v0.3.0-alpha.5 交付；其余仍待做。）
- **策略规则扩展与测试**：把目标元数据、控件角色与风险信号结构化；补充多语言/改写绕过与误报的测试集；审批过期与并发竞态的更多回归测试。
- **Provider 实网验证矩阵**：在贡献者自备凭据/本地服务的前提下记录可复现的连通性、JSON 计划成功率与失败模式；未实测的组合保持“待验证”，不写进营销结论。
- **发布工程**：Python 打包检查、依赖清单、发布流程与变更日志模板；继续完善 Windows/macOS/Linux CI。

**退出标准（建议）**：至少一个平台的凭据适配器有自动化/手动验证且无明文落盘路径（Windows 已于 v0.2.0-alpha.1 完成）；UIA 只读观察不执行任何动作、默认关闭或显式选择（已于 v0.2.0-alpha.2 完成，仍待更多应用实测与超时保护）；新增策略测试覆盖红队样本；真实 Provider 验证有证据文档。

## v0.3 — 受控真实输入预览（单平台先行，进行中）

在 v0.2 感知只读基础上，以**显式启用**方式引入受控输入（建议 Windows 先行）：

- ✅（v0.3.0-alpha.1）键盘/鼠标输入驱动与前台目标校验、控件指纹复核、指针回读；强制策略点覆盖真实驱动；逐事件停止；密码字段拒绝输入。
- 🟡 已检查 `Enabled`、`Offscreen`、焦点与密码标记，单次 UIA 调用默认 3 秒超时。动作后复查目标，仍缺少通用点击、按键和滚动效果验证。
- ✅（v0.3.0-alpha.3）`windows-input` 的 `ActionResult` 返回契约（`ACTION_RESULT_CONTRACT`，执行前的 `OBSERVATION_TIMEOUT` 仅属 `click_element`/`type_text`）与控制面回归测试；`/api/v1/system.input_control.result_contract`。
- ✅（v0.3.0-alpha.4）`windows-input` 的 `type_text` 只读 ValuePattern 文本读回校验（`before + text == after` 才 `verified=True`，启动和等待另有独立判据）；`verification="value_pattern"`，全部已完成步骤 `verified` 的任务才记为 `verified`。
- ✅（v0.3.0-alpha.5）跨帧稳定的 UIA RuntimeId：观察元素新增 `runtime_id`，`windows-input` 元素定位优先按 runtime id（改名仍可定位、同名孪生可区分、runtime id 变化即拒绝），缺失时回退指纹。
- 🟡 步骤间重新观察 / 重规划、任务检查点与失败恢复已实现受限版本。`open_app` 后重新读取新窗口，再生成剩余计划。可以显式注册本地 EXE 或绑定现有主窗口，支持命名输入框和终步按钮。仍不支持自动接管启动器转交的进程、跨重启恢复、部分送达重试和通用业务验证。
- ✅（v0.3.0-alpha.6）紧急停止与系统级快捷键的单独设计评审（[ADR 0009](adr/0009-emergency-stop-hotkey.md)）：Windows 全局紧急停止热键（`RegisterHotKey`，默认 `Ctrl+Alt+Shift+Escape`，`--stop-hotkey` 可改/关闭），按下停止所有活跃任务（只停不启）。
- 🟡 Windows 可选择前台客户区截图与离线 OCR，遮罩先于识别和缩放，默认不持久化。主屏连续画面另需显式授权与本机确认，未实现连续录制或自动敏感区域定位。
- ⬜ 更多真实应用实测矩阵（记事本、资源管理器、浏览器、Office）与多屏/混合 DPI 实测。
- 仍不默认执行支付、不可逆删除、凭据修改；这些动作继续由服务端硬拦截。

**准入证据**　[ADR 0008](adr/0008-windows-controlled-input-preview.md) 与 [ADR 0009](adr/0009-emergency-stop-hotkey.md) 记录原预览实测。[ADR 0010](adr/0010-step-observation-and-recovery.md) 记录本轮边界。Windows 自建窗口集成测试由 `OPENHANDRAIL_TEST_INPUT=1` 显式启用。另以 `python tests/cross-device/run.py --windows-fixture` 验证手机客户端经 Go 网关操作自建 Windows 窗口和遮罩 OCR。未达到 v0.3 全部退出标准。

## v0.4 — 跨平台 Alpha 与打包

- macOS Accessibility（AXUIElement/TCC 权限）与 Linux AT-SPI2 + X11/Wayland 支持矩阵；平台差异显式声明而非静默失败。
- Tauri 2 桌面壳与 Windows/macOS/Linux 安装包、签名、公证与发布流水线（先做技术 Spike，再定最终壳方案）。
- 基础语音输入（按住说话/转写）与用户插话停止的初步设计；语音输出和全双工留待后续。
- 可复现任务基准集与平台/模型兼容矩阵；发布成功率、误操作率、停止延迟等测量报告。
- MCP Server 预览与外部 Agent 接入规范（安全沙箱、权限模型、审计）。

## v0.5+ — 实时协作与生态（P1/P2）

- 连续屏幕帧、低延迟流式模型适配与全双工音视频研究。
- 插件 SDK、技能包、第三方驱动/Provider 贡献规范与兼容性认证。
- 隐私模式、检查点/撤销/补偿、长任务记忆与可复用工作流。
- 远程隔离执行环境、团队策略、集中审计、SSO 与企业部署。
- 以上均需单独设计文档、安全评审与发布门槛；不在当前版本承诺时间表。

## 长期不做

- 不默认允许无人监督的支付/交易、不可逆删除、凭据与账号安全设置修改。
- 不训练自有基础视觉/语音模型作为本项目前置条件。
- 不逆向或复制第三方专有模型、服务与界面资产，不使用他人商标暗示关联。
- 不宣称与商业产品同级的速度或成功率，除非给出公开可复现的对照评测。
- 不把“接入某模型 API”写成“具备视觉/实时语音能力”；能力以 `CATALOG` 与验证报告为准。

## 适合贡献的方向

| 方向 | 起始难度 | 需要的证据 |
| --- | --- | --- |
| 修正文档/补充中文或英文术语说明、改进错误提示 | 低 | 变更说明与截图/命令输出 |
| 为 Provider 适配器补本地模拟服务测试、边界响应解析与脱敏测试 | 低–中 | 新测试可在 CI 可重复运行，不依赖真实 Key |
| UI 可访问性（键盘导航、读屏标签、焦点管理）与响应式布局测试 | 低–中 | 浏览器/测试证据 |
| 审批/停止/重启恢复的并发与竞态测试 | 中 | 可复现的失败用例与修复回归 |
| CredentialVault 的 OS Keychain 适配器设计（先 Issue/ADR） | 中 | 适配器测试、错误处理、无明文降级 |
| Windows UIA 只读观察增强（更多应用实测矩阵、更多只读属性） | 中 | 目标系统实测结果、支持矩阵与隐私说明；不得新增控制模式或输入 |
| Windows 受控输入实测与加固（更多应用/DPI/多屏矩阵、更多动作的输入后状态验证） | 中–高 | 目标系统实测结果、支持矩阵与隐私/安全说明；默认仍须显式启用 |
| macOS AX / Linux AT-SPI 只读探针 Spike | 中–高 | 目标系统实测结果、支持矩阵与隐私说明 |
| 策略规则红队样本与误报集 | 中 | 样本、预期判定与测试 |
| 桌面壳/打包 Spike、CI 与发布工程 | 中–高 | 构建产物、签名/权限说明、可重复步骤 |
| 真实模型/本地模型验证矩阵 | 中 | 日期、模型版本、配置、命令与观察结果；不泄露凭据 |

提交前请先阅读 [CONTRIBUTING.md](../CONTRIBUTING.md)，安全相关变更请遵循 [docs/security-model.md](security-model.md)。
