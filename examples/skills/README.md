# 示例技能包

技能包是本地目录里的一份声明式 `skill.json`（格式与安全边界见
[docs/ecosystem.md](../../docs/ecosystem.md)）。它不含代码与动作，
执行时引用工作流模板并走既有回放管线：策略重新分级、外部副作用
逐次审批、硬禁止仍拦截。

试用：

```bash
handrail skills list --dir examples/skills
handrail skills validate examples/skills/weekly-note/skill.json
```

把技能包目录放进数据目录的 `skills/`（或设置
`OPENHANDRAIL_SKILLS_DIR`），控制台与 `GET /api/v1/skills` 即可只读列举。
