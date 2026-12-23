from __future__ import annotations

import json
import logging
from http import HTTPStatus
from http.cookies import SimpleCookie
from typing import Any, Iterable
from urllib.parse import parse_qs


LOGGER = logging.getLogger("liangxiang")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}


class Request:
    def __init__(self, environ: dict[str, Any]):
        self.environ = environ
        self.method = str(environ.get("REQUEST_METHOD", "GET")).upper()
        self.path = str(environ.get("PATH_INFO") or "/")
        self.query = parse_qs(str(environ.get("QUERY_STRING") or ""), keep_blank_values=True)
        self.remote_addr = str(environ.get("REMOTE_ADDR") or "unknown")
        self._body: bytes | None = None

    def header(self, name: str, default: str = "") -> str:
        key = name.upper().replace("-", "_")
        if key in {"CONTENT_TYPE", "CONTENT_LENGTH"}:
            value = self.environ.get(key)
        else:
            value = self.environ.get("HTTP_" + key)
        return str(value) if value is not None else default

    @property
    def content_length(self) -> int | None:
        raw = self.header("Content-Length")
        if not raw:
            return None
        try:
            value = int(raw)
        except ValueError:
            return -1
        return value

    @property
    def cookies(self) -> dict[str, str]:
        raw = self.header("Cookie")
        if not raw:
            return {}
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return {}
        return {key: morsel.value for key, morsel in jar.items()}

    @property
    def input_stream(self):
        return self.environ["wsgi.input"]

    def read_body(self, limit: int) -> bytes:
        if self._body is not None:
            return self._body
        length = self.content_length
        if length is None or length < 0:
            raise ApiError(411, "length_required", "请求缺少有效的 Content-Length。")
        if length > limit:
            raise ApiError(413, "payload_too_large", "请求内容超过允许的大小。")
        data = self.input_stream.read(length)
        if data is None:
            data = b""
        if not isinstance(data, (bytes, bytearray)):
            raise ApiError(400, "bad_body", "无法读取请求内容。")
        if len(data) != length:
            raise ApiError(400, "incomplete_body", "请求内容不完整，请重试。")
        self._body = bytes(data)
        return self._body

    def json(self, limit: int = 64 * 1024) -> dict[str, Any]:
        raw = self.read_body(limit)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "bad_json", "请求格式不正确。") from exc
        if not isinstance(value, dict):
            raise ApiError(400, "bad_json", "请求内容应为 JSON 对象。")
        return value


def _status_line(status: int) -> str:
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = "Unknown"
    return f"{status} {phrase}"


class Response:
    def __init__(
        self,
        status: int = 200,
        body: bytes | str = b"",
        content_type: str = "text/plain; charset=utf-8",
        headers: Iterable[tuple[str, str]] | None = None,
    ):
        self.status = status
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.content_length = len(self.body)
        self.headers: list[tuple[str, str]] = [("Content-Type", content_type)]
        if headers:
            self.headers.extend(headers)

    def add(self, name: str, value: str) -> "Response":
        self.headers.append((name, value))
        return self

    def set(self, name: str, value: str) -> "Response":
        lower = name.lower()
        self.headers = [(key, val) for key, val in self.headers if key.lower() != lower]
        self.headers.append((name, value))
        return self


def json_response(status: int, payload: Any, headers: Iterable[tuple[str, str]] | None = None) -> Response:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(
        status=status,
        body=body,
        content_type="application/json; charset=utf-8",
        headers=headers,
    )


def empty_response(status: int = 204, headers: Iterable[tuple[str, str]] | None = None) -> Response:
    return Response(status=status, body=b"", content_type="application/json; charset=utf-8", headers=headers)


def error_response(error: ApiError) -> Response:
    payload = {"ok": False, "error": error.code, "message": error.message}
    payload.update(error.extra)
    response = json_response(error.status, payload)
    if error.status == 405:
        response.set("Allow", "GET, POST, PATCH, DELETE")
    return response


def wsgi_call(req: Request, dispatch, base_headers: list[tuple[str, str]], start_response):
    try:
        response = dispatch(req)
    except ApiError as error:
        response = error_response(error)
    except Exception:
        LOGGER.exception("Unhandled error while serving %s %s", req.method, req.path)
        response = json_response(
            500,
            {"ok": False, "error": "internal_error", "message": "服务暂时出了点问题，请稍后再试。"},
        )
    headers = list(response.headers)
    existing = {key.lower() for key, _ in headers}
    if "content-length" not in existing:
        headers.append(("Content-Length", str(response.content_length)))
    existing = {key.lower() for key, _ in headers}
    for key, value in base_headers:
        if key.lower() not in existing:
            headers.append((key, value))
    start_response(_status_line(response.status), headers)
    if req.method == "HEAD":
        return [b""]
    return [response.body]
