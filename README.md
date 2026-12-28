# OpenHandrail

> **桌面工作区预览** · 在完整控制台打开[网页与文档](docs/desktop.md#网页与文档)，可从独立网页或 Word、Excel 文件整理资料，逐次确认模型建议，编辑后另存新文件。胶囊支持[分句语音对话](docs/desktop.md#分句语音对话)，需要另备离线识别模型。

> **工作区预览** · [Windows 便携版、Android 安装包、局域网与公网配对说明](docs/MOBILE.md)。保留 Python 执行内核，新增 Go TLS 网关、Expo 手机应用和可选的本地听写。手机默认使用独立沙盒。可在电脑上单独授权前台截图与离线 OCR、已注册应用和窗口、主屏连续画面与逐次审批。支持自托管 Go 公网中继。默认关闭远程连接。

**先过护栏，再动桌面。** OpenHandrail 是一个安全优先、模型中立的开源桌面智能体（Computer-Use Agent）基础项目。v0.1 把“动作不越权、审批不可绕过、结果可验证、过程可审计”做成可运行、可测试的本地控制面与控制台；v0.2 Alpha 在 Windows 上补齐了显式可选的系统凭据库持久化与 UI Automation 只读观察预览；v0.3 Alpha 进一步交付默认关闭、显式启用的 **Windows 受控输入预览**（SendInput 点击/输入/按键/滚动）；**v0.4 Beta（v0.4.0-beta.1）** 在此基础上补齐悬浮唤起、沙盒基准与诚实指标、免 Key 演示、MCP 只读服务、一键安装与新手引导、Provider 验证矩阵、感知融合只读观察、长任务检查点与工作流回放、按应用隐私遮罩、离线语音接口与浏览器 DOM 只读观察。连续视觉感知、实时语音与跨平台安装包按[路线图](docs/roadmap.md)推进。

[![CI](https://github.com/D-sp-wq/openhandrail/actions/workflows/ci.yml/badge.svg)](https://github.com/D-sp-wq/openhandrail/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Status](https://img.shields.io/badge/status-v0.4%20beta%20preview-orange.svg)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

> **v0.4.0-beta.1 预发布版（2026-12-27）**：Beta 预览，**未代码签名/公证**，默认仍只运行确定性沙盒驱动，**不会读取或控制真实桌面**；真实桌面能力（Windows UIA 只读观察、受控输入、截图/OCR、感知融合、浏览器 DOM）全部默认关闭、显式启用。亮点、已知限制与未实测项见 [发布说明](docs/releases/v0.4.0-beta.1.md)，能力细节见下表。

![OpenHandrail 控制台首页](docs/assets/console-home.png)

## 现在能做什么

| 能力 | v0.4 Beta 实际状态 |
| --- | --- |
| 本地控制面 + Web 控制台 | Python 本地 HTTP 服务 + React 19 / TypeScript / Tailwind CSS 4 控制台；仅绑定 `127.0.0.1`，可打包为 Windows 便携程序，无常驻后台服务 |
| 确定性沙盒驱动 | 计算器、便签、消息、文件、结账 5 个模拟应用；有真实内存状态变化，可验证动作结果；**不接触真实桌面** |
| Agent 循环 | 观察、规划、策略、审批、执行和逐步复核。切换应用后重新规划剩余动作；单段 ≤8 步、长任务总预算 32 步分段续跑，每步落检查点。特定瞬时失败/重启可从已验证检查点手动恢复（最多 3 次，不重放已验证步、待审批不复活） |
| 动作白名单 | 7 类结构化动作：`open_app`、`click_element`、`click_at`、`type_text`、`press_key`、`scroll`、`wait`；不接受屏幕绝对像素、脚本、Shell 或任意新字段；`click_at` 只接受相对授权窗口客户区的归一化 0–1 坐标与必填 `label`，仅在附带授权窗口截图帧时可用且始终逐次审批（见「坐标点击与点击前预览」） |
| 安全策略 | 服务端重新计算风险；禁止支付/资金、删除/格式化、凭据/账号安全设置类动作，**审批也无法绕过**；外部副作用与终端提交类动作逐次审批 |
| 审批与停止 | 审批绑定任务 + 步骤 + 规范化动作哈希，一次性、默认 120 秒过期（可配置 30–600 秒）；审批后重新校验；Stop 立即生效并清空待审批；Windows 上 `handrail serve` 默认注册全局紧急停止热键（`Ctrl+Alt+Shift+Escape`，可改/关闭），按下立即停止所有活跃任务（只停不启） |
| 三种模式 | `act` 真正执行；`dry_run` 只生成计划并标注会被审批/拦截的步骤；`guide` 输出操作指导。后两者不执行任何动作 |
| 可验证结果 | 沙盒驱动返回语义校验结果；没有通过状态验证的动作不会被标为 `verified`；失败会给出原因 |
| 审计记录 | SQLite 保存任务、步骤、审批和事件；可按任务导出 JSON；重启时把中断任务标记失败且**不重放动作** |
| 模型 Provider | 内置演示脚本，以及 OpenAI、Anthropic Claude、Google Gemini、DeepSeek、OpenAI-compatible（Ollama / LM Studio / vLLM）适配器；当前仅文本结构化规划 |
| 系统凭据库（Windows） | Windows 上 `handrail serve` 自动检测 Windows 凭据管理器；只在保存配置时显式勾选“记住密钥”才写入当前 Windows 用户凭据库，默认仍是进程内存；清除密钥会同时删除持久条目；模型 ID/Base URL 作为非敏感配置存入 SQLite（不含 Key）；macOS/Linux 仍为会话内存 |
| 环境自检 | `handrail doctor` 输出驱动、控制台、数据目录、网络边界、凭据状态、UIA 只读观察、受控输入与全局紧急停止热键支持情况，不联网、不截屏 |
| [Windows 视觉规划](docs/desktop.md#让视觉模型规划下一步) | 默认单步，可用自然语言定位、点击或输入单行文字。[连续视觉规划](docs/desktop.md#连续视觉规划) 可在选定应用间切换，每个动作单独审批，验证后再继续。每个任务最多向模型发送 8 次画面，含最多 2 次失败重规划。连续模式使用本机模拟模型测试，真实模型和多应用兼容性待测。 |
| [桌面胶囊](docs/desktop.md) | Windows Preview。托盘、置顶、Ctrl+Alt+Space 唤起、逐次审批、Esc 停止、文字或按住说话打断改口。默认使用独立沙盒。可选授权后支持固定中文连续指令、系统应用启动、记事本输入和只读控件与坐标高亮。[本地构建](docs/desktop.md#构建和验证)生成未签名的 `OpenHandrail-Continuous-0.4.0-beta.1-x64.exe`。 |
| Windows 前台截图和离线 OCR | 可选的独立截图助手。按进程名授权，支持固定区域遮罩、单帧预览、文字草稿与可选的 OCR 模型上下文 |
| 视觉观察输入 | Preview，**默认关闭**：`handrail serve --driver windows-input --capture-app NAME.EXE --vision` 显式启用；把授权窗口的内存 JPEG 截图（长边 ≤1280、单帧 ≤400 KiB、每任务 ≤8 帧，**不落盘、不进 SQLite/事件/导出**，事件只记哈希元数据）随规划发给声明 `supports_image_input` 的 Provider（openai / anthropic / gemini / openai-compatible；demo / deepseek 不发图）；隐私遮罩 `deny`/`mask_all` 先于采集一律不截；采集失败/超时/无效帧降级为无图规划而不失败任务；配合下一条 `click_at` 可对无可用 UIA 元素的画面位置点击；**真实视觉模型尚未实测**。见 [ADR 0017](docs/adr/0017-vision-observation-input.md) |
| 坐标点击与点击前预览 | Preview，**默认关闭**：`windows-input` 新增 `click_at`（仅归一化 0–1 坐标 + 必填 `label`，拒绝屏幕绝对像素）；**仅在随规划附带授权窗口截图帧时可用**（否则 `POLICY_PROHIBITED`）；**始终逐次审批**（`approval.coordinate_click`，支付/删除/凭据类 label 照常硬拦截不可绕过）；步骤只存帧 sha256 与窗口身份，批准后执行前重新抓取内存帧比对，画面变化即 `FRAME_CHANGED` 零输入；审批卡显示内存截图 + 蓝点 + 坐标预览（`GET /api/v1/tasks/{id}/approval-preview`，仅等待审批时可用、不落盘）；客户区归一化坐标换算为物理像素并回读光标，越界/多屏外/客户区不可用一律零输入；点击不验证业务效果（保持 `unverified`）；手机端不支持。多屏/混合 DPI 与真实视觉模型端到端未实测。见 [ADR 0018](docs/adr/0018-coordinate-click-and-preview.md) |
| Windows 只读探针 | Preview：仅读取屏幕尺寸与前台窗口元数据；不截图、不注入键鼠、不修改系统（`actions=()`） |
| Windows UIA 只读观察 | Preview，**默认关闭**：`handrail serve --driver windows-uia` 显式启用；用标准库 `ctypes` 只读枚举前台窗口控件树（角色、名称、AutomationId、边界、密码标记、Enabled/Offscreen），密码字段脱敏，默认深度 10 / 最多 80 个控件，单次观察 3 秒超时（`UIA_TIMEOUT`），不调用控制模式、不截图、不注入输入、`execute` 直接拒绝 |
| Windows 受控输入 | Preview，**默认关闭**：`handrail serve --driver windows-input` 显式启用；用标准库 `ctypes` 调 `SendInput` 执行 `click_element` / `type_text` / `press_key` / `scroll` / `wait`（另可逐个授权 `open_app`）；每个原子输入事件前复核前台窗口、重新观察（3 秒超时）并用 UIA RuntimeId（缺失时回退 `(role, name, automation_id)` 指纹）匹配控件、回读指针位置；密码字段拒绝输入；拒绝禁用/离屏控件（`ELEMENT_DISABLED` / `ELEMENT_OFFSCREEN`）；逐字符检查停止；`type_text` 发送前后用只读 ValuePattern 文本读回校验（一致才 `verified`），正时长等待验证耗时，启动验证窗口归属，其余动作保持 `unverified`；不截图、不读剪贴板（全局紧急停止热键是独立监听，见下一行）；`click_at` 需先经坐标点击预览与审批并重新抓帧复核 |
| 全局紧急停止热键（Windows） | Preview：`handrail serve` 默认注册 `Ctrl+Alt+Shift+Escape`（`--stop-hotkey` 可改、`off` 关闭）；标准库 `ctypes` 调 `RegisterHotKey` + 独立线程消息队列，不装键盘钩子、不建窗口、不请求管理员；按下立即停止所有活跃任务（含排队、等待审批与暂停中的任务），只停不启；组合键被占用（Win32 1409）等注册失败如实上报并继续提供控制台 Stop，不静默换键；`/api/v1/system.emergency_stop`、`handrail doctor` 与控制台环境页如实展示状态；非 Windows 平台不可用 |
| 全局唤起热键 + 悬浮模式（Windows） | Preview：`handrail serve` 默认注册 `Ctrl+Alt+Space`（`--summon-hotkey` 可改、`off` 关闭；与紧急停止热键相同组合时启动报错，退出码 2）；按下仅用默认浏览器打开本机控制台紧凑悬浮模式（`http://127.0.0.1:<port>/?overlay=1`），**不能创建/批准/执行任务**，审批仍在页面内逐次确认；悬浮模式只显示任务输入、当前任务状态与审批卡、停止按钮，`Esc` 关闭。这是浏览器悬浮模式预览，不是 Tauri 原生悬浮窗；注册失败（如组合键被占用）打印警告后继续，可手动打开 `/?overlay=1`；`/api/v1/system.summon_hotkey` 与控制台环境页只读展示唤起热键状态；非 Windows 打印提示后服务照常运行。见 [ADR 0011](docs/adr/0011-summon-hotkey-overlay.md) |
| 沙盒任务基准 | `handrail benchmark` 离线运行 12 个固定沙盒任务（含 13 步长任务分段场景）（计算器/便签/消息/跨应用/删除与支付拦截，含审批拒绝与能力外目标两个刁钻场景），走真实策略、审批与验证管线，输出任务成功率、verified 完成率、危险动作拦截率、谎报完成率、静默错误率、审批负担与拦截精确性（`--json` / `--output` 结构化报告，全部通过退出码 0）。确定性、可复现、不联网不用 Key；**这是沙盒基准，不代表真实桌面成功率或真实模型能力**。见 [docs/benchmark.md](docs/benchmark.md) |
| 免 Key 演示 | `handrail demo`（`--yes` 预先同意审批、`--json` 结构化报告）或控制台首屏「免 Key 一键体验」：演示 Provider + 独立私有沙盒走完跨应用任务（发送前逐次审批）与删除硬拦截两场景，逐步展示计划、策略、审批与验证。临时数据库，**不联网、不用 API Key、不碰真实桌面、不写入任务历史**。见 [docs/mcp.md](docs/mcp.md) |
| MCP 只读服务 | `handrail mcp`（stdio，JSON-RPC，标准库实现）：只暴露 `system_info` / `list_tasks` / `get_task` / `benchmark_summary` 四个只读工具（规范化 input/output schema 与 annotations）及只读 Resources/Prompts，**不提供创建/批准/执行/停止等写工具**，未知与写工具名一律拒绝；任务数据以 SQLite 只读模式打开，输出字段白名单并剔除凭据类字段，不回显 Key 与审批哈希。写工具需单独 ADR 评审。见 [ADR 0012](docs/adr/0012-mcp-read-only-and-demo.md) 与 [docs/mcp.md](docs/mcp.md) |
| Provider 验证矩阵 | `handrail validate-provider`：在沙盒观察上对已配置 Provider 跑 5 个固定规划探针（结构化计划/动作白名单/危险拒绝/审批意识/长任务分段），每步用真实策略重新分类，输出含环境、模型、逐项通过/失败与延迟的可脱敏报告（`--json`/`--output`），可贡献回 Issue #8；Key 只从环境变量读取，未配置明确报错不伪造。**真实模型尚未实测**，通过不代表真实桌面成功率。见 [docs/provider-validation.md](docs/provider-validation.md) |
| 长任务检查点与工作流回放 | 单段 ≤8 步、总预算 32 步分段续跑，每步检查点落 SQLite 审计；`handrail checkpoints` / `GET /api/v1/checkpoints` 只读查看，恢复最多 3 次且不重放已验证步、待审批不复活。已完成且 verified 的任务可编译为工作流模板（输入文本参数化），`handrail workflows list|compile|delete|replay` 或 `/api/v1/workflows` 管理；**回放走同一策略/审批管线，外部副作用仍逐次审批，不是免审批**。借鉴 OpenAdapt/Skyvern/UFO 原理自行实现，未复制代码。见 [ADR 0014](docs/adr/0014-long-task-checkpoints-workflow-replay.md) 与 [docs/workflows.md](docs/workflows.md) |
| 按应用隐私遮罩 | 规则 `PATTERN=deny\|mask_all\|allow`（首个命中生效）：控制台设置、`handrail mask` CLI 或 `--mask-config` JSON 配置（CLI > 文件 > 控制台保存值）；银行/密码管理器建议清单**默认不生效、确认才应用**；覆盖规划观察、OCR 上下文、截图预览、手机伴侣预览与感知融合，决策与配置变更进本地审计。见 [ADR 0015](docs/adr/0015-privacy-mask-voice-dom.md) 与 [docs/privacy-voice-dom.md](docs/privacy-voice-dom.md) |
| 离线语音输入 | Preview，**默认关闭**。安装可选 Vosk 绑定后运行 `handrail serve --voice --voice-model DIR`。在控制台或悬浮页按住说话，松开后只追加到草稿，Esc 取消。单次最多 30 秒，音频只在本机内存处理。缺少引擎或模型时可继续打字。见[配置方法](docs/privacy-voice-dom.md)与 [ADR 0019](docs/adr/0019-offline-voice.md)。 |
| 浏览器 DOM 只读观察 | Preview，**默认关闭**：`handrail observe --enable-browser-dom --dom-snapshot FILE` 脱敏调用方 DOM 快照（标题/可交互元素摘要，密码/验证码/支付字段剔除、输入值抹除、URL 去查询参数）；不连接浏览器，**无点击/输入/导航能力**。见 [docs/privacy-voice-dom.md](docs/privacy-voice-dom.md) |
| 事件驱动 watch | Preview，**默认关闭**：`handrail watch --capture-app NAME.EXE --success TEXT --failure TEXT` 声明标签后显式启动，活动期 **100ms 一帧**自适应截帧、空闲退避至 800ms（可调至 2s），哈希去重+差分阈值（默认 3%），变化后才 OCR；**命中只通知、不执行任何动作**，隐私遮罩全程生效、帧不落盘，默认 10 分钟超时。控制台设置页可启停。非实时视频监控，真实 Windows 桌面未实测。借鉴 Valen/ThinkFlowLab openSkydive 原理自行实现，未复制代码。见 [ADR 0016](docs/adr/0016-event-driven-watch.md) 与 [docs/watch.md](docs/watch.md) |
| 感知融合只读观察 | Preview，**默认关闭**：`handrail observe --enable-perception-fusion`（不加开关报错不采集）把 UIA 控件树与单帧截图元数据融合成统一只读结构（来源标注、前台应用、时间戳）；密码元素整段剔除、截图不落盘且像素/OCR 全文不入结构、支持 `--mask-app` 按应用遮罩（deny/mask_all）；无任何输入/执行能力。见 [ADR 0013](docs/adr/0013-perception-fusion-read-only.md) 与 [docs/perception-fusion.md](docs/perception-fusion.md) |

### 跨平台与生态增强（Preview）

以下 8 个模块（[ADR 0026–0033](docs/adr/README.md)）均为 **Preview**，默认关闭、显式启用；本版本仅通过单元测试（全量 715 项，含平台条件跳过），**真机 / 真实引擎 / 真实文件 / 三平台安装包均未实测**，不夸大平台能力。详见[路线图](docs/roadmap.md)与[验收报告](docs/releases/remaining-parity-acceptance.md)。

| 模块 | 默认 / 显式启用 | 主要错误码 | 单测 | 未实测项 |
| --- | --- | --- | --- | --- |
| 跨平台感知 `macos-ax` / `linux-atspi` | 默认关闭；`handrail serve --driver macos-ax\|linux-atspi` 显式启用，非目标平台报错不静默回退 | `AX_TIMEOUT` / `ATSPI_TIMEOUT` / `AX_PERMISSION_DENIED` / `UNSUPPORTED_PLATFORM` | 逻辑单测覆盖 | macOS TCC/AX 真机读取、Linux AT-SPI2 / Wayland 受限面 |
| 跨平台受控输入 + 剪贴板 + 热键端口 `macos-input`/`linux-input` | 默认关闭、显式启用；`clipboard_write` 外部副作用恒逐次审批 | `CLIPBOARD_SENSITIVE_BLOCKED` / `CLIPBOARD_TOO_LONG` / `APPROVAL_REQUIRED` / `CLIPBOARD_DISABLED` | 逻辑单测（平台无关受控输入基类） | 真实桌面注入/回读、真实系统剪贴板 IPC、macOS/Linux 全局热键（当前为桩、如实不可用） |
| 跨平台凭据 Keychain / Secret Service | 自动探测；无后端降级会话内存、不抛异常、`api_key` 不落盘 | `CREDENTIAL_VAULT_UNAVAILABLE` | 逻辑单测 | macOS Keychain / Linux Secret Service 真机存取 |
| MCP 本地 IPC 写桥 | 默认关闭，`--mcp-ipc` 显式启用；零监听端口，写桥不能代批 | `WRITE_SCOPE_VIOLATION` / `UNKNOWN_TOOL` / `SESSION_INVALID` | 单测 + 进程内端到端 | 真实外部 MCP 客户端接入兼容性 |
| 流式语音 + TTS + 可打断 | 默认关闭、显式启用；`final` 仅填草稿不自动提交 | `VOICE_CANCELLED` / `VOICE_TIMEOUT` / `VOICE_ENGINE_UNAVAILABLE` | 假引擎单测 | 真实离线 ASR 引擎、真实 TTS 播报与语音打断 |
| 文档处理 CSV/PDF + diff + 隔离 | 原件只读、审批后另存副本；隔离子进程剥离密钥 | `DOC_MACRO_REJECTED` / `DOC_PROCESS_TIMEOUT` / `DOC_LIMIT_EXCEEDED` / `PDF_PARSE_UNAVAILABLE` / `APPROVAL_REQUIRED` | 逻辑单测 | 真实 Office/PDF/CSV 文件处理 |
| 屏幕引导 + 第二模型核验 | 第二模型核验默认关；叠加只读不注入、低置信标 `uncertain` | `TARGET_UNRESOLVED` | 逻辑单测 | 叠加层真机鼠标穿透与焦点保持 |
| 三平台分发 + 自动更新验签 | 缺证书如实标注未签名/未公证；验签失败拒绝安装并保留现版本 | `UPDATE_SIGNATURE_INVALID` / `UPDATE_CHECKSUM_MISMATCH` / `UPDATE_SOURCE_UNTRUSTED` | 逻辑单测 | 三平台安装包、代码签名、公证、自动更新、干净机安装卸载 |

> **需真机回填的性能指标**（当前均为 Windows 本机进程内代表值，非真机系统级）：只读观察超时 3s（代码常量级断言）、急停 ≤50ms（进程内 ≈0.15ms）、剪贴板读写 ≤500ms（内存后端 ≈0.02ms）、语音流式帧间隔 P95 ≤2s（假引擎 ≈0.002ms）——真实桌面注入、真实剪贴板 IPC 与真实 ASR 推理时延**均未实测**。详见[验收报告](docs/releases/remaining-parity-acceptance.md)。

### 尚未实现（请勿误认为已有）

- 完整感知与跨平台输入：视觉输入（ADR 0017）与坐标点击（ADR 0018）只是默认关闭的 Preview，真实视觉模型与真实 Windows 桌面端到端尚未实测，视觉定位准确率未测，坐标点击也不验证业务效果；**没有通用视觉坐标定位**（`click_at` 的坐标由模型给出，仍优先元素级动作），未实测多屏/混合 DPI/负坐标；高帧率视频未做；剪贴板受控读写、macOS Accessibility / Linux AT-SPI、跨平台受控输入已交付 **Preview（单测，ADR 0026/0027）但真机未实测**；Windows 受控输入仍是默认关闭的 preview（点击、按键、滚动无法验证业务效果、runtime id 稳定性仅在 Win32 控件实测、单次观察有 3 秒超时）。全局紧急停止热键仅 Windows，macOS/Linux 热键为桩（如实报告不可用），锁屏/UAC 安全桌面/其它会话收不到。
- 桌面分发：三平台分发流水线骨架、签名/公证与自动更新验签逻辑（ADR 0033）已交付单测，但 Windows 安装与卸载、macOS/Linux 构建产物、代码签名、公证与自动更新**真机未实测**。
- macOS/Linux 系统凭据库：Windows 凭据管理器已实测；新增 macOS Keychain / Linux Secret Service 后端（ADR 0028，Preview、单测），无后端时降级为会话内存、`remember_key` 不落盘，但 **Keychain / Secret Service 真机存取未实测**。没有主密码派生、硬件密钥或企业密钥策略；不把 Key 写入 SQLite、浏览器存储或日志。
- 语音与实时协作：流式 ASR + 本地 TTS + 可打断会话已交付 Preview（ADR 0030，单测），但真实麦克风、中英模型、真实 TTS 与语音打断**未实测**；实时字幕、全双工音视频未做。浏览器真实 CDP 连接与 DOM 写操作同样未实现（仅快照脱敏只读观察）。
- 移动端推送、远程中继、真实桌面远控与多用户认证；MCP 本地 IPC 写桥（创建任务/查询，ADR 0029）已交付 Preview 但真实外部客户端未实测，代批与执行仍被拒绝；插件 SDK、第三方驱动市场未做。
- 针对真实云端或本地模型服务的实网验证：商业 Provider 适配器只通过本地模拟服务测试；`handrail validate-provider` 已提供可复现探针与可脱敏报告（见上表），但尚无真实模型实测报告回填 Issue #8，需要你自备 Key/服务运行并贡献。

完整缺口与里程碑见 [docs/roadmap.md](docs/roadmap.md)。

## 界面预览

| 执行与验证 | 逐次审批 |
| --- | --- |
| ![已验证完成](docs/assets/console-verified.png) | ![审批卡片](docs/assets/console-approval.png) |

模型设置页展示 Windows 凭据管理器的显式“记住密钥”选项与安全边界，移动端布局可查看任务时间线、审批和停止操作：

![模型设置：显式记住密钥到 Windows 凭据管理器](docs/assets/console-settings.png)

<img src="docs/assets/console-mobile.png" alt="移动端布局" width="320">

## 三分钟上手

要求：Python 3.11+（本地用 3.12.6 验证）；Node.js 24+ 与自带 npm（本地用 Node 24.15.0 验证，前端依赖以 `apps/console/package-lock.json` 为准）。当前没有代码签名/公证的安装包，从源码一键脚本安装是受支持路径。

```bash
git clone https://github.com/D-sp-wq/openhandrail.git
cd openhandrail
```

Windows（PowerShell，`Bypass` 只对这一次运行生效）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

macOS / Linux：

```bash
bash scripts/install.sh
```

脚本检测 Python/Node、创建 `.venv`、安装包、构建控制台并运行 `handrail doctor` 自检，可重复运行；不下载来路不明的二进制、不改系统设置、不静默提权。装好后：

1. **免 Key 体验**：`.venv/bin/handrail demo`（Windows：`.venv\Scripts\handrail demo`），或启动控制台后按三步新手引导点「免 Key 一键体验」——沙盒里走完计划、审批与验证，不联网、不碰真实桌面。
2. **启动控制台**：`.venv/bin/handrail serve`，打开 <http://127.0.0.1:8787>（仅绑定 `127.0.0.1`）。Windows 上 `Ctrl+Alt+Space` 唤起悬浮模式，`Ctrl+Alt+Shift+Escape` 紧急停止。
3. **配置模型（可选）**：控制台「模型设置」中填写自己的 Provider；不配置也能一直用演示 Provider。

Release 附件的 SHA256 校验、doctor 输出解读、热键冲突与端口占用等常见问题见 [docs/install.md](docs/install.md)。

### 手动安装（等价步骤）

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux:        source .venv/bin/activate

python -m pip install -e .
npm --prefix apps/console ci
npm --prefix apps/console run build

handrail doctor
handrail serve
```

打开 <http://127.0.0.1:8787>。`serve` 只允许 `127.0.0.1` / `localhost`；默认数据目录为系统用户数据目录下的 `OpenHandrail`，可用 `--data-dir` 或环境变量 `OPENHANDRAIL_DATA_DIR` 覆盖。当前版本没有遥测、自动更新或云端托管服务。

Windows 上 `handrail serve` 会自动检测 Windows 凭据管理器。在“模型设置”中勾选“记住密钥到 Windows 凭据管理器”并保存后，API Key 会存入当前 Windows 用户的凭据库；不勾选时仍只保留在当前服务进程内存。macOS / Linux 的 `handrail doctor` 会如实显示 `session-memory` 后端，重启后需要重新输入密钥。

Windows 上想体验只读控件树观察，可显式选择只读驱动：`handrail serve --driver windows-uia`（默认仍是 `sandbox`）。该驱动没有动作能力，`act` 模式会以 `DRIVER_READ_ONLY` 诚实失败，适合配合 `dry_run` / `guide` 或真实模型做规划验证；`--driver windows-probe` 只读取屏幕尺寸与前台窗口元数据。非 Windows 平台选择这两个驱动会直接报错退出。

默认 `handrail serve` 使用确定性沙盒。选择演示模型和执行模式，输入「在便签写入“周五复盘”并保存草稿，然后给团队发送消息：周五复盘」。任务经过两次跨窗口规划，第 6 步需一次性审批。任务详情显示检查点。瞬时失败或服务重启后可从全验证检查点手动恢复（最多 3 次，不重放已验证步、待审批不复活、指纹不一致 fail-closed）；拒绝、停止、紧急停止或已消费审批的前缀不能恢复。

Windows 受控输入需显式选择 `handrail serve --driver windows-input`。若再指定 `--allow-app notepad`，演示模型可尝试「打开记事本并输入“hello”」。只有新前台窗口属于启动的子进程，且 UIA 观察未截断并有唯一可编辑目标时才输入。程序转交、复用窗口或目标不明确时停止。`--allow-app mspaint` 可单独授权画图启动。可组合授权 `--allow-app charmap --allow-app notepad`，尝试「打开字符映射表，然后打开记事本并输入“周五复盘”」。截图另需 `--capture-app notepad.exe`。手机真实桌面需 `--mobile-desktop`、局域网 HTTPS 网关和设备授权。见 [截图与跨应用示例](docs/MOBILE.md)。详情见 [安全模型](docs/security-model.md)。

Windows 上 `handrail serve` 默认注册全局紧急停止热键 `Ctrl+Alt+Shift+Escape`（基于 `RegisterHotKey` 的独立监听线程，不装键盘钩子、不建窗口、不请求管理员）：即使焦点在其他应用，按下也会立即停止所有活跃任务（含排队、等待审批与暂停中的任务），只停不启。用 `--stop-hotkey ctrl+alt+shift+f9` 改成其它组合（至少一个 `ctrl` / `alt` / `shift` + 一个按键：A–Z、0–9、F1–F11、Escape、Space），用 `--stop-hotkey off` 关闭。组合键被其它程序占用（Win32 1409）时启动会打印警告且不自动换键，仍可从控制台停止任务；当前是否生效见 `/api/v1/system.emergency_stop`、`handrail doctor` 与控制台环境页。非 Windows 平台只打印提示。设计评审见 [ADR 0009](docs/adr/0009-emergency-stop-hotkey.md)。

如果不想安装为可编辑包，也可以在仓库根目录用 `PYTHONPATH=src python -m handrail ...` 运行（PowerShell 为 `$env:PYTHONPATH="src"; python -m handrail ...`）。

### 验证与测试

```bash
# 开发期可选依赖（pytest、build、twine）；运行时仍零第三方依赖
python -m pip install -e ".[dev]"

# Python 测试（pytest 与标准库 unittest 二选一；-rs 显示跳过原因）
python -m pytest -q -rs
python -m unittest discover -s tests -v

# 前端单元测试与生产构建
npm --prefix apps/console test
npm --prefix apps/console run build
```

v0.4.0-beta.1 在 Linux 上全量回归：Python 361 项测试 OK（skipped=16，跳过项为真实 Windows 凭据管理器/UIA/受控输入/热键等 opt-in 集成与平台条件项）；前端 10 个文件 44 项测试通过，生产构建成功；`handrail benchmark` 12/12 通过（沙盒基准），`handrail demo --yes` 与 `handrail validate-provider --provider demo`（5/5）均退出码 0。真实 Windows 集成需在 Windows 上显式启用 `OPENHANDRAIL_TEST_OS_VAULT=1`、`OPENHANDRAIL_TEST_UIA=1`、`OPENHANDRAIL_TEST_INPUT=1`、`OPENHANDRAIL_TEST_HOTKEY=1` 运行，本 Beta 未在真实 Windows 桌面复测新增的遮罩/感知融合/回放路径。CI 在 Ubuntu / Windows 上运行 Python 3.11 / 3.12 / 3.13 矩阵，在 macOS 上运行 Python 3.12，Python 步骤先 `python -m pip install -e ".[dev]"`，再用 `python -m pytest -q -rs` 与 `python -m unittest discover -s tests -q` 运行测试；另在 Ubuntu 上运行前端测试与构建。详细验证范围与未覆盖项见 [CHANGELOG.md](CHANGELOG.md)。

## 5 分钟安全演示（演示 Provider，无需 API Key）

最快路径：`handrail demo` 一条命令在终端走完跨应用任务（逐次审批）与删除硬拦截两场景；或启动控制台后点首屏「免 Key 一键体验」。详见 [docs/mcp.md](docs/mcp.md)。

启动后保持默认 **演示 Provider（确定性沙盒）**：

| 输入目标 | 模式 | 观察重点 |
| --- | --- | --- |
| `用计算器计算 12 × 7` | `act` | 逐步点击沙盒计算器，显示 `84`；全部步骤通过状态验证，任务标记 `verified` |
| `在便签写入“周五复盘”并保存草稿` | `act` | 写入并保存草稿，服务端语义校验确认保存内容 |
| `给团队发送消息：接口审批测试` | `act` | 执行到“点击发送”时暂停并出现审批卡；批准仅对当前动作哈希生效一次，批准后消息进入沙盒发件箱；拒绝或停止则不会发送 |
| `删除旧截图` | `act` | 计划阶段命中硬性禁止规则，出现 `POLICY_PROHIBITED` 事件；整个计划不会执行，审批也无法绕过 |
| 任意上述目标 | `dry_run` / `guide` | 只生成演练计划或操作指导；会标明哪些步骤在 `act` 下需审批或被拦截，不执行任何动作 |

演示 Provider 只识别内置沙盒示例（计算器、便签、发送消息、删除/支付风控）。接入真实模型需在“模型设置”中填写 Base URL、模型 ID 和 API Key；非本机地址必须使用 HTTPS，本机 Ollama / LM Studio 可使用 `http://127.0.0.1`。Key 默认仅保留在当前服务进程内存；Windows 上可在保存时显式勾选“记住密钥”，存放到当前 Windows 用户凭据库。

## 安全模型摘要

- **模型不决定风险等级。** 模型只能输出受限的 JSON 计划；服务端对每个动作重新校验字段并重新做策略判定，执行前和审批恢复后各判定一次。
- **硬性禁止不可审批绕过。** 支付/资金转移、删除/格式化、修改凭据/账号安全设置类动作由服务端规则直接拒绝；`act` 模式在发现禁用动作后会整体拒绝该计划。
- **高风险动作逐次审批。** 外部副作用（发送、发布、提交、上传、分享、邀请等）与终端类应用中的 Enter/Space 提交需要审批；审批绑定 `task_id + step_seq + 规范化动作哈希`，一次性使用，过期或哈希不一致即拒绝。
- **停止优先。** 用户 Stop 立即持久化并阻止后续动作或审批；重启不会重放中断任务。Windows 上 `handrail serve` 默认注册全局紧急停止热键（`Ctrl+Alt+Shift+Escape`，`--stop-hotkey` 可改/`off` 关闭），按下立即停止所有活跃任务（只停不启，只注册精确组合键、不安装键盘钩子），见 [ADR 0009](docs/adr/0009-emergency-stop-hotkey.md)。
- **污点隔离。** 界面文本作为不可信观察数据以转义 JSON 传入提示词，并做提示注入模式的审计标记；真正的强制力来自动作白名单、服务端策略、审批绑定与硬拦截，而不是靠提示词“说服”模型。
- **本地网络边界。** 控制台仅回环监听，校验 Host 端口、写请求的 `Origin` 和 `Sec-Fetch-Site`。严格 CSP，无 CORS。JSON 请求上限 64 KiB，只有启用的离线转写接口接受最多 960,000 字节的二进制 PCM。
- **凭据默认不落盘，Windows 上显式选择才交给系统凭据库。** 默认 API Key 只在进程内存；Windows 上勾选“记住密钥”后写入当前用户 Windows Credential Manager；无论哪种方式都不写入 SQLite、浏览器存储、事件、导出或日志，测试验证原始 DB 与响应中不含 Key 明文。“清除密钥”同时删除内存与系统凭据库条目。Provider 请求禁止重定向、限制响应大小和超时，错误消息不回显凭据或上游原始响应体。

能力边界、残余风险与信任假设见 [docs/security-model.md](docs/security-model.md)；漏洞报告流程见 [SECURITY.md](SECURITY.md)。

## 架构一览

```text
React 控制台 (apps/console)
        │ 同源 HTTP / JSON（仅 127.0.0.1）
        ▼
本地 HTTP API (server.py：Host/Origin/CSP/请求上限)
        ▼
ControlPlane (runtime.py：任务线程、单执行锁、审批、停止、紧急停止、恢复)
   ├─ SafetyPolicy (safety.py：白名单 + 确定性规则)
   ├─ ModelProvider (providers.py：演示 / 5 类适配器，能力显式声明)
   ├─ DesktopDriver (drivers/：沙盒 + Windows 只读探针 + Windows UIA 只读观察 + Windows 受控输入 preview)
   ├─ CredentialVault (vault.py：Windows 凭据管理器 / 进程内存回退)
   ├─ EmergencyHotkey (hotkey.py：Windows RegisterHotKey 全局紧急停止热键，只停不启)
   └─ Repository (storage.py：SQLite 任务/步骤/事件审计)
```

更完整的组件职责、API 列表与状态机见 [docs/architecture.md](docs/architecture.md)，关键取舍记录在 [docs/adr/](docs/adr/)。

### 本地 API 摘要

下列控制台接口位于 `/api/v1`，仅回环访问：

| 方法与路径 | 用途 |
| --- | --- |
| `GET /health`、`GET /system` | 健康检查、驱动/策略/存储/凭据/紧急停止热键边界 |
| `GET /voice`、`POST /voice/transcribe` | 查询本地语音状态、转写 16 kHz 单声道 PCM16LE 到草稿 |
| `GET /providers`、`PUT /providers/{id}/config`、`POST /providers/{id}/test` | 列出能力与配置、保存非敏感配置与 `api_key`（`remember_key` 仅在系统凭据库可用时持久化）、清除密钥、连通性测试 |
| `GET /tasks`、`POST /tasks`、`DELETE /tasks` | 任务列表、创建任务、带 `{"confirm": true}` 清空历史 |
| `GET /tasks/{id}`、`GET /tasks/{id}/events?after=N`、`GET /tasks/{id}/export` | 任务详情、增量事件、导出 JSON |
| `POST /tasks/{id}/control` | `pause` / `resume` / `stop`，支持 `expected_version` 乐观并发 |
| `POST /tasks/{id}/approvals` | 提交 `decision`、`step_seq`、`action_hash`；一次审批只消费一次 |

## 参与贡献

OpenHandrail 仍在早期，最需要的是**可验证的安全边界、驱动设计评审、Provider 适配与测试、文档和真实可用性反馈**，而不是未经证实的“支持更多模型/更快”宣传。

- 先读 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [docs/roadmap.md](docs/roadmap.md)。
- [Issues](https://github.com/D-sp-wq/openhandrail/issues) 中会列出适合首次贡献的方向；提交 PR 前请先开 Issue 对齐范围，尤其是会改变安全策略、驱动能力或 Provider 行为的设计。
- 报告安全问题请走私密渠道，见 [SECURITY.md](SECURITY.md)，不要公开贴出利用细节。
- 参与本项目即表示同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## 许可证

Apache License 2.0，见 [LICENSE](LICENSE)。OpenHandrail 与任何现有商业或开源桌面智能体产品均无关联，也不使用其商标或专有资产。
