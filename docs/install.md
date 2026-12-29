[← 云螭 · OpenHandrail](../README.md) · [All guides](README.md)

# Install, update and run from source

Build **云螭 · OpenHandrail** with the [Windows quick start](../README.md#development).
This checkout has no signed installer or configured update service.
Keep operating system protections enabled. Do not install a package whose origin you cannot verify.

## Updates

This fork disables manual checks, background polls and installation through the upstream updater.
A maintainer needs to configure a release source and verify its signing key before enabling the channel.
Older upstream packages have different installation paths and do not contain Xiaochi.

## Run from source (upstream reference)

For all platforms, use a recent Node.js 22 release (22.12 or later in the 22.x line) to match CI.

### macOS

```bash
git clone https://github.com/openhandrail/openhandrail && cd OpenHandrail
scripts/start.sh
```

The first run sets everything up (a few minutes, once). Then a window asks for the two things the agent needs,
and skips any you already have:

1. **Permissions.** Accessibility and Screen Recording. The window opens System Settings at the right place;
   turn on **Jiuwen CUA**, the helper OpenHandrail sees and clicks through. The window moves on by itself once
   each permission is on.
2. **A model.** Pick any [provider](models.md), enter a model ID and paste its key, which goes to the system keychain. With a [ChatGPT plan](chatgpt-plan.md), sign in instead.
   OpenRouter with `qwen/qwen4-35b-a3b` is filled in. The window skips this step when that provider's key is
   already in your shell profile, such as `OPENROUTER_API_KEY`.

Open that window again any time from the menu bar: **Permissions and key…**

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org) and the
Command Line Tools (`xcode-select --install`). `start.sh` says which one is missing.

On Windows and Linux the window opens once, even when a key is already found, and again whenever the model has none:

1. **A model.** The list says which providers have a key, and whether it comes from an environment variable or was saved
   in the app. Paste a key to replace a saved one. A variable wins over a saved key: change it there and choose
   **Check again**, with no restart. After removing a variable, restart OpenHandrail.
2. **How you talk** (Windows only). Dictation, [Cloud voice](live-voice.md) or Streaming. With a Gemini key saved in the app, Gemini is
   picked already, and it listens when you open the bar once its speech models are downloaded.
3. **How it works.** The shortcut, how to pause and stop the agent, and when it asks.

Open it again from the tray icon: **Setup and keys…**

Without a key, `scripts/start.sh --demo` plays a scripted agent. It needs no key and clicks nothing.

### Windows

You need Windows 10 version 2004 (build 19041) or later, x64, with .NET Framework 4.8 (the agent's Windows driver is compiled with its C# compiler),
[uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org), Git and the Visual
Studio C++ Build Tools. In PowerShell:

```powershell
git clone https://github.com/openhandrail/openhandrail; cd OpenHandrail
Set-ExecutionPolicy -Scope Process Bypass -Force
scripts\build-exe.ps1 -Install
```

`build-exe.ps1 -Install` builds the agent and the setup `.exe`, then installs it for the current user.
If you already run the bridge from a source checkout, run `scripts\setup-agent.ps1` again after this driver
upgrade to rebuild the Windows helper.
`Set-ExecutionPolicy -Scope Process Bypass -Force` lets this PowerShell window run the script. SmartScreen warns
on first run because the installer is unsigned. Choose More info → Run anyway. [Smart App Control](#smart-app-control-on-windows)
may also block an app you build yourself, because it is unsigned.

- **ARM64.** Windows on ARM is not supported: the app and its driver are built for x64 only.
- **Blur.** The blur behind the bar needs Windows 11. On Windows 10 the bar has a plain dark background.
- **Windows N and Windows Server.** They do not have the Windows component that OpenHandrail records your voice with
  (Voice Capture DSP). On Windows N, install the Media Feature Pack in Settings → Optional features.

### Linux

OpenHandrail needs an X11 session. On Wayland the agent can read apps, but it can't take screenshots, click or
type. `start.sh` warns when the session is Wayland. Pick an X11 session, such as "GNOME on Xorg" or
"Plasma (X11)", at the login screen.

You need [uv](https://docs.astral.sh/uv/), [Rust](https://rustup.rs), [Node.js](https://nodejs.org), Git and the
packages in `scripts/linux-packages.txt`. On Debian or Ubuntu:

```bash
git clone https://github.com/openhandrail/openhandrail && cd OpenHandrail
sudo apt install $(cat scripts/linux-packages.txt)
scripts/start.sh
```

The window that opens asks only for a model key. The overlay, voice and Guide mode differ a little on Linux: see
[OpenHandrail on Linux](linux.md).
