# 长任务检查点与工作流回放

借鉴 OpenAdapt/Skyvern「录制 → 编译 → 回放」与 UFO 分段检查点的
原理自行实现，未复制竞品代码（Skyvern 为 AGPL-3.0，仅借原理；
见 [ADR 0014](adr/0014-long-task-checkpoints-workflow-replay.md)）。

## 长任务分段与检查点

- 单段计划 ≤8 步，长任务总预算 32 步，段间重新观察+重规划续跑。
- 每步完成落检查点到 SQLite 审计：已完成/已验证步、段序号、
  剩余预算、剩余目标、画面指纹。
- 查看：`handrail checkpoints [--data-dir DIR]` 或
  `GET /api/v1/checkpoints`（只读）。
- 恢复：控制台「从检查点恢复并执行」或
  `POST /api/v1/tasks/{id}/control {"command":"recover","expected_version":N}`。
  最多恢复 3 次；不重放已验证步；待审批作废不复活，危险步重新
  逐次审批；画面与检查点不一致时 fail-closed。服务重启后最近
  一个全验证检查点保留恢复资格。

## 工作流模板

只有已完成且验证通过的任务可编译；输入文本自动参数化为变量。

```bash
handrail workflows list
handrail workflows compile <task_id> --name "周五复盘流程"
handrail workflows replay <template_id> --param text_1=周六计划 --param text_2=周六计划
handrail workflows delete <template_id>
```

或 API：`GET/POST /api/v1/workflows`、
`DELETE /api/v1/workflows/{id}`、
`POST /api/v1/workflows/{id}/replay {"params": {...}}`。

**回放不是免审批**：回放走同一策略/审批管线，动作重新校验、
策略重新分级、外部副作用（如发送消息）仍逐次新鲜审批，硬禁止
动作仍拦截。模板存本地 SQLite，不含 API Key。
