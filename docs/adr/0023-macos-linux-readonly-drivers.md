# ADR 0023：macOS AX 与 Linux AT-SPI2 只读观察驱动（Preview）

状态：Accepted（Preview，**未在真机实测**）

## 背景

对标路线 [skydive-parity-roadmap.md](../skydive-parity-roadmap.md) 的 P1-7 / M6 与立项书“跨平台原生适配质量：macOS Accessibility、Linux AT-SPI 原生优先”指出：真实驱动此前只有 Windows（`windows-probe` → `windows-uia` 只读观察 → `windows-input` 受控输入，ADR 0007/0008），macOS 与 Linux 没有任何驱动模块，`--driver` 只能选 `sandbox` 或 Windows 驱动。

沿用 Windows 的分阶段安全路径（先只读探针 → 只读 Accessibility 观察 → 再单独评审输入预览），本 ADR 先补齐 **macOS 与 Linux 的只读驱动模块**；输入预览（CGEvent / XTest / XDG Desktop Portal）不在本次范围，需另行 ADR 与真机实测。

借鉴 Valen-Team/open-skydive 与 ThinkFlowLab/openSkydive 的“跨平台只读结构树”产品形态，只使用公开系统 API，**自行实现，未复制竞品代码**。

## 决策

### 1. 四个新驱动（显式选择，不静默回退）

| 驱动 | 平台 | 能力 | 备注 |
| --- | --- | --- | --- |
| `macos-probe` | macOS | 主屏尺寸 + 最前普通窗口元数据（属主/标题/pid/边界） | CoreGraphics `CGWindowListCopyWindowInfo`；无权限时标题可能为空（如实暴露） |
| `macos-ax` | macOS | 前台应用焦点窗口的 AXUIElement 只读控件树 | 需 TCC 辅助功能授权；未授权 `MACOS_AX_PERMISSION_DENIED`（HTTP 403） |
| `linux-probe` | Linux | 会话类型（X11/Wayland/unknown）、桌面名、显示/总线配置、X11 主屏尺寸 | 只读环境变量；libX11 可用时读屏幕尺寸 |
| `linux-atspi` | Linux | 活动顶层窗口的 AT-SPI2 只读控件树 | 需启用的无障碍总线；缺失 `LINUX_ATSPI_UNAVAILABLE`（HTTP 503） |

- 全部 `actions=()`、`real_input=False`、`verification="none"`、`experimental=True`，`execute` 一律抛 `DRIVER_READ_ONLY`；不截图、不读剪贴板、不调用 UIA/AX/AT-SPI 的写入或动作接口、不注入输入。
- `handrail serve --driver` 新增四个选项；在非对应平台 `build_driver` 直接报错退出（“仅在 macOS / Linux 上可用”），绝不静默回退到其它驱动。默认驱动仍是 `sandbox`。
- `--capture-app` / `--vision` / `--allow-app` / `--mobile-desktop` 等既有参数继续只适用于 Windows 驱动，跨平台驱动不会意外获得截图或输入能力。

### 2. 与 Windows UIA 一致的数据形状与上限（`drivers/a11y_tree.py`）

- 元素：`{id: "<prefix>-<n>", role, name, automation_id, runtime_id: "", is_password, enabled, offscreen, depth, bounds}`；macOS 前缀 `ax-`、Linux 前缀 `atspi-`（每帧重新编号，不承诺跨帧稳定）。`role` 归一化为与 Windows 共享的词表（`button` / `edit` / `text` / `window` / `dialog` / `menu_item` …）。
- 默认深度 10（上限 12）、最多 80 个元素（上限 200）；名称 ≤160 字符、identifier ≤64 字符；单次观察在守护线程执行、默认 3 秒超时（`run_with_timeout`，超时 → `MACOS_AX_TIMEOUT` / `LINUX_ATSPI_TIMEOUT`，驱动映射 503）。
- **密码字段**（macOS `AXSecureTextField` 角色或子角色；Linux 角色名含 `password`）名称掩码为 `••••••`、`automation_id` 清空，且**不再读取其子节点**；子句柄立即释放。
- 无名称容器（`group`/`pane`/`custom`/`title_bar`/`filler`/`scroll_area`/`split_group`/`layout_area`/`container`）不进入模型上下文，但其子节点继续遍历；单个节点 describe 失败只跳过该节点。
- 观察只把窗口标题 + 控件名称摘要放入 `untrusted_content`（≤2000 字符），继续经过 `scan_untrusted_text` 提示注入审计；不进入可信指令。

### 3. macOS 实现（`drivers/macos_probe.py`、`macos_ax.py`、`macos_ax_driver.py`）

- 仅标准库 `ctypes`：CoreFoundation 引用计数（`CFRelease`/`CFRetain`）、ApplicationServices `AXUIElementCreateSystemWide` / `AXUIElementCopyAttributeValue` / `AXUIElementGetPid` / `AXValueGetValue`（Position/Size → 边界）、CoreGraphics 窗口列表与屏幕像素尺寸。
- 权限：观察前调用 `AXIsProcessTrusted()`；未授权直接返回 `MACOS_AX_PERMISSION_DENIED` 并提示「系统设置 → 隐私与安全性 → 辅助功能」授权后重启终端。**只查询不弹窗**（不调用 `AXIsProcessTrustedWithOptions` 的提示选项）。
- `macos_permissions()` 报告 `{supported, accessibility_trusted, screen_capture, guidance}`（`CGPreflightScreenCaptureAccess` 存在时读取屏幕录制权限，不存在则为 `null`），仅用于 `handrail doctor` 状态展示。
- 树遍历从 `AXFocusedApplication` → `AXFocusedWindow`（回退 `AXMainWindow`）开始；句柄按所有权逐一 `CFRelease`（与 Windows `walk_tree` 相同的释放语义）。

### 4. Linux 实现（`drivers/linux_probe.py`、`linux_atspi.py`、`linux_atspi_driver.py`）

- `linux-atspi` 仅标准库 `ctypes`：加载 `libatspi.so.0`（或 `find_library("atspi-2")`），只读 `atspi_get_desktop` / `get_child_count` / `get_child_at_index` / `get_name` / `get_role_name` / `get_process_id` / `get_state_set` + `contains` / `get_component_iface` + `get_extents`；`libgobject` `g_object_unref` 与 `libglib` `g_free` 释放。
- 选择活动顶层窗口：遍历桌面 → 应用 → 窗口（角色 `window`/`dialog`），优先 `ACTIVE` 且 `SHOWING` 的窗口，否则首个可见窗口；进程名从 `/proc/<pid>/comm` 读取，失败回退应用名。
- 状态枚举按 AT-SPI2 稳定 ABI 假定：`ACTIVE=1`、`ENABLED=8`、`SHOWING=25`；`offscreen = not SHOWING`。若实际环境状态缺失，`SHOWING` 默认视为可见、`ACTIVE` 默认 False（退化为首个窗口）。
- 无障碍总线/运行库缺失 → `LINUX_ATSPI_UNAVAILABLE`（HTTP 503），不静默降级为空树。`linux-probe` 只读取环境变量与可选 libX11 屏幕尺寸；Wayland 无 XWayland 时屏幕尺寸如实报告不可得（`source: "unavailable"`）。

### 5. 状态暴露与 doctor

- `/api/v1/system` 的 `driver` 段由通用 `DriverCapabilities` 生成，新驱动自动如实声明 `real_input=false`、`actions=[]`、`experimental=true`。
- `handrail doctor`（JSON 的 `cross_platform` 与人类可读输出）新增：
  - `macos: {supported, probe_driver, ax_driver, ax_supported, permissions, input_preview: false, note}`；
  - `linux: {supported, probe_driver, atspi_driver, atspi_supported, session, input_preview: false, note}`。
  - 在非对应平台如实显示「不可用（仅 macOS / 仅 Linux）」。

## 后果与未覆盖

- **未在真机实测（最重要）**：本次全部实现与测试在 Windows 上完成；macOS AXUIElement/CoreGraphics 与 Linux AT-SPI2/libX11 的真实 FFI 调用、TCC 权限流程、AT-SPI 总线/角色/状态枚举、Wayland 行为**均未在目标平台运行**。安全相关的树形状化/上限/密码掩码/窗口选择/错误映射由平台无关单测 + 注入式假后端覆盖（`tests/test_cross_platform_drivers.py` 20 项 / 11 子测），真实平台表现待对应机器实测并回填支持矩阵。
- **无输入驱动**：`CGEvent` 输入预览（macOS）、X11 `XTest` 与 Wayland `XDG Desktop Portal` 输入均未实现；macOS/Linux 任务在 `act` 模式下仍会以 `DRIVER_READ_ONLY` 诚实失败。Wayland 下只尝试观察，不支持输入与全局坐标。
- **无截图/视觉输入/流式感知**：macOS/Linux 没有截图助手、OCR、视觉输入与坐标点击映射；`--vision`、`--capture-app`、`--allow-app` 等仍仅 Windows。
- **不支持多屏/混合 DPI 的坐标语义与权限引导**：未做 TCC 授权弹窗/首次引导（留给桌面壳）；Cocoa 多屏坐标、Wayland 门户、AT-SPI 多桌面的行为未测。
- **AT-SPI 状态枚举与引用计数**：枚举值依据稳定 ABI 文档假定，`g_object_unref` 释放路径未经真实运行验证；如出现泄漏/崩溃需在 Linux 真机优先修复。
- 不以“已有 macOS/Linux 驱动”宣传为跨平台可用产品：README/roadmap 均标注 Preview 与未真机实测。
