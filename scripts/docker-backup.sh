#!/usr/bin/env bash
# 为 Docker Compose 部署生成一致的资料备份：数据归档 + 配置副本 + 校验值。
# 用法：sudo bash scripts/docker-backup.sh [备份输出目录，默认 ./backups]
set -euo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ "$(id -u)" -ne 0 ]; then
  echo "请用 root 运行：sudo bash scripts/docker-backup.sh [备份目录]" >&2
  exit 1
fi
if [ ! -f .env ]; then
  echo "找不到 $ROOT_DIR/.env，请先完成 Docker Compose 配置。" >&2
  exit 1
fi
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "找不到 docker compose，请确认已安装 Docker Engine 与 Compose 插件。" >&2
  exit 1
fi

read_env() {
  sed -n "s/^[[:space:]]*$1=//p" .env | tail -n 1 | tr -d '\r'
}

DATA_DIR="$(read_env LIANGXIANG_HOST_DATA_DIR)"
DATA_DIR="${DATA_DIR:-./data}"
case "$DATA_DIR" in
  /*) ;;
  *) DATA_DIR="$ROOT_DIR/${DATA_DIR#./}" ;;
esac
if [ ! -d "$DATA_DIR" ] || [ ! -f "$DATA_DIR/liangxiang.sqlite3" ]; then
  echo "数据目录里没有找到 liangxiang.sqlite3：$DATA_DIR" >&2
  exit 1
fi
DATA_DIR="$(cd "$DATA_DIR" && pwd)"
DATA_PARENT="$(dirname "$DATA_DIR")"
DATA_NAME="$(basename "$DATA_DIR")"

OUT_DIR="${1:-$ROOT_DIR/backups}"
CREATED_OUT=0
if [ ! -d "$OUT_DIR" ]; then
  mkdir -p "$OUT_DIR"
  CREATED_OUT=1
fi
OUT_DIR="$(cd "$OUT_DIR" && pwd)"

STAMP="$(date -u +%Y%m%d-%H%M%S)"
DATA_ARCHIVE="$OUT_DIR/liangxiang-data-$STAMP.tar.gz"
ENV_COPY="$OUT_DIR/liangxiang-env-$STAMP.env"
SUMS="$OUT_DIR/liangxiang-backup-$STAMP.sha256"

WAS_RUNNING=0
restart_app() {
  if [ "$WAS_RUNNING" -eq 1 ]; then
    docker compose start app >/dev/null || true
  fi
}
trap restart_app EXIT

if docker compose ps --status running --services 2>/dev/null | grep -qx app; then
  echo "短暂停止应用容器，生成一致的资料备份…"
  docker compose stop app >/dev/null
  WAS_RUNNING=1
fi

echo "正在打包数据目录：$DATA_DIR"
tar --numeric-owner -czf "$DATA_ARCHIVE" -C "$DATA_PARENT" "$DATA_NAME"
install -m 600 .env "$ENV_COPY"
(
  cd "$OUT_DIR"
  sha256sum "$(basename "$DATA_ARCHIVE")" "$(basename "$ENV_COPY")" > "$(basename "$SUMS")"
  chmod 600 "$(basename "$SUMS")"
)

# 让执行 sudo 的普通用户也能取走备份去 scp；文件仍保持仅所有者可读写。
if [ -n "${SUDO_USER:-}" ] && id "$SUDO_USER" >/dev/null 2>&1; then
  if [ "$CREATED_OUT" -eq 1 ]; then
    chown "$SUDO_USER:" "$OUT_DIR"
  fi
  chown "$SUDO_USER:" "$DATA_ARCHIVE" "$ENV_COPY" "$SUMS"
fi

echo "备份完成："
echo "  数据归档：$DATA_ARCHIVE"
echo "  配置副本：$ENV_COPY"
echo "  校验文件：$SUMS"
echo "迁移前请用 scp 把这三个文件一起复制到新服务器；恢复前先核对校验值："
echo "  cd $(printf '%q' "$OUT_DIR") && sha256sum -c $(printf '%q' "$(basename "$SUMS")")"
echo "提示：备份含数据库哈希与作品文件，请按私密资料保管；不要提交到 Git。"
