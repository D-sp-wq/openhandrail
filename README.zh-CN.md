<p align="center">
  <img src="brand/banner.svg" width="840" alt="云螭 · OpenHandrail 和桌宠小螭">
</p>

# 云螭 · OpenHandrail

[English](README.md) · **简体中文** · [桌宠指南](docs/mascot.md) · [升级与验证记录](docs/upgrade-report.zh-CN.md)

云螭 · OpenHandrail 是我们自己的桌面助手项目。说出或输入任务后，可以先看计划，跟着屏幕提示自己操作，也可以让助手直接执行。桌宠小螭会用姿态提示任务进展。

**只想看看小螭？** 在本地用浏览器打开 [brand/xiaochi.html](brand/xiaochi.html)，即可切换 14 种姿态。无需安装、联网或提供密钥。

![小螭的部分动作](docs/images/xiaochi-poses.png)

## 第一次使用

1. 从[下载](#下载)一节安装 Windows 安装包，或按下方说明自行构建。
2. 单击小螭或按 **Alt + 空格** 打开面板。先在模型设置中选用演示模式，熟悉任务流程。快捷键冲突时，可在设置中修改。
3. 准备一个没有私人信息的测试窗口。实际执行需要完整的代理运行环境，以及同时支持图像输入和工具调用的模型。可使用本机 Ollama、LM Studio，或者配置兼容服务的地址与模型 ID。使用国内服务时，请逐一核对模型能力、费用和数据处理方式。
4. 先用模拟运行查看计划。模拟运行不会代你点击或键入，但仍可能读取屏幕、请求模型。云端服务可能收到任务文本、屏幕内容或语音并产生费用。
5. 任务默认以**完全访问**运行：不限制应用范围，不弹出确认，代码不做额外限制。仍可先选**模拟运行**或**指引模式**预览助手准备怎么做。如果选择本机 Ollama 模型且服务未启动，OpenHandrail 会自动拉起本地 Ollama。

**紧急停止请连按两次 Esc。** 也可从托盘暂停或恢复。移动鼠标或使用键盘不会让任务暂停。桌宠保持静音，麦克风和语音回复需在设置中单独管理。

## 下载

[下载 Windows 安装包](https://github.com/D-sp-wq/openhandrail/releases/latest/download/OpenHandrail_0.3.4_x64-setup.exe)（v0.3.4，x64，约 107 MB），内含应用与代理运行时，装完即用，无需源码目录。

安装包未签名：SmartScreen 首次运行会警告，请点「更多信息 → 仍要运行」。应用内自动与手动更新检查均已停用，新版本请到 [Releases 页面](https://github.com/D-sp-wq/openhandrail/releases)获取。

### 校验下载

在安装包所在目录执行以下命令，预期 SHA256 见 Release 附带的 `SHA256SUMS.txt` 及下文。

| 系统 | 命令 |
| --- | --- |
| Windows PowerShell | `Get-FileHash OpenHandrail_0.3.4_x64-setup.exe -Algorithm SHA256` |
| Linux / macOS | `sha256sum OpenHandrail_0.3.4_x64-setup.exe` |

```
9917f405f725352743033e1d05ac8c6a0d330a0d33d945c5d83dc0d1b6af9407  OpenHandrail_0.3.4_x64-setup.exe
```

上游仓库的 [SHA256SUMS](https://github.com/openhandrail/openhandrail/releases/latest/download/SHA256SUMS) 只适用于对应的上游发行版，不要用它校验云螭构建。

## 本地构建

Windows 环境建议使用 Node.js 24、npm、Rust MSVC 工具链、Windows SDK、WebView2 和 .NET Framework 4.8。完整代理环境另需 Git、uv 和 Python 3.12。请先阅读安装脚本，它会下载依赖并为固定版本的 computer-use 应用补丁。

```powershell
npm ci
npm run typecheck
npm test
npm run build
# 实际执行任务前安装代理环境
.\scripts\setup-agent.ps1
npm run tauri -- build --no-bundle --ci
```

产物 `src-tauri\target\release\OpenHandrail.exe` 供当前源码目录使用，不能作为独立安装包分发。要用临时配置试用演示流程，请先关闭已运行的实例，再在新 PowerShell 窗口里执行以下命令。关闭窗口后环境变量即失效。

```powershell
$env:OPENHANDRAIL_HOME = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
$env:OPENHANDRAIL_FAKE = '1'
.\src-tauri\target\release\OpenHandrail.exe
```

## 数据和兼容性

Windows 默认配置为 `%APPDATA%\org.openhandrail.desktop\settings.json`。开发用的 `OPENHANDRAIL_HOME` 可重定向配置和数据目录。项目已全部统一为 OpenHandrail 自有标识：应用标识与凭据服务名 `org.openhandrail.desktop`、Python 包 `openhandrail_bridge`、`OPENHANDRAIL_*` 环境变量、安装目录 `%LOCALAPPDATA%\Programs\OpenHandrail` 和 `openhandrail-screen-stream` 辅助程序。旧配置在启动时会自动迁移为完全访问，旧的语音费用账本会在部署时复制到新数据目录。请勿提交密钥、个人配置或运行记录。

## 源码导航

| 路径 | 职责 |
| --- | --- |
| `src/` | TypeScript、原生 DOM、CSS、Vite，包含面板、设置和任务确认 |
| `src-tauri/` | Tauri 2、Rust，管理窗口、托盘、快捷键和代理进程 |
| `bridge/openhandrail_bridge/` | Python、openJiuwen，处理任务、授权、输入、屏幕和 MCP |
| `brand/`、`src/mascot/` | 品牌图形、离线预览、桌宠造型和状态 |
| `protocol/`、`tests/`、`scripts/` | 协议样例、前端测试、构建和环境脚本 |

更多内容见[架构](docs/architecture.md)、[隐私说明](docs/privacy.md)和[贡献指南](CONTRIBUTING.md)。
