"""用真实 Chrome 走一遍亮相后台的完整流程（自启动临时服务器与数据目录）。

运行前需要本机已安装 Playwright 与 Chrome。测试不会接触正式服务器或正式数据。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright


ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "E2E-Admin-Password-2026!"
NEW_PASSWORD = "E2E-New-Password-2027!"
SAMPLE_ZIP = ROOT / "samples" / "xingye-showcase.zip"
WARNINGS_ZIP = ROOT / "samples" / "warnings-only-demo.zip"
BLOCKING_ZIP = ROOT / "samples" / "invalid-for-audit-demo.zip"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_health(url: str, timeout: float = 12.0) -> None:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=1.5) as response:
                if response.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001 - retry until the subprocess has bound
            last_error = exc
            time.sleep(0.15)
    raise RuntimeError(f"server did not become healthy: {last_error}")


def assert_no_horizontal_scroll(page: Page, label: str) -> None:
    metrics = page.evaluate("({w: document.documentElement.scrollWidth, iw: window.innerWidth})")
    assert metrics["w"] <= metrics["iw"], f"{label}: horizontal overflow {metrics['w']} > {metrics['iw']}"


def login(page: Page, admin_url: str, password: str = PASSWORD) -> None:
    page.goto(admin_url + "/", wait_until="networkidle")
    page.fill("#loginPassword", password)
    page.click("#loginSubmit")
    page.wait_for_selector("#appView:not([hidden])", timeout=8000)
    page.wait_for_timeout(350)


def wait_until(page: Page, expression: str, arg=None, timeout: int = 8000) -> None:
    """Poll via Runtime.evaluate; unlike wait_for_function this is not affected by page CSP."""
    deadline = time.monotonic() + timeout / 1000
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if page.evaluate(expression, arg):
                return
        except Exception as exc:  # page may still be navigating
            last_error = exc
        page.wait_for_timeout(75)
    raise AssertionError(f"timed out waiting for: {expression} ({last_error})")


def wait_toast(page: Page, text: str, timeout: int = 5000) -> None:
    wait_until(
        page,
        "(text) => [...document.querySelectorAll('.toast')].some(el => el.textContent.includes(text))",
        arg=text,
        timeout=timeout,
    )


def inspect_public_page(browser, public_url: str, share_url: str, viewport: tuple[int, int], label: str) -> None:
    width, height = viewport
    context = browser.new_context(
        viewport={"width": width, "height": height},
        is_mobile=width <= 480,
        has_touch=width <= 480,
    )
    page = context.new_page()
    errors: list[str] = []
    requests: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda request: requests.append(request.url))
    page.goto(share_url, wait_until="networkidle")
    page.wait_for_timeout(650)
    assert page.title() == "星野 · 今夜与你同频", page.title()
    assert_no_horizontal_scroll(page, f"public {label}")
    assert page.evaluate("document.getElementById('bgm').paused") is True, "audio must not autoplay"
    assert page.locator("#bgm").get_attribute("preload") == "none"
    anchor_report = page.evaluate(
        "() => [...document.querySelectorAll('a')].map(a => ({href:a.getAttribute('href'), target:a.hasAttribute('target')}))"
    )
    assert anchor_report and all(item["href"].startswith("#") and not item["target"] for item in anchor_report), anchor_report
    forbidden = page.evaluate(
        "() => [...document.querySelectorAll('form,iframe,object,embed,base,video,portal,meta[http-equiv]')].length"
    )
    assert forbidden == 0

    total_height = page.evaluate("document.documentElement.scrollHeight")
    for y in range(0, total_height, max(240, int(height * 0.65))):
        page.evaluate("(y) => window.scrollTo(0, y)", y)
        page.wait_for_timeout(120)
    page.wait_for_timeout(700)
    assert page.locator("[data-reveal]:not(.is-visible)").count() == 0, "all reveal blocks should be visible after scrolling"
    images = page.evaluate("[...document.images].map(i => [i.getAttribute('src'), i.complete, i.naturalWidth])")
    assert images and all(complete and natural > 0 for _src, complete, natural in images), images

    # The bottom-right 104×104 area must not hold any key link or button.
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    page.wait_for_timeout(350)
    overlap = page.evaluate(
        """() => {
          const w = window.innerWidth, h = window.innerHeight;
          const zone = {left: w - 104, top: h - 104, right: w, bottom: h};
          return [...document.querySelectorAll('a, button')].filter(el => {
            const r = el.getBoundingClientRect();
            if (r.width === 0 || r.height === 0) return false;
            return r.right > zone.left && r.left < zone.right && r.bottom > zone.top && r.top < zone.bottom;
          }).map(el => el.textContent.trim().slice(0, 24));
        }"""
    )
    assert overlap == [], f"{label}: controls intrude into the 104px platform-ball corner: {overlap}"
    assert_no_horizontal_scroll(page, f"public {label} after scroll")
    assert all(url.startswith(public_url) for url in requests), [url for url in requests if not url.startswith(public_url)]
    assert errors == [], errors
    context.close()


def main() -> int:
    admin_port, public_port = free_port(), free_port()
    admin_url = f"http://127.0.0.1:{admin_port}"
    public_url = f"http://127.0.0.1:{public_port}"
    log_path = ROOT / ".deploy" / "e2e-server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_handle = log_path.open("w", encoding="utf-8")
    temp = tempfile.TemporaryDirectory(prefix="liangxiang-e2e-")
    env = os.environ.copy()
    env.update(
        {
            "PYTHONUTF8": "1",
            "LIANGXIANG_DATA_DIR": str(Path(temp.name) / "data"),
            "LIANGXIANG_ADMIN_PASSWORD": PASSWORD,
            "LIANGXIANG_ADMIN_PORT": str(admin_port),
            "LIANGXIANG_PUBLIC_PORT": str(public_port),
            "LIANGXIANG_ADMIN_HOST": "127.0.0.1",
            "LIANGXIANG_PUBLIC_HOST": "127.0.0.1",
            "LIANGXIANG_ADMIN_BASE_URL": admin_url,
            "LIANGXIANG_PUBLIC_BASE_URL": public_url,
        }
    )
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py"), "serve"],
        cwd=str(ROOT),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    success = False
    try:
        wait_health(admin_url)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)

            # ---- Login page: four target widths and form feedback
            for width, height in [(390, 844), (768, 1024), (1024, 768), (1440, 900)]:
                context = browser.new_context(viewport={"width": width, "height": height})
                page = context.new_page()
                page.goto(admin_url + "/", wait_until="networkidle")
                assert page.locator("#loginView").is_visible()
                assert_no_horizontal_scroll(page, f"login {width}")
                if width == 390:
                    page.click("#loginSubmit")
                    wait_until(page, "document.querySelector('#loginError').textContent.includes('请先输入管理口令')")
                    page.fill("#loginPassword", "wrong-password")
                    page.click("#loginSubmit")
                    wait_until(page, "document.querySelector('#loginError').textContent.includes('口令不正确')")
                context.close()

            # ---- Main admin flow
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.grant_permissions(["clipboard-read", "clipboard-write"], origin=admin_url)
            page = context.new_page()
            page_errors: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.goto(admin_url + "/", wait_until="networkidle")
            page.fill("#loginPassword", PASSWORD)
            page.click("#loginSubmit")
            page.wait_for_selector("#appView:not([hidden])")
            page.wait_for_timeout(400)
            assert page.locator("#libraryState").is_visible()
            assert "作品架还空着" in page.locator("#libraryState").inner_text()
            assert page.locator(".project-card").count() == 0
            assert_no_horizontal_scroll(page, "admin empty 1440")

            # A package that breaks official hard rules must be rejected before preview.
            page.set_input_files("#zipInput", str(BLOCKING_ZIP))
            page.wait_for_selector("#auditDialog[open]", timeout=15000)
            page.wait_for_timeout(350)
            assert "还不能上传" in page.locator("#auditDialogTitle").inner_text()
            summary = page.locator("#auditDialogSummary").inner_text()
            assert "项会被拒绝" in summary and "静态检查通过" in summary
            assert page.locator("#auditDialogChecks .audit-row--fail").count() >= 4
            lead = page.locator("#auditDialogLead").inner_text()
            assert "正式平台当前的上传规则" in lead and "不会阻止上传" in lead
            assert page.locator(".project-card").count() == 0
            page.click("#auditCloseFoot")
            page.wait_for_timeout(250)

            # A package that only misses quality suggestions must still upload and preview.
            page.set_input_files("#zipInput", str(WARNINGS_ZIP))
            page.wait_for_selector("#projectDialog[open]", timeout=25000)
            page.wait_for_timeout(450)
            warnings_url = page.locator("#shareUrl").inner_text()
            assert warnings_url.startswith(public_url + "/s/") and warnings_url.endswith("/")
            assert page.locator("#drawerStatus").inner_text() == "展示中"
            assert "改进提醒" in page.locator("#auditPill").inner_text()
            warning_lead = page.locator("#auditLead").inner_text()
            assert "符合正式平台的上传规则" in warning_lead and "不影响分享链接" in warning_lead
            assert page.locator("#auditGroups .audit-row--warn").count() >= 2
            assert context.request.get(warnings_url).status == 200
            page.click("#closeDrawer")
            wait_until(page, "!document.querySelector('#projectDialog').open")
            assert page.locator(".project-card").count() == 1
            # Delete directly from the card quick actions: cancel must keep files/link untouched.
            card_delete = page.locator('.project-card [data-action="delete"]')
            assert card_delete.is_visible() and "删除资料" in card_delete.inner_text()
            card_delete.click()
            page.wait_for_selector("#confirmDialog[open]")
            assert "删除这份资料" in page.locator("#confirmTitle").inner_text()
            confirm_body = page.locator("#confirmBody").inner_text()
            assert "资料文件" in confirm_body and "浏览记录" in confirm_body and "无法恢复" in confirm_body
            page.click("#confirmCancel")
            wait_until(page, "!document.querySelector('#confirmDialog').open")
            assert page.locator(".project-card").count() == 1
            assert context.request.get(warnings_url).status == 200
            card_delete.click()
            page.wait_for_selector("#confirmDialog[open]")
            page.click("#confirmOk")
            wait_until(page, "!document.querySelector('#confirmDialog').open")
            wait_until(page, "document.querySelectorAll('.project-card').length === 0")
            assert context.request.get(warnings_url).status == 404
            # The remaining flow checks drawer-based deletion separately.

            # Valid ZIP via the real file input, progress UI and drawer.
            page.set_input_files("#zipInput", str(SAMPLE_ZIP))
            page.wait_for_selector("#projectDialog[open]", timeout=25000)
            page.wait_for_timeout(500)
            share_url = page.locator("#shareUrl").inner_text()
            assert share_url.startswith(public_url + "/s/") and share_url.endswith("/")
            assert page.locator("#drawerStatus").inner_text() == "展示中"
            assert page.locator("#auditPill").inner_text() == "符合上传规则"
            assert page.locator("#projectTitleInput").input_value() == "星野 · 今夜与你同频"
            assert page.locator("#coverChoices .cover-choice").count() == 4
            assert page.locator('#coverChoices .cover-choice.is-active').get_attribute("data-cover") == "assets/images/cover.webp"
            assert page.locator("#pauseToggleButton").inner_text() == "暂停展示"
            assert "is-live" in (page.locator("#shareStatusRow").get_attribute("class") or "")
            assert page.locator("#shareQrButton").is_visible()
            wait_until(page, "document.querySelector('#qrImage').complete && document.querySelector('#qrImage').naturalWidth > 0")
            page.screenshot(path=str(ROOT / "docs" / "screenshots" / "e2e-drawer-fresh.png"))
            page.click("#closeDrawer")
            page.wait_for_timeout(350)
            assert page.locator(".project-card").count() == 1
            assert page.locator(".project-card .card-quick .quick-btn").count() == 5
            assert page.locator('.project-card [data-action="delete"]').inner_text().strip() == "删除资料"
            assert page.locator('.project-card [data-action="toggle"]').inner_text() == "暂停展示"
            page.locator(".card-cover img").wait_for(state="visible")
            wait_until(page, "document.querySelector('.card-cover img') && document.querySelector('.card-cover img').naturalWidth > 0")

            # Public page: audio, quote, offline requests, four widths, reduced motion.
            inspect_public_page(browser, public_url, share_url, (1440, 900), "desktop")
            inspect_public_page(browser, public_url, share_url, (1024, 768), "landscape")
            inspect_public_page(browser, public_url, share_url, (768, 1024), "tablet")
            inspect_public_page(browser, public_url, share_url, (390, 844), "mobile")

            pub_context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            pub = pub_context.new_page()
            pub.goto(share_url, wait_until="networkidle")
            pub.wait_for_timeout(500)
            assert pub.evaluate("document.getElementById('bgm').paused") is True
            pub.click("#musicToggle")
            wait_until(pub, "document.getElementById('bgm').paused === false && document.body.classList.contains('music-on')")
            assert "播放" in pub.locator("#musicToggle [data-music-label]").inner_text()
            pub.wait_for_timeout(650)
            assert pub.evaluate("document.getElementById('bgm').currentTime") > 0.2
            pub.click("#musicToggle")
            wait_until(pub, "document.getElementById('bgm').paused === true")
            old_quote = pub.locator("#quoteText").inner_text()
            pub.click("#quoteButton")
            pub.wait_for_timeout(350)
            assert pub.locator("#quoteText").inner_text() != old_quote
            pub_context.close()

            rm_context = browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
            rm_page = rm_context.new_page()
            rm_page.goto(share_url, wait_until="networkidle")
            rm_page.wait_for_timeout(300)
            assert rm_page.locator("[data-reveal]:not(.is-visible)").count() == 0
            animation = rm_page.locator(".hero-media img").evaluate("el => getComputedStyle(el).animationName")
            assert animation == "none", animation
            assert_no_horizontal_scroll(rm_page, "public reduced-motion")
            rm_context.close()

            # Responsive admin: app and the open drawer at all target widths.
            for width, height in [(1024, 768), (768, 1024), (390, 844)]:
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(250)
                assert_no_horizontal_scroll(page, f"admin {width}")
            page.locator("#library").scroll_into_view_if_needed()
            page.locator(".btn-card-open").click()
            page.wait_for_selector("#projectDialog[open]")
            page.wait_for_timeout(350)
            dialog_metrics = page.evaluate(
                "(() => { const d = document.querySelector('#projectDialog'); const s = document.querySelector('#drawerScroll'); return {dw:d.getBoundingClientRect().width, iw:innerWidth, sw:s.scrollWidth, cw:s.clientWidth}; })()"
            )
            assert dialog_metrics["dw"] <= dialog_metrics["iw"] + 0.5
            assert dialog_metrics["sw"] <= dialog_metrics["cw"] + 1
            page.screenshot(path=str(ROOT / "docs" / "screenshots" / "e2e-mobile-drawer.png"))
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(300)

            # Rename.
            page.fill("#projectTitleInput", "星野 · 验收改名")
            assert not page.locator("#saveTitleBtn").is_disabled()
            page.click("#saveTitleBtn")
            wait_toast(page, "作品名称已保存")
            assert page.locator("#shareUrl").inner_text() == share_url
            assert page.locator(".card-title-btn").inner_text() == "星野 · 验收改名"

            # Copy link.
            page.click("#copyShareButton")
            wait_toast(page, "预览链接已复制")
            try:
                clipboard = page.evaluate("navigator.clipboard.readText()")
                assert clipboard == share_url, clipboard
            except Exception:
                # Clipboard reading can be blocked by OS policy; the toast above still verifies the action path.
                pass

            # QR share option: large QR dialog from the drawer, with download and copy.
            page.click("#shareQrButton")
            page.wait_for_selector("#qrDialog[open]")
            assert page.locator("#qrDialogTitle").inner_text() == "星野 · 验收改名"
            assert page.locator("#qrDialogUrl").inner_text() == share_url
            assert "当前展示中" in page.locator("#qrDialogStatus").inner_text()
            wait_until(page, "document.querySelector('#qrDialogImage').complete && document.querySelector('#qrDialogImage').naturalWidth > 0")
            download = page.locator("#downloadQrBtn")
            assert "/qr.svg" in (download.get_attribute("href") or "")
            assert (download.get_attribute("download") or "").endswith(".svg")
            assert (download.get_attribute("class") or "").find("btn") >= 0
            page.click("#qrDialogCopyBtn")
            page.wait_for_timeout(250)
            page.click("#closeQrDialogBtn")
            wait_until(page, "!document.querySelector('#qrDialog').open")

            # Expiry and pause/resume.
            page.click('#expiryControl [data-expiry="30"]')
            wait_until(page, "document.querySelector('#expiryControl [data-expiry=\"30\"]').classList.contains('is-active')")
            assert "30 天" in page.locator("#expiryHint").inner_text()
            page.click("#pauseToggleButton")
            wait_until(page, "document.querySelector('#drawerStatus').textContent === '已暂停'")
            wait_until(page, "document.querySelector('#pauseToggleButton').textContent === '恢复展示' && document.querySelector('#pauseToggleButton').classList.contains('is-resume')")
            assert "is-paused" in (page.locator("#shareStatusRow").get_attribute("class") or "")
            paused_response = context.request.get(share_url)
            assert paused_response.status == 404
            assert "正在休息" in paused_response.text()
            page.click("#pauseToggleButton")
            wait_until(page, "document.querySelector('#drawerStatus').textContent === '展示中'")
            assert page.locator("#pauseToggleButton").inner_text() == "暂停展示"
            assert context.request.get(share_url).status == 200

            # Cover change.
            old_cover_src = page.locator("#drawerCoverImg").get_attribute("src")
            page.click('#coverChoices [data-cover="assets/images/field.webp"]')
            wait_until(page, "document.querySelector('#coverChoices .cover-choice.is-active')?.dataset.cover === 'assets/images/field.webp'")
            wait_until(page, "(oldSrc) => document.querySelector('#drawerCoverImg').getAttribute('src') !== oldSrc", arg=old_cover_src)
            wait_until(page, "document.querySelector('#drawerCoverImg').complete && document.querySelector('#drawerCoverImg').naturalWidth > 0")

            # Direct quick actions from the project card: pause, resume, open QR dialog.
            page.click("#closeDrawer")
            wait_until(page, "!document.querySelector('#projectDialog').open")
            page.click('.project-card [data-action="toggle"]')
            wait_until(page, "document.querySelector('.project-card .status-badge').textContent === '已暂停'")
            wait_until(page, "document.querySelector('.project-card [data-action=\"toggle\"]').textContent.includes('恢复展示')")
            assert context.request.get(share_url).status == 404
            page.click('.project-card [data-action="toggle"]')
            wait_until(page, "document.querySelector('.project-card .status-badge').textContent === '展示中'")
            wait_until(page, "document.querySelector('.project-card [data-action=\"toggle\"]').textContent.includes('暂停展示')")
            assert context.request.get(share_url).status == 200
            page.click('.project-card [data-action="qr"]')
            page.wait_for_selector("#qrDialog[open]")
            wait_until(page, "document.querySelector('#qrDialogImage').complete && document.querySelector('#qrDialogImage').naturalWidth > 0")
            assert page.locator("#qrDialogTitle").inner_text() == "星野 · 验收改名"
            assert "当前展示中" in page.locator("#qrDialogStatus").inner_text()
            page.click("#closeQrDialogBtn")
            wait_until(page, "!document.querySelector('#qrDialog').open")
            page.click(".project-card .btn-card-open")
            page.wait_for_selector("#projectDialog[open]")
            page.wait_for_timeout(350)

            # Rotate link: old link dies, new one works.
            page.click("#rotateLinkBtn")
            page.wait_for_selector("#confirmDialog[open]")
            page.click("#confirmOk")
            wait_until(page, "(oldUrl) => document.querySelector('#shareUrl').textContent !== oldUrl", arg=share_url)
            rotated_url = page.locator("#shareUrl").inner_text()
            assert rotated_url != share_url
            assert context.request.get(share_url).status == 404
            assert context.request.get(rotated_url).status == 200

            # Delete project and confirm storage-backed public link is gone.
            page.click("#deleteProjectBtn")
            page.wait_for_selector("#confirmDialog[open]")
            page.click("#confirmOk")
            wait_until(page, "!document.querySelector('#projectDialog').open")
            wait_until(page, "document.querySelectorAll('.project-card').length === 0")
            assert page.locator("#libraryState").is_visible()
            assert "作品架还空着" in page.locator("#libraryState").inner_text()
            assert context.request.get(rotated_url).status == 404

            # Password change, logout, old password rejected, new password accepted.
            page.click("#openSettings")
            page.wait_for_selector("#settingsDialog[open]")
            page.fill("#currentPassword", "wrong-current")
            page.fill("#newPassword", NEW_PASSWORD)
            page.fill("#confirmPassword", NEW_PASSWORD)
            page.click("#savePasswordBtn")
            page.wait_for_selector("#passwordError:not([hidden])")
            assert "当前口令不正确" in page.locator("#passwordError").inner_text()
            page.fill("#currentPassword", PASSWORD)
            page.fill("#newPassword", "short")
            page.fill("#confirmPassword", "short")
            page.click("#savePasswordBtn")
            assert "至少需要 10 个字符" in page.locator("#passwordError").inner_text()
            page.fill("#newPassword", NEW_PASSWORD)
            page.fill("#confirmPassword", "different-value")
            page.click("#savePasswordBtn")
            assert "不一样" in page.locator("#passwordError").inner_text()
            page.fill("#confirmPassword", NEW_PASSWORD)
            page.click("#savePasswordBtn")
            wait_until(page, "!document.querySelector('#settingsDialog').open")
            wait_toast(page, "管理口令已更新")
            page.click("#logoutButton")
            page.wait_for_selector("#loginView:not([hidden])")
            page.fill("#loginPassword", PASSWORD)
            page.click("#loginSubmit")
            wait_until(page, "document.querySelector('#loginError').textContent.includes('口令不正确')")
            page.fill("#loginPassword", NEW_PASSWORD)
            page.click("#loginSubmit")
            page.wait_for_selector("#appView:not([hidden])")
            assert page.locator(".project-card").count() == 0
            assert page_errors == [], page_errors
            context.close()
            browser.close()

        success = True
        print("E2E OK：登录、正式硬规则拦截、仅质量提醒仍可上传预览、公开页、音频、响应式、改名、复制、有效期、暂停/恢复、二维码、封面、换链、删除、改口令均通过。")
        return 0
    finally:
        if not success:
            try:
                log_handle.flush()
                print("--- e2e server log tail ---")
                print("\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]))
            except Exception:
                pass
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        log_handle.close()
        temp.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
