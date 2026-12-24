"""Run against disposable data with the static frontend."""

import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from app.storage import initialize


@contextmanager
def service(root):
    with initialize(root) as config:
        port = config.web.port
    proc = subprocess.Popen(
        [str(Path(sys.executable).with_name("proxyhub")), "--data-dir", str(root)]
    )
    try:
        for _ in range(100):
            assert proc.poll() is None
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def login(page, url, password="tianhe"):
    page.goto(url)
    page.locator("input").first.fill("admin")
    page.locator("input").last.fill(password)
    page.get_by_role("button", name="登录", exact=True).click()
    expect(page.locator("h1")).to_have_text("仪表盘")
    expect(page.locator("#management")).to_have_text("在线")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")


def check(root, browser):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with initialize(root) as config:
        config.web.listen = "127.0.0.1"
        config.web.port = port
        (root / "settings.json").write_text(config.model_dump_json())
    desktop = browser.new_page(viewport={"width": 1366, "height": 840})
    phone = browser.new_page(
        viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True
    )
    with service(root) as url:
        desktop.goto(url)
        desktop.locator("input").first.wait_for()
        desktop.screenshot(path="/tmp/ph-login.png")
        login(desktop, url)
        desktop.screenshot(path="/tmp/ph-dashboard.png")
        phone.goto(url)
        phone.locator("input").first.wait_for()
        phone.screenshot(path="/tmp/ph-mobile-login.png")
        login(phone, url)
        phone.screenshot(path="/tmp/ph-phone.png")
        desktop.get_by_role("link", name="系统设置").click()
        desktop.locator("input").first.fill("30")
        desktop.locator("#settings button").click()
        expect(desktop.locator("[role=status]")).to_contain_text("已保存")
        phone.get_by_role("link", name="系统设置").tap()
        expect(phone.locator("#settings")).to_be_visible()
        phone.screenshot(path="/tmp/ph-settings.png")
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        phone.get_by_role("link", name="账号安全").tap()
        expect(phone.locator("#account")).to_be_visible()
        phone.screenshot(path="/tmp/ph-account.png")
        assert phone.evaluate("document.documentElement.scrollWidth<=innerWidth")
        for field, value in zip(
            phone.locator("#account input").all(),
            ["admin", "tianhe", "test-only", "test-only"],
        ):
            field.fill(value)
        phone.locator("#account button").tap()
        expect(phone.locator("h1")).to_have_text("ProxyHub")
        desktop.reload()
        expect(desktop.locator("h1")).to_have_text("ProxyHub")
    with service(root) as url:
        login(desktop, url, "test-only")
        desktop.get_by_role("link", name="系统设置").click()
        expect(desktop.locator("input").first).to_have_value("30")
        desktop.get_by_role("link", name="账号安全").click()
        desktop.locator("#logout").click()
        expect(desktop.locator("h1")).to_have_text("ProxyHub")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        browser = p.chromium.launch()
        check(Path(tmp), browser)
        browser.close()
        print("browser smoke passed")
