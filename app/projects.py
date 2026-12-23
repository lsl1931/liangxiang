from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import time
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

from .audit import AuditResult
from .audit import IMAGE_EXTENSIONS
from .audit import audit_zip
from .config import Config


LOGGER = logging.getLogger("liangxiang")


def iso_time(timestamp: int | None) -> str | None:
    if timestamp is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(timestamp)))


def project_status(row: sqlite3.Row, now: int | None = None) -> str:
    now = int(time.time()) if now is None else now
    expires_at = row["expires_at"]
    if expires_at is not None and int(expires_at) <= now:
        return "expired"
    return "live" if bool(row["active"]) else "paused"


def _new_share_token(conn: sqlite3.Connection) -> str:
    for _ in range(12):
        token = secrets.token_urlsafe(16)
        exists = conn.execute("SELECT 1 FROM projects WHERE share_token = ?", (token,)).fetchone()
        if exists is None:
            return token
    raise RuntimeError("无法生成唯一的分享标识。")


def _new_storage_key() -> str:
    return secrets.token_hex(12)


def serialize_project(
    row: sqlite3.Row,
    config: Config,
    *,
    detail: bool = False,
) -> dict[str, Any]:
    now = int(time.time())
    status = project_status(row, now)
    token = row["share_token"]
    cover_path = row["cover_path"]
    cover_url = None
    if cover_path:
        cover_url = f"/api/projects/{row['id']}/cover?path={quote(cover_path)}&v={int(row['updated_at'])}"
    share_url = config.share_url(token)
    data: dict[str, Any] = {
        "id": row["id"],
        "title": row["title"],
        "page_title": row["page_title"],
        "status": status,
        "active": bool(row["active"]),
        "created_at": iso_time(row["created_at"]),
        "updated_at": iso_time(row["updated_at"]),
        "expires_at": iso_time(row["expires_at"]),
        "expiry_days": row["expiry_days"],
        "share_url": share_url,
        "preview_url": share_url,
        "cover_url": cover_url,
        "cover_path": cover_path,
        "qr_url": f"/api/projects/{row['id']}/qr.svg?v={int(row['updated_at'])}",
        "zip_bytes": row["zip_bytes"],
        "total_bytes": row["total_bytes"],
        "file_count": row["file_count"],
        "warning_count": row["warning_count"],
        "view_count": row["view_count"],
        "last_viewed_at": iso_time(row["last_viewed_at"]),
    }
    if detail:
        try:
            checks = json.loads(row["checks_json"] or "[]")
        except (TypeError, json.JSONDecodeError):
            checks = []
        data["checks"] = checks
        images = cover_images(config.projects_dir / row["storage_key"])
        data["images"] = [
            {
                "path": image,
                "url": f"/api/projects/{row['id']}/image?path={quote(image)}&v={int(row['updated_at'])}",
            }
            for image in images
        ]
    return data


def scan_images(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    images: list[str] = []
    for path in sorted(folder.rglob("*")):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
            images.append(path.relative_to(folder).as_posix())
    return images


def cover_images(folder: Path) -> list[str]:
    """Images that make sense as a cover (exclude tiny favicons)."""
    return [
        image
        for image in scan_images(folder)
        if "favicon" not in PurePosixPath(image).name
    ]


def list_projects(conn: sqlite3.Connection, config: Config) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC, id DESC").fetchall()
    return [serialize_project(row, config) for row in rows]


def get_project_row(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM projects WHERE id = ?", (int(project_id),)).fetchone()


def get_project_detail(conn: sqlite3.Connection, config: Config, project_id: int) -> dict[str, Any] | None:
    row = get_project_row(conn, project_id)
    return serialize_project(row, config, detail=True) if row is not None else None


def import_zip(conn: sqlite3.Connection, config: Config, zip_path: Path, original_name: str) -> tuple[int, dict[str, Any]]:
    storage_key = _new_storage_key()
    audit_dir = config.tmp_dir / f"audit-{storage_key}"
    try:
        result: AuditResult = audit_zip(zip_path, audit_dir)
        if not result.ok:
            shutil.rmtree(audit_dir, ignore_errors=True)
            return 422, {
                "ok": False,
                "error": "audit_failed",
                "message": "这个 ZIP 有不符合正式平台当前上传规则的项目，暂时不能生成分享链接。",
                "summary": _audit_summary(result),
                "checks": result.checks,
            }

        final_dir = config.projects_dir / storage_key
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(audit_dir), str(final_dir))
        now = int(time.time())
        token = _new_share_token(conn)
        fallback_title = Path(original_name or "未命名作品").stem.strip() or "未命名作品"
        title = (result.title or fallback_title or "未命名作品")[:160]
        try:
            cursor = conn.execute(
                """
                INSERT INTO projects(
                    storage_key, title, page_title, share_token, cover_path,
                    zip_bytes, total_bytes, file_count, warning_count, checks_json,
                    active, expires_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, NULL, ?, ?)
                """,
                (
                    storage_key,
                    title,
                    result.title,
                    token,
                    result.cover_path,
                    result.zip_bytes,
                    result.total_bytes,
                    result.file_count,
                    result.warning_count,
                    json.dumps(result.checks, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            conn.commit()
            project_id = int(cursor.lastrowid)
        except Exception:
            shutil.rmtree(final_dir, ignore_errors=True)
            raise
        row = get_project_row(conn, project_id)
        if row is None:
            raise RuntimeError("作品写入后无法读取。")
        return 201, {
            "ok": True,
            "project": serialize_project(row, config, detail=True),
            "summary": _audit_summary(result),
        }
    finally:
        if audit_dir.exists():
            shutil.rmtree(audit_dir, ignore_errors=True)


def _audit_summary(result: AuditResult) -> dict[str, int]:
    return {
        "passed": sum(1 for item in result.checks if item["status"] == "pass"),
        "warnings": sum(1 for item in result.checks if item["status"] == "warn"),
        "manual": sum(1 for item in result.checks if item["status"] == "manual"),
        "failed": sum(1 for item in result.checks if item["status"] == "fail"),
    }


def update_project(
    conn: sqlite3.Connection,
    config: Config,
    project_id: int,
    payload: dict[str, Any],
) -> dict[str, Any] | None:
    row = get_project_row(conn, project_id)
    if row is None:
        return None
    updates: dict[str, Any] = {}
    now = int(time.time())

    if "title" in payload:
        raw_title = payload["title"]
        if not isinstance(raw_title, str):
            raise ValueError("作品名称格式不正确。")
        title = re.sub(r"[\x00-\x1f\x7f]+", " ", raw_title)
        title = re.sub(r"\s+", " ", title).strip()
        if not title:
            raise ValueError("作品名称不能为空。")
        if len(title) > 80:
            raise ValueError("作品名称请控制在 80 个字符以内。")
        updates["title"] = title

    if "active" in payload:
        if not isinstance(payload["active"], bool):
            raise ValueError("启用状态格式不正确。")
        updates["active"] = 1 if payload["active"] else 0

    if "expiry_days" in payload:
        value = payload["expiry_days"]
        if value is None:
            updates["expires_at"] = None
            updates["expiry_days"] = None
        else:
            if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= 3650):
                raise ValueError("有效期需为 1–3650 天，或选择长期有效。")
            updates["expires_at"] = now + value * 86400
            updates["expiry_days"] = value

    if "cover_path" in payload:
        cover_path = payload["cover_path"]
        if not isinstance(cover_path, str) or cover_path not in cover_images(config.projects_dir / row["storage_key"]):
            raise ValueError("所选封面不在这个作品的图片里。")
        updates["cover_path"] = cover_path

    if "active" in payload and payload["active"] is True:
        effective_expires = updates.get("expires_at", row["expires_at"])
        if effective_expires is not None and int(effective_expires) <= now and "expiry_days" not in payload:
            raise ValueError("这个链接已经过期，请先重新设置有效期再恢复展示。")

    if updates:
        updates["updated_at"] = now
        assignments = ", ".join(f"{column} = ?" for column in updates)
        conn.execute(
            f"UPDATE projects SET {assignments} WHERE id = ?",
            (*updates.values(), int(project_id)),
        )
        conn.commit()
    updated = get_project_row(conn, project_id)
    return serialize_project(updated, config, detail=True) if updated is not None else None


def rotate_share_token(conn: sqlite3.Connection, config: Config, project_id: int) -> dict[str, Any] | None:
    row = get_project_row(conn, project_id)
    if row is None:
        return None
    token = _new_share_token(conn)
    now = int(time.time())
    conn.execute(
        "UPDATE projects SET share_token = ?, updated_at = ? WHERE id = ?",
        (token, now, int(project_id)),
    )
    conn.commit()
    updated = get_project_row(conn, project_id)
    return serialize_project(updated, config, detail=True) if updated is not None else None


def delete_project(conn: sqlite3.Connection, config: Config, project_id: int) -> bool:
    row = get_project_row(conn, project_id)
    if row is None:
        return False
    source = config.projects_dir / row["storage_key"]
    trash = config.tmp_dir / f"trash-{row['storage_key']}-{secrets.token_hex(3)}"
    moved = False
    try:
        if source.exists():
            os.replace(source, trash)
            moved = True
        conn.execute("DELETE FROM projects WHERE id = ?", (int(project_id),))
        conn.commit()
    except Exception:
        if moved and trash.exists() and not source.exists():
            os.replace(trash, source)
        raise
    if trash.exists():
        shutil.rmtree(trash, ignore_errors=True)
    return True


def get_public_project(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    if not token or len(token) > 128:
        return None
    return conn.execute("SELECT * FROM projects WHERE share_token = ?", (token,)).fetchone()


def record_view(conn: sqlite3.Connection, project_id: int) -> None:
    now = int(time.time())
    conn.execute(
        "UPDATE projects SET view_count = view_count + 1, last_viewed_at = ? WHERE id = ?",
        (now, int(project_id)),
    )
    conn.commit()
