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
    nav = page.locator("nav")
    if page.locator("#config").is_visible() and name in (
        "订阅",
        "节点",
        "入站",
        "出站",
        "路由",
    ):
        expect(nav.get_by_role("link")).to_have_text(["仪表盘", "配置", "日志", "设置"])
        if not page.locator("#config-tabs").is_visible():
            page.locator("#config").tap()
        nav = page.locator("#config-tabs")
        expect(nav.get_by_role("link")).to_have_text(
            ["订阅", "节点", "入站", "出站", "路由"]
        )
        expect(page.locator("#config")).to_have_attribute("aria-current", "page")
    nav.get_by_role("link", name=name, exact=True).click()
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
        entry_port = port()
        page.get_by_label("端口").fill(str(entry_port))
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
        action(page, "解除绑定")
        action(page, "确认变更")
        expect(page.locator("#routes .row")).to_contain_text("未绑定")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        navigate(page, "节点")
        for n in ("香港", "东京"):
            action(page, "新建节点")
            yaml = page.locator("dialog textarea")
            yaml.fill("[]")
            action(page, "校验")
            expect(page.locator("dialog")).to_contain_text("单个节点")
            expect(yaml).to_have_value("[]")
            yaml.fill(f"name: {n}\ntype: socks5\nserver: 127.0.0.1\nport: 1080")
            action(page, "校验")
            expect(page.locator("dialog")).to_contain_text("配置有效")
            action(page, "保存")
            expect(page.locator("#pool")).to_contain_text(n)
        navigate(page, "出站")
        action(page, "新建出站")
        page.get_by_label("出站名称").fill("家庭")
        for _ in range(2):
            page.get_by_role("button", name="加入").first.click()
        page.get_by_role("button", name="上移").last.click()
        expect(
            page.locator("dialog .columns>div").last.locator(".member").first
        ).to_contain_text("东京")
        expect(page.locator("dialog select").last).to_have_value("1")
        assert page.evaluate(
            "document.querySelector('dialog').scrollWidth<=document.querySelector('dialog').clientWidth"
        )
        action(page, "保存")
        expect(page.locator("#groups")).to_contain_text("家庭")
        navigate(page, "路由")
        action(page, "绑定")
        page.locator("dialog select").select_option("direct")
        action(page, "确认绑定")
        action(page, "改绑")
        page.locator("dialog select").select_option("1")
        action(page, "确认改绑")
        expect(page.locator("#routes")).to_contain_text("家庭")
        navigate(page, "入站")
        action(page, "新建入站")
        page.get_by_label("名称").fill("客厅")
        page.get_by_label("端口").fill(str(port()))
        action(page, "保存")
        expect(page.locator("#inputs")).to_contain_text("客厅")
        navigate(page, "路由")
        action(page, "绑定")
        page.locator("dialog select").select_option("1")
        action(page, "确认绑定")
        expect(page.locator("#routes .row").last).to_contain_text("家庭")
        navigate(page, "仪表盘")
        action(page, "启动内核")
        if mobile:
            page.locator("#dashboard-tabs").get_by_text("路由").tap()
            expect(page.locator("#overview")).to_be_hidden()
            expect(page.locator("nav [aria-current]")).to_have_text("仪表盘")
        expect(page.locator("#traffic")).to_be_visible()
        expect(page.locator("#traffic")).to_contain_text("香港")
        page.get_by_role("button", name="切换节点").first.click()
        expect(page.locator("dialog")).to_contain_text("客厅")
        expect(page.locator("dialog")).to_contain_text("书房")
        page.locator("dialog select").select_option("2")
        action(page, "确认切换")
        expect(page.locator("#traffic")).to_contain_text("东京")
        page.locator("#traffic .row a").first.click()
        expect(page.locator("#groups")).to_be_visible()
        if mobile:
            expect(page.locator("#config-tabs [aria-current]")).to_have_text("出站")
            page.screenshot(path="/tmp/ph-mobile-groups.png")
        expect(page.locator("#groups")).to_contain_text("下次启动 · 东京")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        navigate(page, "仪表盘")
        action(page, "停止")
        expect(page.locator("#traffic")).to_contain_text("未监听")
        navigate(page, "节点")
        for name in ("东京", "香港"):
            remove = (
                page.locator("#pool .row").filter(has_text=name).get_by_text("删除")
            )
            remove.click()
            preview = page.locator(".preview")
            expect(preview).to_contain_text(f"{name} · 自建 #")
            if name == "东京":
                expect(preview).to_contain_text("默认节点")
                action(page, "取消")
                expect(preview).to_have_count(0)
                remove.click()
            else:
                for text in ("删除出站", "书房", "客厅"):
                    expect(preview).to_contain_text(text)
            action(page, "确认变更")
            expect(page.locator("#pool")).not_to_contain_text(name)
        navigate(page, "路由")
        page.get_by_role("button", name="绑定", exact=True).first.click()
        page.locator("dialog select").select_option("direct")
        action(page, "确认绑定")
        expect(page.locator("#routes")).to_contain_text("DIRECT")

    # Changing the Web port between launches must not lock us out.
    config.web.port = entry_port
    save(root / "settings.json", config)
    with service(root) as url:
        login(page, url)
        expect(page.locator("#controls")).to_contain_text(
            f"管理服务端口 {entry_port} 冲突"
        )
        expect(page.locator("#traffic")).to_contain_text("未监听")
    page.close()


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for mobile in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                check(Path(tmp), browser, mobile)
        browser.close()
        print("gateway smoke passed")
