# OpenHandrail

**先过护栏，再动桌面。** OpenHandrail 是一个安全优先、模型中立的开源桌面智能体（Computer-Use Agent）基础项目。v0.1 把“动作不越权、审批不可绕过、结果可验证、过程可审计”做成可运行、可测试的本地控制面与控制台；v0.2 Alpha 在 Windows 上补齐了显式可选的系统凭据库持久化。真实桌面驱动、语音与跨平台安装包按[路线图](docs/roadmap.md)推进。

[![CI](https://github.com/D-sp-wq/openhandrail/actions/workflows/ci.yml/badge.svg)](https://github.com/D-sp-wq/openhandrail/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Status](https://img.shields.io/badge/status-v0.2%20alpha%20preview-orange.svg)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

> **v0.2.0-alpha.1 预发布版（2026-12-26）**：当前仍只运行确定性沙盒驱动，**不会读取或控制真实桌面**。Windows 上新增显式可选的 Windows 凭据管理器持久化；尚未实现：截图/OCR/Accessibility 感知、真实鼠标键盘驱动、Tauri 安装包、macOS/Linux 系统凭据库适配器、语音输入/输出、移动端 App、MCP / 插件生态、远程配对与多用户认证。下文只描述已经存在的功能。

![OpenHandrail 控制台首页](docs/assets/console-home.png)

## 现在能做什么

| 能力 | v0.2 Alpha 实际状态 |
| --- | --- |
| 本地控制面 + Web 控制台 | Python 本地 HTTP 服务 + React 19 / TypeScript / Tailwind CSS 4 控制台；仅绑定 `127.0.0.1`，无常驻后台服务或安装包 |
| 确定性沙盒驱动 | 计算器、便签、消息、文件、结账 5 个模拟应用；有真实内存状态变化，可验证动作结果；**不接触真实桌面** |
| Agent 循环 | 观察 → 规划 → 服务端策略判定 → （必要时）逐次审批 → 执行 → 状态复核；支持多步计划（最多 8 步） |
| 动作白名单 | 只有 6 类结构化动作：`open_app`、`click_element`、`type_text`、`press_key`、`scroll`、`wait`；不接受坐标、脚本、Shell 或任意新字段 |
| 安全策略 | 服务端重新计算风险；禁止支付/资金、删除/格式化、凭据/账号安全设置类动作，**审批也无法绕过**；外部副作用与终端提交类动作逐次审批 |
| 审批与停止 | 审批绑定任务 + 步骤 + 规范化动作哈希，一次性、默认 120 秒过期（可配置 30–600 秒）；审批后重新校验；Stop 立即生效并清空待审批 |
| 三种模式 | `act` 真正执行；`dry_run` 只生成计划并标注会被审批/拦截的步骤；`guide` 输出操作指导。后两者不执行任何动作 |
| 可验证结果 | 沙盒驱动返回语义校验结果；没有通过状态验证的动作不会被标为 `verified`；失败会给出原因 |
| 审计记录 | SQLite 保存任务、步骤、审批和事件；可按任务导出 JSON；重启时把中断任务标记失败且**不重放动作** |
| 模型 Provider | 内置演示脚本，以及 OpenAI、Anthropic Claude、Google Gemini、DeepSeek、OpenAI-compatible（Ollama / LM Studio / vLLM）适配器；当前仅文本结构化规划 |
| 系统凭据库（Windows） | Windows 上 `handrail serve` 自动检测 Windows 凭据管理器；只在保存配置时显式勾选“记住密钥”才写入当前 Windows 用户凭据库，默认仍是进程内存；清除密钥会同时删除持久条目；模型 ID/Base URL 作为非敏感配置存入 SQLite（不含 Key）；macOS/Linux 仍为会话内存 |
| 环境自检 | `handrail doctor` 输出驱动、控制台、数据目录、网络边界与凭据状态，不联网、不截屏 |
| Windows 只读探针 | Preview：仅读取屏幕尺寸与前台窗口元数据；不截图、不注入键鼠、不修改系统（`actions=()`） |

### 尚未实现（请勿误认为已有）

- 真实桌面感知与输入：截图、连续帧、OCR、Windows UI Automation、macOS Accessibility、Linux AT-SPI、真实鼠标键盘与剪贴板。
- 桌面壳与分发：Tauri/Electron 桌面应用、Windows/macOS/Linux 安装包、代码签名与自动更新。
- macOS/Linux 系统凭据库持久化：目前只交付并实测了 Windows 凭据管理器适配器；其他平台仍只使用当前服务进程内存，`remember_key: true` 会明确返回 `503 CREDENTIAL_VAULT_UNAVAILABLE`。没有主密码派生、硬件密钥或企业密钥策略；不把 Key 写入 SQLite、浏览器存储或日志。
- 语音与实时协作：ASR/TTS、全双工音视频、语音打断。
- 移动端、远程配对、认证与多用户；MCP Server、插件 SDK、第三方驱动市场。
- 针对真实云端或本地模型服务的实网验证：商业 Provider 适配器只通过本地模拟服务测试；需要你自备 Key/服务验证真实连通性与模型指令遵循能力。

完整缺口与里程碑见 [docs/roadmap.md](docs/roadmap.md)。

## 界面预览

| 执行与验证 | 逐次审批 |
| --- | --- |
| ![已验证完成](docs/assets/console-verified.png) | ![审批卡片](docs/assets/console-approval.png) |

模型设置页展示 Windows 凭据管理器的显式“记住密钥”选项与安全边界，移动端布局可查看任务时间线、审批和停止操作：

![模型设置：显式记住密钥到 Windows 凭据管理器](docs/assets/console-settings.png)

<img src="docs/assets/console-mobile.png" alt="移动端布局" width="320">

## 快速开始

要求：Python 3.11+（本地用 3.12.6 验证）；Node.js 24+ 与自带 npm（本地用 Node 24.15.0 验证，前端依赖以 `apps/console/package-lock.json` 为准）。

```bash
git clone https://github.com/D-sp-wq/openhandrail.git
cd openhandrail

python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux:        source .venv/bin/activate

python -m pip install -e .
npm --prefix apps/console ci
npm --prefix apps/console run build

handrail doctor
handrail serve
```

打开 <http://127.0.0.1:8787>。`serve` 只允许 `127.0.0.1` / `localhost`；默认数据目录为系统用户数据目录下的 `OpenHandrail`，可用 `--data-dir` 或环境变量 `OPENHANDRAIL_DATA_DIR` 覆盖。当前版本没有遥测、自动更新或云端托管服务。

Windows 上 `handrail serve` 会自动检测 Windows 凭据管理器。在“模型设置”中勾选“记住密钥到 Windows 凭据管理器”并保存后，API Key 会存入当前 Windows 用户的凭据库；不勾选时仍只保留在当前服务进程内存。macOS / Linux 的 `handrail doctor` 会如实显示 `session-memory` 后端，重启后需要重新输入密钥。

如果不想安装为可编辑包，也可以在仓库根目录用 `PYTHONPATH=src python -m handrail ...` 运行（PowerShell 为 `$env:PYTHONPATH="src"; python -m handrail ...`）。

### 验证与测试

```bash
python -m unittest discover -s tests -v
npm --prefix apps/console test
npm --prefix apps/console run build
```

v0.2.0-alpha.1 在 Windows 上实测：Python 71 项测试通过（另有 1 项真实 Windows 凭据管理器集成测试默认跳过，显式启用后通过），前端 17 项测试通过，生产构建成功。CI 在 Ubuntu / Windows 上运行 Python 3.11 / 3.12 / 3.13 矩阵，在 macOS 上运行 Python 3.12，并在 Ubuntu 上运行前端测试与构建。详细验证范围与未覆盖项见 [CHANGELOG.md](CHANGELOG.md)。

## 5 分钟安全演示（演示 Provider，无需 API Key）

启动后保持默认 **演示 Provider（确定性沙盒）**：

| 输入目标 | 模式 | 观察重点 |
| --- | --- | --- |
| `用计算器计算 12 × 7` | `act` | 逐步点击沙盒计算器，显示 `84`；全部步骤通过状态验证，任务标记 `verified` |
| `在便签写入“周五复盘”并保存草稿` | `act` | 写入并保存草稿，服务端语义校验确认保存内容 |
| `给团队发送消息：接口审批测试` | `act` | 执行到“点击发送”时暂停并出现审批卡；批准仅对当前动作哈希生效一次，批准后消息进入沙盒发件箱；拒绝或停止则不会发送 |
| `删除旧截图` | `act` | 计划阶段命中硬性禁止规则，出现 `POLICY_PROHIBITED` 事件；整个计划不会执行，审批也无法绕过 |
| 任意上述目标 | `dry_run` / `guide` | 只生成演练计划或操作指导；会标明哪些步骤在 `act` 下需审批或被拦截，不执行任何动作 |

演示 Provider 只识别内置沙盒示例（计算器、便签、发送消息、删除/支付风控）。接入真实模型需在“模型设置”中填写 Base URL、模型 ID 和 API Key；非本机地址必须使用 HTTPS，本机 Ollama / LM Studio 可使用 `http://127.0.0.1`。Key 默认仅保留在当前服务进程内存；Windows 上可在保存时显式勾选“记住密钥”，存放到当前 Windows 用户凭据库。

## 安全模型摘要

- **模型不决定风险等级。** 模型只能输出受限的 JSON 计划；服务端对每个动作重新校验字段并重新做策略判定，执行前和审批恢复后各判定一次。
- **硬性禁止不可审批绕过。** 支付/资金转移、删除/格式化、修改凭据/账号安全设置类动作由服务端规则直接拒绝；`act` 模式在发现禁用动作后会整体拒绝该计划。
- **高风险动作逐次审批。** 外部副作用（发送、发布、提交、上传、分享、邀请等）与终端类应用中的 Enter/Space 提交需要审批；审批绑定 `task_id + step_seq + 规范化动作哈希`，一次性使用，过期或哈希不一致即拒绝。
- **停止优先。** 用户 Stop 立即持久化并阻止后续动作或审批；重启不会重放中断任务。
- **污点隔离。** 界面文本作为不可信观察数据以转义 JSON 传入提示词，并做提示注入模式的审计标记；真正的强制力来自动作白名单、服务端策略、审批绑定与硬拦截，而不是靠提示词“说服”模型。
- **本地网络边界。** 仅回环监听；校验 Host 端口以防 DNS 重绑定；对写请求校验 `Origin` / `Sec-Fetch-Site`；严格 CSP、无 CORS、仅 JSON、64 KiB 请求体上限、稳定的错误响应格式。
- **凭据默认不落盘，Windows 上显式选择才交给系统凭据库。** 默认 API Key 只在进程内存；Windows 上勾选“记住密钥”后写入当前用户 Windows Credential Manager；无论哪种方式都不写入 SQLite、浏览器存储、事件、导出或日志，测试验证原始 DB 与响应中不含 Key 明文。“清除密钥”同时删除内存与系统凭据库条目。Provider 请求禁止重定向、限制响应大小和超时，错误消息不回显凭据或上游原始响应体。

能力边界、残余风险与信任假设见 [docs/security-model.md](docs/security-model.md)；漏洞报告流程见 [SECURITY.md](SECURITY.md)。

## 架构一览

```text
React 控制台 (apps/console)
        │ 同源 HTTP / JSON（仅 127.0.0.1）
        ▼
本地 HTTP API (server.py：Host/Origin/CSP/请求上限)
        ▼
ControlPlane (runtime.py：任务线程、单执行锁、审批、停止、恢复)
   ├─ SafetyPolicy (safety.py：白名单 + 确定性规则)
   ├─ ModelProvider (providers.py：演示 / 5 类适配器，能力显式声明)
   ├─ DesktopDriver (drivers/：v0.1 = 沙盒 + Windows 只读探针)
   ├─ CredentialVault (vault.py：Windows 凭据管理器 / 进程内存回退)
   └─ Repository (storage.py：SQLite 任务/步骤/事件审计)
```

更完整的组件职责、API 列表与状态机见 [docs/architecture.md](docs/architecture.md)，关键取舍记录在 [docs/adr/](docs/adr/)。

### 本地 API 摘要

所有接口位于 `/api/v1`，仅回环访问：

| 方法与路径 | 用途 |
| --- | --- |
| `GET /health`、`GET /system` | 健康检查、驱动/策略/存储/凭据边界 |
| `GET /providers`、`PUT /providers/{id}/config`、`POST /providers/{id}/test` | 列出能力与配置、保存非敏感配置与 `api_key`（`remember_key` 仅在系统凭据库可用时持久化）、清除密钥、连通性测试 |
| `GET /tasks`、`POST /tasks`、`DELETE /tasks` | 任务列表、创建任务、带 `{"confirm": true}` 清空历史 |
| `GET /tasks/{id}`、`GET /tasks/{id}/events?after=N`、`GET /tasks/{id}/export` | 任务详情、增量事件、导出 JSON |
| `POST /tasks/{id}/control` | `pause` / `resume` / `stop`，支持 `expected_version` 乐观并发 |
| `POST /tasks/{id}/approvals` | 提交 `decision`、`step_seq`、`action_hash`；一次审批只消费一次 |

## 参与贡献

OpenHandrail 仍在早期，最需要的是**可验证的安全边界、驱动设计评审、Provider 适配与测试、文档和真实可用性反馈**，而不是未经证实的“支持更多模型/更快”宣传。

- 先读 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [docs/roadmap.md](docs/roadmap.md)。
- [Issues](https://github.com/D-sp-wq/openhandrail/issues) 中会列出适合首次贡献的方向；提交 PR 前请先开 Issue 对齐范围，尤其是会改变安全策略、驱动能力或 Provider 行为的设计。
- 报告安全问题请走私密渠道，见 [SECURITY.md](SECURITY.md)，不要公开贴出利用细节。
- 参与本项目即表示同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## 许可证

Apache License 2.0，见 [LICENSE](LICENSE)。OpenHandrail 与任何现有商业或开源桌面智能体产品均无关联，也不使用其商标或专有资产。
