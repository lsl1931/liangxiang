from __future__ import annotations

import argparse
import getpass
import logging
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent
VENDOR_DIR = ROOT_DIR / "vendor"
if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))


def _config():
    from app.config import load_config

    return load_config()


def command_serve(_args: argparse.Namespace) -> int:
    from app.server import configure_logging
    from app.server import run_servers

    configure_logging(verbose=True)
    config = _config()
    run_servers(config)
    return 0


def command_set_password(args: argparse.Namespace) -> int:
    from app.auth import set_admin_password
    from app.auth import validate_password
    from app.config import ensure_data_dirs
    from app.db import db_session
    from app.db import init_db

    config = _config()
    ensure_data_dirs(config)
    init_db(config)
    if args.stdin:
        raw = sys.stdin.readline().rstrip("\r\n")
        if not raw:
            print("没有从标准输入读到口令。", file=sys.stderr)
            return 2
        try:
            password = validate_password(raw)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        first = getpass.getpass("设置管理口令（至少 10 个字符）：")
        try:
            validate_password(first)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        second = getpass.getpass("再输入一次：")
        if first != second:
            print("两次输入不一致，没有修改。", file=sys.stderr)
            return 2
        password = first
    with db_session(config) as conn:
        set_admin_password(conn, password)
        conn.execute("DELETE FROM sessions")
    print("管理口令已设置，旧登录会话已全部退出。")
    return 0


def command_doctor(_args: argparse.Namespace) -> int:
    from app.auth import has_admin
    from app.config import ensure_data_dirs
    from app.db import db_session
    from app.db import init_db

    config = _config()
    ensure_data_dirs(config)
    init_db(config)
    with db_session(config) as conn:
        ready = has_admin(conn)
        count = conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"]
    print(f"数据目录：{config.data_dir}")
    print(f"管理口令：{'已设置' if ready else '未设置'}")
    print(f"作品数量：{count}")
    print(f"管理后台地址：{config.admin_base_url}")
    print(f"公开预览地址：{config.public_base_url}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="亮相 · 网页展示资料托管与预览平台")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="同时启动管理后台与公开预览服务")
    serve.set_defaults(func=command_serve)
    setpw = sub.add_parser("set-password", help="设置或重置管理口令")
    setpw.add_argument("--stdin", action="store_true", help="从标准输入读取一行口令（用于自动化部署）")
    setpw.set_defaults(func=command_set_password)
    doctor = sub.add_parser("doctor", help="检查数据目录和初始化状态")
    doctor.set_defaults(func=command_doctor)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
