# ADR 0019 离线语音输入与草稿确认

状态：Accepted · 扩展 [ADR 0015](0015-privacy-mask-voice-dom.md) 与 [ADR 0005](0005-local-web-console.md)

## 背景

[M3](../skydive-parity-roadmap.md) 要让用户在控制台与悬浮页按住说话。参考
[Open Skydive](https://github.com/Valen-Team/open-skydive) 的交互，复用现有任务草稿和审批流程。
浏览器听写依赖浏览器的语言包，独立保留原有 `--dictation` 开关。

## 决策

- `--voice` 默认关闭。首个适配器为可选的 Vosk Python 绑定。只用显式提供的本地目录构造
  [Model](https://github.com/alphacep/vosk-api/blob/master/python/vosk/__init__.py)，不按语言查找或下载权重。
  一次加载一个可信模型，语言参数是模型标签。加载失败仍可打字，不暴露目录或原始异常。
- 只有引擎就绪或用户单独启用浏览器听写时，Permissions-Policy 允许同源麦克风。
  用户按住才请求权限。AudioWorklet 直接采集 16 kHz 单声道 PCM16LE，避免浏览器录音容器差异和外部解码器。
  松开或满 30 秒后一次性发往回环服务。取消、隐藏页面、窗口失焦和卸载时释放麦克风并丢弃未完成结果。
- `GET /api/v1/voice` 只报告状态。`POST /api/v1/voice/transcribe` 是唯一的二进制请求例外，
  仅接受 `application/octet-stream`，要求明确长度且不超过 30 秒（960,000 字节），拒绝分块传输。
  保留 Host、Origin、Sec-Fetch-Site 校验和 no-store。其它接口沿用 64 KiB JSON 限制。
- 每次识别独享识别器，服务一次只处理一段，按块检查取消与超时。引擎提供中间与最终结果，
  页面只接收最终文本。音频、转写不进日志、审计、数据库或模型服务。文本仅追加到草稿，
  用户主动提交后才作为普通任务目标进入既有处理流程。

## 限制

原生引擎单次调用返回后才能检查取消。模型由操作者自行安装与核对许可，见[配置说明](../privacy-voice-dom.md)。
此版本不含全局语音快捷键、边录边显示字幕、自动语言切换或语音审批。
