# ADR 0008：Windows 受控输入预览（`windows-input`）

- 状态：Accepted。动作后观察、受限启动、等待计时及恢复的现行规则见 [ADR 0010](0010-step-observation-and-recovery.md)。
- 日期：2026-12-26

## 背景

路线图 v0.3 的准入条件要求：专门的安全评审记录（威胁模型、权限申请、红队用例）、Windows 实机可复现测试、失败冻结/停止延迟测量、文档明确支持矩阵。本 ADR 是这份评审记录，并说明第一个受控真实输入驱动的最小实现：**默认不启用**，只有显式 `handrail serve --driver windows-input` 才会注入真实键鼠输入；`sandbox` 仍是默认驱动。

## 决策

1. **独立驱动、显式选择、范围克制。** 新增 `WindowsInputDriver`（id `windows-input`，`experimental=true`、`real_input=true`、`verification="none"`），动作限于 `click_element`、`type_text`、`press_key`、`scroll`、`wait`。**不支持 `open_app`**：当前运行时是“单次观察 → 规划 → 逐步执行”，新打开窗口的控件不在计划时的观察里，因此明确返回 `UNSUPPORTED_ACTION`，不做猜测。不截图、不读剪贴板、不调用任何 UIA 控制模式（没有 Invoke / Value.SetValue / SetFocus）。
2. **输入原语只用标准库 `ctypes`。** `user32.SendInput` 注入 Unicode 字符（`KEYEVENTF_UNICODE`，按 UTF-16 代码单元）、白名单虚拟键（与 `ALLOWED_KEYS` 完全一致，方向键带 `KEYEVENTF_EXTENDEDKEY`）、鼠标左键与滚轮/横向滚轮；`SetCursorPos` 定位后用 `GetCursorPos` **回读校验**，偏差超过 1 像素就放弃点击（`CURSOR_TARGET_MISMATCH`）。驱动初始化时尽力把进程设为 Per-Monitor V2 DPI 感知，使 UIA 边界矩形（物理像素）与指针坐标一致；仅接受中心点落在主屏范围内的控件（`ELEMENT_OFFSCREEN`）。
3. **目标绑定与逐步复核（TOCTOU 防护）。**
   - `observe()` 记录前台窗口（`hwnd`、`pid`、标题、进程名）与控件快照；`execute` 在**每个原子输入事件之前**（每次点击前、每个字符前、每个滚轮刻度前）重新读取前台窗口：`hwnd` 与 `pid` 必须与观察时一致且未最小化，否则 `TARGET_WINDOW_CHANGED` / `TARGET_WINDOW_MINIMIZED`，剩余输入不再发送。标题不作强校验（输入后应用常给标题加 `*`）。
   - 点击/输入前重新做一次只读 UIA 观察，用 `(role, name, automation_id)` 指纹解析计划中的 `uia-<n>`：**同 ID 且指纹一致**才按 ID 接受；否则要求该指纹在新鲜快照中唯一匹配（ID 发生偏移但控件唯一时仍可用）。0 个匹配 → `ELEMENT_CHANGED`，多个匹配 → `ELEMENT_AMBIGUOUS`，绝不猜。没有成功观察过就执行 → `OBSERVATION_REQUIRED`。
   - **密码字段拒绝输入**：新鲜快照里 `is_password=true` 的目标，`type_text` 直接返回 `PASSWORD_FIELD_BLOCKED`，不点击、不发送任何字符（审批通过也不能绕过）。
   - `type_text` 只允许 `role ∈ {edit, document}`（`ELEMENT_NOT_EDITABLE`）；它会先用**一次经过上述全部校验的单击**聚焦该控件，再逐个 UTF-16 单元发送字符。
4. **停止优先、快速冻结。** 每个原子输入事件之前先检查 `cancel_event`（先于前台窗口检查）；`wait` 以可中断方式等待。默认 `type_delay=4ms`，因此从 Stop 到不再发送新字符的最坏延迟约为一次 `SendInput` 调用 + 4ms。**没有全局热键**：Stop 来自本地控制台 / 回环 API（`POST /api/v1/tasks/{id}/control`），或直接结束服务进程。全局紧急快捷键需要单独的交互与键盘钩子设计评审，本版本不做。
5. **诚实审计。** 所有 `ActionResult.verified` 恒为 `False`，驱动 `verification="none"`，运行时因此把任务记为 `completed + verification=unverified` 并附加“存在未经状态验证的动作，不视为已验证完成”。中途停止、前台切换或 `SendInput` 被拒绝时返回 `executed=False` 与稳定错误码，并在摘要里写明**已发送 k/N 个 UTF-16 单元**（不掩饰部分送达）。
6. **不改动、也不绕过策略层。** 动作白名单、风险分级、硬性禁止、外部副作用审批完全复用服务端 `SafetyPolicy`；审批仍绑定 `task_id + step_seq + action_hash` 且一次性；审批通过后执行前重新校验。驱动本身再叠加第 3 条的拒绝条件作为纵深防御。
7. **平台与依赖。** 仅 Windows；非 Windows 时 `build_driver("windows-input")` 与 CLI 以退出码 2 报错，不静默回退；不引入任何运行时第三方依赖（`comtypes` 只用于开发期核对 UIA vtable 槽位，不是运行时依赖）。

## 威胁模型、权限申请与残余风险

- **权限**：只需当前用户权限，不请求管理员，不做 UAC 绕过。Windows 的 UIPI 会阻止向更高完整性级别的窗口注入：`SendInput` 接受的事件数不足时返回 `INPUT_REJECTED`。`handrail serve` 仍只监听 `127.0.0.1`，没有远程入口。
- **被恶意计划 / 被注入的界面文本诱导**：服务端策略仍先拦截支付/删除/凭据类硬性禁止；“发送/提交/上传…”等外部副作用需用户逐次审批，审批卡展示动作摘要；驱动额外拒绝向密码字段输入文本。
- **目标漂移（TOCTOU）**：前台窗口切换、最小化、界面变化、控件重名、指针未到位，都会在执行前被拒绝或中止（错误码见上）。
- **焦点攻击 / 误点**：`type_text` 之前必须单击解析后的可编辑控件获得焦点；每次点击前重新确认前台窗口与指针位置。
- **敏感数据**：不截图、不读 `ValuePattern` 文本、不读剪贴板；键入的文本本身会进入本地 SQLite 的任务计划与事件（用户可查看/导出/清空），文档明确提醒不要在非密码字段里输入机密。
- **挂起与阻塞**：动作前重新观察复用只读 UIA 观察器；自 v0.3.0-alpha.2 起单次观察有 3 秒超时（`OBSERVATION_TIMEOUT`，零输入），被放弃的守护线程可能仍在后台阻塞至目标响应。
- **其余未覆盖**：多屏/负坐标、非 100% 或混合 DPI 缩放（已尽力声明 DPI 感知，但未实测）、触控/手写、输入法合成（IME）、剪贴板与拖拽、全局热键、输入后状态语义验证、跨应用多窗口流程。

## 红队与回归用例（`tests/test_windows_input.py`，91 项）

- 纯函数：指纹解析（同 ID 接受、ID 偏移唯一匹配、改名拒绝、重复匹配 `ELEMENT_AMBIGUOUS`、快照缺失）、边界中心与离屏拒绝（含布尔/字符串坐标）、前台比较（换窗口/换进程/最小化/未绑定）、`ensure_actionable`（`enabled=false` → `ELEMENT_DISABLED`、`offscreen=true` → `ELEMENT_OFFSCREEN`、缺失字段视为可用）、UTF-16 编码（BMP、代理对、孤立代理项拒绝）、键位表与 `ALLOWED_KEYS` 完全一致、滚动方向/格数校验与窗口中心计算。
- 驱动（假后端）：`open_app` → `UNSUPPORTED_ACTION`、未观察 → `OBSERVATION_REQUIRED`、`wait` 的停止语义、点击前的重新观察与指针回读、`TARGET_WINDOW_CHANGED` / `TARGET_WINDOW_MINIMIZED` / `ELEMENT_CHANGED` / `ELEMENT_AMBIGUOUS` / `ELEMENT_OFFSCREEN` / `CURSOR_TARGET_MISMATCH` / `OBSERVATION_FAILED` 且**零输入**；密码字段 `PASSWORD_FIELD_BLOCKED` 且不泄露文本；非可编辑角色 `ELEMENT_NOT_EDITABLE`；孤立代理项在点击前 `INVALID_TEXT`；逐字符停止（已发送 1/3、仅 1 个单元送达）、中途前台切换中止、`SendInput` 拒绝的部分送达说明；按键的扩展键标志；滚轮逐刻度发送与 `WINDOW_RECT_UNAVAILABLE`。
- 驱动（假后端，v0.3.0-alpha.2 新增）：禁用/离屏标志的 click 拒绝且零调用、禁用输入框的 type_text 拒绝、动作前重观察 `UIA_TIMEOUT` → `OBSERVATION_TIMEOUT` 且零调用。
- 返回契约（v0.3.0-alpha.3 新增）：`ACTION_RESULT_CONTRACT` 覆盖全部对外动作且错误码全大写下划线、与 `CROSS_ACTION_REJECTIONS` 不相交；`OBSERVATION_TIMEOUT` 只属于 `click_element` / `type_text`，`press_key` / `scroll` / `wait` 不重新观察、即使观察器配置为超时也不受影响；成功结果 `executed=True` / `error_code=None` / `verified=False`；`open_app` 返回跨动作拒绝码且零调用。
- `ControlPlane` 集成（假后端，v0.3.0-alpha.3 新增）：动作前重新观察超时 → 任务 `failed` + `OBSERVATION_TIMEOUT` + `unverified`，`task.failed.step_seq` 指向未执行的那一步，错误消息为“第 n 步未执行：动作前重新观察失败：…”，`action.completed` 事件 `executed=False`，零输入；超时发生在第 2 步时第 1 步保留 `done + unverified` 审计；初始观察超时在规划前失败（`UIA_TIMEOUT`、`plan == []`、无 `action.started`）；非 `windows-input`（沙盒）驱动的 `input_control.enabled=false`、`actions=[]`、`result_contract={}`。
- ValuePattern 读回（v0.3.0-alpha.4 新增）：`value_readback_verdict` 的 `match` / `mismatch` / `unavailable` 判定；`type_text` 读回一致 → `verified=True`（读回两次同一指纹）；已有内容追加匹配；不一致保持 `unverified` 且摘要不泄露读回文本；读回不可用、读回异常不崩溃也不验证；密码字段零读回；停止/中断时不读回；`click_element` / `press_key` / `scroll` / `wait` 从不读回；`ControlPlane` 下全部步骤 `verified` 的任务为 `verified`、混合计划与 `mismatch` 仍为 `unverified`；真实窗口的换行丢弃 `mismatch` 与聚焦密码框读回为 `None`。
- 运行时身份（v0.3.0-alpha.5 新增）：`identity_matches` 在双方都带 `runtime_id` 时比较 runtime id（改名仍匹配、同名孪生按 runtime id 区分、runtime id 变化视为重建并 `ELEMENT_CHANGED`），任一方缺失时回退到 `(role, name, automation_id)` 指纹；`sanitize_element` 的 `runtime_id` 默认为空、透传、≤64 字符；真实窗口两次观察的 edit/button/password runtime id 非空、稳定且互不相同，按钮改名为“已改名”后仍按 runtime id 解析并点击成功。
- `ControlPlane` 集成（假后端）：多步计划执行后 `verification=unverified`、每个步骤 `unverified`；密码字段计划 `PASSWORD_FIELD_BLOCKED` 且零输入；硬性禁止点击在策略层 `POLICY_PROHIBITED`、永不到达驱动；外部副作用点击等待一次性审批（批准前零输入，批准后只点击一次）；输入中 `stop_task` → 任务 `stopped`、步骤 `STOPPED`、摘要写明已发送 1/5；含 `open_app` 的计划诚实失败。
- 真实 Windows 集成（`OPENHANDRAIL_TEST_INPUT=1`，默认跳过）：自建原生 Win32 窗口（EDIT、密码 EDIT、BUTTON、`WS_DISABLED` 按钮）作为前台窗口，真实 `SendInput` 键入 `Hello 世界 123` 并用 `WM_GETTEXT` 读回一致、`BACKSPACE` 删除末字符、点击按钮命中一次、密码字段被拒且文本为空、滚动被接受、输入 400 字符中途取消在 0.5s 内返回且取消后至多多送 1 个字符；禁用按钮被 UIA 报告 `enabled=false` 且点击被 `ELEMENT_DISABLED` 拒绝（v0.3.0-alpha.2 新增）。

## 实测（2026-12-26，Windows 本机，Python 3.12.6）

- 真实窗口集成测试 4 项通过（见上）。`Hello 世界 123` 混排文本、BMP 与代理对（emoji 单测）均按 UTF-16 编码发送。
- 停止延迟：默认 `type_delay=4ms`，在 400 字符的 `type_text` 进行中设置取消事件，6 次采样 `cancel.set()` → `execute` 返回为 **2.0–3.9 ms**，每次取消后送达的字符增量为 0（单测/集成断言上界为“最多再送 1 个字符”）。
- 失败冻结：所有拒绝路径的测试断言均为“未调用任何输入原语”；中途中止路径断言只送达了摘要里写明的单元数。

## 后果

- 正面的：第一次具备可评审的 Windows 受控输入能力；默认关闭、显式启用；每步前复核目标窗口、控件指纹与指针；密码字段结构性拒绝；停止延迟为毫秒级；所有结果诚实标为 `unverified`；`/api/v1/system.input_control`、`handrail doctor` 与控制台环境页如实展示是否启用。
- 代价与限制（支持矩阵）：Windows 10/11 交互式桌面、单个前台窗口、主屏坐标；只支持 5 类白名单动作、无 `open_app`；只能向 `edit`/`document` 控件输入；无输入后状态验证、无全局热键；单次观察有 3 秒超时（v0.3.0-alpha.2）；目标窗口提升权限时会被 UIPI 拒绝。
- 后续：步骤间重新观察/重规划（跨应用多步）、跨帧稳定元素 ID、读取 `ValuePattern` 做真实验证（`Enabled`/`Offscreen` 已于 v0.3.0-alpha.2 读取并用于输入前拒绝）、更多真实应用实测矩阵、全局紧急停止设计评审、截图感知。

## 更新（v0.3.0-alpha.2）

- 输入前可用性拒绝：`ensure_actionable(element)` 在点击与文本输入前检查 UIA 属性——`offscreen=true` → `ELEMENT_OFFSCREEN`，`enabled=false` → `ELEMENT_DISABLED`（零输入）。
- 动作前重新观察超时：观察器 3 秒超时（`UIA_TIMEOUT`）在受控输入中映射为 `OBSERVATION_TIMEOUT`，未发送任何输入；原“无超时保护”的残余风险降级为“被放弃的守护线程可能仍在后台阻塞直至目标响应”。
- 红队用例增至 62 项（新增禁用/离屏拒绝、重观察超时零输入，以及真实窗口里禁用按钮的 `ELEMENT_DISABLED` 验证）；`tests/win32_input_fixture.py` 新增 `WS_DISABLED` 按钮。

## 更新（v0.3.0-alpha.3）

- **`ActionResult` 返回契约（`ACTION_RESULT_CONTRACT`，模块级常量）。** 驱动为每个对外动作声明可能返回的稳定错误码集合；`CROSS_ACTION_REJECTIONS = {UNSUPPORTED_ACTION, UNSUPPORTED_PLATFORM}` 用于 `open_app`、未知动作类型与非 Windows 宿主（不属于任何单动作的契约）。成功结果：`executed=True`、`error_code=None`、`verified=False`；失败结果：`executed=False`、非空摘要（部分送达时写明已发送 `k/N` 个 UTF-16 单元）与下表列出的错误码之一。

| 动作 | 声明的错误码 |
| --- | --- |
| `click_element` | `CURSOR_TARGET_MISMATCH`、`ELEMENT_AMBIGUOUS`、`ELEMENT_CHANGED`、`ELEMENT_DISABLED`、`ELEMENT_NOT_FOUND`、`ELEMENT_NOT_VISIBLE`、`ELEMENT_OFFSCREEN`、`INPUT_REJECTED`、`INPUT_UNAVAILABLE`、`OBSERVATION_FAILED`、`OBSERVATION_REQUIRED`、`OBSERVATION_TIMEOUT`、`SCREEN_UNKNOWN`、`STOPPED`、`TARGET_WINDOW_CHANGED`、`TARGET_WINDOW_MINIMIZED` |
| `type_text` | `click_element` 的全部错误码 + `ELEMENT_NOT_EDITABLE`、`INVALID_TEXT`、`PASSWORD_FIELD_BLOCKED` |
| `press_key` | `INPUT_REJECTED`、`INPUT_UNAVAILABLE`、`OBSERVATION_REQUIRED`、`STOPPED`、`TARGET_WINDOW_CHANGED`、`TARGET_WINDOW_MINIMIZED`、`UNSUPPORTED_KEY` |
| `scroll` | `CURSOR_TARGET_MISMATCH`、`ELEMENT_NOT_VISIBLE`、`ELEMENT_OFFSCREEN`、`INPUT_REJECTED`、`INPUT_UNAVAILABLE`、`INVALID_SCROLL`、`OBSERVATION_REQUIRED`、`SCREEN_UNKNOWN`、`STOPPED`、`TARGET_WINDOW_CHANGED`、`TARGET_WINDOW_MINIMIZED`、`WINDOW_RECT_UNAVAILABLE` |
| `wait` | `STOPPED` |

- **`OBSERVATION_TIMEOUT` 只属于会重新观察的动作。** 只有 `click_element` 与 `type_text` 在执行前重新做只读 UIA 观察，因此只有它们声明并能返回 `OBSERVATION_TIMEOUT`。`press_key`、`scroll`、`wait` 不做 UIA 重观察，即使观察器被配置为会超时也不会触发（回归测试：武装 `UIA_TIMEOUT` 后三者仍返回成功且 `observe` 调用次数不增加）。
- **对外暴露。** `ControlPlane.system_info()["input_control"]["result_contract"]` 仅在当前驱动为 `windows-input` 时输出 `{动作: 排序后的错误码列表}`，其他驱动为 `{}`；控制台 `SystemInfo.input_control.result_contract` 类型与测试夹具同步。
- **任务级失败语义（回归测试）。** 动作前重新观察超时时，`ControlPlane` 以 `OBSERVATION_TIMEOUT` 失败当前步骤与任务（`verification=unverified`，`task.failed.step_seq` 指向该步骤，错误消息“第 n 步未执行：动作前重新观察失败：…”，零输入），此前步骤保留 `done + unverified` 审计，后续步骤保持 `pending`；初始观察超时发生在规划之前，任务以 `UIA_TIMEOUT` 失败（`plan == []`、`step_seq=null`、不产生 `action.started`）。
- **红队用例 62 → 71 项。** 新增 `ActionResultContractTests` 5 项（每个对外动作都有契约、`OBSERVATION_TIMEOUT` 仅属 `click_element`/`type_text`、成功与跨动作拒绝形态、`click_element`/`type_text` 的超时失败与声明一致、`press_key`/`scroll`/`wait` 不触发观察）；`InputDriverControlPlaneTests` 新增 4 项（第 1 步重观察超时零输入并按契约码失败、第 2 步超时保留第 1 步审计、初始观察超时在规划前失败、非 `windows-input` 驱动的 `result_contract` 为空）；多步计划用例补充断言 `system_info["input_control"]["result_contract"]` 的键集合等于 `set(ACTIONS)`。
- **版本与文档。** 版本号 `0.3.0a3` / `0.3.0-alpha.3`；`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md`、`CHANGELOG.md` 同步契约与测试数。

## 更新（v0.3.0-alpha.4）

- **对既有决策的修订。** 本更新替换“诚实审计”中“所有 `ActionResult.verified` 恒为 `False`”的表述：`type_text` 在只读 ValuePattern 文本读回一致时返回 `verified=True`，其余动作仍恒为 `False`。决策 1 的“不调用任何 UIA 控制模式”限定为不调用任何写入或动作方法（仍无 `Invoke` / `Value.SetValue` / `SetFocus` / `Selection` / `Scroll`）：唯一的模式调用是 `type_text` 读回校验中的只读 `ValuePattern.get_CurrentValue`。
- **只读 ValuePattern 文本读回（`windows_uia.read_focused_value`）。** `GetCurrentPattern(UIA_ValuePatternId=10002)` 与 `get_CurrentValue` 的 vtable 槽位（16 / 4，`IUIAutomation.GetFocusedElement` 为 8）已对照 UIAutomationCore 类型库核对。驱动在聚焦点击并 `_settle` 之后（记为“前”）、发送完所有 UTF-16 单元之后（记为“后”）各读一次**当前焦点控件**的文本。只有同时满足以下条件才返回文本，否则视为不可读回（`None`）：① 焦点控件的 `(role, name, automation_id)` 指纹与刚解析出的目标元素完全一致（`is_expected_readback_target`）；② 该控件 `is_password=false`——密码字段即使指纹匹配也不调用 `GetCurrentPattern` 直接返回 `None`；③ 文本长度 ≤ 4000 字符；④ 读回在 3 秒观察超时内完成（复用 `run_with_timeout` / `observe_timeout`）。任何异常或超时都返回 `None`，不向外抛出。
- **判定与结果（纯函数 `value_readback_verdict`）。**
  - `before + text == after` → `match`：`ActionResult(executed=True, verified=True)`，摘要为“…；UI Automation ValuePattern 文本读回一致，已通过状态验证。”
  - 不相等 → `mismatch`：`executed=True, verified=False`，摘要为“…；UI Automation ValuePattern 文本读回与预期不一致，未通过状态验证。”
  - 任一读回为 `None` → `unavailable`：`executed=True, verified=False`，摘要为“…；未能通过 ValuePattern 读回控件文本（不可用、焦点已离开或读回超时），未做状态验证。”
  - 读回的文本只在本地参与比较，**绝不**写入摘要、事件、任务记录或异常消息（测试用哨兵值断言不泄露）。首次读回不一致时，在 `readback_wait`（默认 0.3 秒，`cancel_event.wait` 可被停止唤醒）内重读，以容忍目标 UI 线程尚未处理完最后按键；超时即按当前结果判定。
- **边界。** 只有 `type_text` 使用读回；`click_element` / `press_key` / `scroll` / `wait` 不做任何读回，`verified` 恒为 `False`，错误码契约 `ACTION_RESULT_CONTRACT` 不变。判定要求“在已有文本末尾追加”的严格相等：点击落在文本中间、应用自动改写或丢弃按键时只会得到 `mismatch`（少验证），不会假验证；`document` 等没有 ValuePattern 的控件得到 `unavailable`。读回不是输入的前置条件：`type_text` 只要发送成功仍返回 `executed=True`，读回只决定 `verified`。
- **能力声明与任务级验证。** `WindowsInputDriver.capabilities().verification` 由 `"none"` 改为 `"value_pattern"`。`ControlPlane._complete_success_locked` 对 `"value_pattern"` 的规则：**所有已完成步骤**的 `verification` 均为 `verified` 时任务才记为 `verified`，否则仍为 `unverified` 并附加“不视为已验证完成”。`"semantic"`（沙盒；未验证步骤直接 `STEP_VERIFICATION_FAILED`）与 `"none"` 驱动的行为不变。混合计划（如 `type_text` + `press_key`）即使文本步骤验证通过，任务仍为 `unverified`。控制台环境页的校验徽标显示“ValuePattern 文本读回（仅 type_text）”，启用状态文案与 `handrail doctor` 的 `input_control.note` 同步说明。
- **红队用例 71 → 85 项（`tests/test_windows_input.py`）。** 新增 `ValueReadbackVerdictTests` 1 项（精确相等、替换/丢弃为 `mismatch`、`None`/非字符串为 `unavailable`）；`ValueReadbackTests` 8 项（读回一致 → `verified=True` 且以同一指纹读回两次；已有内容追加匹配；不一致保持 `unverified` 且不泄露读回内容；不可用；读回异常不崩溃、不验证、不泄露异常文本；密码字段 `PASSWORD_FIELD_BLOCKED` 且零读回；中途停止只在点击后读一次；`click_element` / `press_key` / `scroll` / `wait` 从不读回）；`InputDriverControlPlaneTests` 3 项（全步骤 `verified` → 任务 `verified`；混合计划仍为 `unverified` 且第一步保留 `verified`；读回不一致 → 任务 `completed + unverified`）；真实 Windows 集成 5 → 7 项（单行 EDIT 丢弃换行 → 读回 `mismatch`、`verified=False`；点击聚焦密码框后 `read_focused_value` 返回 `None`）。`tests/test_windows_uia.py` 新增 `ReadbackTargetTests` 3 项（仅指纹匹配且非密码的控件可读；密码字段即使指纹匹配也拒绝；无名 EDIT 按 role + automation_id 匹配）。
- **验证（Windows，Python 3.12.6）。** `python -m pytest -q -rs` 默认 189 passed / 10 skipped（96 subtests passed）；`OPENHANDRAIL_TEST_INPUT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_OS_VAULT=1` 时 198 passed / 1 skipped；`python -m unittest discover -s tests -q` 199 项 OK（skipped=10），显式启用后 199 项 OK（skipped=1）。`tests/test_windows_input.py`：默认 78 passed / 7 skipped，`OPENHANDRAIL_TEST_INPUT=1` 时 85 passed；`tests/test_windows_uia.py`：默认 41 passed / 2 skipped，`OPENHANDRAIL_TEST_UIA=1` 时 42 passed / 1 skipped。`npm --prefix apps/console test` 20 项通过、`run build` 通过。真实窗口实测：空 EDIT 键入 `AB` → 读回一致 `verified=True`；再键入 `C` → 以 `AB` 为 before 读回 `ABC` 一致；键入 `A\nB`（单行 EDIT 丢弃换行）→ 读回 `AB` ≠ `A\nB` → `verified=False`；聚焦密码框后读回为 `None`。
- **版本与文档。** 版本号 `0.3.0a4` / `0.3.0-alpha.4`；[ADR 0007](0007-windows-uia-read-only-observer.md) 追加同一边界更新；`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md`、`CHANGELOG.md`、`SECURITY.md` 同步。

## 更新（v0.3.0-alpha.5）

- **跨帧稳定元素标识（UIA `GetRuntimeId`）。** `windows_uia.py` 新增 `_Session.runtime_id(element)`：调用 `IUIAutomationElement.GetRuntimeId`（vtable 槽位 4，已对照 UIAutomationCore 类型库），读取一维 `VT_I4` 的 `SAFEARRAY`（最多前 8 个整数），拼成点分十进制字符串（≤64 字符），读完后 `SafeArrayDestroy` 释放；结构不符、读取失败或为空时返回 `""`。`sanitize_element` 输出新增 `runtime_id` 字段（缺失为 `""`，≤64 字符），`describe` 一并输出。这是只读标识查询，不改变控件状态，不调用任何写入或动作方法。
- **身份解析（`windows_input.identity_matches`）。** `locate_element` 判定“同一控件”的规则改为：两次读取都带非空 `runtime_id` → 比较 runtime id（控件改名仍能定位；同名孪生控件按 runtime id 区分；runtime id 不同视为控件被重建并拒绝，即使 `(role, name, automation_id)` 相同）；任一方没有 runtime id → 回退到 `(role, name, automation_id)` 指纹（与旧行为一致）。同 ID 同身份接受、否则身份必须唯一匹配、零匹配 `ELEMENT_CHANGED`、多匹配 `ELEMENT_AMBIGUOUS` 的既有规则与错误码契约 `ACTION_RESULT_CONTRACT` 不变；runtime id 只用于同一桌面会话内的身份解析，不是安全边界，也不写入摘要。
- **红队用例 85 → 91 项（`tests/test_windows_input.py`）。** 新增 `RuntimeIdentityTests` 4 项（runtime id 优先与单边缺失回退；改名后按 runtime id 定位；同名孪生按 runtime id 区分；重建控件以 `ELEMENT_CHANGED` 拒绝）；真实 Windows 集成 7 → 9 项（两次观察的 edit/button/password `runtime_id` 非空、稳定且互不相同；按钮改名为“已改名”后 `click_element` 仍按 runtime id 解析成功，用纯指纹会得到 `ELEMENT_CHANGED`）；`tests/win32_input_fixture.py` 新增 `set_button_text`（`WM_SETTEXT`）。`tests/test_windows_uia.py` 43 → 44 项（`sanitize_element` 的 `runtime_id` 默认空、透传、64 字符上限）。
- **验证（Windows，Python 3.12.6）。** `python -m pytest -q -rs` 默认 194 passed / 12 skipped（96 subtests passed）；`OPENHANDRAIL_TEST_INPUT=1 OPENHANDRAIL_TEST_UIA=1 OPENHANDRAIL_TEST_OS_VAULT=1` 时 205 passed / 1 skipped；`python -m unittest discover -s tests -q` 206 项 OK（skipped=12），显式启用后 206 项 OK（skipped=1）。`tests/test_windows_input.py`：默认 82 passed / 9 skipped，`OPENHANDRAIL_TEST_INPUT=1` 时 91 passed；`tests/test_windows_uia.py`：默认 42 passed / 2 skipped，`OPENHANDRAIL_TEST_UIA=1` 时 43 passed / 1 skipped。`npm --prefix apps/console test` 20 项通过、`run build` 通过。
- **边界与限制。** runtime id 由各 UIA Provider 提供，只在控件的桌面会话生命周期内稳定（Win32 控件实测跨观察稳定；Chromium/Office 等未实测，可能随 DOM 或重建而变化）；它不是安全边界，安全仍依赖前台窗口复核、身份匹配、指针回读、可用性/密码字段拒绝与策略层。
- **版本与文档。** 版本号 `0.3.0a5` / `0.3.0-alpha.5`；[ADR 0007](0007-windows-uia-read-only-observer.md) 追加 `runtime_id` 读取更新；`docs/security-model.md`、`docs/architecture.md`、`docs/roadmap.md`、`README.md`、`CHANGELOG.md`、`SECURITY.md` 同步。

## 更新（v0.3.0-alpha.6）

- **全局紧急停止热键（[ADR 0009](0009-emergency-stop-hotkey.md)）。** 本 ADR 决策 4 与“后果/支持矩阵”里“没有全局热键”的限制由 ADR 0009 的 Windows `RegisterHotKey` 紧急停止监听补上：`handrail serve` 默认注册 `Ctrl+Alt+Shift+Escape`（`--stop-hotkey` 可改、`off` 关闭），按下只调用 `ControlPlane.emergency_stop()` 停止所有活跃任务（只停不启，不经过 HTTP）。
- **受控输入驱动本身不变。** 动作集、前台窗口/控件身份/指针复核、密码字段拒绝、`type_text` 只读 ValuePattern 读回与 `ACTION_RESULT_CONTRACT` 均未改；热键触发后的停止沿用驱动既有的逐事件 `cancel_event` 检查路径（先 `stop_event.set()`，下一个原子输入事件前生效）。
