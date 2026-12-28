# 对标 Open Skydive（v0.6.6）：差距清单与实施路线

> 基线：OpenHandrail `main`（`30272e6`，v0.4.0-beta.1 + PR #24）对比 Valen-Team/open-skydive v0.6.6（2026-12-27 官方 README）。
> 性质：规划与评估文档，不改变任何现有安全承诺。文中标为「未实现 / 未实测」的项，在落地并实测前不得写入 README 能力表或对外宣称。
> 关系：本文是 [Issue #10](https://github.com/D-sp-wq/openhandrail/issues/10)（Sky 类差距清单）在 **Skydive 对标口径**下的细化版，给出模块级设计、ADR 编号建议与可验证的验收标准。

## 0. 当前交付与剩余工作

原始基线取自 [Open Skydive](https://github.com/Valen-Team/open-skydive)。本轮同时对照 [OpenAI Skydive 使用说明](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows)，聚焦用自然语言找控件、连续操作和执行中改口。第 1、2 节保留最初评估，以下表和各里程碑的状态为准。

| 里程碑 | 当前可用 | 仍需补齐 |
| --- | --- | --- |
| M1 视觉 | 可选的窗口截图、OCR 与视觉规划。胶囊可选择应用范围，连续规划、逐步审批和验证 | 真实模型准确率与多应用任务的端到端验证 |
| M2 坐标 | CLI 受控点击及预览。胶囊支持只读标注及视觉模式下审批后坐标点击 | 连续虚拟指针和多显示器实测 |
| M3 语音 | 可选 Vosk 与按住说话，松开后仅填草稿 | 安装包未内置模型，真实录音和识别延迟待测 |
| M4 桌面 | Windows 置顶胶囊、托盘、全局唤起和 NSIS 预览 | 签名、自动更新、干净机器安装卸载 |
| M5 指导与改口 | 中文固定句式、控件与坐标蓝框、窗口避让、打断及改口、操作记录 | 语音连续对话、多屏目标和真实系统应用矩阵 |
| M6、M7 | macOS/Linux 只读观察与受控输入、剪贴板、跨平台凭据、MCP 本地 IPC 写桥、流式语音+TTS、文档处理、屏幕引导+第二模型核验、三平台分发+更新验签——**均已交付 Preview（单测通过）** | **全部真机/真实引擎项未实测**；见后文各节与[验收报告](releases/remaining-parity-acceptance.md) |

## 1. 历史基线（初次评估时）

| 能力 | 状态 | 证据 |
| --- | --- | --- |
| 本地控制面 + Web 控制台（任务/审批/停止/历史/设置） | 已实现，本机真机实测 | `server.py`、`apps/console`；`handrail serve` API 29/29、浏览器实测 verified |
| 确定性沙盒 + 基准 + 免 Key 演示 | 已实现，实测 | `benchmark` 12/12、`demo --yes`、`benchmark.py` / `demo.py` |
| 策略 / 硬性禁止 / 一次性审批 / Stop / 审计 | 已实现，实测 | `safety.py`、`runtime.py`、`storage.py` |
| 全局急停热键 `Ctrl+Alt+Shift+Escape` + 唤起热键 `Ctrl+Alt+Space` | 已实现，真机注册实测 | `hotkey.py`；opt-in 热键测试 36 passed |
| 浏览器紧凑悬浮页 `?overlay=1` | 已实现（非原生窗） | `OverlayView.tsx`、ADR 0011 |
| Windows UIA 只读观察（`windows-uia`） | Preview，真机 opt-in 测试通过 | `drivers/windows_uia.py`、ADR 0007 |
| Windows 受控输入（`windows-input`） | Preview，真机自建窗口测试通过 | `drivers/windows_input*.py`、ADR 0008；opt-in 92 passed |
| 前台窗口截图 + 离线 OCR + 固定区域遮罩 | 已实现，默认关闭、需 `--capture-app` | `drivers/windows_vision.py`（`WindowVision`） |
| 感知融合只读观察（UIA + 截图元数据） | 已实现，CLI 真机读到前台窗口 | `perception.py`、ADR 0013 |
| 按应用隐私遮罩 `deny/mask_all/allow` | 逻辑已实现 + 单测；真实 Windows 端到端未实测 | `privacy_mask.py`、ADR 0015 |
| 离线语音 | **仅接口**（`SpeechEngine` 协议 + 分级 + 降级），无引擎、无权重 | `voice.py`、ADR 0015 |
| 浏览器 DOM 只读快照脱敏 | 已实现，实测；不连浏览器、无写能力 | `browser_dom.py` |
| 事件 watch（100ms 自适应截帧 + 差分 + OCR 关键词，只通知） | 已实现 + 单测；真实 Windows 未实测 | `watch.py`、ADR 0016 |
| MCP 只读服务（4 工具 + resources/prompts） | 已实现，实测 | `mcp_server.py`、ADR 0012 |
| 长任务分段（≤8/段，总 32 步）+ 检查点 + 工作流回放 | 已实现，实测 | `checkpoints.py`、`workflows.py`、ADR 0014 |
| Windows 凭据管理器（显式「记住密钥」） | 已实现，真机 opt-in 测试通过 | `vault.py`、ADR 0006 |
| macOS AX / Linux AT-SPI、剪贴板、原生安装包/签名/自动更新 | 当时未实现；现均已交付 Preview（单测），真机未实测 | [ADR 0026–0033](adr/README.md)、[验收报告](releases/remaining-parity-acceptance.md) |

---

## 2. 初始差距清单（历史对照）

优先级定义：

- **P0**：决定「能否像 Skydive 一样开箱即用完成一次真实桌面任务」的缺环，缺一不可闭环。
- **P1**：决定「好不好用、覆盖广不广」的体验与平台补全。
- **P2**：增强与生态，可后置。

### P0 — 四个闭环缺环

| 编号 | 差距（Skydive 对标） | OpenHandrail 现状与代码位置 | 为什么是 P0 |
| --- | --- | --- | --- |
| P0-1 眼睛 | 截图进视觉模型，模型基于画面定位、理解界面 | 全部 Provider `supports_image_input=False`（`providers.py` `CATALOG`）；规划消息仅文本（`safety.build_planner_messages(goal, observation_dict)`）；`runtime._plan` 仅在 `--ocr-context` 时把 OCR **文本**临时拼进规划副本（`runtime.py:1382-1392`） | 只要模型看不到画面，就只能依赖 UIA 元素树；网页/画布/自绘界面/无 UIA 控件直接失效，也无法理解图标与布局 |
| P0-2 手 | 真实坐标点击，点击前有蓝色虚拟指针预览，Esc 随时打断 | `ActionType` 仅 `open_app/click_element/type_text/press_key/scroll/wait`，`ACTION_FIELDS` 白名单无坐标字段（`domain.py:135-146`）；`windows-input` 只按 UIA RuntimeId/指纹定位，单前台窗口 | UIA 元素点击覆盖不了非标准控件；没有坐标能力就做不了 Skydive 的核心跨应用场景；但这是安全模型的核心张力点，必须配指针预览与逐次审批 |
| P0-3 嘴 | 内置离线中英流式识别，按住说话，直接下指令 | `voice.py` 只有 `SpeechEngine` 协议、三级分级与 `NullSpeechEngine` 降级；`server.py` 无语音路由；控制台悬浮页只有占位按钮 | 语音是 Skydive 的一等输入方式；只有接口没有引擎，用户仍需打字 |
| P0-4 壳 | 原生置顶悬浮胶囊 + 桌宠 + 托盘常驻 + 公证/签名安装包 + 自动更新 | 只有浏览器控制台与 `?overlay=1` 紧凑页；`issue #7`（Tauri 2 Spike）未启动；无安装包签名、公证、自动更新 | 浏览器标签页无法承担「随时唤起、置顶、托盘常驻」的常驻助手形态；普通用户安装门槛高 |

### P1 — 体验与平台补全

| 编号 | 差距（Skydive 对标） | OpenHandrail 现状与代码位置 | 说明 |
| --- | --- | --- | --- |
| P1-5 打断与改口 | Esc 一次打断、任务中口头改需求、「你刚才点了什么」 | 只能 pause/resume/stop + 急停；`replan` 仅在切换应用后重规划剩余步骤（`runtime.py:1807-1817`）；不能在执行中改目标 | 依赖 P0-3（语音）与 P0-4（胶囊/热键）；改口语义需与审批、检查点规则对齐 |
| P1-6 Guide 高亮 | Guide only 在屏幕上高亮下一处该点哪里，不碰键鼠 | `guide` 模式只输出文字指导；无屏幕高亮层 | 纯只读、风险最低，可复用 UIA `bounding_rectangle` + 原生透明置顶窗（依赖 P0-4） |
| P1-7 跨平台驱动 | macOS / Windows / Linux（X11 与 Wayland 门户） | 真实驱动只有 Windows；macOS AX、Linux AT-SPI 均未实现（`docs/roadmap.md`） | 平台覆盖决定用户面；每个平台需独立 ADR、权限引导与实测矩阵 |
| P1-8 MCP 本地 IPC 桥与写工具 | 命名管道/Unix socket 零端口，编码 Agent 可**经审批闸门操作桌面** | `handrail mcp` 只读 stdio 4 工具，写工具一律拒绝（ADR 0012） | 需要新 ADR；写工具只允许「提交任务/查询」，不能代批；审批仍在控制台/胶囊 |
| P1-9 watch 真机与闭环 | `/watch` 区域文本提醒，配合任务工作流 | `watch.py` 已实现且刚合入（ADR 0016），真机未实测；命中只通知不执行 | 先做真实 Windows 实测（帧率/CPU/OCR 命中率）；命中后「建议任务、用户确认才创建」可做，但不自动执行 |

### P2 — 增强与生态

| 编号 | 差距（Skydive 对标） | OpenHandrail 现状 | 说明 |
| --- | --- | --- | --- |
| P2-10 本地文档工具 | Excel/CSV/Word/PPT/PDF 本地无损编辑、预览 diff、另存副本、邮件转日程草稿 | 无 | 独立子系统：隔离 venv 子进程、剥离 API Key 环境变量、只读打开原件、拒宏（`.xlsm`/`.pptm`）、审批后另存；引入第三方库需评估零依赖原则 |
| P2-11 控制编号 / 网格、point-and-speak | `1–48` 编号标签、递归网格、指着屏幕说话 | 无 | 与 P0-4 浮层共用渲染管线；编号/网格只是视觉标注，点击仍走 P0-2 的审批管线 |
| P2-12 Live Voice / TTS | Gemini Live / OpenAI Realtime / Qwen Live，实时语音对话 | 无（路线图「全双工语音」） | 建议先做本地 TTS 播报审批结果/任务状态（默认关闭），再做流式对话；云端实时语音默认永不开 |
| P2-13 双脑 / 第二模型核验 | Valen 4B 独立核验语音意图、坐标、风险与结果，分歧即阻止 | 无 | 可做成可选「第二 Provider 复核」；分歧降级为逐次审批；不得替代服务端策略 |
| P2-14 演示素材与在线体验 | 录屏 GIF/MP4、在线 canvas 演示 | Issue #10 P0 余项：演示视频/首屏 GIF 未做 | 对获客重要、对能力不重要，放最后 |

---

## 3. 实施路线（里程碑）

依赖关系：

```mermaid
flowchart LR
  M1["M1 视觉输入<br/>(P0-1)"] --> M2["M2 坐标动作 + 点击前预览<br/>(P0-2)"]
  M3["M3 离线语音引擎 + PTT<br/>(P0-3)"] --> M4["M4 原生壳 + 悬浮胶囊 + 打包<br/>(P0-4)"]
  M3 --> M5["M5 打断改口 + Guide 高亮<br/>(P1-5/6)"]
  M4 --> M5
  M2 --> M5
  M4 --> M7["M7 生态与增强<br/>(P1-8/9, P2)"]
  M6["M6 跨平台驱动<br/>(P1-7)"] --> M7
```

建议并行分组：**第一批** M1 → M2 与 M3、M4 并行推进；**第二批** M5、M6；**第三批** M7。

### M1 视觉输入到模型（P0-1「眼睛」）

**状态（2026-12-27）**：已实现为 Preview（[ADR 0017](adr/0017-vision-observation-input.md)）：`--vision` + `--capture-app` + Provider `supports_image_input`；内存 JPEG 帧（长边 ≤1280、≤400 KiB、每任务 ≤8 帧、不落盘、仅事件记哈希元数据）；遮罩先于采集；失败降级为无图规划；带图请求体上限 2 MiB。已用本地模拟服务验证多模态请求体与不落盘，并在真实 Windows 上跑通 `serve --vision` + 真实 UIA 观察 + 真实截图助手 + 本地模拟视觉服务端到端；**真实云端/本地视觉模型尚未实网验证**（需自备 Key 回填 Issue #8）。感知部分取 `width/height` 为客户区原始尺寸，实际图像长边由助手缩到 ≤1280。

**目标**：模型能收到授权窗口的截图（+ OCR 文本）并据此规划，输出仍为受控 JSON 计划。

**新增 ADR 0017《视觉观察输入与上传边界》**，明确：

- 默认关闭，需 `--vision` 显式启用 + 已有 `--capture-app` 进程授权 + Provider 能力声明支持图像；三者缺一不采集。
- 隐私遮罩先于截图与上传：`deny` 不截；`mask_all` 整帧涂黑或丢弃（fail-closed，不做像素级局部打码）；审计记录决策。
- 截图仅内存：不落盘、不写 SQLite/事件/导出/日志；每任务帧数上限（首帧 + 每次重规划 ≤ N）与单帧上限（如长边 ≤1280、JPEG ≤300KB）；失败/超时降级为无图规划而不是任务失败。
- 屏幕文本仍是不可信数据：提示注入审计标记沿用 `scan_untrusted_text`，强制力仍来自服务端策略与审批。

**交付物**

- `drivers/windows_vision.py`：增加内存 JPEG 帧输出（现有 `capture()` 只返回 OCR/预览结果）；失败/超时返回 `unavailable`；输出窗口客户区→截图坐标映射。
- `providers.py`：`ProviderCapabilities.supports_image_input` 落实为真实能力（openai / anthropic / gemini / openai-compatible 组装 image content part；demo 仍 False）；按 Provider 组装多模态消息与请求体上限重算。
- `runtime.py`：`_plan` 在 vision 开启且 Provider 支持图像时附带当前帧；多步/重规划时刷新；事件只记录帧哈希与字节数（不含像素）。
- `privacy_mask.py`：`mask_all` 作用于整帧。
- 控制台：设置页显示 Provider 是否支持图像；环境页显示视觉模式状态；任务详情只显示「已附带截图（不落盘）」。
- `doctor` / `/api/v1/system`：如实显示 vision 状态（含「真实模型未实测」）。

**验收标准**

- 单元测试：假多模态 Provider 收到 image part 且内容经遮罩；`--vision` 关闭时行为与现状逐字节一致；原始 SQLite DB、导出 JSON、事件流均不含图像数据或 base64。
- 真实桌面：`handrail serve --driver windows-input --capture-app notepad.exe --vision` 用真实视觉模型跑通一次 `dry_run` 规划（需自备 Key，结果回填 Issue #8）。
- 回归：现有 362 项测试全绿；opt-in Windows 测试全绿。

**主要风险**：隐私误传（默认关闭 + 授权 + 遮罩 + 无图兜底）；成本/带宽（帧数与尺寸上限）；多模态模型不遵循 JSON 约束（`validate-provider` 增加视觉探针）。

### M2 坐标动作与点击前预览（P0-2「手」）

**状态（2026-12-27）**：已实现为 Preview（[ADR 0018](adr/0018-coordinate-click-and-preview.md)）：`click_at` 仅归一化 0–1 客户区坐标 + 必填 label、仅在附图时可用、始终逐次审批（`approval.coordinate_click`）、步骤只存帧 sha256 与窗口身份、批准后执行前重新抓帧比对（`FRAME_CHANGED` 零输入）；审批卡截图 + 蓝点预览（`GET /api/v1/tasks/{id}/approval-preview`，仅内存、`no-store`）；`coordinate_point` 换算物理像素并回读光标；结果保持 `unverified`。Windows opt-in live 测试在自建原生窗口上验证真实归一化坐标点击命中。**真实视觉模型端到端与多屏/混合 DPI 未实测**。

**目标**：把模型给出的画面位置变为可审批、可预览、可停止、可复核的受控点击。

**新增 ADR 0018《坐标动作与点击前预览》**，明确：

- 新动作 `click_at`：字段仅 `x`、`y`（相对当前授权窗口客户区的归一化坐标 0–1）与必填 `label`（模型自述目标）；不接受屏幕绝对像素、脚本、任意字段；目标有可用 UIA 元素时优先 `click_element`。
- 策略：`click_at` 默认且始终 `require_approval`，任何 `allow` 规则不可降级；硬性禁止规则照常生效；审批哈希绑定 `task_id + step_seq + 动作 + 目标窗口 hwnd + 截图帧哈希`，帧变即审批失效；一次性、TTL 沿用。
- 点击前预览：审批卡显示截图 + 蓝点目标（内存帧，不落盘）；用户确认后才发送输入。
- 执行前复核：前台窗口 hwnd/pid/标题一致、帧哈希一致、坐标换算到窗口客户区物理像素且不越界；DPI 感知（Per-Monitor DPI aware）；越界/变化 → fail-closed 零输入。
- 诚实结果：点击无法证明业务效果 → 保持 `unverified`；`ActionResult` 错误码契约同步更新（`ACTION_RESULT_CONTRACT`）。
- `dry_run` / `guide` 标注坐标步骤在 `act` 下需审批；`guide` 仅高亮不点击。

**交付物**

- `domain.py`：`ActionType.CLICK_AT`、字段白名单与校验；`safety.py`：规则与风险重算、服务端坐标系换算。
- `drivers/windows_input*.py`：坐标点击后端 + 帧哈希/窗口复核；指针目标点预览数据（供控制台叠加）。
- `server.py` / 控制台：审批卡截图预览组件（沿用现有审批哈希校验）；预览帧不落盘、审批后即弃。
- `tests`：单测 + 扩展 `tests/win32_input_fixture.py` 真机坐标点击（含多屏/混合 DPI 手工记录）。

**验收标准**

- 真机：fixture 窗口坐标点击命中（点击计数 +1）；窗口切换、帧变化、越界、坐标非数字 → 零输入拒绝；审批重放 409；Stop/急停延迟达标；`dry_run` 零输入。
- 多屏与 125%/150% 缩放实测记录进 ADR；未测组合如实标注。
- 安全评审：确认坐标动作未绕过 prohibit、审批一次性、脏帧不执行。

### M3 真实离线语音引擎接入（P0-3「嘴」）

**状态为 Preview**，见 [ADR 0019](adr/0019-offline-voice.md) 和[配置与实测方法](privacy-voice-dom.md)。首个适配器为外部安装的 Vosk。控制台和悬浮页通过 AudioWorklet 采集单声道 PCM，松开或满 30 秒后发回本机，识别结果仅填草稿。引擎分块产生中间和最终结果，浏览器只显示最终文本。已用 Windows Chrome 模拟麦克风和测试引擎验证两页录音、Esc 取消、追加草稿及零任务创建。运行 `python -m pytest -q tests/test_offline_voice.py` 检查适配器和接口，运行 `npm --prefix apps/console test` 检查交互。**真实麦克风与中英文模型转写尚未实测**，不含全局按键录音或实时字幕。

**目标**：按住说话 → 本地离线识别 → 文本进草稿；可选确认后提交。

**新增 ADR 0019《离线语音引擎接入》（扩展 ADR 0015）**：

- 引擎「外部可选安装」：探测用户本机已装的 sherpa-onnx / whisper.cpp / Vosk 绑定（通过 `SpeechEngine` 协议），**项目不打包、不下载权重**；许可证与模型卡清单单列文档，逐项核对。
- 引擎缺失 → 明确降级文字输入（保持现状语义）；音频仅内存、≤25MB、不落盘、永不联网；识别文本只填草稿，**不能创建/批准/执行任务**（保持 ADR 0015）。
- 新增流式结果协议（partial/final、取消、超时），允许 M5 的打断场景复用。

**交付物**

- `voice.py`：流式引擎协议与可选引擎探测/适配（不新增运行时强依赖，importlib 探测）。
- `cli.py` / `server.py`：`--voice` 下新增 `GET /api/v1/voice`、`POST /api/v1/voice/transcribe`（回环、请求上限、需显式启用）；状态如实展示。
- 控制台 / 悬浮页：按住说话（MediaRecorder → 16k 单声道音频）；松开识别；文本填草稿；无引擎时按钮禁用并说明降级。
- `doctor`：语音引擎状态与降级说明。

**验收标准**

- 真机：安装外部引擎 → 录音 → 中文/英文转写 → 填入草稿；无引擎 → 明确降级且零报错；审计/抓包确认无网络、音频无落盘。
- 延迟与准确率记录（真实测量前不在 README 写数字）。

### M4 原生桌面壳 + 悬浮胶囊 + 打包签名（P0-4「壳」）

**状态为 Windows Preview**，见 [ADR 0020](adr/0020-native-desktop-shell.md) 和[运行方法](desktop.md)。首版采用 Electron 和 PyInstaller，启动独立沙盒服务，提供托盘、置顶可拖动窗口、全局唤起与紧急停止、按住说话入口、审批和 Esc 停止。Windows x64 已生成未签名 NSIS，开发版和打包目录的 EXE 已通过 `npm --prefix apps/desktop/shell run smoke`。未完成 Tauri 实测、干净系统安装卸载、其它平台实测、签名公证和自动更新。

**目标**：安装即用：托盘常驻、全局热键唤起胶囊、看状态/审批/停止/Esc 打断；三平台安装包。

**新增 ADR 0020《原生桌面壳与悬浮胶囊》（并落地 Issue #7 的 Tauri 2 Spike 结论）**：

- 技术选型：优先 Tauri 2（与「Python 内核零依赖 + Web 控制台」契合，体积小）；Spike 结论写入 ADR 后再定。
- 边界：壳只做窗口/托盘/热键/麦克风/通知，**不做任何策略判定**；所有写操作仍走本地 API 的 Host/Origin/CSP/审批校验；壳无法绕过服务端。
- 悬浮胶囊：任务输入、状态、审批卡、停止、语音按钮、Esc 打断/两次退出；置顶、可选点击穿透；不要桌宠也可以（非核心）。
- 全局热键：唤起、按住说话（P0-3）、急停；与现有 `RegisterHotKey`（`hotkey.py`）避免重复注册冲突，由壳统一注册或继续由 Python 注册并在壳内展示状态。
- 打包与分发：Windows NSIS/MSI、macOS notarized DMG、Linux deb/AppImage；Tauri updater + 签名；发布校验和复用 `scripts/checksums.py`；未签名平台如实标注。
- 首启引导复用 `OnboardingCard`；`?overlay=1` 保留为浏览器降级入口。

**验收标准**

- 干净 Windows 机器：安装 → 托盘 → 热键唤起胶囊 → 输入任务 → 审批卡 → 执行 → 停止/急停；卸载无残留进程/服务。
- 壳不能绕过服务端策略（错误 Origin/伪造 Host/直接调 API 均 403）；壳内页面无 CSP 降级。
- macOS/Linux 构建产物在对应平台自测记录；自动更新在测试通道验证一次。

### M5 打断改口 + Guide 屏幕高亮（P1-5 / P1-6）

**Windows Preview** 见 [ADR 0021](adr/0021-capsule-input-guide-revision.md) 和[操作示例](desktop.md)。

- [x] 按钮、Esc、输入后回车或按住说话请求停止。用户核对后提交改口。旧审批失效，已验证步骤作为历史，不重放。中途键入明确停止时需先核对已送达的内容。
- [x] 「编辑区在哪里」自动走只读指导。按名称、AutomationId 或归一化坐标画临时蓝框。鼠标穿透，不抢焦点。无法容纳胶囊时等高亮消失再显示。
- [x] 问「刚才做了什么」或展开胶囊操作记录，查看各步骤及验证状态。跨应用指令限定已授权的内置别名，未经确认不会发送语音草稿。
- [x] `python -m pytest -q -s tests/test_capsule_actions.py`，Windows 交互桌面显式设置 `OPENHANDRAIL_TEST_INPUT=1` 后 21 项通过。自建 Win32 窗口首次字符送达后调用 Stop，单次测得 47 ms 内结束工作线程，测试中字符间隔 40 ms。该值不包含界面、热键或语音时间。
- [x] Windows 字符映射表实际启动并复核进程，随后关闭测试窗口。画图到记事本再输入的三次独立审批使用模拟后端，覆盖窗口更换、同窗口文档切换与焦点丢失。
- [x] `npm --prefix apps/desktop/shell run smoke` 验证原生镂空区域、穿透样式、焦点、超时、胶囊避让和改口后重新审批。前端语音测试用模拟麦克风。
- [ ] 实测物理热键与真实语音端到端的延迟分布，覆盖不同 Windows 版本的记事本、多标签和多显示器。相同标题、相同控件身份的文档仍可能无法区分。

### Windows 胶囊扩展（[单步视觉](adr/0022-capsule-visual-planning.md)与[连续视觉](adr/0024-continuous-vision.md)）

- [x] 启动时绑定其它已打开窗口。本地指令可切换窗口，再单独审批唯一按钮点击或编辑框输入。内置应用仍按原授权范围启动。
- [x] 单步视觉模式按次确认发送范围与模型配置。自然语言规划限当前窗口中的一个目标。指导、演练不派发输入。执行前显示截图和目标，批准后重新核对画面。
- [x] `tests/test_capsule_vision.py` 使用真实 Win32 测试窗口与本机模拟模型验证截图、指导、预览及点击。连续模式在同进程的两个独立窗口中验证了输入、切换及再次输入。测试方法见[桌面说明](desktop.md)。
- [x] 连续模式按任务选择应用范围。每次只规划并审批一个动作，按窗口身份、文字回读或预期控件变化验证结果。在派发前遇到可恢复错误时自动重新规划，最多 2 次，计入总计 8 轮的发送上限。连续流程使用本机模拟模型测试。
- [ ] 使用实际部署的视觉模型验证目标命中率、延迟、图像变化拒绝率、跨应用切换和不同应用的输入效果。

### M6 跨平台驱动（P1-7）

**状态（2026-12-28）**：已交付为 Preview——[ADR 0026](adr/0026-cross-platform-driver-registry.md) 跨平台驱动抽象、[ADR 0027](adr/0027-clipboard-controlled-access.md) 剪贴板受控读写与受控输入基类、[ADR 0028](adr/0028-cross-platform-credential-vault.md) 跨平台凭据。`macos-ax`/`macos-input`/`linux-atspi`/`linux-input` 驱动与显式注册表已落地，非目标平台抛明确错误、禁止静默回退，`doctor`/`system_info` 输出 `platform_drivers` 可用性矩阵。**单测通过；macOS TCC/AX、Linux AT-SPI2/Wayland 与真实桌面输入注入均未真机实测**。详见[验收报告](releases/remaining-parity-acceptance.md)。

- macOS：AXUIElement 只读观察 + TCC 权限引导（`doctor` 如实报告缺哪个权限）；输入用 CGEvent preview，默认关闭。
- Linux：AT-SPI2 只读观察；X11 用 XTest；Wayland 走 XDG Desktop Portal（输入需门户授权，失败诚实降级）；支持矩阵写入文档。
- 每个平台独立 ADR、默认关闭、显式启用、opt-in 真机测试；CI 无法覆盖真实桌面的部分保持「未实测」标注。
- **验收**：对应平台真机测试套件 + 观察/输入矩阵记录。

### M7 生态与增强（P1-8 / P1-9 / P2）

**状态（2026-12-28）**：P1-8 MCP 本地 IPC 写桥已交付 Preview（[ADR 0029](adr/0029-mcp-local-ipc-write-bridge.md)，零监听端口、受限写工具 `create_task`/`get_task_status` 不能代批）；P2-10 文档处理已交付 Preview（[ADR 0031](adr/0031-document-isolation-pipeline.md)，CSV/PDF + diff + 隔离子进程）；P2-11/P2-13 屏幕引导与第二模型核验已交付 Preview（[ADR 0032](adr/0032-overlay-guidance-crosscheck.md)）；P2-12 流式语音 + TTS + 可打断已交付 Preview（[ADR 0030](adr/0030-streaming-voice-tts.md)）。**均单测通过；真实外部 MCP 客户端、真实 Office/PDF、真实 ASR/TTS、叠加层真机穿透均未实测**；P1-9 watch 真机实测与 P2-14 演示素材仍待做。详见[验收报告](releases/remaining-parity-acceptance.md)。

- **P1-8 MCP 本地 IPC 桥**（[ADR 0029](adr/0029-mcp-local-ipc-write-bridge.md)）。Windows 命名管道 / Unix socket，会话过期，零监听端口。写工具只允许「创建任务 / 查询状态」，不得代批。外部 Agent 看不到未共享区域。
- **P1-9 watch 真机实测**：Windows 100ms 节奏帧率/CPU/OCR 命中率实测；命中后「建议任务」需用户确认才创建（仍不自动执行）。
- **P2-10 文档工具**、**P2-11 编号/网格/point-and-speak**、**P2-12 本地 TTS 播报 → Live Voice**、**P2-13 可选第二模型核验**、**P2-14 演示视频/GIF**：各自独立 ADR/设计，按 P2 顺序排期。

---

## 4. 明确不照搬的部分（安全模型差异）

| Skydive 做法 | OpenHandrail 取舍 |
| --- | --- |
| 三档审批：Ask every time / **Smart 自动放行已验证低风险步** / **会话级 Turbo** | 保留 `prohibit` / `require_approval` / `allow` 三态；**不做自动放行档位**；坐标点击与外部副作用一律逐次审批。若未来要做，只能作为显式可选、默认关、且不覆盖硬性禁止 |
| 模型直接决定点击坐标与风险 | 模型只输出受限 JSON 计划与归一化坐标；风险、边界、坐标系换算、窗口复核全部由服务端重算 |
| 云端 Live Voice（Gemini/OpenAI/Qwen 实时语音）默认可选 | 离线优先；音频不出本机；云端实时语音默认永不开，需单独 ADR |
| 官方闭源账号桥（ChatGPT/Codex 登录） | 只做公开 API Key / 本地 OpenAI-compatible 适配器 |
| 「模型写代码执行」（browser-use 式） | 维持动作白名单，不接受脚本/Shell/任意字段（ADR 0003 边界不变） |
| watch 命中直接驱动后续动作 | 只通知；「建议任务」需用户确认 |

---

## 5. 与现有 Issue / ADR 的衔接

| 本文项 | 现有编号 | 说明 |
| --- | --- | --- |
| 视觉输入 | Issue #8（Provider 验证矩阵） | 视觉模型实测需回填 #8；新增 ADR 0017，扩展 ADR 0003（Provider 纯文本能力声明） |
| 坐标动作与预览 | 新 ADR 0018 | 扩展 ADR 0008（受控输入预览）与 `safety.py` 规则 |
| 离线语音引擎 | ADR 0015 既有接口 | 新增 ADR 0019；`voice.py` 落地 |
| 原生壳 / 胶囊 / 打包 | Issue #7（Tauri 2 Spike）、Issue #10 P0 | 新 ADR 0020；ADR 0011 的浏览器悬浮页保留为降级 |
| 打断改口 / Guide 高亮 | Issue #10 P1 感知、ADR 0010/0014 | [ADR 0021](adr/0021-capsule-input-guide-revision.md) 扩展检查点与重规划语义 |
| 跨平台驱动 | Issue #10 P2 | macOS AX / Linux AT-SPI（[ADR 0026](adr/0026-cross-platform-driver-registry.md)–0033） |
| MCP 写桥 | Issue #10 P2、ADR 0012 | 已落地 [ADR 0029](adr/0029-mcp-local-ipc-write-bridge.md) |
| watch 真机与闭环 | ADR 0016（已合入） | 先补真实 Windows 实测记录 |
| 文档工具 / Live Voice / 双脑 / 演示素材 | Issue #10 P0/P2 | 独立 ADR/设计，按 P2 排期 |

实施时同步更新：`README.md` 能力表、`docs/roadmap.md`、`docs/security-model.md`、`CHANGELOG.md`、`apps/console` 环境页与类型夹具、`handrail doctor` / `/api/v1/system` 状态字段。

---

## 6. 落地纪律（不变）

1. 新感知/新动作/新入口先写 ADR；默认关闭、显式启用；失败如实降级，不静默回退。
2. 每个里程碑同时交付：单测（含默认关闭回归）+ 真机 opt-in 测试 + 负向安全测试（越界/脏帧/重放/绕过尝试）。
3. 文档只写已验证能力：区分「已实现并实测 / 仅本地模拟服务测试 / 未实现 / 待真实验证」。
4. 不降低任何强制点：服务端重算风险、硬性禁止不可审批绕过、一次性哈希审批、Stop 优先、Host/Origin/CSP/请求上限、凭据不落 SQLite/日志/导出。
5. 每个里程碑完成后回填本文件的状态与证据（命令、数字、真机记录），并更新 Issue #10。
