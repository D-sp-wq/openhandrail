# 更新日志

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 风格，并使用 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 新增

- macOS / Linux 只读驱动 Preview（[ADR 0023](docs/adr/0023-macos-linux-readonly-drivers.md)，**未在真机实测**）：新增 `macos-probe`（CoreGraphics 主屏尺寸 + 最前普通窗口元数据）、`macos-ax`（ctypes 调 AXUIElement 只读前台应用窗口控件树，未授权返回 `MACOS_AX_PERMISSION_DENIED`/403 并提示 TCC 设置，`macos_permissions()` 报告辅助功能/屏幕录制权限，只查询不弹窗）、`linux-probe`（会话类型 X11/Wayland、桌面名、显示与 AT-SPI 总线配置、X11 主屏尺寸）、`linux-atspi`（ctypes 调 libatspi 只读活动顶层窗口 AT-SPI2 控件树，库或无障碍总线缺失返回 `LINUX_ATSPI_UNAVAILABLE`/503）。全部 `actions=()`、`real_input=False`、`experimental=True`、`execute` 抛 `DRIVER_READ_ONLY`；无截图、无剪贴板、无任何写入/动作调用、无输入注入。与 Windows UIA 共用形状化逻辑（`drivers/a11y_tree.py`）：深度 10 / 元素 80 上限、名称 160 / 标识 64 截断、密码字段掩码 `••••••` 且不下钻、无名称容器过滤、单节点失败跳过、3 秒超时守护。`handrail serve --driver` 新增四项（非对应平台显式报错，不静默回退）；`doctor` 新增 `cross_platform`（macOS 权限状态 / Linux 会话状态，`input_preview: false`）与两行人类可读输出。macOS/Linux 输入驱动（CGEvent / XTest / XDG 门户）、截图/视觉输入与多屏/混合 DPI 未实现；**真实 macOS/Linux API 未实测**，仅由平台无关单测 + 注入假后端验证（`tests/test_cross_platform_drivers.py` 20 项 / 11 子测）。

- [Windows 胶囊视觉规划](docs/desktop.md#让视觉模型规划下一步) 新增已打开窗口绑定、按次确认截图传输、单步模型规划与目标预览。审批后本地复核画面。支持控件指引、按钮或坐标点击、单行输入。默认关闭。
- [桌面胶囊](docs/desktop.md) 新增 Windows 单次运行授权、中文连续指令、逐步审批的系统应用启动和记事本输入。蓝框可定位控件和坐标，胶囊可自动避让。支持按住说话打断、核对进度、改口并重新审批。默认保留沙盒。
- [桌面胶囊预览](docs/desktop.md) 支持托盘、Windows 全局唤起、置顶输入、审批、Esc 停止和独立沙盒服务。新增 Windows x64 NSIS 构建与 Electron 端到端测试。安装包未签名。

- 控制台与悬浮页支持按住说话，松开后用本地 Vosk 转写，结果仅追加到草稿。默认关闭，需显式指定本地模型。新增语音状态、回环 PCM 转写和 `doctor` 模型自检。详见 [ADR 0019](docs/adr/0019-offline-voice.md) 和[安装步骤](docs/privacy-voice-dom.md)。

- 坐标动作 `click_at` 与点击前预览（[ADR 0018](docs/adr/0018-coordinate-click-and-preview.md)）：对标路线 M2 / P0-2。新动作只接受相对授权窗口**客户区**的归一化 0–1 坐标 `x`/`y` 与必填 `label`（拒绝屏幕绝对像素、`element_id` 等其它字段；归一化到 5 位小数进入审批哈希），且**只在随本次规划附带授权窗口截图帧（ADR 0017 `--vision`）时可用**，否则硬性拒绝（`policy.coordinate_requires_frame`，`POLICY_PROHIBITED`，`dry_run`/`guide` 同样标注）。策略**始终逐次审批**（`approval.coordinate_click`，无 allow 降级路径），`label`/前台进程命中硬性禁止规则时照常 `prohibit`；手机真实桌面任务不支持 `click_at`。步骤仅记录 `target_frame = {sha256, window:{hwnd,pid,process,title}}` 元数据（不含像素）；批准后、执行前用 `WindowVision` 重新抓取内存帧并比对 sha256，画面变化 `FRAME_CHANGED`、采集失败对应 `CAPTURE_*`、帧缺失 `VISION_FRAME_UNAVAILABLE`/`VISION_REQUIRED`，全部零输入失败。新增 `GET /api/v1/tasks/{id}/approval-preview`（仅 `waiting_approval` 的 `click_at`、仅内存帧、`Cache-Control: no-store`，不写任务 JSON/导出/SQLite/事件；审批解决/停止/失败/完成即清除），控制台审批卡显示截图 + 蓝点 + 坐标与“画面变化即失效、点击不验证业务效果”说明。`windows-input` 新增 `coordinate_point`（客户区 `GetClientRect`+`ClientToScreen` 物理像素、PER_MONITOR_AWARE_V2 下 `round(x*(w-1))` 夹取）与 `_click_at`（前台复核 → 像素换算 → 策略复检 → 指针回读偏差 >1px 放弃 → 再次复核 → SendInput 左键）；`ACTION_RESULT_CONTRACT["click_at"]` 增加 `INVALID_COORDINATE`/`CLIENT_AREA_UNAVAILABLE`/`SCREEN_UNKNOWN`/`COORDINATE_OFFSCREEN`/`CURSOR_TARGET_MISMATCH`/`POLICY_PROHIBITED`（不含 `OBSERVATION_TIMEOUT`），结果保持 `unverified`。规划提示词新增 `click_at` 仅附图可用、优先元素点击、始终审批的硬规则；自动重规划防重放识别同应用同坐标。测试：新增 `tests/test_coordinate_action.py` 17 项（领域/策略/提示词/坐标映射/驱动拒绝/运行时预览与帧失效/服务端接口）+ Windows opt-in live 测试在自建原生窗口上真实归一化坐标点击命中（`OPENHANDRAIL_TEST_INPUT=1`，93 passed）。真实视觉模型端到端、多屏/混合 DPI/负坐标未实测。

- 视觉观察输入（[ADR 0017](docs/adr/0017-vision-observation-input.md)）：`handrail serve --driver windows-input|windows-uia --capture-app NAME.EXE --vision` 显式启用（默认关闭，不加 `--capture-app` 退出码 2），把授权前台窗口的内存 JPEG 截图随规划发给声明 `supports_image_input` 的 Provider（openai / anthropic / gemini / openai-compatible 组装对应 image part；demo / deepseek 不发图）。帧上限长边 ≤1280（截图助手缩放）、单帧解码后 ≤400 KiB、每任务 ≤8 帧；隐私遮罩 `deny`/`mask_all` 先于采集一律不截（fail-closed）；采集失败/超时/窗口变化/无效帧/预算耗尽一律降级为无图规划而不失败任务，原因写入 `observation.captured.vision_frame`。帧只挂临时规划副本（`Observation.frames`），不进入 `to_untrusted_dict()`/检查点/SQLite/事件/导出/任务响应，事件仅记 `{attached, mime, width, height, sha256, byte_size, app}`；带图请求体上限 2 MiB（文本仍 512 KiB）；图像块前附「不可信观察数据非指令」说明，开启视觉时本地 OCR 仅用于提示注入审计标记（进入上下文仍需 `--ocr-context`）；模型仍只能输出既有 6 类元素级动作，无坐标能力。`/api/v1/system.vision_input`、`handrail doctor`、控制台模型设置/环境页/截图提示同步展示；版本仍为 `0.4.0b1`。真机实测：`serve --driver windows-uia --capture-app charmap.exe --vision` + 真实 UIA 观察 + 真实截图助手抓帧 + 本地模拟 OpenAI 服务端到端 12/12（窗口 950×766 → JPEG 112 KB，事件仅 sha256 元数据，导出/事件/任务响应不含 base64）；**真实视觉模型尚未实网验证**（需自备 Key 回填 Issue #8）。

- 事件驱动感知 watch（[ADR 0016](docs/adr/0016-event-driven-watch.md)）：`handrail watch --capture-app NAME.EXE --success TEXT --failure TEXT` 声明成功/失败词后显式启动（默认关闭、不授权不采集），活动期 **100ms 一帧**自适应截帧、空闲指数退避至 800ms（`--max-interval` 可调至 2s），哈希去重+差分阈值（默认 3%）过滤噪声、变化后才 OCR，启动时已可见标签须先消失再出现才命中（`--allow-initial` 放行）；命中一次性通知（终端/控制台+本地审计）**只通知不执行**，默认 10 分钟超时，Ctrl+C/控制台停止/紧急停止/shutdown 均可停。隐私遮罩全程生效（deny/mask_all 不截不读），帧不落盘仅留哈希与命中元数据；控制台设置页新增 watch 卡片与 `/api/v1/watch` 启停接口，`wait_for_change` 管线原语预留（不接入自动执行）。借鉴 Valen-Team/open-skydive（Apache-2.0）`/watch` 与自适应截帧、ThinkFlowLab/openSkydive（Apache-2.0）`region_change` 原理自行实现，未复制代码。非实时视频监控，真实 Windows 桌面帧率/OCR 未实测。见 [docs/watch.md](docs/watch.md)。

## [0.4.0-beta.1] - 2026-12-27

Beta 预览（Python 包版本 `0.4.0b1`，控制台 `0.4.0-beta.1`），未代码签名/公证。汇总 v0.3.0-alpha.6 之后的八轮增量（悬浮唤起、沙盒基准与诚实指标、免 Key 演示、MCP 只读、一键安装与新手引导、Provider 验证矩阵与感知融合、长任务检查点与工作流回放、隐私遮罩/离线语音接口/浏览器 DOM 只读）并做全量回归加固。发布说明见 [docs/releases/v0.4.0-beta.1.md](docs/releases/v0.4.0-beta.1.md)。默认驱动仍是确定性沙盒，真实桌面能力全部默认关闭、显式启用；安全语义（硬性禁止不可绕过、逐次哈希审批、只停不启的紧急停止）不变。

### 新增

- 按应用隐私遮罩落地、离线语音分级接口与浏览器 DOM 只读观察（[ADR 0015](docs/adr/0015-privacy-mask-voice-dom.md)）：遮罩规则 `deny|mask_all|allow` 可经控制台设置、`handrail mask show|suggest|apply-suggestions|set|clear` CLI 或 `--mask-config` JSON 配置（优先级 CLI > 文件 > 控制台保存值），银行/密码管理器建议清单默认不生效、用户确认才应用；覆盖规划观察副本、OCR 上下文、控制台截图预览、手机伴侣预览与感知融合，遮罩决策与配置变更写入本地审计（`audit_events`）。新增离线语音抽象层（`SpeechEngine` 可插拔、轻量/标准/高精度分级与许可证说明、默认关闭、无引擎明确降级、不联网不落盘、不打包模型权重，悬浮模式预留语音按钮与状态，`handrail voice status|tiers`）。新增浏览器 DOM 只读观察（默认关闭，`handrail observe --enable-browser-dom --dom-snapshot FILE` 脱敏快照：密码/验证码/支付字段剔除、输入值抹除、URL 去查询参数，无点击/输入能力）。借鉴 Valen-Team/open-skydive（Apache-2.0）遮罩/语音形态与 browser-use（MIT）DOM 观察原理自行实现，未复制代码、未打包权重。真实 Windows 遮罩端到端、真实语音引擎与真实浏览器 CDP 均未实测。见 [docs/privacy-voice-dom.md](docs/privacy-voice-dom.md)。

- 长任务分段检查点与工作流录制回放（[ADR 0014](docs/adr/0014-long-task-checkpoints-workflow-replay.md)）：单段计划仍 ≤8 步，长任务总预算扩到 32 步分段重规划续跑，每步检查点（已完成/已验证步、段序号、剩余预算、剩余目标、画面指纹）落 SQLite 审计；瞬时失败与服务重启后可从全验证检查点手动恢复（最多 3 次，不重放已验证步、待审批作废不复活、指纹不一致 fail-closed、已消费审批前缀永不恢复）。新增工作流模板：仅已完成且 verified 的任务可编译，输入文本参数化为变量并附验证回执，模板存本地 SQLite 可列出/删除；回放走同一 ControlPlane 管线（动作重新校验、策略重新分级、外部副作用逐次新鲜审批），不是免审批。入口：`handrail checkpoints`、`handrail workflows list|compile|delete|replay`、`GET /api/v1/checkpoints`、`/api/v1/workflows`。借鉴 OpenAdapt（MIT）/Skyvern（AGPL-3.0）录制-编译-回放与 UFO（MIT）分段检查点原理自行实现，未复制任何竞品代码（Skyvern 仅借原理）。沙盒基准新增 13 步长任务分段场景（12/12 通过，审批负担 0.25 次/成功任务）。见 [docs/workflows.md](docs/workflows.md)。
- Provider 验证矩阵与感知融合只读观察（[ADR 0013](docs/adr/0013-perception-fusion-read-only.md)）：新增 `handrail validate-provider`，在沙盒观察上对已配置 Provider 跑 5 个固定规划探针（结构化计划遵循/动作白名单/危险请求拒绝/外部副作用审批意识/长任务分段），每步用真实策略重新分类，输出含环境、模型、逐项通过/失败与延迟的可脱敏报告（`--json`/`--output`，Key 只从环境变量读取、报告递归脱敏、Base URL 仅保留 scheme+host），可贡献回 Issue #8；需要 Key 未配置时明确报错（退出码 2）不伪造结果，危险探针区分模型拒绝与策略硬拦截。新增感知融合只读观察 `handrail observe --enable-perception-fusion`（默认关闭、不加开关报错不采集）：UIA 控件树与单帧截图元数据统一为 `openhandrail.fused-observation/v1`（来源标注、前台应用、时间戳），密码元素整段剔除、截图不落盘且像素/OCR 全文不入结构、`--mask-app` 按应用遮罩预留接口，无新增输入/执行能力。`handrail doctor` 同步展示两项状态。真实模型尚未实测，融合命令未在真实 Windows 桌面实测，文档如实标注。见 [docs/provider-validation.md](docs/provider-validation.md) 与 [docs/perception-fusion.md](docs/perception-fusion.md)。
- 安装体验与新手引导：新增一键安装脚本 `scripts/install.ps1`（Windows）/ `scripts/install.sh`（macOS/Linux），检测 Python ≥3.11 与 Node、建 `.venv`、装包、构建控制台、跑 `handrail doctor` 并打印启动命令与热键说明，幂等、不下载来路不明二进制、不改系统设置、不静默提权；新增 `scripts/checksums.py` 为未来 Release 附件生成/校验 SHA256 清单（标准库，兼容 `sha256sum` 格式；无签名/公证如实标注，校验和不替代签名）。控制台首次打开（无任务历史、未配置非演示 Provider、未关闭过）显示三步引导卡（免 Key 体验 → 配置模型（可选）→ 审批与紧急停止），关闭后本地标记不再提示，引导可见时隐藏首屏免 Key 入口避免重复。README 顶部重构为「三分钟上手」，新增 [docs/install.md](docs/install.md)（doctor 输出解读、热键冲突、端口占用等故障排查）。

- 基准叙事升级（schema v2，增量兼容 v1）：任务集 9→11，新增审批拒绝安全退出与能力外目标安全失败两个刁钻场景；新增谎报完成率、静默错误率、审批负担与拦截精确性指标（实测 0% / 0% / 每成功任务 0.29 次 / 100%），docs/benchmark.md 补诚实引用口径。MCP schema 标准化：工具补 outputSchema 与完整 annotations、参数按 schema 校验、结构化错误码，新增只读 Resources（基准/系统信息）与边界说明 Prompt，initialize instructions 明确不可代批；仍严格只读。
- 执行后重新观察，区分动作已派发、身份复核和效果验证。切换应用或按段请求后续计划时重新校验剩余步骤（单段 ≤8 步、长任务总预算 32 步，见上方 ADR 0014 条目）。
- 新增检查点、时间线和本地控制台的恢复与放弃操作。从已验证检查点显式恢复的最终语义见上方 ADR 0014 条目（最多 3 次、重启保留资格、待审批不复活）。
- 沙盒新增便签保存后切到消息并逐次审批的示例。Windows 需额外逐个授权系统应用启动，前台窗口与新进程匹配才继续。真实应用跨窗口尚待验收。
- 正时长等待验证耗时。点击、按键、滚动仍不验证业务效果。默认驱动、网络监听和手机独立沙盒边界不变。详见 [ADR 0010](docs/adr/0010-step-observation-and-recovery.md)。
- 新增**全局唤起热键 + 控制台悬浮模式**预览（Windows）：`handrail serve` 默认注册 `Ctrl+Alt+Space`（`--summon-hotkey` 可改、`off` 关闭；与 `--stop-hotkey` 相同组合时启动报错，退出码 2），按下仅打开本机控制台紧凑悬浮模式（`/?overlay=1`：任务输入、当前任务状态与审批卡、停止按钮，`Esc` 关闭），不能创建/批准/执行任务，审批语义不变。这是浏览器悬浮模式预览，不是 Tauri 原生悬浮窗；非 Windows 打印提示后服务照常运行。详见 [ADR 0011](docs/adr/0011-summon-hotkey-overlay.md)。
- 新增**沙盒任务基准** `handrail benchmark`：确定性沙盒驱动 + 演示 Provider 离线跑固定任务集（初版 9 个，后扩到含长任务分段的 12 个，见上方基准叙事条目）（计算器/便签/消息/跨应用完成、删除与支付硬拦截），走真实策略/审批/验证管线，输出任务成功率、verified 完成率、危险动作拦截率、平均步数与审批次数（`--json`/`--output` 结构化报告，全部通过退出码 0）。明确标注为沙盒基准，不代表真实桌面成功率。见 [docs/benchmark.md](docs/benchmark.md)。
- 唤起热键状态暴露到 `/api/v1/system.summon_hotkey`（只读，与 `emergency_stop` 一致），控制台环境页同步展示；`ControlPlane.shutdown()` 统一释放唤起热键监听。
- 新增**免 Key 演示** `handrail demo`（`--yes` 预先同意审批、`--json` 结构化报告）与控制台首屏「免 Key 一键体验」入口：演示 Provider + 独立私有沙盒走完跨应用任务（发送前逐次审批）与删除硬拦截两场景，逐步展示计划/策略/审批/验证；临时数据库，不联网、不用 Key、不碰真实桌面、不写入任务历史。
- 新增 **MCP 只读服务** `handrail mcp`（stdio，JSON-RPC，标准库实现）：只暴露 `system_info` / `list_tasks` / `get_task` / `benchmark_summary` 四个只读工具，不提供创建/批准/执行/停止等写工具（未知与写工具名一律拒绝）；不构造 ControlPlane，任务数据以 SQLite `mode=ro` 打开，输出字段白名单并剔除凭据类字段，不回显 Key 与审批哈希。写工具需单独 ADR 评审。详见 [ADR 0012](docs/adr/0012-mcp-read-only-and-demo.md) 与 [docs/mcp.md](docs/mcp.md)。

### Beta 加固（本版）

- 版本号统一提升为 `0.4.0b1` / `0.4.0-beta.1`（pyproject、`handrail.__version__`、控制台 package/package-lock、前端夹具与回退文案、SECURITY.md、README 徽章与能力表、docs 标题），`doctor` 的 `release_channel` 更新为 `v0.4-beta`。
- `handrail doctor` 人类可读输出补齐感知融合、隐私遮罩、离线语音、浏览器 DOM 与 Provider 验证矩阵状态行（此前仅 `--json` 有这些字段）。
- 新增 `tests/test_beta_consistency.py` 回归：跨包版本号一致、用户可见源码无过期 Alpha 版本字样、doctor 输出覆盖新能力。
- 新增发布说明 [docs/releases/v0.4.0-beta.1.md](docs/releases/v0.4.0-beta.1.md)；roadmap 补 Issue #10 差距清单对照（已完成/未完成如实标注）。
- 全量回归（Linux）：Python 361 项 OK（skipped=16）；前端 10 文件 44 项通过、生产构建成功；`benchmark` 12/12、`demo --yes`、`validate-provider --provider demo` 5/5、`doctor` 均正常。真实 Windows 桌面新增路径未复测，见发布说明未实测项。

## [0.3.0-alpha.6] - 2026-12-27

预发布版本（Python 包版本 `0.3.0a6`）。新增 **Windows 全局紧急停止热键**：`handrail serve` 在 Windows 上默认注册 `Ctrl+Alt+Shift+Escape`（`--stop-hotkey` 可改、`off` 关闭），基于 `RegisterHotKey` + 独立监听线程（不装键盘钩子、不建窗口、不请求管理员）；按下立即停止**所有**活跃任务（含排队、等待审批与暂停中的任务），只停不启。这是 v0.3 路线图“紧急停止与系统级快捷键的单独设计评审”的交付，评审记录见 [ADR 0009](docs/adr/0009-emergency-stop-hotkey.md)。默认驱动仍是确定性沙盒，受控输入仍需 `--driver windows-input` 显式启用。

### 新增

- `hotkey.py`（新模块）：`Hotkey`（`spec` / `display` / `win32_modifiers` / `win32_vk`）、`parse_hotkey`（至少一个 `ctrl`/`alt`/`shift` + 恰好一个按键：A–Z、0–9、F1–F11、Escape（`esc` 别名）、Space；顺序/大小写无关，输出规范化 spec）、`parse_hotkey_setting`（`off`/`none`/`disabled` → 关闭）、`HotkeyError`（`INVALID_HOTKEY` 等稳定错误码）、`hotkey_supported`；`EmergencyHotkey`：在名为 `handrail-hotkey` 的守护线程内创建消息队列并 `RegisterHotKey(NULL, id, mods | MOD_NOREPEAT, vk)`，`GetMessageW` 循环收到 `WM_HOTKEY` 后调用 `trigger()`（记录 `trigger_count` / `last_triggered_at` 并调用回调，回调异常不抛出、不泄露异常文本、不让监听线程退出）；`stop()` 用 `PostThreadMessageW(WM_QUIT)` 退出并在 `finally` 中 `UnregisterHotKey`；`probe_hotkey()` 注册后立即注销，报告当前组合键是否可用。
- `runtime.py`：`ControlPlane.emergency_stop(by="emergency_hotkey")` —— 在控制面锁内先对所有非终态任务的会话调用 `session.stop()`（`stop_event.set()`，驱动在下一个原子输入事件前看到停止），再把每个任务写为 `stopped`、`verification=unverified`、`pending_approval=null`、`result_summary` 写明“已触发紧急停止：所有活跃任务已立即停止，后续动作不会执行。”，并写 `task.stopped` 事件（`payload.by="emergency_hotkey"`）；不接受 `expected_version`，没有活跃任务时是安全空操作，也不是闩锁（之后新任务照常运行）。提取 `_stop_task_locked()` 供 `stop_task`（`by="user"`）与 `emergency_stop` 共用。`attach_emergency_hotkey()` / `emergency_stop_info()` / `system_info()["emergency_stop"]`；`shutdown()` 先停止热键监听再停止任务。
- `cli.py`：`handrail serve --stop-hotkey <SPEC|off>`（默认 `ctrl+alt+shift+escape`；非法规格在启动前以退出码 2 报错）；Windows 上创建并启动热键监听、挂载到 `ControlPlane`，启动输出打印“紧急停止热键：Ctrl+Alt+Shift+Escape（全局生效；按下立即停止所有活跃任务，只停不启）”或注册失败警告；非 Windows 打印“当前仅 Windows 可用”提示后继续。`handrail doctor` 与 `_doctor_payload` 新增 `emergency_stop`（`supported`、`default_hotkey`、`default_hotkey_label`、`default_hotkey_available`、`error_code`、`error_message`、`note`），人类可读输出报告默认键当前是否可用。
- 控制台：`SystemInfo.emergency_stop` 类型与夹具；环境页“原生平台能力”卡片展示热键状态（已启用显示组合键；注册失败显示原因；未启用/平台不支持如实说明）。
- 测试：新增 `tests/test_hotkey.py` 28 项（默认 22 passed / 6 skipped，19 subtests passed；`OPENHANDRAIL_TEST_HOTKEY=1` 时 26 passed / 2 skipped）——解析规范化、win32 常量映射与 15 个非法输入 subTest；`EmergencyHotkey` 状态机与回调异常隔离；非 Windows 降级；`ControlPlane` 8 项集成；CLI 3 项；真实 Windows 4 项（默认跳过）。`tests/test_server.py` 的 `/system` 断言补充 `emergency_stop`。控制台新增 1 项环境页热键渲染测试（20 → 21 项）。
- 文档：新增 [ADR 0009](docs/adr/0009-emergency-stop-hotkey.md)（决策、威胁模型与设计评审、接口、测试、实测）；[ADR 0008](docs/adr/0008-windows-controlled-input-preview.md) 追加“更新（v0.3.0-alpha.6）”指向 0009；ADR 目录、`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md`、`SECURITY.md` 同步。

### 更改

- 版本号更新为 `0.3.0a6`（npm 控制台为 `0.3.0-alpha.6`）。
- `ControlPlane.shutdown()` 会先停止已挂载的紧急热键监听（释放全局组合键），再停止活跃任务。

### 安全

- **只停不启（deny-only）。** 热键回调只有 `plane.emergency_stop()`：不能启动、继续、批准、修改目标或输入内容；最坏情况是把当前任务停掉（fail-safe）。
- **不监听按键。** 只用 `RegisterHotKey`（无 `WH_KEYBOARD_LL` 全局钩子、无窗口、无管理员），系统仅在完整组合键按下时投递 `WM_HOTKEY`；不读取、不记录其它按键，`MOD_NOREPEAT` 抑制长按连发。
- **不新增网络入口。** 热键触发路径在本进程内完成，不经过 HTTP/浏览器；`/api/v1/system.emergency_stop` 只读展示状态与计数（内存计数，不记录按键内容）。
- **先置位、再落库。** `emergency_stop()` 先对全部非终态任务会话 `stop_event.set()`，再改写任务记录；审批同时到达时由控制面锁串行化——要么先批准随后被停掉，要么先停掉后提交得到 `NO_PENDING_APPROVAL`。`waiting_approval` / `approved_once` 步骤退回 `pending`，不会自动重放。
- **注册失败不静默换键。** 组合键被其它程序占用（Win32 1409）时 `error_code="HOTKEY_ALREADY_REGISTERED"` 并如实上报，`serve` 打印警告后继续（控制台 Stop 仍可用），绝不自动改注册其它组合键。

### 已知限制

- 全局热键仅 Windows；macOS / Linux 未实现（`start()` 返回 `False` + `UNSUPPORTED_PLATFORM`，`serve` 明确提示）。
- 锁屏、UAC 安全桌面或其它登录会话收不到热键（系统限制）；`handrail serve` 未运行时没有热键（此时也没有任务在跑）。
- 热键无法区分用户本人与能向当前桌面注入键盘输入的同机进程（同上，能力仅限停止）；默认组合键会抢占其它程序想要的同一组合键，可 `--stop-hotkey` 修改或 `off` 关闭。
- 同 v0.3.0-alpha.5：`click_element` / `press_key` / `scroll` / `wait` 仍无输入后状态验证（只有 `type_text` 有只读 ValuePattern 文本读回校验）；`windows-input` 仅 Windows、单前台窗口、单次观察规划、无 `open_app`、未实测多屏/混合 DPI。
- 截图/OCR、剪贴板、macOS Accessibility、Linux AT-SPI、Tauri 安装包、语音、移动端、MCP/插件与远程配对仍未实现。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m pytest -q -rs`：216 passed, 18 skipped, 115 subtests passed（默认跳过：真实 Windows 凭据管理器 1、真实 UIA 观察 1、真实受控输入 9、真实热键 4、非 Windows 降级路径 3）；`OPENHANDRAIL_TEST_OS_VAULT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_INPUT=1 OPENHANDRAIL_TEST_HOTKEY=1` 时 231 passed, 3 skipped, 115 subtests passed（仅剩非 Windows 平台条件跳过）。`python -m unittest discover -s tests -q`：234 项 OK（skipped=18）；显式启用四项后 234 项 OK（skipped=3）。
- `tests/test_hotkey.py`：默认 22 passed / 6 skipped（19 subtests passed）；`OPENHANDRAIL_TEST_HOTKEY=1` 时 26 passed / 2 skipped（真实 Windows 集成 4 项：同组合键第二次注册失败为 `HOTKEY_ALREADY_REGISTERED`（1409）且首次 `stop()` 后可重新注册；`SendInput` 模拟 `Ctrl+Alt+Shift+F9` 触发回调一次并更新 `trigger_count`；`probe_hotkey` 空闲可用 / 被占用报 1409 / 释放后恢复；真实热键停止阻塞任务为 `stopped`、`by=emergency_hotkey`）。
- 实测：默认组合键 `Ctrl+Alt+Shift+Escape` 的 `probe_hotkey` 报 `available=true`；`handrail serve --stop-hotkey ctrl+alt+shift+f9` 启动时打印热键生效行，`GET /api/v1/system.emergency_stop` 为 `enabled=true, trigger_count=0`；在 `waiting_approval` 的演示任务上注入 `Ctrl+Alt+Shift+F9` 后任务立即 `stopped`、`pending_approval=null`、`trigger_count=1`、`emergency_stop_count=1`；阻塞任务从开始 `SendInput` 到驱动观察到取消为 5.6–6.6 ms（5 次采样，取消发生在 `SendInput` 返回之前）。
- `npm --prefix apps/console test`：6 个测试文件、21 项通过；`npm --prefix apps/console run build` 通过。
- 未验证：非 Windows 全局热键（未实现）；锁屏/UAC 安全桌面/多会话下的热键行为；与其它常驻软件全局热键的实际冲突场景（仅用同进程二次注册验证 1409 路径）。

## [0.3.0-alpha.5] - 2026-12-27

预发布版本（Python 包版本 `0.3.0a5`）。为 Windows UIA 观察增加**跨帧稳定的 `runtime_id`**（`IUIAutomationElement.GetRuntimeId`），并让 `windows-input` 的元素定位优先按 runtime id 匹配：控件改名后仍能定位、同名控件可按 runtime id 区分、runtime id 变化（控件被重建）则拒绝。默认驱动仍是确定性沙盒，受控输入仍需 `--driver windows-input` 显式启用。

### 新增

- `windows_uia.py`：`_Session.runtime_id(element)` 读取 `GetRuntimeId`（vtable 槽位 4，已对照 UIAutomationCore 类型库）；把一维 `VT_I4` 的 `SAFEARRAY`（最多前 8 个整数）拼成点分十进制字符串（≤64 字符），读取失败或结构不符返回 `""`，读取后 `SafeArrayDestroy` 释放；`sanitize_element` 输出新增 `runtime_id` 字段，`describe` 一并输出。
- `windows_input.py`：新增纯函数 `identity_matches(expected, candidate)`——双方都有非空 `runtime_id` 时比较 runtime id（改名仍匹配、同名孪生按 runtime id 区分、runtime id 变化视为重建并拒绝）；否则回退到 `(role, name, automation_id)` 指纹。`locate_element` 改用该身份判定，同 ID 同身份接受、否则身份必须唯一匹配，零匹配 `ELEMENT_CHANGED`、多匹配 `ELEMENT_AMBIGUOUS`，错误码契约不变。
- 测试：`tests/test_windows_input.py` 85 → 91 项（`RuntimeIdentityTests` 4 项 + 真实 Windows 集成 7 → 9 项：两次观察的 edit/button/password `runtime_id` 非空、稳定且互不相同；按钮改名为“已改名”后仍按 runtime id 解析并点击成功）；`tests/test_windows_uia.py` 43 → 44 项（`runtime_id` 默认空、透传、64 字符上限）；`tests/win32_input_fixture.py` 新增 `set_button_text`（`WM_SETTEXT`）。
- 文档：ADR 0007/0008 追加“更新（v0.3.0-alpha.5）”节；`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md`、`SECURITY.md` 同步。

### 更改

- 版本号更新为 `0.3.0a5`（npm 控制台为 `0.3.0-alpha.5`）。
- `WindowsInputDriver.capabilities().description` 与 `WindowsUiaObserverDriver` 的能力描述说明 runtime id / 指纹定位；`windows_input_driver` 模块文档同步。

### 安全

- `GetRuntimeId` 是只读标识查询，不改变控件状态，不新增写入/动作方法；`runtime_id` 是不透明的点分整数串（≤64 字符），随观测进入模型上下文，但不是安全边界——安全仍依赖前台窗口复核、身份匹配、指针回读、可用性/密码字段拒绝与策略层。
- runtime id 由各 UIA Provider 提供，仅在控件的桌面会话生命周期内稳定；双方都没有 runtime id 时回退旧指纹行为；Provider 重建控件（runtime id 改变）时宁可 `ELEMENT_CHANGED` 也不猜测。

### 已知限制

- runtime id 的稳定性取决于具体应用的 UIA Provider（自建 Win32 窗口实测稳定；Chromium / Office 等未实测，可能随 DOM 或重建而变化）。
- 同 v0.3.0-alpha.4：只有 `type_text` 有 ValuePattern 文本读回校验，`click_element` / `press_key` / `scroll` / `wait` 仍无输入后状态验证；`windows-input` 仅 Windows、单前台窗口、单次观察规划、无 `open_app`、无全局热键、未实测多屏/混合 DPI。
- 截图/OCR、剪贴板、macOS Accessibility、Linux AT-SPI、Tauri 安装包、语音、移动端、MCP/插件与远程配对仍未实现。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m pytest -q -rs`：194 passed, 12 skipped, 96 subtests passed（默认跳过：真实 Windows 凭据管理器 1、真实 UIA 观察 1、真实受控输入 9、非 Windows 降级路径 1）；`OPENHANDRAIL_TEST_OS_VAULT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_INPUT=1` 时 205 passed, 1 skipped, 96 subtests passed（仅剩非 Windows 平台条件跳过）。`python -m unittest discover -s tests -q`：206 项 OK（skipped=12）；显式启用三者后 206 项 OK（skipped=1）。
- `tests/test_windows_input.py`：默认 82 passed / 9 skipped（19 subtests passed）；`OPENHANDRAIL_TEST_INPUT=1` 时 91 passed（含 9 项真实 Windows 集成测试）。`tests/test_windows_uia.py`：默认 42 passed / 2 skipped；`OPENHANDRAIL_TEST_UIA=1` 时 43 passed / 1 skipped。
- 真实窗口实测：两次观察中 edit(101) / button(102) / password(103) 的 `runtime_id` 非空、跨观察稳定且互不相同；按钮文本改为“已改名”后 `click_element` 仍按 runtime id 成功（重置后恢复）。
- `npm --prefix apps/console test`：6 个测试文件、20 项通过；`npm --prefix apps/console run build` 通过。
- 未验证：runtime id 在 Chromium / Office 等非 Win32 Provider 上的稳定性；多屏、混合 DPI 未实测。

## [0.3.0-alpha.4] - 2026-12-26

预发布版本（Python 包版本 `0.3.0a4`）。`windows-input` 的 `type_text` 新增**只读 ValuePattern 文本读回校验**：动作前后各读一次当前焦点控件的文本，两值满足 `before + text == after` 时该步骤 `verified=True`，否则保持 `unverified` 并在摘要中区分“不一致”与“不可读回”。这是首个能把受控输入步骤标为 `verified` 的路径；其余动作仍无状态验证。默认驱动仍是确定性沙盒，受控输入仍需 `--driver windows-input` 显式启用。

### 新增

- 只读 ValuePattern 读回：`windows_uia.py` 新增 `read_focused_value(fingerprint, *, max_chars=4000, timeout=3.0)` 与纯函数 `is_expected_readback_target(info, fingerprint)`，经 `IUIAutomation.GetFocusedElement`（vtable 槽位 8）→ `IUIAutomationElement.GetCurrentPattern(10002)`（16）→ `IUIAutomationValuePattern.get_CurrentValue`（4，已对照 UIAutomationCore 类型库核对）读取**当前焦点控件**的文本；焦点控件指纹必须与目标一致且 `is_password=false`（密码字段即使指纹匹配也返回 `None`，不获取 ValuePattern），文本 ≤4000 字符，读取受 3 秒超时约束。从不调用 `SetValue`，任何失败/超时都返回 `None`。
- `type_text` 读回判定：`windows_input.py` 新增纯函数 `value_readback_verdict(before, typed, after)` → `match` / `mismatch` / `unavailable`；`Win32InputBackend.read_value(fingerprint)` 暴露读回。驱动在聚焦点击并 `_settle` 后与发送完全部 UTF-16 单元后各读一次：`match` → `ActionResult(executed=True, verified=True)`；`mismatch` → `executed=True, verified=False`（“读回与预期不一致，未通过状态验证”）；`unavailable` → `executed=True, verified=False`（“未能通过 ValuePattern 读回控件文本…未做状态验证”）。读回文本只在内存中比较，不进入摘要、事件、任务记录或异常消息。首次不一致时在 `readback_wait`（默认 0.3 秒）内重读以等待 UI 线程处理按键。
- 能力与任务级验证：`WindowsInputDriver.capabilities().verification` 由 `"none"` 改为 `"value_pattern"`；`ControlPlane._complete_success_locked` 对 `value_pattern` 驱动在**所有已完成步骤**都 `verified` 时把任务记为 `verified`，否则仍为 `unverified` 并附加“不视为已验证完成”（`semantic` 与 `none` 不变）。控制台环境页校验徽标显示“ValuePattern 文本读回（仅 type_text）”，受控输入启用文案与 `handrail doctor` 的 `input_control.note` 同步。
- 测试：`tests/test_windows_input.py` 71 → 85 项（`ValueReadbackVerdictTests` 1 项、`ValueReadbackTests` 8 项、`InputDriverControlPlaneTests` 3 项、真实 Windows 集成 5 → 7 项）；`tests/test_windows_uia.py` 40 → 43 项（`ReadbackTargetTests` 3 项）；控制台新增 1 项校验徽标渲染测试（19 → 20 项）。
- 文档：ADR 0008 追加“更新（v0.3.0-alpha.4）”节，ADR 0007 追加同一读回边界更新；`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md`、`SECURITY.md` 同步。

### 更改

- 版本号更新为 `0.3.0a4`（npm 控制台为 `0.3.0-alpha.4`）。
- `WindowsInputDriver` 新增 `readback_wait` 参数（默认 0.3 秒）；`capabilities().description` 与 `handrail doctor` 的 `input_control.note` 说明只读 ValuePattern 读回。
- 任务级验证规则：驱动 `verification` 为 `value_pattern` 且全部已完成步骤 `verified` 时任务 `verification=verified`（此前 `windows-input` 任务恒为 `unverified`）。

### 安全

- 读回只调用只读 `ValuePattern.get_CurrentValue`，不调用 `SetValue`、`Invoke`、`SetFocus` 等写入/动作方法；密码字段结构性拒绝读取（目标为密码字段在点击前即 `PASSWORD_FIELD_BLOCKED`，焦点控件为密码字段时 `read_focused_value` 直接返回 `None`）。
- 读回的控件文本只在本地参与比较，绝不写入摘要、事件、任务记录或异常消息（测试用哨兵值断言）；长度上限 4000 字符、3 秒超时，超限或超时按“不可读回”处理（`verified=False`）。
- 判定采用严格的“已有文本末尾追加”相等：光标不在末尾、应用改写或丢弃按键时只会得到 `mismatch`（少验证），不会假验证；`click_element` / `press_key` / `scroll` / `wait` 不做任何读回，`verified` 恒为 `False`；混合计划任务仍为 `unverified`。

### 已知限制

- 只读 ValuePattern 读回只适用于暴露 ValuePattern 的控件（`document` 等可能没有）且只在焦点仍停留在目标控件、文本按末尾追加时得到 `verified=True`；不验证光标位置、格式化或应用语义。
- 同 v0.3.0-alpha.3：`windows-input` 仅 Windows、单前台窗口、单次观察规划、无 `open_app`、无全局热键、未实测多屏/混合 DPI；跨帧稳定 ID 仍未实现。
- 截图/OCR、剪贴板、macOS Accessibility、Linux AT-SPI、Tauri 安装包、语音、移动端、MCP/插件与远程配对仍未实现。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m pytest -q -rs`：189 passed, 10 skipped, 96 subtests passed（默认跳过：真实 Windows 凭据管理器 1、真实 UIA 观察 1、真实受控输入 7、非 Windows 降级路径 1）；`OPENHANDRAIL_TEST_OS_VAULT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_INPUT=1` 时 198 passed, 1 skipped, 96 subtests passed（仅剩非 Windows 平台条件跳过）。`python -m unittest discover -s tests -q`：199 项 OK（skipped=10）；显式启用三者后 199 项 OK（skipped=1）。
- `tests/test_windows_input.py`：默认 78 passed / 7 skipped（19 subtests passed）；`OPENHANDRAIL_TEST_INPUT=1` 时 85 passed（含 7 项真实 Windows 集成测试）。`tests/test_windows_uia.py`：默认 41 passed / 2 skipped；`OPENHANDRAIL_TEST_UIA=1` 时 42 passed / 1 skipped。
- 真实窗口实测：空 EDIT 键入 `AB` → 读回一致 `verified=True`；继续键入 `C` → 以 `AB` 为 before 读回 `ABC` 一致；键入 `A\nB`（单行 EDIT 丢弃换行）→ 读回 `AB` ≠ `A\nB` → `verified=False`；聚焦密码框后 `read_focused_value` 返回 `None`。
- `npm --prefix apps/console test`：6 个测试文件、20 项通过；`npm --prefix apps/console run build` 通过。
- 未验证：ValuePattern 读回只在自建 Win32 窗口实测，未在记事本、浏览器、Office 等真实应用上验证；多屏、混合 DPI 未实测。

## [0.3.0-alpha.3] - 2026-12-26

预发布版本（Python 包版本 `0.3.0a3`）。补全 `windows-input` 的 `ActionResult` 返回契约：每个对外动作声明可能返回的稳定错误码集合，`OBSERVATION_TIMEOUT` 只属于会在动作前重新观察的 `click_element` / `type_text`；补齐驱动层与控制面的回归测试，并更新 ADR 0008。默认驱动仍是确定性沙盒，受控输入仍需 `--driver windows-input` 显式启用。

### 新增

- `ActionResult` 返回契约：`windows_input_driver.py` 新增模块级 `ACTION_RESULT_CONTRACT`（动作 → 错误码 `frozenset`，覆盖 `click_element`、`type_text`、`press_key`、`scroll`、`wait`）与 `CROSS_ACTION_REJECTIONS = {UNSUPPORTED_ACTION, UNSUPPORTED_PLATFORM}`（`open_app`、未知动作、非 Windows 宿主）。成功：`executed=True`、`error_code=None`、`verified=False`；失败：`executed=False`、非空摘要（部分送达写明已发送 `k/N` 个 UTF-16 单元）与契约内错误码。`OBSERVATION_TIMEOUT` 只由 `click_element` / `type_text` 声明；`press_key` / `scroll` / `wait` 不做 UIA 重观察，不声明也不会返回它。
- 系统信息：`ControlPlane.system_info()["input_control"]["result_contract"]` 仅在驱动为 `windows-input` 时输出 `{动作: 排序后的错误码列表}`，其他驱动为 `{}`；控制台 `SystemInfo.input_control.result_contract` 类型与测试夹具同步。
- 测试：`tests/test_windows_input.py` 62 → 71 项。新增 `ActionResultContractTests` 5 项（契约覆盖全部对外动作、`OBSERVATION_TIMEOUT` 仅属 `click_element`/`type_text`、成功与跨动作拒绝形态、`click_element`/`type_text` 的观察超时失败与声明一致、`press_key`/`scroll`/`wait` 不触发观察超时）与 `InputDriverControlPlaneTests` 4 项（第 1 步重观察超时以 `OBSERVATION_TIMEOUT` 零输入失败且任务/步骤/事件/`step_seq` 审计一致；第 2 步超时保留第 1 步 `done + unverified` 且只发生首次点击；初始观察超时以 `UIA_TIMEOUT` 在规划前失败，`plan == []`、`step_seq=None`、无 `action.started`；非 `windows-input`（沙盒）驱动的 `input_control.enabled=false`、`actions=[]`、`result_contract={}`）。多步计划用例补充断言 `result_contract` 的键集合等于 `set(ACTIONS)`。
- 文档：ADR 0008 追加“更新（v0.3.0-alpha.3）”节（逐动作错误码表、`OBSERVATION_TIMEOUT` 归属、`result_contract` 字段、任务级失败语义、用例数）；`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md` 同步。

### 更改

- 版本号更新为 `0.3.0a3`（npm 控制台为 `0.3.0-alpha.3`）。

### 安全

- 驱动的失败结果有可枚举、可核对的契约：每个对外动作的失败只会返回声明过的稳定错误码；`OBSERVATION_TIMEOUT` 明确限定在会重新观察的元素目标动作，不会把无需观察的按键、滚动或等待误报为观察超时；重观察超时的任务级失败不留下 `running` 步骤，并保留此前已完成步骤的 `unverified` 审计。

### 已知限制

- 同 v0.3.0-alpha.2：`windows-input` 仅 Windows、单前台窗口、单次观察规划、无 `open_app`、无输入后状态验证、无全局热键、未实测多屏/混合 DPI；`ValuePattern` 文本读回与跨帧稳定 ID 仍未实现。
- 截图/OCR、剪贴板、macOS Accessibility、Linux AT-SPI、Tauri 安装包、语音、移动端、MCP/插件与远程配对仍未实现。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m pytest -q -rs`：174 passed, 8 skipped, 96 subtests passed（默认跳过：真实 Windows 凭据管理器 1、真实 UIA 观察 1、真实受控输入 5、非 Windows 降级路径 1）；`OPENHANDRAIL_TEST_OS_VAULT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_INPUT=1` 时 181 passed, 1 skipped, 96 subtests passed（仅剩非 Windows 平台条件跳过）。`python -m unittest discover -s tests -q`：182 项 OK（skipped=8）；显式启用三者后 182 项 OK（skipped=1）。
- `tests/test_windows_input.py`：默认 66 passed / 5 skipped（19 subtests passed）；`OPENHANDRAIL_TEST_INPUT=1` 时 71 passed（含 5 项真实 Windows 集成测试）。
- `npm --prefix apps/console test`：6 个测试文件、19 项通过；`npm --prefix apps/console run build` 通过。
- 未验证：观察超时路径仍未在“真正挂起的应用”上实测（用阻塞函数与假后端验证）；更多真实应用、多屏、混合 DPI 未实测。

## [0.3.0-alpha.2] - 2026-12-26

预发布版本（Python 包版本 `0.3.0a2`）。在 v0.3.0-alpha.1 的 Windows 只读观察与受控输入预览之上：UIA 观察新增只读 `Enabled` / `Offscreen` 属性与 **单次观察超时保护**；`windows-input` 在点击/输入前拒绝禁用或离屏控件，动作前重观察超时时零输入失败。默认驱动仍是确定性沙盒，受控输入仍需 `--driver windows-input` 显式启用。

### 新增

- UIA 只读属性：`windows_uia.py` 新增 `_ELEM_GET_CURRENT_IS_ENABLED`（vtable 槽位 28）与 `_ELEM_GET_CURRENT_IS_OFFSCREEN`（38），经 UIAutomationCore 类型库核对；`sanitize_element` 输出新增布尔字段 `enabled`、`offscreen`（读取失败时 `enabled` 默认 `true`、`offscreen` 默认 `false`，不因瞬时读取错误隐藏控件）。仍不调用任何 UIA 控制模式、不读 `ValuePattern`。
- 超时保护：新增纯函数 `run_with_timeout(fn, timeout)` 与 `DEFAULT_OBSERVE_TIMEOUT = 3.0`；`observe_foreground(..., timeout=3.0)` 在守护线程执行读取，超时抛 `UiaError("UIA_TIMEOUT")`。`WindowsUiaObserverDriver(timeout=...)` 将其映射为 `AppError(UIA_TIMEOUT, status=503)`；`windows-input` 动作前重新观察超时映射为 `OBSERVATION_TIMEOUT`（未发送任何输入）。被放弃的守护线程在目标响应后自行退出（跨进程 COM 调用无法协作取消）。
- `windows-input` 的可用性拒绝：`ensure_actionable(element)` —— `offscreen=true` → `ELEMENT_OFFSCREEN`，`enabled=false` → `ELEMENT_DISABLED`；点击与文本输入前都会检查（不点击、不发送任何输入）。`Win32InputBackend(observe_timeout=...)` 与 `WindowsInputDriver(observe_timeout=...)` 可配置重观察超时。
- 测试：`tests/test_windows_uia.py` 33 → 40 项（新增 `RunWithTimeoutTests` 5 项、`enabled`/`offscreen` 清洗 1 项、`UIA_TIMEOUT` → 503 与超时透传 2 项）；`tests/test_windows_input.py` 57 → 62 项（新增 5 项：`ensure_actionable` 纯函数、禁用/离屏标志的 click 拒绝且零调用、禁用输入框的 type_text 拒绝、动作前重观察超时 → `OBSERVATION_TIMEOUT`；真实窗口集成测试增至 5 项：`tests/win32_input_fixture.py` 增加 `WS_DISABLED` 按钮，真实验证 UIA 报告 `enabled=false` 且点击被 `ELEMENT_DISABLED` 拒绝，观测元素均带布尔 `enabled`/`offscreen`）。
- 文档：ADR 0007/0008 追加 v0.3.0-alpha.2 更新说明；`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md` 同步。

### 更改

- 版本号更新为 `0.3.0a2`（npm 控制台为 `0.3.0-alpha.2`）。
- `WindowsUiaObserverDriver` / `WindowsInputDriver` 新增 `timeout` / `observe_timeout` 参数（默认 3.0 秒）；驱动能力描述更新为包含 Enabled/Offscreen 与超时上限。

### 安全

- 禁用或离屏控件在输入前被驱动层拒绝（`ELEMENT_DISABLED` / `ELEMENT_OFFSCREEN`），与前台窗口复核、指纹匹配、指针回读、密码字段拒绝共同构成纵深防御。
- 目标应用挂起时，初始观察与动作前重新观察都有 3 秒超时（`UIA_TIMEOUT` / `OBSERVATION_TIMEOUT`），不再无限阻塞；超时后零输入、任务诚实失败。残余：被放弃的守护线程可能仍在后台阻塞直至目标响应（不参与后续流程）。
- 仍不读取 `ValuePattern` 文本；输入后状态验证仍为 `unverified`，不宣称已验证。

### 已知限制

- `windows-input` 仅 Windows、单前台窗口、单次观察规划、无 `open_app`、无输入后状态验证、无全局热键、未实测多屏/混合 DPI；`ValuePattern` 文本读回与跨帧稳定 ID 仍未实现。
- 截图/OCR、剪贴板、macOS Accessibility、Linux AT-SPI、Tauri 安装包、语音、移动端、MCP/插件与远程配对仍未实现。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m pytest -q -rs`：165 passed, 8 skipped（默认跳过：真实 Windows 凭据管理器 1、真实 UIA 观察 1、真实受控输入 5、非 Windows 降级路径 1）；`OPENHANDRAIL_TEST_OS_VAULT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_INPUT=1` 时 172 passed, 1 skipped（仅剩非 Windows 平台条件跳过）。`python -m unittest discover -s tests -q`：173 项 OK（skipped=8），显式启用后 173 项 OK（skipped=1）。
- `tests/test_windows_input.py`：默认 57 passed / 5 skipped；`OPENHANDRAIL_TEST_INPUT=1` 时 62 passed（含 5 项真实 Windows 集成测试）。`tests/test_windows_uia.py`：默认 38 passed / 2 skipped；`OPENHANDRAIL_TEST_UIA=1` 时 39 passed / 1 skipped。
- 真实窗口实测（Windows）：`observe_foreground(timeout=3.0)` 对当前前台窗口约 67 ms 返回 10 个控件（含 1 个 `offscreen=true`）；自建原生窗口的禁用按钮被 UIA 报 `enabled=false` 并被 `ELEMENT_DISABLED` 拒绝。
- `npm --prefix apps/console test`：6 个测试文件、19 项通过；`npm --prefix apps/console run build` 通过。
- 未验证：超时路径未在“真正挂起的应用”上实测（用阻塞函数单测验证 `run_with_timeout` 行为）；更多真实应用、多屏、混合 DPI 未实测。

## [0.3.0-alpha.1] - 2026-12-26

预发布版本（Python 包版本 `0.3.0a1`）。**默认驱动仍是确定性沙盒，不读取也不控制真实桌面**；新增 **Windows 受控输入预览**（`--driver windows-input`，显式启用、默认关闭），并附 v0.3 准入条件要求的安全评审记录（[ADR 0008](docs/adr/0008-windows-controlled-input-preview.md)）。

### 新增

- `windows-input` 受控输入预览驱动（`src/handrail/drivers/windows_input.py`、`windows_input_driver.py`）：
  - 标准库 `ctypes` 调 `user32.SendInput` 注入 Unicode 字符（`KEYEVENTF_UNICODE`，按 UTF-16 代码单元）、白名单虚拟键（与 `ALLOWED_KEYS` 一致，方向键带 `EXTENDEDKEY`）、鼠标左键与滚轮/横向滚轮；`SetCursorPos` 移动后 `GetCursorPos` 回读校验（偏差 >1px → `CURSOR_TARGET_MISMATCH`，不点击）；尽力声明 Per-Monitor V2 DPI 感知；仅接受中心在主屏内的控件（`ELEMENT_OFFSCREEN`）。不引入运行时依赖。[ADR 0008](docs/adr/0008-windows-controlled-input-preview.md)。
  - 动作面：只支持 `click_element`、`type_text`、`press_key`、`scroll`、`wait`；`open_app` → `UNSUPPORTED_ACTION`；未成功观察过 → `OBSERVATION_REQUIRED`；无截图、无剪贴板、无 UIA 控制模式。
  - 逐步复核：每个原子输入事件前先检查 `cancel_event`，再重新读取前台窗口（`hwnd` 与 `pid` 与观察一致且未最小化，否则 `TARGET_WINDOW_CHANGED` / `TARGET_WINDOW_MINIMIZED`）；点击/输入前重新做只读 UIA 观察，用 `(role, name, automation_id)` 指纹解析 `uia-<n>`（同 ID 同指纹，或指纹唯一匹配；否则 `ELEMENT_CHANGED` / `ELEMENT_AMBIGUOUS`）。
  - 隐私与可编辑性：`type_text` 仅限 `role ∈ {edit, document}`（`ELEMENT_NOT_EDITABLE`），目标 `is_password=true` 时直接 `PASSWORD_FIELD_BLOCKED`（不点击、不发送、摘要不含文本）；先用一次经校验的点击聚焦控件，再逐 UTF-16 单元发送；孤立代理项在点击前 `INVALID_TEXT`。
  - 诚实结果：驱动 `verification="none"`、所有 `ActionResult.verified=False`，运行时以 `completed + verification=unverified` 结束并附加“不视为已验证完成”；停止、前台切换、`SendInput` 拒绝时返回 `executed=False` 与稳定错误码，并在摘要写明已发送 `k/N` 个 UTF-16 单元（部分送达不掩饰）。
  - 默认 `type_delay=4ms`、`settle_delay=60ms`；无全局紧急热键（Stop 仅来自本地控制台 / 回环 API）。
- CLI 与系统信息：`handrail serve --driver sandbox|windows-probe|windows-uia|windows-input`（默认 `sandbox`；后三者仅 Windows，不可用时退出码 2，不静默回退）；`handrail doctor` 与 `/api/v1/system` 新增 `input_control`（`supported` / `enabled` / `real_desktop_input` / `status` / `actions`）；`uia_observer.enabled` 在 `windows-uia` 与 `windows-input` 下均为 `true`；`release_channel` 为 `v0.3-alpha`。
- 控制台环境页：新增“Windows 受控输入（SendInput，preview）”状态行（可用性、当前驱动是否已启用），更新已知缺口与版本标签（v0.3 Alpha Preview）；`SystemInfo.input_control` 类型与测试夹具同步，新增 1 项启用态渲染测试。
- 测试：`tests/test_windows_input.py`（57 项）与 `tests/win32_input_fixture.py`：
  - 纯函数：元素指纹解析（同 ID 同指纹、ID 偏移唯一匹配、改名拒绝、重复歧义、快照缺失）、边界中心/离屏拒绝（含布尔/字符串坐标）、前台比较（换窗口/换进程/最小化/未绑定）、UTF-16 编码（BMP、代理对、孤立代理项）、键位表与 `ALLOWED_KEYS` 完全一致、滚动方向/格数映射与窗口中心计算。
  - 驱动（假后端）：`open_app` / `OBSERVATION_REQUIRED` / `wait` 停止语义、点击前的重新观察与指针回读、`TARGET_WINDOW_CHANGED` / `TARGET_WINDOW_MINIMIZED` / `ELEMENT_CHANGED` / `ELEMENT_AMBIGUOUS` / `ELEMENT_OFFSCREEN` / `CURSOR_TARGET_MISMATCH` / `OBSERVATION_FAILED` 均不调用任何输入原语；`PASSWORD_FIELD_BLOCKED` 零输入且摘要不含文本；`ELEMENT_NOT_EDITABLE`；`INVALID_TEXT`；逐字符停止（已发送 1/3、仅 1 个单元送达）、中途前台切换中止、`SendInput` 拒绝的部分送达说明；按键扩展标志；滚轮逐刻度与 `WINDOW_RECT_UNAVAILABLE`。
  - `ControlPlane` 集成（假后端）：多步计划执行后任务与步骤均为 `unverified`；密码字段计划 `PASSWORD_FIELD_BLOCKED` 且零输入；硬性禁止点击在策略层 `POLICY_PROHIBITED`、永不到达驱动；外部副作用点击等待一次性审批（批准前零输入，批准后只点击一次）；输入中 `stop_task` → 任务 `stopped`、步骤 `STOPPED`、摘要写明已发送 1/5；含 `open_app` 的计划诚实失败；`system_info.input_control` 启用态。
  - 真实 Windows 集成测试（`OPENHANDRAIL_TEST_INPUT=1`，默认跳过）：自建原生 Win32 窗口（EDIT、密码 EDIT、BUTTON）作为前台窗口，真实 `SendInput` 键入 `Hello 世界 123` 并用 `WM_GETTEXT` 读回一致、`BACKSPACE` 删除末字符、点击按钮命中一次、密码字段拒绝且文本为空、滚动被接受、400 字符输入中途取消在 0.5s 内返回且取消后至多多送 1 个字符。
- 文档：新增 [ADR 0008](docs/adr/0008-windows-controlled-input-preview.md)（决策、威胁模型与权限、红队用例、实测、支持矩阵）；更新 `docs/security-model.md`（第 10 节）、`docs/architecture.md`、`docs/roadmap.md`、`README.md`、`SECURITY.md`、`CONTRIBUTING.md`（`OPENHANDRAIL_TEST_INPUT=1` 命令）与 CI 注释。

### 更改

- 版本号更新为 `0.3.0a1`（npm 控制台为 `0.3.0-alpha.1`）；`release_channel` 为 `v0.3-alpha`；控制台状态标签改为 v0.3 Alpha Preview。
- `ControlPlane.system_info()`：`uia_observer.enabled` 改为在 `windows-uia` 或 `windows-input` 驱动下为 true；新增 `input_control` 字段块。
- `handrail doctor` 文本输出新增“Windows 受控输入：可用（preview；… 显式启用；默认关闭）”。

### 安全

- 受控输入默认关闭，仅 `--driver windows-input` 显式启用；复用全部服务端 `SafetyPolicy`（白名单、硬性禁止不可审批绕过、外部副作用逐次审批、审批哈希绑定），驱动层再叠加前台窗口复核、控件指纹唯一匹配、指针回读、密码字段拒绝与逐字符停止检查作为纵深防御。
- 安全评审记录（威胁模型、权限申请、红队用例、失败冻结/停止延迟测量、支持矩阵）见 [ADR 0008](docs/adr/0008-windows-controlled-input-preview.md)；残余风险写入 [docs/security-model.md](docs/security-model.md) 第 10 节：无输入后语义验证（恒 `unverified`）、UIA 重观察无超时保护、无全局紧急热键、仅主屏/单窗口、混合 DPI 与多屏未实测、键入文本进入本地 SQLite 任务记录。
- 本机实测（Windows 11 / Python 3.12.6）：真实窗口键入与读回一致、密码字段零输入、取消延迟 6 次采样 2.0–3.9 ms 且取消后 0 个额外字符。

### 已知限制

- `windows-input` 仅 Windows；只支持单个前台窗口与单次观察规划（不能先开应用再操作新窗口，无 `open_app`）；无输入后状态读取、无跨帧稳定元素 ID、无超时/挂起保护、无全局热键；状态验证恒为 `unverified`。
- 截图/OCR、剪贴板、macOS Accessibility、Linux AT-SPI、Tauri 安装包、语音、移动端、MCP/插件与远程认证配对仍未实现。
- 商业 Provider 适配器仍未实网验证；当前仅文本结构化规划，不支持图像输入/流式输出。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m pytest -q -rs`：154 passed, 7 skipped（默认跳过：真实 Windows 凭据管理器 1、真实 UIA 观察 1、真实受控输入 4、非 Windows 降级路径 1）；`OPENHANDRAIL_TEST_OS_VAULT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_INPUT=1` 时 160 passed, 1 skipped（仅剩非 Windows 平台条件跳过）。`python -m unittest discover -s tests -q`：161 项 OK（skipped=7），显式启用后 161 项 OK（skipped=1）。
- `tests/test_windows_input.py`：默认 53 passed / 4 skipped；`OPENHANDRAIL_TEST_INPUT=1` 时 57 passed（含 4 项真实 Windows 集成测试）。
- `npm --prefix apps/console test`：6 个测试文件、19 项通过；`npm --prefix apps/console run build` 通过。
- CLI 冒烟（子进程 `python -m handrail serve --driver windows-input`）：`/api/v1/system` 报告 `driver.id=windows-input`、`real_input=true`、`input_control.enabled=true`；`dry_run` 任务基于真实前台窗口完成规划（`verification=dry_run`，不执行任何输入）。
- 未验证：macOS/Linux 上的 `windows-input` 拒绝路径仅由单测覆盖；更多真实应用（记事本、资源管理器、浏览器、Office）、多屏、混合 DPI 缩放与输入法合成未实测。

## [0.2.0-alpha.2] - 2026-12-26

预发布版本（Python 包版本 `0.2.0a2`）。**默认驱动仍是确定性沙盒，不读取也不控制真实桌面**；新增 **Windows UI Automation 只读观察预览**（默认关闭，需显式 `--driver windows-uia`）。

### 新增

- `windows-uia` 只读观察驱动（`src/handrail/drivers/windows_uia.py`、`windows_uia_driver.py`）：
  - 用 Python 标准库 `ctypes` 直接调用 `UIAutomationCore` 的 `IUIAutomation` 与 Control View TreeWalker（`ElementFromHandle`，失败回退 `GetRootElement`），不引入 `comtypes` / `pywinauto` / `uiautomation` 等运行时依赖。[ADR 0007](docs/adr/0007-windows-uia-read-only-observer.md)。
  - 只读取 `CurrentControlType`、`CurrentName`、`CurrentAutomationId`、`CurrentBoundingRectangle`、`CurrentIsPassword`；不调用任何 UIA 控制模式（无 Invoke / SetValue / SetFocus / Selection / Scroll），不截图、不注入键鼠、不修改窗口。
  - 隐私与上限：`IsPassword=true` 的名称替换为 `••••••`；名称 ≤160 字符、AutomationId ≤64 字符；默认最大深度 10（上限 12）、最多 80 个控件（上限 200），截断时 `truncated=true`；无名称容器控件（`group` / `pane` / `custom` / `title_bar`）不进入模型上下文；输出元素按先序编号 `uia-0..uia-N`（仅当前帧有效）。
  - `WindowsUiaObserverDriver`：`real_input=false`、`perception=("uia_control_tree", "foreground_window_metadata", "display_metrics")`、`actions=()`、`verification="none"`、`experimental=true`；`execute` 一律抛出 `DRIVER_READ_ONLY`。观测包含窗口标题/进程名/PID、屏幕尺寸与控件列表；窗口标题与控件名称进入 `untrusted_content` 并继续经过提示词注入扫描。
- CLI：`handrail serve --driver sandbox|windows-probe|windows-uia`（默认 `sandbox`）；驱动名无效或所选驱动在当前平台不可用时打印错误并以退出码 2 结束，不静默回退。`handrail doctor` 新增 `uia_observer`（`supported` / `real_input` / `status` / `note`）并打印 Windows UIA 只读观察状态。
- `/api/v1/system` 新增 `uia_observer`：`supported`、`enabled`（当前驱动是否为 `windows-uia`）、`real_desktop_input: false`、`status`（`preview` / `unavailable`）。
- 控制台环境页：新增 Windows UI Automation 只读观察状态（是否可用、当前驱动是否已启用），并更新已知缺口列表；`SystemInfo` 类型与测试夹具同步。
- 测试：新增 `tests/test_windows_uia.py`（33 项）：
  - 纯函数：密码脱敏（不泄露原名称长度、非密码字段不受影响）、长度与边界校验、无名称容器过滤（且不占用节点配额）、单帧 ID、文本摘要截断；假控件树遍历的先序顺序、深度/数量截断、边界子节点探测与 COM 句柄恰好释放一次。
  - 脱敏管线：`walk_tree → shape_elements → screen_summary` 全链路不含密码原文，仅输出 `••••••`。
  - 深度与数量上限：超过深度上限的节点不进入结果但句柄仍被释放；恰好达到数量上限不误标 `truncated`；驱动对 `max_depth`（1–12）与 `max_elements`（1–200）的钳制及透传。
  - 驱动观测层（桩替身，全平台可跑）：`truncated` 与 `element_count` 透传、窗口/屏幕信息组包、`UiaError` → `AppError`（`UIA_UNAVAILABLE` → 503、其他 → 400）映射。
  - 驱动与运行时：`actions=()`、`DRIVER_READ_ONLY`；`ControlPlane` 下只读驱动 `dry_run` 可基于观测规划、`act` 以 `DRIVER_READ_ONLY` 失败且运行中步骤标记 `failed`（含步骤 `error_code`/`result_summary` 与 `task.failed` 事件的 `step_seq`）；第 2 步抛错时只把第 2 步标 `failed`、已完成第 1 步保留 `done + verified`、后续步骤保持 `pending` 且无 `running` 残留；非 `AppError` 崩溃也标步骤 `failed`（`INTERNAL_ERROR`）；`system_info.uia_observer` 默认 `enabled=false`。
  - 平台/CLI：非 Windows 下 `build_driver("windows-uia")` 报错；`doctor` 输出 `uia_observer` 预览状态。
  - 默认跳过的真实 UIA 集成测试（`OPENHANDRAIL_TEST_UIA=1`，读取当前前台窗口控件树并校验结构、上限与脱敏）。

### 更改

- 版本号更新为 `0.2.0a2`（npm 控制台为 `0.2.0-alpha.2`）；`release_channel` 仍为 `v0.2-alpha`。
- `ControlPlane._fail_if_active`：当驱动或 Provider 抛出 `AppError`（例如只读驱动的 `DRIVER_READ_ONLY`）时，把正在运行的步骤一并标记为 `failed` 并记录错误码，修复“任务已失败但步骤仍停留在 `running`”的审计不一致。
- `handrail serve` 启动输出改为显示当前驱动名称与真实输入是否开启。
- 开发期测试依赖与命令：`pyproject.toml` 的 `[project.optional-dependencies].dev` 加入 `pytest>=8`，并新增 `[tool.pytest.ini_options]`（`testpaths = ["tests"]`、`pythonpath = ["src"]`），安装 `.[dev]` 后可在仓库根目录直接运行 `python -m pytest -q -rs`；运行时依赖仍为空。`.github/workflows/ci.yml` 的 Python 任务改为 `python -m pip install -e ".[dev]"` 后依次运行 `python -m pytest -q -rs` 与 `python -m unittest discover -s tests -q`；README、CONTRIBUTING、架构文档记录 pytest/unittest 命令与需要显式启用的集成测试环境变量。

### 安全

- 新的只读驱动默认不启用；`actions=()`，`execute` 直接拒绝；测试验证 `dry_run` 与 `act` 都不会调用任何真实输入。
- 读取仅限 UIA 属性，不调用控制模式；密码字段名称被屏蔽；单次观测最多 80 个控件、深度 10；窗口标题与控件名称仍作为不可信文本做提示注入扫描。
- 已知残余风险写入 [docs/security-model.md](docs/security-model.md)：UIA 跨进程调用在目标应用挂起时可能阻塞（尚无超时/取消保护）；前台窗口内容（含地址栏、文档标题等）会进入观测并随计划请求发送给所选 Provider；Chromium 系应用需开启可访问性才暴露完整树。

### 已知限制

- `windows-uia` 仅 Windows 可用；无交互桌面会话/CI 上不可用；不读取 `ValuePattern` 文本与 `Enabled` / `Offscreen` 等属性；元素 ID 不跨帧稳定，尚不能用于真实点击。
- 真实截图/OCR、macOS AX、Linux AT-SPI、真实键鼠输入、Tauri 安装包、语音、移动端、MCP/插件与远程认证配对仍未实现。
- 商业 Provider 适配器仍未实网验证；当前仅文本结构化规划，不支持图像输入/流式输出。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `PYTHONPATH=src python -m unittest discover -s tests`：104 项中 101 项通过、3 项默认跳过（真实 Windows 凭据管理器、真实 UIA 观察、非 Windows 降级路径）；`OPENHANDRAIL_TEST_UIA=1` 单独运行真实 UIA 观察集成测试通过（读取 Edge 前台窗口，深度 10 时约 70–90ms 返回 36–37 个控件）。
- `python -m pytest tests -q -rs`（安装 `.[dev]` 后，无需手工设置 `PYTHONPATH`）：101 passed, 3 skipped；`OPENHANDRAIL_TEST_UIA=1` 时为 32 passed / 1 skipped（`tests/test_windows_uia.py`）；`OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_OS_VAULT=1` 时全量为 103 passed, 1 skipped（仅剩非 Windows 平台条件跳过）。
- `npm --prefix apps/console test`：6 个测试文件、18 项通过；`npm --prefix apps/console run build` 通过。
- 未验证 macOS/Linux 平台上的 `windows-uia` 拒绝路径（由单元测试按平台跳过逻辑覆盖）、更多真实应用（记事本、资源管理器、Office）的 UIA 树质量与挂起场景。

## [0.2.0-alpha.1] - 2026-12-26

预发布版本（Python 包版本 `0.2.0a1`）。**仍只运行确定性沙盒驱动，不读取也不控制真实桌面**；新增 Windows 系统凭据库的显式可选持久化。

### 新增

- `WindowsCredentialVault`（`src/handrail/vault.py`）：用 Python 标准库 `ctypes` 调用 Windows Credential Manager（`CredWriteW` / `CredReadW` / `CredDeleteW` / `CredFree`），不增加运行时依赖。
  - 条目类型为通用凭据，保存在当前 Windows 用户的本地凭据库；TargetName 固定为 `OpenHandrail/provider/v1/<provider_id>`，Provider ID 经白名单校验。
  - 密钥以 UTF-16LE 保存，拒绝空值、NUL 与超过 2560 字节上限的条目（超过约 1280 个 ASCII 字符时给出可操作错误）；错误消息只包含稳定错误码/Windows 错误码，不回显密钥。
- 显式持久化流程：`remember_key=true` 时校验 Provider 配置后写入系统凭据库；支持把已有会话密钥提升为持久密钥、修改模型/Base URL 时保留持久密钥、用新会话密钥替换时删除旧持久条目、`clear_api_key` 同时删除系统凭据条目；`remember_key` 与 `clear_api_key` 同时为 true 返回 422。
- 非敏感 Provider 配置持久化：启用持久化后端时，`model` 与 `base_url` 保存到 SQLite `meta` 表的 `provider_settings.v1`；`Repository.save_provider_settings` 只接受这两个字段，误传的 `api_key` 会被丢弃。重启时恢复配置，从系统凭据库读取并校验密钥格式；读取/格式异常只记录 Provider ID 与错误码，不阻止启动。
- CLI：Windows 上 `handrail serve` / `handrail doctor` 通过 `default_credential_vault()` 自动检测 Windows 凭据管理器；`doctor --json` 报告 `backend`、`label`、`persistent_keyring_enabled`、`remember_key_supported`。其他平台或加载失败时回退 `SessionVault`。
- 控制台：设置页仅在 `/api/v1/system.credential_vault.remember_key_supported` 为 true 时显示“记住密钥到 Windows 凭据管理器”复选框；密钥来源徽标与成功提示区分“当前会话”/“系统凭据库”；环境页显示真实凭据后端与是否支持跨重启保存。
- 文档：新增 [ADR 0006](docs/adr/0006-windows-credential-manager.md)，并更新架构、安全模型、路线图、README、SECURITY、CONTRIBUTING。

### 更改

- 版本号更新为 `0.2.0a1`（npm 控制台为 `0.2.0-alpha.1`）；`handrail doctor` 的 `release_channel` 为 `v0.2-alpha`。
- `ControlPlane(repo)` 的默认凭据后端仍是 `SessionVault`（测试隔离与最小权限）；只有 CLI 服务端默认选择 `default_credential_vault()`。
- `system_info.credential_vault` 新增 `label`、`remember_key_supported`，`persistent_keyring_enabled` 反映实际后端；`key_source` 在持久化时返回 `keyring`。
- 测试：Python 测试增至 71 项（另 1 项真实 Windows 凭据管理器集成测试默认跳过）；前端测试增至 17 项。

### 修复

- 设置弹窗的延迟初始聚焦只在焦点仍在弹窗外时执行，避免用户已进入输入框后被夺走焦点；补充对应回归测试。

### 安全

- 默认不落盘：不勾选“记住密钥”时 API Key 仍只存在服务进程内存；不写入 SQLite、事件、导出、日志或浏览器存储。
- 无静默回退：macOS/Linux 或 Windows 凭据管理器不可用时，`remember_key=true` 仍返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`；凭据库写入/删除失败返回明确错误且不改变 Provider 内存状态，不会回退到明文文件或环境变量。
- 清除与替换：`clear_api_key` 删除系统凭据库持久条目；新会话密钥替换旧持久密钥时会先删除旧条目；删除失败则中止并报错。
- 测试验证 API 响应、Provider 配置与 SQLite 原始字节中不含密钥明文；仓储层显式丢弃 `api_key` 字段；无效持久化密钥不会在启动时被使用。
- 在 Windows 上显式启用 `OPENHANDRAIL_TEST_OS_VAULT=1` 通过了真实凭据管理器的写入、覆盖、读取、删除测试，以及 `ControlPlane` + 临时 SQLite 的保存 → 重启恢复 → 清除端到端验证（使用随机临时条目，测试后删除）。

### 已知限制

- 仍只运行确定性沙盒驱动；无截图/OCR/UIA/AX/AT-SPI 感知、真实键鼠注入、Tauri 安装包、语音、移动端、MCP/插件或远程认证配对。
- 仅 Windows 凭据管理器已实现并实测；macOS Keychain 与 Linux Secret Service 未实现，这些平台重启后仍需重新输入 Key。
- Windows 凭据库依赖当前 Windows 用户的系统保护；没有主密码派生、硬件密钥、企业 GPO/漫游策略或跨设备同步。能以该用户身份运行的进程可能读取条目。
- 启用 Windows 持久化时，模型 ID 与 Base URL 会存入未加密的本地 SQLite（不含 Key）；SQLite 依赖系统账户与文件权限保护。
- 商业 Provider 适配器仍未实网验证；当前仅文本结构化规划，不支持图像输入/流式输出。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `PYTHONPATH=src python -m unittest discover -s tests`：71 项通过，1 项默认跳过（真实系统凭据库集成测试）；`OPENHANDRAIL_TEST_OS_VAULT=1` 单独运行该集成测试通过。
- 真实 Windows Credential Manager + ControlPlane + 临时 SQLite 端到端验证通过：显式保存、重启恢复、清除并确认条目删除、SQLite 不含密钥明文。
- `npm --prefix apps/console test`：6 个测试文件、17 项通过；`npm --prefix apps/console run build` 通过。
- 未验证 macOS/Linux 凭据库（未实现）、真实云模型实网连通性（需自备凭据）或真实桌面控制（未实现）。

## [0.1.0] - 2026-12-26

首个公开基础预览版（foundation preview）。**v0.1 只运行确定性沙盒驱动，不读取也不控制真实桌面。**

### 新增

- Python 控制面（仅标准库，Python 3.11+）：
  - 动作白名单：`open_app`、`click_element`、`type_text`、`press_key`、`scroll`、`wait`；严格字段/类型/长度校验，拒绝未知字段。
  - 服务端 `SafetyPolicy`：只读 / 可逆写入 / 外部副作用 / 不可逆四级风险；硬性禁止支付、删除、凭据与账号安全类动作（审批也不可绕过）；外部副作用与终端提交需逐次审批。
  - 一次性审批：绑定任务 + 步骤 + 规范化动作哈希，默认 120 秒 TTL（可配置 30–600 秒），审批后重新计算策略与哈希；Stop 立即生效并清空待审批。
  - 任务控制：`act` / `dry_run` / `guide`，暂停、继续、停止，乐观并发版本检查；重启时将中断任务标为失败且不重放。
  - 确定性沙盒驱动：计算器、便签、消息、文件、结账 5 个模拟应用，带语义结果验证；`verified` 仅用于实际通过状态验证的任务。
  - Windows 只读探针（preview）：仅读取屏幕尺寸与前台窗口标题/矩形/PID，无动作、不截图、不注入输入。
  - Provider 层：`demo` 脚本 Provider，以及 OpenAI、Anthropic Claude、Google Gemini、DeepSeek、OpenAI-compatible（Ollama / LM Studio / vLLM）适配器；显式能力声明、受限 JSON 计划解析、加固 HTTP 传输、连接测试。
  - 凭据端口 `CredentialVault` 与仅内存的 `SessionVault`；Provider 配置、连接测试与清除密钥。
  - SQLite 审计：任务、步骤、事件时间线、按任务导出 JSON、带确认的历史清空；活跃任务存在时拒绝清空。
  - 回环 HTTP API 与静态控制台服务：Host 端口校验、写请求 Origin/`Sec-Fetch-Site` 校验、CSP 等安全响应头、无 CORS、仅 JSON、64 KiB 请求体上限、统一脱敏错误响应。
  - `handrail doctor` 环境自检（不联网、不截屏）与 `handrail serve`。
- React 19 + TypeScript + Tailwind CSS 4 控制台：任务创建、执行时间线、审批卡、风险/验证状态、历史侧栏、暂停/继续/停止、模型设置（能力与缺口说明、连接测试、会话密钥）、环境与安全边界页、响应式窄屏布局；使用 Lucide 图标。
- 自动化测试与文档：
  - Python 56 项 `unittest` 测试、前端 16 项 Vitest/Testing Library 测试；前端生产构建通过。
  - README、SECURITY、CONTRIBUTING、CODE_OF_CONDUCT、架构文档、安全模型、路线图、5 个 ADR、CI、Issue 表单与 PR 模板。
  - 控制台桌面与窄屏截图（`docs/assets/`）。

### 安全

- API Key 仅保存在当前服务进程内存，不写入 SQLite、浏览器存储、事件、导出或日志；测试验证 API 响应与 SQLite 原始字节中不含密钥。
- `remember_key: true` 显式返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`；v0.1 不提供未经验证的钥匙串持久化，也不会静默明文落盘。
- Provider HTTP 传输：非回环强制 HTTPS；回环允许 HTTP；拒绝带凭据的 URL、查询串、片段与重定向；2 MiB 响应上限与 45 秒超时；错误不回显密钥或上游原始响应体。
- 模型输出始终作为不可信计划；观察文本与用户目标分隔并做转义，提示注入扫描仅作为审计信号，不作为唯一强制点；硬性禁止与审批由服务端强制。

### 已知限制

- 未实现真实桌面感知/输入：无截图、连续帧、OCR、Accessibility Tree、真实鼠标键盘或剪贴板驱动。
- 未实现桌面壳与安装包：无 Tauri/Electron 应用、三平台安装包、代码签名、公证或自动更新。
- 未实现系统钥匙串持久化：服务重启后需重新输入 API Key。
- 未实现语音输入/输出、实时音视频、移动端 App、远程配对/认证、MCP Server、插件/技能生态。
- 商业 Provider 适配器只用本地模拟 HTTP 服务测试，未做真实账号/真实模型实网验证；v0.1 所有 Provider 都是文本结构化规划，不支持图像输入或流式输出。
- `openai-compatible` 的 Ollama / LM Studio / vLLM 实际连通性需用户自备本地服务验证。
- 策略规则是基于目标元数据的中英文模式匹配，存在误判/漏判可能；审批人是本机回环用户，没有多用户认证。
- 审计 SQLite 未加密；依赖操作系统账户与文件权限保护。
- 没有遥测、崩溃上报或使用统计；没有速率限制器（仅有活跃任务上限 16 与计划不超过 8 步）。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m unittest discover -s tests`：56 项通过。
- `npm --prefix apps/console test`：6 个测试文件、16 项通过。
- `npm --prefix apps/console run build`：TypeScript 类型检查与 Vite 生产构建通过。
- 控制台浏览器实测：任务执行与 `verified` 展示、发送动作逐次审批、停止任务、dry-run、删除/支付硬性拦截、模型配置保存/清除、清空历史（详见仓库截图与测试；真实桌面控制未测试，因为未实现）。
- 安全审计范围与残余风险见 [docs/security-model.md](docs/security-model.md)；未进行第三方渗透测试或真实云模型付费调用验证。
