# 事件驱动感知 watch（Preview）

watch 盯住你声明的成功/失败词：画面出现标签时通知你一次，**不执行任何
动作、不触发后续任务**。它是事件驱动感知，**不是实时视频监控**：没有
连续视频流喂给模型，帧不落盘。

借鉴 Valen-Team/open-skydive（Apache-2.0）的 `/watch` 区域文本告警与
自适应截帧、ThinkFlowLab/openSkydive（Apache-2.0）的 `region_change`
原理自行实现，未复制竞品代码。决策与威胁模型见
[ADR 0016](adr/0016-event-driven-watch.md)。

## 采样节奏（100ms 一帧）

- 活动期默认 **100ms 一帧**（`--min-interval 0.1`，下限 0.1 秒）。
- 画面未变化时指数退避：100 → 200 → 400 → **800ms**（`--max-interval`
  默认 0.8，可调至 2 秒）；检测到变化立即回到 100ms 活动档。
- 判定链：帧哈希去重 → 差分比例阈值（默认 3%，`--threshold`）过滤
  光标/时钟噪声 → 变化后才 OCR 读文本 → 标签匹配。未变化不 OCR。
- 启动时已可见的标签默认不命中，须先消失再出现（防误报）；
  `--allow-initial` 可显式放行。失败词优先于成功词。

## 用法

```bash
# 默认关闭、不采集：必须显式授权前台进程并声明至少一个标签
handrail watch --capture-app notepad.exe --success 构建成功 --failure 构建失败

# 调整节奏与超时（默认 10 分钟，上限 60 分钟）
handrail watch --capture-app code.exe --success 完成 \
  --min-interval 0.1 --max-interval 0.8 --timeout-minutes 10

# JSON 结果；带 --data-dir 时读取控制台遮罩配置并写审计
handrail watch --capture-app notepad.exe --failure 报错 --json --data-dir .handrail
```

退出码：命中成功词 `0`；命中失败词或超时 `1`；参数/授权错误 `2`；
Ctrl+C 停止 `130`。

控制台：以 `handrail serve --capture-app NAME.EXE` 启动后，在设置页
「事件驱动 watch」卡片填成功/失败词启动或停止；API 为
`GET /api/v1/watch`、`POST /api/v1/watch`（须 `confirm=true`）、
`POST /api/v1/watch/stop`，状态也出现在 `/api/v1/system.watch`。

## 隐私与安全边界

- 默认关闭、显式启动；不指定 `--capture-app` 直接报错不采集。
- 隐私遮罩（[ADR 0015](adr/0015-privacy-mask-voice-dom.md)）全程生效：
  deny/mask_all 应用不截不读（`--mask-app` / `--mask-config` 同样适用），
  遮罩跳过写入审计。
- 截图只在内存中，**不落盘**；仅保留帧哈希与命中元数据
  （`frames_persisted: false`、`executed_action: false`）。
- 命中只通知：不执行动作、不创建任务；审批与硬性禁止语义不变。
  紧急停止热键与服务 shutdown 会同时停止 watch（只停不启）。

## 未实测项（诚实标注）

- 真实 Windows 桌面 watch 未实测：截图助手在 100ms 节奏下的实际帧率与
  CPU 占用、OCR 命中率需在真实机器验证。
- 差分在编码图字节上计算，是像素差分的近似；原生帧流
  （Graphics.Capture 等）与 Accessibility 事件订阅未实现。
- `wait_for_change` 管线原语仅预留，本版不接入自动执行。
