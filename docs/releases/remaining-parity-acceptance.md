# OpenHandrail 剩余对齐验收报告（T11 集成验证与质量收口）

日期：2026-12-28 · 包版本 `0.4.0b1` · 环境：Windows 11 / Python 3.12.10（本机进程内）
范围：remaining_parity 任务 11「集成验证与质量收口（DFX/安全/兼容/真机）」——任务 1–9 已实现，本报告只新增跨模块集成测试与质量收口证据，不改动功能代码。

> **口径声明（务必先读）**：本报告的所有性能数值与集成结论均在 **Windows 本机进程内** 用假驱动/受控输入基类/假流式引擎测得，**不包含真实语音引擎、真实视觉模型与真机（macOS / Linux / 真实桌面注入）**。本机进程内通过 ≠ 真机/真实引擎实测通过；未实测项一律显式标注，不夸大、不虚报、不泄漏。

## 一、集成验证结果（11.1）

新增 `tests/test_integration_parity.py`（标准库 `unittest`），三个跨模块端到端场景全部通过：

| 场景 | 做法 | 关键断言 | 结果 |
| --- | --- | --- | --- |
| 11.1a 感知→规划→审批→受控输入→验证闭环 | 假驱动继承 `ControlledInputBase` + `DesktopDriver`，`execute` 复用受控输入模板（逐事件复核→注入→回读验证），走 `ControlPlane` 完整 `act` 管线 | 第二步「发送」触发一次逐次审批；`pending_approval.action_hash == action_hash(task_id, step_seq, action)`，且换 `task_id`/`step_seq`/动作后哈希不同（绑定 task+step+动作）；仅审批一次后执行；任务 `completed` 且 `verification=verified`，两步均 `done+verified`；驱动实际注入 2 个事件、状态正确 | PASS |
| 11.1b MCP 写桥创建任务→控制台审批→状态查询 | `McpWriteBridgeServer` + 真实 `ControlPlane`（临时 SQLite）+ `ReadOnlyStore` + `McpSessionManager`；`session/open` → `create_task` → 控制台 `resolve_approval` → `get_task_status` | 写桥创建的任务真实入库；等待审批后由**控制台**逐次批准并完成；`get_task_status` 返回 `status` 与真实任务一致；响应不含 `api_key`/`action_hash`/`sk-`/会话 token；无会话拒绝、写桥不能代批（`WRITE_SCOPE_VIOLATION`） | PASS |
| 11.1c 语音 partial/final→草稿→用户提交 | `VoiceInputService.stream` + 假流式引擎（多帧 `final=False` + 末帧 `final=True`） | 多帧 partial + 一帧 final；仅 final 进入草稿（`你好世界`）；**final 不自动创建任务**（stream 前后 `Task` 数不变）；人工 `create_task` 后任务正常完成 | PASS |

## 二、DFX 性能实测（11.2，Windows 本机进程内）

实测由 `tests/test_integration_parity.py::DfxPerformanceTests` 输出（一次运行的代表值）：

| 指标 | 阈值 | 实测 | 结论 | 口径 |
| --- | --- | --- | --- | --- |
| 只读观察超时路径 | ≤ 3 s | 默认常量 `DEFAULT_OBSERVE_TIMEOUT = 3.0`（Windows UIA 驱动，macOS/Linux 同值 3.0） | PASS（常量级断言） | 代码常量断言；未在慢目标上实测触发时间 |
| 急停（`emergency_stop` 对活跃任务） | ≤ 50 ms | ≈ 0.15 ms（`stopped_count ≥ 1`） | PASS | Windows 本机进程内，未含真实输入注入线程抖动 |
| 剪贴板写入（mock 后端） | ≤ 500 ms | ≈ 0.019 ms | PASS | 进程内内存后端 |
| 剪贴板读取（mock 后端） | ≤ 500 ms | ≈ 0.013 ms | PASS | 进程内内存后端 |
| 语音流式帧间隔 P95 | ≤ 2 s | ≈ 0.002 ms | PASS | 假引擎，**不计真实识别耗时** |

> 说明：急停/剪贴板/语音为进程内测量，只能证明本机逻辑路径延迟远低于阈值，**不代表真机系统级（热键到注入停止、真实剪贴板 IPC、真实 ASR 推理）时延**。真实引擎与真机指标仍待回填，见第五节「未实测项」。

## 三、安全回归（11.3）

扩展 `tests/test_storage.py`（`PersistenceBoundarySecurityTests`）：

- 真实任务（含外部副作用审批）走完整管线后，任务/事件/导出/检查点 JSON 与**原始 SQLite 文件字节**中均断言不含：截图帧 `data_b64`/帧内容哨兵、剪贴板原文哨兵、语音音频哨兵、`api_key` 哨兵（`sk-acceptance-sentinel-*`）。
- 剪贴板写入哨兵原文：审计仅记录 `length`/`category`，审计表不含原文。
- 截图帧：`Observation.to_untrusted_dict()` 与 `checkpoints.capture()` 只保留元数据，无 `data_b64` 像素。
- `save_provider_settings` 强制剥离 `api_key`，落库仅 `model`/`base_url`。
- 语音音频仅内存识别、不落库（SQLite 字节不含音频哨兵）。
- `handrail` logger 采集断言：日志不含剪贴板原文/帧/密钥。
- 持久化白名单断言：`storage._PROVIDER_SETTING_FIELDS == ("model","base_url")`；`mcp_server._TASK_SUMMARY_FIELDS` 不含 `api_key`、`_STEP_FIELDS` 不含 `action_hash`；`clipboard_write.content` 不进入 `Action.to_dict()`（不落盘、不进审批哈希）。

结论：持久化边界对截图/剪贴板原文/语音音频/API Key 零泄漏，PASS。

## 四、兼容性回归（11.4）

- `tests/test_validation.py::ActionHashCompatibilityTests`：7 类旧动作（open_app/click_element/type_text/press_key/scroll/wait/click_at）在 `task_legacy_0001/step 2` 下的 `action_hash` 保持 **v1 基线常量**不变；新增 `DriverCapabilities.source_driver`/`platform` 等能力声明字段不改变旧动作哈希；`clipboard_read`/`clipboard_write` 新动作哈希正常（64 位），且 `content` 不进入 `to_dict`/哈希；未知动作字段（含 `clipboard_read.content`）一律 `INVALID_ACTION` 拒绝。PASS。
- `tests/test_storage.py::LegacyStructureCompatibilityTests`：旧格式任务/旧审批/旧事件结构可保存、读取、导出、重开库读取，不合成新字段。PASS。
- `tests/test_runtime.py::LegacyRuntimeCompatibilityTests`：稀疏旧格式任务在运行时初始化时可安全加载——旧审批不复活（`pending_approval=None`），任务以 `INTERRUPTED_BY_RESTART` 安全失败，事件为 `task.created`/`task.failed`，不崩溃、不重放。PASS。

## 五、真机能力矩阵与未实测项（11.5）

### 5.1 能力矩阵

| 能力 | 实现形态 | 本机单测/进程内 | 真机实测状态 |
| --- | --- | --- | --- |
| 跨平台感知（Windows UIA 只读） | `windows-uia` 驱动（preview） | 逻辑单测覆盖 | 仅逻辑/本机 enable 探测，真实前台控件树未回归复测 |
| macOS Accessibility（AX） | `macos-ax` 驱动 | 逻辑单测 | **未实测**（TCC 授权、AX 真机读取未跑） |
| Linux AT-SPI2 / Wayland | `linux-atspi` 驱动 | 逻辑单测 + Wayland 受限声明 | **未实测**（AT-SPI / Wayland 受限项未真机验证） |
| 受控输入注入（Windows） | `windows-input` 驱动（preview，默认关闭） | 受控输入基类逻辑单测 | **未实测真机注入**（真实窗口逐事件复核/回读未真机跑） |
| 剪贴板受控读写 | 内存后端 + 审批动作 | 单测 + 进程内时延 | 真实系统剪贴板 IPC **未实测** |
| 凭据存储 macOS Keychain | `CredentialVault` 平台后端 | 逻辑单测 | **未实测**（Keychain 真机存取未跑） |
| 凭据存储 Linux Secret Service | `CredentialVault` 平台后端 | 逻辑单测 | **未实测**（Secret Service 真机存取未跑） |
| 凭据存储 Windows | 系统凭据管理器（本机探测可用） | 单测 + doctor 探测 | 本机后端可用（doctor 显示 `windows-credential-manager`）；跨版本未实测 |
| MCP 本地 IPC 写桥 | 命名管道/Unix Socket + 会话 | 单测 + 进程内端到端 | 真实外部 MCP 客户端接入 **未实测** |
| 语音流式 ASR | `VoiceInputService` + 可插拔引擎 | 假引擎单测 + 进程内 P95 | **未实测**（真实 Vosk/本地引擎未接入测量） |
| 文档处理 Office/CSV/PDF | 隔离子进程 + diff | 逻辑单测 | **未实测真实 Office/PDF 处理** |
| 屏幕引导（编号/网格/point-and-speak） | 只读标注 + 候选合并 | 逻辑单测 | 叠加层鼠标穿透 **未真机验证** |
| 原生分发/签名/公证/自动更新 | 校验和/验签逻辑 | 逻辑单测 | 三平台安装包/签名/公证/自动更新 **均未实测** |
| 全局热键（紧急停止/唤起） | Windows `RegisterHotKey` | 单测 + doctor 探测可用 | 真实按键触发/锁屏 UAC 安全桌面 **未实测** |

### 5.2 未实测项（如实登记）

- macOS TCC 授权与 AX 真机读取；Linux AT-SPI2 真机只读与 Wayland 受限面。
- 三平台真实桌面输入注入、回读验证与多屏/混合 DPI；真实系统剪贴板 IPC。
- macOS Keychain / Linux Secret Service 真机存取。
- 真实离线 ASR 引擎（真实流式识别与 P95）、真实 TTS/语音打断。
- 真实 Office/PDF/CSV 文件处理（隔离子进程、宏拒绝、原件不变）。
- 屏幕引导叠加层真机鼠标穿透与焦点保持。
- 三平台安装包、代码签名、公证、自动更新验签与干净机安装卸载。
- 真实外部 MCP 客户端（Claude Code/WorkBuddy 等）接入兼容性。

### 5.3 `handrail doctor --json` 可用性字段（本机一次运行引用）

在 Windows 本机执行 `PYTHONPATH=src python -m handrail doctor --json`，如实输出各模块可用性（节选）：

```json
{
  "platform": "windows",
  "driver": {"id": "sandbox", "real_input": false, "semantic_verification": true},
  "platform_drivers": {
    "sandbox":        {"supported": true,  "available": true},
    "windows-probe":  {"supported": true,  "available": true},
    "windows-uia":    {"supported": true,  "available": true},
    "windows-input":  {"supported": true,  "available": true},
    "macos-ax":       {"supported": false, "available": false, "reason": "仅在 macOS 上可用"},
    "macos-input":    {"supported": false, "available": false, "reason": "仅在 macOS 上可用"},
    "linux-atspi":    {"supported": false, "available": false, "reason": "仅在 Linux 上可用"},
    "linux-input":    {"supported": false, "available": false, "reason": "仅在 Linux 上可用"}
  },
  "macos_ax":   {"supported": false, "status": "unsupported", "reason": "仅在 macOS 上可用"},
  "linux_atspi":{"supported": false, "status": "unsupported", "reason": "仅在 Linux 上可用"},
  "input_control": {"supported": true, "status": "preview", "real_input": true},
  "uia_observer":  {"supported": true, "status": "preview", "real_input": false},
  "credential_vault": {"backend": "windows-credential-manager", "persistent_keyring_enabled": true, "degraded": false},
  "voice": {"enabled": false, "state": "disabled", "engine": "none", "engine_available": false, "network": "never", "audio_persisted": false, "streaming": true},
  "emergency_stop": {"supported": true, "default_hotkey": "ctrl+alt+shift+escape", "default_hotkey_available": true},
  "summon_hotkey":  {"supported": true, "default_hotkey": "ctrl+alt+space"}
}
```

doctor 如实反映：本机仅 Windows 驱动可用、macOS/Linux 驱动标记不可用，语音默认关闭且引擎不可用、`network=never`、`audio_persisted=false`，凭据后端为 Windows 凭据管理器——与上文能力矩阵一致，无夸大。

## 六、测试执行结果

指定子集：

```bash
PYTHONPATH=src python -m unittest tests.test_integration_parity tests.test_storage tests.test_validation tests.test_runtime tests.test_safety -v
# Ran 68 tests ... OK
```

全量回归：

```bash
PYTHONPATH=src python -m unittest discover -s tests -t .
# Ran 715 tests in ~24s ... OK (skipped=27)
```

> 说明：全量首次 `discover` 曾偶发一次 `tests/test_server.py` 回环 HTTP 连接 `WinError 10053`（本机网络测试既有抖动，与本任务新增/修改无关），随后连续两次重跑均 `OK (skipped=27)`，确认稳定。

## 七、约束与说明

- 本任务**仅新增测试与验收报告**（`tests/test_integration_parity.py`、扩展 `tests/test_storage.py`/`tests/test_validation.py`/`tests/test_runtime.py` 与本文档），未改动功能代码，过程中未发现需要修复的功能 bug。
- 所有 DFX 数值为 **Windows 本机进程内** 代表值；真实引擎、真实模型、真机指标未实测，按第一节口径不得外推。
- 安全检查覆盖 SQLite 任务/事件/检查点/导出/审计/日志/原始库字节；遮罩、语音、视觉等默认关闭能力的安全默认未在本报告改动。