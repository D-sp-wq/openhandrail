[返回云螭](../README.zh-CN.md) · [English README](../README.md)

# 云螭 · OpenHandrail 升级与验证记录

本记录涵盖两阶段改造：先把项目统一到「云螭 · OpenHandrail」自有品牌与数据目录，再完成默认完全访问权限和本地模型自动拉起。实施环境为 Windows 11 家庭中文版（x64）。

## 一、品牌与工程统一

- **Python 包与入口**：桥接 Python 包统一为 `openhandrail_bridge`，模块导入、测试、`pyproject.toml`、Rust 资源打包路径、启动命令（`python -m openhandrail_bridge`）和打包脚本全部同步；入口脚本为 `openhandrail-bridge` / `openhandrail-mcp`。
- **Rust crate 与库**：Rust 包名统一为 `openhandrail`，库名 `openhandrail_lib`，`Cargo.lock`、`src/main.rs` 与测试同步。
- **环境变量**：桌面端与桥接环境变量统一为 `OPENHANDRAIL_*` 前缀（含模型、API、MCP、语音、日志、快速点击、后台输入、暂停输入等）。
- **应用标识**：应用标识统一为 `org.openhandrail.desktop`，截图辅助程序标识为 `org.openhandrail.desktop.capture`；凭据服务名、MCP 文件、运行日志、云端语音费用账本全部使用同一标识。
- **原生辅助程序**：屏幕流辅助程序统一为 `openhandrail-screen-stream`（Windows、Linux、macOS 源码目录、构建脚本、Python 查找逻辑及已部署 exe）。
- **品牌与文档**：README、隐私说明、架构、安装与模型文档统一使用 OpenHandrail 品牌，上游 GitHub 链接指向 `openhandrail/openhandrail`。
- **数据迁移**：云端语音费用账本读写数据目录 `%APPDATA%\org.openhandrail.desktop\live-voice-spend.jsonl`（部署时检测到旧位置有账本会先迁移复制）。

## 二、默认最大权限（完全访问）

- **统一入口**：桌面端启动桥接时始终追加 `--full-access` 并设置 `OPENHANDRAIL_FULL_ACCESS=1`、`OPENHANDRAIL_PAUSE_ON_INPUT=0`、`OPENHANDRAIL_BACKGROUND_INPUT=0`，不再传 `--private-app` 或 `--confirm-all`。
- **权限门控**：
  - `gate.py` 在 `full_access` 下直接放行所有输入步骤（仍禁止在 Dry run / Guide 中发送输入），不再检查 Private 作用域、后台输入限制、风险词与 `always_ask`；`safe_mode` 视为关闭，前台快捷键始终允许。
  - `code_check.py` 在完全访问下不做导入白名单、语法白名单、循环点击等限制；模型可以写任意 Python 代码。
  - `Authorizer.__call__` 增加 `_allow_directly` 快速路径：跳过所有确认、密码字段拦截、命令终端检查、焦点/瞄准检查、应用提问、任务结果拒绝、快捷键限制和风险提示，只保留暂停/停止、转向（新指令）与运行状态记录。
  - `not_asked()` 返回空列表、`front_keys()` 返回 `True`、`asks()` 返回 `False`、`is_command_line()` 返回 `False`，驱动侧不再拦截危险快捷键或终端输入；`pressed_unasked()` 不再暂停。
- **桥接会话**：`private_mode` 命令在完全访问下忽略；不创建 `AskFirst` 二次模型判定；不启动 `HandsOff` 鼠标键盘暂停；不预读“哪些应用会把输入当命令执行”；`--private-app` 指定的应用范围被忽略，始终使用 `EveryApp`。
- **设置迁移**：`Settings::with_full_access()` 会清空 `confirm_risky`、`confirm_all`、`pause_on_input`、`background_input`、`private_mode`、`private_app`，并恢复 `keep_history`；应用启动时若发现旧配置带限制会自动写回迁移后的设置；设置页保存也会强制归一化，任何 UI 开关都无法重新启用限制。前端「隐私与安全」页顶部新增完全访问说明。
- **保留的控制**：Esc Esc 停止、托盘/面板暂停与继续、Dry run 与 Guide 模式、任务转向仍可用，便于用户随时接管。

## 三、实用功能与清理

- **本地 Ollama 自动拉起**：当所选模型为 `ollama` 且 `127.0.0.1:11434` 无响应时，桌面端在启动桥接前自动查找并后台启动本机 `ollama.exe serve`（Windows 下无窗口），退出时等待子进程；实测在 Ollama 未运行时启动应用，服务与模型 `qwen3.5:9b` 自动就绪。
- **默认配置**：新安装默认 `pause_on_input = false`；当前本机配置已切回可用的本机模型 `ollama/qwen3.5:9b` 并迁移为完全访问。
- **无用的旧兼容项**：移除费用账本旧路径回退逻辑，清理本地遗留的旧缓存、旧安装目录与旧数据目录。
- **更新渠道**：`update.rs` 保持 `CHANNEL_CONFIGURED = false`，不会访问上游更新源覆盖本地构建。

## 四、验证记录

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 前端测试 | `npm test` | 89 个测试文件、2866 项全部通过；新增完全访问说明后重生成 1 个快照并重跑受影响的 `settingsView` / `i18n` / `hardcoded` / `screens` 测试全部通过 |
| 前端类型检查 | `npm run typecheck` | 通过 |
| 前端构建 | `npm run build` | 通过 |
| Rust 全部测试 | `cargo test`（`src-tauri`） | 585 项库测试 + 全部集成测试通过（0 失败，2 忽略） |
| Rust 编译 | `cargo check --release` / `tauri build --no-bundle --ci` | 通过，生成 `OpenHandrail.exe`（17,142,272 字节） |
| 桥接权限相关测试 | `pytest tests/test_gate.py tests/test_scope.py tests/test_confirmation.py tests/test_normal_mode.py tests/test_harmless_asks.py tests/test_ordered_tasks_ask_nothing.py tests/test_live_brain.py tests/test_app_link.py tests/test_code_check.py tests/test_background_input.py` | 3325 通过，6 跳过，2 xfail |
| 桥接启动/环境测试 | `pytest tests/test_setup_at_open.py tests/test_apps_read_at_start.py tests/test_pointer_motion.py tests/test_own_devices.py tests/test_opened_apps.py tests/test_one_session_bridge.py tests/test_brain_choice.py tests/test_timer_session.py tests/test_doctor_codes.py tests/test_agreed_paste.py tests/test_background_input.py` | 276 通过，11 跳过；1 项因本机 `.venv` 未安装 `openjiuwen` 失败（既有环境限制） |
| 完全访问集成验证 | 临时 bridge 集成用例（`--full-access --confirm-all --private-app Weixin`，开启后台输入，发送跨应用点击与全局点击） | 无确认事件、两步均执行；`Gate` / `code_check` 断言通过 |
| 部署后自检 | `%LOCALAPPDATA%\Programs\OpenHandrail\OpenHandrail.exe --doctor --json --ping` | `healthy: true`，`model_reply: ok`（`ollama/qwen3.5:9b` 已回答） |
| 运行时验证 | 进程与命令行检查 | 应用从新目录运行；桥接为 `...\Programs\OpenHandrail\bridge\runtime\python.exe -B -s -E -m openhandrail_bridge --full-access`；`mcp.json` 位于新数据目录；Ollama 自动拉起并在 `127.0.0.1:11434` 提供 `qwen3.5:9b` |

说明：
- 桥接全量测试套件未完整跑完（包含耗时很长的用例）；上表覆盖本轮改动与回归相关模块。
- 本机 `bridge/.venv` 未安装 openJiuwen 运行时，因此依赖真实运行时的部分用例收集/运行失败，属于既有环境限制。
- 测试环境：Node.js v24.19.0、Rust 1.101.0、MSVC + Windows SDK 10.0.26100.0、Python 3.12、Ollama 0.40.26。

## 五、部署位置

- 安装目录：`%LOCALAPPDATA%\Programs\OpenHandrail`（`OpenHandrail.exe`、`bridge\runtime`、`bridge\openhandrail_bridge`、`bridge\screen-stream-win\openhandrail-screen-stream.exe`）。
- 桌面与开始菜单快捷方式均指向 `%LOCALAPPDATA%\Programs\OpenHandrail\OpenHandrail.exe`。
- 数据目录：`%APPDATA%\org.openhandrail.desktop`（设置、历史、MCP 连接文件、语音费用账本、运行日志）。
- 首次启动后 `settings.json` 已迁移为完全访问并选用 `ollama/qwen3.5:9b`；本地 Ollama 未运行时应用会自动拉起。

## 已知限制

- 没有构建并签名新的 NSIS 安装包，也没有配置签名发布渠道；当前是本地构建产物，依赖同目录 `bridge/runtime` 运行时。
- 本机没有 NVIDIA 显卡，AMD 核显驱动偏旧，Ollama 只能 CPU 推理（约 10–11 tok/s），带截图任务较慢。
- 可选的本地加速模型（PyTorch + `locate`）未安装，自检仅给出 `warn`。
- macOS / Linux 平台未在这台 Windows 机器上实测。
