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
| [0023](0023-macos-linux-readonly-drivers.md) | macOS / Linux 只读观察驱动 Preview（**未真机实测**）：新增 `macos-probe`、`macos-ax`（AXUIElement + TCC 权限报告）、`linux-probe`、`linux-atspi`（AT-SPI2）；统一只读边界（`actions=()`、`DRIVER_READ_ONLY`、无输入/截图/剪贴板）、深度/数量/3 秒超时上限、密码掩码不下钻、无名容器过滤；`doctor` 新增 `cross_platform`；macOS/Linux 输入预览（CGEvent/XTest/门户）未实现 | Accepted |
| [0019](0019-offline-voice.md) | 离线语音输入与草稿确认，显式指定本地 Vosk 模型，控制台和悬浮页按住说话，回环 PCM 仅在内存识别 | Accepted |
| [0020](0020-native-desktop-shell.md) | Electron 桌面壳、置顶胶囊、托盘和独立沙盒服务，Windows NSIS 预览构建 | Preview |
| [0021](0021-capsule-input-guide-revision.md) | Windows 单次桌面授权、只读高亮与打断改口 | Preview |
| [0022](0022-capsule-visual-planning.md) | Windows 胶囊绑定已有窗口、视觉规划逐次确认、单步预览与执行前复核 | Preview |
