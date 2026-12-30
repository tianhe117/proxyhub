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
        app.state.hub.server = server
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


def submit(p):
    p.click("dialog footer button:last-child")
    p.wait_for_selector("dialog[open]", state="detached")


def test_routes(core, browser):
    p = browser()
    signin(p)
    p.click('nav [href="/inbounds"]')
    for name in ("Mixed", "HTTP", "SOCKS5", "Shadowsocks", "VMess"):
        p.click('[data-act=input][data-id=""]')
        p.fill("dialog [name=name]", name)
        p.fill("dialog [name=port]", "7890")
        udp = p.locator("dialog [name=udp]")
        expect(udp).not_to_be_checked()
        p.select_option("[name=type]", name)
        if name in ("Mixed", "SOCKS5", "Shadowsocks"):
            expect(udp).not_to_be_checked()
            if name != "Mixed":
                udp.check()
        else:
            expect(udp).to_have_count(0)
        if name == "VMess":
            p.click("[data-act=generateUUID]")
            p.fill("[name=alterId]", "64")
            p.select_option("[name=network]", "ws")
            p.fill("[name=wsPath]", "bad path")
            p.click("dialog .primary")
            expect(p.locator("#error")).to_contain_text("WS Path")
            p.select_option("[name=network]", "tcp")
        else:
            if name != "Shadowsocks":
                p.select_option("[name=mode]", "设置认证")
                p.fill("[name=username]", "u")
            else:
                assert p.locator("[name=cipher] option").count() == 5
            p.fill("[name=password]", secrets.token_hex())
        submit(p)
        p.click("td [data-act=input]")
        if name in ("Mixed", "SOCKS5", "Shadowsocks"):
            expect(udp).to_be_checked(checked=name != "Mixed")
        assert not p.locator(
            "dialog [name=password],dialog [name=uuid]"
        ).count() or not p.input_value("dialog [name=password],dialog [name=uuid]")
        p.fill("dialog [name=name]", name + " edited")
        submit(p)
        expect(p.locator("td").first).to_contain_text("edited")
        p.click("nav [href='/routes']")
        p.click("[data-act=bind]")
        submit(p)
        expect(p.locator("tbody")).to_contain_text("监听中")
        p.click("[data-act=unbind]")
        p.keyboard.press("Escape")
        expect(p.locator("[data-act=unbind]")).to_be_visible()
        p.click("[data-act=unbind]")
        submit(p)
        expect(p.locator("tbody")).to_contain_text("未绑定")
        p.click('nav [href="/inbounds"]')
        p.click("[data-act=removeIn]")
        submit(p)
        expect(p.locator(".empty")).to_be_visible()
    p.goto("/dashboard")
    p.click("[data-act=service]")
    p.click("dialog [data-act=close]")
    p.click("[data-act=service]")
    submit(p)
    expect(p.locator(".heroTitle")).to_contain_text("已停止")
    p.click("[data-act=service]")
    expect(p.locator(".heroTitle")).to_contain_text("暂无监听")


def test_mobile_switch(peers, probes, browser):
    p = browser()
    signin(p)
    p.goto("/nodes")
    for body in peers:
        p.click('[data-act=custom][data-id=""]')
        p.fill("textarea", body["yaml"])
        p.click("[data-act=validate]")
        expect(p.locator("#valid")).to_have_text("校验通过")
        submit(p)
        expect(p.locator("textarea")).to_have_count(0)
    expect(p.locator("#nodeList tr")).to_have_count(3)
    p.click("[data-act=foldAll]")
    p.fill("#query", "A")
    expect(p.locator("#nodeList tbody tr")).to_have_count(1)
    p.fill("#query", "")
    expect(p.locator("#nodeList tr")).to_have_count(0)
    p.reload()
    expect(p.locator("[data-act=fold]")).to_have_attribute("aria-expanded", "false")
    p.click("[data-act=fold]")
    p.click('[data-act=custom][data-id="1"]')
    p.fill("textarea", "[]")
    p.click("dialog .primary")
    expect(p.locator("#error")).to_contain_text("映射")
    assert p.input_value("textarea") == "[]"
    p.keyboard.press("Escape")
    p.goto("/outbounds")
    p.click('[data-act=output][data-id=""]')
    p.fill("[name=name]", "日常出口")
    p.click('[data-act=join][data-id="1"]')
    p.click('[data-act=join][data-id="2"]')
    submit(p)
    expect(p.locator("#outbound-2")).to_be_visible()
    for i in [1, 2]:
        p.goto("/inbounds")
        p.click('[data-act=input][data-id=""]')
        p.fill("[name=name]", "入口" + str(i))
        p.fill("[name=port]", str(7890 + i))
        submit(p)
        expect(p.locator("tbody tr")).to_have_count(i)
        p.goto("/routes")
        p.click(f'[data-act=bind][data-id="{i}"]')
        p.select_option("[name=out]", "2")
        submit(p)
        expect(p.locator("[data-act=unbind]")).to_have_count(i)
    phone = browser(390)
    signin(phone)
    expect(phone.locator(".compact-route")).to_have_count(2)
    phone.locator(".compact-route").first.tap()
    expect(phone.locator("tr[aria-current]")).to_contain_text("A")
    assert not phone.locator("[data-act=output],[data-act=poolTest],#outbound-1").count()
    phone.tap("[data-act=up]")
    expect(phone.locator("tbody tr").first).to_contain_text("B")
    phone.tap("[data-act=switch]")
    expect(phone.locator("dialog")).to_contain_text("入口2")
    phone.tap("dialog [data-act=close]")
    assert probes.probe(dict(port=7891)) == "A"
    phone.tap("[data-act=switch]")
    phone.tap("dialog footer button:last-child")
    expect(phone.locator("tr[aria-current]")).to_contain_text("B")
    assert phone.evaluate("document.body.scrollWidth<=innerWidth")
    assert [probes.probe(dict(port=port)) for port in [7891, 7892]] == ["B", "B"]
    p.click("[data-act=reload]")
    expect(p.locator("tbody tr td:nth-child(4)").filter(has_text="B")).to_have_count(2)
    p.locator('a[href*="#outbound-2"]').first.click()
    expect(p.locator("tr[aria-current]")).to_contain_text("B")
    phone.goto("/nodes")
    phone.wait_for_url("**/outbounds")
    phone.goto("/dashboard")
    phone.tap("[data-act=service]")
    phone.tap("dialog footer button:last-child")
    expect(phone.locator(".heroTitle")).to_contain_text("已停止")
    phone.locator(".compact-route").first.tap()
    expect(phone.locator("[data-act=switch]")).to_have_text("设为默认")
    phone.tap("[data-act=switch]")
    phone.tap("dialog footer button:last-child")
    expect(phone.locator("tbody tr").last).to_contain_text("默认")
    assert not phone.locator("tr[aria-current]").count()

    p.goto("/outbounds#outbound-2")
    p.click('[data-act=output][data-id="2"]')
    p.select_option("[name=type]", "AUTO")
    p.click('[name=default][value="2"]')
    submit(p)
    expect(p.locator(".expanded-row tbody tr").first).to_contain_text("保底")
    p.click('[data-act=output][data-id="2"]')
    p.select_option("[name=type]", "MANUAL")
    p.click('[name=default][value="1"]')
    submit(p)
    expect(p.locator(".expanded-row tbody tr").last).to_contain_text("默认")


def test_filter_checks_and_members(peers, probes, browser):
    p = browser()
    signin(p)
    p.goto("/settings#health")
    p.fill("#health [name=url]", f"https://127.0.0.1:{probes.https_port}/check")
    p.click("#health button.primary")
    expect(p.locator("#toast")).to_contain_text("保存")
    p.goto("/nodes")
    for count, body in enumerate(peers, 1):
        p.click('[data-act=custom][data-id=""]')
        p.fill("textarea", body["yaml"])
        submit(p)
        expect(p.locator("#nodeList tbody tr")).to_have_count(count)
    p.fill("#query", "#1")
    p.select_option("#src", "self")
    p.select_option("#proto", "SOCKS5")
    p.click("[data-act=testGroup]")
    expect(p.locator("#toast")).to_contain_text("检测完成 · 2")
    assert probes.hits == {"A": 1, "B": 1}
    p.select_option("#healthFilter", "success")
    p.click("[data-act=detail]")
    expect(p.locator("dialog")).to_contain_text("人工")
    p.keyboard.press("Escape")
    p.fill("#query", "")
    p.click("[data-act=foldAll]")
    p.click("[data-act=testAll]")
    p.wait_for_function("document.querySelector('#toast').textContent.includes('检测完成')")
    p.goto("/outbounds")
    p.click('[data-act=output][data-id=""]')
    p.fill("[name=name]", "<i>长名称</i>" + "出站" * 50)
    submit(p)
    expect(p.locator("#outbound-2")).to_have_text("<i>长名称</i>" + "出站" * 50)
    p.click('[data-act=output][data-id="2"]')
    p.click('[data-act=join][data-id="1"]')
    p.click('[data-act=join][data-id="2"]')
    p.click('dialog [name=default][value="2"]')
    submit(p)
    p.click('[data-act=poolTest][data-id="2"]')
    expect(p.locator("#toast")).to_contain_text("检测完成 · 2")
    assert probes.hits == {"A": 3, "B": 3}
    expect(p.locator(".expanded-row tbody tr").last).to_contain_text("默认")
    p.reload()
    expect(p.locator(".expanded-row")).to_be_visible()
    p.click('[data-act=output][data-id="2"]')
    p.click('[data-act=leave][data-id="2"]')
    submit(p)
    expect(p.locator(".expanded-row tbody tr")).to_have_count(1)
    p.click('[data-act=output][data-id="2"]')
    expect(p.locator("[name=name]")).to_have_value("<i>长名称</i>" + "出站" * 50)
    expect(p.locator("[name=type]")).to_have_value("MANUAL")
    assert not p.locator("[data-act=outputConfig]").count()
    writes = []
    p.on(
        "request", lambda req: writes.append(req.method) if req.method in ("PUT", "PATCH") else None
    )
    submit(p)
    expect(p.locator("#toast")).to_have_text("未作修改")
    assert not writes
    p.click('[data-act=output][data-id="2"]')
    p.fill("[name=name]", "重命名")
    submit(p)
    expect(p.locator("#outbound-2")).to_have_text("重命名")
    assert writes == ["PATCH"]
    p.click('[data-act=output][data-id="2"]')
    p.fill("[name=name]", "组合修改")
    p.select_option("[name=type]", "AUTO")
    expect(p.locator("#pool")).to_contain_text("保底")
    p.click('[data-act=join][data-id="2"]')
    submit(p)
    expect(p.locator("#outbound-2")).to_have_text("组合修改")
    expect(p.locator(".expanded-row tbody tr")).to_have_count(2)
    assert writes == ["PATCH", "PUT", "PATCH"]

    p.click('[data-act=output][data-id="2"]')
    expect(p.locator("[name=type]")).to_have_value("AUTO")
    p.fill("[name=name]", "未保存")
    p.click('[data-act=leave][data-id="2"]')
    p.route(
        "**/api/outbounds/2", lambda r: r.fulfill(status=409, json={"message": "版本冲突"}), times=1
    )
    submit(p)
    expect(p.locator("#toast")).to_contain_text("节点池已保存。名称保存失败：版本冲突")
    expect(p.locator(".expanded-row tbody tr")).to_have_count(1)
    expect(p.locator("#outbound-2")).to_have_text("组合修改")
    p.click("[data-act=removeOut]")
    submit(p)
    expect(p.locator("#outbound-2")).to_have_count(0)


def test_mobile_output_layout(browser):
    p = browser(390)
    signin(p)
    nodes = [
        dict(id=i, name="长节点名" * 12, source_name="示例订阅" * 8, health=health)
        for i, health in [
            (1, dict(state="success", latency_ms=128)),
            (2, dict(state="success", latency_ms=1234)),
            (12345, dict(state="failed")),
        ]
    ]
    common = dict(node_ids=[1, 2, 12345], members=nodes, default_node_id=12345)
    pools = [
        dict(
            common,
            id=2,
            name="自动" * 30,
            type="AUTO",
            running=True,
            state="selected",
            current_node_id=1,
            failure_count=1,
            failure_threshold=3,
        ),
        dict(common, id=3, name="手动", type="MANUAL", running=False, state="stopped"),
    ]
    pools.append(dict(id=4, name="空池", type="MANUAL", state="empty", members=[], node_ids=[]))
    p.route("**/api/dashboard", lambda r: r.fulfill(json=dict(nodes=nodes, outbounds=pools)))
    p.goto("/outbounds")
    auto, manual = p.locator("#outbound-2"), p.locator("#outbound-3")
    expect(auto).to_contain_text("3 个节点")
    auto.locator("strong").tap()
    manual.locator(".tag").last.tap()
    expect(p.locator(".pool-summary").first).to_contain_text("连续失败 1 / 3")
    expect(p.locator(".pool-summary").last).not_to_contain_text("连续失败")
    expect(p.locator("tr[aria-current] small")).to_contain_text("当前")
    expect(p.locator(".manual-pool tbody tr").last.locator("small")).to_contain_text("默认")
    expect(p.locator("[data-act=switch]").first).to_have_text("设为默认")
    for width in [390, 320]:
        p.set_viewport_size({"width": width, "height": 844})
        for index in [0, 1]:
            left = auto.locator(".tag").nth(index).bounding_box()
            right = manual.locator(".tag").nth(index).bounding_box()
            assert left["x"] == right["x"] and left["width"] == right["width"] == 60
        assert p.locator(".compact-output, .table, td small, td button").evaluate_all(
            "els => els.every(el => el.scrollWidth <= el.clientWidth)"
        )
        assert p.locator("tbody tr").evaluate_all(
            "rows => rows.every(row => row.offsetHeight >= 60)"
        )
        assert p.locator("td button").evaluate_all(
            "els => els.every(el => el.offsetWidth === 44 && el.offsetHeight >= 44)"
        )
    auto.locator(".tag").first.tap()
    expect(auto).to_have_attribute("aria-expanded", "false")
    expect(manual).to_have_attribute("aria-expanded", "true")
    p.locator("#outbound-4").tap()
    expect(p.locator(".compact-output").last).to_contain_text("节点池为空")


def test_long_list(peers, browser):
    p = browser(390)
    signin(p)
    api = p.request
    auth = api.get("/api/session").json()
    headers = {"origin": p.url.removesuffix("/dashboard"), "x-csrf-token": auth["csrf_token"]}
    for node in peers:
        assert api.post("/api/nodes", data=node, headers=headers).ok
    for i in range(24):
        assert api.post(
            "/api/outbounds",
            data={"name": "长名称" * 20 + str(i), "node_ids": [1, 2]},
            headers=headers,
        ).ok
    p.goto("/outbounds#outbound-21")
    expect(p.locator("#outbound-21")).to_have_attribute("aria-expanded", "true")
    p.wait_for_function("scrollY>0")
    p.evaluate("window.scrollBy(0,-100)")
    before = p.evaluate("scrollY")
    p.tap('[data-act="up"]')
    expect(p.locator("tbody tr").first).to_contain_text("B")
    assert abs(p.evaluate("scrollY") - before) <= 1
    p.tap('[data-act="down"]')
    expect(p.locator("tbody tr").first).to_contain_text("A")
    assert abs(p.evaluate("scrollY") - before) <= 1
    for width in [390, 680, 681, 900, 901, 1050, 1051, 1250, 1251, 1366]:
        p.set_viewport_size({"width": width, "height": 844})
        expect(p.locator(".compact-output")).to_have_count(24 if width <= 900 else 0)
        assert p.evaluate("document.body.scrollWidth<=innerWidth")


def test_refresh_failure_and_core_guidance(browser):
    p = browser()
    signin(p)
    expect(p.locator(".heroTitle")).to_contain_text("等待安装内核")
    p.route("**/api/dashboard", lambda route: route.abort())
    p.click("[data-act=reload]")
    expect(p.locator("#toast")).to_contain_text("请求失败")
    expect(p.locator(".heroTitle")).to_contain_text("等待安装内核")
    p.unroute("**/api/dashboard")
    with p.expect_response("**/api/dashboard") as response:
        p.click("[data-act=reload]")
    assert response.value.ok
    p.click('a[href="/settings#core"]')
    expect(p.locator("dl")).to_contain_text("未安装")
    p.click('.tabs [href="#settings"]')
    expect(p.locator("dl")).to_contain_text("8080")
    assert p.locator("#page input").count() == 0
    p.click('.tabs [href="#health"]')
    expect(p.locator("#health input")).to_have_count(8)
    p.click('.tabs [href="#account"]')
    p.click("#page [data-act=logout]")
    p.wait_for_url("**/login")


def test_subscriptions(feed, browser):
    import yaml

    p = browser()
    signin(p)
    p.goto("/subscriptions")
    for i in (1, 2):
        p.click('[data-act=subscription][data-id=""]')
        p.fill("[name=name]", f"来源{i}")
        p.fill("[name=url]", feed.url)
        submit(p)
        expect(p.locator(".subscriptions tbody tr")).to_have_count(i)
        expect(p.locator(".subscriptions tbody tr").last).to_contain_text("未同步")
    assert not feed.agents
    p.click('[data-act=subscription][data-id="1"]')
    expect(p.locator("[name=url]")).to_have_value("")
    p.fill("[name=include]", "a, b\ninvalid")
    submit(p)
    assert feed.token not in p.content()
    p.click('[data-act=refreshSub][data-id="1"]')
    expect(p.locator("tbody tr").first).to_contain_text("即将到期")
    expect(p.locator("progress")).to_have_attribute("value", "3")
    feed.info = "expire=1;upload=-1"
    feed.raw = yaml.safe_dump(
        dict(proxies=feed.nodes + [dict(feed.nodes[0], name="<invalid>", type="bad")])
    )
    for i in (1, 2):
        p.click(f'[data-act=sync][data-id="{i}"]')
        expect(p.locator("dialog")).to_contain_text("新增 2")
        expect(p.locator("dialog")).to_contain_text("第 3 项 · <invalid>")
        p.keyboard.press("Escape")
    expect(p.locator("tbody tr").first).to_contain_text("已过期")
    for width in (1366, 1051, 901):
        p.set_viewport_size(dict(width=width, height=960))
        assert p.evaluate("document.body.scrollWidth<=innerWidth")
    p.set_viewport_size(dict(width=1366, height=960))
    p.goto("/nodes")
    expect(p.locator(".node-group")).to_have_count(3)
    expect(p.locator("[data-act=removeNode]")).to_have_count(0)
    p.click('[data-act=fold][data-id="2"]')
    p.select_option("#src", "2")
    p.fill("#query", "A")
    expect(p.locator(".node-group tbody tr")).to_have_count(1)
    p.click("[data-act=detail]")
    expect(p.locator("dialog")).to_contain_text("来源2 #2 · 订阅节点只读")
    p.keyboard.press("Escape")
    p.reload()
    expect(p.locator('[data-act=fold][data-id="2"]')).to_have_attribute("aria-expanded", "false")
    p.goto("/outbounds")
    p.click('[data-act=output][data-id=""]')
    p.fill("dialog [name=name]", "共享")
    for i in (1, 2):
        p.select_option("#origin", str(i))
        p.fill("#match", "A")
        expect(p.locator("#available .member")).to_have_count(1)
        p.click("[data-act=join]")
    submit(p)
    expect(p.locator("#outbound-2")).to_be_visible()
    phone = browser(390)
    signin(phone)
    phone.goto("/outbounds#outbound-2")
    expect(phone.locator("tbody tr").first).to_contain_text("来源1")
    expect(phone.locator("tbody tr").last).to_contain_text("来源2")
    phone.tap("[data-act=switch]")
    expect(phone.locator("dialog")).to_contain_text("来源2")
    phone.tap("dialog .primary")
    expect(phone.locator("tbody tr").last).to_contain_text("默认")
    p.goto("/subscriptions")
    p.click('[data-act=deleteSub][data-id="1"]')
    p.click("dialog button.danger")
    expect(p.locator("#error")).to_contain_text("共享 #2")
    p.keyboard.press("Escape")
    feed.raw = yaml.safe_dump(dict(proxies=[feed.nodes[1]]))
    for i in (1, 2):
        p.click(f'[data-act=sync][data-id="{i}"]')
        expect(p.locator("dialog")).to_contain_text("共享 #2")
        if i == 2:
            expect(p.locator("dialog")).to_contain_text("空池")
        p.keyboard.press("Escape")
    feed.raw = "proxies: []"
    p.click('[data-act=sync][data-id="1"]')
    expect(p.locator("dialog")).to_contain_text("保留上次成功")
    p.keyboard.press("Escape")
    p.click('[data-act=deleteSub][data-id="1"]')
    p.keyboard.press("Escape")
    expect(p.locator("tbody tr")).to_have_count(2)
    p.click('[data-act=deleteSub][data-id="1"]')
    submit(p)
    expect(p.locator("tbody tr")).to_have_count(1)


def test_static_files_before_backend_restart(browser):
    p = browser()
    signin(p)

    def previous_dashboard(route):
        response = route.fetch()
        data = response.json()
        data.pop("subscriptions", None)
        route.fulfill(response=response, json=data)

    p.route("**/api/dashboard", previous_dashboard)
    p.goto("/subscriptions")
    expect(p.locator("#page")).to_contain_text("当前管理进程尚未支持订阅")
    p.goto("/nodes")
    expect(p.locator(".node-group")).to_contain_text("自建")
    p.goto("/outbounds")
    p.click('[data-act=output][data-id=""]')
    expect(p.locator("#origin option")).to_have_count(2)


def test_fold_during_checks(feed, peers, probes, browser):
    p = browser()
    signin(p)
    p.goto("/settings#health")
    p.fill("#health [name=url]", f"https://127.0.0.1:{probes.https_port}/check")
    p.click("#health button.primary")
    expect(p.locator("#toast")).to_contain_text("保存")
    p.goto("/nodes")
    for i, body in enumerate(peers, 1):
        p.click('[data-act=custom][data-id=""]')
        p.fill("textarea", body["yaml"])
        submit(p)
        expect(p.locator("#nodeList tbody tr")).to_have_count(i)
    p.goto("/subscriptions")
    p.click('[data-act=subscription][data-id=""]')
    p.fill("[name=name]", "另一来源")
    p.fill("[name=url]", feed.url)
    submit(p)
    p.click("[data-act=sync]")
    expect(p.locator("dialog")).to_contain_text("新增 2")
    p.keyboard.press("Escape")
    p.goto("/nodes")
    expect(p.locator(".node-group")).to_have_count(2)
    probes.delay.update(A=0.85, B=1.6)
    fold = p.locator('[data-act=fold][data-id="self"]')
    for action in ("testGroup", "testAll"):
        for query in ("", "#1"):
            p.fill("#query", query)
            p.locator(f"[data-act={action}]").first.click()
            expect(p.locator("#nodeList")).to_contain_text("个检测中")
            fold.hover()
            p.mouse.down()
            p.wait_for_timeout(420)
            p.mouse.up()
            expect(fold).to_have_attribute("aria-expanded", "false", timeout=700)
            if not query:
                p.click("[data-act=foldAll]")
                expect(p.locator(".group-toggle[aria-expanded=true]")).to_have_count(0)
            p.click("[data-act=foldAll]")
            expect(fold).to_have_attribute("aria-expanded", "true")
            if query:
                fold.click()
            expect(p.locator("#toast")).to_contain_text("检测完成")
            expect(fold).to_have_attribute("aria-expanded", "false" if query else "true")
            p.fill("#query", "")
            expect(fold).to_have_attribute("aria-expanded", "true")
    assert probes.hits == dict(A=6, B=6)


def test_mobile_auto(peers, probes, browser):
    p = browser()
    signin(p)
    p.goto("/settings#health")
    p.fill("#health [name=url]", f"https://127.0.0.1:{probes.https_port}/check")
    p.click("#health button.primary")
    expect(p.locator("#toast")).to_contain_text("保存")
    p.goto("/nodes")
    for i, body in enumerate(
        [*peers, peers[0] | {"yaml": peers[0]["yaml"].replace("name: A", "name: F")}], 1
    ):
        p.click('[data-act=custom][data-id=""]')
        p.fill("textarea", body["yaml"])
        submit(p)
        expect(p.locator("#nodeList tbody tr")).to_have_count(i)
    p.goto("/outbounds")
    p.click('[data-act=output][data-id=""]')
    p.fill("[name=name]", "自动")
    p.select_option("[name=type]", "AUTO")
    expect(p.locator("#pool")).to_contain_text("保底")
    for i in range(1, 4):
        p.click(f'[data-act=join][data-id="{i}"]')
    p.click('[name=default][value="3"]')
    submit(p)
    expect(p.locator("#outbound-2")).to_be_visible()
    p.goto("/inbounds")
    p.click('[data-act=input][data-id=""]')
    p.fill("[name=name]", "入口")
    p.fill("[name=port]", "7891")
    submit(p)
    expect(p.locator("tbody tr")).to_have_count(1)
    p.goto("/routes")
    p.click("[data-act=bind]")
    p.select_option("[name=out]", "2")
    submit(p)
    expect(p.locator("[data-act=unbind]")).to_have_count(1)
    p.goto("/outbounds#outbound-2")
    expect(p.locator("tr[aria-current]")).to_contain_text("保底")
    expect(p.locator(".expanded-row")).to_contain_text("连续失败 0 / 3")
    p.click("[data-act=poolTest]")
    expect(p.locator("#toast")).to_contain_text("检测完成")
    phone = browser(390)
    signin(phone)
    phone.locator(".compact-route").tap()
    expect(phone.locator("tr[aria-current]")).to_contain_text("#1", timeout=12000)
    assert not phone.locator("[data-act=switch],[data-act=output],[data-act=poolTest]").count()
    phone.tap('[data-act=up][data-id="2-2"]')
    expect(phone.locator("tr[aria-current]")).to_contain_text("#2", timeout=12000)
    assert phone.evaluate("document.body.scrollWidth<=innerWidth")
    assert probes.probe(dict(port=7891)) == "B"
    phone.goto("/dashboard")
    with probes.tunnel(dict(port=7891)) as stream:
        assert probes.ping(stream) == "B"
        phone.tap("[data-act=disconnect]")
        expect(phone.locator("dialog")).to_contain_text("入口")
        phone.tap("dialog [data-act=close]")
        assert probes.ping(stream) == "B"
        phone.tap("[data-act=disconnect]")
        phone.tap("dialog footer button:last-child")
        expect(phone.locator("#toast")).to_contain_text("已断开")
        assert probes.ping(stream) == "-"
    p.reload()
    expect(p.locator("tr[aria-current]")).to_contain_text("#2")
    p.click('[data-act=output][data-id="2"]')
    p.select_option("[name=type]", "MANUAL")
    expect(p.locator("dialog")).to_contain_text("重启")
    submit(p)
    expect(p.locator("tr[aria-current]")).to_contain_text("默认")
    expect(p.locator("tr[aria-current]")).to_contain_text("#3")

    for cancel in (True, False):
        p.click('[data-act=output][data-id="2"]')
        p.fill("[name=name]", "手动")
        p.click('[name=default][value="1"]')
        p.click("dialog footer button:last-child")
        expect(p.locator("dialog")).to_contain_text("切换成功后再保存名称")
        if cancel:
            p.keyboard.press("Escape")
            assert p.request.get("/api/outbounds/2").json()["name"] == "自动"
        else:
            submit(p)
            expect(p.locator("#outbound-2")).to_have_text("手动")
            expect(p.locator("tr[aria-current]")).to_contain_text("#1")


def test_core_management(releases, browser):
    p = browser(390)
    signin(p)
    p.click('a[href="/settings#core"]')

    def click(action, tag, cancel=False):
        p.click(f'button[data-id="{action}"]')
        expect(p.locator("dialog")).to_contain_text(tag)
        if cancel:
            p.click("dialog footer [data-act=close]")
        else:
            p.click("dialog button.primary")
        expect(p.locator("dialog")).not_to_be_visible(timeout=15000)

    click("install", "v1.19.35", True)
    click("install", "v1.19.35")
    expect(p.locator("button:disabled")).to_have_text("降级")
    releases.pop("v1.19.35")
    click("upgrade", "v1.19.36")
    expect(p.locator("dl")).to_contain_text("v1.19.36")
    click("downgrade", "v1.19.35", True)
    click("downgrade", "v1.19.35")
    expect(p.locator("button:disabled")).to_have_text("降级")
    p.goto("/dashboard")
    click("restart-all", "Provider", True)
    click("restart-all", "Provider")
    expect(p.locator("#toast")).to_contain_text("v1.19.35")
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")


@pytest.mark.parametrize("width", [1366, 390])
def test_exit_program(browser, width):
    p = browser(width)
    signin(p)
    p.goto("/settings")
    button = p.get_by_role("button", name="退出程序", exact=True)
    requests = []
    p.on(
        "request",
        lambda req: requests.append(req.url) if req.url.endswith("/system/exit") else None,
    )
    button.click()
    modal = p.locator("dialog")
    for text in [
        "确认退出程序？",
        "全部代理连接",
        "默认开启服务",
        "重新登录",
        "Docker",
        "手动启动",
    ]:
        expect(modal).to_contain_text(text)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    modal.get_by_text("取消").click()
    expect(modal).not_to_be_visible()
    assert not requests
    button.click()
    with p.expect_response("**/system/exit") as result:
        modal.get_by_text("确认退出", exact=True).click()
    assert result.value.status == 202
    expect(p.locator("main")).to_contain_text("退出请求已受理")
    expect(p.locator('a[href="/login"]')).to_be_visible()
    expect(button).to_have_count(0)
    assert len(requests) == 1


def test_dashboard_subscriptions(browser, monkeypatch):
    import asyncio
    from datetime import UTC, datetime, timedelta

    from app.models import Problem
    from app.services import subscriptions

    calls = []

    async def fetch(url, sync, version):
        calls.append(url)
        await asyncio.sleep(0.4)
        if url.endswith("/2") and calls.count(url) == 1:
            raise Problem("订阅请求超时")
        info = dict(upload=1, download=79, total=100, expire=None)
        if url.endswith("/1"):
            info["expire"] = (datetime.now(UTC) + timedelta(hours=52)).isoformat()
        return info, None

    monkeypatch.setattr(subscriptions, "fetch", fetch)
    p = browser()
    signin(p)
    expect(p.locator(".stats .stat")).to_have_count(4)
    expect(p.locator(".sub-overview")).to_have_count(0)
    p.goto("/subscriptions")
    for i in (1, 2):
        p.click('[data-act=subscription][data-id=""]')
        p.fill("[name=name]", f"订阅{i}" * 10)
        p.fill("[name=url]", f"https://example.org/{i}")
        submit(p)
        expect(p.locator(".subscriptions tbody tr")).to_have_count(i)
    p.goto("/dashboard")
    expect(p.locator(".sub-overview tbody tr")).to_have_count(2)
    p.click("[data-act=reload]")
    assert not calls
    phone = browser(390)
    signin(phone)
    for page in (p, phone):
        expect(page.locator(".stats .stat")).to_have_count(4)
        expect(page.locator(".sub-overview th")).to_have_count(4)
        assert "管理路由" not in page.inner_text("#page")
        assert "管理订阅" not in page.inner_text("#page")
    phone.tap("[data-act=refreshAll]")
    expect(phone.locator(".sub-overview button.primary")).to_be_disabled()
    expect(phone.locator("#toast")).to_contain_text("成功 1 个，失败 1 个")
    first = phone.locator(".sub-overview tbody tr").first
    expect(first).to_contain_text("20 / 100 B")
    expect(first).to_contain_text("还有 2 天")
    expect(first.locator("progress.warn")).to_have_attribute("value", "20")
    phone.tap("[data-act=refreshSub]")
    expect(phone.locator(".sub-overview progress")).to_have_count(2)
    expect(phone.locator(".sub-overview tbody tr").last).to_contain_text("到期未知")
    assert len(calls) == 3
    p.reload()
    expect(p.locator(".sub-overview progress")).to_have_count(2)
    for width in [900, 681, 680, 390, 360, 320]:
        phone.set_viewport_size({"width": width, "height": 844})
        assert phone.evaluate("document.body.scrollWidth <= innerWidth")
        assert phone.locator(".sub-overview .table").evaluate(
            "el => el.scrollWidth <= el.clientWidth"
        )


def test_mobile_dashboard_long_exit(browser):
    p = browser(390)
    signin(p)

    def snapshot(route):
        response = route.fetch()
        data = response.json()
        data["routes"] = [
            dict(
                inbound=dict(id=i, name="入口", port=7890 + i, protocol="mixed"),
                listening=True,
                outbound=dict(id=1, name="出口", type="AUTO"),
                exit=dict(state="selected", name=name, source_name="来源", current_node_id=i),
            )
            for i, name in enumerate(["东京 01", "东京-日本-高速线路-" * 8], 1)
        ]
        route.fulfill(response=response, json=data)

    p.route("**/api/dashboard", snapshot)
    p.reload()
    cells = p.locator(".overview:not(.sub-overview) tbody td:nth-child(3)")
    expect(cells).to_have_count(2)
    expect(cells.last.locator("small")).to_have_text("来源 · #2")
    assert cells.last.evaluate("el => el.scrollWidth > el.clientWidth")
    assert cells.first.evaluate("el => el.clientHeight") == cells.last.evaluate(
        "el => el.clientHeight"
    )
    expect(cells.last).to_have_css("overflow", "hidden")
    expect(cells.last).to_have_css("text-overflow", "clip")
    p.set_viewport_size({"width": 901, "height": 960})
    expect(p.locator(".overview tbody tr").last.locator("td:nth-child(5)")).to_have_css(
        "white-space", "normal"
    )


def test_dashboard_quota_boundaries(browser):
    from datetime import UTC, datetime, timedelta

    p = browser(390)
    signin(p)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    p.clock.set_fixed_time(now)

    def snapshot(route):
        response = route.fetch()
        data = response.json()
        cases = [
            (20, 100, 120),
            (10, 100, 24),
            (9, 100, 1),
            (-1, 100, 0),
            (0, 0, 0.5),
            (None, 100, 121),
        ]
        data["subscriptions"] = [
            dict(
                id=i,
                name=f"来源{i}",
                upload=0,
                download=total - left if left is not None else None,
                total=total,
                expire=(now + timedelta(hours=hours)).isoformat(),
                refreshed_at=now.isoformat(),
            )
            for i, (left, total, hours) in enumerate(cases)
        ]
        route.fulfill(response=response, json=data)

    p.route("**/api/dashboard", snapshot)
    p.reload()
    rows = p.locator(".sub-overview tbody tr")
    expect(rows).to_have_count(6)
    for i, label in enumerate(
        ["还有 5 天", "还有 1 天", "还有 1 小时", "已过期", "即将到期", "还有 5 天"]
    ):
        expect(rows.nth(i).locator(".tag")).to_have_text(label)
    expect(rows.nth(0).locator(".tag.warn")).to_have_count(1)
    expect(rows.nth(5).locator(".tag.ok")).to_have_count(1)
    for i, tone in enumerate(["warn", "warn", "bad", "bad"]):
        expect(rows.nth(i).locator("progress." + tone)).to_have_count(1)
    expect(rows.nth(3).locator("progress")).to_have_attribute("value", "0")
    expect(rows.nth(4).locator("progress")).to_have_count(0)
    expect(rows.nth(5)).to_contain_text("未知")


def test_subscription_note(browser):
    p = browser()
    signin(p)
    p.goto("/subscriptions")
    p.click('[data-act=subscription][data-id=""]')
    field = p.locator("[name=note]")
    expect(field).to_have_count(0)
    p.fill("[name=name]", "示例订阅")
    p.fill("[name=url]", "https://example.org")
    submit(p)
    edit = p.locator('[data-act=subscription][data-id="1"]')
    edit.click()
    expect(field).to_have_value("")
    note = "测试备注\n</textarea><b>文本</b>"
    field.fill(note)
    submit(p)
    expect(p.locator("#page")).not_to_contain_text("测试备注")
    p.route("**/api/subscriptions/1", lambda route: route.abort(), times=1)
    edit.click()
    expect(p.locator("#toast")).to_contain_text("网络请求失败")
    expect(p.locator("dialog")).not_to_be_visible()
    edit.click()
    expect(field).to_have_value(note)
    field.fill("")
    submit(p)
    edit.click()
    expect(field).to_have_value("")


def test_reset_cycle(browser):
    p = browser()
    signin(p)
    p.goto("/subscriptions")
    p.click('[data-act=subscription][data-id=""]')
    cycle = p.locator("[name=reset_cycle_months]")
    expect(cycle.locator("option")).to_have_text(
        ["未设置", "1 个月", "3 个月", "6 个月", "12 个月"]
    )
    expect(cycle).to_have_value("")
    p.fill("[name=name]", "季度订阅")
    p.fill("[name=url]", "https://example.org")
    cycle.select_option("3")
    submit(p)
    expect(p.locator(".subscriptions tbody")).to_contain_text("重置时间未知")

    def snapshot(route):
        response = route.fetch()
        data = response.json()
        data["subscriptions"][0]["expire"] = "2027-12-15T12:00:00"
        route.fulfill(response=response, json=data)

    for page in (p, browser(390)):
        if page != p:
            signin(page)
        page.route("**/api/dashboard", snapshot)
        page.clock.set_fixed_time("2026-08-10T23:59:00")
        page.goto("/dashboard")
        expect(page.locator(".sub-overview")).to_contain_text("36 天后重置 · 09/15")
    p.goto("/subscriptions")
    row = p.locator(".subscriptions tbody")
    expect(row).to_contain_text("36 天后重置 · 09/15")
    p.click('[data-act=subscription][data-id="1"]')
    expect(cycle).to_have_value("3")
    cycle.select_option("")
    submit(p)
    expect(row).not_to_contain_text("重置")
    p.goto("/dashboard")
    expect(p.locator(".sub-overview tbody")).to_contain_text("季度订阅")
    expect(p.locator(".sub-overview tbody")).not_to_contain_text("重置")


def test_reset_calendar(browser):
    p = browser()
    signin(p)
    cases = [
        (1, "2027-03-31", "2027-02-27", "明天重置 · 02/28"),
        (1, "2028-05-31", "2028-02-29", "今日重置"),
        (1, "2028-05-31", "2028-03-01", "30 天后重置 · 03/31"),
        (6, "2027-12-15", "2026-12-16", "181 天后重置 · 06/15"),
        (12, "2027-12-15", "2026-12-16", "到期前无重置"),
        (1, "2026-12-15", "2026-12-16", ""),
        (None, "2027-12-15", "2026-12-16", ""),
    ]
    for months, end, today, expected in cases:
        result = p.evaluate(
            """async ([cycle, end, today]) => {
              const { resetHint } = await import('/static/js/subscriptions.js')
              return resetHint({reset_cycle_months: cycle, expire: end + 'T12:00:00'},
                               new Date(today + 'T23:59:59'))
            }""",
            [months, end, today],
        )
        assert result == (f"<small>{expected}</small>" if expected else "")
