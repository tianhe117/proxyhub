import os
import secrets
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from app.main import application

pytestmark = pytest.mark.skipif(
    not os.getenv("WEB_TEST"), reason="设置 WEB_TEST=1 运行 Chromium 验收"
)


@pytest.fixture
def browser(tmp_path):
    errors = []
    with application(tmp_path) as app, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            start = monotonic()
            while not server.started:
                assert monotonic() - start < 8
                sleep(0.02)
            with sync_playwright() as pw:
                chrome = pw.chromium.launch()

                def open_page(width=1366):
                    p = chrome.new_page(
                        viewport={"width": width, "height": 960 if width > 900 else 844},
                        base_url=url,
                        has_touch=width <= 900,
                    )
                    p.set_default_timeout(5000)
                    p.on("pageerror", lambda e: errors.append(e.name))
                    p.on(
                        "request",
                        lambda req: (
                            errors.append("unexpected origin")
                            if not req.url.startswith((url + "/", "blob:"))
                            else None
                        ),
                    )
                    p.goto("/")
                    return p

                yield open_page
                chrome.close()
        finally:
            server.should_exit = True
            thread.join(8)
            assert not thread.is_alive()
    assert not errors


def signin(p):
    p.fill("[name=username]", "admin")
    p.fill("[name=password]", "tianhe")
    p.press("[name=password]", "Enter")
    p.wait_for_url("**/dashboard")


def test_desktop_mobile(browser):
    p = browser()
    assert not p.locator("nav").count()
    p.fill("[name=username]", "admin")
    p.fill("[name=password]", secrets.token_hex())
    p.click("button")
    expect(p.locator("#error")).to_have_text("账号或密码错误")
    signin(p)
    p.goto("/settings#health")
    p.fill("[name=timeout]", "4")
    p.click("#health button.primary")
    expect(p.locator("#toast")).to_contain_text("保存")
    p.click("[data-act=defaults]")
    expect(p.locator("[name=timeout]")).to_have_value("5")
    p.reload()
    expect(p.locator("[name=timeout]")).to_have_value("4")
    for width in [1366, 1251, 1250, 1051, 1050, 901, 900, 681, 680, 390]:
        p.set_viewport_size({"width": width, "height": 844})
        assert p.locator("nav a:visible").count() == (8 if width > 900 else 4)
        assert p.evaluate("document.body.scrollWidth<=innerWidth")
    p.goto("/logs")
    p.fill("input", "登录")
    p.select_option("select", "system")
    expect(p.locator("#records tbody tr")).to_have_count(2)
    with p.expect_download() as info:
        p.click("[data-act=download]")
    assert "检测设置" in info.value.path().read_text()
    phone = browser(390)
    signin(phone)
    phone.goto("/settings#account")
    phone.tap("[data-act=account]")
    phone.fill("[name=current_password]", "tianhe")
    new = secrets.token_hex()
    phone.fill("[name=new_password]", new)
    phone.fill("[name=confirm_password]", secrets.token_hex())
    phone.tap("dialog .primary")
    expect(phone.locator("#error")).to_have_text("两次密码不一致")
    phone.fill("[name=confirm_password]", new)
    phone.tap("dialog .primary")
    phone.wait_for_url("**/login")
    p.click("[data-act=reload]")
    p.wait_for_url("**/login")
