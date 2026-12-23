from __future__ import annotations

import hashlib
import http.client
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from urllib.parse import quote


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "vendor"))
sys.path.insert(0, str(ROOT))

from waitress import create_server  # noqa: E402

from app.admin_app import AdminApp  # noqa: E402
from app.auth import PASSWORD_KEY  # noqa: E402
from app.auth import set_admin_password  # noqa: E402
from app.config import Config  # noqa: E402
from app.db import db_session  # noqa: E402
from app.db import init_db  # noqa: E402
from app.public_app import PublicApp  # noqa: E402


PASSWORD = "Initial-Password-2026!"
NEW_PASSWORD = "Updated-Passphrase-2027!"
SAMPLE_ZIP = ROOT / "samples" / "xingye-showcase.zip"
WARNINGS_ZIP = ROOT / "samples" / "warnings-only-demo.zip"
BLOCKED_ZIP = ROOT / "samples" / "invalid-for-audit-demo.zip"
MISSING_INDEX_ZIP = ROOT / "samples" / "missing-index-demo.zip"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_port(port: int, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"port {port} did not open")


class HttpClient:
    def __init__(self, port: int):
        self.port = port
        self.cookie: str | None = None

    def request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        merged = dict(headers or {})
        if self.cookie and "Cookie" not in merged:
            merged["Cookie"] = self.cookie
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request(method, path, body=body, headers=merged)
            response = connection.getresponse()
            data = response.read()
            set_cookie = response.getheader("Set-Cookie")
            header_map = {key.lower(): value for key, value in response.getheaders()}
        finally:
            connection.close()
        if set_cookie:
            pair = set_cookie.split(";", 1)[0]
            if "Max-Age=0" in set_cookie or pair.endswith("="):
                self.cookie = None
            else:
                self.cookie = pair
        return response.status, header_map, data

    def json(self, method: str, path: str, **kwargs) -> tuple[int, dict[str, str], dict]:
        status, headers, data = self.request(method, path, **kwargs)
        return status, headers, (json.loads(data.decode("utf-8")) if data else {})


class ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls.temp.name) / "data"
        cls.admin_port = free_port()
        cls.public_port = free_port()
        cls.config = Config(
            data_dir=cls.data_dir,
            admin_host="127.0.0.1",
            admin_port=cls.admin_port,
            public_host="127.0.0.1",
            public_port=cls.public_port,
            admin_base_url=f"http://127.0.0.1:{cls.admin_port}",
            public_base_url=f"http://127.0.0.1:{cls.public_port}",
            cookie_secure=False,
            session_ttl_seconds=3600,
            max_zip_bytes=20 * 1024 * 1024,
        )
        init_db(cls.config)
        with db_session(cls.config) as conn:
            set_admin_password(conn, PASSWORD)
        cls.admin_app = AdminApp(cls.config)
        cls.public_app = PublicApp(cls.config)
        cls.admin_server = create_server(cls.admin_app, host="127.0.0.1", port=cls.admin_port, threads=4, ident="test-admin")
        cls.public_server = create_server(cls.public_app, host="127.0.0.1", port=cls.public_port, threads=4, ident="test-public")
        cls.threads = [
            threading.Thread(target=cls.admin_server.run, daemon=True),
            threading.Thread(target=cls.public_server.run, daemon=True),
        ]
        for thread in cls.threads:
            thread.start()
        wait_for_port(cls.admin_port)
        wait_for_port(cls.public_port)

        # A stable baseline project shared by read-only tests.
        cls.admin = HttpClient(cls.admin_port)
        status, _headers, session = cls.login(cls.admin, PASSWORD)
        if status != 200:
            raise RuntimeError(f"test bootstrap login failed: {status} {session}")
        cls.csrf = session["csrf_token"]
        cls.project, cls.project_checks = cls.upload(cls.admin, cls.csrf, SAMPLE_ZIP, "xingye-showcase.zip", expected=201)
        cls.project_id = int(cls.project["id"])
        cls.token = cls.project["share_url"].rstrip("/").rsplit("/", 1)[-1]

    @classmethod
    def tearDownClass(cls) -> None:
        # Waitress servers live in daemon threads for the test process and end with it.
        cls.temp.cleanup()

    @classmethod
    def login(cls, client: HttpClient, password: str) -> tuple[int, dict[str, str], dict]:
        payload = json.dumps({"password": password}).encode("utf-8")
        return client.json(
            "POST",
            "/api/login",
            body=payload,
            headers={"Content-Type": "application/json", "Origin": cls.config.admin_base_url},
        )

    @classmethod
    def signed_headers(cls, csrf: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"X-CSRF-Token": csrf, "Origin": cls.config.admin_base_url}
        headers.update(extra or {})
        return headers

    @classmethod
    def upload_raw(
        cls,
        client: HttpClient,
        csrf: str | None,
        zip_path: Path,
        filename: str,
        *,
        expected: int | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict | None, dict]:
        headers = {"Content-Type": "application/zip", "X-File-Name": quote(filename)}
        if csrf is not None:
            headers["X-CSRF-Token"] = csrf
        headers["Origin"] = cls.config.admin_base_url
        headers.update(extra_headers or {})
        status, _response_headers, data = client.json(
            "POST", "/api/projects", body=zip_path.read_bytes(), headers=headers
        )
        return status, (data.get("project") if status == 201 else None), data

    @classmethod
    def upload(
        cls,
        client: HttpClient,
        csrf: str | None,
        zip_path: Path,
        filename: str,
        *,
        expected: int | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[dict | None, dict]:
        status, project, data = cls.upload_raw(
            client, csrf, zip_path, filename, expected=expected, extra_headers=extra_headers
        )
        if expected is not None:
            assert status == expected, f"expected {expected}, got {status}: {data}"
        return project, data

    @classmethod
    def create_project(cls, name: str = "fresh-copy.zip") -> tuple[HttpClient, str, dict]:
        client = HttpClient(cls.admin_port)
        status, _headers, session = cls.login(client, PASSWORD)
        assert status == 200, session
        csrf = session["csrf_token"]
        project, _ = cls.upload(client, csrf, SAMPLE_ZIP, name, expected=201)
        return client, csrf, project

    def public(self) -> HttpClient:
        return HttpClient(self.public_port)

    def patch(self, client: HttpClient, csrf: str, project_id: int, payload: dict, expected: int = 200, extra: dict | None = None):
        headers = self.signed_headers(csrf, {"Content-Type": "application/json", **(extra or {})})
        status, response_headers, data = client.json(
            "PATCH", f"/api/projects/{project_id}", body=json.dumps(payload).encode(), headers=headers
        )
        self.assertEqual(status, expected, data)
        return response_headers, data

    # ------------------------------------------------------------ startup & headers

    def test_01_startup_headers_and_unauthenticated_guards(self) -> None:
        anonymous = HttpClient(self.admin_port)
        status, headers, data = anonymous.request("GET", "/")
        self.assertEqual(status, 200)
        html = data.decode()
        self.assertIn("<title>亮相 · 作品预览台</title>", html)
        self.assertNotIn("localStorage", html)
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertIn("frame-ancestors 'none'", headers["content-security-policy"])
        self.assertIn(self.config.public_origin, headers["content-security-policy"])
        self.assertNotIn("access-control-allow-origin", headers)

        status, _headers, payload = anonymous.json("GET", "/api/session")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"authenticated": False, "admin_ready": True})
        self.assertEqual(anonymous.request("GET", "/api/projects")[0], 401)
        self.assertEqual(anonymous.request("GET", f"/api/projects/{self.project_id}")[0], 401)
        self.assertEqual(anonymous.request("GET", f"/api/projects/{self.project_id}/cover")[0], 401)
        self.assertEqual(anonymous.request("POST", f"/api/projects/{self.project_id}/rotate")[0], 401)
        self.assertEqual(anonymous.request("DELETE", f"/api/projects/{self.project_id}")[0], 401)
        self.assertEqual(anonymous.request("GET", "/api/health")[2].decode().count("liangxiang"), 1)
        self.assertEqual(anonymous.request("GET", "/api/unknown")[0], 404)

        public = self.public()
        status, headers, data = public.request("GET", "/")
        self.assertEqual(status, 404)
        self.assertIn("完整链接", data.decode())
        self.assertEqual(headers["x-robots-tag"], "noindex, nofollow, noarchive")
        self.assertIn("connect-src 'none'", headers["content-security-policy"])
        self.assertNotIn("x-frame-options", headers)
        self.assertEqual(public.request("GET", "/robots.txt")[2], b"User-agent: *\nDisallow: /\n")
        favicon_status, favicon_headers, favicon_body = public.request("GET", "/favicon.ico")
        self.assertEqual(favicon_status, 204)
        self.assertEqual(favicon_body, b"")
        self.assertIn("max-age=86400", favicon_headers["cache-control"])
        self.assertEqual(public.request("POST", self.project["share_url"].replace(self.config.public_base_url, ""))[0], 405)

    # ------------------------------------------------------------ login & CSRF

    def test_02_login_rate_limit_cookie_and_logout(self) -> None:
        self.admin_app.limiter.reset("127.0.0.1")
        client = HttpClient(self.admin_port)
        wrong_origin = self.login_with_origin(client, PASSWORD, "https://evil.example")
        self.assertEqual(wrong_origin[0], 403)

        for attempt in range(5):
            status, headers, data = self.login(client, "wrong-password-attempt")
            self.assertEqual(status, 401, (attempt, data))
            self.assertNotIn("set-cookie", headers)
        status, _headers, data = self.login(client, PASSWORD)
        self.assertEqual(status, 429)
        self.assertEqual(data["error"], "rate_limited")
        self.assertGreater(data["retry_after"], 0)
        self.admin_app.limiter.reset("127.0.0.1")

        status, headers, data = self.login(client, PASSWORD)
        self.assertEqual(status, 200)
        self.assertEqual(data["authenticated"], True)
        self.assertEqual(len(data["csrf_token"]), 32)
        self.assertEqual(data["public_base_url"], self.config.public_base_url)
        cookie = headers["set-cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("Path=/", cookie)
        self.assertNotIn("Secure", cookie)
        self.assertNotIn(PASSWORD, cookie)
        token = client.cookie.split("=", 1)[1]
        self.assertEqual(len(token), 43)
        with db_session(self.config) as conn:
            stored = conn.execute("SELECT token_hash FROM sessions").fetchall()
        self.assertTrue(all(row["token_hash"] != token for row in stored))
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(), {row["token_hash"] for row in stored})

        # Mutations require the session-bound CSRF header and same-origin browser context.
        self.assertEqual(client.request("POST", "/api/logout")[0], 403)
        self.assertEqual(client.request("POST", "/api/logout", headers={"X-CSRF-Token": "wrong"})[0], 403)
        self.assertEqual(
            client.request("POST", "/api/logout", headers={"X-CSRF-Token": data["csrf_token"], "Origin": "https://evil.example"})[0],
            403,
        )
        self.assertEqual(
            client.request(
                "POST",
                "/api/logout",
                headers={"X-CSRF-Token": data["csrf_token"], "Sec-Fetch-Site": "cross-site"},
            )[0],
            403,
        )
        self.assertEqual(client.request("POST", "/api/logout", headers=self.signed_headers(data["csrf_token"]))[0], 204)
        self.assertIsNone(client.cookie)
        self.assertEqual(client.request("GET", "/api/projects")[0], 401)
        with db_session(self.config) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sessions WHERE token_hash = ?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone())

    def login_with_origin(self, client: HttpClient, password: str, origin: str):
        payload = json.dumps({"password": password}).encode("utf-8")
        return client.json("POST", "/api/login", body=payload, headers={"Content-Type": "application/json", "Origin": origin})

    # ------------------------------------------------------------ uploads & public preview

    def test_03_upload_guards_audit_and_storage(self) -> None:
        client = HttpClient(self.admin_port)
        status, _headers, session = self.login(client, PASSWORD)
        self.assertEqual(status, 200)
        csrf = session["csrf_token"]

        self.assertEqual(self.upload_raw(client, None, SAMPLE_ZIP, "xingye-showcase.zip")[0], 403)
        self.assertEqual(self.upload_raw(client, "not-the-token", SAMPLE_ZIP, "xingye-showcase.zip")[0], 403)
        status, _headers, data = client.json(
            "POST", "/api/projects", body=b"hello", headers=self.signed_headers(csrf, {"Content-Type": "text/plain"})
        )
        self.assertEqual(status, 415)
        status, _headers, data = client.json(
            "POST", "/api/projects", body=b"not a zip", headers=self.signed_headers(csrf, {"Content-Type": "application/zip"})
        )
        self.assertEqual(status, 422)
        self.assertEqual(data["error"], "not_zip")
        self.assertEqual(client.request("PUT", "/api/projects", body=b"x", headers=self.signed_headers(csrf))[0], 405)

        existing_dirs = {path.name for path in self.config.projects_dir.iterdir()}
        with db_session(self.config) as conn:
            before = conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"]
        project, payload = self.upload(client, csrf, SAMPLE_ZIP, "副本 星野.zip", expected=201)
        self.assertTrue(payload["ok"])
        self.assertEqual(project["page_title"], "星野 · 今夜与你同频")
        self.assertEqual(project["title"], "星野 · 今夜与你同频")
        self.assertEqual(project["status"], "live")
        self.assertEqual(project["view_count"], 0)
        self.assertEqual(project["warning_count"], 0)
        self.assertEqual(payload["summary"]["failed"], 0)
        self.assertEqual(payload["summary"]["manual"], 3)
        checks = project["checks"]
        self.assertEqual(len({item["id"] for item in checks}), len(checks))
        self.assertEqual(sum(1 for item in checks if item["status"] == "pass"), payload["summary"]["passed"])
        self.assertTrue(any(item["status"] == "manual" for item in checks))
        self.assertFalse(any(item["status"] == "fail" for item in checks))
        self.assertEqual([image["path"] for image in project["images"]], [
            "assets/images/avatar.webp",
            "assets/images/cover.webp",
            "assets/images/field.webp",
            "assets/images/night-walk.webp",
        ])
        self.assertTrue(project["share_url"].startswith(self.config.public_base_url + "/s/"))
        self.assertTrue(project["cover_url"].startswith(f"/api/projects/{project['id']}/cover?"))
        self.assertTrue(project["images"][0]["url"].startswith(f"/api/projects/{project['id']}/image?path="))
        with db_session(self.config) as conn:
            row = conn.execute("SELECT storage_key, checks_json FROM projects WHERE id = ?", (project["id"],)).fetchone()
            after = conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"]
        self.assertEqual(after, before + 1)
        self.assertTrue((self.config.projects_dir / row["storage_key"] / "index.html").is_file())
        self.assertNotIn("storage_key", project)
        self.assertIsInstance(json.loads(row["checks_json"]), list)
        self.assertEqual(list(self.config.tmp_dir.iterdir()), [])

        # Quality/experience suggestions do not block: this package is valid under the official validator.
        warning_project, warning_payload = self.upload(client, csrf, WARNINGS_ZIP, "warnings-only-demo.zip", expected=201)
        self.assertTrue(warning_project["share_url"].startswith(self.config.public_base_url + "/s/"))
        self.assertGreater(warning_project["warning_count"], 0)
        self.assertEqual(warning_payload["summary"]["failed"], 0)
        self.assertFalse(any(item["status"] == "fail" for item in warning_project["checks"]))
        warning_ids = {item["id"] for item in warning_project["checks"] if item["status"] == "warn"}
        self.assertTrue({"image-size", "extracted-size", "bgm-autoplay"} <= warning_ids)
        warning_path = warning_project["share_url"].replace(self.config.public_base_url, "")
        preview = self.public()
        self.assertEqual(preview.request("GET", warning_path)[0], 200)
        with db_session(self.config) as conn:
            warning_row = conn.execute("SELECT storage_key FROM projects WHERE id = ?", (warning_project["id"],)).fetchone()
        self.assertTrue((self.config.projects_dir / warning_row["storage_key"] / "index.html").is_file())
        self.assertEqual(list(self.config.tmp_dir.iterdir()), [])

        # Hard rules (same as the official validator): useful report, no project row, no surviving files.
        with db_session(self.config) as conn:
            before_blocked = conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"]
        dirs_before_blocked = {path.name for path in self.config.projects_dir.iterdir()}
        _, rejected = self.upload(client, csrf, BLOCKED_ZIP, "invalid-for-audit-demo.zip", expected=422)
        self.assertEqual(rejected["error"], "audit_failed")
        self.assertGreater(rejected["summary"]["failed"], 0)
        failing = {item["id"] for item in rejected["checks"] if item["status"] == "fail"}
        self.assertTrue({"meta-viewport", "forbidden-tags", "anchors", "external-refs", "script-blocklist", "title"} <= failing)
        with db_session(self.config) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"], before_blocked)
        self.assertEqual({path.name for path in self.config.projects_dir.iterdir()}, dirs_before_blocked)
        self.assertEqual(list(self.config.tmp_dir.iterdir()), [])

        _, rejected_missing = self.upload(client, csrf, MISSING_INDEX_ZIP, "missing-index-demo.zip", expected=422)
        self.assertEqual({item["id"] for item in rejected_missing["checks"] if item["status"] == "fail"}, {"index-present"})
        with db_session(self.config) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"], before_blocked)
        self.assertEqual({path.name for path in self.config.projects_dir.iterdir()}, dirs_before_blocked)
        self.assertEqual(list(self.config.tmp_dir.iterdir()), [])

        status, _headers, listing = self.anonymous_projects()
        self.assertEqual(status, 401)
        status, _headers, listing = client.json("GET", "/api/projects")
        self.assertEqual(status, 200)
        self.assertTrue(any(item["id"] == project["id"] for item in listing["projects"]))
        self.assertFalse(any("checks" in item for item in listing["projects"]))

    def anonymous_projects(self):
        return HttpClient(self.admin_port).json("GET", "/api/projects")

    def test_04_public_preview_headers_views_and_range(self) -> None:
        client, csrf, project = self.create_project("range-test.zip")
        public = self.public()
        prefix = f"/s/{project['share_url'].rstrip('/').rsplit('/', 1)[-1]}"
        status, headers, body = public.request("GET", prefix)
        self.assertEqual(status, 308)
        self.assertEqual(headers["location"], prefix + "/")
        status, headers, body = public.request("GET", prefix + "/")
        self.assertEqual(status, 200)
        entry_length = len(body)
        self.assertIn("星野 · 今夜与你同频", body.decode())
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-robots-tag"], "noindex, nofollow, noarchive")
        self.assertIn("frame-ancestors 'self' " + self.config.admin_origin, headers["content-security-policy"])
        self.assertIn("connect-src 'none'", headers["content-security-policy"])
        self.assertNotIn("set-cookie", headers)
        self.assertEqual(headers["accept-ranges"], "bytes")

        status, headers, body = client.json("GET", f"/api/projects/{project['id']}")
        self.assertEqual(body["project"]["view_count"], 1)
        status, headers, empty = public.request("HEAD", prefix + "/")
        self.assertEqual(status, 200)
        self.assertEqual(empty, b"")
        self.assertEqual(int(headers["content-length"]), entry_length)
        with db_session(self.config) as conn:
            count = conn.execute("SELECT view_count FROM projects WHERE id = ?", (project["id"],)).fetchone()["view_count"]
        self.assertEqual(count, 1, "HEAD must not count as a view")

        status, headers, css = public.request("GET", prefix + "/assets/css/style.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "text/css; charset=utf-8")
        self.assertEqual(headers["cache-control"], "public, max-age=3600")
        status, headers, chunk = public.request("GET", prefix + "/assets/css/style.css", headers={"Range": "bytes=0-9"})
        self.assertEqual(status, 206)
        self.assertEqual(len(chunk), 10)
        self.assertEqual(chunk, css[:10])
        self.assertEqual(headers["content-range"], f"bytes 0-9/{len(css)}")
        status, headers, tail = public.request("GET", prefix + "/assets/css/style.css", headers={"Range": "bytes=-8"})
        self.assertEqual(status, 206)
        self.assertEqual(tail, css[-8:])
        status, headers, audio = public.request("GET", prefix + "/assets/audio/bgm.mp3", headers={"Range": "bytes=0-127"})
        self.assertEqual(status, 206)
        self.assertEqual(headers["content-type"], "audio/mpeg")
        self.assertTrue(audio.startswith(b"ID3"))
        self.assertEqual(public.request("GET", prefix + "/assets/css/style.css", headers={"Range": "bytes=999999-"})[0], 416)
        self.assertEqual(public.request("GET", prefix + "/assets/css/style.css", headers={"Range": "bytes=abc"})[0], 416)
        self.assertEqual(public.request("GET", prefix + "/assets/images/nope.webp")[0], 404)
        self.assertEqual(public.request("GET", prefix + "/assets/css/../css/style.css")[0], 200)
        self.assertEqual(public.request("GET", prefix + "/../index.html")[0], 404)
        self.assertEqual(public.request("GET", "/s/not-a-real-token/")[0], 404)
        self.assertNotIn("星野", public.request("GET", "/s/not-a-real-token/")[2].decode())
        self.assertEqual(self.admin.request("GET", prefix + "/")[0], 404)

    def test_05_title_and_cover_editing(self) -> None:
        client, csrf, project = self.create_project("edit-test.zip")
        original_url = project["share_url"]
        headers = self.signed_headers(csrf, {"Content-Type": "application/json"})
        status, _headers, data = client.json(
            "PATCH",
            f"/api/projects/{project['id']}",
            body=json.dumps({"title": "  星野 ·   雨夜特别场  "}).encode(),
            headers=headers,
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["project"]["title"], "星野 · 雨夜特别场")
        self.assertEqual(data["project"]["share_url"], original_url)
        self.assertEqual(data["project"]["status"], "live")

        for payload in ({"title": ""}, {"title": "名" * 81}, {"title": 12}, {"cover_path": "../index.html"}, {"unknown": True}):
            self.patch(client, csrf, project["id"], payload, expected=400)
        self.patch(client, csrf, project["id"], {"title": "nope"}, expected=403, extra={"Origin": "https://evil.example"})
        self.assertEqual(
            client.request(
                "PATCH",
                f"/api/projects/{project['id']}",
                body=b'{"title":"x"}',
                headers={"Content-Type": "application/json", "X-CSRF-Token": "wrong"},
            )[0],
            403,
        )

        _headers, data = self.patch(client, csrf, project["id"], {"cover_path": "assets/images/field.webp"})
        self.assertEqual(data["project"]["cover_path"], "assets/images/field.webp")
        self.assertIn("cover?path=", data["project"]["cover_url"])
        _headers, data = self.patch(client, csrf, project["id"], {"cover_path": "assets/images/favicon.svg"}, expected=400)
        _headers, data = self.patch(client, csrf, project["id"], {"cover_path": "assets/images/cover.webp"})
        status, response_headers, image = client.request("GET", data["project"]["cover_url"])
        self.assertEqual(status, 200)
        self.assertEqual(response_headers["content-type"], "image/webp")
        self.assertEqual(response_headers["cache-control"], "private, max-age=3600")
        self.assertTrue(image.startswith(b"RIFF"))
        status, response_headers, field = client.request(
            "GET", f"/api/projects/{project['id']}/image?path=assets/images/field.webp"
        )
        self.assertEqual(status, 200)
        self.assertTrue(field.startswith(b"RIFF"))
        self.assertNotEqual(field, image)
        self.assertEqual(
            client.request("GET", f"/api/projects/{project['id']}/image?path=assets/css/style.css")[0], 404
        )
        self.assertEqual(
            client.request("GET", f"/api/projects/{project['id']}/image?path=../index.html")[0], 404
        )

    def test_06_pause_expiry_rotate_and_delete_lifecycle(self) -> None:
        client, csrf, project = self.create_project("lifecycle.zip")
        public = self.public()
        pid = project["id"]
        token = project["share_url"].rstrip("/").rsplit("/", 1)[-1]
        prefix = f"/s/{token}/"
        self.assertEqual(public.request("GET", prefix)[0], 200)

        _, data = self.patch(client, csrf, pid, {"active": False})
        self.assertEqual(data["project"]["status"], "paused")
        status, headers, body = public.request("GET", prefix)
        self.assertEqual(status, 404)
        self.assertIn("正在休息", body.decode())
        self.assertEqual(public.request("GET", prefix + "assets/css/style.css")[0], 404)

        _, data = self.patch(client, csrf, pid, {"active": True})
        self.assertEqual(data["project"]["status"], "live")
        self.assertEqual(public.request("GET", prefix)[0], 200)

        _, data = self.patch(client, csrf, pid, {"expiry_days": 7})
        self.assertEqual(data["project"]["status"], "live")
        self.assertEqual(data["project"]["expiry_days"], 7)
        self.assertIsNotNone(data["project"]["expires_at"])
        self.assertEqual(public.request("GET", prefix)[0], 200)
        self.patch(client, csrf, pid, {"expiry_days": 0}, expected=400)
        self.patch(client, csrf, pid, {"expiry_days": True}, expected=400)

        with db_session(self.config) as conn:
            conn.execute("UPDATE projects SET expires_at = ? WHERE id = ?", (int(time.time()) - 5, pid))
            conn.commit()
        status, _headers, data = client.json("GET", f"/api/projects/{pid}")
        self.assertEqual(data["project"]["status"], "expired")
        status, headers, body = public.request("GET", prefix)
        self.assertEqual(status, 410)
        self.assertIn("已经过期", body.decode())
        self.assertEqual(public.request("GET", prefix + "assets/css/style.css")[0], 410)
        self.patch(client, csrf, pid, {"active": True}, expected=400)
        self.patch(client, csrf, pid, {"active": False}, expected=200)
        _, data = self.patch(client, csrf, pid, {"active": True, "expiry_days": None})
        self.assertEqual(data["project"]["status"], "live")
        self.assertIsNone(data["project"]["expiry_days"])
        self.assertEqual(public.request("GET", prefix)[0], 200)

        status, _headers, rotated = client.json("POST", f"/api/projects/{pid}/rotate", headers=self.signed_headers(csrf))
        self.assertEqual(status, 200)
        new_url = rotated["project"]["share_url"]
        self.assertNotEqual(new_url, project["share_url"])
        new_prefix = f"/s/{new_url.rstrip('/').rsplit('/', 1)[-1]}/"
        self.assertEqual(public.request("GET", prefix)[0], 404)
        self.assertEqual(public.request("GET", new_prefix)[0], 200)
        self.assertEqual(client.request("POST", f"/api/projects/{pid}/rotate")[0], 403)

        with db_session(self.config) as conn:
            storage_key = conn.execute("SELECT storage_key FROM projects WHERE id = ?", (pid,)).fetchone()["storage_key"]
        folder = self.config.projects_dir / storage_key
        self.assertTrue(folder.is_dir())
        self.assertEqual(client.request("DELETE", f"/api/projects/{pid}", headers=self.signed_headers(csrf))[0], 204)
        self.assertFalse(folder.exists())
        self.assertEqual(public.request("GET", new_prefix)[0], 404)
        self.assertEqual(client.request("GET", f"/api/projects/{pid}")[0], 404)
        self.assertEqual(client.request("DELETE", f"/api/projects/{pid}", headers=self.signed_headers(csrf))[0], 404)
        self.assertEqual(public.request("GET", prefix + "assets/audio/bgm.mp3")[0], 404)

    def test_07_covers_and_qr_are_private(self) -> None:
        client, csrf, project = self.create_project("qr-test.zip")
        status, headers, svg = client.request("GET", f"/api/projects/{project['id']}/qr.svg")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "image/svg+xml; charset=utf-8")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertIn(b"<svg", svg)
        self.assertTrue((self.config.projects_dir / self.projects_storage_key(project["id"]) / "index.html").is_file())
        anonymous = HttpClient(self.admin_port)
        self.assertEqual(anonymous.request("GET", f"/api/projects/{project['id']}/qr.svg")[0], 401)

    def projects_storage_key(self, project_id: int) -> str:
        with db_session(self.config) as conn:
            return conn.execute("SELECT storage_key FROM projects WHERE id = ?", (project_id,)).fetchone()["storage_key"]

    # ------------------------------------------------------------ password & malformed input

    def test_08_password_change_revokes_other_sessions(self) -> None:
        first = HttpClient(self.admin_port)
        second = HttpClient(self.admin_port)
        self.assertEqual(self.login(first, PASSWORD)[0], 200)
        self.assertEqual(self.login(second, PASSWORD)[0], 200)
        first_csrf = first.json("GET", "/api/session")[2]["csrf_token"]
        second_csrf = second.json("GET", "/api/session")[2]["csrf_token"]
        self.assertEqual(first.request("GET", "/api/projects")[0], 200)
        self.assertEqual(second.request("GET", "/api/projects")[0], 200)

        def change(payload, csrf=first_csrf, expected=200):
            status, _headers, data = first.json(
                "POST",
                "/api/password",
                body=json.dumps(payload).encode(),
                headers=self.signed_headers(csrf, {"Content-Type": "application/json"}),
            )
            self.assertEqual(status, expected, data)
            return data

        change({"current_password": "wrong", "new_password": NEW_PASSWORD}, expected=403)
        change({"current_password": PASSWORD, "new_password": "short"}, expected=400)
        change({"current_password": PASSWORD, "new_password": PASSWORD}, expected=400)
        change({"current_password": PASSWORD, "new_password": "x" * 257}, expected=400)
        change({"current_password": PASSWORD, "new_password": NEW_PASSWORD}, csrf="wrong", expected=403)
        data = change({"current_password": PASSWORD, "new_password": NEW_PASSWORD})
        self.assertTrue(data["ok"])
        self.assertEqual(first.request("GET", "/api/projects")[0], 200)
        self.assertEqual(second.request("GET", "/api/projects")[0], 401)

        with db_session(self.config) as conn:
            stored = conn.execute("SELECT value FROM settings WHERE key = ?", (PASSWORD_KEY,)).fetchone()["value"]
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertNotIn(PASSWORD, stored)
        self.assertNotIn(NEW_PASSWORD, stored)
        fresh = HttpClient(self.admin_port)
        self.assertEqual(self.login(fresh, PASSWORD)[0], 401)
        self.admin_app.limiter.reset("127.0.0.1")
        self.assertEqual(self.login(fresh, NEW_PASSWORD)[0], 200)

        # Restore the known test password for any tests that follow.
        fresh_csrf = fresh.json("GET", "/api/session")[2]["csrf_token"]
        first_csrf = first.json("GET", "/api/session")[2]["csrf_token"]
        # The first client's old session was kept, so it can restore the password.
        status, _headers, _data = first.json(
            "POST",
            "/api/password",
            body=json.dumps({"current_password": NEW_PASSWORD, "new_password": PASSWORD}).encode(),
            headers=self.signed_headers(first_csrf, {"Content-Type": "application/json"}),
        )
        self.assertEqual(status, 200)
        self.assertEqual(fresh.request("GET", "/api/projects")[0], 401)
        client_after = HttpClient(self.admin_port)
        self.admin_app.limiter.reset("127.0.0.1")
        self.assertEqual(self.login(client_after, PASSWORD)[0], 200)
        self.assertNotEqual(first_csrf, second_csrf)

    def test_09_malformed_requests_and_oversize_guard(self) -> None:
        client = HttpClient(self.admin_port)
        status, _headers, bad = client.json(
            "POST", "/api/login", body=b"not-json", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(bad["error"], "bad_json")
        status, _headers, bad = client.json(
            "POST", "/api/login", body=b"[]", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(bad["error"], "bad_json")
        status, _headers, session = self.login(client, PASSWORD)
        self.assertEqual(status, 200)
        csrf = session["csrf_token"]
        status, _headers, data = client.json(
            "PATCH",
            f"/api/projects/{self.project_id}",
            body=b"[]",
            headers=self.signed_headers(csrf, {"Content-Type": "application/json"}),
        )
        self.assertEqual(status, 400)
        oversized = b"\x00" * (20 * 1024 * 1024 + 1)
        status, _headers, data = client.request(
            "POST",
            "/api/projects",
            body=oversized,
            headers=self.signed_headers(
                csrf,
                {"Content-Type": "application/zip"},
            ),
        )
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(data)["error"], "zip_too_large")

        # No lingering temporary upload directories after rejected requests.
        self.assertEqual(list(self.config.tmp_dir.iterdir()), [])

    def test_10_wrapped_zip_and_case_space_unicode_paths_preview(self) -> None:
        html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>页面内标题</title>
<link rel="stylesheet" href="Styles/Theme.CSS"></head><body>
<h1 id="top">包裹目录样本</h1>
<img src="images/My%20Photo.PNG" alt=""><img src="images/%E5%A4%9C%E8%89%B2.png" alt="">
<script src="scripts/App.JS"></script></body></html>"""
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp) / "wrapped.zip"
            with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("showcase/index.html", html.encode())
                archive.writestr("showcase/Styles/Theme.CSS", "body{color:#123456}")
                archive.writestr("showcase/scripts/App.JS", "document.body.dataset.ready='1';")
                archive.writestr("showcase/images/My Photo.PNG", b"\x89PNG\r\n\x1a\n" + b"0" * 32)
                archive.writestr("showcase/images/夜色.png", b"\x89PNG\r\n\x1a\n" + b"1" * 32)
                archive.writestr("showcase/showcase-manifest.json", '{"title":"包裹样本 · 夜行"}')
                archive.writestr("__MACOSX/showcase/._index.html", b"mac resource fork")
                archive.writestr("showcase/.DS_Store", b"finder junk")

            client = HttpClient(self.admin_port)
            status, _headers, session = self.login(client, PASSWORD)
            self.assertEqual(status, 200, session)
            project, payload = self.upload(client, session["csrf_token"], package, "wrapped.zip", expected=201)
            self.assertEqual(payload["summary"]["failed"], 0)
            self.assertEqual(project["title"], "包裹样本 · 夜行")
            self.assertEqual(project["file_count"], 6)
            self.assertEqual(project["warning_count"], 0)

            prefix = project["share_url"].replace(self.config.public_base_url, "")
            public = self.public()
            status, _headers, body = public.request("GET", prefix)
            self.assertEqual(status, 200, "root index after stripping the common wrapper folder")
            self.assertIn("包裹目录样本", body.decode("utf-8"))
            self.assertEqual(public.request("GET", prefix + "Styles/Theme.CSS")[0], 200)
            self.assertEqual(public.request("GET", prefix + "scripts/App.JS")[0], 200)
            self.assertEqual(public.request("GET", prefix + "images/My%20Photo.PNG")[0], 200)
            self.assertEqual(public.request("GET", prefix + "images/%E5%A4%9C%E8%89%B2.png")[0], 200)
            self.assertEqual(public.request("GET", prefix + "images/not-there.png")[0], 404)


if __name__ == "__main__":
    unittest.main()
