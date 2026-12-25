from pathlib import Path
import threading, http.server, functools
from playwright.sync_api import sync_playwright


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


httpd = http.server.ThreadingHTTPServer(
    ("127.0.0.1", 0), functools.partial(Handler, directory=str(Path(__file__).parent))
)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
with sync_playwright() as pw:
    b = pw.chromium.launch()
    p = b.new_page(viewport={"width": 1440, "height": 960})
    p.set_default_timeout(2500)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("console", lambda m: print(m.text) if m.type == "error" else None)
    p.goto("http://127.0.0.1:%d/" % httpd.server_port)

    def act(a, i=None):
        sel = '[data-act="%s"]' % a
        if i is not None:
            sel += '[data-id="%s"]' % i
        p.locator(sel).first.click()

    def go(k):
        p.locator('nav a[href="#' + k + '"]').click()
        p.wait_for_timeout(60)

    def fill(k, v):
        p.locator('dialog [name="' + k + '"]').fill(v)

    def submit():
        p.locator("dialog footer button:not([type])").click()
        p.wait_for_selector("dialog form[inert]", state="detached")

    def data():
        return p.evaluate("JSON.parse(localStorage.getItem('proxyhub.demo.v1'))")

    def scene(s):
        act("demo")
        p.select_option("dialog select", s)
        submit()
        p.wait_for_timeout(100)

    def wait():
        p.wait_for_timeout(850)

    try:
        for width in [390, 1440]:
            p.set_viewport_size({"width": width, "height": 960})
            for route in "dashboard subscriptions nodes inbounds outbounds routes logs settings health account core".split():
                p.evaluate("r=>location.hash=r", route)
                p.wait_for_timeout(100)
                assert p.evaluate("document.documentElement.scrollWidth") <= width, (
                    route
                )
                if route == "dashboard":
                    text = p.inner_text("#page")
                    assert "路由概览" in text and "最近事件" not in text
                    assert p.locator(
                        ".compact-route" if width < 900 else "tbody tr"
                    ).count() == len(data()["ins"])
                    assert "未绑定" in text and "直连" in text
        labels = p.locator("nav a").all_text_contents()
        assert len(labels) == 8
        go("dashboard")
        p.set_viewport_size({"width": 390, "height": 844})
        p.wait_for_selector("nav a:nth-child(5)", state="detached")
        assert p.locator("nav a").all_text_contents() == [
            labels[0],
            labels[4],
            *labels[-2:],
        ]
        p.click('.compact-route[data-id="3"]')
        p.wait_for_selector("#out-3[aria-expanded=true]")
        assert not p.locator("#out-1, [data-act=removeOut], [data-act=output]").count()
        act("switch", "3-7")
        submit()
        assert data()["outs"][2]["current"] == 7
        act("toggleOutput", 2)
        act("down", "2-1")
        assert data()["outs"][1]["pool"][1] == 1
        p.set_viewport_size({"width": 1440, "height": 960})
        p.wait_for_selector("nav a:nth-child(8)")
        assert p.inner_text("nav .active") == "出站"
        assert p.locator("#out-3").get_attribute("aria-expanded") == "true"
        scene("empty")
        go("settings")
        p.click('a[href="#core"]')
        act("version")
        submit()
        assert data()["version"]
        go("subscriptions")
        act("subscription")
        fill("name", "演示订阅")
        fill("url", "https://example.org/secret-demo")
        submit()
        assert len(data()["subs"]) == 1 and "secret-demo" not in str(data())
        act("sync")
        act("close")
        assert len(data()["nodes"]) == 16
        go("nodes")
        act("custom")
        act("validate")
        submit()
        assert len(data()["nodes"]) == 17
        assert not p.locator("#nodeList input[type=checkbox]").count()
        act("fold", 0)
        act("testGroup", 0)
        wait()
        assert not p.locator("#group-0").is_visible()
        assert all(
            (n.get("via") == "人工") == (n["source"] == 0) for n in data()["nodes"]
        )
        act("testAll")
        p.wait_for_function(
            "JSON.parse(localStorage.getItem('proxyhub.demo.v1')).nodes.every(n => n.via === '人工')",
            timeout=5000,
        )
        go("outbounds")
        act("output")
        fill("name", "测试出站")
        act("join")
        act("join")
        assert not p.locator("dialog [data-act=up]").count()
        submit()
        o = data()["outs"][-1]
        assert len(o["pool"]) == 2
        go("inbounds")
        act("input")
        fill("name", "测试入口")
        fill("port", "7890")
        assert not p.locator("dialog [name=out], dialog [name=host]").count()
        fill("port", "8080")
        submit()
        assert "Web" in p.inner_text("#error")
        fill("port", "7890")
        assert p.locator("dialog [name=type] option").all_text_contents() == [
            "Mixed",
            "HTTP",
            "SOCKS5",
            "Shadowsocks",
            "VMess",
        ]
        p.select_option("dialog [name=type]", "VMess")
        assert not p.locator("dialog textarea").count()
        fill("uuid", "invalid")
        submit()
        assert "UUID" in p.inner_text("#error")
        act("generateUUID")
        uuid = p.input_value("dialog [name=uuid]")
        assert len(uuid) == 36
        fill("alterId", "64")
        p.select_option("dialog [name=network]", "ws")
        fill("wsPath", "missing-slash")
        submit()
        assert "WS Path" in p.inner_text("#error")
        fill("wsPath", "/demo/")
        submit()
        entry = data()["ins"][0]
        assert entry["config"] == {"network": "ws", "wsPath": "/demo/", "alterId": 64}
        assert uuid not in str(data())
        assert entry["host"] == "0.0.0.0"
        act("input")
        fill("name", "重复端口")
        fill("port", "7890")
        submit()
        assert "端口已被其他入站使用" in p.inner_text("#error")
        act("close")
        assert entry["type"] == "VMess" and not entry["out"]
        go("routes")
        act("bind")
        p.select_option("dialog [name=out]", str(o["id"]))
        submit()
        go("inbounds")
        act("input", entry["id"])
        assert not p.locator("dialog [name=out], dialog [name=host]").count()
        assert p.input_value("dialog [name=wsPath]") == "/demo/"
        assert p.input_value("dialog [name=alterId]") == "64"
        p.select_option("dialog [name=type]", "Shadowsocks")
        assert p.input_value("dialog [name=cipher]") == "aes-256-gcm"
        fill("password", "sample-secret")
        fill("port", "666")
        submit()
        assert "sample-secret" not in str(data())
        assert data()["ins"][0]["config"]["cipher"] == "aes-256-gcm"
        assert data()["ins"][0]["type"] == "Shadowsocks"
        assert data()["ins"][0]["out"] == o["id"]
        act("input", entry["id"])
        for proto, port in [("HTTP", "1081"), ("SOCKS5", "1080")]:
            p.select_option("dialog [name=type]", proto)
            fill("port", port)
            submit()
            assert not data()["ins"][0]["auth"]
            act("input", entry["id"])
        p.select_option("dialog [name=type]", "Mixed")
        p.select_option("dialog [name=mode]", "设置认证")
        fill("username", "demo")
        fill("password", "demo-only")
        p.uncheck("dialog [name=udp]")
        submit()
        assert data()["outs"][-1]["current"] == o["def"]
        go("routes")
        act("openOutput")
        p.wait_for_selector(".expanded-row")
        assert p.locator(".expanded-row tbody tr").count() == len(o["pool"])
        act("up")
        reordered = data()["outs"][-1]
        assert reordered["pool"] == o["pool"][::-1]
        assert reordered["current"] == reordered["def"] == o["def"]
        p.reload()
        assert p.locator(".expanded-row tbody tr").count() == len(o["pool"])
        act("output", o["id"])
        assert not p.locator("dialog [data-act=up],dialog [name=type]").count()
        act("close")
        act("toggleOutput", o["id"])
        assert not p.locator(".expanded-row").count()
        act("poolTest", o["id"])
        assert p.locator(".expanded-row tbody tr").count() == len(o["pool"])
        act("switch")
        submit()
        assert data()["outs"][-1]["current"] != o["def"]
        go("subscriptions")
        act("removeSub")
        submit()
        assert "无法删除" in p.inner_text("#error")
        act("close")
        go("dashboard")
        act("service", "停止服务")
        submit()
        assert "已停止" in p.inner_text("tbody")
        assert not data()["service"] and not data()["outs"][-1]["current"]
        go("nodes")
        act("probe", data()["nodes"][0]["id"])
        wait()
        assert data()["nodes"][0]["via"] == "人工"
        go("routes")
        act("unbind")
        submit()
        go("outbounds")
        act("removeOut")
        submit()
        go("subscriptions")
        act("removeSub")
        submit()
        p.reload()
        assert len(data()["nodes"]) == 1 and not data()["subs"]
        scene("fault")
        assert all(s in p.inner_text("tbody") for s in ["启动失败", "未知", "未监听"])
        act("service", "断开全部连接")
        submit()
        assert "部分失败" in data()["logs"][0]["msg"]
        act("service", "Restart All")
        submit()
        assert not any(o.get("down") for o in data()["outs"])
        scene("large")
        assert len(data()["nodes"]) == 200
        go("nodes")
        assert p.locator(".node-group").count() == 5
        assert p.locator("#nodeList tbody tr").count() == 200
        act("fold", 1)
        p.reload()
        assert p.locator("#group-1").is_hidden()
        assert p.locator("#group-0").is_visible()
        p.fill("#query", "香港")
        assert p.locator("#group-1").is_visible()
        p.fill("#query", "")
        assert p.locator("#group-1").is_hidden()
        act("foldAll")
        p.reload()
        assert not p.locator("#nodeList tbody tr").count()
        act("foldAll")
        p.fill("#query", "香港")
        act("testGroup", 1)
        assert "65 个" in p.inner_text("#toast")
        scene("normal")
        go("settings")
        p.click('a[href="#health"]')
        p.fill("[name=threshold]", "1")
        p.click("#health button.primary")
        go("nodes")
        act("detail", 1)
        act("fail")
        p.wait_for_timeout(6200)
        assert data()["outs"][1]["current"] != 1
        act("detail", 1)
        act("recover")
        p.wait_for_timeout(6100)
        assert data()["outs"][1]["current"] == 1
        go("settings")
        p.click('a[href="#account"]')
        act("account")
        fill("current", "tianhe")
        fill("next", "demo")
        fill("again", "demo")
        submit()
        p.fill(".login [name=password]", "demo")
        p.click(".login button")
        p.wait_for_selector(".hero")
        print("OK", errors)
        assert not errors
    except:
        print("errors", errors, p.locator("body").inner_text()[-420:])
        raise
    b.close()
