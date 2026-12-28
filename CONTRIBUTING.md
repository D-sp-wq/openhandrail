# 贡献指南

欢迎一起开发 OpenHandrail。你可以直接通过公开仓库参与，无需申请写入权限。

**[Fork 仓库](https://github.com/D-sp-wq/openhandrail/fork)** · [查看待办](https://github.com/D-sp-wq/openhandrail/issues) · [反馈问题或提出建议](https://github.com/D-sp-wq/openhandrail/issues/new/choose) · [提交 Pull Request](https://github.com/D-sp-wq/openhandrail/compare)

想从一个小任务开始？可以复现一个窗口切换问题、补充一条测试，或在手机上验证配对流程。提交反馈时，请附上系统版本、复现步骤、预期结果和实际表现。请勿公开配对码、密钥或含私人信息的截图。

| 开发方向 | 从这里开始 |
| --- | --- |
| Windows 跨应用操作、截图和 OCR | [桌面驱动](src/handrail/drivers) · [原生画面助手](apps/desktop/vision) |
| Android 与 iOS 手机伴侣 | [移动端](apps/mobile) · [安装与配对说明](docs/MOBILE.md) |
| Go 网关和自托管中继 | [网关源码](services/realtime-gateway) · [跨端测试](tests/cross-device) |
| 控制台与审批交互 | [控制台源码](apps/console/src) |

## 开始之前

1. 阅读 [README.md](README.md)、[docs/architecture.md](docs/architecture.md)、[docs/security-model.md](docs/security-model.md) 与 [docs/roadmap.md](docs/roadmap.md)。
2. 对非小型改动（新动作、新驱动、审批/策略变化、新 Provider 协议、新依赖、桌面壳或打包方案）先开 Issue 对齐范围与设计；涉及安全边界的决策应补 ADR（`docs/adr/`）。
3. 安全漏洞不要开公开 Issue，请按 [SECURITY.md](SECURITY.md) 私密报告。
4. 参与即表示同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)；贡献代码按 [Apache-2.0](LICENSE) 授权。

## 协作协议：按时间划分参与档位

参与深度先说清，项目才不会因为互相等待而一拖再拖。档位按你能稳定投入的时间划分，**随时可以升档、降档或暂停**，在认领的 Issue 里说一声即可，不需要解释，也没有任何负担。时间是参考量级，不是考勤：某周忙就少做，认领的任务放回任务池即可。

| 档位 | 参考投入 | 适合做什么 | 预期与权利 |
| --- | --- | --- | --- |
| **轻度参与** | 每周约 2–4 小时 | 认领单个边界清晰的 Issue（测试补充、文档、真实设备/系统实测、红队样本等，见 [docs/roadmap.md 任务池](docs/roadmap.md#任务池适合轻度参与的待认领事项)） | 只走 PR，不承担值班、不被指派紧急任务；可以只做一个任务就停；对认领范围内的实现方式有发言权 |
| **常规参与** | 每周约 5–10 小时 | 认领一个模块或一条能力线（如某个驱动、控制台某区域、验证矩阵）持续推进 | 参与该模块的设计讨论与评审；预期对认领模块的后续缺陷跟进修复；可被邀请为仓库协作者（Write），但仍走 PR |
| **核心参与** | 长期稳定投入 | 路线图、安全语义、发布节奏等项目级决策 | 与维护者共同拍板方向；预期参与发布前回归与安全评审 |

共同约定（所有档位）：

- **认领方式**：在 Issue 下留言说明你想认领的范围和大致时间，维护者确认后开工，避免两人做同一件事。超过两周没有进展也没关系，留言说明即可，任务可释放回任务池。
- **PR 规矩**：所有改动走 PR，**不直接推 `main`**（有 Write 权限也一样）；PR 描述写清变更、实际运行的测试命令与结果、未覆盖项；使用 AI 工具协助的，在 PR 中声明（用了什么、人工核验了什么），声明本身不影响合并判断，隐瞒且未经核验才影响。
- **同步节奏**：每周一次、每人三行——这周做了什么、下周打算做什么、卡在哪里。发在当周的同步 Issue 或认领 Issue 下即可，不开会也行。轻度参与者可只在有进展的周同步。
- **分歧处理**：实现细节谁做谁定；涉及安全语义（硬性禁止、审批、停止、隐私遮罩等边界）的分歧由维护者拍板并记录理由（必要时补 ADR）；其余方向分歧先写清各自方案与证据，再由维护者决定，不无限期搁置。
- **退出无负担**：任何档位随时可以暂停或退出，留言一句即可；已合并的贡献与署名保留，未完成的认领释放回任务池，不追问原因。想回来时按当时的档位重新认领即可。

## 开发环境

请准备 Python 3.11+、Node.js 24 和 npm。开发网关还需要 Go 1.23+。先 Fork 仓库，再把下面的 `YOUR_NAME` 换成你的 GitHub 用户名。

```bash
git clone https://github.com/YOUR_NAME/openhandrail.git
cd openhandrail
git remote add upstream https://github.com/D-sp-wq/openhandrail.git
git switch -c feature/my-change

python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate

python -m pip install -e .
npm --prefix apps/console ci
npm --prefix apps/console run build
```

完成下方检查并提交改动后，运行 `git push -u origin HEAD`。打开自己的 Fork，点击 **Contribute → Open pull request**，确认目标是 `D-sp-wq/openhandrail` 的 `main` 分支。

不安装可编辑包时，可用 `PYTHONPATH=src` 运行 Python 模块（PowerShell：`$env:PYTHONPATH="src"; python -m handrail ...`）。

### 运行检查

```bash
# 开发期可选依赖（pytest、build、twine）；运行时仍零第三方依赖
python -m pip install -e ".[dev]"

# Python：pytest 与标准库 unittest 二选一，均不依赖真实密钥或网络
python -m pytest -q -rs
python -m unittest discover -s tests -v

# 前端单元测试与生产构建
npm --prefix apps/console test
npm --prefix apps/console run build

# 可选：Windows 真实凭据管理器集成测试（写入随机临时条目并删除；默认不运行）
# 仅建议在本机 Personal 测试环境显式启用
OPENHANDRAIL_TEST_OS_VAULT=1 python -m unittest tests.test_vault -v

# 可选：Windows 真实前台窗口 UIA 只读观察（需要交互式桌面；默认跳过）
OPENHANDRAIL_TEST_UIA=1 python -m pytest tests/test_windows_uia.py -q

# 可选：Windows 真实受控输入集成测试（自建原生窗口，向它真实键入/点击并在结束时关闭；需要交互式桌面；默认跳过）
OPENHANDRAIL_TEST_INPUT=1 python -m pytest tests/test_windows_input.py -q

# 可选：本地启动（仅回环）
handrail serve --port 8787
```

CI 会在 Ubuntu / Windows 上运行 Python 3.11 / 3.12 / 3.13 矩阵测试，在 macOS 上运行 Python 3.12 测试，并在 Ubuntu 上运行前端测试与构建。Python 步骤先执行 `python -m pip install -e ".[dev]"`，再依次运行 `python -m pytest -q -rs` 与 `python -m unittest discover -s tests -q`；需要交互式桌面的真实 UIA 观察测试、真实受控输入测试与真实凭据管理器测试默认跳过，不在共享 CI 上启用。提交 PR 前请确保这些检查通过。前端目前没有独立 lint 脚本，`npm run build` 包含 TypeScript 类型检查（`tsc --noEmit`）；Python 目前没有强制 lint 工具，`pyproject.toml` 中提供了 ruff 行宽配置供后续接入。

## 仓库结构

- `src/handrail/`：Python 控制面（`domain.py` 动作/数据模型、`safety.py` 策略、`runtime.py` 任务编排、`providers.py` 模型适配、`drivers/` 驱动、`server.py` 本地 API、`storage.py` SQLite、`vault.py` 凭据端口、`cli.py` 命令行）。
- `apps/console/`：React 19 + TypeScript + Tailwind CSS 4 控制台与 Vitest 测试；`dist/` 为构建产物，**不提交**。
- `tests/`：Python 测试。
- `docs/`：架构、安全模型、路线图、ADR 与截图。
- `.github/`：CI、Issue 表单与 PR 模板。

## 编码与安全约定

### 通用

- 保持改动小而聚焦，不顺手重排无关代码；不提交 `node_modules/`、`apps/console/dist/`、数据库文件、真实 API Key、`.env` 或用户数据。
- 文档与 UI 必须区分**已实现 / 仅模拟测试 / 未实现**。不要写“支持视觉”除非适配器、数据流、UI 与测试都支持；不要承诺成功率或速度。
- 新功能需要相应测试；修复缺陷请先写/指出可复现失败用例。
- 提交信息建议采用祈使句简述“做了什么与为什么”，一次提交一个主题。

### Python 控制面

- 当前 Python 运行时仅使用标准库（Windows 凭据管理器适配器通过 `ctypes` 调用系统 API）；新增运行时依赖需要先在 Issue/ADR 中说明必要性、许可证与安全影响。测试基于标准库 `unittest`，可用 `pytest` 运行；`pytest>=8` 只列在 `[project.optional-dependencies].dev`，不是运行时依赖。
- 面向用户的失败使用 `AppError` / `ProviderError` / `ApiError`，稳定错误码与安全消息；不把堆栈、密钥或上游原始响应体返回给客户端。
- 风险分类、审批、禁止规则一律在服务端 `SafetyPolicy` / `ControlPlane` 强制；不要把安全判断下放给模型或前端，不新增自动批准或绕过开关。
- 修改 `Action`、策略或审批必须补：字段类型/边界、硬性禁止与审批命中、审批哈希/一次性/TTL、审批后重新校验、停止/重启竞态、不泄露密钥相关测试。
- Provider 适配器必须声明真实能力，使用共享加固 HTTP 传输；只通过本地模拟服务测试的适配器不得标为 `live_validated`。
- 密钥默认只允许存在于进程内存；只有在用户显式 `remember_key=true` 且使用经过验证的 `CredentialVault` 实现（当前仅 `WindowsCredentialVault`）时才可交给系统凭据库；禁止写入 SQLite、日志、事件、导出或错误信息。无持久化后端时必须继续明确拒绝 `remember_key`，不得静默降级为明文文件或环境变量。新增平台适配器前先走 ADR 与对应系统实测。

### 前端控制台

- React 19 + TypeScript + Tailwind CSS 4；图标使用 `lucide-react` 具名导入，装饰图标 `aria-hidden="true"`，仅图标按钮提供 `aria-label`。
- 不把 API Key 写入 `localStorage` / `sessionStorage` / URL / 日志；保存后清空输入框并只显示 `has_api_key` 状态。
- 错误显示使用 API 的安全消息；能力与缺口用清晰中文展示，不隐瞒“未实现”。
- 交互组件测试使用 Testing Library/Vitest，优先按角色/标签查询，不依赖实现细节。

### 真实桌面驱动（后续）

当前阶段**不接受**直接开放真实桌面输入的 PR。请先提交设计 Issue/ADR，至少覆盖：目标平台与权限模型、观察与截图隐私、动作校验与验证、紧急停止延迟、Prompt Injection 风险、失败恢复、测试矩阵与支持边界。平台只读探针与 Windows UIA 只读观察的改进（更多真实应用实测矩阵、挂起/超时保护、更多只读属性）可以作为独立贡献方向，但不得新增控制模式或输入能力。

## Issue 与 PR 流程

1. 检查是否已有相同 Issue；使用仓库模板填写，日志/截图中先移除密钥与个人信息。
2. Fork 仓库并从 `main` 创建分支：`feat/...`、`fix/...`、`docs/...`、`test/...`。
3. 完成改动、测试与必要文档（架构/安全模型/ADR/路线图状态同步更新）。
4. 推送分支并开 PR，填写模板中的变更摘要、关联 Issue、执行的验证命令、安全影响与未覆盖项；界面变更请附截图（桌面与窄屏）。
5. 维护者会关注：正确性、安全边界、测试证据、文档诚实性、可维护性。评审意见可能需要追加提交；请保持讨论就事论事。

## 好的首次贡献

无需先成为安全专家：修正文档与错误提示、补本地模拟服务测试、改善键盘导航/读屏标签、为策略规则补红队样本、完善 Windows/macOS/Linux 只读能力探针都很有价值。方向表见 [docs/roadmap.md](docs/roadmap.md#适合贡献的方向)；在 Issue 中留言说明你想认领的范围即可。

## 发布与版本

版本号在 `pyproject.toml`、`src/handrail/__init__.py` 与 `apps/console/package.json` 保持语义一致（例如 Python PEP 440 `0.2.0a2` 对应 npm/GitHub `v0.2.0-alpha.2`）。每次发布在 `CHANGELOG.md` 记录新增、变更、安全、已知限制与验证范围。发布前需要维护者确认测试与构建证据；不得发布未经核验的能力声明。
