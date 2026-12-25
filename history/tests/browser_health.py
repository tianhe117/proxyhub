"""Exercise the health controls against local HTTP proxies and a real core."""

import os
import tempfile
from pathlib import Path
from socketserver import ThreadingTCPServer
from threading import Thread
from unittest.mock import patch

from browser_gateway import action, navigate, port
from browser_smoke import login, service
from browser_subscriptions import certificate
from playwright.sync_api import expect, sync_playwright
from test_health import URL, Proxy

from app.services import Inbound, save_inbound, save_node
from app.storage import database, initialize, save


def check(browser, root, mobile, peer):
    with initialize(root) as config:
        config.web.listen = "127.0.0.1"
        config.web.port = port()
        save(root / "settings.json", config)
        (root / "bin/mihomo").symlink_to(os.environ["MIHOMO"])
        with database(root) as db:
            save_inbound(
                db,
                config.web,
                Inbound(
                    name="测试",
                    kind="mixed",
                    listen="127.0.0.1",
                    port=port(),
                    auth={"users": []},
                ),
                None,
            )
            for name in ("甲", "乙"):
                save_node(
                    db,
                    {
                        "name": name,
                        "type": "http",
                        "server": "127.0.0.1",
                        "port": peer.server_address[1],
                    },
                    None,
                )
    page = browser.new_page(
        viewport={"width": 360 if mobile else 1366, "height": 800},
        is_mobile=mobile,
        has_touch=mobile,
    )
    page.set_default_timeout(6000)

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")

    def test(name, count):
        page.once("dialog", lambda d: d.accept())
        action(page, name)
        dialog = page.locator("dialog[open]")
        expect(dialog).to_contain_text(count + " 个节点可用")
        assert dialog.evaluate("d=>d.scrollWidth<=d.clientWidth")
        action(page, "关闭")

    with service(root) as url:
        peer.code = 204
        login(page, url)
        navigate(page, "设置")
        for field, value in [
            ("url", URL),
            ("interval_s", "60"),
            ("timeout_s", "2"),
            ("expected_status", "204"),
        ]:
            page.locator(f'#preferences [name="{field}"]').fill(value)
        page.locator("#preferences input[type=checkbox]").uncheck()
        fits()
        action(page, "保存更改")
        expect(page.get_by_role("status")).to_contain_text("已保存")
        navigate(page, "出站")
        action(page, "新建出站")
        page.get_by_label("出站名称").fill("家庭")
        page.get_by_label("出站类型").select_option("auto")
        for _ in range(2):
            page.get_by_role("button", name="加入").first.click()
        page.get_by_role("button", name="上移").last.click()
        expect(page.locator("dialog")).to_contain_text("最高 · 乙")
        action(page, "保存")
        expect(page.locator("#groups")).to_contain_text("最高优先级 · 乙")
        navigate(page, "路由")
        action(page, "绑定")
        page.locator("dialog select").select_option("1")
        action(page, "确认绑定")
        expect(page.locator("#routes")).to_contain_text("家庭")
        navigate(page, "仪表盘")
        action(page, "启动内核")
        expect(page.locator("#controls")).to_contain_text("断开全部连接")
        fits()
        page.once("dialog", lambda d: d.dismiss())
        action(page, "断开全部连接")
        page.once("dialog", lambda d: d.accept())
        action(page, "断开全部连接")
        expect(page.get_by_role("status")).to_contain_text("内核继续运行")
        navigate(page, "节点")
        test("检测全部", "2 / 2")
        expect(page.locator("#pool")).to_contain_text("ms")
        fits()
        page.locator("#pool input[type=checkbox]").first.check()
        test("检测选中 (1)", "1 / 1")
        page.once("dialog", lambda d: d.accept())
        page.get_by_role("button", name="检测", exact=True).first.click()
        expect(page.locator("dialog[open]")).to_contain_text("1 / 1 个节点可用")
        action(page, "关闭")
        navigate(page, "出站")
        expect(page.locator("#groups")).to_contain_text("当前使用 · 乙")
        expect(page.get_by_role("button", name="切换节点")).to_have_count(0)
        peer.code = 200
        test("检测节点池", "0 / 2")
        expect(page.locator("#groups")).to_contain_text("全组不可用")
        navigate(page, "仪表盘")
        if mobile:
            page.locator("#dashboard-tabs").get_by_text("路由").tap()
        expect(page.locator("#traffic")).to_contain_text("全组不可用")
        fits()
        if mobile:
            page.locator("#dashboard-tabs").get_by_text("概览").tap()
        action(page, "停止")
        expect(page.locator("#controls")).to_contain_text("启动内核")
    page.close()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as tmp,
        sync_playwright() as p,
        ThreadingTCPServer(("127.0.0.1", 0), Proxy) as server,
    ):
        root = Path(tmp)
        cert, server.tls = certificate(root)
        server.delay, server.hits = 0.03, 0
        Thread(target=server.serve_forever, daemon=True).start()
        browser = p.chromium.launch()
        with patch.dict(os.environ, SSL_CERT_FILE=str(cert)):
            for mobile in (False, True):
                check(browser, root / str(mobile), mobile, server)
        server.shutdown()
        browser.close()
        print("health passed")
