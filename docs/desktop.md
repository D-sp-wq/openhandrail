# 桌面胶囊预览

桌面版在系统托盘常驻，默认进入独立沙盒。输入「给团队发送消息：周报已更新」，按 Enter，在沙盒中查看审批卡。可以拒绝、批准一次或按 Esc 停止。演示模型不发真实消息。

| 操作 | 效果 |
| --- | --- |
| 拖动深绿色标题栏 | 移动置顶胶囊 |
| Windows Ctrl+Alt+Space、托盘图标或再次启动 | 唤起已有胶囊，保留未提交的草稿 |
| Enter、Shift+Enter | 分别提交和换行。中文输入法正在组词时不提交 |
| Esc | 优先取消录音或识别，其次停止当前任务，空闲时隐藏窗口 |
| 打断改口 | 立即请求停止，核对已执行进度后填写接下来要做的事。也可在停止后选「改口继续」 |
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

## 在 Windows 授权真实桌面

先从托盘退出旧实例。再次启动只会唤起已有胶囊，不能改变授权。以下命令二选一，按需删减别名。

```powershell
npm --prefix apps/desktop/shell start -- --desktop-apps=notepad,charmap,mspaint
& ".\dist\desktop\win-unpacked\OpenHandrail.exe" --desktop-apps=notepad,charmap,mspaint
```

启动对话框默认选择沙盒。确认「本次允许真实桌面」后，胶囊显示红色「真实桌面」标识及应用范围。仅在可信单用户环境使用，本机其它进程也可访问回环服务。目标文字、操作记录和审批会保存在同目录的 `controlled.db`。避免输入敏感信息。真实模式只使用本地指令，退出后授权失效。

| 模式 | 指令 | 操作 |
| --- | --- | --- |
| 只读定位 | 编辑区在哪里？ | 自动识别为指导。提交前可核对转换后的指令 |
| 只读定位 | 高亮坐标(0.5,0.5) | 在前台窗口客户区中心标记蓝框。横纵坐标均为 0 到 1 的相对值，左上角为原点，不触发点击 |
| 执行 | 请帮我先打开画图，再打开记事本，写下“会议记录” | 核对「识别为」提示，分别批准两次启动和一次输入。第二次启动及输入前按提示切回上一步的窗口 |
| 指导或演练 | 高亮“编辑区” | 打开一个空白记事本，提交后在 3 秒内切回记事本。蓝框标出唯一编辑区，鼠标可穿透。也可以用控件名或 AutomationId 替代「编辑区」 |
| 执行 | 在当前记事本输入“会议记录” | 3 秒内切回空白记事本。核对审批卡，选择「3 秒后批准这一次」，再切回同一文档。驱动会点击编辑区中心并键入文字 |
| 执行 | 打开记事本并输入“会议记录” | 先批准启动，再单独批准输入。系统若将启动请求转交给另一个进程，任务会停止。请检查已打开的窗口，再使用上一行指令 |
| 执行 | 打开画图、打开字符映射表 | 分别对应 mspaint 和 charmap，仅支持启动。每次输入一条指令 |

高亮限于主屏可见的已授权窗口。胶囊重新出现时避开蓝框，空间不足时等高亮消失再显示。切换前台、移动目标窗口或经过 5 秒后撤销。定位不触发点击、键入或截图。窗口内部滚动后请重新定位。若控件有歧义、前台发生变化或点击位置被遮挡，操作会停止。应用缺少文本回读能力时结果会标为未验证。

中文识别支持有限句式。未加引号时，「写下」后的全部文字都会作为输入正文，包括可能出现的「然后打开」。若输入后还要启动其它应用，请用中文引号明确标出正文范围。执行前核对本次转换结果，尤其留意语音识别的空格和标点。

## 打断后继续

1. 在执行或等审批时选「打断改口」。胶囊获得焦点时也可按 Esc 再选「改口继续」。处于其它应用时可用已注册的全局急停热键。
2. 若正在键入，先检查目标文档。发送计数按 UTF-16 单元统计，实际文字以文档为准。确认已核对后，用「在当前记事本输入“后续文字”」只填新增部分。已发生的操作不会撤销。
3. 输入或按住说话填写新目标，手动提交。服务保留已验证步骤，重新观察，生成新任务并逐次审批。旧任务保持停止。更换模型配置、其它任务介入、重启或现场无法确认时，请核对后另建任务。

执行中也可先输入新目标，按回车打断，确认草稿后再次提交。问「你刚才点了什么？」可展开当前任务的操作记录。等待审批时直接展开「操作记录」。

启用语音后，执行或等待审批期间按下「按住打断改口」即请求停止并取消审批倒计时。即使没有录到音，停止请求依然生效。松开后仅填入新草稿。单独说「停」「停止」「停一下」或「stop」保留旧草稿。没有后台持续监听。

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
python scripts/checksums.py generate --output dist/desktop/SHA256SUMS "dist/desktop/OpenHandrail-M5-0.4.0-beta.1-x64.exe"
python scripts/checksums.py verify dist/desktop/SHA256SUMS
```

`smoke` 需要交互式桌面，会短暂创建真实窗口和托盘并尝试注册热键。使用临时数据目录和沙盒任务，禁用语音。可设置 `HANDRAIL_SCREENSHOTS` 指向截图目录。测试通过应用事件模拟二次唤起，没有向其它应用注入键鼠。

Windows 的 `smoke` 还会用 Python 检查原生高亮区域、穿透标志、焦点及超时。要验证真实键入，可在交互式 Windows 终端设置 `$env:OPENHANDRAIL_TEST_INPUT="1"`，运行 `python -m pytest -q tests/test_capsule_actions.py`。此测试仅向自建且锁定进程和窗口的 Win32 测试控件发送字符。不同系统版本自带应用的兼容性仍需实测。

Windows x64 已验证源码和打包后的 EXE。NSIS 未签名，干净系统安装卸载、物理热键、真实语音、系统通知送达尚未实测。macOS DMG 和 Linux AppImage、deb 仅有构建配置。暂不提供自动更新。桌面渲染器禁止打开外部链接或下载，桌面版任务可在控制台查看，暂不支持文件导出。
