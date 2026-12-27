# 感知融合只读观察（预览，默认关闭）

把已有的两个只读来源——Windows UIA 控件树（ADR 0007）与单帧前台截图助手——融合成统一结构 `openhandrail.fused-observation/v1`（元素树 + 截图元数据 + 前台应用 + 时间戳 + 来源标注）。设计与隐私边界见 [ADR 0013](adr/0013-perception-fusion-read-only.md)。

> **诚实口径**：这是单帧只读预览，不是连续视觉感知；不新增任何输入/执行能力，安全策略与审批语义不变。非 Windows 平台无 UIA/截图来源，命令会明确报错。

## 用法

默认关闭，不加开关直接报错、不采集：

```bash
handrail observe            # 报错：感知融合观察默认关闭（退出码 2）
```

显式启用（仅 Windows；截图元数据还需按进程授权并已构建截图助手）：

```bash
handrail observe --enable-perception-fusion
handrail observe --enable-perception-fusion --capture-app notepad.exe
handrail observe --enable-perception-fusion --mask-app "bank*.exe=deny" --mask-app "mail*.exe=mask_all"
```

输出为 JSON 融合结构。`handrail doctor` 的 `perception_fusion` 字段展示启用状态与边界说明。

## 隐私边界

- **默认不采集**：融合不新增采集，只读取已单独授权的来源（UIA 驱动显式选择、`--capture-app` 进程白名单）；截图侧「发现密码字段/控件树不完整拒绝截图」规则不变。
- **截图不落盘、像素不入结构**：只保留宽高、遮罩数、应用与 OCR 字符数；像素/编码字段与 OCR 全文剔除并在 `dropped_fields` 列出。
- **密码元素整段剔除**：`is_password` 元素不进入融合结构，只计数 `password_elements_removed`；元素 `value` 截断 200 字符。
- **按应用遮罩**：`--mask-app PATTERN=deny|mask_all|allow`（fnmatch，首个命中生效）。`deny` 丢弃元素与截图元数据，`mask_all` 抹除元素名称/值。第八版已落地为用户可配置的按应用隐私遮罩（控制台/CLI/配置文件、建议清单确认才生效、决策进审计），见 [ADR 0015](adr/0015-privacy-mask-voice-dom.md) 与 [privacy-voice-dom.md](privacy-voice-dom.md)。

## 未覆盖

- 连续帧/高帧率感知、OCR 全文进模型上下文、融合结果驱动真实输入：均需另行 ADR 评审（见 ADR 0013 后续门槛）。
- macOS Accessibility / Linux AT-SPI 来源尚未实现，融合结构已预留来源标注位。
- 未在真实 Windows 桌面实测融合命令（单元测试用假来源覆盖融合逻辑）。
