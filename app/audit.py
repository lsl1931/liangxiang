"""「亮相」预览平台的上传前体检。

硬门槛与正式平台 `ShowcasePackageValidator` 当前源码对齐：路径、体积、文件类型、
入口、HTML/CSS/JS/SVG/JSON、资源引用和 manifest 等不通过时，预览链接不会生成。
质量或体验建议只作提醒；真机体验仍单独列出，不会假装已经验证。
"""

from __future__ import annotations

import json
import posixpath
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote_plus

from .config import MIB


# ---------------------------------------------------------------------------
# Limits (same defaults as ShowcasePackageLimits / ShowcasePackageValidator)
# ---------------------------------------------------------------------------

MAX_ZIP_BYTES = 20 * MIB
MAX_EXTRACTED_BYTES = 12 * MIB
MAX_NON_ENTRY_BYTES = 4 * MIB
MAX_HTML_BYTES = 2 * MIB
MAX_FILES = 200
MAX_TITLE_CHARS = 160
MAX_PATH_LENGTH = 240

# These are quality suggestions in the official document. They never block upload.
SOFT_TOTAL_BYTES = 6 * MIB
SOFT_IMAGE_TARGET_BYTES = 250 * 1024
SOFT_IMAGE_BYTES = 400 * 1024

ALLOWED_EXTENSIONS = {
    ".html",
    ".css",
    ".js",
    ".json",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".svg",
    ".woff",
    ".woff2",
    ".ttf",
    ".mp3",
    ".wav",
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"}
FORBIDDEN_TAGS = {"form", "iframe", "object", "embed", "base", "video", "portal"}
SVG_FORBIDDEN_TAGS = {"script", "foreignobject", "iframe", "object", "embed", "a"}
ENTRY_PATH = "index.html"
MANIFEST_PATH = "showcase-manifest.json"
DEFAULT_TITLE = "陪玩展示页"

# Exact regular expressions from ShowcasePackageValidator (case-sensitive, as in Java).
SCRIPT_BLOCKLIST: list[tuple[str, re.Pattern[str]]] = [
    ("fetch(", re.compile(r"\bfetch\s*\(")),
    ("XMLHttpRequest", re.compile(r"\bXMLHttpRequest\b")),
    ("WebSocket(", re.compile(r"\bWebSocket\s*\(")),
    ("sendBeacon(", re.compile(r"\bsendBeacon\s*\(")),
    ("localStorage", re.compile(r"\blocalStorage\b")),
    ("sessionStorage", re.compile(r"\bsessionStorage\b")),
    ("document.cookie", re.compile(r"\bdocument\s*\.\s*cookie\b")),
    ("window.top / window.parent / window.opener", re.compile(r"\bwindow\s*\.\s*(?:top|parent|opener)\b")),
    ("window.open(", re.compile(r"\bwindow\s*\.\s*open\s*\(")),
    ("location.assign( / location.replace(", re.compile(r"\blocation\s*\.\s*(?:assign|replace)\s*\(")),
    ("navigator.serviceWorker", re.compile(r"\bnavigator\s*\.\s*serviceWorker\b")),
    ("importScripts(", re.compile(r"\bimportScripts\s*\(")),
    ("new Worker( / new SharedWorker(", re.compile(r"\bnew\s+(?:Shared)?Worker\s*\(")),
    ("eval(", re.compile(r"\beval\s*\(")),
    ("new Function(", re.compile(r"\bnew\s+Function\s*\(")),
]

# Same patterns as the Java validator. No DOTALL: Java's `.` does not cross line breaks.
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
CSS_IMPORT_RE = re.compile(r"@import\s+(?:url\(\s*)?(['\"])(.*?)\1", re.IGNORECASE)
HTML_REFERENCE_ATTRS = ("src", "href", "poster", "data", "action")
EXTERNAL_SCHEMES = ("http:", "https:", "ws:", "wss:", "ftp:", "mailto:", "tel:", "javascript:")
BAD_PERCENT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")


@dataclass
class AuditResult:
    ok: bool
    checks: list[dict[str, Any]] = field(default_factory=list)
    title: str = ""
    cover_path: str | None = None
    zip_bytes: int = 0
    total_bytes: int = 0
    file_count: int = 0
    warning_count: int = 0
    files: dict[str, int] = field(default_factory=dict)


class _PageParser(HTMLParser):
    """A small Jsoup-like collector for tags, scripts, style blocks and the first title."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.title_parts: list[str] = []
        self.scripts: list[tuple[dict[str, str], str]] = []
        self.styles: list[str] = []
        self._title_open = False
        self._title_done = False
        self._capture: str | None = None
        self._capture_attrs: dict[str, str] = {}
        self._capture_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        clean = {key.lower(): (value if value is not None else "") for key, value in attrs}
        self.tags.append((tag, clean))
        if tag == "title" and not self._title_done and not self._title_open:
            self._title_open = True
        if tag in {"script", "style"}:
            self._capture = tag
            self._capture_attrs = clean
            self._capture_parts = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self._title_open:
            self.title_parts.append(data)
        if self._capture is not None:
            self._capture_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title" and self._title_open:
            self._title_open = False
            self._title_done = True
        if tag == self._capture:
            content = "".join(self._capture_parts)
            if tag == "script":
                self.scripts.append((self._capture_attrs, content))
            elif tag == "style":
                self.styles.append(content)
            self._capture = None
            self._capture_attrs = {}
            self._capture_parts = []

    def close(self) -> None:
        super().close()
        if self._capture == "script":
            self.scripts.append((self._capture_attrs, "".join(self._capture_parts)))
        elif self._capture == "style":
            self.styles.append("".join(self._capture_parts))
        self._capture = None
        self._capture_parts = []


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _add(
    checks: list[dict[str, Any]],
    check_id: str,
    group: str,
    label: str,
    status: str,
    detail: str,
) -> None:
    checks.append({"id": check_id, "group": group, "label": label, "status": status, "detail": detail})


def _fmt_size(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < MIB:
        return f"{num / 1024:.1f} KB"
    return f"{num / MIB:.2f} MB"


def _short_list(items: list[str], limit: int = 3) -> str:
    unique: list[str] = []
    for item in items:
        if item not in unique:
            unique.append(item)
    shown = "、".join(unique[:limit])
    if len(unique) > limit:
        shown += f" 等 {len(unique)} 项"
    return shown


def _java_len(value: str) -> int:
    """Java String.length() counts UTF-16 code units, not Unicode code points."""
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def _is_iso_control(ch: str) -> bool:
    code = ord(ch)
    return code <= 0x1F or 0x7F <= code <= 0x9F


def _looks_like_svg_name(tag: str) -> bool:
    return tag.lower() in SVG_FORBIDDEN_TAGS


# ---------------------------------------------------------------------------
# Path, reference and content validation (mirrors ShowcasePackageValidator)
# ---------------------------------------------------------------------------


def _normalize_path(raw_path: str) -> str:
    value = (raw_path or "").replace("\\", "/").strip()
    while value.startswith("./"):
        value = value[2:]
    if (
        not value
        or value.startswith("/")
        or _java_len(value) > MAX_PATH_LENGTH
        or re.match(r"^[A-Za-z]:", value)
    ):
        raise ValueError("路径无效、为绝对路径或超过 240 字符")
    segments: list[str] = []
    for segment in value.split("/"):
        if segment == "" or segment == ".":
            continue
        if segment == "..":
            raise ValueError("路径包含 .. 穿越")
        if any(_is_iso_control(ch) for ch in segment):
            raise ValueError("路径包含控制字符")
        segments.append(segment)
    if not segments:
        raise ValueError("路径规范化后为空")
    return "/".join(segments)


def _is_ignored_archive_entry(raw_name: str) -> bool:
    name = (raw_name or "").replace("\\", "/")
    return name.startswith("__MACOSX/") or name.endswith(".DS_Store")


def _strip_common_root(files: dict[str, zipfile.ZipInfo]) -> dict[str, zipfile.ZipInfo]:
    """Same behavior as normalizePackageRoot: strip one common top-level folder, if any."""
    if ENTRY_PATH in files:
        return dict(files)
    top_levels: set[str] = set()
    for path in files:
        separator = path.find("/")
        if separator <= 0:
            return dict(files)
        top_levels.add(path[:separator])
    if len(top_levels) != 1:
        return dict(files)
    prefix = next(iter(top_levels)) + "/"
    normalized: dict[str, zipfile.ZipInfo] = {}
    for path, info in files.items():
        remainder = path[len(prefix) :]
        key = _normalize_path(remainder)
        normalized[key] = info
    return normalized


def _raw_text(data: bytes) -> str:
    # Java uses new String(bytes, UTF_8), which replaces malformed bytes instead of throwing.
    return data.decode("utf-8", "replace")


def _validate_reference(
    source_path: str,
    raw_reference: str,
    paths: set[str],
    allow_data: bool,
    external_hits: list[str],
    missing_refs: list[str],
    context: str,
) -> None:
    reference = (raw_reference or "").strip()
    if not reference or reference.startswith("#"):
        return
    lower = reference.lower()
    if lower.startswith("data:"):
        if not allow_data:
            external_hits.append(f"{context} 使用了不允许的 data 地址（{reference[:64]}）")
        return
    if lower.startswith("blob:"):
        if not allow_data:
            external_hits.append(f"{context} 使用了不允许的 blob 地址（{reference[:64]}）")
        return
    if reference.startswith("/") or reference.startswith("//") or lower.startswith(EXTERNAL_SCHEMES):
        external_hits.append(f"{context} → {reference[:88]}")
        return

    without_fragment = reference.split("#", 1)[0]
    without_query = without_fragment.split("?", 1)[0]
    if BAD_PERCENT_RE.search(without_query):
        external_hits.append(f"{context} 引用了无效地址 {reference[:80]}")
        return
    try:
        decoded = unquote_plus(without_query, encoding="utf-8", errors="replace")
    except ValueError:
        external_hits.append(f"{context} 引用了无效地址 {reference[:80]}")
        return

    base = source_path.rsplit("/", 1)[0] + "/" if "/" in source_path else ""
    segments: list[str] = []
    for segment in (base + decoded).split("/"):
        if segment == "" or segment == ".":
            continue
        if segment == "..":
            if not segments:
                external_hits.append(f"{context} 引用了越出包根目录的地址 {reference[:80]}")
                return
            segments.pop()
            continue
        if any(_is_iso_control(ch) for ch in segment):
            external_hits.append(f"{context} 引用了无效地址 {reference[:80]}")
            return
        segments.append(segment)
    if not segments:
        external_hits.append(f"{context} 引用了无效地址 {reference[:80]}")
        return
    resolved = "/".join(segments)
    if resolved not in paths:
        missing_refs.append(f"{context} → {reference[:88]}")


def _scan_css(
    source_path: str,
    css: str,
    paths: set[str],
    external_hits: list[str],
    missing_refs: list[str],
) -> None:
    # Deliberately do not strip comments: the official validator applies these patterns to the raw text.
    for match in CSS_URL_RE.finditer(css):
        _validate_reference(source_path, match.group(2), paths, True, external_hits, missing_refs, f"{source_path} url()")
    for match in CSS_IMPORT_RE.finditer(css):
        _validate_reference(source_path, match.group(2), paths, False, external_hits, missing_refs, f"{source_path} @import")


def _audit_html(
    content: str,
    paths: set[str],
    external_hits: list[str],
    missing_refs: list[str],
    checks: list[dict[str, Any]],
) -> tuple[_PageParser, str]:
    parser = _PageParser()
    try:
        parser.feed(content)
        parser.close()
    except Exception:
        # Jsoup is very tolerant; reaching this means the content is too malformed to inspect.
        pass

    has_viewport = any(
        tag == "meta" and attrs.get("name", "").strip().lower() == "viewport"
        for tag, attrs in parser.tags
    )
    _add(
        checks,
        "meta-viewport",
        "页面与离线",
        "index.html 包含 viewport meta",
        "pass" if has_viewport else "fail",
        "已包含 viewport 设置。" if has_viewport else "缺少 <meta name=\"viewport\" …>；正式平台会拒绝上传。",
    )

    forbidden: list[str] = []
    for tag, attrs in parser.tags:
        if tag in FORBIDDEN_TAGS:
            forbidden.append(f"<{tag}>")
        if tag == "meta" and "http-equiv" in attrs:
            forbidden.append("meta[http-equiv]")
        if tag == "a" and "target" in attrs:
            forbidden.append("<a target>")
    if forbidden:
        _add(
            checks,
            "forbidden-tags",
            "页面与离线",
            "不使用被禁止的标签与属性",
            "fail",
            "发现 " + "、".join(dict.fromkeys(forbidden)) + "；正式平台会拒绝这些内容。",
        )
    else:
        _add(
            checks,
            "forbidden-tags",
            "页面与离线",
            "不使用被禁止的标签与属性",
            "pass",
            "未发现 form、iframe、video、meta[http-equiv]、a[target] 等禁用项。",
        )

    bad_anchors: list[str] = []
    for tag, attrs in parser.tags:
        if tag != "a":
            continue
        href = attrs.get("href")
        if href is not None and href.strip() and not href.strip().startswith("#"):
            bad_anchors.append(f"<a href={href!r}>")
    if bad_anchors:
        _add(
            checks,
            "anchors",
            "页面与离线",
            "<a> 链接只使用 # 页内锚点",
            "fail",
            _short_list(bad_anchors) + "；正式平台会拒绝非页内锚点链接。",
        )
    else:
        _add(checks, "anchors", "页面与离线", "<a> 链接只使用 # 页内锚点", "pass", "所有非空 <a href> 都是页内锚点。")

    # Reference attributes on every element, plus inline style and srcset.
    for tag, attrs in parser.tags:
        for attr in HTML_REFERENCE_ATTRS:
            value = attrs.get(attr)
            if value is None or not value.strip():
                continue
            if attr == "href":
                if tag == "a":
                    continue
                allow_data = False
            elif attr == "src":
                # <script src> is revalidated by the Java validator with allowData=false.
                allow_data = tag != "script"
            elif attr == "poster":
                allow_data = True
            else:
                allow_data = False
            _validate_reference(ENTRY_PATH, value, paths, allow_data, external_hits, missing_refs, f"<{tag} {attr}>")
        srcset = attrs.get("srcset", "")
        if srcset.strip():
            for candidate in srcset.split(","):
                pieces = candidate.strip().split(None, 1)
                if pieces:
                    _validate_reference(ENTRY_PATH, pieces[0], paths, True, external_hits, missing_refs, f"<{tag} srcset>")
        style = attrs.get("style", "")
        if style.strip():
            _scan_css(ENTRY_PATH, style, paths, external_hits, missing_refs)

    for style_block in parser.styles:
        _scan_css(ENTRY_PATH, style_block, paths, external_hits, missing_refs)

    raw_title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()
    return parser, raw_title


def _audit_svg(
    name: str,
    content: str,
    external_hits: list[str],
    missing_refs: list[str],
) -> list[str]:
    issues: list[str] = []
    parser = _PageParser()
    try:
        parser.feed(content)
        parser.close()
    except Exception:
        return [f"{name} 无法解析"]
    for tag, attrs in parser.tags:
        if _looks_like_svg_name(tag):
            issues.append(f"{name} 包含 <{tag}>")
        for attr in ("href", "src", "style"):
            value = attrs.get(attr)
            if value is None or not value.strip():
                continue
            ext_local: list[str] = []
            miss_local: list[str] = []
            _validate_reference(name, value, set(), attr == "style", ext_local, miss_local, f"{name} <{attr}>")
            external_hits.extend(ext_local)
            missing_refs.extend(miss_local)
            issues.extend(ext_local)
            issues.extend(miss_local)
    return issues


def _json_load_object(raw: bytes) -> tuple[dict[str, Any] | None, str | None]:
    try:
        text = _raw_text(raw).lstrip("\ufeff")
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None, "无法解析为 JSON"
    if not isinstance(value, dict):
        return None, "JSON 顶层必须是对象"
    return value, None


def _json_as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return ""


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


def audit_zip(zip_path: str | Path, extract_dir: str | Path) -> AuditResult:
    zip_path = Path(zip_path)
    extract_dir = Path(extract_dir)
    checks: list[dict[str, Any]] = []
    zip_size = zip_path.stat().st_size if zip_path.exists() else 0
    result = AuditResult(ok=False, checks=checks, zip_bytes=zip_size)

    if zip_size <= MAX_ZIP_BYTES:
        _add(checks, "zip-size", "文件包与体积", "ZIP 不超过 20 MB", "pass", f"当前 {_fmt_size(zip_size)}")
    else:
        _add(checks, "zip-size", "文件包与体积", "ZIP 不超过 20 MB", "fail", f"当前 {_fmt_size(zip_size)}，超过正式平台上限。")

    try:
        archive = zipfile.ZipFile(zip_path, "r")
    except (zipfile.BadZipFile, OSError, ValueError):
        _add(checks, "zip-readable", "文件包与体积", "ZIP 能被正常读取", "fail", "文件不是完整的 ZIP，或已经损坏。")
        return _finalize(result)

    with archive:
        # First mirror readZip(): ignore directories / macOS junk, normalize paths and reject duplicates.
        raw_files: dict[str, zipfile.ZipInfo] = {}
        path_issues: list[str] = []
        duplicates: list[str] = []
        for info in archive.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename
            if _is_ignored_archive_entry(raw_name):
                continue
            try:
                normalized = _normalize_path(raw_name)
            except ValueError as exc:
                path_issues.append(f"{raw_name!r}（{exc}）")
                continue
            if normalized in raw_files:
                duplicates.append(normalized)
                continue
            raw_files[normalized] = info
        result.file_count = len(raw_files)

        _add(checks, "zip-readable", "文件包与体积", "ZIP 能被正常读取", "pass", "压缩包结构可读取。")

        _add(
            checks,
            "zip-safety",
            "目录与文件类型",
            "文件路径安全、长度合规",
            "fail" if path_issues else "pass",
            _short_list(path_issues) + "；正式平台会拒绝这些路径。"
            if path_issues
            else "没有路径穿越、绝对路径、控制字符或超过 240 字符的路径。",
        )
        _add(
            checks,
            "no-duplicate",
            "目录与文件类型",
            "没有重复文件路径",
            "fail" if duplicates else "pass",
            _short_list(duplicates) + "；同一路径只能出现一次。"
            if duplicates
            else "规范化后每个路径只出现一次。",
        )

        if not raw_files:
            if not path_issues and not duplicates:
                _add(checks, "zip-empty", "文件包与体积", "ZIP 不能为空", "fail", "压缩包里没有可用文件（目录、__MACOSX 与 .DS_Store 会被忽略）。")
            return _finalize(result)

        if len(raw_files) > MAX_FILES:
            _add(checks, "file-count", "文件包与体积", "文件数不超过 200", "fail", f"共 {len(raw_files)} 个文件，超出 {len(raw_files) - MAX_FILES} 个。")
        else:
            _add(checks, "file-count", "文件包与体积", "文件数不超过 200", "pass", f"共 {len(raw_files)} 个文件（已忽略 __MACOSX 和 .DS_Store）。")

        declared_total = sum(max(0, info.file_size) for info in raw_files.values())
        result.total_bytes = declared_total
        if declared_total > MAX_EXTRACTED_BYTES:
            _add(checks, "extracted-size", "文件包与体积", "解压后总大小不超过 12 MB", "fail", f"约 {_fmt_size(declared_total)}，超过正式平台上限。")
        elif declared_total > SOFT_TOTAL_BYTES:
            _add(checks, "extracted-size", "文件包与体积", "解压后总大小不超过 12 MB", "warn", f"约 {_fmt_size(declared_total)}，低于 12 MB 上限；官方文档建议总包尽量 ≤ 6 MB。")
        else:
            _add(checks, "extracted-size", "文件包与体积", "解压后总大小不超过 12 MB", "pass", f"约 {_fmt_size(declared_total)}，符合上限。")

        too_big = [f"{info.filename}（{_fmt_size(info.file_size)}）" for info in raw_files.values() if info.file_size > MAX_NON_ENTRY_BYTES]
        _add(
            checks,
            "single-file-size",
            "文件包与体积",
            "单个文件不超过 4 MB",
            "fail" if too_big else "pass",
            _short_list(too_big) + "；正式平台会拒绝超过 4 MB 的单个文件。" if too_big else "没有超过 4 MB 的单个文件。",
        )

        empty_files = [name for name, info in raw_files.items() if info.file_size == 0]
        _add(
            checks,
            "no-empty",
            "文件包与体积",
            "没有空文件",
            "fail" if empty_files else "pass",
            _short_list(empty_files) + "；正式平台不允许空文件。" if empty_files else "所有文件都有内容。",
        )

        normalized_files = _strip_common_root(raw_files)
        entry = normalized_files.get(ENTRY_PATH)
        _add(
            checks,
            "index-present",
            "目录与文件类型",
            "包内有入口 index.html",
            "pass" if entry is not None else "fail",
            "已找到 index.html（允许带一层公共顶层目录，平台会自动剥掉）。" if entry is not None else "去掉公共顶层目录后，没有找到根目录的 index.html。",
        )
        if entry is not None:
            if entry.file_size > MAX_HTML_BYTES:
                _add(checks, "entry-size", "文件包与体积", "index.html 不超过 2 MB", "fail", f"index.html 为 {_fmt_size(entry.file_size)}，超过正式平台的 2 MB 上限。")
            else:
                _add(checks, "entry-size", "文件包与体积", "index.html 不超过 2 MB", "pass", f"index.html 为 {_fmt_size(entry.file_size)}。")

        html_files = [name for name in normalized_files if PurePosixPath(name).suffix.lower() == ".html"]
        extra_html = [name for name in html_files if name != ENTRY_PATH]
        _add(
            checks,
            "single-html",
            "目录与文件类型",
            "只能有 index.html 一个 HTML 文件",
            "fail" if extra_html else "pass",
            _short_list(extra_html) + "；正式平台不允许其他 HTML 文件。" if extra_html else "没有发现多余的 HTML 文件。",
        )

        unsupported = sorted(
            name for name in normalized_files if PurePosixPath(name).suffix.lower() not in ALLOWED_EXTENSIONS
        )
        _add(
            checks,
            "allowed-ext",
            "目录与文件类型",
            "只使用正式平台允许的文件后缀",
            "fail" if unsupported else "pass",
            _short_list(unsupported) + "；正式平台不支持这些文件类型。" if unsupported else "文件后缀都在白名单内。",
        )

        # Any blocking discovery stops before extraction, matching the formal upload validator's reject behavior.
        if any(item["status"] == "fail" for item in checks):
            return _finalize(result)

        # ---- Extract normalized files, enforcing the same byte limits on actual content. ----
        if extract_dir.exists():
            shutil.rmtree(extract_dir, ignore_errors=True)
        extract_dir.mkdir(parents=True, exist_ok=True)
        actual_sizes: dict[str, int] = {}
        actual_total = 0
        try:
            for name, info in normalized_files.items():
                target = extract_dir.joinpath(*name.split("/"))
                target.parent.mkdir(parents=True, exist_ok=True)
                copied = 0
                with archive.open(info, "r") as source, target.open("wb") as sink:
                    while True:
                        chunk = source.read(64 * 1024)
                        if not chunk:
                            break
                        copied += len(chunk)
                        actual_total += len(chunk)
                        if copied > MAX_NON_ENTRY_BYTES:
                            raise ValueError(f"{name} 实际内容超过单个文件 4 MB 上限")
                        if actual_total > MAX_EXTRACTED_BYTES:
                            raise ValueError("实际解压总大小超过 12 MB 上限")
                        sink.write(chunk)
                if copied != info.file_size:
                    raise ValueError(f"{name} 的实际内容长度与 ZIP 记录不一致")
                actual_sizes[name] = copied
            if actual_sizes.get(ENTRY_PATH, 0) > MAX_HTML_BYTES:
                raise ValueError("index.html 实际内容超过 2 MB 上限")
        except (zipfile.BadZipFile, OSError, RuntimeError, ValueError, EOFError) as exc:
            shutil.rmtree(extract_dir, ignore_errors=True)
            _add(checks, "zip-integrity", "文件包与体积", "ZIP 内容完整可解压", "fail", f"无法安全完整地解压：{exc}")
            return _finalize(result)

        result.files = actual_sizes
        result.total_bytes = actual_total
        _add(checks, "zip-integrity", "文件包与体积", "ZIP 内容完整可解压", "pass", "所有文件都已按规范化路径解开，大小与记录一致。")

        files_set = set(actual_sizes)
        external_hits: list[str] = []
        missing_refs: list[str] = []
        json_issues: list[str] = []
        svg_issues: list[str] = []
        js_sources: list[tuple[str, str]] = []

        index_bytes = (extract_dir / ENTRY_PATH).read_bytes()
        index_html = _raw_text(index_bytes)
        parser, html_title = _audit_html(index_html, files_set, external_hits, missing_refs, checks)

        # All .css files.
        for name in sorted(files_set):
            if PurePosixPath(name).suffix.lower() == ".css":
                _scan_css(name, _raw_text((extract_dir / name).read_bytes()), files_set, external_hits, missing_refs)

        # All .js files + every inline <script> element, including non-JS script types (same as the Java loop).
        for attrs, content in parser.scripts:
            js_sources.append(("内联脚本", content))
        for name in sorted(files_set):
            if PurePosixPath(name).suffix.lower() == ".js":
                js_sources.append((name, _raw_text((extract_dir / name).read_bytes())))

        # JS blocklist: exact current official patterns (case-sensitive).
        token_labels: list[str] = []
        token_total = 0
        for source_name, script_text in js_sources:
            for label, pattern in SCRIPT_BLOCKLIST:
                count = len(pattern.findall(script_text))
                if count:
                    token_total += count
                    if len(token_labels) < 5:
                        token_labels.append(f"{source_name} 中的 {label} × {count}")
        if token_total:
            _add(
                checks,
                "script-blocklist",
                "页面与离线",
                "脚本不含正式平台禁止的能力",
                "fail",
                "；".join(token_labels) + (f"；合计 {token_total} 处。" if token_total > len(token_labels) else "。"),
            )
        else:
            _add(
                checks,
                "script-blocklist",
                "页面与离线",
                "脚本不含正式平台禁止的能力",
                "pass",
                "已按正式平台规则检查内联脚本与全部 JS 文件。",
            )

        # All .json files must parse to a JSON object.
        manifest_obj: dict[str, Any] | None = None
        manifest_json_ok = False
        for name in sorted(files_set):
            if PurePosixPath(name).suffix.lower() == ".json":
                obj, error = _json_load_object((extract_dir / name).read_bytes())
                if error:
                    json_issues.append(f"{name}（{error}）")
                elif name == MANIFEST_PATH and obj is not None:
                    manifest_obj = obj
                    manifest_json_ok = True
        if any(PurePosixPath(name).suffix.lower() == ".json" for name in files_set):
            _add(
                checks,
                "json",
                "目录与文件类型",
                "所有 JSON 文件都是合法对象",
                "fail" if json_issues else "pass",
                _short_list(json_issues) + "；正式平台会拒绝。" if json_issues else "所有 JSON 都能解析且顶层为对象。",
            )

        # Root manifest (optional). It is read after the content checks in the official validator.
        if MANIFEST_PATH in files_set:
            manifest_issues: list[str] = []
            if not manifest_json_ok or manifest_obj is None:
                manifest_issues.append("无法解析或不是 JSON 对象")
            else:
                entry_value = _json_as_text(manifest_obj.get("entry"))
                if entry_value.strip() and entry_value != ENTRY_PATH:
                    manifest_issues.append(f"entry 必须是 {ENTRY_PATH}，当前为 {entry_value!r}")
                bgm = manifest_obj.get("bgm")
                if isinstance(bgm, dict):
                    bgm_file = _json_as_text(bgm.get("file")).strip()
                    if bgm_file:
                        before_ext, before_missing = len(external_hits), len(missing_refs)
                        _validate_reference(MANIFEST_PATH, bgm_file, files_set, False, external_hits, missing_refs, "showcase-manifest.json 的 bgm.file")
                        if len(external_hits) > before_ext:
                            manifest_issues.append(f"bgm.file 不允许外部或禁用地址：{bgm_file!r}")
                        elif len(missing_refs) > before_missing:
                            manifest_issues.append(f"bgm.file 指向包内不存在的文件：{bgm_file!r}")
            _add(
                checks,
                "manifest",
                "目录与文件类型",
                "可选清单 showcase-manifest.json 合法",
                "fail" if manifest_issues else "pass",
                "；".join(manifest_issues) if manifest_issues else "清单是合法对象，entry 与 bgm.file 均符合规则。",
            )
        else:
            manifest_obj = None

        # SVG files have additional restrictions.
        for name in sorted(files_set):
            if PurePosixPath(name).suffix.lower() == ".svg":
                svg_issues.extend(_audit_svg(name, _raw_text((extract_dir / name).read_bytes()), external_hits, missing_refs))
        if any(PurePosixPath(name).suffix.lower() == ".svg" for name in files_set):
            _add(
                checks,
                "svg",
                "页面与离线",
                "独立 SVG 不含脚本、嵌入、链接或外部引用",
                "fail" if svg_issues else "pass",
                _short_list(svg_issues) + "；正式平台会拒绝这样的 SVG。" if svg_issues else "SVG 均符合限制。",
            )

        # Resource references across HTML / CSS / JS / SVG / manifest.
        _add(
            checks,
            "external-refs",
            "页面与离线",
            "引用只指向包内，不使用外链或禁用地址",
            "fail" if external_hits else "pass",
            _short_list(external_hits, 4) + "；正式平台会拒绝这些引用。" if external_hits else "未发现外链、绝对路径、越界或不允许的 data/blob 引用。",
        )
        _add(
            checks,
            "refs-exist",
            "页面与离线",
            "所有本地资源引用都真实存在",
            "fail" if missing_refs else "pass",
            _short_list(missing_refs, 4) + "；正式平台会拒绝缺失资源。" if missing_refs else "HTML、CSS、SVG 与 manifest 的本地引用都能在包内找到。",
        )

        # Title resolution: manifest title → HTML <title> → default. Only length > 160 fails.
        resolved_title: str | None = None
        title_source = ""
        if manifest_obj is not None:
            manifest_title = _json_as_text(manifest_obj.get("title")).strip()
            if manifest_title:
                resolved_title = manifest_title
                title_source = "manifest"
        if resolved_title is None and html_title:
            resolved_title = html_title
            title_source = "HTML <title>"
        if resolved_title is None:
            resolved_title = DEFAULT_TITLE
            title_source = "默认标题"
        result.title = resolved_title
        if _java_len(resolved_title) > MAX_TITLE_CHARS:
            _add(checks, "title", "页面与离线", "标题不超过 160 个字符", "fail", f"标题共 {_java_len(resolved_title)} 个字符，超过 160；正式平台会拒绝。")
        else:
            _add(checks, "title", "页面与离线", "标题不超过 160 个字符", "pass", f"使用{title_source}，共 {_java_len(resolved_title)} 个字符：“{resolved_title[:46]}{'…' if len(resolved_title) > 46 else ''}”")

        # ---- Quality suggestions (never blocking) ----
        image_infos = [(name, actual_sizes[name]) for name in files_set if PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS]
        if image_infos:
            large = [f"{name}（{_fmt_size(size)}）" for name, size in image_infos if size > SOFT_IMAGE_BYTES]
            medium = [f"{name}（{_fmt_size(size)}）" for name, size in image_infos if SOFT_IMAGE_TARGET_BYTES < size <= SOFT_IMAGE_BYTES]
            if large or medium:
                _add(
                    checks,
                    "image-size",
                    "文件包与体积",
                    "单张图片大小（质量建议）",
                    "warn",
                    _short_list(large + medium) + " 超过 250 KB 建议线，建议压到 400 KB 以内；只是体验建议，不影响上传。",
                )
            else:
                _add(checks, "image-size", "文件包与体积", "单张图片大小（质量建议）", "pass", "图片大小均在较省流量的建议范围内。")

        audio_autoplay = False
        for tag, attrs in parser.tags:
            if tag == "audio" and ("autoplay" in attrs or attrs.get("preload", "").strip().lower() == "auto"):
                audio_autoplay = True
        if any(tag == "audio" for tag, _attrs in parser.tags):
            _add(
                checks,
                "bgm-autoplay",
                "页面与离线",
                "BGM 由用户点击播放（质量建议）",
                "warn" if audio_autoplay else "pass",
                "发现 autoplay 或 preload=\"auto\"；正式平台不会因此拒绝，但建议用户点击后再播放并设 preload=\"none\"。"
                if audio_autoplay
                else "未发现 autoplay 或 preload=\"auto\"。",
            )

        # ---- Manual runtime confirmations (not static claims) ----
        _add(
            checks,
            "manual-audio",
            "还需真机确认",
            "点一下才响，音乐按钮能正常工作",
            "manual",
            "在预览页点击音乐按钮，确认不会自动响、能暂停再恢复；若浏览器拦截，按钮应给出清楚提示。",
        )
        _add(
            checks,
            "manual-layout",
            "还需真机确认",
            "390×844、768×1024、1024×768 无横向滚动",
            "manual",
            "分别在三种尺寸查看；右下角给平台悬浮入口留空（官方现行文档约 88×88，旧说明按 104×104 更宽裕）。",
        )
        _add(
            checks,
            "manual-wechat",
            "还需真机确认",
            "微信内置浏览器与减少动效模式",
            "manual",
            "用微信实际打开分享链接，并开启系统“减少动态效果”再看一遍；平台只验证静态规则。",
        )

    return _finalize(result)


def _cover_candidate(images: list[str]) -> str | None:
    if not images:
        return None
    usable = [
        name
        for name in images
        if "favicon" not in PurePosixPath(name).name
        and not (name.endswith(".svg") and re.search(r"(^|/)(icon|logo)", name, re.IGNORECASE))
    ]
    if not usable:
        usable = images
    preferred = [
        name
        for name in usable
        if re.search(r"(cover|poster|hero|banner|main|background|bg)", name, re.IGNORECASE)
    ]
    raster_preferred = [name for name in preferred if not name.endswith(".svg")]
    if raster_preferred:
        return sorted(raster_preferred)[0]
    raster_usable = [name for name in usable if not name.endswith(".svg")]
    candidates = preferred or raster_usable or usable
    return sorted(candidates)[0]


def _finalize(result: AuditResult) -> AuditResult:
    result.warning_count = sum(1 for check in result.checks if check["status"] == "warn")
    result.ok = not any(check["status"] == "fail" for check in result.checks)
    if result.ok and result.files:
        result.cover_path = _cover_candidate(
            [name for name in result.files if PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS]
        )
    return result
