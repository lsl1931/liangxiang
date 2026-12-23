from __future__ import annotations

import logging
import os
import shutil
import signal
import threading
import time
from pathlib import Path

from .admin_app import AdminApp
from .auth import has_admin
from .auth import set_admin_password
from .auth import validate_password
from .config import Config
from .config import ensure_data_dirs
from .db import db_session
from .db import init_db
from .public_app import PublicApp


LOGGER = logging.getLogger("liangxiang")


def configure_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("waitress").setLevel(logging.INFO if verbose else logging.WARNING)
    logging.getLogger("waitress.queue").setLevel(logging.WARNING)


def bootstrap_from_env(config: Config) -> bool:
    """First-run convenience for local preview and automated deployment.

    An existing password is never overwritten by an environment variable.
    """
    raw = os.environ.get("LIANGXIANG_ADMIN_PASSWORD", "")
    with db_session(config) as conn:
        if has_admin(conn):
            return False
        if not raw:
            LOGGER.warning(
                "尚未设置管理口令。请运行 `python run.py set-password`，或在首次启动前设置 "
                "LIANGXIANG_ADMIN_PASSWORD。"
            )
            return False
        try:
            validate_password(raw)
        except ValueError as exc:
            raise RuntimeError(f"LIANGXIANG_ADMIN_PASSWORD 不符合要求：{exc}") from exc
        set_admin_password(conn, raw)
    LOGGER.info("已根据环境变量创建首个管理口令。")
    return True


def clean_tmp(config: Config) -> None:
    if not config.tmp_dir.is_dir():
        return
    for entry in config.tmp_dir.iterdir():
        try:
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
        except OSError as exc:
            LOGGER.warning("无法清理临时文件 %s: %s", entry, exc)


def run_servers(config: Config) -> None:
    ensure_data_dirs(config)
    init_db(config)
    bootstrap_from_env(config)
    clean_tmp(config)
    try:
        import waitress
    except ImportError as exc:  # pragma: no cover - deployment guard
        raise RuntimeError("缺少运行依赖：请确认 vendor/waitress 已随项目一起上传。") from exc

    admin_app = AdminApp(config)
    public_app = PublicApp(config)
    admin_server = waitress.create_server(
        admin_app,
        host=config.admin_host,
        port=config.admin_port,
        threads=4,
        ident="Liangxiang",
        max_request_body_size=config.max_zip_bytes + 512 * 1024,
        channel_timeout=180,
        cleanup_interval=30,
    )
    try:
        public_server = waitress.create_server(
            public_app,
            host=config.public_host,
            port=config.public_port,
            threads=6,
            ident="Liangxiang",
            max_request_body_size=1024 * 1024,
            channel_timeout=60,
            cleanup_interval=30,
        )
    except Exception:
        admin_server.close()
        raise

    LOGGER.info("管理后台：%s（监听 %s:%s）", config.admin_base_url, config.admin_host, config.admin_port)
    LOGGER.info("公开预览：%s（监听 %s:%s）", config.public_base_url, config.public_host, config.public_port)

    stop_requested = threading.Event()

    def _stop(signum, _frame):
        stop_requested.set()
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    except ValueError:  # not main thread (test runners)
        pass

    def run_admin() -> None:
        try:
            admin_server.run()
        except (KeyboardInterrupt, SystemExit):
            return
        except Exception:
            LOGGER.exception("管理后台服务意外停止")
            if not stop_requested.is_set():
                os.kill(os.getpid(), signal.SIGTERM)

    admin_thread = threading.Thread(target=run_admin, name="liangxiang-admin", daemon=True)
    admin_thread.start()
    try:
        public_server.run()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        LOGGER.info("正在停止服务…")
        try:
            public_server.close()
        except Exception:
            pass
        try:
            admin_server.close()
        except Exception:
            pass
        admin_thread.join(timeout=3)
        LOGGER.info("服务已停止。")
