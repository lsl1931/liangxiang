from __future__ import annotations

import hmac
import logging
import mimetypes
import tempfile
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from . import __version__
from .auth import LoginLimiter
from .auth import SESSION_COOKIE
from .auth import create_session
from .auth import delete_other_sessions
from .auth import delete_session
from .auth import get_session
from .auth import has_admin
from .auth import session_cookie
from .auth import set_admin_password
from .auth import validate_password
from .auth import verify_admin_password
from .config import Config
from .config import WEB_DIR
from .db import db_session
from .projects import delete_project
from .projects import get_project_detail
from .projects import get_project_row
from .projects import import_zip
from .projects import list_projects
from .projects import rotate_share_token
from .projects import scan_images
from .projects import serialize_project
from .projects import update_project
from .qr import make_qr_svg
from .webcore import ApiError
from .webcore import Request
from .webcore import Response
from .webcore import empty_response
from .webcore import json_response
from .webcore import wsgi_call


LOGGER = logging.getLogger("liangxiang.admin")

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml; charset=utf-8",
}

API_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: {public_origin}; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "frame-src {public_origin}; "
    "font-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


class AdminApp:
    def __init__(self, config: Config, web_dir: Path | None = None):
        self.config = config
        self.web_dir = (web_dir or WEB_DIR).resolve()
        self.limiter = LoginLimiter()
        csp = API_CSP.format(public_origin=config.public_origin)
        self.base_headers = [
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "no-referrer"),
            ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
            ("Content-Security-Policy", csp),
        ]

    def __call__(self, environ, start_response):
        req = Request(environ)
        return wsgi_call(req, self.dispatch, self.base_headers, start_response)

    # ------------------------------------------------------------------ helpers
    def _static(self, rel_path: str) -> Response:
        if rel_path == "/" or rel_path == "":
            rel_path = "/index.html"
        if rel_path == "/index.html":
            candidate = self.web_dir / "index.html"
        else:
            if ".." in rel_path or "\\" in rel_path or rel_path.startswith("/."):
                raise ApiError(404, "not_found", "页面不存在。")
            candidate = (self.web_dir / rel_path.lstrip("/")).resolve()
            try:
                candidate.relative_to(self.web_dir)
            except ValueError as exc:
                raise ApiError(404, "not_found", "页面不存在。") from exc
        if not candidate.is_file():
            raise ApiError(404, "not_found", "页面不存在。")
        suffix = candidate.suffix.lower()
        content_type = STATIC_TYPES.get(suffix) or mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        body = candidate.read_bytes()
        response = Response(200, body, content_type)
        response.set("Cache-Control", "no-cache")
        return response

    def _require_auth(self, req: Request, conn, *, csrf: bool = False) -> tuple[str, dict[str, Any]]:
        token = req.cookies.get(SESSION_COOKIE)
        session = get_session(conn, token)
        if not token or session is None:
            raise ApiError(401, "auth_required", "请先登录管理后台。")
        if csrf:
            provided = req.header("X-CSRF-Token")
            if not provided or not hmac.compare_digest(provided, session["csrf_token"]):
                raise ApiError(403, "csrf_failed", "页面验证已失效，请刷新后重试。")
            origin = req.header("Origin").rstrip("/")
            if origin and origin != self.config.admin_origin:
                raise ApiError(403, "bad_origin", "请求来源不正确。")
            fetch_site = req.header("Sec-Fetch-Site").lower()
            if fetch_site and fetch_site not in {"same-origin", "none"}:
                raise ApiError(403, "bad_origin", "请求来源不正确。")
        return token, session

    def _session_payload(self, session: dict[str, Any]) -> dict[str, Any]:
        return {
            "authenticated": True,
            "csrf_token": session["csrf_token"],
            "public_base_url": self.config.public_base_url,
            "limits": {
                "zip_mb": 20,
                "extracted_mb": 12,
                "soft_extracted_mb": 3,
                "html_soft_kb": 120,
                "max_files": 200,
            },
        }

    # ------------------------------------------------------------------ routing
    def dispatch(self, req: Request) -> Response:
        path = req.path
        method = req.method

        if path.startswith("/api/"):
            return self._dispatch_api(req, path, method)

        if method not in {"GET", "HEAD"}:
            raise ApiError(405, "method_not_allowed", "不支持这个请求方式。")
        if path == "/favicon.ico":
            return Response(204, b"", "image/x-icon")
        return self._static(path)

    def _dispatch_api(self, req: Request, path: str, method: str) -> Response:
        if path == "/api/health" and method == "GET":
            with db_session(self.config) as conn:
                ready = has_admin(conn)
            return json_response(200, {"ok": True, "app": "liangxiang", "version": __version__, "admin_ready": ready})

        if path == "/api/session" and method == "GET":
            with db_session(self.config) as conn:
                ready = has_admin(conn)
                token = req.cookies.get(SESSION_COOKIE)
                session = get_session(conn, token) if ready else None
            if session is None:
                return json_response(200, {"authenticated": False, "admin_ready": ready})
            return json_response(200, self._session_payload(session))

        if path == "/api/login" and method == "POST":
            return self._login(req)

        if path == "/api/logout" and method == "POST":
            with db_session(self.config) as conn:
                token, _session = self._require_auth(req, conn, csrf=True)
                delete_session(conn, token)
            response = empty_response(204)
            response.add(*session_cookie("", 0, self.config.cookie_secure))
            return response

        if path == "/api/password" and method == "POST":
            return self._change_password(req)

        if path == "/api/projects":
            if method == "GET":
                with db_session(self.config) as conn:
                    self._require_auth(req, conn)
                    projects = list_projects(conn, self.config)
                return json_response(200, {"ok": True, "projects": projects})
            if method == "POST":
                return self._upload(req)
            raise ApiError(405, "method_not_allowed", "不支持这个请求方式。")

        parts = path.strip("/").split("/")
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
            try:
                project_id = int(parts[2])
            except ValueError as exc:
                raise ApiError(404, "not_found", "没有找到这个作品。") from exc
            if project_id <= 0:
                raise ApiError(404, "not_found", "没有找到这个作品。")

            if len(parts) == 3:
                if method == "GET":
                    with db_session(self.config) as conn:
                        self._require_auth(req, conn)
                        project = get_project_detail(conn, self.config, project_id)
                    if project is None:
                        raise ApiError(404, "not_found", "没有找到这个作品。")
                    return json_response(200, {"ok": True, "project": project})
                if method == "PATCH":
                    return self._patch_project(req, project_id)
                if method == "DELETE":
                    with db_session(self.config) as conn:
                        self._require_auth(req, conn, csrf=True)
                        deleted = delete_project(conn, self.config, project_id)
                    if not deleted:
                        raise ApiError(404, "not_found", "没有找到这个作品。")
                    return empty_response(204)
                raise ApiError(405, "method_not_allowed", "不支持这个请求方式。")

            if len(parts) == 4 and parts[3] == "rotate" and method == "POST":
                with db_session(self.config) as conn:
                    self._require_auth(req, conn, csrf=True)
                    project = rotate_share_token(conn, self.config, project_id)
                if project is None:
                    raise ApiError(404, "not_found", "没有找到这个作品。")
                return json_response(200, {"ok": True, "project": project})

            if len(parts) == 4 and parts[3] == "qr.svg" and method == "GET":
                with db_session(self.config) as conn:
                    self._require_auth(req, conn)
                    row = get_project_row(conn, project_id)
                if row is None:
                    raise ApiError(404, "not_found", "没有找到这个作品。")
                svg = make_qr_svg(self.config.share_url(row["share_token"]))
                response = Response(200, svg, "image/svg+xml; charset=utf-8")
                response.set("Cache-Control", "no-store")
                return response

            if len(parts) == 4 and parts[3] in {"cover", "image"} and method == "GET":
                with db_session(self.config) as conn:
                    self._require_auth(req, conn)
                    row = get_project_row(conn, project_id)
                if row is None:
                    raise ApiError(404, "not_found", "没有找到这个作品。")
                images = scan_images(self.config.projects_dir / row["storage_key"])
                if parts[3] == "cover":
                    rel_path = row["cover_path"]
                else:
                    rel_path = (req.query.get("path") or [""])[0]
                if not rel_path or rel_path not in images:
                    raise ApiError(404, "not_found", "图片不存在。")
                file_path = self.config.projects_dir / row["storage_key"] / rel_path
                try:
                    body = file_path.read_bytes()
                except OSError as exc:
                    raise ApiError(404, "not_found", "图片不存在。") from exc
                content_type = IMAGE_TYPES.get(file_path.suffix.lower()) or "application/octet-stream"
                response = Response(200, body, content_type)
                response.set("Cache-Control", "private, max-age=3600")
                return response

        raise ApiError(404, "not_found", "接口不存在。")

    # ------------------------------------------------------------------ handlers
    def _login(self, req: Request) -> Response:
        origin = req.header("Origin").rstrip("/")
        if origin and origin != self.config.admin_origin:
            raise ApiError(403, "bad_origin", "请求来源不正确。")
        fetch_site = req.header("Sec-Fetch-Site").lower()
        if fetch_site and fetch_site not in {"same-origin", "none"}:
            raise ApiError(403, "bad_origin", "请求来源不正确。")

        payload = req.json()
        password = payload.get("password")
        limiter_key = req.remote_addr or "unknown"
        retry_after = self.limiter.retry_after(limiter_key)
        if retry_after > 0:
            raise ApiError(
                429,
                "rate_limited",
                f"尝试次数过多，请 {max(1, retry_after // 60)} 分钟后再试。",
                {"retry_after": retry_after},
            )

        with db_session(self.config) as conn:
            if not has_admin(conn):
                raise ApiError(503, "not_initialized", "后台还没有设置管理口令，请先在服务器完成初始化。")
            if not isinstance(password, str) or not verify_admin_password(conn, password):
                self.limiter.register_failure(limiter_key)
                raise ApiError(401, "invalid_password", "口令不正确，请重新输入。")
            self.limiter.reset(limiter_key)
            token, _csrf, _expires = create_session(conn, self.config.session_ttl_seconds)
            session = get_session(conn, token)
        assert session is not None
        response = json_response(200, self._session_payload(session))
        response.add(*session_cookie(token, self.config.session_ttl_seconds, self.config.cookie_secure))
        LOGGER.info("Admin signed in from %s", req.remote_addr)
        return response

    def _upload(self, req: Request) -> Response:
        with db_session(self.config) as conn:
            self._require_auth(req, conn, csrf=True)

            content_type = req.header("Content-Type").split(";")[0].strip().lower()
            if content_type not in {"application/zip", "application/x-zip-compressed"}:
                raise ApiError(415, "unsupported_media", "请直接上传 ZIP 文件。")
            length = req.content_length
            if length is None or length <= 0 or length < 0:
                raise ApiError(411, "length_required", "没有收到文件内容。")
            if length > self.config.max_zip_bytes:
                raise ApiError(
                    413,
                    "zip_too_large",
                    f"这个 ZIP 有 {length / 1024 / 1024:.1f} MB，超过 20 MB 上限。请压缩素材后再上传。",
                )

            original_name = unquote(req.header("X-File-Name"))[:180]
            data = req.read_body(self.config.max_zip_bytes)
            if not data.startswith(b"PK"):
                raise ApiError(422, "not_zip", "这个文件看起来不是 ZIP 压缩包，请确认后重新选择。")
            handle = tempfile.NamedTemporaryFile(
                mode="wb",
                suffix=".zip",
                prefix="upload-",
                dir=str(self.config.tmp_dir),
                delete=False,
            )
            temp_path = Path(handle.name)
            try:
                with handle:
                    handle.write(data)
                status, payload = import_zip(conn, self.config, temp_path, original_name)
            finally:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        if status == 201:
            project = payload.get("project", {})
            LOGGER.info(
                "Accepted package #%s: files=%s bytes=%s warnings=%s",
                project.get("id"),
                project.get("file_count"),
                project.get("total_bytes"),
                project.get("warning_count"),
            )
        return json_response(status, payload)

    def _patch_project(self, req: Request, project_id: int) -> Response:
        payload = req.json()
        allowed = {"title", "active", "expiry_days", "cover_path"}
        unknown = set(payload) - allowed
        if unknown:
            raise ApiError(400, "invalid_input", "提交了无法识别的修改项。")
        with db_session(self.config) as conn:
            self._require_auth(req, conn, csrf=True)
            try:
                project = update_project(conn, self.config, project_id, payload)
            except ValueError as exc:
                raise ApiError(400, "invalid_input", str(exc)) from exc
        if project is None:
            raise ApiError(404, "not_found", "没有找到这个作品。")
        return json_response(200, {"ok": True, "project": project})

    def _change_password(self, req: Request) -> Response:
        payload = req.json()
        current = payload.get("current_password")
        new = payload.get("new_password")
        with db_session(self.config) as conn:
            _token, session = self._require_auth(req, conn, csrf=True)
            if not isinstance(current, str) or not verify_admin_password(conn, current):
                raise ApiError(403, "invalid_password", "当前口令不正确。")
            try:
                validated = validate_password(new)
            except ValueError as exc:
                raise ApiError(400, "weak_password", str(exc)) from exc
            if hmac.compare_digest(current, validated):
                raise ApiError(400, "same_password", "新口令不能和当前口令一样。")
            set_admin_password(conn, validated)
            delete_other_sessions(conn, session["token_hash"])
        LOGGER.info("Admin password changed; other sessions signed out.")
        return json_response(200, {"ok": True, "message": "管理口令已更新，其他设备上的登录已退出。"})
