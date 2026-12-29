<p align="center">
  <img src="brand/banner.svg" width="840" alt="OpenHandrail. 话音刚落，桌面就动。">
</p>

# OpenHandrail

[English](README.md) · **简体中文**

**OpenHandrail 是一款面向 Windows、macOS 和 Linux 的桌面电脑操作智能体。** 说出或输入一个任务，它会查看屏幕，并在你的应用里点击、打字完成任务。支持任意具备视觉与工具调用能力的模型——云端服务商、本地 Ollama 或 LM Studio，也可以被 Claude Code、Codex、Cursor 等 MCP 客户端驱动。

安全层始终生效：高风险操作先征求确认，**连按两次 Esc** 立即停止任务，触碰鼠标或键盘会自动暂停，**隐私模式** 可屏蔽指定应用。

## 快速开始（Windows）

1. 从桌面或开始菜单启动 **OpenHandrail**（实际安装目录为 `%LOCALAPPDATA%\openSkydive\openskydive.exe`，目录名保留内部标识以兼容更新与既有配置）。
2. 按 **Alt + Space** 打开命令面板，输入或说出任务后点 **Run**。
3. 在托盘菜单 **Setup and keys…** 里选择运行任务的模型：

   | 提供方 | 推荐模型 | 密钥 |
   | --- | --- | --- |
   | OpenRouter | `qwen/qwen4-35b-a3b` | OpenRouter API Key |
   | OpenAI | `gpt-6.1-terra` | OpenAI API Key |
   | Ollama | `qwen3.5:9b`（先执行 `ollama pull qwen3.5:9b`） | 无需 |
   | LM Studio / 其他服务 | 填写服务端真实模型 ID | 需要时填写 |

   模型必须支持图片输入和工具调用。首次设置窗口中的 **Demo** 无需模型即可播放一段脚本任务，适合先验证浮层是否正常。
4. 用安装目录下的可执行文件自检：

   ```powershell
   & "$env:LOCALAPPDATA\openSkydive\openskydive.exe" --doctor --json
   ```

   返回 `healthy: true` 表示面板与智能体运行时已就绪。未安装 PyTorch/GPU 时只会对可选本地加速模型给出 `warn`，不影响正常任务。

## 安全试用

- 请在无隐私数据的测试窗口中使用；云端模型可能收到屏幕内容并按请求计费。
- **Dry run** 仅预览步骤，不实际点击或输入。
- **连按两次 Esc** 停止任务；托盘菜单可暂停/恢复。
- 模型、权限与语音设置都在托盘的 **Setup and keys…** 中维护。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `src/` | 浮层界面——React + TypeScript + Vite（毛玻璃面板、设置、语音、引导） |
| `src-tauri/` | 桌面外壳——Tauri v2（Rust）：窗口、托盘、快捷键、更新、桥接进程托管 |
| `bridge/openskydive_bridge/` | Python 智能体桥接（截屏、输入驱动、门控/暂停安全层、MCP） |
| `protocol/` | 界面、外壳与桥接之间共享的事件夹具 |
| `tests/` | Vitest 测试套件（87 个文件，2863 个用例） |
| `docs/` | 随上游代码库保留的技术文档 |
| `scripts/` | 构建、打包与智能体运行时安装脚本 |
| `brand/`、`assets/` | 标志、横幅与文档图片 |

内部标识（`openskydive_bridge`、`OPENSKYDIVE_*` 环境变量、`openskydive.exe` 文件名、`dev.thinkflowlab.openskydive` 数据目录）有意保留，以保证应用、更新器和已有设置兼容；所有用户可见品牌均为 **OpenHandrail**。

## 配置与数据位置

| 项目 | 位置 |
| --- | --- |
| 设置文件 | `%APPDATA%\dev.thinkflowlab.openskydive\settings.json` |
| 运行日志 | `%APPDATA%\dev.thinkflowlab.openskydive\runs\*.jsonl` |
| 已安装程序 | `%LOCALAPPDATA%\openSkydive\` |
| 桌面 / 开始菜单快捷方式 | `OpenHandrail.lnk` |

常用设置项：`uiLanguage`（`en` / `zh-CN`）、`model.provider` + `model.model`、`mode`、`privateMode`、`confirmRisky`、`shortcuts`。

## 开发与构建

依赖：Node.js 20+、npm。重新构建桌面外壳还需要 Rust 工具链、MSVC Build Tools（C++ 工作负载 + Windows SDK）、WebView2（Windows 11 自带）以及 .NET Framework 4.8。

```powershell
npm ci               # 安装前端依赖
npm run typecheck    # tsc --noEmit
npm test             # vitest run
npm run build        # 类型检查 + Vite 构建，产物在 dist/
npm run tauri build  # 重新构建桌面 exe/安装包（需要 Rust + MSVC）
```

在源码仓库中使用完整 Python 智能体运行时，需先执行一次 `scripts/setup-agent.ps1`；Windows 安装版已在 `%LOCALAPPDATA%\openSkydive\bridge` 内置可用桥接。

打包细节见 [docs/building.md](docs/building.md)，贡献规范见 `AGENTS.md` 与 `CONTRIBUTING.md`。请勿削弱安全层（`gate.py`、`arbiter.py`、`hands_off.py`、`scope.py`）。
