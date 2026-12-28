# ADR 0029 MCP 本地 IPC 写桥

状态：Preview。为 5.4 在既有 [ADR 0012](0012-mcp-read-only-and-demo.md) 只读 stdio 服务之上，新增零监听端口的本地 IPC 写桥与受限写工具。扩展 ADR 0012 的"只读先行、写工具需单独 ADR 评审"约定。

## 背景

ADR 0012 确立 MCP 服务只读先行：仅暴露 `system_info` / `list_tasks` / `get_task` / `benchmark_summary` 四个只读工具，transport 硬编码为 stdio，且**不提供**创建/批准/执行/停止等写工具。外部 Agent（Claude Code、WorkBuddy 等）因此只能观察、不能受控地发起任务。

若直接开放写能力，最大的风险不是"能否写"，而是三条边界：

1. **网络暴露**：以 TCP 监听方式承载写请求会把本机控制面暴露到网络可达面，违背服务端安全边界（[ADR 0001](0001-server-side-safety-boundary.md)）。
2. **审批越位**：写桥若接受批准/执行动作，等价于让外部 Agent 代用户审批，直接击穿"审批只能由用户在控制台逐次确认"（4.3.8）。
3. **无身份/无有效期**：stdio 一次性进程模型下没有"会话"，任意本地进程都能连上写通道，缺少身份绑定与时序约束。

## 决策

采用 **"命名管道 / Unix Socket 零监听端口 + 受限写工具 + 会话身份与有效期 + 默认关闭"**：

1. **零监听端口**：写桥 transport 仅使用 **Windows 命名管道（`\\.\pipe\...`）** 或 **Unix Socket（`AF_UNIX`）**，通过标准库 `multiprocessing.connection`（`Listener` / `Client`，按平台显式指定 `AF_PIPE` / `AF_UNIX`）实现；**绝不绑定任何 TCP（`AF_INET`）监听端口**。transport 层与 `serve_stdio` 解耦：两者都复用统一的 `server.handle` 分发，`McpReadOnlyServer.handle` 的核心分发逻辑保持零改动。
2. **写工具仅创建/查询**：写桥在只读四工具之外，仅新增 **`create_task`** 与 **`get_task_status`** 两个受限写工具。`create_task` 复用 `ControlPlane.create_task`，走与本地完全相同的策略/审批管线（生成计划、进入待审批等语义一致），不绕过任何策略。`get_task_status` 复用 `ControlPlane.get_task`。
3. **审批不可代批**：写桥的写作用域（`write_scope`）限定为"创建/查询"。任何请求审批或执行的动作（`approve` / `resolve_approval` / `execute` / `stop_task` / `emergency_stop` 等）一律返回 `WRITE_SCOPE_VIOLATION`，文案明确"审批只能在控制台由用户逐次确认"，未知工具返回 `UNKNOWN_TOOL`。写桥不提供、也不转发任何审批/执行入口。
4. **会话身份 + 有效期**：新增 `McpSessionManager`（`open` / `validate` / `close` / `sweep`）与 `McpSession`（`identity` / `expires_at` / `scope` / `is_expired`）。客户端连接后先经 `session/open` 握手换取 token，后续 `tools/call` 在 `params.session` 携带 token。会话缺失/过期/身份无效一律抛 `SESSION_INVALID`；连接断开时清理本连接打开的会话，不残留。
5. **默认关闭、显式启用**：写桥默认不启动。仅在 `handrail mcp --mcp-ipc <endpoint>` 显式给出 endpoint 时才启用；未启用时不接受任何 IPC 写请求。
6. **输出脱敏**：写桥响应沿用既有 `_scrub` 递归剔除敏感键与字段白名单（`_TASK_SUMMARY_FIELDS` / `_STEP_FIELDS`），剔除凭据、审批哈希（`action_hash`）与未共享的屏幕正文，仅返回任务回执与状态视图。
7. **显式注入 ControlPlane**：写桥使用专用 server 类 `McpWriteBridgeServer`，构造时**显式注入** `ControlPlane` 与 `McpSessionManager`；只读 `McpReadOnlyServer` 的构造签名保持不变，只读 stdio 行为与既有测试语义完全不变。

## 影响

- 只读 stdio 服务（`handrail mcp`，无 `--mcp-ipc`）行为、工具集、脱敏与既有测试完全不变。
- 写桥与只读 stdio **隔离**：写能力仅在显式启用的本地 IPC endpoint 上可用，二者不共享 transport。
- `create_task` 创建的任务与本地控制台创建的任务在数据与状态机上完全一致；审批仍只在控制台逐次完成，MCP 写桥无法代批、无法执行。
- 会话有效期默认短时（默认 300 秒，可由 `McpSessionManager` 配置）；断开连接即清理，无跨连接残留。
- 传输实现为实验（Preview）性质：优先保证零网络暴露与审批不越位，而非跨平台能力等价。

## 验证

`tests/test_mcp_server.py` 扩展与 `tests/test_mcp_ipc.py` 新增，断言：无会话/会话过期返回 `SESSION_INVALID`；请求审批/执行被拒为 `WRITE_SCOPE_VIOLATION`；未知工具 `UNKNOWN_TOOL`；输出不含 `api_key` / `action_hash` / 未共享屏幕正文；写工具白名单仅 `create_task` / `get_task_status`；**零监听端口**——实现源码不含 `AF_INET` / `socket.bind`，且 endpoint 规范化只产出命名管道或 `AF_UNIX` 路径；IPC 端点端到端经 `multiprocessing.connection` 客户端完成 `session/open` → `create_task` / `get_task_status` → 越权拒绝 → 断开清理，平台不满足时按平台 skip。