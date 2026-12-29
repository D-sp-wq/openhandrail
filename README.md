<p align="center">
  <img src="brand/banner.svg" width="840" alt="OpenHandrail. Command your desktop as fast as you can say it.">
</p>

# OpenHandrail

**English** · [简体中文](README.zh-CN.md)

**OpenHandrail is a desktop computer-use agent for Windows, macOS and Linux.** Say or type a task and the
agent looks at your screen, then clicks and types through your apps to finish it. It works with any
vision + tool-calling model — a cloud provider, a local Ollama or LM Studio server — and MCP clients such as
Claude Code, Codex or Cursor can drive it too.

The agent runs through a hard safety layer: risky steps ask first, **Esc twice** stops any task, touching the
mouse or keyboard pauses it, and **Private mode** keeps chosen apps off limits.

## Quick start (Windows)

1. Launch **OpenHandrail** from the Desktop or the Start menu (the installed binary lives in
   `%LOCALAPPDATA%\openSkydive\openskydive.exe`; the folder keeps its internal name for update compatibility).
2. Press **Alt + Space** to open the command panel. Type or speak a task and press **Run**.
3. Pick what runs your tasks in the tray menu under **Setup and keys…**:

   | Provider | Suggested model | Key |
   | --- | --- | --- |
   | OpenRouter | `qwen/qwen4-35b-a3b` | OpenRouter API key |
   | OpenAI | `gpt-6.1-terra` | OpenAI API key |
   | Ollama | `qwen3.5:9b` (`ollama pull qwen3.5:9b`) | none |
   | LM Studio / other server | the exact model ID your server exposes | only if needed |

   The model must accept images and call tools. **Demo** in the setup window plays a scripted task without a
   model call, which is handy for checking the overlay.
4. Run `--doctor --json` on the installed exe to self-check the runtime:

   ```powershell
   & "$env:LOCALAPPDATA\openSkydive\openskydive.exe" --doctor --json
   ```

   `healthy: true` means the panel and agent runtime are ready. The optional fast local model is only reported
   as a warning when PyTorch/GPU are absent and does not block tasks.

## Try it safely

- Use a test window without private data; cloud models can receive screen content and charge for requests.
- **Dry run** previews the steps without clicking or typing.
- **Esc twice** stops a task; the tray menu pauses or resumes.

## What is in this repository

| Path | Contents |
| --- | --- |
| `src/` | Overlay UI — React + TypeScript + Vite (glass panel, settings, voice, onboarding) |
| `src-tauri/` | Desktop shell — Tauri v2 (Rust) window, tray, shortcuts, updater, sidecar supervision |
| `bridge/openskydive_bridge/` | Python agent bridge (screen capture, input driver, gate/pause safety, MCP) |
| `protocol/` | Event fixtures shared between UI, shell and bridge |
| `tests/` | Vitest suite (87 files, 2863 tests) |
| `docs/` | Technical guides carried over from the upstream codebase |
| `scripts/` | Build, packaging and agent-runtime setup scripts |
| `brand/`, `assets/` | Logos, banners and documentation images |

Internal identifiers (`openskydive_bridge`, `OPENSKYDIVE_*` env vars, the `openskydive.exe` binary name and the
`dev.thinkflowlab.openskydive` data folder) are kept on purpose so the app, its updater and existing settings
stay compatible. User-visible branding is **OpenHandrail**.

## Configuration and data

| Item | Location |
| --- | --- |
| Settings | `%APPDATA%\dev.thinkflowlab.openskydive\settings.json` |
| Run logs | `%APPDATA%\dev.thinkflowlab.openskydive\runs\*.jsonl` |
| Installed app | `%LOCALAPPDATA%\openSkydive\` |
| Desktop / Start menu shortcuts | `OpenHandrail.lnk` |

Useful settings keys: `uiLanguage` (`en` / `zh-CN`), `model.provider` + `model.model`, `mode`, `privateMode`,
`confirmRisky`, `shortcuts`.

## Development

Requirements: Node.js 20+, npm. Rebuilding the desktop shell additionally needs the Rust toolchain, MSVC Build
Tools (C++ workload + Windows SDK), WebView2 (bundled with Windows 11) and .NET Framework 4.8.

```powershell
npm ci               # install frontend dependencies
npm run typecheck    # tsc --noEmit
npm test             # vitest run
npm run build        # typecheck + vite build into dist/
npm run tauri build  # rebuild the desktop exe/installer (needs Rust + MSVC)
```

For the full Python agent runtime in a source checkout, run `scripts/setup-agent.ps1` once; the Windows
installer already bundles a ready bridge under `%LOCALAPPDATA%\openSkydive\bridge`.

See [docs/building.md](docs/building.md) for packaging details and `AGENTS.md` / `CONTRIBUTING.md` for
contribution rules. The safety layer (`gate.py`, `arbiter.py`, `hands_off.py`, `scope.py`) must not be
weakened.
