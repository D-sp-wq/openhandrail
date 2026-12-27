# ADR 0009：全局紧急停止热键（Windows `RegisterHotKey`）

- 状态：Accepted
- 日期：2026-12-27

## 背景

路线图 v0.3 把“紧急停止与系统级快捷键”列为需要**单独设计评审**的缺口：在此之前 Stop 只能来自本地控制台 / 回环 API（`POST /api/v1/tasks/{id}/control`），或结束服务进程。当 `windows-input` 正在其他应用前台注入输入时，用户必须先把焦点切回浏览器控制台才能点到 Stop，这在“模型执行失控、想立刻夺回控制权”的场景里不够快。需要一条不依赖控制台在前台、不依赖网络、按下即停的本地途径。

## 决策

1. **一个全局热键，只停不启（deny-only）。** 按下热键只做一件事：调用 `ControlPlane.emergency_stop(by="emergency_hotkey")`，立即停止**所有**非终态任务（`queued` / `planning` / `running` / `waiting_approval` / `paused`），清空待审批并把未执行步骤退回 `pending`。热键**永远不能**用于启动、继续、批准、修改目标或输入任何内容。
2. **默认开启、可改、可关。** `handrail serve` 在 Windows 上默认注册 `Ctrl+Alt+Shift+Escape`（`ctrl+alt+shift+escape`）；`--stop-hotkey <SPEC>` 可改成其它组合（字母 A–Z、数字 0–9、F1–F11、Escape、Space，至少一个 `ctrl`/`alt`/`shift` 修饰键），`--stop-hotkey off` 关闭。规格非法时 `serve` 以退出码 2 报错退出，不做静默替换。
3. **只用标准库 `ctypes` + `user32.RegisterHotKey`，不安装键盘钩子、不创建窗口、不申请管理员。** `RegisterHotKey(NULL, id, mods | MOD_NOREPEAT, vk)` 由系统在精确匹配组合键时投递 `WM_HOTKEY`；不读取、不记录任何其它按键，因此不是键盘记录器，也不引入 `WH_KEYBOARD_LL` 这类全局钩子及其安全/杀软误报风险。`MOD_NOREPEAT` 抑制长按连发。
4. **独立监听线程 + 线程消息队列。** `handrail/hotkey.py` 的 `EmergencyHotkey` 在名为 `handrail-hotkey` 的守护线程里创建消息队列（`PeekMessageW(..., PM_NOREMOVE)`）、注册热键、`GetMessageW` 循环；收到属于本线程的 `WM_HOTKEY` 后调用 `trigger()`：在内存里记录 `trigger_count` / `last_triggered_at` 并调用回调（`plane.emergency_stop`），回调异常只记日志并写入状态，不让监听线程退出。`stop()` 用 `PostThreadMessageW(thread_id, WM_QUIT)` 唤醒线程退出，线程在 `finally` 中 `UnregisterHotKey`。测试/未来替代后端可直接调用 `trigger()` 走同一条代码路径。
5. **触发语义：先置位，再落库，全部活跃任务一起停。** `ControlPlane.emergency_stop()` 在控制面锁内：先对每个非终态任务的会话调用 `session.stop()`（`stop_event.set()` + 清暂停），让正在执行的 `windows-input` 在下一个原子输入事件前看到停止（与单任务 Stop 相同的取消路径）；再把每个任务写为 `stopped`、`verification=unverified`、`pending_approval=null`、`result_summary="已触发紧急停止：所有活跃任务已立即停止，后续动作不会执行。"`，并写 `task.stopped` 事件（`payload.by = "emergency_hotkey"`）。它不接受 `expected_version`（不是 HTTP 入口），没有活跃任务时是安全的空操作，也不是闩锁：之后新发起的任务照常运行。已经在 `waiting_approval` 的审批在停止后失效（再提交返回 `NO_PENDING_APPROVAL`）。
6. **注册失败不致命、也不静默换键。** 组合键被其它程序占用（Win32 1409）或其它注册失败时：`status()["error_code"]` 为 `HOTKEY_ALREADY_REGISTERED` / `HOTKEY_REGISTRATION_FAILED`，`error_message` 说明原因；`handrail serve` 打印警告但继续提供服务（控制台 Stop 仍可用）。绝不自动改注册另一个组合键。
7. **如实上报。** `/api/v1/system.emergency_stop` 与 `ControlPlane.emergency_stop_info()` 输出：`supported`（平台是否有此能力）、`enabled`（当前是否注册生效）、`hotkey` / `hotkey_label`（已配置的组合键规格/显示名，未附加控制器时为 `null`）、`default_hotkey`、`trigger_count`、`last_triggered_at`、`last_emergency_stop_at`、`emergency_stop_count`、`error_code`、`error_message`。`handrail doctor` 的 `emergency_stop` 额外用 `probe_hotkey()`（注册后立即注销、不留下占用）报告默认组合键**当前是否可用**（被占用时给出 1409 原因）。控制台“边界与运行环境”页展示已启用/未启用/失败原因。
8. **平台范围。** 仅 Windows。非 Windows 上 `hotkey_supported()` 为 `False`，`EmergencyHotkey.start()` 返回 `False` 且 `error_code="UNSUPPORTED_PLATFORM"`，`probe_hotkey()` 同样报告不支持；`handrail serve` 打印“全局紧急停止热键当前仅 Windows 可用”后继续运行，不伪造能力。macOS / Linux 的全局热键需要各自设计评审，不在本 ADR 范围。

## 设计评审：威胁模型与边界

| 主题 | 结论 |
| --- | --- |
| 谁能触发 | 能向当前交互式桌面会话注入键盘输入的本地进程或用户。热键只触发“停止所有活跃任务”，最坏情况是拒绝服务（把任务停掉）——方向是 fail-safe；它不能启动、继续或批准任何动作。恶意软件若已能注入键盘输入，本来就能做更多事，热键不扩大攻击面。 |
| 是否监听按键 | 否。没有键盘钩子；系统只在完整组合键按下时投递 `WM_HOTKEY`，不投递其它按键事件，也不保存按键历史。 |
| 网络与本地 API | 热键触发路径完全在本进程内（监听线程 → `ControlPlane.emergency_stop`），不经过 HTTP/浏览器，不需要回环端口可用，也不新增任何网络入口。 |
| 权限 | 只需当前用户权限；`RegisterHotKey` 不需要管理员。UIPI 不阻止低完整性进程注册全局热键，但热键的能力只有停止。 |
| 组合键冲突 | `RegisterHotKey` 优先于普通按键路由，可能抢占其它程序想要的同组合键：因此默认选少用的三修饰键组合，可 `--stop-hotkey` 修改或 `off` 关闭；已被其它程序注册时如实失败并上报（1409），不静默换键。 |
| 误触 / 连发 | `MOD_NOREPEAT` 抑制自动重复；没有任何“继续”语义，误触最多把当前任务停掉，需要用户重新发起。 |
| 停止即时性 | 先 `stop_event.set()` 再落库；`windows-input` 在每个原子输入事件前检查取消事件（ADR 0008 实测单任务 Stop 延迟 2.0–3.9 ms）。热键路径额外只有监听线程唤醒与 `emergency_stop` 的分发开销。 |
| 审计 | `task.stopped` 事件带 `by: "emergency_hotkey"`；被停止任务的 `result_summary` 明确写“已触发紧急停止”；`trigger_count` 等计数只在内存中并随 `/system` 暴露，不写按键内容。 |
| 并发 | 与 `stop_task` 共用控制面锁和 `_stop_task_locked`；审批/控制请求要么先成功、随后被紧急停止停掉，要么先停止、再提交时得到 `NO_PENDING_APPROVAL`。 |
| 未覆盖 / 残余风险 | 锁屏、UAC 安全桌面或另一个登录会话中收不到热键（系统限制）；`handrail serve` 未运行时没有热键（此时也没有 Agent 在动）；热键无法区分用户本人与能注入键盘的同机进程（同上，只导致停止）；未在非 Windows 上实现验证。 |

## 接口与文件

| 文件 | 变更 |
| --- | --- |
| `src/handrail/hotkey.py` | 新增：`Hotkey`（`spec` / `display` / `win32_modifiers` / `win32_vk`）、`parse_hotkey`、`parse_hotkey_setting`（`off`/`none`/`disabled` → `None`）、`HotkeyError`、`hotkey_supported`、`EmergencyHotkey`（`start` / `stop` / `trigger` / `status`）、`probe_hotkey`。 |
| `src/handrail/runtime.py` | 新增 `emergency_stop()`、`attach_emergency_hotkey()`、`emergency_stop_info()`、`_stop_task_locked()`（`stop_task` 与 `emergency_stop` 共用）；`system_info()` 增加 `emergency_stop`；`shutdown()` 先停止热键监听再停止任务。 |
| `src/handrail/cli.py` | `serve --stop-hotkey`（默认 `ctrl+alt+shift+escape`；`off` 关闭；规格非法 → 退出码 2）；Windows 上创建/启动/挂载热键并打印生效或失败信息；`doctor` 的 `emergency_stop` 字段与人类可读输出。 |
| `apps/console/src` | `SystemInfo.emergency_stop` 类型与测试夹具；环境页“原生平台能力”卡片展示已启用/未启用/失败原因。 |
| `docs/adr/0008-windows-controlled-input-preview.md` | 追加“更新（v0.3.0-alpha.6）”指向本 ADR：ADR 0008 决策 4 中“没有全局热键”的限制由本 ADR 的紧急停止热键补上；`windows-input` 驱动本身不变。 |

## 测试（`tests/test_hotkey.py`，28 项）

- 解析（6 项）：默认组合键规范化；顺序/大小写/别名（`control`、`esc`）；`win32` 常量和键码映射（含 `MOD_NOREPEAT`）；15 个非法规格 subTest 全部 `INVALID_HOTKEY`；`off`/`none`/`disabled` 关闭；`hotkey_supported()` 与平台一致。
- 状态机（5 项，跨平台）：`trigger()` 记录并调用回调；回调异常不抛出、不泄露异常文本并写入 `error_message`；无回调与未启动 `stop()` 安全；构造时校验规格；接受已解析的 `Hotkey`。
- 非 Windows 降级（2 项，默认在 Windows 跳过）：`start()` 返回 `False` + `UNSUPPORTED_PLATFORM`；`probe_hotkey()` 同。
- `ControlPlane` 集成（8 项）：运行中任务被停（先取消后落库、驱动观察到取消、步骤 `failed/STOPPED`、下一步 `pending`、事件 `by=emergency_hotkey`、计数更新）；排队任务同停且零 `action.started`；`waiting_approval` 任务被停、审批失效且沙盒发件箱为空；`paused` 任务被停；无活跃任务为空操作且不是闩锁（之后新任务正常 `completed + verified`）；未挂载控制器时 `system_info` 默认字段；挂载假控制器时状态透传且 `shutdown()` 调用其 `stop()`；`EmergencyHotkey.trigger()` 走通 `emergency_stop`。
- CLI（3 项）：参数默认值/`off`/自定义；非法热键时 `main(["serve", "--stop-hotkey", "ctrl"])` 在启动前返回 2；`_doctor_payload` 的 `emergency_stop` 字段（平台支持、默认键与显示名、非 Windows 的 `UNSUPPORTED_PLATFORM`）。
- 真实 Windows（4 项，`OPENHANDRAIL_TEST_HOTKEY=1`；默认跳过）：同组合键第二次注册失败为 `HOTKEY_ALREADY_REGISTERED`（1409），首次 `stop()` 后可重新注册；`SendInput` 模拟 `Ctrl+Alt+Shift+F9` 触发回调一次并更新 `trigger_count`；`probe_hotkey` 在空闲时可用、被占用时报 1409、释放后恢复可用；真实热键停止阻塞任务（`stopped` + `by=emergency_hotkey` + 延迟预算 < 500 ms）。
- 控制台（`SettingsDialog.test.tsx` 20 → 21 项）：环境页在已启用、失败原因两种状态下渲染热键状态。

## 实测（2026-12-27，Windows 本机，Python 3.12.6）

- `OPENHANDRAIL_TEST_HOTKEY=1 python -m pytest -q tests/test_hotkey.py`：26 passed, 2 skipped（仅剩非 Windows 平台条件跳过）；默认（不设环境变量）22 passed, 6 skipped。
- 默认组合键 `Ctrl+Alt+Shift+Escape` 的 `probe_hotkey` 报 `available=true`。
- `handrail serve --stop-hotkey ctrl+alt+shift+f9` 启动输出“紧急停止热键：Ctrl+Alt+Shift+F9（全局生效；按下立即停止所有活跃任务，只停不启）”；`GET /api/v1/system.emergency_stop` 返回 `enabled=true, hotkey="ctrl+alt+shift+f9", trigger_count=0`。
- 端到端：控制台创建演示任务“给团队发送消息：热键测试后不要发送”并停在 `waiting_approval`，用 `SendInput` 注入 `Ctrl+Alt+Shift+F9` 后，`GET /api/v1/tasks/{id}` 立即为 `stopped`、`pending_approval=null`，`/system.emergency_stop` 的 `trigger_count` / `emergency_stop_count` 为 1，`last_triggered_at` 与 `last_emergency_stop_at` 已更新。
- 延迟：阻塞中的受控任务，从开始调用 `SendInput` 注入组合键到驱动观察到 `cancel_event` 为 **5.6–6.6 ms**（5 次采样），且取消发生在 `SendInput` 返回之前（大部分时间花在一次 `SendInput` 调用本身）。

## 后果

- 正面的：有了不依赖控制台在前台、不依赖网络的本地“立刻停手”方式；热键只停不启，注册失败如实降级，状态可在 `/system`、`doctor` 与控制台查看；同时停止排队、等待审批与暂停中的任务。
- 代价与限制：Windows 独占；默认注册一个全局组合键（`--stop-hotkey off` 可关）；锁屏/UAC 安全桌面/其它会话收不到；热键的“可信”前提是本机桌面会话可信（与回环 API 的单用户假设一致）。
- 后续：macOS / Linux 全局热键各自评审；把 `emergency_stop` 暴露为需要确认的显式 API/控制台“全部停止”按钮可另行评估（本版本未做，避免扩大 HTTP 写入面）。
