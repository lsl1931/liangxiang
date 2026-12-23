from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


ROOT_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = ROOT_DIR / "vendor"
WEB_DIR = ROOT_DIR / "web"

MIB = 1024 * 1024


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"环境变量 {name} 必须是整数") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"环境变量 {name} 只能是 true/false")


@dataclass(frozen=True)
class Config:
    data_dir: Path
    admin_host: str
    admin_port: int
    public_host: str
    public_port: int
    admin_base_url: str
    public_base_url: str
    cookie_secure: bool
    session_ttl_seconds: int
    max_zip_bytes: int
    registered: bool = True

    @property
    def db_path(self) -> Path:
        return self.data_dir / "liangxiang.sqlite3"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def admin_origin(self) -> str:
        parts = urlsplit(self.admin_base_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def public_origin(self) -> str:
        parts = urlsplit(self.public_base_url)
        return f"{parts.scheme}://{parts.netloc}"

    def share_url(self, token: str) -> str:
        return f"{self.public_base_url.rstrip('/')}/s/{token}/"


def load_config() -> Config:
    data_dir = Path(_env("LIANGXIANG_DATA_DIR") or str(ROOT_DIR / "data")).expanduser().resolve()
    admin_port = _env_int("LIANGXIANG_ADMIN_PORT", 8787)
    public_port = _env_int("LIANGXIANG_PUBLIC_PORT", 8788)
    admin_host = _env("LIANGXIANG_ADMIN_HOST", "127.0.0.1")
    public_host = _env("LIANGXIANG_PUBLIC_HOST", "127.0.0.1")
    admin_base_url = _env("LIANGXIANG_ADMIN_BASE_URL", f"http://127.0.0.1:{admin_port}").rstrip("/")
    public_base_url = _env("LIANGXIANG_PUBLIC_BASE_URL", f"http://127.0.0.1:{public_port}").rstrip("/")
    for label, value in (("管理后台地址", admin_base_url), ("公开预览地址", public_base_url)):
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise RuntimeError(f"{label} 配置不正确：{value!r}")
    cookie_secure = _env_bool("LIANGXIANG_COOKIE_SECURE", admin_base_url.startswith("https://"))
    return Config(
        data_dir=data_dir,
        admin_host=admin_host,
        admin_port=admin_port,
        public_host=public_host,
        public_port=public_port,
        admin_base_url=admin_base_url,
        public_base_url=public_base_url,
        cookie_secure=cookie_secure,
        session_ttl_seconds=_env_int("LIANGXIANG_SESSION_TTL_HOURS", 24 * 14) * 3600,
        max_zip_bytes=20 * MIB,
    )


def ensure_data_dirs(config: Config) -> None:
    for directory in (config.data_dir, config.projects_dir, config.tmp_dir):
        directory.mkdir(parents=True, exist_ok=True)
