# OpenHandrail 一键安装（Windows PowerShell）
#
# 用法（在仓库根目录打开 PowerShell）：
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
# 上面的 Bypass 只对这一次运行生效，不修改系统执行策略。
#
# 它会做：检测 Python >= 3.11 与 Node.js → 创建 .venv → 以可编辑模式安装
# Python 包 → 构建 Web 控制台 → 运行 `handrail doctor` 自检 → 打印启动命令
# 与全局热键说明。可重复运行（幂等）：已存在的 .venv 与构建产物会被复用/更新。
#
# 安全边界：
#   - 只从 PyPI / npm 官方注册表拉取本项目声明的依赖，不下载来路不明的二进制；
#   - 不修改系统级设置、不写注册表、不静默提权（不需要管理员权限）；
#   - 不收集任何数据；安装后默认仍是确定性沙盒，不碰真实桌面。
# 说明：当前没有代码签名的安装包，Windows 可能对未签名程序给出 SmartScreen
# 提示；本脚本是从源码安装的受支持路径，不绕过任何系统安全提示。

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Fail([string]$Message, [string]$Next) {
    Write-Host ""
    Write-Host "✗ 安装未完成：$Message" -ForegroundColor Red
    Write-Host "  下一步：$Next"
    Write-Host "  更多排查见 docs/install.md"
    exit 1
}

function Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message"
}

if (-not (Test-Path "pyproject.toml")) {
    Fail "没有找到 pyproject.toml（当前目录：$Root）。" "请在 openhandrail 仓库内运行本脚本。"
}

# --- 1. Python >= 3.11 -------------------------------------------------------
Step "检测 Python（需要 >= 3.11）"
$PythonCmd = $null
$PythonArgs = @()
foreach ($candidate in @(@("py", "-3.13"), @("py", "-3.12"), @("py", "-3.11"), @("python", $null), @("python3", $null))) {
    $exe = $candidate[0]
    $arg = $candidate[1]
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    $probeArgs = @()
    if ($arg) { $probeArgs += $arg }
    $probeArgs += @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)")
    # py 启动器找不到候选版本时会往 stderr 报错，在 Stop 策略下会中断脚本，这里临时降级为 Continue 再按退出码判断
    $probeEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $exe @probeArgs 2>$null
    $probeExit = $LASTEXITCODE
    $ErrorActionPreference = $probeEap
    if ($probeExit -eq 0) {
        $PythonCmd = $exe
        if ($arg) { $PythonArgs = @($arg) }
        break
    }
}
if (-not $PythonCmd) {
    Fail "未找到 Python 3.11 或更高版本。" "从 https://www.python.org/downloads/ 安装 Python 3.11+（勾选 Add python.exe to PATH）后重新运行本脚本。"
}
$versionArgs = $PythonArgs + @("--version")
Write-Host "    使用 $PythonCmd $($PythonArgs -join ' ')（$(& $PythonCmd @versionArgs 2>&1)）"

# --- 2. Node.js（构建控制台需要；已有构建产物时可跳过） ----------------------
Step "检测 Node.js（构建控制台需要，推荐 24+）"
$HasNode = [bool](Get-Command node -ErrorAction SilentlyContinue) -and [bool](Get-Command npm.cmd -ErrorAction SilentlyContinue)
if ($HasNode) {
    Write-Host "    使用 node $(node --version)，npm $(npm.cmd --version)"
} elseif (Test-Path "apps\console\dist\index.html") {
    Write-Host "    未找到 Node.js，但已有控制台构建产物，将跳过前端构建。"
} else {
    Fail "未找到 Node.js / npm，且没有现成的控制台构建产物。" "从 https://nodejs.org 安装 Node.js 24+ 后重新运行本脚本。"
}

# --- 3. 虚拟环境 + Python 包 -------------------------------------------------
Step "创建虚拟环境 .venv 并安装 Python 包"
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $venvArgs = $PythonArgs + @("-m", "venv", ".venv")
    & $PythonCmd @venvArgs
    if ($LASTEXITCODE -ne 0) {
        Fail "创建 .venv 失败。" "确认所选 Python 完整安装（包含 venv 模块），然后重试。"
    }
} else {
    Write-Host "    .venv 已存在，复用。"
}
& $VenvPython -m pip install --disable-pip-version-check -e .
if ($LASTEXITCODE -ne 0) {
    Fail "pip 安装失败。" "检查网络与 PyPI 可达性后重试；本项目运行时零第三方依赖，失败通常是网络问题。"
}

# --- 4. 构建控制台 -----------------------------------------------------------
if ($HasNode) {
    Step "安装前端依赖并构建控制台（npm ci + build）"
    & npm.cmd --prefix apps/console ci
    if ($LASTEXITCODE -ne 0) {
        Fail "npm ci 失败。" "检查网络与 npm 注册表可达性后重试；依赖版本以 apps/console/package-lock.json 为准。"
    }
    & npm.cmd --prefix apps/console run build
    if ($LASTEXITCODE -ne 0) {
        Fail "控制台构建失败。" "把上面的报错发到 GitHub Issues，并附 node --version 输出。"
    }
}

# --- 5. 自检 -----------------------------------------------------------------
Step "运行环境自检 handrail doctor"
& $VenvPython -m handrail doctor
if ($LASTEXITCODE -ne 0) {
    Fail "doctor 自检未通过。" "对照 docs/install.md 的「doctor 输出解读」逐项处理后重试。"
}

Write-Host @"

✓ 安装完成。接下来：

  免 Key 先体验（沙盒，不联网、不碰真实桌面）：
    .venv\Scripts\handrail demo

  启动控制台（仅绑定 127.0.0.1）：
    .venv\Scripts\handrail serve
    然后打开 http://127.0.0.1:8787

  全局热键（serve 运行时生效）：
    Ctrl+Alt+Space            唤起悬浮模式（仅打开页面，不能批准/执行）
    Ctrl+Alt+Shift+Escape     紧急停止所有活跃任务（只停不启）
    若与输入法等软件冲突，可用 --summon-hotkey / --stop-hotkey 改键或 off 关闭。

  配置自己的模型：启动后在控制台「模型设置」中填写；不配置也能用演示 Provider。
  常见问题与故障排查：docs/install.md
"@
