# 生态扩展：分级开放与安全门槛

OpenHandrail 的生态按风险分级开放：每一级都要先回答「它能绕过什么」，
答不上来就不开放。决策记录见
[ADR 0017](adr/0017-conversational-flow-and-ecosystem.md)。

## 分级总览

| 级别 | 扩展点 | 状态 | 安全门槛 |
| --- | --- | --- | --- |
| 1 | 技能包（声明式 manifest） | ✅ 只读发现已交付 | 无代码/无动作/无审批凭证；未知与可执行字段整体拒绝；执行走回放管线逐次审批 |
| 2 | MCP 工具 | ✅ 只读已交付（[ADR 0012](adr/0012-mcp-read-only-and-demo.md)） | 写工具需单独 ADR：审批绑定、审计、字段白名单 |
| 3 | 动作策略包 | 未实现 | 只许收紧不许放宽；来源/签名校验；单独 ADR |
| 4 | 驱动插件 | 未实现 | 真实输入最高风险：沙盒隔离、能力声明、逐动作复核；单独 ADR |

## 技能包（级别 1）

技能包是本地目录里的一份 `skill.json`：

```json
{
  "schema": "openhandrail.skill-pack/v1",
  "id": "weekly-note",
  "name": "周报便签",
  "description": "把周报要点写入便签草稿，并（经逐次审批后）发送更新消息。",
  "version": "0.1.0",
  "author": "your-name",
  "triggers": ["写周报", "weekly note"],
  "workflow_template": "周报便签",
  "permissions": ["reversible_write", "external_side_effect", "workflow_replay"]
}
```

字段说明：

- `id`：小写 slug，2–64 字符，全局唯一（重复后者跳过并报错）。
- `triggers`：触发词（≤20 条）。匹配只做建议展示，**永不自动创建、
  批准或执行任务**。
- `workflow_template`：引用的工作流模板 id 或名称。模板由已验证任务
  编译（`handrail workflows compile`）；执行走回放管线，策略重新
  分级、外部副作用逐次审批、硬禁止仍拦截——技能包不是免审批凭证。
- `permissions`：所需权限**声明**（不是授权），白名单：
  `read_only` / `reversible_write` / `external_side_effect` /
  `workflow_replay` / `watch_notify`。引用模板必须声明
  `workflow_replay`。声明不能放大实际权限，实际分级由策略引擎决定。

拒绝规则（fail-closed）：未知字段、可执行/绕过字段（`command`、
`script`、`actions`、`skip_approval`、`auto_approve` 等）、未知权限、
超大 manifest（>64 KiB）、符号链接逃逸扫描目录，全部整体拒绝并
在列举结果的 `errors` 中报告，不静默忽略。

### 发现与校验

```bash
handrail skills list                      # 扫描数据目录 skills/ 与 ./skills
handrail skills list --dir examples/skills
handrail skills validate examples/skills/weekly-note/skill.json
```

扫描根目录：`OPENHANDRAIL_SKILLS_DIR`（如设置）→ 数据目录 `skills/`
→ 当前目录 `skills/`。控制台侧只读接口：`GET /api/v1/skills`
（无写接口）。示例见 [examples/skills](../examples/skills/README.md)。

## 对话式交互与生态的关系

控制台对话时间线（观察/规划/等待审批/执行/复核播报、审批卡内嵌、
结果回执带验证状态、多轮追问引用上一任务）是展示层升级，复用既有
事件与审批语义。真语音对话不在当前范围：离线语音仍是接口先行
（默认关闭、无引擎降级文字输入），见
[privacy-voice-dom.md](privacy-voice-dom.md)。
