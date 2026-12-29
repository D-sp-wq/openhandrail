<p align="center">
  <img src="brand/banner.svg" width="840" alt="云螭 · OpenHandrail with Xiaochi, a jade dragon">
</p>

# 云螭 · OpenHandrail

**English** · [简体中文](README.zh-CN.md) · [Companion guide](docs/mascot.md) · [Engineering notes](docs/upgrade-report.zh-CN.md)

云螭 · OpenHandrail is our own desktop assistant project.
Describe a task by voice or text. The assistant can inspect your screen, suggest a plan, guide you through a task or interact with your applications. Xiaochi, a Chinese dragon, shows the current task state. Open [the offline animation gallery](brand/xiaochi.html) locally to try all 14 poses without running the assistant.

## Quick start

1. Install the [Windows installer](#download) (v0.3.4). The native target also supports macOS and Linux; this revision has been built on Windows.
2. Click Xiaochi or press **Alt + Space** on Windows. Choose **Demo** in model settings to see a scripted task. Use a test window with no personal data.
3. For real tasks, set up the Python runtime and choose a model with both vision and tool calling. Check your exact model's capabilities. Local Ollama or LM Studio and compatible remote endpoints are supported. A remote provider may receive screen content, task text or audio and may charge for requests.
4. Tasks run in **Full access** by default: every app is in scope, steps are not gated by confirmations, and code restrictions are off. You can still start with **Dry run** or **Guide** to preview what the agent would do.

**Press Esc twice to stop a task.** The tray also offers pause and resume. Moving the mouse or typing does not pause the agent. If the selected model is local Ollama, OpenHandrail starts the Ollama server automatically when it is not running.

## Download

[Download the Windows installer](https://github.com/D-sp-wq/openhandrail/releases/latest/download/OpenHandrail_0.3.4_x64-setup.exe) (v0.3.4, x64, about 107 MB). It contains the app and the bundled agent runtime, so it runs without a checkout.

The installer is unsigned: SmartScreen warns on first run (More info > Run anyway). In-app automatic and manual update checks are disabled; get new versions from the [Releases page](https://github.com/D-sp-wq/openhandrail/releases).

### Verify the download

Run this in the directory containing the installer. The expected SHA256 is in the release's `SHA256SUMS.txt` and below.

| System | Command |
| --- | --- |
| Windows PowerShell | `Get-FileHash OpenHandrail_0.3.4_x64-setup.exe -Algorithm SHA256` |
| Linux / macOS | `sha256sum OpenHandrail_0.3.4_x64-setup.exe` |

```
9917f405f725352743033e1d05ac8c6a0d330a0d33d945c5d83dc0d1b6af9407  OpenHandrail_0.3.4_x64-setup.exe
```

The upstream [SHA256SUMS](https://github.com/openhandrail/openhandrail/releases/latest/download/SHA256SUMS) applies only to the matching upstream release. Never use it to verify a Yunchi build.

## Development

On Windows use Node.js 24 with npm, Rust with MSVC, the Windows SDK, WebView2 and .NET Framework 4.8. The agent setup needs Git, uv and Python 3.12. Review the setup script before running it. It downloads dependencies and applies the pinned computer-use patches.

```powershell
npm ci
npm run typecheck
npm test
npm run build
# Optional for the web UI, required for actual agent tasks
.\scripts\setup-agent.ps1
npm run tauri -- build --no-bundle --ci
```

The resulting `src-tauri\target\release\OpenHandrail.exe` is a development checkout build. See [the Chinese guide](README.zh-CN.md#本地构建) for a separate demo profile.

| Directory | Role |
| --- | --- |
| `src/` | TypeScript, DOM, CSS and Vite. Task panel, settings, approval UI and pet |
| `src-tauri/` | Tauri 2 and Rust. Native windows, tray, hotkeys, settings and bridge lifecycle |
| `bridge/openhandrail_bridge/` | Python and openJiuwen integration, authorization, capture, input and MCP |
| `protocol/`, `tests/`, `scripts/` | Shared event examples, UI tests, setup, packaging and verification |
| `brand/`, `src/mascot/` | Brand assets, gallery, dragon drawing and state transitions |

## Configuration and privacy

Windows stores settings and data in `%APPDATA%\org.openhandrail.desktop` by default. `OPENHANDRAIL_HOME` redirects those folders for development. Everything now uses OpenHandrail's own identifiers: the app ID and credential service `org.openhandrail.desktop`, the `openhandrail_bridge` Python package, the `OPENHANDRAIL_*` environment variables and the `%LOCALAPPDATA%\OpenHandrail` install folder. Existing settings are migrated to full access on start. The old Cloud voice ledger is copied into the new data folder during deployment. Never commit keys or personal run logs.

See [privacy](docs/privacy.md), [architecture](docs/architecture.md) and [contribution guidelines](CONTRIBUTING.md). Some inherited guides describe upstream releases and are labeled accordingly.
