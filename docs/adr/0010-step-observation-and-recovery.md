# ADR 0010　步骤间观察、跨应用规划与显式恢复

- 状态　Accepted（工作区预览）
- 日期　2026-12-27
- 扩展 [ADR 0008](0008-windows-controlled-input-preview.md) 的动作与验证范围，沿用 [ADR 0009](0009-emergency-stop-hotkey.md) 的停止方向。

## 问题

UIA 的 `uia-1` 只在一帧内有意义。打开新应用以后，同一编号可能指向另一控件。动作送达后观察失败时，重复发送也可能产生两次副作用。

## 决策

1. 一个任务最多执行 8 步。`act` 模式在每次成功派发后调用 `observe_after`，包括最后一步。同一计划段内保留原绑定，复核前台 HWND、PID、最小化状态、有值的窗口根 RuntimeId 和动作指定的控件。双方均有 RuntimeId 时按它匹配，否则回退到角色、名称和 AutomationId。后续原计划中的控件仍按该段快照定位。只有接受新计划段时才采用新帧的编号。
2. 默认 `sandbox` 可在模拟应用之间切换。Windows 需显式选择 `windows-input`，每个可启动应用另用 `--allow-app notepad` 或 `--allow-app mspaint` 授权。只从 Windows 系统目录以固定文件名启动，不接受参数、路径、URL 或 Shell。要求存活的子进程、新前台 HWND、PID 和进程名匹配，并再次检查 UIA 帧。未授权返回 `UNSUPPORTED_ACTION` 或 `APP_NOT_ALLOWED`。启动失败返回 `APP_LAUNCH_FAILED`。未能在等待期确认窗口返回 `APP_WINDOW_TIMEOUT`，应用可能已打开，不关闭、不重试。进程转交、复用已有窗口均不接管。
3. `open_app` 后若有剩余动作，丢弃旧后缀。段尾显式 `replan=true` 也会请求后续计划。只对已全程验证的前缀继续规划。传递原目标、新帧和 `state.progress`，逐段重新校验策略及预算，保留已执行步骤和全局序号。拒绝空后缀、重复启动、同应用内明显重复的输入/点击/按键和同类已审批操作。此检查不识别任意语义等价操作。`dry_run` 与 `guide` 仅显示首次计划，不模拟未来窗口。
4. `execute` 保留 ActionResult 契约。动作后复核失败在审计中保留 `executed=true`，标记 `verified=false` 和错误码。步骤为 `done` 表示已派发，任务为 `failed + unverified`，不保存本步检查点。`OBSERVATION_TIMEOUT` 在驱动执行前与运行时执行后都可能出现，以派发记录区分。身份不符、禁用、离屏、密码或焦点异常不能以批准绕过。
5. 每次通过复核保存最新检查点及事件，包括下一步索引、时间、应用、前缀是否全部验证、观察与前缀摘要。摘要用于比较，不能防止有数据库写权限的攻击者篡改。检查点不存截图、原始 UIA 树或 ValuePattern 文本。任务和动作记录仍含用户目标与输入文本。选择外部模型时，后续规划请求会再次发送目标、新窗口观察和已执行动作，请评估敏感信息暴露。

## 状态转换

| 当前状态与条件 | 明确操作或事件 | 结果 |
| --- | --- | --- |
| `running` / `paused` | `pause` / `resume` | 在步骤边界暂停或继续同一执行线程，不触发恢复 |
| `waiting_approval` | 用户批准 | 复核有效期、动作哈希、策略及共享驱动归属，只消费一次。拒绝或过期不恢复 |
| 本地 `act`，已验证的非空前缀，未经过审批且尚有预算 | 后续规划遇到 `PROVIDER_TIMEOUT`、`PROVIDER_UNREACHABLE`、`PROVIDER_UNAVAILABLE`、`PROVIDER_RATE_LIMITED`，或点击/输入前 UIA 超时且尚未派发 | `failed`，仅符合条件的任务显示 `can_recover=true` |
| `failed` 且 `can_recover=true` | 本机向 `POST /api/v1/tasks/{id}/control` 提交 `{"command":"recover","expected_version":N}` | 原任务只可申请一次。校验版本、前缀、驱动归属与模型配置，转 `queued → planning`，重新观察。帧摘要一致才重新规划剩余步骤，仍需逐次审批。变化时拒绝继续 |
| 活跃任务 / 可恢复失败 | 停止或紧急停止 | 活跃任务转 `stopped`，清待审批。失败任务保留失败记录，撤销恢复资格。热键只停不启 |
| 其他任务使用共享驱动、服务重启 | 上下文失效 | 旧恢复资格失效。重启时非终态标为 `INTERRUPTED_BY_RESTART` |
| 部分送达、动作后观察失败、审批过的任务失败、二次失败、`completed`、`stopped`、独立手机沙盒 | 请求恢复 | 拒绝。没有后台重试、自动回滚或跨重启续跑 |

## 证据与限制

`tests/test_replanning.py` 使用确定性沙盒与替身窗口，覆盖跨应用、重编号、身份变化、焦点变化、超时、预算、恢复和竞态。`tests/test_windows_input.py` 的真实自建窗口仅在 Windows 且 `OPENHANDRAIL_TEST_INPUT=1` 时运行。尚无真实应用跨进程验收结论。

点击、按键、滚动即使系统接收事件且 UIA 树仍有效，也不能由此推出按钮生效、快捷键成功或页面滚动。现有动作没有预期业务状态，观察也没有滚动位置。三者保持 `unverified`。正时长等待只用单调时钟验证持续时间，零时长不验证。文本只验证 ValuePattern 追加一致，启动只验证新窗口归属。UIA 的 3 秒限制按单次读取计算，整步可能多次读取。焦点检查和系统输入之间仍有竞态。
