"""Run with MIHOMO set to an absolute path."""

import os
import socket
import tempfile
from pathlib import Path

from browser_smoke import login, service
from playwright.sync_api import expect, sync_playwright

from app.storage import initialize, save


def action(page, name):
    page.get_by_role("button", name=name, exact=True).click()


def navigate(page, name):
    page.locator("nav").get_by_role("link", name=name, exact=True).click()
    expect(page.locator("h1")).to_have_text(name)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def check(root, browser, mobile):
    with initialize(root) as config:
        config.web.listen = "127.0.0.1"
        config.web.port = port()
        save(root / "settings.json", config)
        (root / "bin/mihomo").symlink_to(os.environ["MIHOMO"])
    page = browser.new_page(
        viewport={"width": 360 if mobile else 1366, "height": 800},
        is_mobile=mobile,
        has_touch=mobile,
    )
    page.set_default_timeout(5000)
    with service(root) as url:
        login(page, url)
        navigate(page, "入站")
        action(page, "新建入站")
        page.get_by_label("名称").fill("书房")
        page.get_by_label("端口").fill(str(port()))
        action(page, "保存")
        expect(page.locator("#inputs")).to_contain_text("书房")
        navigate(page, "路由")
        action(page, "绑定")
        page.locator("dialog select").select_option("direct")
        action(page, "确认绑定")
        expect(page.locator("#routes")).to_contain_text("DIRECT")
        navigate(page, "仪表盘")
        action(page, "启动内核")
        expect(page.locator("#traffic")).to_contain_text("监听中")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.once("dialog", lambda dialog: dialog.dismiss())
        action(page, "重启内核")
        action(page, "停止")
        expect(page.locator("#traffic")).to_contain_text("未监听")
        navigate(page, "路由")
        page.once("dialog", lambda dialog: dialog.accept())
        action(page, "解除绑定")
        expect(page.locator("#routes .row")).to_contain_text("未绑定")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.close()


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for mobile in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                check(Path(tmp), browser, mobile)
        browser.close()
        print("gateway smoke passed")
