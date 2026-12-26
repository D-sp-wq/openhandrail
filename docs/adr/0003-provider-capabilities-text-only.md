# ADR 0003：Provider 能力显式声明，v0.1 仅文本结构化规划

- 状态：Accepted
- 日期：2026-12-26

## 背景

不同模型服务的接口、鉴权、能力（视觉输入、工具调用、流式输出）与部署方式不同。把“存在适配器”误写成“具备同等实时视觉能力”会误导用户，也不利于安全评审（例如截图外发与提示注入面）。

## 决策

1. `CATALOG` 中每个 Provider 显式声明 `adapter`、`requires_api_key`、`supports_image_input`、`supports_structured_plan`、`supports_streaming`、`local_capable`、`live_validated`、默认模型/Base URL 与说明。
2. v0.1 交付 `demo` 与五类真实适配器（OpenAI、Anthropic Messages、Gemini generateContent、DeepSeek OpenAI-compatible、OpenAI-compatible 本地服务），全部只做**文本提示 → 结构化 JSON 计划**；`supports_image_input=false`、`supports_streaming=false`。
3. 适配器共享加固 HTTP 传输：非回环 HTTPS、回环 HTTP 允许；拒绝重定向；大小与超时限制；错误映射稳定且不泄露凭据或上游原始响应体。
4. 除 `demo` 外，适配器只通过本地模拟 HTTP 服务测试；`live_validated` 保持 false，除非有对应真实服务验证记录。
5. 模型返回必须经过 `parse_plan` / `validate_plan` 与动作白名单校验；解析失败、超长、未知字段、超过 8 步均拒绝。

## 后果

- 正面的：用户能看清每个 Provider 的真实能力；新增视觉/流式支持必须显式改能力声明、提示词、数据外发说明与测试，避免“静默升级”隐私面。
- 代价：v0.1 不能宣称视觉桌面 Agent；纯文本模型在真实桌面任务上的控件定位能力有限，因此当前只运行在元素树清晰的沙盒里。
- 后续接入视觉/流式时需新增 ADR（数据最小化、截图外发提示、帧采样与日志策略）并同步更新 UI 能力矩阵。
