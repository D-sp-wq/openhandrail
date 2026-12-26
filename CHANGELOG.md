# 更新日志

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 风格，并使用 [语义化版本](https://semver.org/lang/zh-CN/)。

## [0.1.0] - 2026-12-26

首个公开基础预览版（foundation preview）。**v0.1 只运行确定性沙盒驱动，不读取也不控制真实桌面。**

### 新增

- Python 控制面（仅标准库，Python 3.11+）：
  - 动作白名单：`open_app`、`click_element`、`type_text`、`press_key`、`scroll`、`wait`；严格字段/类型/长度校验，拒绝未知字段。
  - 服务端 `SafetyPolicy`：只读 / 可逆写入 / 外部副作用 / 不可逆四级风险；硬性禁止支付、删除、凭据与账号安全类动作（审批也不可绕过）；外部副作用与终端提交需逐次审批。
  - 一次性审批：绑定任务 + 步骤 + 规范化动作哈希，默认 120 秒 TTL（可配置 30–600 秒），审批后重新计算策略与哈希；Stop 立即生效并清空待审批。
  - 任务控制：`act` / `dry_run` / `guide`，暂停、继续、停止，乐观并发版本检查；重启时将中断任务标为失败且不重放。
  - 确定性沙盒驱动：计算器、便签、消息、文件、结账 5 个模拟应用，带语义结果验证；`verified` 仅用于实际通过状态验证的任务。
  - Windows 只读探针（preview）：仅读取屏幕尺寸与前台窗口标题/矩形/PID，无动作、不截图、不注入输入。
  - Provider 层：`demo` 脚本 Provider，以及 OpenAI、Anthropic Claude、Google Gemini、DeepSeek、OpenAI-compatible（Ollama / LM Studio / vLLM）适配器；显式能力声明、受限 JSON 计划解析、加固 HTTP 传输、连接测试。
  - 凭据端口 `CredentialVault` 与仅内存的 `SessionVault`；Provider 配置、连接测试与清除密钥。
  - SQLite 审计：任务、步骤、事件时间线、按任务导出 JSON、带确认的历史清空；活跃任务存在时拒绝清空。
  - 回环 HTTP API 与静态控制台服务：Host 端口校验、写请求 Origin/`Sec-Fetch-Site` 校验、CSP 等安全响应头、无 CORS、仅 JSON、64 KiB 请求体上限、统一脱敏错误响应。
  - `handrail doctor` 环境自检（不联网、不截屏）与 `handrail serve`。
- React 19 + TypeScript + Tailwind CSS 4 控制台：任务创建、执行时间线、审批卡、风险/验证状态、历史侧栏、暂停/继续/停止、模型设置（能力与缺口说明、连接测试、会话密钥）、环境与安全边界页、响应式窄屏布局；使用 Lucide 图标。
- 自动化测试与文档：
  - Python 56 项 `unittest` 测试、前端 16 项 Vitest/Testing Library 测试；前端生产构建通过。
  - README、SECURITY、CONTRIBUTING、CODE_OF_CONDUCT、架构文档、安全模型、路线图、5 个 ADR、CI、Issue 表单与 PR 模板。
  - 控制台桌面与窄屏截图（`docs/assets/`）。

### 安全

- API Key 仅保存在当前服务进程内存，不写入 SQLite、浏览器存储、事件、导出或日志；测试验证 API 响应与 SQLite 原始字节中不含密钥。
- `remember_key: true` 显式返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`；v0.1 不提供未经验证的钥匙串持久化，也不会静默明文落盘。
- Provider HTTP 传输：非回环强制 HTTPS；回环允许 HTTP；拒绝带凭据的 URL、查询串、片段与重定向；2 MiB 响应上限与 45 秒超时；错误不回显密钥或上游原始响应体。
- 模型输出始终作为不可信计划；观察文本与用户目标分隔并做转义，提示注入扫描仅作为审计信号，不作为唯一强制点；硬性禁止与审批由服务端强制。

### 已知限制

- 未实现真实桌面感知/输入：无截图、连续帧、OCR、Accessibility Tree、真实鼠标键盘或剪贴板驱动。
- 未实现桌面壳与安装包：无 Tauri/Electron 应用、三平台安装包、代码签名、公证或自动更新。
- 未实现系统钥匙串持久化：服务重启后需重新输入 API Key。
- 未实现语音输入/输出、实时音视频、移动端 App、远程配对/认证、MCP Server、插件/技能生态。
- 商业 Provider 适配器只用本地模拟 HTTP 服务测试，未做真实账号/真实模型实网验证；v0.1 所有 Provider 都是文本结构化规划，不支持图像输入或流式输出。
- `openai-compatible` 的 Ollama / LM Studio / vLLM 实际连通性需用户自备本地服务验证。
- 策略规则是基于目标元数据的中英文模式匹配，存在误判/漏判可能；审批人是本机回环用户，没有多用户认证。
- 审计 SQLite 未加密；依赖操作系统账户与文件权限保护。
- 没有遥测、崩溃上报或使用统计；没有速率限制器（仅有活跃任务上限 16 与计划不超过 8 步）。

### 验证范围

- 本地环境：Windows、Python 3.12.6、Node.js 24.15.0。
- `python -m unittest discover -s tests`：56 项通过。
- `npm --prefix apps/console test`：6 个测试文件、16 项通过。
- `npm --prefix apps/console run build`：TypeScript 类型检查与 Vite 生产构建通过。
- 控制台浏览器实测：任务执行与 `verified` 展示、发送动作逐次审批、停止任务、dry-run、删除/支付硬性拦截、模型配置保存/清除、清空历史（详见仓库截图与测试；真实桌面控制未测试，因为未实现）。
- 安全审计范围与残余风险见 [docs/security-model.md](docs/security-model.md)；未进行第三方渗透测试或真实云模型付费调用验证。
