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

## 离线语音分级（接口先行）

```bash
handrail voice status     # 默认关闭状态与降级说明
handrail voice tiers      # 轻量/标准/高精度分级、参考体积与许可证说明
handrail serve --voice --voice-tier lite
```

- 默认关闭；无本地引擎时明确降级为文字输入，**不联网、不上传音频、不落盘**。
- 本项目不打包/下载模型权重；可选引擎（sherpa-onnx / whisper.cpp / Vosk 等
  本地绑定）由用户自行安装并通过 `SpeechEngine` 协议接入，引擎代码与模型权重
  许可证须逐项核模型卡。
- 控制台悬浮模式有离线语音按钮与状态；识别文本仅填入草稿，语音不能批准任务。
- 分级体积为参考量级（未实测）：轻量约 50–150 MB、标准约 150–500 MB、
  高精度约 500 MB–2 GB。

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

- 真实 Windows 桌面遮罩端到端效果、真实语音引擎延迟/准确率、真实浏览器
  DOM 结构兼容性均未实测；现有覆盖为单元测试与假来源路径测试。
