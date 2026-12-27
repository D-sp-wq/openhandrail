#!/usr/bin/env bash
# OpenHandrail 一键安装（macOS / Linux）
#
# 用法（在仓库根目录或任意目录均可）：
#   bash scripts/install.sh
#
# 它会做：检测 Python >= 3.11 与 Node.js → 创建 .venv → 以可编辑模式安装
# Python 包 → 构建 Web 控制台 → 运行 `handrail doctor` 自检 → 打印启动命令。
# 可重复运行（幂等）：已存在的 .venv 与构建产物会被复用/更新。
#
# 安全边界：
#   - 只从 PyPI / npm 官方注册表拉取本项目声明的依赖，不下载来路不明的二进制；
#   - 不修改系统级设置、不写 shell 配置、不静默提权（不用 sudo）；
#   - 不收集任何数据；安装后默认仍是确定性沙盒，不碰真实桌面。
# 说明：当前没有签名/公证的安装包，本脚本是从源码安装的受支持路径。
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT" || exit 1

fail() {
  echo "" >&2
  echo "✗ 安装未完成：$1" >&2
  echo "  下一步：$2" >&2
  echo "  更多排查见 docs/install.md" >&2
  exit 1
}

step() { echo ""; echo "==> $1"; }

[ -f pyproject.toml ] || fail "没有找到 pyproject.toml（当前目录：$ROOT）。" "请在 openhandrail 仓库内运行本脚本。"

# --- 1. Python >= 3.11 -------------------------------------------------------
step "检测 Python（需要 >= 3.11）"
PYTHON=""
for candidate in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PYTHON="$candidate"
      break
    fi
  fi
done
[ -n "$PYTHON" ] || fail "未找到 Python 3.11 或更高版本。" \
  "从 https://www.python.org/downloads/ 安装 Python 3.11+ 后重新运行本脚本。"
echo "    使用 $PYTHON（$("$PYTHON" --version 2>&1)）"

# --- 2. Node.js（构建控制台需要；已有构建产物时可跳过） ----------------------
step "检测 Node.js（构建控制台需要，推荐 24+）"
HAS_NODE=0
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
  HAS_NODE=1
  echo "    使用 node $(node --version)，npm $(npm --version)"
else
  if [ -f apps/console/dist/index.html ]; then
    echo "    未找到 Node.js，但已有控制台构建产物，将跳过前端构建。"
  else
    fail "未找到 Node.js / npm，且没有现成的控制台构建产物。" \
      "从 https://nodejs.org 安装 Node.js 24+ 后重新运行本脚本。"
  fi
fi

# --- 3. 虚拟环境 + Python 包 -------------------------------------------------
step "创建虚拟环境 .venv 并安装 Python 包"
if [ ! -x .venv/bin/python ]; then
  "$PYTHON" -m venv .venv || fail "创建 .venv 失败。" \
    "确认 Python 自带 venv 模块（Debian/Ubuntu 可能需要先装 python3-venv 包），然后重试。"
else
  echo "    .venv 已存在，复用。"
fi
.venv/bin/python -m pip install --disable-pip-version-check -e . \
  || fail "pip 安装失败。" "检查网络与 PyPI 可达性后重试；本项目运行时零第三方依赖，失败通常是网络问题。"

# --- 4. 构建控制台 -----------------------------------------------------------
if [ "$HAS_NODE" = "1" ]; then
  step "安装前端依赖并构建控制台（npm ci + build）"
  npm --prefix apps/console ci \
    || fail "npm ci 失败。" "检查网络与 npm 注册表可达性后重试；依赖版本以 apps/console/package-lock.json 为准。"
  npm --prefix apps/console run build \
    || fail "控制台构建失败。" "把上面的报错发到 GitHub Issues，并附 node --version 输出。"
fi

# --- 5. 自检 -----------------------------------------------------------------
step "运行环境自检 handrail doctor"
.venv/bin/python -m handrail doctor \
  || fail "doctor 自检未通过。" "对照 docs/install.md 的「doctor 输出解读」逐项处理后重试。"

cat <<'EOF'

✓ 安装完成。接下来：

  免 Key 先体验（沙盒，不联网、不碰真实桌面）：
    .venv/bin/handrail demo

  启动控制台（仅绑定 127.0.0.1）：
    .venv/bin/handrail serve
    然后打开 http://127.0.0.1:8787

  全局热键（当前仅 Windows 可用，macOS/Linux 尚未实现）：
    Ctrl+Alt+Space            唤起悬浮模式（仅打开页面，不能批准/执行）
    Ctrl+Alt+Shift+Escape     紧急停止所有活跃任务（只停不启）

  配置自己的模型：启动后在控制台「模型设置」中填写；不配置也能用演示 Provider。
  常见问题与故障排查：docs/install.md
EOF
