from __future__ import annotations

import json
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

from app.audit import SCRIPT_BLOCKLIST, audit_zip


ROOT = Path(__file__).resolve().parent.parent

VALID_HTML = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>星野 · 测试展示</title>
<link rel="stylesheet" href="assets/css/site.css">
</head><body>
<a href="#about">关于</a>
<section id="about">你好</section>
<button id="music" type="button">夜曲</button>
<audio id="bgm" src="assets/audio/bgm.mp3" preload="none"></audio>
<img src="assets/images/cover.webp" alt="">
<script src="assets/js/main.js"></script>
</body></html>"""

VALID_JS = """(function(){
  var audio = document.getElementById("bgm");
  var button = document.getElementById("music");
  button.addEventListener("click", function(){ audio.play(); });
})();"""


def files() -> dict[str, bytes]:
    return {
        "index.html": VALID_HTML.encode(),
        "assets/css/site.css": b"body{color:#17143a}",
        "assets/js/main.js": VALID_JS.encode(),
        "assets/images/cover.webp": b"RIFF0000WEBP",
        "assets/audio/bgm.mp3": b"ID3" + b"\x00" * 96,
    }


class AuditCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        self.counter = 0

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_zip(self, content: dict[str, bytes], *, raw: list[tuple[zipfile.ZipInfo, bytes]] | None = None) -> Path:
        self.counter += 1
        path = self.dir / f"package-{self.counter}.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in content.items():
                archive.writestr(name, data)
            for info, data in raw or []:
                archive.writestr(info, data)
        return path

    def run_audit(self, content: dict[str, bytes], **kwargs):
        path = self.make_zip(content, **kwargs)
        return audit_zip(path, self.dir / f"out-{self.counter}")

    def failing_ids(self, result) -> set[str]:
        return {item["id"] for item in result.checks if item["status"] == "fail"}

    def warning_ids(self, result) -> set[str]:
        return {item["id"] for item in result.checks if item["status"] == "warn"}

    def assert_fails(self, content: dict[str, bytes], expected: str, **kwargs):
        result = self.run_audit(content, **kwargs)
        self.assertFalse(result.ok)
        self.assertIn(expected, self.failing_ids(result), [c for c in result.checks if c["status"] == "fail"])
        return result

    def assert_passes(self, content: dict[str, bytes], **kwargs):
        result = self.run_audit(content, **kwargs)
        self.assertTrue(result.ok, [c for c in result.checks if c["status"] == "fail"])
        return result

    # ------------------------------------------------------------ valid forms

    def test_valid_minimal_package_passes(self) -> None:
        result = self.run_audit(files())
        self.assertTrue(result.ok, [c for c in result.checks if c["status"] == "fail"])
        self.assertEqual(result.title, "星野 · 测试展示")
        self.assertEqual(result.cover_path, "assets/images/cover.webp")
        self.assertEqual(result.file_count, 5)
        self.assertEqual(result.warning_count, 0)
        ids = [item["id"] for item in result.checks]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sum(1 for item in result.checks if item["status"] == "manual"), 3)
        self.assertTrue((self.dir / "out-1" / "index.html").is_file())

        valid = audit_zip(ROOT / "samples" / "xingye-showcase.zip", self.dir / "sample-out")
        self.assertTrue(valid.ok, [c for c in valid.checks if c["status"] == "fail"])
        self.assertEqual(valid.title, "星野 · 今夜与你同频")
        self.assertEqual(valid.cover_path, "assets/images/cover.webp")
        self.assertLess(valid.total_bytes, 6 * 1024 * 1024)

    def test_data_urls_allowed_in_image_and_css_contexts(self) -> None:
        content = files()
        content["index.html"] = VALID_HTML.replace(
            '<img src="assets/images/cover.webp" alt="">',
            '<img src="data:image/png;base64,AAAA" width="10" height="10" alt="">'
            '<div style="background-image:url(data:image/svg+xml,%3Csvg%3E%3C/svg%3E)"></div>',
        ).encode()
        self.assert_passes(content)

    def test_demo_samples_cover_clean_warning_and_blocked_outcomes(self) -> None:
        clean = audit_zip(ROOT / "samples" / "xingye-showcase.zip", self.dir / "clean-sample")
        self.assertTrue(clean.ok)
        self.assertEqual(clean.warning_count, 0)

        warning_only = audit_zip(ROOT / "samples" / "warnings-only-demo.zip", self.dir / "warning-sample")
        self.assertTrue(warning_only.ok, [c for c in warning_only.checks if c["status"] == "fail"])
        self.assertTrue({"image-size", "extracted-size", "bgm-autoplay"} <= self.warning_ids(warning_only))
        self.assertFalse(self.failing_ids(warning_only))

        invalid = audit_zip(ROOT / "samples" / "invalid-for-audit-demo.zip", self.dir / "invalid-sample")
        self.assertFalse(invalid.ok)
        self.assertTrue(
            {"meta-viewport", "forbidden-tags", "anchors", "external-refs", "script-blocklist", "title"}
            <= self.failing_ids(invalid)
        )

        missing = audit_zip(ROOT / "samples" / "missing-index-demo.zip", self.dir / "missing-sample")
        self.assertFalse(missing.ok)
        self.assertEqual(self.failing_ids(missing), {"index-present"})

    def test_common_top_folder_is_stripped_and_manifest_title_wins(self) -> None:
        content = {
            "showcase/index.html": VALID_HTML.replace("assets/", "assets/").encode(),
            "showcase/assets/css/site.css": b"body{color:#123}",
            "showcase/assets/js/main.js": VALID_JS.encode(),
            "showcase/assets/images/cover.webp": b"RIFFwebp",
            "showcase/assets/audio/bgm.mp3": b"ID3" + b"\x00" * 32,
            "showcase/images/noise.png": b"png-bytes",
            "showcase/showcase-manifest.json": json.dumps(
                {"title": "烬十 · 灵魂共颤", "entry": "index.html", "bgm": {"file": "assets/audio/bgm.mp3"}},
                ensure_ascii=False,
            ).encode(),
        }
        result = self.assert_passes(content)
        self.assertEqual(result.title, "烬十 · 灵魂共颤")
        self.assertEqual(result.file_count, 7)
        self.assertTrue((self.dir / f"out-{self.counter}" / "index.html").is_file())
        self.assertTrue((self.dir / f"out-{self.counter}" / "showcase-manifest.json").is_file())
        self.assertFalse((self.dir / f"out-{self.counter}" / "showcase").exists())

    def test_macos_junk_is_ignored_and_extra_directories_are_allowed(self) -> None:
        content = files()
        content["images/bg noise.PNG"] = b"png"
        content["theme/extra.css"] = b".x{}"
        content["data/info.json"] = b'{"ok":true}'
        content["index.html"] = VALID_HTML.replace(
            '<img src="assets/images/cover.webp" alt="">',
            '<img src="assets/images/cover.webp" alt=""><img src="images/bg%20noise.PNG" alt="">',
        ).encode()
        content["assets/fonts.woff2"] = b"wOF2"
        raw = []
        for junk_name in ["__MACOSX/index.html", "__MACOSX/assets/evil.js", "assets/.DS_Store"]:
            info = zipfile.ZipInfo(junk_name)
            raw.append((info, b"should be ignored"))
        result = self.assert_passes(content, raw=raw)
        self.assertEqual(result.file_count, len(content))  # ignored entries do not count

    def test_case_insensitive_extensions_but_exact_lowercase_entry(self) -> None:
        content = files()
        content["assets/Images/Hero.PNG"] = b"png"
        content["assets/App.JS"] = b"document.body.dataset.x='1';"
        content["index.html"] = VALID_HTML.replace(
            '<img src="assets/images/cover.webp" alt="">',
            '<img src="assets/Images/Hero.PNG" alt=""><img src="assets/images/cover.webp" alt="">',
        ).encode()
        self.assert_passes(content)

        uppercase_entry = files()
        uppercase_entry["INDEX.HTML"] = uppercase_entry.pop("index.html")
        result = self.assert_fails(uppercase_entry, "index-present")

    def test_missing_viewport_and_basic_entry_rules(self) -> None:
        content = files()
        content["index.html"] = VALID_HTML.replace(
            '<meta name="viewport" content="width=device-width, initial-scale=1">', ""
        ).encode()
        self.assert_fails(content, "meta-viewport")

        # Presence of the viewport meta is what the official validator requires.
        content = files()
        content["index.html"] = VALID_HTML.replace(
            '<meta name="viewport" content="width=device-width, initial-scale=1">', '<meta name="viewport" content="any">'
        ).encode()
        self.assert_passes(content)

        no_index = files()
        del no_index["index.html"]
        self.assert_fails(no_index, "index-present")

        extra_html = files()
        extra_html["about.html"] = b"<html></html>"
        self.assert_fails(extra_html, "single-html")

        nested_html = files()
        nested_html["assets/pages/more.html"] = b"<html></html>"
        self.assert_fails(nested_html, "single-html")

        no_charset_or_title = files()
        no_charset_or_title["index.html"] = (
            b'<!doctype html><html><head><meta name="viewport" content="width=device-width"></head>'
            b"<body>hello</body></html>"
        )
        result = self.assert_passes(no_charset_or_title)
        self.assertEqual(result.title, "陪玩展示页")

    # ------------------------------------------------------------ paths & archive limits

    def test_path_safety_and_normalization_duplicates(self) -> None:
        for bad in ["../escape.js", "/absolute.js", "assets/./../../escape.js", "a\x01b.js", "assets/" + "x" * 241 + ".js"]:
            with self.subTest(path=bad):
                raw = [(zipfile.ZipInfo(bad), b"x")]
                result = self.run_audit(files(), raw=raw)
                self.assertFalse(result.ok)
                self.assertIn("zip-safety", self.failing_ids(result))

        raw = [(zipfile.ZipInfo("assets/./js/main.js"), b"duplicate")]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = self.run_audit(files(), raw=raw)
        self.assertIn("no-duplicate", self.failing_ids(result))

    def test_empty_archive_empty_file_unsupported_and_count_limits(self) -> None:
        self.counter += 1
        empty = self.dir / f"package-{self.counter}.zip"
        with zipfile.ZipFile(empty, "w"):
            pass
        result = audit_zip(empty, self.dir / "empty-out")
        self.assertFalse(result.ok)
        self.assertIn("zip-empty", self.failing_ids(result))

        empty_file = files()
        empty_file["assets/zero.css"] = b""
        self.assert_fails(empty_file, "no-empty")

        too_many = files()
        for index in range(200):
            too_many[f"assets/images/p{index:03d}.webp"] = b"x"
        self.assert_fails(too_many, "file-count")

        unsupported = files()
        unsupported["assets/video.mp4"] = b"not allowed"
        self.assert_fails(unsupported, "allowed-ext")
        nested_zip = files()
        nested_zip["assets/archive.zip"] = b"PK fake"
        self.assert_fails(nested_zip, "allowed-ext")

    def test_single_file_entry_and_total_size_limits(self) -> None:
        large_asset = files()
        large_asset["assets/images/big.webp"] = b"0" * (4 * 1024 * 1024 + 1)
        self.assert_fails(large_asset, "single-file-size")

        large_entry = files()
        large_entry["index.html"] = VALID_HTML.encode() + b" " * (2 * 1024 * 1024)
        self.assert_fails(large_entry, "entry-size")

        too_big = files()
        too_big["assets/images/a.webp"] = b"0" * (3 * 1024 * 1024)
        too_big["assets/images/b.webp"] = b"0" * (3 * 1024 * 1024)
        too_big["assets/images/c.webp"] = b"0" * (3 * 1024 * 1024)
        too_big["assets/images/d.webp"] = b"0" * (3 * 1024 * 1024)
        self.assert_fails(too_big, "extracted-size")

        corrupt = self.dir / "broken.zip"
        corrupt.write_bytes(b"this is not a zip")
        result = audit_zip(corrupt, self.dir / "broken-out")
        self.assertFalse(result.ok)
        self.assertIn("zip-readable", self.failing_ids(result))

    def test_quality_suggestions_only_warn(self) -> None:
        content = files()
        content["assets/images/cover.webp"] = b"\xff\xd8" + b"0" * (500 * 1024)  # <4 MB, >400 KB
        content["assets/images/large-a.png"] = b"0" * (3 * 1024 * 1024)
        content["assets/images/large-b.png"] = b"0" * (3 * 1024 * 1024)
        content["index.html"] = VALID_HTML.replace(
            'preload="none"', 'preload="auto" autoplay'
        ).encode()
        result = self.assert_passes(content)
        ids = self.warning_ids(result)
        self.assertIn("image-size", ids)
        self.assertIn("extracted-size", ids)
        self.assertIn("bgm-autoplay", ids)
        self.assertGreater(result.warning_count, 0)

    # ------------------------------------------------------------ title & manifest

    def test_title_resolution_and_java_length_limits(self) -> None:
        no_title = files()
        no_title["index.html"] = VALID_HTML.replace("<title>星野 · 测试展示</title>", "").encode()
        self.assertEqual(self.assert_passes(no_title).title, "陪玩展示页")

        at_limit = files()
        at_limit["index.html"] = VALID_HTML.replace("星野 · 测试展示", "字" * 160).encode()
        self.assert_passes(at_limit)

        over = files()
        over["index.html"] = VALID_HTML.replace("星野 · 测试展示", "字" * 161).encode()
        self.assert_fails(over, "title")

        # Java String.length() counts an astral emoji as two UTF-16 code units.
        emoji_ok = files()
        emoji_ok["index.html"] = VALID_HTML.replace("星野 · 测试展示", "😀" * 80).encode()
        self.assert_passes(emoji_ok)
        emoji_over = files()
        emoji_over["index.html"] = VALID_HTML.replace("星野 · 测试展示", "😀" * 81).encode()
        self.assert_fails(emoji_over, "title")

    def test_manifest_rules(self) -> None:
        valid = files()
        valid["showcase-manifest.json"] = json.dumps(
            {"title": "新标题", "entry": "index.html", "bgm": {"enabled": True, "file": "assets/audio/bgm.mp3", "mode": "manual"}},
            ensure_ascii=False,
        ).encode()
        result = self.assert_passes(valid)
        self.assertEqual(result.title, "新标题")

        array_manifest = files()
        array_manifest["showcase-manifest.json"] = b"[]"
        result = self.assert_fails(array_manifest, "manifest")
        self.assertIn("json", self.failing_ids(result))

        bad_entry = files()
        bad_entry["showcase-manifest.json"] = b'{"entry":"about.html"}'
        self.assert_fails(bad_entry, "manifest")

        missing_bgm = files()
        missing_bgm["showcase-manifest.json"] = b'{"bgm":{"file":"assets/audio/missing.mp3"}}'
        result = self.assert_fails(missing_bgm, "manifest")
        self.assertIn("refs-exist", self.failing_ids(result))

        external_bgm = files()
        external_bgm["showcase-manifest.json"] = b'{"bgm":{"file":"https://example.com/a.mp3"}}'
        result = self.assert_fails(external_bgm, "manifest")
        self.assertIn("external-refs", self.failing_ids(result))

        long_manifest_title = files()
        long_manifest_title["showcase-manifest.json"] = json.dumps({"title": "字" * 161}).encode()
        result = self.assert_fails(long_manifest_title, "title")
        # When the manifest title is present, the official resolver uses it instead of <title>.
        long_html_with_good_manifest = files()
        long_html_with_good_manifest["index.html"] = VALID_HTML.replace("星野 · 测试展示", "字" * 200).encode()
        long_html_with_good_manifest["showcase-manifest.json"] = json.dumps({"title": "合法标题"}, ensure_ascii=False).encode()
        self.assert_passes(long_html_with_good_manifest)

    def test_all_json_files_must_be_objects(self) -> None:
        content = files()
        content["assets/data.json"] = b'{"ok":true}'
        self.assert_passes(content)

        bad = files()
        bad["assets/data.json"] = b"{not json"
        self.assert_fails(bad, "json")

        array = files()
        array["assets/data.json"] = b"[1,2,3]"
        self.assert_fails(array, "json")

    # ------------------------------------------------------------ HTML / CSS / JS / SVG

    def test_forbidden_tags_meta_and_anchor_rules(self) -> None:
        for markup, expected in [
            ("<form></form>", "forbidden-tags"),
            ("<iframe></iframe>", "forbidden-tags"),
            ("<video></video>", "forbidden-tags"),
            ('<meta http-equiv="refresh" content="0">', "forbidden-tags"),
            ('<a target="_blank" href="#about">x</a>', "forbidden-tags"),
            ('<a href="https://example.com">x</a>', "anchors"),
            ('<a href="mailto:a@b.com">x</a>', "anchors"),
            ('<a href="about.html">x</a>', "anchors"),
        ]:
            with self.subTest(markup=markup):
                content = files()
                content["index.html"] = VALID_HTML.replace("</body>", markup + "</body>").encode()
                self.assert_fails(content, expected)

        allowed = files()
        allowed["index.html"] = VALID_HTML.replace('<a href="#about">关于</a>', '<a href=" #about ">关于</a><a>无链接</a>').encode()
        self.assert_passes(allowed)

    def test_resource_reference_rules(self) -> None:
        external_cases = [
            ('<img src="https://example.com/a.png" alt="">', "external-refs"),
            ('<link rel="stylesheet" href="//cdn.example.com/a.css">', "external-refs"),
            ('<link rel="stylesheet" href="/assets/css/site.css">', "external-refs"),
            ('<script src="data:text/javascript,alert(1)"></script>', "external-refs"),
            ('<link rel="stylesheet" href="data:text/css,body{}">', "external-refs"),
            ('<img src="assets/images/cover.webp" srcset="https://example.com/a.png 1x" alt="">', "external-refs"),
        ]
        for markup, expected in external_cases:
            with self.subTest(markup=markup):
                content = files()
                content["index.html"] = VALID_HTML.replace("</body>", markup + "</body>").encode()
                self.assert_fails(content, expected)

        missing = files()
        missing["index.html"] = VALID_HTML.replace("</body>", '<img src="assets/images/no-such.webp" alt=""></body>').encode()
        self.assert_fails(missing, "refs-exist")

        traversal_ref = files()
        traversal_ref["index.html"] = VALID_HTML.replace("</body>", '<img src="assets/../../outside.png" alt=""></body>').encode()
        self.assert_fails(traversal_ref, "external-refs")

        encoded_ref = files()
        encoded_ref["index.html"] = VALID_HTML.replace("</body>", '<img src="assets/images/%ZZ.png" alt=""></body>').encode()
        self.assert_fails(encoded_ref, "external-refs")

        css_external = files()
        css_external["assets/css/site.css"] += b"\n@import url('https://fonts.googleapis.com/css2?family=Noto');"
        self.assert_fails(css_external, "external-refs")

        css_missing = files()
        css_missing["assets/css/site.css"] += b"\n.x{background:url('../images/nope.png')}"
        self.assert_fails(css_missing, "refs-exist")

        # Query strings and fragments are stripped before local path matching.
        query = files()
        query["index.html"] = VALID_HTML.replace("assets/css/site.css", "assets/css/site.css?v=2#x").replace(
            "assets/images/cover.webp", "assets/images/cover.webp?v=1"
        ).encode()
        self.assert_passes(query)

    def test_all_official_script_capabilities_are_rejected(self) -> None:
        snippets = [
            "fetch('/api/x')",
            "new XMLHttpRequest()",
            "new WebSocket('wss://example.com')",
            "navigator.sendBeacon('/x')",
            "localStorage.setItem('a','b')",
            "sessionStorage.getItem('a')",
            "document.cookie = 'a=b'",
            "window.parent.postMessage({}, '*')",
            "window.top.location",
            "window.opener.focus()",
            "window.open('https://example.com')",
            "location.assign('x')",
            "location.replace('x')",
            "navigator.serviceWorker.register('x.js')",
            "importScripts('x.js')",
            "new Worker('x.js')",
            "new SharedWorker('x.js')",
            "eval('1')",
            "new Function('return 1')",
        ]
        for snippet in snippets:
            with self.subTest(snippet=snippet):
                content = files()
                content["assets/js/main.js"] += ("\n" + snippet + ";").encode()
                self.assert_fails(content, "script-blocklist")
        self.assertEqual(len(SCRIPT_BLOCKLIST), 15)

        inline = files()
        inline["index.html"] = VALID_HTML.replace(
            "</body>", "<script>window.open('https://example.com')</script></body>"
        ).encode()
        self.assert_fails(inline, "script-blocklist")

        whitespace = files()
        whitespace["assets/js/main.js"] += b"\nfetch ('/api/x');"
        self.assert_fails(whitespace, "script-blocklist")

        # The official patterns are case-sensitive and are applied to script/js text only.
        harmless = files()
        harmless["assets/js/main.js"] += b"\nvar LocalStorageLike = 1;"
        self.assert_passes(harmless)

        event_attr = files()
        event_attr["index.html"] = VALID_HTML.replace("</body>", '<button onclick="localStorage.x=1">x</button></body>').encode()
        self.assert_passes(event_attr)

    def test_svg_files_follow_official_restrictions(self) -> None:
        valid = files()
        valid["assets/images/icon.svg"] = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'
        self.assert_passes(valid)

        for snippet in [
            b"<script>alert(1)</script>",
            b"<foreignObject></foreignObject>",
            b"<iframe></iframe>",
            b"<object></object>",
            b"<embed>",
            b'<a href="#x">x</a>',
        ]:
            with self.subTest(snippet=snippet):
                content = files()
                content["assets/images/icon.svg"] = b"<svg>" + snippet + b"</svg>"
                self.assert_fails(content, "svg")

        external = files()
        external["assets/images/icon.svg"] = b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://example.com/a.png"/></svg>'
        result = self.assert_fails(external, "external-refs")
        self.assertIn("svg", self.failing_ids(result))

    def test_inline_svg_in_html_is_validated_as_part_of_html(self) -> None:
        content = files()
        content["index.html"] = VALID_HTML.replace(
            "</body>", '<svg viewBox="0 0 10 10" role="img"><circle cx="5" cy="5" r="4" fill="currentColor"/></svg></body>'
        ).encode()
        self.assert_passes(content)

        bad = files()
        bad["index.html"] = VALID_HTML.replace("</body>", '<svg><a href="https://example.com">x</a></svg></body>').encode()
        self.assert_fails(bad, "anchors")


if __name__ == "__main__":
    unittest.main()
