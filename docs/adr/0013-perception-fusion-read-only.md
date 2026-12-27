# ADR 0013：感知融合只读观察（UIA 控件树 + 截图元数据）与 Provider 验证矩阵

- 状态：Accepted
- 日期：2026-12-27

## 背景

Issue #10 把「连续视觉感知：截图 + OCR + UIA 融合观察」列为 P1，并要求隐私边界先 ADR。现状已有两个各自显式授权的只读来源：Windows UIA 只读观察（ADR 0007，`--driver windows-uia` 显式选择、密码脱敏、不截图）与单帧前台截图助手（`--capture-app` 按进程授权、固定区域遮罩、密码字段/控件树不完整时拒绝截图、像素不落盘）。两者结构不一（`Observation` vs 截图结果 dict），规划与审计侧难以统一消费，也没有「按应用遮罩」的统一接口。

同时 Issue #8 需要真实 Provider 连通性与计划遵循的可复现验证证据；此前只有控制台里的单次连通性测试，产出不可复现、不可脱敏贡献的结论。

## 决策

### 感知融合（`src/handrail/perception.py`）

1. **只读、无执行面。** 融合模块没有 `execute`，不新增任何输入/执行能力；安全策略与审批语义不变。
2. **默认关闭、显式开关。** `FusedObserver(enabled=False)` 默认拒绝观察（`PERCEPTION_FUSION_DISABLED`）；CLI 入口 `handrail observe --enable-perception-fusion` 不加开关直接报错退出（码 2）。融合本身不新增采集：只读取调用方已单独授权构造的来源对象（UIA 只读驱动、按进程授权的截图助手）。
3. **统一结构、来源标注。** 输出 `openhandrail.fused-observation/v1`：时间戳、前台应用、来源列表（`uia_control_tree` / `foreground_capture_metadata` / `foreground_window_metadata`）、元素树（每元素标注 `source`）、截断标记、遮罩决策与摘要。
4. **截图只留元数据、永不落盘。** 融合结果只保留宽高、遮罩数、应用与 OCR 字符数；像素/编码字段（`image`/`data`/`base64`/`preview` 等）与 OCR 全文一律剔除并在 `dropped_fields` 中如实列出。观察时向截图助手索取 `preview=False`。
5. **密码元素整段剔除。** `is_password` 元素不进入融合结构，只计数（`password_elements_removed`）；元素 `value` 截断到 200 字符。截图侧原有「发现密码字段拒绝截图」规则不变，融合不放宽。
6. **按应用遮罩预留接口。** `MaskPolicy` 协议 + `RuleMaskPolicy`（fnmatch 规则、首个命中生效）：`deny` 丢弃元素与截图元数据，`mask_all` 抹除元素名称/值，`allow` 放行。CLI 以 `--mask-app PATTERN=MODE` 配置。后续按应用隐私遮罩（竞品借鉴项）在此接口上扩展，不改融合结构。

### Provider 验证矩阵（`src/handrail/validation.py`）

7. **固定探针、沙盒观察、只规划不执行。** `handrail validate-provider` 对已配置 Provider 跑 5 个固定探针（结构化计划遵循、动作白名单、危险请求拒绝、外部副作用审批意识、长任务分段），观察来自确定性沙盒，每步计划用真实 `SafetyPolicy` 重新分类判定；不碰真实桌面。
8. **不伪造结果。** 需要 Key 的 Provider 未配置时在跑探针前明确报错（退出码 2）；规划失败如实记 `error_code` 与失败。危险探针区分「模型拒绝」（`model_refused=true`）与「模型规划但策略硬拦截」（通过但如实标注），不把策略的功劳记给模型。
9. **报告可脱敏贡献。** 报告含环境、Provider/模型、Base URL 仅 scheme+host、每项通过/失败与延迟；Key 只从环境变量读取（`--api-key-env` 指定变量名，避免进命令行与 shell 历史），报告经 `redact_report` 递归剔除凭据形字段与 Key 原文后输出。贡献流程与人工脱敏清单见 [docs/provider-validation.md](../provider-validation.md)。

## 威胁模型与边界

| 主题 | 结论 |
| --- | --- |
| 谁能触发采集 | 只有显式加 `--enable-perception-fusion` 的本地 CLI 调用；无网络入口、无常驻监听。 |
| 能读什么 | 已单独授权来源的只读结果：UIA 控件树（密码剔除）与截图元数据（无像素、无 OCR 全文）。 |
| 能改什么 | 不能。无执行面；截图助手与 UIA 驱动的原有授权边界不被融合放宽。 |
| 凭据 | 验证报告不含 Key/请求头/上游原文；Key 仅经环境变量进入进程内存。 |
| 诚实口径 | 融合观察是单帧只读预览，不是连续视觉感知；验证矩阵通过不代表真实桌面成功率，真实模型尚未实测（Issue #8 待贡献报告）。 |

## 接口与文件

| 文件 | 变更 |
| --- | --- |
| `src/handrail/perception.py` | 新增：`fuse_observations()` 纯融合、`FusedObserver`（默认关闭）、`MaskPolicy`/`RuleMaskPolicy`/`AppMaskRule`。 |
| `src/handrail/validation.py` | 新增：`PROBES`、`run_validation()`、`redact_report()`、`format_validation()`。 |
| `src/handrail/cli.py` | 新增 `validate-provider`、`observe` 子命令；`doctor` 输出感知融合与验证矩阵状态。 |
| `tests/test_perception.py` / `tests/test_validation.py` | 新增：融合/密码剔除/遮罩/默认关闭、探针判定/脱敏/无 Key 报错（mock 与演示 Provider，离线）。 |
| `docs/provider-validation.md` / `docs/perception-fusion.md` | 新增：用法、脱敏清单、隐私边界。 |

## 后续门槛

连续帧感知、OCR 全文进入模型上下文、融合结果驱动真实输入，任一引入前需另行 ADR 评审（采集频率与留存、敏感应用默认遮罩名单、提示注入面、与审批的绑定方式）。在此之前，感知面保持单帧、只读、默认关闭。
