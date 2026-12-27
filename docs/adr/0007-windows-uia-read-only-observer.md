# ADR 0007：Windows UI Automation 只读观察（preview）

- 状态：Accepted
- 日期：2026-12-26

## 背景

`v0.2` 路线图要求在 Windows 上先把“能看见”做成可评审的增量：枚举前台窗口的 UI Automation 控件树（角色、名称、AutomationId、边界、是否密码字段），但不注入输入、不截图、不调用任何控制模式。项目运行时坚持零第三方依赖（仅 Python 标准库），且 CI 覆盖 Ubuntu / Windows / macOS；因此不能引入 `comtypes`、`pywinauto` 或 `uiautomation` 作为运行时依赖，也不能假设交互式桌面会话始终存在。

## 决策

1. **标准库 `ctypes` 直调 COM**。`src/handrail/drivers/windows_uia.py` 调用 `CoCreateInstance(CLSID_CUIAutomation)` 取得 `IUIAutomation`，使用 Control View TreeWalker（`get_ControlViewWalker`）遍历前台窗口（`ElementFromHandle`，失败回退 `GetRootElement`）的后代控件。vtable 槽位已对照 `UIAutomationCore` 类型库核对并在 Windows 真机实测。
2. **只读边界**。只读取 `CurrentControlType`、`CurrentName`、`CurrentAutomationId`、`CurrentBoundingRectangle`、`CurrentIsPassword`；不调用任何 UIA 控制模式（无 Invoke / SetValue / SetFocus / Selection / Scroll），不截图，不注入键鼠，不修改窗口。
3. **资源与隐私上限**。默认最大深度 10（上限 12）、最多 80 个控件（上限 200），超出时在观测里标记 `truncated=true`；密码字段（`IsPassword=true`）的名称一律替换为 `••••••`；名称截断到 160 字符、AutomationId 截断到 64 字符；无名称的容器控件（`group` / `pane` / `custom` / `title_bar`）不进入模型上下文。
4. **元素 ID 只在一帧内有效**。输出元素按先序编号为 `uia-0..uia-N`，仅用于引用当前这一次观测；不承诺跨帧稳定。跨帧稳定 ID 与目标校验属于真实输入里程碑（v0.3）的准入内容。
5. **独立驱动、显式选择**。`WindowsUiaObserverDriver`（id `windows-uia`）声明 `real_input=false`、`actions=()`、`verification="none"`、`experimental=true`，`execute` 一律抛出 `DRIVER_READ_ONLY`。默认不启用，必须通过 `handrail serve --driver windows-uia` 选择；驱动名无效或选中的驱动在当前平台不可用时直接报错退出，不静默回退。
6. **不可信内容照旧处理**。窗口标题与控件名称拼入 `Observation.untrusted_content`，继续经过 `scan_untrusted_text` 提示注入扫描并转义进入提示词；不因来源是本地 UIA 而放松。
7. **仅在 `dry_run` / `guide` 或降级路径下有产出**。使用只读驱动时 `dry_run`/`guide` 可基于真实控件树生成计划；`act` 模式会在第一步以 `DRIVER_READ_ONLY` 诚实失败（同时修复运行中步骤在任务失败后残留 `running` 的审计缺口）。

## 后果

- 正面的：在零新增依赖下获得可评审、可测试的 Windows 只读感知；`handrail doctor` 与 `/api/v1/system` 报告 `uia_observer` 状态；单元测试可在任意平台用假控件树覆盖遍历、截断与 COM 句柄释放逻辑；真实读取集成测试默认跳过、由 `OPENHANDRAIL_TEST_UIA=1` 显式启用并在 Windows 上通过。
- 代价与风险：vtable 槽位为手工声明，升级 Windows 或替换接口时必须重新对照类型库；UIA 调用跨进程，目标应用无响应时观测可能阻塞；无交互桌面会话 / CI 上不可用；Chromium 系应用通常需要开启可访问性才暴露完整树；目前不读取 ValuePattern 文本、Enabled/Offscreen 等更多属性。
- 后续：真实输入驱动（v0.3）应复用本观察器做执行后状态复核，并在此之前完成跨帧稳定 ID、目标校验、超时与安全评审；macOS AX 与 Linux AT-SPI 只读观察按路线图另行推进。

## 更新（v0.3.0-alpha.2）

- 新增只读属性 `IsEnabled`（vtable 槽位 28）与 `IsOffscreen`（38），`sanitize_element` 输出的元素新增 `enabled` / `offscreen` 布尔字段（读取失败时 `enabled` 默认 `true`、`offscreen` 默认 `false`）。
- 新增 `run_with_timeout(fn, timeout)` 与 `DEFAULT_OBSERVE_TIMEOUT = 3.0`：`observe_foreground(..., timeout=3.0)` 在守护线程执行，超时抛 `UiaError("UIA_TIMEOUT")`，驱动映射为 `AppError(UIA_TIMEOUT, 503)`。超时后放弃的工作线程不参与后续流程，目标响应后自行退出；COM 调用无法协作取消。
- 本次更新只增加属性读取与超时等待边界，不改变“只读、无控制模式、不截图、不注入”的决策。

## 更新（v0.3.0-alpha.4）

- 为受控输入驱动的 `type_text` 读回校验新增 `read_focused_value(fingerprint, *, max_chars=4000, timeout=3.0)`：对**当前焦点控件**获取只读 `ValuePattern`（`GetCurrentPattern(10002)`，vtable 槽位 16）并调用 `get_CurrentValue`（槽位 4），是观察器模块唯一的 UIA 控制模式调用；从不调用 `SetValue` 或任何会改变状态的方法。
- 读回前用 `is_expected_readback_target(info, fingerprint)` 判定：焦点控件的 `(role, name, automation_id)` 必须与调用方给出的目标指纹一致，且 `is_password=false`（密码字段即使指纹匹配也返回 `None`，不获取 ValuePattern）；文本超过 4000 字符、无 ValuePattern、读取失败或 3 秒超时均返回 `None`，文本不会被记录或传播到异常消息。
- `windows-uia` 只读观察驱动本身不使用该函数：其 `observe` 仍只读上列属性、`actions=()`、`execute` 抛 `DRIVER_READ_ONLY`。原“不调用任何 UIA 控制模式”的边界据此限定为：不调用任何写入或动作方法（Invoke / SetValue / SetFocus / Selection / Scroll）。

## 更新（v0.3.0-alpha.5）

- 新增只读 `runtime_id`：`describe` 调用 `IUIAutomationElement.GetRuntimeId`（vtable 槽位 4）读取一维 `VT_I4` 的 `SAFEARRAY`，取前 8 个整数拼成点分十进制字符串（≤64 字符），`sanitize_element` 输出 `runtime_id`（读取失败或结构不符时为 `""`）；读取后立即 `SafeArrayDestroy`。`GetRuntimeId` 是只读标识查询，不改变控件状态。
- 用途：仅用于受控输入在同一桌面会话内跨帧定位控件（见 [ADR 0008](0008-windows-controlled-input-preview.md) 的 v0.3.0-alpha.5 更新）；`windows-uia` 只读观察驱动的 `observe` 仍只读上列属性、`actions=()`、`execute` 抛 `DRIVER_READ_ONLY`，行为不变。
- 说明：runtime id 由各 UIA Provider 提供，仅在控件于桌面会话内的生命周期中稳定，不保证跨会话或控件重建后不变，也不是安全边界；缺失时调用方回退到 `(role, name, automation_id)` 指纹。
