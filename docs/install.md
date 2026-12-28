# 安装与故障排查

OpenHandrail 目前是 v0.4 Beta 预览（v0.4.0-beta.1），**没有代码签名（Windows）/ 公证（macOS）的安装包**，
也没有自动更新。受支持的安装方式是从源码一键脚本安装；默认运行确定性沙盒，
不读取、不控制真实桌面。

## 三分钟上手

前置：Python 3.11+、Node.js 24+（构建控制台需要；已有构建产物时可跳过）。

```bash
git clone https://github.com/D-sp-wq/openhandrail.git
cd openhandrail
```

Windows（PowerShell，`Bypass` 只对这一次运行生效，不改系统策略）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

macOS / Linux：

```bash
bash scripts/install.sh
```

脚本会检测 Python/Node、创建 `.venv`、安装 Python 包、构建控制台、
运行 `handrail doctor` 自检，并打印启动命令。可重复运行（幂等）。
它只从 PyPI / npm 官方注册表拉取本项目声明的依赖，不下载来路不明的二进制，
不修改系统级设置，不静默提权（不需要管理员 / sudo）。

装好后：

```bash
# 免 Key 先体验（沙盒，不联网、不碰真实桌面）
.venv/bin/handrail demo            # Windows: .venv\Scripts\handrail demo

# 启动控制台（仅绑定 127.0.0.1），然后打开 http://127.0.0.1:8787
.venv/bin/handrail serve           # Windows: .venv\Scripts\handrail serve
```

首次打开直接进入任务工作区。在沙盒中可点击「免 Key 一键体验」。
演示模型只支持内置任务。使用其他模型时，在「模型设置」中配置并测试连接，
返回任务页选择模型后提交。普通任务页记住提交时的服务标识、模型名、服务来源和配置版本，不保存密钥；
重新打开时若配置变化或该服务未配置则回到演示模型。

全局热键（当前仅 Windows，`serve` 运行时生效）：

| 热键 | 作用 |
| --- | --- |
| `Ctrl+Alt+Space` | 唤起悬浮模式（仅打开本机页面，不能创建/批准/执行任务） |
| `Ctrl+Alt+Shift+Escape` | 紧急停止所有活跃任务（只停不启） |

## Release 附件校验（SHA256）

没有签名时，完整性靠 SHA256 清单兜底：它只能证明文件与维护者发布的一致，
不能替代代码签名。维护者发布时生成清单随附件上传：

```bash
python scripts/checksums.py generate <附件文件...>
```

用户下载附件与 `SHA256SUMS` 到同一目录后校验：

```bash
python scripts/checksums.py verify SHA256SUMS
# 或用系统命令交叉校验：
sha256sum -c SHA256SUMS            # Linux
shasum -a 256 -c SHA256SUMS        # macOS
Get-FileHash <文件> -Algorithm SHA256   # Windows PowerShell，人工比对
```

校验失败说明文件损坏或与发布版本不一致，**不要运行**，重新从官方仓库下载。

## doctor 输出解读

`handrail doctor`（加 `--json` 输出结构化结果）不联网、不截屏，逐项报告：

| 项目 | 正常表现 | 异常时怎么办 |
| --- | --- | --- |
| 驱动 | 默认 `sandbox`（确定性沙盒） | 非 Windows 选择 `windows-*` 驱动会报错退出，改回默认 |
| 控制台 | 构建产物存在 | 缺失时重跑安装脚本，或手动 `npm --prefix apps/console ci && npm --prefix apps/console run build` |
| 数据目录 | 用户数据目录下 `OpenHandrail` 可写 | 用 `--data-dir` 或环境变量 `OPENHANDRAIL_DATA_DIR` 换到可写目录 |
| 网络边界 | 仅 `127.0.0.1` 回环 | 这是设计边界，不是故障；不要试图绑定 `0.0.0.0` |
| 凭据状态 | Windows 显示凭据管理器可用；macOS/Linux 显示 `session-memory` | 后者是当前实现边界：重启需重新输入 Key，见 README |
| 紧急停止 / 唤起热键 | Windows 显示默认组合键是否可用 | 被占用见下文「热键冲突」；非 Windows 显示不支持属正常 |

## 常见问题

### 热键冲突（与输入法等软件抢键）

`Ctrl+Alt+Space` 可能与部分输入法/启动器冲突。注册失败时 `serve` 会打印警告
并继续运行（不会静默换键），控制台停止按钮始终可用。改键或关闭：

```bash
handrail serve --summon-hotkey ctrl+alt+f9     # 改唤起键
handrail serve --summon-hotkey off             # 关闭唤起键（可手动打开 /?overlay=1）
handrail serve --stop-hotkey ctrl+alt+shift+f9 # 改紧急停止键
handrail serve --stop-hotkey off               # 关闭紧急停止键（不推荐）
```

两个热键设成同一组合时启动报错（退出码 2），改成不同组合即可。

### 端口占用（8787 被占）

启动报地址已被占用时，换一个端口：`handrail serve --port 8899`，
然后打开 `http://127.0.0.1:8899`。控制台只允许绑定 `127.0.0.1` / `localhost`。

### PowerShell 提示脚本被禁止运行

用文档里的一次性写法：`powershell -ExecutionPolicy Bypass -File scripts\install.ps1`。
不要为了装本项目去改系统级执行策略。

### Windows SmartScreen 提示

当前没有代码签名，从源码脚本安装不涉及未签名安装包；若你运行的是
Release 附件，先按上文做 SHA256 校验，校验通过再决定是否运行，
不要无条件绕过系统提示。

### pip / npm 安装失败

本项目 Python 运行时零第三方依赖，失败通常是网络或注册表可达性问题。
确认能访问 PyPI / npm 后重跑安装脚本即可（幂等）。前端依赖版本以
`apps/console/package-lock.json` 为准，不要手动改锁文件。

### Python / Node 版本不够

Python 需 3.11+，Node 推荐 24+。脚本检测不到合格版本会明确报错并给出
下载地址；装好后重跑脚本。Windows 装 Python 时勾选 “Add python.exe to PATH”。

### 控制台打不开 / 一直转圈

先确认 `handrail serve` 还在运行、地址是 `http://127.0.0.1:8787`
（改过端口则用新端口）；再跑 `handrail doctor` 看控制台构建产物是否缺失；
仍不行把 doctor 的 `--json` 输出附到 GitHub Issues。
