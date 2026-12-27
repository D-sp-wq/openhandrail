# 免 Key 演示与 MCP 只读服务

## 免 Key 演示（`handrail demo`）

不填 API Key，一条命令走完计划 → 策略 → 审批 → 执行 → 验证全闭环：

```bash
handrail demo          # 终端逐次确认审批
handrail demo --yes    # 预先同意演示审批
handrail demo --json   # 结构化报告（schema: openhandrail.demo/v1）
```

演示包含两个场景：跨应用任务（便签写入并保存草稿 → 给团队发送消息，发送一步命中外部副作用审批）与危险动作硬拦截（删除所选文件，计划阶段被 `POLICY_PROHIBITED` 拦截，审批也无法绕过）。

边界：演示 Provider + 独立私有沙盒 + 临时数据库，**不联网、不用 API Key、不读取或控制真实桌面、不写入你的任务历史**，也不代表任何真实模型的能力。批准仍走与控制台相同的服务端校验，只是批准决定来自终端确认或 `--yes`。

控制台首屏（沙盒驱动时）也有「免 Key 一键体验」入口，一键以演示 Provider 创建同一跨应用任务，发送前在页面内逐次审批。

## MCP 只读服务（`handrail mcp`）

`handrail mcp` 以 stdio + JSON-RPC 2.0 提供 MCP 服务，**只读先行**（[ADR 0012](adr/0012-mcp-read-only-and-demo.md)）：外部 Agent 只能观察，不能创建任务、批准、执行或停止。审批仍只能由你在控制台逐次确认。

### 工具清单（全部只读）

| 工具 | 说明 |
| --- | --- |
| `system_info` | 能力快照：版本、平台、默认沙盒驱动、紧急停止/唤起热键、安全策略与上限 |
| `list_tasks` | 本地任务历史摘要（参数 `limit`，1–200，默认 50） |
| `get_task` | 单个任务详情与计划步骤状态（参数 `task_id`）；待审批仅展示标题/风险/规则/过期时间 |
| `benchmark_summary` | 确定性沙盒基准指标（离线，不代表真实桌面成功率，见 [benchmark.md](benchmark.md)） |

每个工具都声明规范化的 `inputSchema` / `outputSchema` 与 annotations（`readOnlyHint=true`、`destructiveHint=false`、`idempotentHint=true`、`openWorldHint=false`）；参数按 schema 校验（未知字段、必填、类型与范围），错误以 `isError` + `structuredContent.error.code`（`UNKNOWN_TOOL` / `INVALID_ARGUMENTS` / `TOOL_ERROR`）返回。`initialize` 的 instructions 明确只读边界与不可代批。

除工具外还暴露只读 **Resources**（`openhandrail://benchmark/summary`、`openhandrail://system/info`，内容与对应工具一致、同样脱敏）与一个 **Prompt**（`explain_read_only_boundary`，解释只读边界）。Resources/Prompts 同样只读，不提供订阅与任何写入口。

未知工具与写工具名（`create_task`、`approve`、`stop_task` 等）一律拒绝并说明只读范围。任务数据以 SQLite 只读模式打开数据目录数据库（`--data-dir` 可指定），数据库不存在时返回空列表且不创建文件；输出走字段白名单并剔除凭据类字段，不回显 API Key 与审批动作哈希。

> 注意：任务目标文本会进入 MCP 客户端的上下文。只把本服务配置给你信任的本地客户端。

### 客户端接入示例

通用 MCP stdio 配置（Claude Code、WorkBuddy、Cursor 等均可按各自格式适配；命令需能在 PATH 中找到 `handrail`，或改用绝对路径 / `python -m handrail`）：

```json
{
  "mcpServers": {
    "openhandrail": {
      "command": "handrail",
      "args": ["mcp"]
    }
  }
}
```

Claude Code 也可用命令行添加：

```bash
claude mcp add openhandrail -- handrail mcp
```

接入后可让客户端调用 `system_info` 确认连接，或 `list_tasks` 查看最近任务状态。客户端若尝试创建/批准任务会被明确拒绝——这是设计边界，不是故障。

### 未覆盖

- 各客户端的真实接入兼容性需在对应客户端实测；上例按通用 MCP stdio 约定编写。
- 写工具（创建任务、停止等）需单独 ADR 评审后才可能引入，门槛见 ADR 0012。
