from __future__ import annotations

import html
import logging
import mimetypes
import posixpath
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from .config import Config
from .db import db_session
from .projects import get_public_project
from .projects import project_status
from .projects import record_view
from .webcore import Request
from .webcore import Response
from .webcore import wsgi_call


LOGGER = logging.getLogger("liangxiang.public")

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml; charset=utf-8",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
}

SHARE_PATH_RE = re.compile(r"^/s/([A-Za-z0-9_-]{8,128})(?:/(.*))?$")


def _decode_wsgi_path(path: str) -> str:
    """Waitress gives PATH_INFO as latin-1; browsers send UTF-8 percent-encoded names."""
    try:
        return path.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return path


def render_public_notice(kind: str, config: Config) -> str:
    """独立、无外链的兜底页面，只在链接无效、暂停或过期时出现。"""
    if kind == "expired":
        code = "410"
        kicker = "演出已谢幕"
        title = "这条预览链接<br>已经过期了。"
        body = "分享者设置的有效期已经结束。如果还想再看，请对方重新生成一条链接。"
        orb = "yellow"
    elif kind == "paused":
        code = "404"
        kicker = "幕布暂时合上"
        title = "这场演出<br>正在休息。"
        body = "分享者暂时关闭了预览。链接本身没有丢失，可以请对方重新打开后再试。"
        orb = "blue"
    elif kind == "bad-request":
        code = "404"
        kicker = "请使用完整链接"
        title = "这里还没有<br>可以看的作品。"
        body = "你打开的可能是预览服务的首页。请使用分享者发来的完整链接，链接末尾通常带有一串随机字符。"
        orb = "blue"
    else:
        code = "404"
        kicker = "没有找到这场演出"
        title = "这条链接<br>好像走错了。"
        body = "可能是复制时漏掉了几个字符，或者分享者已经收回了它。请核对完整链接后再打开。"
        orb = "blue"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>{html.escape(kicker)} · 亮相</title>
<style>
:root{{--ink:#17143a;--paper:#f3f0ff;--yellow:#f4e96b;--blue:#4b3bff;--coral:#ff7a59;--muted:#655f86}}
*{{box-sizing:border-box}}
html,body{{margin:0;min-height:100%;background:var(--paper);color:var(--ink)}}
body{{font-family:"Microsoft YaHei UI","PingFang SC","Noto Sans SC",sans-serif;overflow-x:hidden}}
.shell{{min-height:100svh;padding:clamp(22px,4vw,58px);display:flex;flex-direction:column;position:relative;isolation:isolate}}
.shell::before{{content:"";position:absolute;z-index:-2;width:min(62vw,760px);aspect-ratio:1.15;right:-12vw;top:-22vw;border-radius:50%;background:var(--orb);transform:rotate(-14deg);opacity:.95}}
.shell::after{{content:"";position:absolute;z-index:-1;inset:0;background:radial-gradient(ellipse at 78% 8%,transparent 0 22%,var(--paper) 62%);pointer-events:none}}
.orb-blue{{--orb:var(--blue)}}.orb-yellow{{--orb:var(--yellow)}}
.brand{{display:flex;align-items:center;gap:12px;font-weight:800;letter-spacing:.08em;font-size:18px}}
.mark{{width:38px;height:38px;border-radius:12px 12px 18px 18px;background:var(--ink);display:grid;place-items:center;flex:none}}
.mark svg{{width:24px;height:24px}}
.stage{{margin:auto 0;padding:13vh 0 8vh;max-width:920px}}
.kicker{{display:inline-flex;align-items:center;gap:10px;font-size:13px;font-weight:700;letter-spacing:.16em;border:1.5px solid var(--ink);border-radius:999px;padding:8px 15px;background:#fff}}
.kicker::before{{content:"";width:7px;height:7px;border-radius:50%;background:var(--coral)}}
h1{{font-family:"Songti SC","STSong","Noto Serif SC",SimSun,serif;font-size:clamp(48px,9vw,126px);line-height:1.02;letter-spacing:-.045em;margin:28px 0 26px;font-weight:700;max-width:11ch}}
p{{font-size:clamp(15px,1.7vw,19px);line-height:1.9;color:var(--muted);max-width:34em;margin:0}}
.foot{{display:flex;align-items:center;justify-content:space-between;gap:20px;border-top:1.5px solid rgba(23,20,58,.2);padding-top:18px;color:var(--muted);font-size:12px}}
.code{{font-family:Georgia,"Times New Roman",serif;font-style:italic;font-size:25px;color:var(--ink)}}
@media(max-width:560px){{.shell{{padding:20px}}.stage{{padding:10vh 0 7vh}}h1{{margin:22px 0 20px}}.foot{{align-items:flex-end}}}}
@media(prefers-reduced-motion:no-preference){{.shell{{animation:rise .55s cubic-bezier(.2,.8,.2,1) both}}.shell::before{{animation:enter .8s cubic-bezier(.2,.8,.2,1) both}}@keyframes rise{{from{{opacity:0;transform:translateY(12px)}}to{{opacity:1;transform:none}}}}@keyframes enter{{from{{opacity:0;transform:translate(50px,-30px) rotate(-4deg) scale(.94)}}to{{opacity:.95;transform:rotate(-14deg) scale(1)}}}}}}
@media(prefers-reduced-motion:reduce){{*{{animation:none!important;transition:none!important}}}}
</style>
</head>
<body>
<main class="shell orb-{orb}">
  <div class="brand"><span class="mark" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none"><ellipse cx="12" cy="9" rx="8" ry="5" fill="#f4e96b"/><rect x="5" y="13" width="14" height="7" rx="3.5" fill="#f3f0ff"/></svg></span>亮相 <span lang="en" style="font-weight:500;letter-spacing:.2em;font-size:11px;color:var(--muted)">SHOWCASE</span></div>
  <section class="stage">
    <span class="kicker">{html.escape(kicker)}</span>
    <h1>{title}</h1>
    <p>{html.escape(body)}</p>
  </section>
  <footer class="foot"><span>亮相 · 让作品被好好看见</span><span class="code">{code}</span></footer>
</main>
</body>
</html>"""


class PublicApp:
    def __init__(self, config: Config):
        self.config = config
        self.csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "media-src 'self' data: blob:; "
            "font-src 'self' data:; "
            "connect-src 'none'; "
            "frame-src 'none'; "
            "object-src 'none'; "
            "worker-src 'none'; "
            "base-uri 'none'; "
            "form-action 'none'; "
            f"frame-ancestors 'self' {config.admin_origin}"
        )
        self.base_headers = [
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("X-Robots-Tag", "noindex, nofollow, noarchive"),
            ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
            ("Content-Security-Policy", self.csp),
        ]

    def __call__(self, environ, start_response):
        req = Request(environ)
        return wsgi_call(req, self.dispatch, self.base_headers, start_response)

    def _notice(self, kind: str, status: int) -> Response:
        response = Response(status, render_public_notice(kind, self.config), "text/html; charset=utf-8")
        response.set("Cache-Control", "no-store")
        return response

    def dispatch(self, req: Request) -> Response:
        if req.method not in {"GET", "HEAD"}:
            return self._notice("not-found", 405)
        request_path = _decode_wsgi_path(req.path)
        if request_path == "/favicon.ico":
            # Uploaded pages may not ship their own icon; avoid a noisy 404 console error.
            return Response(204, b"", "image/x-icon").set("Cache-Control", "public, max-age=86400")
        if request_path == "/robots.txt":
            return Response(200, "User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8").set(
                "Cache-Control", "no-store"
            )
        if request_path == "/":
            return self._notice("bad-request", 404)
        match = SHARE_PATH_RE.fullmatch(request_path)
        if match is None:
            return self._notice("not-found", 404)
        token, rel = match.group(1), match.group(2)
        if rel is None:
            # Relative asset paths only resolve correctly under a trailing slash.
            response = Response(308, b"", "text/plain; charset=utf-8")
            response.set("Location", f"/s/{token}/")
            response.set("Cache-Control", "no-store")
            return response

        with db_session(self.config) as conn:
            row = get_public_project(conn, token)
            if row is None:
                return self._notice("not-found", 404)
            status = project_status(row)
            if status == "paused":
                return self._notice("paused", 404)
            if status == "expired":
                return self._notice("expired", 410)

            relative = rel or "index.html"
            if relative.endswith("/") or relative == "":
                relative = relative + "index.html"
            normalized = posixpath.normpath(relative)
            if (
                normalized in {"", ".", ".."}
                or normalized.startswith("../")
                or normalized.startswith("/")
                or "\\" in normalized
                or "\x00" in normalized
            ):
                return self._notice("not-found", 404)
            root = (self.config.projects_dir / row["storage_key"]).resolve()
            candidate = (root / normalized).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                return self._notice("not-found", 404)
            if not candidate.is_file():
                return self._notice("not-found", 404)
            try:
                data = candidate.read_bytes()
            except OSError:
                return self._notice("not-found", 404)

            suffix = candidate.suffix.lower()
            content_type = MIME_TYPES.get(suffix) or mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
            common: list[tuple[str, str]] = []
            is_entry = normalized == "index.html"
            common.append(("Accept-Ranges", "bytes"))
            common.append(("Cache-Control", "no-store" if is_entry else "public, max-age=3600"))
            if is_entry:
                common.append(("Content-Disposition", "inline"))

            range_header = req.header("Range")
            total_size = len(data)
            if range_header and not is_entry:
                parsed = self._parse_range(range_header, total_size)
                if parsed is None:
                    response = Response(
                        416,
                        b"",
                        "text/plain; charset=utf-8",
                        headers=[("Content-Range", f"bytes */{total_size}")],
                    )
                    response.set("Cache-Control", "no-store")
                    return response
                start, end = parsed
                body = data[start : end + 1]
                response = Response(206, body, content_type, headers=common)
                response.set("Content-Range", f"bytes {start}-{end}/{total_size}")
                return response

            response = Response(200, data, content_type, headers=common)
            if is_entry and req.method == "GET":
                record_view(conn, int(row["id"]))
            return response

    @staticmethod
    def _parse_range(value: str, size: int) -> tuple[int, int] | None:
        if size <= 0:
            return None
        match = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", value)
        if match is None:
            return None
        start_raw, end_raw = match.group(1), match.group(2)
        if not start_raw and not end_raw:
            return None
        if start_raw == "":
            length = int(end_raw)
            if length <= 0:
                return None
            start = max(0, size - length)
            end = size - 1
        else:
            start = int(start_raw)
            if start >= size:
                return None
            end = int(end_raw) if end_raw else size - 1
            if end < start:
                return None
            end = min(end, size - 1)
        return start, end
