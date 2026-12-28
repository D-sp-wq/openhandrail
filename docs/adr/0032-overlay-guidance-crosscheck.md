# ADR 0032 屏幕引导叠加与第二模型核验（只读标注 / point-and-speak / 分歧降级）

状态：Preview。承接 [ADR 0013](0013-perception-fusion-read-only.md) 的只读观察融合与 [ADR 0026](0026-cross-platform-driver-registry.md) 的统一 `Observation` 元素结构，为 spec 5.7 屏幕引导补齐编号/网格/高亮标注、指向并口述（point-and-speak）候选目标生成与可选第二模型核验。新增 `src/handrail/overlay.py` 与三个端点，沿用既有 `ControlPlane` 策略/审批管线（见 design.md §2.1.3(6)、§2.2.2(H)、§2.3.2）。

## 背景

既有 `OverlayView.tsx` 只是紧凑悬浮页，高亮为固定蓝框/窗口避让，控制台没有编号、网格、来源与置信度标注，也没有"指向并口述 → 候选目标"的语义合并；规划流程只依赖单模型结论，缺少可选的第二模型核验。若把"标注/核验"直接接入输入或自动执行链路，会让"只读引导"变成新的注入面，违背 ADR 0001 的服务端安全边界。

## 决策

采用 **"仅只读标注、不注入输入、第二模型默认关且不替代服务端策略"** 的屏幕引导增强：

1. **只读标注，绝不注入**：`OverlayAnnotationService.annotate` 接收已采集的只读观察元素（或坐标），输出 `{element_id, index_or_grid, bbox, source, confidence, uncertain}` 的编号/网格/高亮标注；返回体显式带 `read_only=true`、`injected=false`、`captured=false`。该服务无 `execute`、无屏幕采集、无落盘；密码元素整段剔除；低置信度（`confidence < 阈值`）标记 `uncertain=true`（"不确定"），不猜测点击。端点 `GET/POST /api/v1/overlay/annotations` 仅转发该纯服务，默认通过只读 `driver.observe` 取元素，POST 允许调用方直接提供 `elements`，二者都只读、不产生任何桌面副作用。
2. **point-and-speak 只出候选、须用户确认**：`PointAndSpeakResolver.resolve(elements, region, utterance)` 将"指向区域 + 语音意图"两条独立信号合并为单一候选（同元素多信号合并提权，不重复列出），输出带 `confidence` 与 `signals` 的候选排序；端点 `POST /api/v1/overlay/point-and-speak` 返回 `{candidates, requires_confirmation: true, auto_executed: false}`，**绝不自动执行**，候选须用户在控制台确认后才进入既有审批管线。无法可靠定位（最高置信度低于阈值）返回 `TARGET_UNRESOLVED`（不猜测、不放行低置信候选）。
3. **第二模型核验默认关、分歧降级审批**：新增 `CrossCheckProvider` 端口（`verify(intent, coords, risk, primary) -> CrossCheckResult(agree, reason)`）与 `CrossCheckResult`。`ControlPlane` 构造参数 `crosscheck` 默认 `None`，未接入时规划/审批/执行行为完全不变。接入后：仅在 **执行模式（act）** 下、对 **非硬性禁止** 动作逐步骤在**锁外**调用 `verify`；核验分歧（含核验异常，fail-closed）不中断任务，而是把该步降级为 `REQUIRE_APPROVAL`（`rule_id=approval.crosscheck_divergence`，理由含 `CROSSCHECK_DIVERGENCE`），并落 `crosscheck.divergence` 事件。分歧标注持久化在计划步骤的 `crosscheck` 字段，执行阶段据此再次降级，保证重启/恢复后语义一致。
4. **硬性禁止不可绕过、不替代服务端策略**：`_crosscheck_plan` 对 `policy.evaluate` 已判为 `PROHIBIT` 的动作**跳过**核验并由既有 `_plan_once` 硬拦（`POLICY_PROHIBITED`）；第二模型结论只可用于"更严格"（降级为逐次审批），永不能把 `PROHIBIT` 放开为 `ALLOW`，也不能降低风险等级或跳过审批。
5. **前端叠加层鼠标穿透、不抢焦点**：`OverlayView.tsx` 增加可选 `annotations` 属性，渲染 `pointer-events:none` 且 `aria-hidden` 的只读叠加层，展示编号/网格徽标、来源与置信度（低置信标"不确定"）；不含任何可聚焦控件，不拦截底层交互，也不触达任务创建/审批/执行。

## 影响

- 新增 `src/handrail/overlay.py`（`OverlayAnnotationService`、`PointAndSpeakResolver`、`CrossCheckProvider`/`CrossCheckResult`、`OverlayAnnotation`/`PointAndSpeakCandidate` 值对象）与 `CROSSCHECK_DIVERGENCE` 常量；`runtime.py` 仅追加 `crosscheck` 可选参数、`overlay`/`point_and_speak_resolver` 实例、`_crosscheck_plan` 与三个只读方法，并在规划/执行两处按 `crosscheck` 标记降级；`server.py` 仅在路由层追加 `/api/v1/overlay/annotations`（GET/POST）与 `/api/v1/overlay/point-and-speak`（POST）。
- 端点返回体均为只读语义（`read_only/injected/auto_executed` 明确标注）；`system_info()` 追加 `overlay` 与 `crosscheck` 可用性字段，`doctor`/`system` 诚实说明"默认关闭"。
- 不引入任何第三方依赖；不改既有 `Action`/`Observation`/`DriverCapabilities` 契约；默认无 provider 时行为完全不变。
- 叠加层的真机屏幕合成与鼠标穿透（OS 级覆盖窗口）为 opt-in 集成验证项，纯逻辑标注/候选/降级由单元测试全平台覆盖。

## 验证

`tests/test_perception.py` 覆盖标注编号/网格、`bbox/source/confidence`、低置信标 `uncertain`、只读不注入（无 `execute`、`injected=false`）、point-and-speak 候选合并（region+utterance 同元素合并提权）与 `TARGET_UNRESOLVED`；`tests/test_vision_loop.py` 覆盖第二模型分歧降级为逐次审批（`approval.crosscheck_divergence` + `crosscheck.divergence` 事件）、核验异常 fail-closed、硬性禁止不被绕过、默认无 provider 行为不变；`tests/test_server.py` 覆盖两个 `/api/v1/overlay/*` 端点的只读返回与 `TARGET_UNRESOLVED`。前端 `OverlayView.test.tsx` 断言 `pointer-events:none`、`aria-hidden`、编号/网格/来源/置信度与低置信"不确定"、且叠加层无聚焦控件。真机叠加层鼠标穿透为 opt-in 集成用例（默认跳过）。