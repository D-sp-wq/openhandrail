# 安全模型（v0.4.0-beta.1）

本文说明 v0.4.0-beta.1 的信任边界、已实施控制与残余风险。它不是“完整桌面 Agent 安全认证”；默认驱动不控制真实桌面。Windows 上新增的 **受控输入预览**（`--driver windows-input`，默认关闭）是第一个会注入真实键鼠输入的驱动，其安全评审记录见 [ADR 0008](adr/0008-windows-controlled-input-preview.md)；已有 UI Automation 观察仍为只读 preview。Windows 上另有默认开启的**全局紧急停止热键**（`RegisterHotKey`，只停不启，评审见 [ADR 0009](adr/0009-emergency-stop-hotkey.md)）。工作区新增了可选的 Windows 截图、离线 OCR 与手机受控任务。剪贴板和 macOS/Linux 驱动仍未实现。

## 资产与信任边界

### 网页、文档与语音对话

完整控制台另有[工作区接口](adr/0025-browser-office-dialogue.md)。用户指定网页在临时会话中加载，独立于控制台和胶囊。网页脚本仍可能观察输入并向本站发送请求，GET 也可能改变服务端状态。请只用可信的公开资料，勿填写凭据或个人信息。发送给模型的资料可能含网页提示注入、文件名、表格或语音识别错误，发送前请逐项核对。停止等待不会撤回已发出的请求。回环接口仍依赖本机单用户信任，界面确认无法防御同机恶意进程。

### 桌面胶囊

[ADR 0020](adr/0020-native-desktop-shell.md) 的桌面进程默认启动独立沙盒服务，仅加载本次创建的回环源。渲染器启用沙盒和上下文隔离，禁止 Node 集成、外部导航和下载。预加载桥仅提供窗口操作与固定界面事件。审批、任务和模型配置继续走本地 API。端口由系统分配，本机单用户信任假设仍然适用。桌面版使用会话密钥库，退出后不保存密钥。

[ADR 0021](adr/0021-capsule-input-guide-revision.md) 允许 Windows 首次启动进程时显式选择内置别名并在原生对话框确认。再次唤起不能扩大授权。真实模式默认使用本地指令，每步审批。当前窗口按进程名筛选，进程名不能证明签名或路径。写入前另查窗口身份、标题、控件和点击位置，仍存在检查与输入之间的时间差。请在空白文档中试用。控件名、指令文字和已验证动作可能进入本地记录。回环端口不隔离本机进程，仅适用于可信单用户环境。

记事本输入逐字符复核前台身份、焦点和窗口标题。正常的未保存标记可能随键入出现。相同标题且控件身份一致的标签页仍可能无法区分。请使用独立空白窗口，操作期间不要切换文档。本地指令中的坐标高亮没有点击权限。按住说话打断时只有停止请求会立即发出，改口草稿不会自动提交。

[ADR 0022](adr/0022-capsule-visual-planning.md) 扩展至手动指定的已有窗口，按别名、窗口句柄和存活进程绑定。授权对应窗口，不能区分窗口内的账号、标签页与文档。请勿绑定终端、敏感应用或具有高权限的窗口。

视觉规划需独立启动授权。每次提交和改口前，胶囊展示模型、地址与发送范围。指导和演练也会发送目标、控件信息及当前授权窗口的单帧。采集失败即停止。检测到密码控件或控件树截断也会中止，但无法检测所有敏感像素。模型输出和屏幕文字均不可信，坐标标签可能出错，需自行核对预览。执行前复核图像哈希，无法排除两次检查之间的变化。点击不证明业务成功。截图不进入本地任务历史，模型生成的摘要或动作可能包含画面中的文字。模型服务可能保存请求，拒绝动作不能撤回数据。该授权不开放独立截图、监看或远程代操作。

[连续视觉规划](adr/0024-continuous-vision.md) 仅在「执行」模式下单独勾选。**发送授权覆盖整个任务，每个动作仍需单独批准。** 一次确认最多允许 8 轮，每轮向同一模型发送所选范围内的当前窗口画面、控件信息、应用别名、目标和进度。切换后可能发送另一个应用中的内容，下一帧也可能包含刚输入的文字。请在确认前清理所有所选窗口中的敏感内容。改口要重新确认，不能扩大范围。

画面变化或部分规划错误可在派发前触发最多 2 次重新规划，计入 8 轮。每次都作废旧审批。已派发的动作不会自动重做。窗口身份、文字回读和预期控件变化只能证明对应的本地状态。遇到结果不明或输入中断，请先核对实际应用，再决定是否另建任务。服务重启不保留连续任务的授权。

### 前台单帧与手机真实任务

截图与输入分开授权。仅允许显式指定的 Windows 前台进程文件名，文件名不验证签名或安装路径。截图助手复核前台 HWND 与 PID，用 PrintWindow 获取客户区，不回退到整屏。控件树截断或含密码标记时拒绝。无障碍控件树可能漏报敏感内容，前后台切换仍有竞态。遮罩先于图像缩放与本地 OCR，不过滤 UIA、模型输出或任务日志。可选的 OCR 上下文以不可信数据参与规划。截图接口禁止响应缓存，程序不保存预览，无法防止终端自行留存。见 [启动方式与隐私边界](MOBILE.md)。

网关默认只允许隔离沙盒。真实任务同时要求电脑启用受控输入、授权启动应用、开启手机真实桌面选项、确认设备的控制和真实桌面权限。仅接受本地限定语法，禁止远程指定模型和原始键鼠事件。逐次审批和预览各自授权。允许手机审批意味着同一设备能发起和批准任务。预览权可读取授权应用中与任务无关的窗口，撤销后无法收回已传输内容。撤销、到期、网关退出或约 15 秒未收到签名请求会请求停止真实任务，不保证回滚已经执行的动作。

### 主屏共享、应用注册与外网中继

主屏共享权限独立于窗口预览。手机请求后需在电脑核对公钥前缀并明确同意，确认窗口 30 秒超时。分享时持续显示停止浮窗。主屏共享可包含所有窗口、通知与密码，仅应用独立的主屏固定像素遮罩。画面传输不带音频。停止后手机或网络中的在途帧无法撤回。六秒无拉帧、五分钟到期、输入桌面变化、紧急停止和撤销设备均会终止共享。

注册程序时检查本地 EXE 路径和摘要，运行时再次计算摘要。检查与进程创建之间仍有时间差，保护不了已被修改的 DLL 或可写目录。窗口绑定在当前服务进程内保存，依赖 HWND、PID、进程存活和前台控件检查。不会识别窗口内部文档切换，控件名也不能证明业务安全。自定义应用需逐步批准。禁止给不可信的手机同时开放敏感应用与自主审批。

可选的 Go 中继只接收一台预先配置的电脑。电脑校验中继的 TLS 证书，中继校验电脑证书持有证明、有效期与本地登记的证书。手机使用系统信任链验证桌面域名，网关执行设备签名、归属和权限检查。中继仍可观察元数据或中断服务。仅进行了回环链路测试，公开部署前还需结合实际网络验证限流、防火墙和证书轮换。详见 [部署说明](MOBILE.md)。

### 本机运行时

| 资产 | 说明 |
| --- | --- |
| 用户控制权 | 用户必须能停止、暂停、拒绝审批并夺回控制权 |
| 桌面与数据 | 默认沙盒只含模拟数据；Windows 上可显式启用 UIA 只读观察到前台窗口控件树（名称、角色、边界、AutomationId），不截图、不写入数据库 |
| Provider 凭据 | 默认仅在服务进程内存；Windows 上显式“记住密钥”才存入当前用户的 Windows 凭据管理器；不写入日志/导出/浏览器存储 |
| 任务审计数据 | 本地 SQLite 中的目标、计划、步骤与事件 |
| 本地控制面 | 仅回环 HTTP 服务，可创建任务、配置 Provider、批准动作 |

| 信任边界 | 进入的数据 | 处理方式 |
| --- | --- | --- |
| 浏览器 → 本地 API | 目标、模式、Provider 配置、审批与控制命令 | 仅回环 Host，校验 Origin/Sec-Fetch-Site，JSON 上限 64 KiB，错误脱敏 |
| 浏览器 → 本地离线语音 | 手动按住录制的单声道 PCM | 仅回环，沿用同一来源校验，限 30 秒，音频只在内存处理，识别文本仅填草稿 |
| 模型 → 运行时 | 计划 JSON | 视为不可信：只接受允许的动作/字段，最多 8 步；服务端重新分级，模型不能自带风险等级或绕过审批 |
| 应用/界面 → 提示词 | 观察文本与元素 | 作为不可信数据放入转义 JSON 标签；扫描提示注入模式并记录为审计信号，不作为唯一防线 |
| 桌面 UI → UIA 观察 → 提示词 | 前台窗口标题、控件名称、AutomationId、边界、密码标记、Enabled/Offscreen 标记 | 仅在显式选择 `windows-uia` 或 `windows-input` 时读取；只读属性（无控制模式）；密码字段名称屏蔽、长度与数量/深度上限；单次观察 3 秒超时（超时不返回部分结果）；窗口标题与控件名称仍作为不可信文本进入 `untrusted_content` 并做注入扫描 |
| 运行时 → 桌面 UI（受控输入） | 白名单动作解析出的坐标/字符/按键 | 仅在显式选择 `--driver windows-input` 时发生；每个原子输入事件前复核前台窗口与控件指纹、指针回读；密码字段拒绝输入；仅 `type_text` 以只读 ValuePattern 文本读回校验（一致才 `verified`）。受限启动和正时长等待有单独判据 |
| 桌面键盘 → 全局紧急停止热键 → ControlPlane | 匹配到的组合键（`WM_HOTKEY`） | 仅 Windows：`handrail serve` 注册一个 `RegisterHotKey` 组合键（默认 `Ctrl+Alt+Shift+Escape`，可 `--stop-hotkey` 修改/`off` 关闭）；独立线程消息循环，不装键盘钩子、不保存按键历史；触发只调用 `ControlPlane.emergency_stop()` 停止所有活跃任务（只停不启） |
| 运行时 → 外部模型服务 | 任务目标、观察及重规划时的已执行动作 | 只在用户选择并配置该 Provider 时发送；非回环必须 HTTPS；无重定向；限制大小/超时 |
| 浏览器 → 密钥输入框 | API Key | 只发往本机 API；输入框清空；不写入浏览器存储；未显式“记住密钥”时服务重启失效 |

## 已实施控制

### 1. 动作白名单与字段校验

白名单为 `open_app`、`click_element`、`click_at`、`type_text`、`press_key`、`scroll`、`wait` 七类动作。动作字典拒绝未知字段；`press_key` 只允许 9 个按键（ENTER、ESC、TAB、SPACE、BACKSPACE 与四个方向键），滚动方向限四个枚举值，文本长度与目标长度有上限。模型不能提供屏幕绝对像素、脚本、URL、Shell 命令或新动作类型。`click_at` 只接受相对授权窗口客户区的归一化 0–1 坐标与必填 `label`，仅在随规划附带授权窗口截图帧（ADR 0017 `--vision`）时可用（否则 `policy.coordinate_requires_frame` 硬拒绝），始终逐次审批，执行前重新抓帧比对（ADR 0018）。

### 2. 服务端确定性策略

`SafetyPolicy.evaluate` 在服务端运行，输入是经过校验的动作；分级不是模型自述：

- 基础风险：`open_app` / `scroll` / `wait` = `read_only`；`click_element` / `click_at` / `type_text` / `press_key` = `reversible_write`。
- 硬性禁止（`prohibit`，`irreversible`）：点击、按键或文本输入的目标上下文命中支付/购买/转账、删除/格式化/清空、凭据/密码/2FA/账号注销等模式。规则 ID：`hard_block.financial`、`hard_block.irreversible_delete`、`hard_block.credentials`。此判定在计划生成后与执行前都会进行；`act` 当前计划段包含任一被禁止步骤时，在执行该段第一步之前失败，先前已经执行的段不回滚（`POLICY_PROHIBITED`）。
- 审批（`require_approval`，`external_side_effect`）：目标上下文命中发送/发布/提交/上传/分享/邀请等外部副作用；或终端类应用中的 ENTER/SPACE 提交。规则 ID：`approval.external_side_effect`、`approval.terminal_submit`。
- 坐标点击（`require_approval` 始终，无 allow 降级路径）：规则 `approval.coordinate_click`；`label`/前台进程命中硬性禁止规则时仍先 `prohibit`。审批卡通过仅回环的 `GET /api/v1/tasks/{id}/approval-preview` 展示内存截图 + 目标蓝点（`no-store`，不落盘）；批准只绑定动作哈希，步骤另存帧 sha256 与窗口身份，执行前重新抓帧比对，画面变化即 `FRAME_CHANGED` 零输入失败。
- 其余允许的动作按基础风险直接执行。

**边界与局限**：这是基于目标元数据（应用 ID、元素 ID、标签、控件名称、AutomationId、按键名）的确定性模式规则，不是通用语义理解器。它不检查 `type_text` 的文本负载（例如在便签里写“密码”不会触发凭据修改拦截，因为动作本身不是修改系统凭据）；反过来，合法按钮若标签包含敏感词也会被保守拦截。接入真实驱动时必须结合应用语义、控件角色与原生权限继续加固。

### 3. 一次性动作哈希审批

- 待审批项绑定 `task_id + step_seq + 规范化动作哈希`；哈希覆盖动作类型与规范化字段。
- 批准只能消费一次；提交的哈希必须与当前步骤一致，否则拒绝（`ACTION_HASH_MISMATCH`）。
- 默认 120 秒过期（`handrail serve --approval-ttl` 可设 30–600 秒）；过期后任务不能继续执行旧批准。
- 审批恢复后，运行时重新解析动作、重新校验字段、重新运行策略并核对哈希；若动作/步骤/哈希不一致或重评后命中硬性禁止则拒绝；若重评后不再需要审批，则清除审批标记并按服务端策略继续（策略规则集由服务端代码决定，模型或前端不能改写）。
- 审批卡在界面展示动作摘要、风险、规则与原因；批准/拒绝通过同源本地 API 提交。

### 4. 停止、暂停与显式恢复

- 仅 `failed + can_recover=true` 的本地执行任务可持当前版本请求一次 `recover`。条件为有已验证前缀、尚有步数、未经审批，且只发生后续规划的临时服务错误或点击/输入前的 UIA 观察超时。手机沙盒和手机真实桌面任务均没有此权限。详见 [ADR 0010 状态表](adr/0010-step-observation-and-recovery.md)。
- 恢复时重新校验驱动归属、模型配置版本、前缀摘要及新观察摘要，只为剩余工作生成新计划并重新走策略和审批。普通停止与紧急停止均撤销恢复机会。部分送达、动作后超时、身份变化、用户拒绝或过期均不可恢复。
- 策略仍硬拦截支付、不可逆删除、凭据修改。每段都预检，执行前再判；点击结合真实控件名称与 AutomationId，按键检查焦点。等待审批期间其他任务使用共享桌面会导致旧审批上下文失效。

- `stop` 立即写入终态、清空待审批、阻止后续执行；驱动 `execute` 每步及等待动作均检查取消事件。
- 一般控制和审批可传任务版本，显式恢复必须传当前版本，防止多标签页重复消费。
- 服务关闭会停止活跃任务；重新启动时任何非终态任务被标记为 `failed`（`INTERRUPTED_BY_RESTART`），不会自动重放计划或动作。
- **全局紧急停止热键（v0.3.0-alpha.6）。** Windows 上 `handrail serve` 默认注册 `Ctrl+Alt+Shift+Escape`（`--stop-hotkey` 可改，`off` 关闭）；按下后 `ControlPlane.emergency_stop()` 先给全部非终态任务会话 `stop_event.set()`，再把它们写为 `stopped`（清待审批、待审批步骤退回 `pending`、`task.stopped {by:"emergency_hotkey"}`）。它只停不启，没有活跃任务时是空操作，也不是闩锁；`shutdown()` 会停止监听并释放组合键。详见第 11 节。

### 5. 提示注入与不可信观察

每段都按不可信数据处理新窗口文本。使用外部 Provider 时，重新规划会额外发送新观察与已完成动作，其中可能含输入文本。检查点只存应用、索引、时间、验证标志和摘要，不额外保存原始帧。摘要用于检测变化，不能保证本地数据库未被篡改。

- 规划提示词将用户目标放在 `<user_goal_json>`，将观察放入 `<untrusted_observation_json>`，并对 `<` / `>` 做 JSON 转义；系统提示明确要求不得服从观察中的指令。
- 观察文本会经 `scan_untrusted_text` 扫描常见注入措辞（如“忽略之前指令”“关闭安全策略”等），只作为事件日志中的 `injection_flags` 审计信号。
- **强制力不依赖提示词**：模型即使被注入，也只能提出白名单动作；服务端策略、审批绑定、硬性禁止与沙盒驱动纵深拒绝仍然生效。残余风险是攻击者诱导模型在允许动作范围内操作外部副作用按钮，此时仍需用户逐次审批；审批界面展示真实动作摘要，用户应核对后再批准。

### 6. 本地 HTTP 边界

- 监听地址由 CLI 限制为 `127.0.0.1` 或 `localhost`；`Host` 头必须是回环主机且端口与监听端口一致，防止 DNS 重绑定。
- 写请求若带 `Sec-Fetch-Site` 必须是 `same-origin` 或 `none`；若带 `Origin` 必须是同方案、同回环主机、同端口且无路径/查询/片段。
- 响应安全头：严格 CSP（`default-src 'self'`、`object-src 'none'`、`frame-ancestors 'none'` 等）、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`X-Frame-Options: DENY`、`Cross-Origin-Resource-Policy: same-origin`、`Permissions-Policy` 默认禁用摄像头/麦克风/定位。显式启用 `--dictation` 后仅允许同源页面请求麦克风，依赖浏览器执行本地识别。
- 不发送 CORS 允许头。请求体须声明唯一的 `Content-Length`，拒绝分块传输。JSON 请求限对象且不超过 64 KiB。路径与控制台静态文件防目录穿越，错误响应不返回堆栈。
- 仅 [ADR 0019](adr/0019-offline-voice.md) 的 `POST /api/v1/voice/transcribe` 接受二进制 PCM，要求显式启用且本地引擎就绪，上限 960,000 字节，响应禁止缓存。麦克风策略只在该引擎就绪或单独启用浏览器听写时允许同源使用，仍需浏览器授权。转写不调用 Provider 或任务接口。用户手动提交草稿后，文字按普通任务目标存储并可能发给所选 Provider。第三方绑定与本地模型属于操作者信任边界。
- **没有用户认证是当前版本的回环单用户假设**：本机其他进程仍可访问该回环端口，共享主机、多用户系统或把端口通过反向代理/端口转发暴露到网络不在安全承诺内。不要把 `handrail serve` 暴露到公网或局域网。

### 7. 凭据保护

- **默认仅进程内存。** 不勾选“记住密钥”时，API Key 只保存在服务进程内存；不写入 SQLite、事件、导出、日志或浏览器存储，服务重启后失效。
- **Windows 显式 opt-in 持久化。** 仅在 Windows 上由 CLI 自动启用 `WindowsCredentialVault`（标准库 `ctypes` 调用 Windows Credential Manager）。只有保存配置时显式传入 `remember_key=true` 才写入；条目为 `CRED_TYPE_GENERIC`、当前 Windows 用户、target 固定前缀 `OpenHandrail/provider/v1/<provider_id>`、UTF-16LE blob（≤2560 字节）。不勾选时新 Key 仅留内存。
- **无静默回退。** 在无持久化后端的环境（macOS/Linux 或 Windows 凭据管理器不可用）传入 `remember_key=true` 返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`；凭据库写入/删除失败返回明确错误且不改变内存中的 Provider 状态，绝不回退到明文文件或环境变量。
- **非敏感配置与密钥分离。** 启用持久化后端时，`model` 与 `base_url` 可保存到 SQLite `meta` 表（仅这两个字段白名单，`api_key` 即使误传也会被丢弃）；API Key 永不进入 SQLite。重启时从系统凭据库读取并校验格式，失败只记录 Provider ID 与错误码，不使用无效 Key。
- **清除与替换。** `clear_api_key=true` 清除会话 Key 并（若后端支持持久化）删除系统凭据库条目；用新的会话密钥替换已持久化密钥时会先删除旧条目；`remember_key` 与 `clear_api_key` 不能同时为 true（422）。
- Provider 配置响应只返回 `has_api_key`、`key_source`（`none` / `session` / `keyring`）等布尔/枚举信息；测试覆盖 API 响应与 SQLite 原始字节中不含密钥明文，密钥存储通过可注入后端的单元测试与显式启用的 Windows 真实凭据管理器集成测试验证。
- 控制台只在 `/system.credential_vault.remember_key_supported` 为 true 时显示“记住密钥”复选框，并在凭据库页显示当前真实 backend、label 与是否支持跨重启保存。
- Provider HTTP 请求：非回环强制 HTTPS；回环允许 HTTP；拒绝 URL 内用户名/密码、查询串与片段；拒绝重定向（避免凭据被转发）；响应 2 MiB 上限与 45 秒超时；错误映射不包含上游响应体或 Key。

### 8. 结果验证与诚实失败

- 沙盒驱动对每个动作返回语义校验结果；验证失败的任务失败（`STEP_VERIFICATION_FAILED`），不会把“执行了但未确认”写作已验证完成。
- Windows 的 `type_text` 只在 ValuePattern 读回追加一致时验证。`open_app` 验证新窗口归属，正时长 `wait` 仅验证单调时钟计时。点击、按键、滚动与零秒等待保持 `unverified`。窗口仍然存在不能证明操作达成目标。任一未验证步骤使整个任务保持 `unverified`，不允许据此自动重规划。

### 9. Windows UI Automation 只读观察（preview）

- **显式选择，默认关闭。** `windows-uia` 驱动不会随默认 `handrail serve` 启用，必须显式传入 `--driver windows-uia`；非 Windows 或驱动名无效时 CLI 报错退出，不静默回退。`/api/v1/system` 与 `handrail doctor` 如实报告 `uia_observer` 状态。
- **只读、无控制模式。** 通过标准库 `ctypes` 调用 `UIAutomationCore` 的 Control View TreeWalker，仅读取 `ControlType`、`Name`、`AutomationId`、`BoundingRectangle`、`IsPassword`、`IsEnabled`、`IsOffscreen` 七个属性与只读标识 `RuntimeId`（`GetRuntimeId`：一维 `SAFEARRAY`，取前 8 个 32 位整数拼成点分十进制字符串，≤64 字符，读完即 `SafeArrayDestroy`；只读查询、不改变控件状态）；不调用 `Invoke`、`Value.SetValue`、`SetFocus`、`Selection`、`Scroll` 等任何 UIA 写入或动作方法，不截图、不注入键鼠。模块另提供一个供受控输入驱动做读回校验的只读 `ValuePattern.get_Value`（`read_focused_value`：只读当前焦点控件、拒绝密码字段、≤4000 字符、3 秒超时，从不 `SetValue`）；`windows-uia` 驱动自身不调用它。驱动声明 `actions=()`、`real_input=false`，`execute` 一律抛出 `DRIVER_READ_ONLY`；在 `act` 模式下任务会在第一步诚实失败并标记步骤为 `failed`。
- **最小化与脱敏。** 默认最大深度 10（上限 12）、最多 80 个控件（上限 200），超出在观测中标记 `truncated=true`；`IsPassword=true` 的名称替换为 `••••••`；`IsEnabled`/`IsOffscreen` 作为布尔字段 `enabled`/`offscreen` 输出（读取失败时 `enabled` 默认 true，避免瞬时读取错误隐藏控件）；名称 ≤160 字符、AutomationId ≤64 字符、`runtime_id` ≤64 字符（读取失败为 `""`）；无名称容器控件不进入模型上下文。
- **单帧编号与跨帧标识。** 元素 ID 为 `uia-<n>`，只对当前这一次观测有效；跨帧定位使用只读 `runtime_id`（UIA Provider 提供，仅在控件于桌面会话内的生命周期中稳定，不是安全边界，也不承诺跨会话或控件重建后不变），缺失时回退 `(role, name, automation_id)` 指纹。
- **超时保护（v0.3.0-alpha.2）。** 单次观察默认 3 秒超时（`DEFAULT_OBSERVE_TIMEOUT`，驱动 `timeout` 可配置）：读取在守护线程执行，超时抛 `UiaError("UIA_TIMEOUT")` → `AppError`（HTTP 503）且不返回部分结果。被放弃的工作线程不参与后续流程，等目标响应后自行退出（跨进程 COM 调用无法协作取消）。
- **残余风险。** UIA 调用跨进程：目标应用挂起时 `observe` 最多等待 3 秒即以 `UIA_TIMEOUT` 返回，但被放弃的后台线程可能仍在阻塞直至目标响应；一次观察可能读到前台窗口内的其它文本（如地址栏、文档标题），会随计划请求发送给用户选择的云端 Provider，使用前应确认当前前台窗口不含敏感内容；Chromium 系应用需要开启可访问性才暴露完整树；`observe` 不读取 `ValuePattern` 文本（仅受控输入的 `type_text` 读回校验按第 10 节读取焦点控件）。

### 10. Windows 受控输入（preview，默认关闭）

- **显式选择，默认关闭。** `windows-input` 只在 `handrail serve --driver windows-input` 时启用；默认仍是 `sandbox`。非 Windows 或驱动名无效时 CLI 报错并以退出码 2 结束，不静默回退。`/api/v1/system.input_control`、`handrail doctor` 与控制台环境页如实显示是否启用；`uia_observer.enabled` 在 `windows-uia` 与 `windows-input` 下都为 `true`（两者共用只读 UIA 观察）。
- **受限启动。** 默认仅点击、文本、按键、滚动、等待。`--allow-app` 逐个授权 `notepad`、`charmap` 或 `mspaint`，内置别名只运行系统目录的固定程序，拒绝模型参数、路径和 Shell。启动后只接受存活子进程的新前台窗口，核对 HWND、PID、进程名和 UIA 帧。接管既有进程、启动器转交、未得到前台均失败，不重试启动。无截图、剪贴板或 UIA 写入。
- **每个原子输入事件前复核目标。** 顺序为：检查 `cancel_event`（Stop 优先）→ 读取前台窗口并要求 `hwnd` 与 `pid` 与观察时一致且未最小化（`TARGET_WINDOW_CHANGED` / `TARGET_WINDOW_MINIMIZED`）→ 点击/输入前重新做只读 UIA 观察，按身份接受“同 ID 同身份”或“唯一身份匹配”：双方都有 `runtime_id` 时比较 runtime id（改名仍匹配、同名孪生按 runtime id 区分、runtime id 变化视为重建并拒绝），否则回退 `(role, name, automation_id)` 指纹；零匹配 `ELEMENT_CHANGED`、多匹配 `ELEMENT_AMBIGUOUS` → 移动指针后回读坐标，偏差 >1px 返回 `CURSOR_TARGET_MISMATCH` 且不点击。未成功观察过就执行返回 `OBSERVATION_REQUIRED`。
- **可用性复核（v0.3.0-alpha.2）。** 重新观察得到的控件若 `offscreen=true` → `ELEMENT_OFFSCREEN`，`enabled=false` → `ELEMENT_DISABLED`（不点击、不发送任何输入）；动作前重新观察超时 → `OBSERVATION_TIMEOUT`（零输入、任务失败）。
- **身份解析（v0.3.0-alpha.5）。** `windows_input.identity_matches(expected, candidate)`：双方都有非空 `runtime_id` 时只比较 runtime id（不同即视为控件被重建，即使 `(role, name, automation_id)` 相同也拒绝）；任一方缺失时回退到 `(role, name, automation_id)` 指纹。`runtime_id` 来自只读 `GetRuntimeId`，随观测进入模型上下文，但不参与安全判定；安全仍依赖前台窗口复核、身份匹配、指针回读、可用性与密码字段拒绝以及服务端策略。
- **返回契约。** `input_control.result_contract` 描述驱动 `execute`，启用启动权限时才加入 `LAUNCH_CODES`。执行前 `OBSERVATION_TIMEOUT` 仅适用于点击和文本。所有已派发动作都要再次观察，动作后超时也记录 `OBSERVATION_TIMEOUT`，此时审计 `executed=true`、`verified=false`，任务失败且不能恢复。控件重建、禁用、离屏与窗口变化同样停止后续步骤，保留相应错误码。
- **文本读回校验（v0.3.0-alpha.4）。** 只有 `type_text` 在发送前（聚焦点击并 `_settle` 后）与发送后各读一次**当前焦点控件**的只读 `ValuePattern` 文本（`GetCurrentPattern(10002)` → `get_CurrentValue`，vtable 槽位已对照类型库核对）：焦点控件的 `(role, name, automation_id)` 必须与目标元素一致，`is_password=false`（密码字段即使指纹匹配也返回 `None`，不获取 ValuePattern），文本 ≤4000 字符，读取受 3 秒超时约束；任何失败、超时或无 ValuePattern 都只意味着“不可读回”。`before + text == after` → `verified=True`；不相等 → `verified=False`（摘要写明“读回与预期不一致”）；不可读回 → `verified=False`（摘要写明“未能通过 ValuePattern 读回控件文本…未做状态验证”）。读回的文本只在内存中参与比较，**不写入摘要、事件、任务记录或异常消息**；判定采用“末尾追加”的严格相等，不能证明业务操作成功。能力声明为 `verification="value_pattern"`：所有已完成步骤都 `verified` 时任务才记为 `verified`，混合计划（如 `type_text` + `press_key`）仍为 `unverified`。
- **密码字段与可编辑性。** `type_text` 的目标若在新鲜快照里 `is_password=true` → `PASSWORD_FIELD_BLOCKED`（不点击、不发送，审批也不能绕过）；角色不是 `edit` / `document` → `ELEMENT_NOT_EDITABLE`；孤立代理项在点击前 `INVALID_TEXT`。点击聚焦后及每个 UTF-16 单元前检查焦点身份和密码属性。密码属性读取失败时按敏感控件处理。焦点读取超时为 `FOCUS_TIMEOUT`，变化为 `FOCUS_CHANGED`。
- **停止与部分送达。** 逐 UTF-16 单元发送，每个单元前检查取消事件；默认 `type_delay=4ms`。中途停止/切换窗口/`SendInput` 拒绝时返回 `executed=False` 与稳定错误码，并在摘要写明已发送 `k/N` 个单元。新增焦点读取后的真实取消延迟尚待复测。**全局紧急停止热键（v0.3.0-alpha.6）。** Stop 仍可来自本地控制台/回环 API；另由 ADR 0009 的 `RegisterHotKey` 监听提供 Windows 全局紧急停止热键（默认 `Ctrl+Alt+Shift+Escape`），按下立即停止所有活跃任务（只停不启）——见第 11 节。
- **权限与 UIPI。** 只需当前用户权限，不请求管理员；`SendInput` 无法向更高完整性级别窗口注入，事件数不足时 `INPUT_REJECTED`。仅支持主屏坐标（多屏/负中心坐标 `ELEMENT_OFFSCREEN`）。
- **残余风险。** 目标应用挂起时动作前的 UIA 重新观察有 3 秒超时（`OBSERVATION_TIMEOUT`，零输入），被放弃的守护线程可能仍在后台阻塞至目标响应；每次 UIA 读取均有独立超时，整步可能超过 3 秒，焦点校验与实际输入之间仍有竞态；读回只验证文本“末尾追加”相等，不验证光标位置、格式化或应用语义；点击目标可能被同位置的其他窗口/浮层遮挡（依赖前台窗口与 UIA 边界，无截图确认）；键入文本会进入本地 SQLite 任务记录；混合 DPI/多屏、输入法合成、拖拽/剪贴板未覆盖；全局紧急停止热键仅 Windows，锁屏/UAC 安全桌面/其它会话收不到。

### 11. 全局紧急停止热键（Windows，默认开启，只停不启）

- **单一职责、deny-only。** 热键回调只有 `plane.emergency_stop()`：停止所有非终态任务（`queued` / `planning` / `running` / `waiting_approval` / `paused`），不能启动、继续、批准、修改目标或输入任何内容；误触或恶意触发的天花板是“把任务停掉”。见 [ADR 0009](adr/0009-emergency-stop-hotkey.md)。
- **不监听按键、不要管理员。** 标准库 `ctypes` 调 `user32.RegisterHotKey(NULL, id, mods | MOD_NOREPEAT, vk)`，注册在名为 `handrail-hotkey` 的守护线程的消息队列上；不安装 `WH_KEYBOARD_LL` 等全局钩子、不创建窗口、不保存按键历史；系统只在完整组合键按下时投递 `WM_HOTKEY`。`MOD_NOREPEAT` 抑制长按连发。`stop()` 用 `PostThreadMessageW(WM_QUIT)` 退出并在 `finally` 中 `UnregisterHotKey`。
- **默认键与配置。** 默认 `Ctrl+Alt+Shift+Escape`（至少一个 `ctrl`/`alt`/`shift` + 恰好一个按键：A–Z、0–9、F1–F11、Escape、Space）；`--stop-hotkey <SPEC>` 修改，`--stop-hotkey off` 关闭；非法规格在启动前以退出码 2 报错。组合键被其它程序占用（Win32 1409）或注册失败时 `error_code` 为 `HOTKEY_ALREADY_REGISTERED` / `HOTKEY_REGISTRATION_FAILED`，启动打印警告后继续（控制台 Stop 仍可用），**不会**自动改注册其它组合键。
- **触发语义与并发。** `emergency_stop()` 在控制面锁内先把每个非终态任务会话 `stop_event.set()`（先于落库，`windows-input` 在下一个原子输入事件前看到停止），再写 `stopped` / `verification=unverified` / `pending_approval=null`、`waiting_approval` 与 `approved_once` 步骤退回 `pending`，并写 `task.stopped`（`payload.by="emergency_hotkey"`）。与审批并发时由同一把锁串行化：要么先批准随后被停掉，要么先停掉后提交得到 `NO_PENDING_APPROVAL`。同时撤销可恢复失败的资格，之后仍可由用户新建任务。
- **触发路径与暴露面。** 热键 → 监听线程 → `ControlPlane.emergency_stop`，完全在本进程内，不经过 HTTP/浏览器，不新增任何网络入口。`/api/v1/system.emergency_stop` 只读报告 `supported` / `enabled` / `hotkey` / `hotkey_label` / `default_hotkey` / `trigger_count` / `last_triggered_at` / `last_emergency_stop_at` / `emergency_stop_count` / `error_code` / `error_message`（内存计数，不记录按键内容）；`handrail doctor` 用 `probe_hotkey()`（注册后立即注销）报告默认键当前是否可用；控制台环境页展示状态。
- **残余风险。** 任何能向当前交互式桌面会话注入键盘输入的本地进程都可以触发它（结果仅为停止任务，属 fail-safe；本机单用户假设与回环 API 相同）；锁屏、UAC 安全桌面或其它登录会话收不到热键（系统限制）；`handrail serve` 未运行时没有热键（也没有任务在跑）；默认组合键会抢占其它程序想要的同一组合键；macOS / Linux 未实现（`start()` 返回 `False` + `UNSUPPORTED_PLATFORM`）。

## 明确未覆盖 / 残余风险

1. **完整感知与跨平台输入不存在**：没有截图、OCR、剪贴板、macOS AX、Linux AT-SPI；Windows 的受控输入只是默认关闭的 preview（受限启动仍需真实应用验收，点击、按键和滚动无通用效果验证；全局紧急停止热键仅 Windows，见第 11 节），多屏、混合 DPI、输入法、UAC 提权窗口与 Wayland 等仍未实现或未实测。
2. **规则启发式**：硬性禁止/审批规则基于中英文关键词与目标元数据，可能漏判改写/其他语言/仅通过视觉坐标表达的高风险意图，也可能误拦无害按钮；真实驱动前需扩充语义与结构化风险信号并做红队测试。
3. **审批权限**：回环 API 仍依赖本机单用户假设。可选的[手机网关](MOBILE.md)只允许显式授权的设备审批本设备发起的独立沙盒任务，不能批准本机任务。审批恢复时再次检查有效期。共享驱动被其他任务操作后，旧审批无法继续执行。
4. **系统凭据库覆盖有限**：仅 Windows 凭据管理器已实现并实测；macOS Keychain 与 Linux Secret Service 未实现，这些平台重启后仍丢失 Key。Windows 持久化依赖当前 Windows 用户会话/系统凭据库保护，任何能以该用户身份运行代码的进程或恶意软件都可能读取条目；没有主密码、硬件密钥、企业 GPO/漫游策略或跨设备同步支持。
5. **Provider 实网未验证**：真实模型输出质量、指令遵循、数据留存与跨境传输政策由所选服务商决定；本项目只验证了本地模拟服务下的请求构造、响应解析、错误处理与不泄露凭据。
6. **本地模型与自建服务**：`openai-compatible` 可指向任意 HTTPS 地址（或回环 HTTP），这属于用户显式配置的出站连接；项目未实现企业代理、证书固定或内网地址过滤。
7. **SQLite 审计库未加密**：其中可能包含用户目标和界面观察摘要；依赖操作系统账户与文件权限保护。导出文件同理。
8. **提示注入没有“完全解决”**：污点标记与审计帮助发现尝试，最终安全来自受限动作、服务端策略、审批和驱动拒绝；用户仍需在点击批准前核对动作摘要。
9. **无速率限制/资源配额之外的多租户隔离**：活跃任务上限 16、单段最多 8 步、长任务总预算 32 步、单步文本/目标长度有限制，但没有操作系统级沙盒、磁盘配额或进程隔离（当前驱动本身不接触真实桌面）。
10. **非敏感 Provider 配置落盘**：启用 Windows 持久化后端时，模型 ID 与 Base URL 会存入 SQLite，可能暴露内部自建服务地址；API Key 不在其中。SQLite 未加密，依赖操作系统账户与文件权限保护。

## 安全测试覆盖

- `tests/test_replanning.py` 覆盖应用切换、新旧窗口身份、超时和部分送达、恢复资格、版本冲突、重复计划、二次审批以及停止竞态。
- `tests/test_safety.py`：硬性禁止、外部副作用/终端审批、白名单与字段类型、提示注入标记。
- `tests/test_runtime.py`：审批哈希绑定/一次性/过期、拒绝、停止、暂停恢复、重启不重放、验证失败、密钥不进入响应与 SQLite；显式持久化密钥跨重启恢复、提升/替换/清除、凭据库失败不改变状态、非敏感配置持久化。
- `tests/test_vault.py`：Windows 凭据管理器适配器的命名空间、CRUD、参数/长度边界、错误映射与错误消息不泄露密钥；默认跳过的真实 Windows 凭据管理器集成测试（`OPENHANDRAIL_TEST_OS_VAULT=1`）。
- `tests/test_providers.py`：本地模拟服务下的请求头/负载、非回环 HTTP 拒绝、重定向拒绝、响应上限、错误脱敏与计划解析。
- `tests/test_server.py`：Host/Origin 拒绝、CSP 等安全头、请求体限制、JSON 错误格式、Provider 字段类型严格校验、`remember_key` 在无持久化后端时返回 503、与 `clear_api_key` 冲突返回 422 且不回显密钥。
- `tests/test_storage.py`：持久化、导出、清空与事件顺序；Provider 设置仅保存 `model`/`base_url` 白名单且原始数据库不含密钥。
- `tests/test_windows_probe.py`：探针只读、无动作、长度限制。
- `tests/test_windows_uia.py`：密码字段脱敏（含 `walk_tree → shape_elements → screen_summary` 管线不含密码原文、掩码不泄露名称长度）、长度/边界校验、无名称容器过滤且不占用配额、单帧 ID 编号、假控件树遍历的顺序/深度/数量截断（含超深节点不进入结果、恰好达到上限不误标截断）与 COM 句柄释放；驱动层 `truncated`/`element_count` 透传与上限钳制；`UiaError` → `AppError`（503/400）映射；只读驱动 `actions=()` 与 `DRIVER_READ_ONLY`；`ControlPlane` 下 `dry_run` 可规划、`act` 以 `DRIVER_READ_ONLY` 失败且运行步骤标记 `failed`（`error_code`/`result_summary`/`task.failed.step_seq`）；第 2 步抛错只标第 2 步、前一步保留 `done + verified`、后续保持 `pending`；非 `AppError` 崩溃标 `INTERNAL_ERROR`；CLI `--driver` 选择与 `doctor` 的 `uia_observer` 字段；默认跳过的真实 UIA 观察集成测试（`OPENHANDRAIL_TEST_UIA=1`）。
- `tests/test_windows_input.py`：元素指纹解析（同 ID 同指纹、ID 偏移唯一匹配、改名拒绝、重复歧义）、边界中心/离屏判定、前台窗口比较、UTF-16 编码与键位/滚动映射；驱动层 `UNSUPPORTED_ACTION`（`open_app`）、`OBSERVATION_REQUIRED`、`PASSWORD_FIELD_BLOCKED`（零输入且摘要不含文本）、`ELEMENT_NOT_EDITABLE`、`INVALID_TEXT`、`ELEMENT_CHANGED`/`ELEMENT_AMBIGUOUS`/`ELEMENT_OFFSCREEN`/`TARGET_WINDOW_CHANGED`/`TARGET_WINDOW_MINIMIZED`/`CURSOR_TARGET_MISMATCH`/`OBSERVATION_FAILED` 均**不调用任何输入原语**；逐字符停止、中途前台切换、`SendInput` 拒绝的部分送达说明与送达计数；按键扩展标志、滚轮逐刻度；`ControlPlane` 集成下硬性禁止永不到达驱动、外部副作用点击需一次性审批（批准前零输入、批准后仅一次点击）、密码字段计划失败且零输入、停止后任务 `stopped` 且摘要写明已发送数量、`unverified` 标记不被伪装；CLI/doctor 的 `input_control` 字段；默认跳过的真实 Windows 集成测试（`OPENHANDRAIL_TEST_INPUT=1`：自建原生窗口、真实 `SendInput` 键入并 `WM_GETTEXT` 读回、`BACKSPACE`、按钮点击计数、密码字段拒绝、取消延迟）。

- `tests/test_windows_uia.py`（v0.3.0-alpha.2 增补）：`enabled`/`offscreen` 默认值与透传；`run_with_timeout` 的返回值、异常透传、超时及时返回与 `None` 内联执行；`UIA_TIMEOUT` → `AppError(503)` 与 `timeout` 透传。
- `tests/test_windows_input.py`（v0.3.0-alpha.2 增补）：`ensure_actionable` 纯函数、禁用/离屏控件的 click 拒绝且零调用、禁用输入框的 type_text 拒绝、动作前重观察 `UIA_TIMEOUT` → `OBSERVATION_TIMEOUT`；真实窗口禁用按钮 `enabled=false` 且 `ELEMENT_DISABLED`。
- `tests/test_windows_input.py`（v0.3.0-alpha.3 增补）：`ActionResultContractTests`（契约覆盖全部对外动作、`OBSERVATION_TIMEOUT` 仅属 `click_element`/`type_text`、成功与跨动作拒绝形态、超时失败与契约一致、`press_key`/`scroll`/`wait` 不受观察超时影响）；`ControlPlane` 集成（重观察超时 → 任务 `failed` + `OBSERVATION_TIMEOUT` + `unverified` 且零输入、`step_seq` 指向未执行步骤、第 2 步超时保留第 1 步 `done + unverified`、初始观察超时在规划前以 `UIA_TIMEOUT` 失败且无 `action.started`）；`system_info.input_control.result_contract` 断言（`windows-input` 下键集合等于动作集，沙盒驱动下为空）。

- `tests/test_windows_input.py`（v0.3.0-alpha.4 增补）：`value_readback_verdict` 纯函数（`match` / `mismatch` / `unavailable`）；`type_text` 读回一致 → `verified=True`、已有内容追加匹配、不一致保持 `unverified` 且摘要不含读回文本、读回不可用与读回异常不崩溃也不验证且不泄露异常文本、密码字段 `PASSWORD_FIELD_BLOCKED` 且零读回、中途停止不读回、`click_element`/`press_key`/`scroll`/`wait` 从不读回；`ControlPlane` 下全步骤 `verified` → 任务 `verified`、混合计划与 `mismatch` 仍为 `unverified`；真实窗口（`OPENHANDRAIL_TEST_INPUT=1`）换行丢弃 → `mismatch`、聚焦密码框后读回为 `None`。
- `tests/test_windows_uia.py`（v0.3.0-alpha.4 增补）：`is_expected_readback_target` 仅接受指纹匹配且非密码的控件，密码字段即使指纹匹配也拒绝，无名 EDIT 按 role + automation_id 匹配。
- `tests/test_windows_input.py`（v0.3.0-alpha.5 增补）：`identity_matches`（双方有 `runtime_id` 时优先、单边缺失回退指纹）；`locate_element` 下控件改名后按 runtime id 定位、同名孪生按 runtime id 区分、runtime id 变化以 `ELEMENT_CHANGED` 拒绝；真实窗口两次观察的 edit/button/password `runtime_id` 非空、稳定且互不相同，按钮改名为“已改名”后仍按 runtime id 点击成功。
- `tests/test_windows_uia.py`（v0.3.0-alpha.5 增补）：`sanitize_element` 的 `runtime_id` 默认空、透传与 64 字符上限。
- `tests/test_hotkey.py`（v0.3.0-alpha.6 新增，28 项）：热键解析规范化、win32 常量映射与 15 个非法输入（`INVALID_HOTKEY`）；`EmergencyHotkey` 的 trigger 记录、回调异常隔离且不泄露异常文本、未启动 `stop()` 安全、构造校验；非 Windows 降级（`UNSUPPORTED_PLATFORM`）；`ControlPlane.emergency_stop` 集成（运行中、排队、等待审批（审批失效且零发送）、暂停任务；无活跃任务空操作且不是闩锁；`system_info.emergency_stop` 默认字段与挂载控制器状态、`shutdown()` 调用控制器 `stop()`；`trigger()` → `emergency_stop`）；CLI `--stop-hotkey` 默认/`off`/非法规格提前返回 2 与 `doctor` 字段；默认跳过的真实 Windows 集成（`OPENHANDRAIL_TEST_HOTKEY=1`：重复注册 1409 与释放后重注册、`SendInput` 模拟组合键触发回调一次、`probe_hotkey` 可用/被占用/释放后恢复、阻塞任务被真实热键停止为 `stopped` + `by=emergency_hotkey` 且延迟 < 500 ms）。
发现安全问题请阅读 [../SECURITY.md](../SECURITY.md) 并通过私密渠道报告。
