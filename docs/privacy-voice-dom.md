# 隐私遮罩、离线语音与浏览器 DOM 只读观察

设计与许可证处理见 [ADR 0015](adr/0015-privacy-mask-voice-dom.md)。借鉴
Valen-Team/open-skydive（Apache-2.0）的按应用遮罩与离线语音分级形态、
browser-use（MIT）的 DOM 观察原理，**自行实现，未复制代码，不打包模型权重**。

## 按应用隐私遮罩

规则：`PATTERN=deny|mask_all|allow`（fnmatch 匹配小写进程/应用名，首个命中生效）。

- `deny`：元素、截图预览与 OCR 文字全部丢弃。
- `mask_all`：元素名称/值抹除，截图预览丢弃（不做像素级局部涂黑，fail-closed）。
- `allow`：放行（可用来给宽泛规则开例外，放在前面）。

配置方式（优先级：CLI > 配置文件 > 控制台保存值）：

```bash
# 控制台：设置 → 安全与环境 → 按应用隐私遮罩（可增删规则、确认应用建议清单）
handrail mask suggest                 # 查看银行/密码管理器建议清单（默认不生效）
handrail mask apply-suggestions       # 确认后才写入，与控制台共用保存值
handrail mask set --rule "bank*.exe=deny" --rule "mail*.exe=mask_all"
handrail mask show
handrail mask clear
handrail mask set --config mask.json --rule "bank*.exe=deny"   # 或写 JSON 配置文件

handrail serve --mask-app "bank*.exe=deny"          # 本次启动覆盖
handrail serve --mask-config mask.json
handrail observe --enable-perception-fusion --mask-config mask.json
handrail observe --enable-perception-fusion --data-dir <数据目录>  # 用控制台保存值并写审计
```

覆盖路径：任务规划观察副本、OCR 上下文（非 allow 跳过截图）、控制台截图预览、
手机伴侣窗口预览、感知融合观察。遮罩决策与配置变更写入本地审计
（`audit_events` 表，只含应用名/决策/命中模式/来源）。

> 建议清单（`*bank*`、`*1password*`、`*bitwarden*`、`*keepass*`、`*lastpass*`、
> `*dashlane*`、`*password*` 默认建议 deny；`*authenticator*`、`*wallet*` 建议
> mask_all）**默认不生效**，必须用户确认应用。进程名模式可能误伤同名应用，
> 应用前请核对。

## 按住说话，松开填草稿

默认关闭。先在运行 OpenHandrail 的 Python 环境中安装可选的 [Vosk 绑定](https://github.com/alphacep/vosk-api)，
再从[官方模型表](https://alphacephei.com/vosk/models)选一个可信模型，手动解压到本地目录。
下例使用中文小模型。请将路径换成解压后包含 `am` 和 `conf` 的那层目录。

```powershell
python -m pip install vosk
$model = "D:\models\vosk-model-small-cn-0.22"
handrail doctor --voice --voice-model "$model"
handrail serve --voice --voice-model "$model" --open-browser
```

| 可选组件 | 作用 | 上游许可 |
| --- | --- | --- |
| Vosk API / Python 绑定 | 本地解码 | [Apache-2.0](https://github.com/alphacep/vosk-api/blob/master/COPYING) |
| `vosk-model-small-cn-0.22` | 中文，默认标签 `zh-CN` | [Apache-2.0](https://alphacephei.com/vosk/models) |
| `vosk-model-small-en-us-0.15` | 英文，使用 `--voice-language en-US` | [Apache-2.0](https://alphacephei.com/vosk/models) |

服务一次加载一个模型。切换语言时同时更换目录和语言标签并重启。项目不下载或分发权重，
其它模型需单独核对许可。`handrail voice tiers` 显示参考分级，`--voice-tier` 只是标签。

1. 检查 `handrail voice status --enable --voice-model "$model"` 是否返回 `ready`。缺少绑定或模型时仍可打字。
2. 打开本机控制台或 `/?overlay=1`，按住任务目标下方的「按住说话」，也可以在按钮获得焦点后按住空格或 Enter。
   首次使用需要浏览器授权，看到「录音中」再说话。授权时已经松手可重新按住。
3. 松开或满 30 秒后在本机识别。按 Esc、切换标签或窗口失焦会取消，原草稿保留。
   追加后超过 2000 字符时保留原文。核对目标、模式与模型后自行提交。语音没有创建、审批或执行任务的权限。

需要支持 AudioWorklet 的浏览器。音频通过回环 HTTP 传给本机进程，应用不保存音频或未提交的转写。
选择外部 Provider 并提交任务后，目标文本会按普通任务流程发送。原有浏览器听写由 `--dictation` 单独控制。

可选实测使用本机已有的 16 kHz 单声道 16 位 PCM WAV 语音样本，时长不超过 30 秒。测试仅检查产生非空文本。

```powershell
$env:OPENHANDRAIL_VOSK_MODEL = $model
$env:OPENHANDRAIL_VOSK_WAV = "D:\samples\speech.wav"
python -m pytest -q tests/test_offline_voice.py -k local_speech_sample
```

## 浏览器 DOM 只读观察（默认关闭）

```bash
handrail observe --dom-snapshot page.json        # 报错：默认关闭（退出码 2）
handrail observe --enable-browser-dom --dom-snapshot page.json
handrail serve --browser-dom                     # 控制台环境页展示启用状态
```

快照格式：`{"url": ..., "title": ..., "elements": [{"tag": "button",
"text": "保存"}, {"tag": "input", "type": "password", ...}]}`。输出脱敏结构
`openhandrail.browser-dom-observation/v1`：密码/验证码/支付字段剔除、输入值
抹除、URL 去凭据与查询参数、仅保留可交互元素（上限 200）。**无点击/输入/
导航能力**；本命令不连接浏览器，真实 CDP 接入需另行 ADR。

## 未实测

- 真实 Windows 桌面遮罩端到端效果、真实麦克风与语音模型的延迟和准确率、真实浏览器
  DOM 结构兼容性均未实测。语音交互在 Chrome 中使用模拟麦克风和测试引擎验证。
