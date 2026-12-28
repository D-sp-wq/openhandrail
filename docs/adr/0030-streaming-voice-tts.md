# ADR 0030 流式语音与可打断会话（本机 TTS 播报）

状态：Accepted · 扩展 [ADR 0019](0019-offline-voice.md) 与 [ADR 0005](0005-local-web-console.md)

## 背景

离线语音目前只有整句提交：用户松手后一次性发回 16 kHz 单声道 PCM16LE，服务端返回最终文本，
前端只能等整句识别完再追加草稿。为了接近主流桌面助手的体验，需要「边说边出中间结果」、
结束出最终文本、在任务执行中允许用语音/热键打断并改口，同时可选地做本机状态播报（TTS）。
这些都必须在既有安全边界之内完成：[ADR 0019](0019-offline-voice.md) 的「音频不出本机、
不落盘、文本仅填草稿」与 [ADR 0001](0001-server-side-safety-boundary.md) 的「模型输出不可信、
审批只在控制台完成」不能被削弱。

## 决策

- **音频不出本机，且不落盘、不进日志。** `POST /api/v1/voice/stream` 仍只在本机回环服务内
  接收 PCM16LE（`application/octet-stream` 原始字节，或 `application/json` 的 base64
  `audio` 字段），复用既有 `StreamingSpeechEngine.stream(audio, language, cancelled, timeout)`，
  在内存中按块产出 `Transcript(text, final)`。响应为 `application/x-ndjson`，每行一帧
  `{text, final}`。取消映射 `VOICE_CANCELLED`、超时映射 `VOICE_TIMEOUT`；未启用或未安装引擎时
  明确返回 `VOICE_DISABLED` / `VOICE_ENGINE_UNAVAILABLE`，绝不静默联网或上传。
- **草稿永不自动提交。** 前端只把 `final` 帧填入任务草稿并标注「提交前请核对」，`partial`
  帧仅用于边说边渲染字幕。识别文本不能自行创建、批准或执行任务；用户仍须手动核对并走既有
  提交与审批管线。语音也不能代替审批（说「确认/批准」不生效）。
- **打断优先于模型输出。** 新增 `VoiceSessionController.interrupt(by)`，`by` 只接受
  `voice` 或 `hotkey`。它同步调用运行中的 `_TaskSession.request_pause`（连同把任务置为
  `paused` 并记录 `task.interrupted` 事件），使执行线程在下一步之前就观察到暂停，从而让用户
  立即改口。打断只暂停/停止，不创建、批准或执行任何动作；草稿保持不变待用户重新核对。
- **本机播报默认关闭，敏感内容一律不朗读。** 新增 `TtsService.announce(text, category)`：
  默认关闭，须显式启用；即使启用，密钥/密码/token/凭据/屏幕正文/剪贴板原文等敏感类别，
  以及形如 `sk-...`、`Bearer ...`、`password=` 的文本都会被过滤，不朗读；未安装本地 TTS
  引擎时静默降级为文字并给出 `status` 说明，不联网、不报错。
- **引擎缺失零报错降级为文字输入。** `VoiceInputService.status()` 在 `engine_unavailable`
  时给出安装指引与「已降级为文字输入」提示，保留已填草稿；流式端点同样返回明确的
  `VOICE_ENGINE_UNAVAILABLE`，不抛未处理异常、不阻塞文字输入。

## 限制

- 本地引擎的单次调用只有在块边界才能检查取消/超时；原生引擎无法在单次阻塞调用中途打断。
- 真机流式与 P95 ≤ 2s 为 opt-in 集成项，需本地模型回填实测，未达标的平台不对外宣称。
- TTS 仅朗读状态与审批结果等非敏感短文本；不含自动语言切换、不朗读模型长回答正文。