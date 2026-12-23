#!/usr/bin/env bash
# 亮相 · Ubuntu 一键安装 / 升级脚本
# 用法（root）：bash deploy/install.sh [包含 run.py、app/、web/、vendor/ 的目录]
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "请用 root 运行：sudo bash $0 [发布目录]" >&2
  exit 1
fi

SOURCE_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
APP_ROOT="/opt/liangxiang"
ENV_DIR="/etc/liangxiang"
ENV_FILE="$ENV_DIR/liangxiang.env"
DATA_DIR="/var/lib/liangxiang"
SERVICE_USER="liangxiang"
PYTHON_BIN="${PYTHON_BIN:-/usr/bin/python3}"

for required in run.py app/server.py web/index.html vendor/waitress/__init__.py deploy/liangxiang.service; do
  if [ ! -e "$SOURCE_DIR/$required" ]; then
    echo "发布目录缺少 $required：$SOURCE_DIR" >&2
    exit 1
  fi
done

if [ ! -x "$PYTHON_BIN" ]; then
  echo "找不到 Python：$PYTHON_BIN（需要 Python 3.11 或更高版本）" >&2
  exit 1
fi

if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin --no-create-home "$SERVICE_USER"
  echo "已创建专用系统账号 $SERVICE_USER"
fi

# 首次安装时生成环境配置；升级时绝不覆盖已有配置。
install -d -m 0750 -o root -g root "$ENV_DIR"
if [ ! -f "$ENV_FILE" ]; then
  ADMIN_PORT="${ADMIN_PORT:-8787}"
  PUBLIC_PORT="${PUBLIC_PORT:-80}"
  if [ -z "${ADMIN_BASE_URL:-}" ] || [ -z "${PUBLIC_BASE_URL:-}" ]; then
    echo "首次安装必须显式设置 ADMIN_BASE_URL 和 PUBLIC_BASE_URL，例如：" >&2
    echo "  sudo env ADMIN_BASE_URL=http://你的服务器IP:8787 PUBLIC_BASE_URL=http://你的服务器IP bash deploy/install.sh ." >&2
    exit 1
  fi
  COOKIE_SECURE="${COOKIE_SECURE:-false}"
  (
    umask 077
    cat >"$ENV_FILE" <<EOF
PYTHONUTF8=1
PYTHONUNBUFFERED=1
PYTHONDONTWRITEBYTECODE=1
LIANGXIANG_DATA_DIR=$DATA_DIR
LIANGXIANG_ADMIN_HOST=0.0.0.0
LIANGXIANG_ADMIN_PORT=$ADMIN_PORT
LIANGXIANG_ADMIN_BASE_URL=$ADMIN_BASE_URL
LIANGXIANG_PUBLIC_HOST=0.0.0.0
LIANGXIANG_PUBLIC_PORT=$PUBLIC_PORT
LIANGXIANG_PUBLIC_BASE_URL=$PUBLIC_BASE_URL
LIANGXIANG_COOKIE_SECURE=$COOKIE_SECURE
EOF
  )
  echo "已生成 $ENV_FILE（权限 600）"
else
  echo "保留已有配置 $ENV_FILE"
fi

# 程序文件由 root 拥有、普通账号只读，避免被上传内容影响。
install -d -m 0755 -o root -g root "$APP_ROOT"
for dir in app web vendor deploy; do
  rm -rf "$APP_ROOT/$dir"
  cp -a "$SOURCE_DIR/$dir" "$APP_ROOT/$dir"
done
install -m 0644 -o root -g root "$SOURCE_DIR/run.py" "$APP_ROOT/run.py"
chown -R root:root "$APP_ROOT"
chmod -R go-w "$APP_ROOT"

# 数据、SQLite 与临时解压区只有专用账号可读写。
if [ ! -d "$DATA_DIR" ]; then
  install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_USER" "$DATA_DIR"
fi
chown -R "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"
chmod 0750 "$DATA_DIR"

install -m 0644 -o root -g root "$SOURCE_DIR/deploy/liangxiang.service" /etc/systemd/system/liangxiang.service
systemctl daemon-reload
systemctl enable liangxiang.service >/dev/null
systemctl restart liangxiang.service

# 等待服务绑定端口并做本机健康检查。
sleep 1.3
if ! systemctl is-active --quiet liangxiang.service; then
  echo "服务没有正常启动，最近日志：" >&2
  journalctl -u liangxiang.service -n 40 --no-pager >&2 || true
  exit 1
fi

"$PYTHON_BIN" - <<'PY'
import os
import time
import urllib.error
import urllib.request

env = {}
with open("/etc/liangxiang/liangxiang.env", encoding="utf-8") as handle:
    for line in handle:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key] = value

admin_port = env.get("LIANGXIANG_ADMIN_PORT", "8787")
public_port = env.get("LIANGXIANG_PUBLIC_PORT", "80")
last_error = None
for _ in range(30):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{admin_port}/api/health", timeout=1.2) as response:
            body = response.read().decode("utf-8")
            if response.status == 200 and '"ok":true' in body:
                break
    except Exception as exc:
        last_error = exc
        time.sleep(0.2)
else:
    raise SystemExit(f"管理后台健康检查失败：{last_error}")

try:
    urllib.request.urlopen(f"http://127.0.0.1:{public_port}/", timeout=1.2)
except urllib.error.HTTPError as exc:
    if exc.code != 404:
        raise SystemExit(f"公开预览服务异常：HTTP {exc.code}")
except Exception as exc:
    raise SystemExit(f"公开预览健康检查失败：{exc}")
print("健康检查通过：管理后台与公开预览服务都在运行。")
PY

echo
echo "亮相已部署到 $APP_ROOT"
echo "下一步：为管理员设置初始口令（不会在命令历史中留下口令）："
echo "  printf '%s\\n' '你的至少10位强口令' | sudo -u $SERVICE_USER env LIANGXIANG_DATA_DIR=$DATA_DIR $PYTHON_BIN $APP_ROOT/run.py set-password --stdin"
echo "然后打开配置文件中 LIANGXIANG_ADMIN_BASE_URL 对应的地址登录。"
