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

启动对话框默认选择沙盒。确认「本次允许真实桌面」后，胶囊显示红色「真实桌面」标识及应用范围。仅在可信单用户环境使用，本机其它进程也可访问回环服务。目标文字、操作记录和审批会保存在同目录的 `controlled.db`。避免输入敏感信息。真实模式默认使用本地指令，退出后授权失效。

### 本地指令（不截图）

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

### 绑定其它已打开的窗口

先打开一个不含敏感信息的测试窗口。在 PowerShell 核对目标进程和十进制窗口句柄后，给它起一个别名。下面的 `editor` 只代表这一个窗口。

```powershell
Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object Id, ProcessName, MainWindowHandle
$target = Get-Process -Id (Read-Host "目标进程 Id")
& ".\dist\desktop\win-unpacked\OpenHandrail.exe" "--desktop-window=editor=$($target.MainWindowHandle.ToInt64())"
```

可重复指定 `--desktop-window`，也可与 `--desktop-apps`、`--desktop-vision` 合用。别名以小写字母开头，其余可用小写字母、数字、下划线或连字符，总长不超过 32 个字符，不得占用内置别名。窗口关闭后需退出胶囊并重新绑定。此入口不接受可执行文件路径。

在「执行」模式试用「打开editor并输入“会议记录”」或「打开editor并点击“确定”」。前一步切换到已绑定窗口，后一步另行审批。目标需有唯一可用的编辑区或同名按钮。多个输入框可用「打开editor并向“标题”输入“会议记录”」指定控件名称或 AutomationId。仅支持单行文字。请先确认按钮用途。

### 让视觉模型规划下一步

从托盘退出后启动。源码运行前需在 Windows 构建截图助手，打包版已包含该组件。

```powershell
python apps/desktop/vision/build.py
npm --prefix apps/desktop/shell start -- --desktop-apps=notepad --desktop-vision
# 或直接运行已解压的桌面版
& ".\dist\desktop\win-unpacked\OpenHandrail.exe" --desktop-apps=notepad --desktop-vision
```

1. 依次选择「本次允许真实桌面」和「本次允许视觉规划」。拒绝第二项仍可用本地指令。
2. 在完整控制台配置支持图片的模型。可用 OpenAI、Anthropic、Gemini 或 OpenAI 兼容接口。所选模型本身需能读图并按规划协议返回结构化结果。回到胶囊，在模型列表选择「视觉」项。
3. 先在主屏打开空白记事本。选择「指导」，输入「我想写点东西，应该从哪里开始？」。确认服务地址、模型和目标，点击「仅本次允许发送」，在 3 秒内切回目标窗口。指导和演练只标注目标。
4. 选择「执行」，试试「在空白编辑区写上会议记录」。再次确认发送。核对审批卡上的画面、蓝框或蓝点、动作和文字，批准后在倒计时内切回原窗口。画面或目标变化会停止操作。无法回读效果时，需自行确认结果。

视觉规划默认使用单步模式，一次只处理当前已授权前台窗口中的一个目标。支持定位、按钮点击、窗口内坐标点击，以及向记事本或绑定窗口的可编辑控件输入单行文字。无可用画面、有密码字段、控件信息不完整或计划越界时会停止。动态页面、闪动光标或弹窗也可能导致复核失败。

**点「仅本次允许发送」后，模型会在动作审批前收到目标、窗口截图和控件信息。** 改口需再次确认。停止或拒绝动作无法撤回已发送的数据。截图只在本机内存中临时保留，审批后复核画面不会再次发给模型。模型服务可能另有数据保留策略。详见 [ADR 0022](adr/0022-capsule-visual-planning.md)。

### 连续视觉规划

仅在 Windows 真实桌面的「执行」模式下可选。先按上节启用视觉模型。首次试用可准备两个不含敏感信息的空白编辑窗口，按[窗口绑定说明](#绑定其它已打开的窗口)核对各自的十进制句柄。从托盘退出旧实例，再运行以下命令。

```powershell
$first = Read-Host "第一个窗口的 MainWindowHandle"
$second = Read-Host "第二个窗口的 MainWindowHandle"
npm --prefix apps/desktop/shell start -- "--desktop-window=first=$first" "--desktop-window=second=$second" --desktop-vision
```

1. 选择视觉模型和「执行」，勾选「连续视觉规划」。选择 `first` 和 `second`。只在单个应用内操作时，选中起始窗口即可。
2. 输入「在 first 的空白编辑区输入“项目计划”，然后切换到 second，输入“下次会议”」。按 Enter 核对模型、服务地址和应用范围。点「仅本任务允许连续发送」，在 3 秒内切回 `first`。
3. 每次审批都核对截图和建议动作。批准后在倒计时内切回截图中的窗口。**切换应用时，预览展示切换前的窗口。** 核对目标别名，先切回来源窗口，让胶囊完成切换。后续输入需在新窗口的预览中单独批准。
4. 查看「连续规划」轮次、自动重新规划次数和操作记录。要结束任务，点「停止」。改口时需重新确认发送范围，可保留或缩小原范围。要增加应用，请另建任务。

**一次确认会授权本任务最多 8 次图像请求。** 每轮发送当前授权窗口的截图、控件信息、任务目标、应用别名和进度，可能包括上一步刚写入的内容。后续请求不再逐次询问是否发送。每个实际动作仍需单独批准。指导和演练保持单步。

| 操作 | 继续下一步所需的证据 |
| --- | --- |
| 切换窗口或启动授权应用 | 前台窗口身份与批准的目标一致 |
| 输入文字 | 通过 Windows UI Automation 回读到原文字末尾追加了指定内容。应用不支持回读时，请自行核对已写入的内容 |
| 点击控件或坐标 | 同一窗口中，审批卡指定的控件按名称和角色唯一出现或消失。首次未观察到变化时，等 250 毫秒再读一次控件，不再点击。这只能验证界面变化，无法证明业务操作成功 |

当模型找不到目标、计划格式有误、服务暂时不可用，或执行前同一窗口的画面变化时，胶囊可重新观察并请求新计划。每个任务最多自动重新规划 **2 次**，计入上述 8 轮。原审批失效，新动作需另行批准。

窗口身份改变、授权失效或审批被拒时，任务停止。结果不明时，胶囊不会自动重做已派发的动作。最后一次点击若未指定预期变化，效果会标为未验证。请先检查应用状态，尤其留意已输入的部分文字。详见 [ADR 0024](adr/0024-continuous-vision.md)。

## 打断后继续

1. 在执行或等审批时选「打断改口」。胶囊获得焦点时也可按 Esc 再选「改口继续」。处于其它应用时可用已注册的全局急停热键。
2. 若正在键入，先检查目标文档。发送计数按 UTF-16 单元统计，实际文字以文档为准。使用本地记事本指令时，确认已核对后，用「在当前记事本输入“后续文字”」只填新增部分。视觉任务若已派发输入且结果不明，请核对后另建任务。已发生的操作不会撤销。
3. 输入或按住说话填写新目标，手动提交。服务保留已验证步骤，重新观察，生成新任务并逐次审批。旧任务保持停止。更换模型配置、其它任务介入、重启或现场无法确认时，请核对后另建任务。

执行中也可先输入新目标，按回车打断，确认草稿后再次提交。问「你刚才点了什么？」可展开当前任务的操作记录。等待审批时直接展开「操作记录」。

启用语音后，执行或等待审批期间按下「按住打断改口」即请求停止并取消审批倒计时。即使没有录到音，停止请求依然生效。松开后仅填入新草稿。单独说「停」「停止」「停一下」或「stop」保留旧草稿。没有后台持续监听。

## 网页与文档

从胶囊打开完整控制台，在「新建任务」中选择「网页与文档」。导入、编辑和导出无需配置模型。资料只保留在当前界面，离开工作区前请另存。

1. 粘贴文字，导入 4 MiB 以内的 DOCX 或 XLSX，或在桌面版输入可信的公开网址并选「打开独立网页」。读取网页会替换当前资料，可还原上一份。网页使用临时会话，不共享已登录的浏览器。只允许同源 GET 和 HEAD，依赖跨站资源或登录的页面可能不完整。
2. 核对标题、正文和表格。Word 读取静态段落和表格，Excel 主要读取首张可见工作表。文件中的宏、公式和外部关系可能导致拒绝导入。正文最多 12,000 字，表格最多 250 行、32 列、每格 2,000 字，合计 32,000 字。界面提示截断时请先检查缺失的内容。
3. 需要模型帮助时，选已配置的文本模型，输入「按项目整理本周进展，按负责人列出未完成事项，缺失日期留空」。点击「核对发送内容」，检查模型、地址和资料，再选「仅本次允许发送」。原始文件留在本机，发送内容包括标题、正文和所有表格行。标题可能含文件名。停止等待会丢弃后续结果，已发送的内容无法撤回。
4. 可选「允许建议网页操作」并核对控件和操作摘要。模型每次可提出一项点击、填写或滚动建议。选「前往网页核对」并确认系统提示后执行。页面变化需重新读取。核对结果后可以再请求一次建议，累计 8 步后仅整理文档。页面可读取填写的内容，请勿输入敏感信息。也可展开「网页操作」手动选择控件。
5. 核对模型生成的数字、姓名和日期，编辑后选「导出 Word」或「导出 Excel」。桌面版只另存新文件，浏览器版请求下载。Excel 表格按文字写入，标题和正文放入说明页。不会保留原文档排版、公式或图片。

### 本地模型示例

自行准备 llama-server 和支持 JSON 输出的 GGUF 文本模型。下面用本机测试过的文件名示范，在仓库根目录运行。模型文件和可执行程序均未提交到仓库。

```powershell
& .\build\real-model\bin\llama-server.exe -m .\build\real-model\qwen2.5-1.5b-instruct-q5_k_m.gguf --host 127.0.0.1 --port 19437 --alias handrail-qwen -c 8192 -np 1 --no-webui
```

在「模型设置」中选择 OpenAI 兼容接口，填写地址 `http://127.0.0.1:19437/v1` 和模型名 `handrail-qwen`。仅限文本处理，视觉规划另需能读图的模型。小模型的上下文容量和指令遵循能力有限，请先用少量资料试用。

## 可选的按住说话

先按[离线语音说明](privacy-voice-dom.md)在运行服务的 Python 环境安装 Vosk 并准备本地模型。设置模型路径启用按钮。Windows 上额外设置 PTT 开关可用 Ctrl+Alt+V 全局唤起并按住说话。第一次允许麦克风后重新按住，松开后核对草稿再自行提交。快捷键未注册时仍能用按钮。

```powershell
$env:OPENHANDRAIL_DESKTOP_VOICE_MODEL = "D:\models\vosk-model-small-cn-0.22"
$env:OPENHANDRAIL_DESKTOP_LANGUAGE = "zh-CN"
$env:OPENHANDRAIL_DESKTOP_PTT = "1"
npm --prefix apps/desktop/shell start
```

默认构建不含 Vosk 绑定。若自行构建含绑定的版本，先在构建环境安装 Vosk，设置 `OPENHANDRAIL_BUILD_VOSK=1`，并核对分发许可。模型仍需外部提供。

## 分句语音对话

使用含 Vosk 绑定的构建和已解压的 [Vosk 中文模型](https://alphacephei.com/vosk/models)。请先从托盘退出旧实例，再设置路径启动。以下示例使用本地测试目录。

```powershell
$env:OPENHANDRAIL_DESKTOP_VOICE_MODEL = (Resolve-Path "build/real-model/vosk-model-small-cn-0.22").Path
& .\dist\desktop\win-unpacked\OpenHandrail.exe
```

胶囊选「语音对话」，默认仅本机识别。可问「进度如何」，说「停止任务」或「改成」加新目标。改口后请检查草稿，语音不能提交任务或代替审批。首次授权麦克风后可能需要重新开启对话。

选择已配置的模型并明确同意后，本轮问题和最近三轮对话文字会发往所选模型。录音只在本机分句转写。等待模型时可直接说话打断。设备有相应本地声音时可选「本机播报」，播放中暂停收音，可点「打断回答」。按 Esc、失去焦点或隐藏胶囊会退出，连续静音 60 秒关闭麦克风。

## 构建和验证

```powershell
python -m pip install pyinstaller
npm --prefix apps/desktop/shell test
npm --prefix apps/desktop/shell run smoke
npm --prefix apps/desktop/shell run package -- --win --x64
$env:HANDRAIL_TEST_BINARY = (Resolve-Path "dist/desktop/win-unpacked/OpenHandrail.exe").Path
npm --prefix apps/desktop/shell run smoke
node apps/desktop/shell/test/workspace-smoke.cjs
python scripts/checksums.py generate --output dist/desktop/SHA256SUMS "dist/desktop/OpenHandrail-Workspace-0.4.0-beta.1-x64.exe"
python scripts/checksums.py verify dist/desktop/SHA256SUMS
```

`smoke` 需要交互式桌面，会短暂创建真实窗口和托盘并尝试注册热键。使用临时数据目录和沙盒任务，禁用语音。可设置 `HANDRAIL_SCREENSHOTS` 指向截图目录。测试通过应用事件模拟二次唤起，没有向其它应用注入键鼠。

Windows 的 `smoke` 还会用 Python 检查原生高亮区域、穿透标志、焦点及超时。要验证真实键入，可在交互式 Windows 终端设置 `$env:OPENHANDRAIL_TEST_INPUT="1"`，运行 `python -m pytest -q tests/test_capsule_actions.py`。此测试仅向自建且锁定进程和窗口的 Win32 测试控件发送字符。不同系统版本自带应用的兼容性仍需实测。

构建截图助手后，设置 `$env:OPENHANDRAIL_TEST_CAPSULE_VISION="1"` 并运行 `python -m pytest -q tests/test_capsule_vision.py`，可在交互式 Windows 桌面验证自建窗口的真实截图、只读定位、审批预览和单次按钮点击。测试使用本机模拟模型，尚未评估真实视觉模型的识别准确率。

上述 Windows 实测还会打开同一测试进程的两个独立窗口，分三次批准，分别核对写入「甲」、切换窗口、写入「乙」的结果。测试窗口隐藏编辑光标以稳定画面，正式应用保留原样。运行 `python -m pytest -q tests/test_vision_loop.py tests/test_continuous_cross_apps.py` 可复测模拟窗口的跨应用审批和异常处理。真实模型驱动多个实际应用的连续任务仍待验证。

Windows x64 已验证源码和打包后的 EXE。打包后的服务使用本机模拟模型和自建 Win32 窗口测过两轮操作。第一轮点击「确定」，验证「已展开」按钮出现后，第二轮单独批准向编辑框输入 `test` 并回读。NSIS 未签名，干净系统安装卸载、物理热键、真实麦克风、系统通知送达尚未实测。macOS DMG 和 Linux AppImage、deb 仅有构建配置。暂不提供自动更新。桌面控制台的网页和 Office 文件均通过专用接口操作。

另外已在打包后的应用内验证测试网页读取、编辑、另存 Excel 和回读。以下可选测试需要上文的模型路径、打包程序路径与一段内容为「请帮我打开记事本」的 WAV 音频。语音测试直接使用文件流，未打开物理麦克风。文本模型测试临时启动本机服务并在结束后关闭。

```powershell
node apps/desktop/shell/test/voice-smoke.cjs build/real-model/voice-test.wav 打开记事本
$env:PYTHONPATH = "$PWD/src"
python scripts/test_local_workbench.py build/real-model/bin/llama-server.exe build/real-model/qwen2.5-1.5b-instruct-q5_k_m.gguf
```
