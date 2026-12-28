# ADR 0026 跨平台驱动抽象与显式注册表

状态：Preview。为 M6/M7 的跨平台感知（5.1）、受控输入（5.2）、凭据（5.3）与原生分发（5.8）提供公共基座。扩展 [ADR 0002](0002-driver-scope-v0.1.md)、[ADR 0007](0007-windows-uia-read-only-observer.md) 与 [ADR 0008](0008-windows-controlled-input-preview.md) 的 Windows 单平台范围。

## 背景

既有 `DesktopDriver` 端口（`src/handrail/drivers/base.py`）只感知能力、不感知平台；`cli.build_driver(name)` 目前只解析 `sandbox`、`windows-probe`、`windows-uia`、`windows-input`。若直接为 macOS/Linux 追加分支而不定义约束，容易出现两种危险行为：在目标平台缺失时静默回退到沙盒（看似可用实则未观察真实桌面），以及在非目标平台误实例化依赖系统 API 的驱动。

## 决策

采用 **"稳定端口 + 分平台实现 + 显式注册表"**：

1. **稳定端口不变**：`DesktopDriver`（`capabilities()` / `observe()` / `execute()` / 可选 `observe_after`、`target_context`、`bind_plan`）为唯一契约；`MacAccessibilityObserver`、`LinuxAtSpiObserver`、`MacInputDriver`、`LinuxInputDriver` 等分平台实现均继承同一端口，上层规划、策略、审批管线零差异。
2. **显式注册表**：`build_driver(name, ...)` 是唯一解析入口，按用户显式选择的驱动 id 返回实例或明确错误。新增 `macos-ax`、`macos-input`（仅 macOS）与 `linux-atspi`、`linux-input`（仅 Linux）；`--driver` 的 `choices` 同步收录全部驱动 id，非法名称由 argparse 拒绝。
3. **禁止静默回退**：非目标平台选择 `macos-*` / `linux-*` 一律抛 `ValueError`，文案明确"仅在 macOS / Linux 上可用"，未来映射为稳定错误码 `DRIVER_UNSUPPORTED_PLATFORM`；能力探测失败同理报错，不得回落到沙盒冒充真实桌面。`sandbox` 仍为默认驱动。
4. **延迟导入**：各平台模块的 `import` 放在 `build_driver` 对应分支内部，使分平台驱动可在后续任务分批落地，而不会在其它平台上因模块缺失导致解析失败。仅在目标平台分支内才导入目标平台实现。
5. **能力如实自检**：`DriverCapabilities` 声明 `platform` / `real_input` / `perception` / `actions` / `verification` / `experimental` 与来源驱动标注 `source_driver`；`Observation.platform` 标注观察来源。`handrail doctor` 与 `ControlPlane.system_info()` 在既有字段之外 **只追加** `platform_drivers` 矩阵，逐驱动报告 `supported` / `available` 与降级 `reason`，且不实例化不可用驱动。

## 影响

- 只读观察驱动（`macos-ax` / `linux-atspi`）`actions=()`，`execute` 抛 `DRIVER_READ_ONLY`；受控输入驱动（`macos-input` / `linux-input`）默认关闭、显式启用。
- 端口、`Action` 序列化与审批哈希不受影响；`DriverCapabilities` / `Observation` 仅追加字段、保留默认值以向后兼容旧调用。
- 平台能力差异（macOS TCC 辅助功能授权、Linux AT-SPI2 / Wayland 受限项）通过 `platform_drivers` 矩阵与能力字段如实暴露，不承诺三平台能力等价。
- `sandbox` 默认行为、既有 Windows 驱动与全部既有 doctor/system 字段保持不变。

## 验证

`tests/test_platform_registry.py` 断言：非目标平台选择 `macos-*` / `linux-*` 抛明确错误（mock `platform.system`）；合法驱动名被 `--driver` 的 `choices` 接受；`DriverCapabilities` / `Observation` 新字段与 `source_driver` 正确序列化且旧构造向后兼容；`platform_drivers` 矩阵在 doctor / `system_info()` 中存在且如实标注 supported / available / reason。真机 macOS TCC 与 Linux AT-SPI 只读属后续任务的 opt-in 集成用例。