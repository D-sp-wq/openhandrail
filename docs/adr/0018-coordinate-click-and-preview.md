# ADR 0018：坐标动作 click_at 与点击前预览

状态：Accepted（Preview）

## 背景

M1（[ADR 0017](0017-vision-observation-input.md)）让模型能看到授权窗口的内存截图，但动作白名单仍只有 6 类元素级动作（`click_element` 依赖 UIA `element_id`）。自绘界面、网页画布、图标与无可用 Accessibility 元素的控件仍然“看得见点不到”。对标路线 [skydive-parity-roadmap.md](../skydive-parity-roadmap.md) 的 P0-2「手」与立项书的“安全执行内核：动作预览、危险操作二次确认、视觉点击兜底”都指向同一缺口。

借鉴 Valen-Team/open-skydive（Apache-2.0）「点击前指针预览 + 审批」的产品形态，**自行实现，未复制竞品代码**。

## 决策

### 1. 新动作 `click_at`（坐标点击）

- 字段仅 `x`、`y`（相对当前授权窗口**客户区截图**的归一化坐标 0–1，数字且有限）与必填 `label`（模型自述点击目标，≤120 字符）；**拒绝屏幕绝对像素**、`element_id`、`app` 等其它字段，未知字段一律拒绝。
- 归一化坐标在 `Action.normalized()` 四舍五入到 5 位小数后参与一次性审批哈希，避免浮点尾差造成哈希漂移。
- **只在随本次规划附带授权窗口内存截图帧时可用**（`--vision` + `--capture-app` + 支持图像输入的 Provider + 遮罩 allow）；没有帧时策略直接硬性拒绝（`rule_id=policy.coordinate_requires_frame`，`POLICY_PROHIBITED`），`act`/`dry_run`/`guide` 一致。
- 优先级：目标有可用 UIA 元素时规划提示要求优先 `click_element`，`click_at` 只作视觉兜底。

### 2. 策略：始终逐次审批，硬拦截照常

- `click_at` 的基础风险为 `reversible_write`，但**始终 `require_approval`**（规则 `approval.coordinate_click`），不存在任何降级为 `allow` 的路径。
- 目标上下文（`label` + 前台进程）命中硬性禁止规则（支付/转账、删除/格式化、凭据/密码/2FA）时照常 `prohibit`（`hard_block.*`），审批也无法绕过。
- 手机真实桌面任务（`remote_desktop`）不支持 `click_at`（`CAPABILITY_NOT_GRANTED`）。

### 3. 帧指纹绑定与执行前复核

- 步骤额外记录 `target_frame = {sha256, window: {hwnd, pid, process, title, runtime_id?}}`——**只有哈希与窗口身份元数据，不含像素**。
- 批准只绑定 `task_id + step_seq + 规范化动作`（含 `x`/`y`）；执行前运行时再调用 `WindowVision.capture(preview=True, ocr=False, expected=window)` 重新抓取**内存**帧并比对 `sha256`：
  - 不一致 → `FRAME_CHANGED`（审批失效、零输入失败）；
  - 无法采集（窗口切换/隐私拒绝/超时等）→ 对应 `CAPTURE_*`/`TARGET_WINDOW_CHANGED` 错误码（零输入）；
  - 帧不可用或未启用视觉 → `VISION_FRAME_UNAVAILABLE` / `VISION_REQUIRED`（零输入）。
- 审批过期、拒绝、Stop、任务失败/完成即清除内存帧并释放审批（沿用既有语义）。

### 4. 点击前预览（蓝点 + 截图）

- 新增 `GET /api/v1/tasks/{id}/approval-preview`（仅回环控制台）：只在该任务 `waiting_approval`、待审批动作为 `click_at`、且 `_approval_frames` 中的内存帧哈希与步骤 `target_frame.sha256` 一致时返回 `{task_id, step_seq, action_hash, x, y, label, mime, width, height, jpeg, frames_persisted:false, note}`；响应头 `Cache-Control: no-store`。
- 帧只存在于 `ControlPlane._approval_frames`（按 `task_id`）；不写入任务 JSON、SQLite、事件、导出或日志。审批解决/停止/失败/完成/新规划覆盖时清除；其他任务或普通 `click_element` 审批返回 `409 APPROVAL_PREVIEW_UNAVAILABLE`。
- 控制台 `ApprovalCard` 对 `click_at` 拉取预览，显示截图 + 蓝色目标点（按 `x/y` 百分比定位）+ 归一化坐标 + “执行前重新抓帧比对、画面变化即取消、点击后不验证业务效果”的说明；预览不可用时提示拒绝并重新发起。手机伴侣不提供该预览，也不能批准 `click_at`。
- **诚实边界**：`label` 是模型自述，硬拦截依赖它可能被伪造；因此坐标点击强制人工审批 + 点击前预览，由用户核对蓝点位置后才执行，不允许无人批准运行。

### 5. 坐标映射与执行（Windows `windows-input`）

- 纯函数 `coordinate_point(x, y, client, screen_width, screen_height)`：`px = left + clamp(round(x * (width-1)), 0, width-1)`（`y` 同理）；`client` 来自 `GetClientRect` + `ClientToScreen`，进程已设置 `PER_MONITOR_AWARE_V2`，与 UIA 边界/`SetCursorPos` 同为物理像素。
- 拒绝：坐标非法（`INVALID_COORDINATE`）、客户区不可用/为空（`CLIENT_AREA_UNAVAILABLE`）、屏幕尺寸未知（`SCREEN_UNKNOWN`）、目标点不在主屏（`COORDINATE_OFFSCREEN`，多屏/负坐标暂不支持，沿用既有主屏限制）。
- 执行顺序：复核前台窗口身份 → 读取客户区 → 换算像素 → 策略 prohibits 复检（`POLICY_PROHIBITED`）→ 移动指针并回读坐标（偏差 >1px 放弃 `CURSOR_TARGET_MISMATCH`，不点击）→ 再次复核前台窗口 → `SendInput` 左键。
- `ActionResult`：坐标点击成功 `executed=True, verified=False`（不验证业务效果，任务保持 `unverified`）；`ACTION_RESULT_CONTRACT["click_at"]` 声明 `_PRE_INPUT_CODES + {POLICY_PROHIBITED, INVALID_COORDINATE, CLIENT_AREA_UNAVAILABLE, SCREEN_UNKNOWN, COORDINATE_OFFSCREEN, CURSOR_TARGET_MISMATCH}`，不含 `OBSERVATION_TIMEOUT`（不重新观察）。
- 规划提示词新增 `click_at` 字段说明与“仅在有截图附加时使用、优先元素点击、归一化 0–1、始终审批”的硬规则。

### 6. 重规划与检查点

- 自动重规划防重放：同一应用、同一归一化坐标的 `click_at` 视为重复已执行动作（`REPLAN_REPLAY`）；不同坐标/不同应用允许作为新步骤（仍需新鲜审批）。
- `Observation`/检查点不变：坐标点击步骤仍按 `frame_digest` 检查点规则流转；任务因点击无法业务验证保持 `unverified`。

## 后果与未覆盖

- **真机已实测**：Windows opt-in live 测试 `test_click_at_reaches_the_real_window_at_normalized_client_coordinate` 用自建原生窗口验证：由目标按钮客户区坐标反算归一化坐标 → `click_at` 真实点击命中并计数 +1（`OPENHANDRAIL_TEST_INPUT=1`，93 passed）；单元/集成测试覆盖映射、拒绝、审批、预览、帧变化取消与零输入断言。
- **多屏 / 混合 DPI / 负坐标**：尚未实测；当前只接受主屏范围内的物理像素点，其余 fail-closed。混合 DPI 下 `GetClientRect`/`ClientToScreen` 与截图像素的换算需真机复核。
- **真实视觉模型端到端未实测**：模型根据截图输出 `click_at` → 预览 → 批准 → 点击的全链路需自备 Key 验证（Issue #8 口径）；视觉定位准确率未测。
- **点击仍不验证业务效果**：坐标点击固定 `unverified`；任务不会因此被标为 verified。
- **截图帧仅内存**：审批预览不落盘、不可回放；这是有意的隐私边界。手机端无预览、不能批准坐标点击。
