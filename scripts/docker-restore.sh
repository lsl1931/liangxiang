#!/usr/bin/env bash
# 把由 scripts/docker-backup.sh 生成的备份恢复到指定数据目录。
# 用法：sudo bash scripts/docker-restore.sh <数据归档.tar.gz> <配置副本.env> [数据目录] [配置文件输出路径]
# 默认数据目录 /var/lib/liangxiang，默认配置文件输出 ./.env。
# 为避免误覆盖，本脚本只恢复到不存在或空的数据目录，且不会覆盖已有配置文件。
set -euo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ "$(id -u)" -ne 0 ]; then
  echo "请用 root 运行：sudo bash scripts/docker-restore.sh <数据归档> <配置副本> [数据目录] [配置输出]" >&2
  exit 1
fi
if [ "$#" -lt 2 ] || [ "$#" -gt 4 ]; then
  echo "用法：sudo bash scripts/docker-restore.sh <数据归档.tar.gz> <配置副本.env> [数据目录] [配置输出]" >&2
  exit 2
fi

DATA_ARCHIVE="$1"
ENV_BACKUP="$2"
TARGET_DATA="${3:-/var/lib/liangxiang}"
TARGET_ENV="${4:-$ROOT_DIR/.env}"

if [ ! -f "$DATA_ARCHIVE" ]; then
  echo "找不到数据归档：$DATA_ARCHIVE" >&2
  exit 1
fi
if [ ! -f "$ENV_BACKUP" ]; then
  echo "找不到配置副本：$ENV_BACKUP" >&2
  exit 1
fi
if [ -e "$TARGET_ENV" ]; then
  echo "配置文件已存在，不会覆盖：$TARGET_ENV" >&2
  echo "请先备份或移走它，或把第 4 个参数改成新的文件路径。" >&2
  exit 1
fi
if [ -d "$TARGET_DATA" ] && [ -n "$(ls -A "$TARGET_DATA" 2>/dev/null)" ]; then
  echo "目标数据目录非空，不会覆盖：$TARGET_DATA" >&2
  exit 1
fi
if [ -e "$TARGET_DATA" ] && [ ! -d "$TARGET_DATA" ]; then
  echo "目标路径不是目录：$TARGET_DATA" >&2
  exit 1
fi

MEMBERS="$(mktemp)"
STAGE=""
cleanup() {
  rm -f "$MEMBERS"
  if [ -n "$STAGE" ] && [ -d "$STAGE" ]; then
    rm -rf -- "$STAGE"
  fi
}
trap cleanup EXIT

if ! tar -tzf "$DATA_ARCHIVE" > "$MEMBERS"; then
  echo "数据归档无法读取：$DATA_ARCHIVE" >&2
  exit 1
fi
if grep -Eq '(^/|(^|/)\.\.($|/))' "$MEMBERS"; then
  echo "数据归档包含绝对路径或 ..，已拒绝解压。" >&2
  exit 1
fi
mapfile -t TOPS < <(sed 's#/.*##' "$MEMBERS" | sed '/^$/d' | sort -u)
if [ "${#TOPS[@]}" -ne 1 ] || [ -z "${TOPS[0]}" ]; then
  echo "数据归档结构不符合预期（应只有一个顶层数据目录）。" >&2
  exit 1
fi

TARGET_PARENT="$(dirname "$TARGET_DATA")"
mkdir -p "$TARGET_PARENT"
STAGE="$(mktemp -d "$TARGET_PARENT/.liangxiang-restore.XXXXXX")"
echo "先解压到临时目录并核对完整性…"
tar --numeric-owner -xzpf "$DATA_ARCHIVE" -C "$STAGE"
EXTRACTED="$STAGE/${TOPS[0]}"
if [ ! -d "$EXTRACTED" ] || [ ! -f "$EXTRACTED/liangxiang.sqlite3" ]; then
  echo "归档里没有找到 liangxiang.sqlite3，已停止恢复。" >&2
  exit 1
fi

if [ -d "$TARGET_DATA" ]; then
  rmdir "$TARGET_DATA"
fi
mv "$EXTRACTED" "$TARGET_DATA"
chmod 750 "$TARGET_DATA"
# 容器默认以 10001:10001 非 root 用户运行，必须能读写这份数据。
chown -R 10001:10001 "$TARGET_DATA"

mkdir -p "$(dirname "$TARGET_ENV")"
install -m 600 "$ENV_BACKUP" "$TARGET_ENV"

echo "恢复完成。"
echo "  数据目录：$TARGET_DATA"
echo "  配置副本：$TARGET_ENV"
echo "启动前请编辑 $TARGET_ENV，把以下地址改成新服务器的 IP 或域名："
echo "  LIANGXIANG_ADMIN_BASE_URL"
echo "  LIANGXIANG_PUBLIC_BASE_URL"
echo "并确认 LIANGXIANG_HOST_DATA_DIR 指向：$TARGET_DATA"
echo "然后在项目目录执行：sudo docker compose up -d --build"
