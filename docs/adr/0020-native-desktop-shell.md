# ADR 0020 原生桌面壳与置顶胶囊

状态：Preview，关联 [Issue #7](https://github.com/D-sp-wq/openhandrail/issues/7) 和 M4。

[ADR 0021](0021-capsule-input-guide-revision.md) 扩展了下述首版范围，增加 Windows 可选真实桌面授权和高亮信号。

## 选型与范围

[Tauri 2 的 Windows 构建前提](https://v2.tauri.app/start/prerequisites/)包括 Rust 与 MSVC 工具链。本机只有 Node、Python、WebView2 和 .NET Framework 编译器。
本轮选用 Electron，复用 React 控制台，直接验证原生窗口、系统托盘和跨进程退出。代价是额外分发 Chromium 和 Node，体积更大，需持续更新运行时。未完成 Tauri 实测，保留后续比较。浏览器版和 Python 核心不引入 Electron 依赖。

## 边界

| 关注点 | 浏览器模式 | 桌面模式 |
| --- | --- | --- |
| 生命周期 | 用户启动 serve | 单实例桌面应用启动自己的 Python 子进程，由系统分配回环端口。父进程关闭管道即停服，服务退出时壳同步退出，禁止重放任务 |
| 网络 | Host、Origin、Sec-Fetch-Site、CSP、无 CORS | 沿用同一服务，窗口只允许当前服务源，禁止外部导航、弹窗和下载 |
| 操作与审批 | 同源 HTTP | 复用同一 API 和审批卡，窗口桥只做界面控制，不传任务、凭据或审批指令 |
| 数据 | CLI 默认目录 | 桌面实例使用独立数据目录，防止并发服务恢复同一数据库。渲染会话仅内存 |
| 热键与停止 | Windows Python 热键 | 保留 Python 的 Windows 紧急停止和唤起注册。唤起只显示窗口，Esc 优先取消录音、停止当前任务，空闲时隐藏 |

按 [Electron 安全建议](https://www.electronjs.org/docs/latest/tutorial/security) 启用上下文隔离、沙盒，关闭 Node 集成。桌面入口固定沙盒，不接受命令行转发驱动权限。禁止自动下载更新。签名、macOS 公证和公开分发需独立验证。

## 热键与进程协议

子进程向标准输出写入端口、语音就绪标识和按住说话热键注册结果。壳只接受合法端口号，自行拼出固定回环地址。后续只处理 `summon`、`talk-start`、`talk-end` 三种固定事件。父进程不从标准输入向服务传递任务命令，管道关闭触发停服。启动超时为 45 秒，退出时留 6 秒完成正常清理，之后请求结束子进程。

Windows 全局按住说话需要本地模型就绪和单独的 `OPENHANDRAIL_DESKTOP_PTT=1`。注册 Ctrl+Alt+V 后，只在命中该组合键的时间段内检查这三个键是否仍按下。没有键盘钩子，不记录按键。窗口获得焦点后复用 [ADR 0019](0019-offline-voice.md) 的录音和草稿逻辑。浏览器授权由桌面原生对话框替代，关闭应用后失效。

## 验证

Windows x64 已构建 NSIS，使用临时用户数据目录启动开发版及打包目录中的 EXE，验证跨源拒绝、置顶、输入、审批、停止、隐藏与唤起、完整控制台和退出后端口释放。详见[复现步骤与限制](../desktop.md)。未安装到用户系统，未执行签名、自动更新或卸载测试。
