# 桌面胶囊预览

桌面版在系统托盘常驻。启动后输入「给团队发送消息：周报已更新」，按 Enter，在沙盒中查看审批卡。可以拒绝、批准一次或按 Esc 停止。演示模型不发真实消息。桌面版固定使用沙盒，真实桌面输入仍需从 CLI 单独启用。

| 操作 | 效果 |
| --- | --- |
| 拖动深绿色标题栏 | 移动置顶胶囊 |
| Windows Ctrl+Alt+Space、托盘图标或再次启动 | 唤起已有胶囊，保留未提交的草稿 |
| Enter、Shift+Enter | 分别提交和换行。中文输入法正在组词时不提交 |
| Esc | 优先取消录音或识别，其次停止当前任务，空闲时隐藏窗口 |
| Windows Ctrl+Alt+Shift+Escape | 停止此桌面服务中的所有活动任务，须热键注册成功 |
| 右上角的控制台按钮 | 打开完整控制台，查看历史、模型配置和环境信息 |
| 关闭窗口 | 胶囊隐藏，后台任务仍在继续 |
| 托盘菜单「退出并停止任务」 | 关闭窗口，停止任务与本地服务，释放热键 |

桌面服务使用独立数据目录。Windows 默认位于 `%APPDATA%\OpenHandrail\control\desktop.db`。与 `handrail serve` 同时运行时，先注册成功的实例占用同一组全局热键。看到「托盘唤起」可通过托盘操作，并在控制台查看注册状态。关闭其它实例后重新启动桌面版即可重新注册。

## 从仓库根目录启动

需要 Python 3.11+ 和 Node.js 24。首次运行会拉取 Electron 运行时。源码模式可以用 `HANDRAIL_PYTHON` 指定本机 Python 可执行文件。

```powershell
npm --prefix apps/console ci
npm --prefix apps/console run build
npm --prefix apps/desktop/shell ci
npm --prefix apps/desktop/shell start
```

## 可选的按住说话

先按[离线语音说明](privacy-voice-dom.md)在运行服务的 Python 环境安装 Vosk 并准备本地模型。设置模型路径启用按钮。Windows 上额外设置 PTT 开关可用 Ctrl+Alt+V 全局唤起并按住说话。第一次允许麦克风后重新按住，松开后核对草稿再自行提交。快捷键未注册时仍能用按钮。

```powershell
$env:OPENHANDRAIL_DESKTOP_VOICE_MODEL = "D:\models\vosk-model-small-cn-0.22"
$env:OPENHANDRAIL_DESKTOP_LANGUAGE = "zh-CN"
$env:OPENHANDRAIL_DESKTOP_PTT = "1"
npm --prefix apps/desktop/shell start
```

默认安装包不含 Vosk 绑定或模型。若自行构建含绑定的版本，先在构建环境安装 Vosk，设置 `OPENHANDRAIL_BUILD_VOSK=1`，并核对分发许可。模型仍需外部提供。

## 构建和验证

```powershell
python -m pip install pyinstaller
npm --prefix apps/desktop/shell test
npm --prefix apps/desktop/shell run smoke
npm --prefix apps/desktop/shell run package -- --win --x64
$env:HANDRAIL_TEST_BINARY = (Resolve-Path "dist/desktop/win-unpacked/OpenHandrail.exe").Path
npm --prefix apps/desktop/shell run smoke
python scripts/checksums.py generate --output dist/desktop/SHA256SUMS "dist/desktop/OpenHandrail Setup 0.4.0-beta.1.exe"
python scripts/checksums.py verify dist/desktop/SHA256SUMS
```

`smoke` 需要交互式桌面，会短暂创建真实窗口和托盘并尝试注册热键。使用临时数据目录和沙盒任务，禁用语音。可设置 `HANDRAIL_SCREENSHOTS` 指向截图目录。测试通过应用事件模拟二次唤起，没有向其它应用注入键鼠。

Windows x64 已验证源码和打包后的 EXE。NSIS 未签名，干净系统安装卸载、物理热键、真实语音、系统通知送达尚未实测。macOS DMG 和 Linux AppImage、deb 仅有构建配置。暂不提供自动更新和点击穿透。桌面渲染器禁止打开外部链接或下载，桌面版任务可在控制台查看，暂不支持文件导出。
