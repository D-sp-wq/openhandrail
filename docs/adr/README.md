# ADR 目录

记录对 OpenHandrail 架构与安全边界有长期影响的决策。状态为 `Accepted` 的 ADR 描述当前实现；修改这些决策需要新的 ADR 或在 PR 中明确说明并获维护者同意。

| 编号 | 决策 | 状态 |
| --- | --- | --- |
| [0001](0001-server-side-safety-boundary.md) | 安全强制点放在服务端控制面，模型输出是不可信计划 | Accepted |
| [0002](0002-driver-scope-v0.1.md) | v0.1 只提供沙盒驱动与 Windows 只读探针，不注入真实桌面输入 | Accepted |
| [0003](0003-provider-capabilities-text-only.md) | Provider 能力显式声明；v0.1 仅文本结构化规划 | Accepted |
| [0004](0004-session-memory-credentials.md) | v0.1 凭据只保留在服务进程内存，不伪造钥匙串持久化 | Superseded in part by 0006 |
| [0005](0005-local-web-console.md) | 以本地 Web 控制台 + 回环 HTTP API 作为 v0.1 界面 | Accepted |
| [0006](0006-windows-credential-manager.md) | Windows 凭据管理器显式持久化 API Key（opt-in），其他平台仍回退会话内存 | Accepted |
| [0007](0007-windows-uia-read-only-observer.md) | Windows UI Automation 只读观察（preview）：`ctypes` 直调 COM、无控制模式、显式选择、深度/数量上限与密码脱敏 | Accepted |
| [0008](0008-windows-controlled-input-preview.md) | Windows 受控输入预览（`windows-input`）：SendInput 白名单动作、显式选择、前台窗口/控件身份（UIA RuntimeId 优先，回退指纹）/指针复核、密码字段拒绝、停止优先、`type_text` 的只读 ValuePattern 文本读回校验（其余动作无状态验证）、`ActionResult` 返回契约（`OBSERVATION_TIMEOUT` 仅属重观察动作） | Accepted |
| [0009](0009-emergency-stop-hotkey.md) | Windows 全局紧急停止热键（`RegisterHotKey`，独立线程消息循环，不装键盘钩子、不要管理员）：只停不启，默认 `Ctrl+Alt+Shift+Escape`（可改/关闭），注册失败如实上报；`ControlPlane.emergency_stop()` 先置位再落库停止所有活跃任务 | Accepted |
| [0010](0010-step-observation-and-recovery.md) | 步骤间观察、受限启动、跨应用规划与一次性显式恢复 | Accepted |
| [0011](0011-summon-hotkey-overlay.md) | 全局唤起热键与控制台悬浮模式（Windows `RegisterHotKey` + `?overlay=1` 浏览器悬浮预览）：默认 `Ctrl+Alt+Space`（可改/关闭），按下仅打开本机悬浮页、不能创建/批准/执行任务，与紧急停止热键冲突时启动报错（退出码 2） | Accepted |
| [0012](0012-mcp-read-only-and-demo.md) | MCP 只读服务先行（stdio，四个只读工具、无写工具、SQLite 只读打开、白名单脱敏）与免 Key 演示一键闭环；写工具需单独 ADR 评审 | Accepted |
| [0013](0013-perception-fusion-read-only.md) | 感知融合只读观察（UIA 控件树 + 截图元数据统一结构、默认关闭显式开关、密码元素剔除、截图不落盘、按应用遮罩预留接口）与 Provider 验证矩阵（沙盒规划探针、可脱敏报告、无 Key 不伪造） | Accepted |
| [0014](0014-long-task-checkpoints-workflow-replay.md) | 长任务分段检查点（单段 ≤8 步、总预算 32 步、最多恢复 3 次、重启保留全验证检查点恢复资格、待审批不复活）与工作流录制回放（仅 verified 任务可编译、文本参数化、回放走同一策略/审批管线非免审批）；借鉴 OpenAdapt/Skyvern/UFO 原理自行实现，未复制代码（Skyvern AGPL 仅借原理） | Accepted |
| [0015](0015-privacy-mask-voice-dom.md) | 按应用隐私遮罩落地（控制台/CLI/配置文件、建议清单确认才生效、决策进审计、观察与截图全路径覆盖）、离线语音分级接口（默认关闭、无引擎降级、不打包权重、悬浮语音按钮）与浏览器 DOM 只读观察（默认关闭、密码字段剔除、无点击/输入）；借鉴 Valen open-skydive/browser-use 原理自行实现，未复制代码 | Accepted |
| [0016](0016-event-driven-watch.md) | 事件驱动感知 watch（活动期 100ms 自适应截帧、空闲退避 800ms、哈希去重+差分阈值、变化后才 OCR、命中只通知不执行、遮罩全程生效帧不落盘、wait_for_change 原语预留）；借鉴 Valen open-skydive/ThinkFlowLab openSkydive 原理自行实现，未复制代码；非实时视频监控 | Accepted |
| [0017](0017-vision-observation-input.md) | 视觉观察输入 Preview（默认关闭；`windows-uia`/`windows-input` + `--capture-app` + `--vision` + Provider `supports_image_input` 四重门槛；内存 JPEG 帧长边 ≤1280 / ≤400 KiB / 每任务 ≤8 帧，失败降级为无图；遮罩先于采集；帧不落盘不进 SQLite/事件/导出，仅记哈希元数据；请求体带图上限 2 MiB；不新增坐标动作） | Accepted |
| [0018](0018-coordinate-click-and-preview.md) | 坐标动作 `click_at` 与点击前预览 Preview：仅接受归一化 0–1 坐标 + 必填 label，只在附带授权窗口截图帧时可用；始终逐次审批（`approval.coordinate_click`，硬拦截照常）；步骤只存帧哈希与窗口身份，批准后执行前重新抓帧比对（`FRAME_CHANGED` 零输入）；审批卡截图 + 蓝点预览（`GET /tasks/{id}/approval-preview`，仅内存、`no-store`）；`coordinate_point` 客户区物理像素映射与光标回读；点击不验证业务效果（`unverified`） | Accepted |
| [0019](0019-offline-voice.md) | 离线语音输入与草稿确认，显式指定本地 Vosk 模型，控制台和悬浮页按住说话，回环 PCM 仅在内存识别 | Accepted |
| [0020](0020-native-desktop-shell.md) | Electron 桌面壳、置顶胶囊、托盘和独立沙盒服务，Windows NSIS 预览构建 | Preview |
| [0021](0021-capsule-input-guide-revision.md) | Windows 单次桌面授权、只读高亮与打断改口 | Preview |
| [0022](0022-capsule-visual-planning.md) | Windows 胶囊绑定已有窗口、视觉规划逐次确认、单步预览与执行前复核 | Preview |
| [0024](0024-continuous-vision.md) | Windows 连续视觉规划、按任务选择授权范围、逐步审批与本地结果验证 | Preview |
| [0025](0025-browser-office-dialogue.md) | 独立浏览窗口、静态 Office 工作区、文本模型与分句语音对话 | Preview |
| [0026](0026-cross-platform-driver-registry.md) | 跨平台驱动抽象：稳定 `DesktopDriver` 端口 + 分平台实现 + 显式注册表（`macos-ax`/`macos-input`/`linux-atspi`/`linux-input`），非目标平台抛明确错误、禁止静默回退，`DriverCapabilities`/`Observation` 追加能力字段与 `doctor`/`system_info` `platform_drivers` 矩阵 | Preview |
| [0027](0027-clipboard-controlled-access.md) | 剪贴板受控读写：以白名单动作 `clipboard_read`/`clipboard_write` 建模而非外部脚本；`clipboard_write` 恒逐次审批（外部副作用）、`ClipboardService` 默认关闭显式启用、原文仅内存流转不落盘、审计仅记长度与类别、敏感/超长拒绝（`CLIPBOARD_SENSITIVE_BLOCKED`/`CLIPBOARD_TOO_LONG`/`APPROVAL_REQUIRED`/`CLIPBOARD_DISABLED`）；`ControlledInputBase` 平台无关受控输入基类与 macOS/Linux 输入后端、`HotkeyBackend` 端口与 Mac/Linux 热键桩（诚实报告不可用） | Preview |
| [0028](0028-cross-platform-credential-vault.md) | 跨平台凭据后端：`CredentialVault` 端口不变，新增 `MacKeychainVault`（`macos-keychain`，`security` CLI）与 `LinuxSecretServiceVault`（`linux-secret-service`，`secret-tool`/D-Bus）；`default_credential_vault()` 平台探测、无后端降级会话内存（`persistent=False`）不抛异常，`CREDENTIAL_VAULT_UNAVAILABLE`、清除双删、`api_key` 不落 SQLite/导出/响应，`doctor`/`system` 追加 `degraded`/`degraded_reason` | Preview |
| [0029](0029-mcp-local-ipc-write-bridge.md) | MCP 本地 IPC 写桥：命名管道（`\\.\pipe\...`）/ Unix Socket（`AF_UNIX`）零监听端口（绝不绑定 TCP `AF_INET`）、transport 与 stdio 解耦且复用统一 `server.handle`；受限写工具仅 `create_task`/`get_task_status`（`create_task` 复用 `ControlPlane.create_task` 走同一策略/审批管线），请求审批/执行返回 `WRITE_SCOPE_VIOLATION`、未知工具 `UNKNOWN_TOOL`；`McpSessionManager`/`McpSession` 身份+有效期（过期/无效 `SESSION_INVALID`、断开清理）；`--mcp-ipc` 显式启用、默认关闭，响应经 `_scrub`/白名单脱敏 | Preview |
| [0030](0030-streaming-voice-tts.md) | 流式语音与可打断会话（本机 TTS 播报）：音频不出本机、不落盘；`POST /api/v1/voice/stream` 复用 `StreamingSpeechEngine.stream` 输出 `{text, final}` 帧（取消/超时 `VOICE_CANCELLED`/`VOICE_TIMEOUT`，缺引擎 `VOICE_ENGINE_UNAVAILABLE`）；`final` 仅填草稿永不自动提交；`VoiceSessionController.interrupt(by)` 联动 `_TaskSession.request_pause` 且优先于模型输出；`TtsService.announce` 默认关且敏感内容（密钥/密码/token/屏幕正文/剪贴板）一律不朗读、无引擎静默降级 | Accepted |
| [0031](0031-document-isolation-pipeline.md) | 文档隔离处理管线：原件只读（SHA-256 前后断言）、隔离子进程剥离 API Key 等敏感环境、拒宏 `DOC_MACRO_REJECTED`、单文件 30s/50MB 上限（`DOC_PROCESS_TIMEOUT`/`DOC_LIMIT_EXCEEDED`）、审批后另存副本（`APPROVAL_REQUIRED`），扩展 CSV/PDF 只读抽取（PDF 无法抽取降级 `PDF_PARSE_UNAVAILABLE`）与 `DocumentDiff` 单元格/段落级预览 | Preview |
| [0032](0032-overlay-guidance-crosscheck.md) | 屏幕引导叠加与第二模型核验：`OverlayAnnotationService` 只读输出编号/网格/高亮标注（`{element_id,index_or_grid,bbox,source,confidence}`，低置信标 `uncertain`）、`GET/POST /api/v1/overlay/annotations` 只读不注入；`PointAndSpeakResolver`（region+utterance 合并候选、`requires_confirmation`、无法定位 `TARGET_UNRESOLVED` 不猜测）经用户确认才进审批；`CrossCheckProvider.verify` 第二模型默认关，执行模式下分歧降级逐次审批（`approval.crosscheck_divergence`、`crosscheck.divergence` 事件），硬性禁止不可绕过、不替代服务端策略；前端叠加层 `pointer-events:none`、不抢焦点、标来源与置信度 | Preview |
| [0033](0033-native-distribution-auto-update.md) | 原生桌面分发与自动更新：`build.py` 三平台流水线（`--target {win,mac,linux} --sign --notarize --out DIR`，Windows 沿用便携 zip/NSIS、macOS/Linux 骨架在非目标平台或缺工具链时明确报错不假装成功）；流水线内签名（signtool/codesign）/公证（notarytool）为可选项、缺证书如实标注 `signed=false`/`notarized=false` 不阻断；`ReleaseArtifact`（platform/version/signed/notarized/checksum/artifact_path）+ `release-manifest.json` + `SHA256SUMS`；`UpdateVerifier.verify` 受信来源白名单 + SHA-256 校验和 + HMAC 清单验签，验签失败 `UPDATE_SIGNATURE_INVALID`/校验和不符 `UPDATE_CHECKSUM_MISMATCH`/来源不受信 `UPDATE_SOURCE_UNTRUSTED` 均拒绝安装并保留现版本、`check_for_update` 静默降级不阻塞；壳强化 Host/Origin/写请求发送头拦截不绕过服务端策略 | Preview |
