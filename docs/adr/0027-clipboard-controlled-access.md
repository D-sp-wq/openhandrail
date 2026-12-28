# ADR 0027：剪贴板受控读写——以白名单动作替代外部脚本，写入逐次审批

- 状态：Accepted
- 日期：2026-12-28
- 关联：spec 5.2（跨平台受控输入 + 剪贴板 + 热键），ADR 0026（跨平台驱动抽象）、ADR 0008（Windows 受控输入预览）、ADR 0018（坐标点击与审批绑定）

## 背景

桌面智能体在真实工作流中经常需要读取或写入系统剪贴板（例如"把这段文字复制到输入框""读取我刚复制的地址"）。若以外部脚本、Shell 或任意进程调用来实现剪贴板访问，会破坏 OpenHandrail 的核心安全模型——**动作必须是白名单、可审批、可审计的受控操作**，绝不能退化为可执行任意代码的脚本通道。

同时，向系统剪贴板写入属于**外部副作用**（内容可能被其他应用读取、粘贴到任意位置），与"发送/提交/上传"同级，必须由用户逐次审批。

## 决策

1. **以领域动作建模剪贴板能力，而非外部脚本。** 在 `ActionType` 中新增两个白名单动作：
   - `clipboard_read = "clipboard_read"`：读取剪贴板（只读、无额外字段）。
   - `clipboard_write = "clipboard_write"`：写入剪贴板（携带 `content`）。
   二者与既有动作一样经 `ACTION_FIELDS` / `Action.validate()` 校验，未知字段一律拒绝。**不为剪贴板新增任何 shell/脚本/任意命令通道。**

2. **写入按外部副作用逐次审批。** `SafetyPolicy` 对 `clipboard_write` 恒返回 `REQUIRE_APPROVAL`（rule `approval.clipboard_write`，风险 `external_side_effect`），不存在降级为 `allow` 的路径；`clipboard_read` 为只读动作。

3. **内容仅在内存流转，原文不落盘、不进日志。** `content` 只存在于内存中的 `Action`，**不进入 `to_dict()`**，因此不参与 `action_hash`、不写任务 JSON、不进 SQLite/导出/日志。审计只记录长度与类别（`text`/`url`/`multiline`/`empty`）。旧动作的 `to_dict()` 与 `action_hash` 完全不变。

4. **`ClipboardService` 默认关闭、显式启用。** 通过 `--enable-clipboard` 显式启用；未启用时读/写均返回 `CLIPBOARD_DISABLED`。写入还须：
   - 无逐次审批 → `APPROVAL_REQUIRED`；
   - 命中敏感检测（密码/口令/密钥/api_key/token/secret/凭据等） → `CLIPBOARD_SENSITIVE_BLOCKED`；
   - 超过长度上限（`MAX_CLIPBOARD_LENGTH = 100000`） → `CLIPBOARD_TOO_LONG`。
   后端（进程内内存剪贴板或未来真实平台剪贴板）可注入，便于测试。

5. **控制面接入。** `ControlPlane` 持有默认关闭的 `ClipboardService`；`/api/v1/system` 追加 `clipboard` 状态字段（只增不改）；`/api/v1/clipboard/read|write` 暴露受控读写，错误码经既有 `AppError` 管线映射为 HTTP。

## 后果

- 正面：剪贴板能力纳入既有"白名单动作 + 服务端策略 + 逐次审批 + 审计"闭环；不引入脚本/命令执行面；原文零持久化，符合"隐私内容不落盘"承诺。
- 约束：`clipboard_write` 的 `content` 不参与审批哈希与持久化，故审批绑定的是"写入这个动作"而非具体明文；这是刻意取舍——以"原文不落盘"优先，写入内容在内存中一次性流转。
- 兼容：新增动作与字段对旧任务/旧审批透明；旧动作序列化与 `action_hash` 不变；未启用时拒绝一切真实读写。

## 替代方案

- *外部脚本/子进程操作剪贴板*：破坏白名单与"无脚本"安全模型，拒绝。
- *让读取也强制逐次审批*：读取为只读、风险低，默认放行但仅在服务启用下可用；写入才是外部副作用，逐次审批。
- *持久化 clipboard_write 明文以便恢复*：违反隐私承诺，拒绝；剪贴板写入不跨重启恢复。