"""Desktop and touch flow using a temporary trusted HTTPS source."""

import os
import ssl
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from browser_gateway import action, navigate, port
from browser_smoke import login, service
from playwright.sync_api import expect, sync_playwright

from app.storage import initialize, save


class Feed(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        assert self.headers["User-Agent"].startswith("mihomo/")
        self.send_response(200)
        self.send_header("Subscription-Userinfo", "upload=2;download=3;total=100")
        self.end_headers()
        self.wfile.write(
            b"proxies: [{name: Test, type: http, server: 127.0.0.1, port: 1080}, {name: broken, type: direct}]"
        )


def certificate(root):
    cert, key = root / "cert.pem", root / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return cert, context


def check(browser, root, mobile, feed):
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
        navigate(page, "订阅")
        action(page, "新建订阅")
        page.get_by_label("订阅名称").fill("甲")
        page.get_by_label("HTTPS 订阅地址").fill(feed)
        action(page, "保存")
        section = page.locator("#subscriptions")
        expect(section).to_contain_text("0 个节点")
        action(page, "刷新")
        expect(section).to_contain_text("5 B / 100 B")
        action(page, "同步")
        preview = page.locator(".preview")
        expect(preview).to_contain_text("跳过 1")
        assert preview.evaluate("d=>d.scrollWidth<=d.clientWidth")
        action(page, "取消")
        expect(preview).to_have_count(0)
        action(page, "编辑")
        expect(page.get_by_label("HTTPS 订阅地址")).to_have_value("")
        page.get_by_label("包含关键词").fill("test")
        action(page, "保存")
        action(page, "同步")
        expect(preview).to_contain_text("跳过 0")
        action(page, "确认变更")
        expect(section).to_contain_text("1 个节点")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        navigate(page, "节点")
        expect(page.locator("#pool")).to_contain_text("Test · 甲")
        navigate(page, "订阅")
        action(page, "删除")
        expect(preview).to_contain_text("Test")
        action(page, "确认变更")
        expect(section).to_contain_text("暂无订阅")
    page.close()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as tmp,
        sync_playwright() as p,
        ThreadingHTTPServer(("127.0.0.1", 0), Feed) as server,
    ):
        root = Path(tmp)
        cert, context = certificate(root)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        Thread(target=server.serve_forever, daemon=True).start()
        browser = p.chromium.launch()
        with patch.dict(os.environ, SSL_CERT_FILE=str(cert)):
            for mobile in (False, True):
                check(
                    browser,
                    root / str(mobile),
                    mobile,
                    f"https://127.0.0.1:{server.server_port}/",
                )
        server.shutdown()
        browser.close()
        print("subscriptions passed")
