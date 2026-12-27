# ADR 0011：全局唤起热键与控制台悬浮模式（Windows `RegisterHotKey` + `?overlay=1`）

- 状态：Accepted
- 日期：2026-12-27

## 背景

立项目标是对标 Skydive 一类桌面助手的唤起体验：用户在任意应用中按一个组合键，立刻出现一个紧凑的任务输入界面，而不是先找到浏览器标签页再打开完整控制台。ADR 0009 已交付只停不启的全局紧急停止热键（`RegisterHotKey` + 独立监听线程）；本 ADR 在同一基础设施上增加第二个全局热键——唤起悬浮模式，并明确它与紧急停止完全不同的权限边界：**唤起只能打开页面，不能做任何事**。

需要先说清形态：这一版是**浏览器悬浮模式预览**，不是 Tauri 原生悬浮窗。按下热键后由默认浏览器打开本机控制台的紧凑模式（`http://127.0.0.1:<port>/?overlay=1`）；原生置顶悬浮窗、托盘与安装包仍按路线图（Tauri Spike，#7）推进，不在本 ADR 范围，也不得在文档中夸大为已实现。

## 决策

1. **唤起热键只能打开本机页面。** 按下热键的唯一效果是把回环 URL `http://127.0.0.1:<port>/?overlay=1` 交给默认浏览器（`webbrowser.open`）。它**不能创建、批准、继续或执行任务**，不接触 `ControlPlane`，不调用任何 API；任务创建与审批仍只能由用户在页面内操作，并走原有策略与逐次审批流程。热键被误触或被同机进程注入时，最坏情况是多打开一个本机页面。
2. **默认开启、可改、可关。** `handrail serve` 在 Windows 上默认注册 `Ctrl+Alt+Space`（`ctrl+alt+space`）；`--summon-hotkey <SPEC>` 可改（规格规则与 ADR 0009 相同：至少一个 `ctrl`/`alt`/`shift` + 一个按键），`--summon-hotkey off` 关闭。规格非法时 `serve` 以退出码 2 报错退出，不做静默替换。
3. **与紧急停止热键冲突时启动报错。** 两个热键规范化后组合相同（含顺序/大小写差异，如 `alt+ctrl+space` 与 `ctrl+alt+space`）时，`validate_hotkey_pair()` 在注册任何热键之前抛出 `HOTKEY_CONFLICT`，`serve` 以退出码 2 退出并说明改法。理由：同一组合无法区分“停止”与“唤起”两种意图，且第二个 `RegisterHotKey` 本就会以 Win32 1409 失败；提前明确报错优于运行时静默失效。任一热键为 `off` 时不构成冲突。
4. **复用同一监听实现，不破坏紧急停止语义。** `hotkey.py` 抽出通用 `GlobalHotkey`（独立守护线程、消息队列、`RegisterHotKey(NULL, id, mods | MOD_NOREPEAT, vk)`、`WM_HOTKEY` 分发、回调异常隔离、`stop()` 投递 `WM_QUIT` 并注销）；`EmergencyHotkey` 与 `SummonHotkey` 是其子类，分别固定标签、失败降级文案、线程名与热键 id。紧急停止仍是 deny-only（只停不启），行为与既有测试不变。不安装键盘钩子、不创建窗口、不申请管理员、不引入新运行时依赖。
5. **注册失败不致命、也不静默换键。** 组合键被其它程序占用（Win32 1409）或其它注册失败时，`serve` 打印警告后继续提供服务，用户仍可手动打开 `/?overlay=1`；绝不自动改注册另一个组合键。非 Windows 平台打印提示（含可手动打开的悬浮模式 URL）后服务照常运行，不伪造能力；macOS / Linux 全局热键需各自评审。
6. **悬浮模式只保留三件事。** 控制台 `?overlay=1` 进入紧凑模式（`OverlayView`）：任务输入（复用 `TaskComposer` 的 `compact` 变体，隐藏首屏文案、受控示例、信任侧栏与模型设置入口）、当前任务状态与审批卡（复用 `ApprovalCard`，审批语义、哈希绑定与过期规则不变）、停止按钮（任务活跃时显示）。不渲染侧边栏、历史、设置与页脚；不新增或修改任何 API。被唤起时若已有进行中的任务（含等待审批），优先呈现该任务，便于立即处理审批或停止。
7. **Esc 关闭，失败如实提示。** 悬浮模式按 `Esc` 或点关闭按钮调用 `window.close()`；浏览器只允许脚本关闭自己打开的窗口，若页面仍停留，显示“请手动关闭当前标签页”的提示，任务与审批状态不受影响。无障碍语义保持：关闭按钮有可访问名称，状态与错误沿用 `role="status"` / `role="alert"`。

## 设计评审：威胁模型与边界

| 主题 | 结论 |
| --- | --- |
| 谁能触发 | 能向当前交互式桌面会话注入键盘输入的本地进程或用户。触发效果只有打开一个回环页面：不能创建/批准/执行任务，不能绕过审批，最坏情况是打开多余标签页（拒绝服务级别的骚扰）。 |
| 是否监听按键 | 否。与 ADR 0009 相同：没有键盘钩子，系统只在完整组合键按下时投递 `WM_HOTKEY`，不读取、不记录其它按键；`MOD_NOREPEAT` 抑制长按连发（连按仍会多次打开页面，可 `--summon-hotkey off` 关闭）。 |
| 打开什么 | URL 在代码中固定拼装为 `http://127.0.0.1:<bound_port>/?overlay=1`，端口来自服务实际绑定端口；不接受外部输入，不打开任意 URL，不携带任务、审批或凭据参数。 |
| 网络与本地 API | 热键回调在本进程内完成（监听线程 → `webbrowser.open`），不新增网络入口；悬浮页面与完整控制台共用既有回环 API 与鉴权边界。 |
| 权限 | 只需当前用户权限；`RegisterHotKey` 不需要管理员。打开浏览器使用用户默认浏览器与既有登录态，不提升权限。 |
| 组合键冲突 | 与紧急停止热键相同 → 启动退出码 2（决策 3）；被其它程序占用 → 1409 警告后继续（决策 5）。默认 `Ctrl+Alt+Space` 可能与部分输入法/启动器冲突，可改或关。 |
| 审批不可绕过 | 悬浮模式的审批卡与完整控制台是同一组件、同一 API、同一服务端校验（动作哈希绑定、一次性、过期失效）；唤起热键本身不产生任何审批凭据。 |
| 未覆盖 / 残余风险 | 浏览器悬浮模式不是原生置顶窗：可能打开新标签页而非小窗、焦点行为取决于浏览器；锁屏/UAC 安全桌面/其它会话收不到热键；`handrail serve` 未运行时没有热键；非 Windows 未实现；未在真实 Windows 上验证本热键的注册与浏览器打开行为（见测试一节）。 |

## 接口与文件

| 文件 | 变更 |
| --- | --- |
| `src/handrail/hotkey.py` | 抽出 `GlobalHotkey` 通用监听；`EmergencyHotkey` 改为子类（语义与文案不变）；新增 `SummonHotkey`、`DEFAULT_SUMMON_HOTKEY = "ctrl+alt+space"`、`validate_hotkey_pair()`（`HOTKEY_CONFLICT`）、`overlay_url()` / `open_overlay()`（仅打开回环悬浮页，opener 可注入测试）。 |
| `src/handrail/cli.py` | `serve --summon-hotkey`（默认 `ctrl+alt+space`；`off` 关闭；规格非法或与 `--stop-hotkey` 冲突 → 退出码 2）；服务绑定端口后在 Windows 上启动唤起监听并打印生效/失败信息，非 Windows 打印提示后继续；退出时注销。`doctor` 新增 `summon_hotkey` 字段与人类可读输出（默认键当前是否可用）。 |
| `apps/console/src` | 新增 `OverlayView` 组件与 `isOverlayMode()`；`TaskComposer` 增加 `compact` 变体；`App` 在 `?overlay=1` 时渲染悬浮模式并优先选中进行中任务。不改 API 与类型。 |

## 测试

- Python（`tests/test_hotkey.py` 新增 9 项）：默认唤起组合键规格/显示名/键码且与紧急停止默认键不同；`off`/自定义规格解析；冲突校验在规范化后拒绝相同组合（`HOTKEY_CONFLICT`）、默认组合与任一关闭时放行；`open_overlay` 只打开回环 `/?overlay=1` URL（注入 opener 断言）；`SummonHotkey.trigger()` 打开悬浮页并记录状态；回调异常被隔离且不泄露异常文本；非 Windows `start()` 返回 `False` + `UNSUPPORTED_PLATFORM`；CLI 参数默认值/`off`/自定义、非法与冲突规格在启动前返回 2；`doctor` 的 `summon_hotkey` 字段。
- 前端（`OverlayView.test.tsx` 新增 5 项）：`isOverlayMode` 仅 `overlay=1` 启用；紧凑模式只渲染任务输入（无首屏文案、受控示例、信任侧栏、模型设置入口）；等待审批任务显示状态、审批卡与停止按钮，批准/停止回调正确；终态任务不显示停止与审批卡；`Esc` 调用 `window.close` 且浏览器拒绝时显示手动关闭提示。
- 未验证：真实 Windows 上 `Ctrl+Alt+Space` 的注册、与输入法等软件的实际冲突、默认浏览器打开悬浮页的焦点/标签页行为；macOS / Linux 热键（未实现）。

## 后果

- 正面的：任意应用中一键唤起紧凑任务输入与审批处理，接近桌面助手的唤起体感；权限边界比紧急停止更窄（只能打开页面），审批与安全策略零改动；与紧急停止共用已评审的监听基础设施。
- 代价与限制：Windows 独占；默认多注册一个全局组合键（可改/关）；浏览器悬浮模式不是原生置顶窗，体验受浏览器标签页策略影响。
- 后续：Tauri 原生悬浮窗与托盘（#7 Spike 后决策）；macOS / Linux 全局热键各自评审；是否把唤起状态暴露到 `/api/v1/system` 与控制台环境页可另行评估（本版仅 `doctor` 与启动输出如实展示，避免扩大 API 面）。
