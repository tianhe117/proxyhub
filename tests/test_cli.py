"""Exercise the installed entry point with real HTTP and an independent directory."""

import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

from app.runtime.ports import available


def test_cli(core, tmp_path):
    command = [str(Path(sys.executable).with_name("proxyhub")), "--data-dir", str(tmp_path)]
    with httpx.Client(base_url="http://127.0.0.1:8080", trust_env=False, timeout=3) as c:
        for attempt in range(3):
            proc = subprocess.Popen(
                command, cwd=tmp_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            try:
                for _ in range(120):
                    try:
                        if c.get("/login").is_success:
                            break
                    except httpx.HTTPError:
                        pass
                    assert proc.poll() is None
                    time.sleep(0.05)
                else:
                    raise TimeoutError
                assert c.get("/static/js/app.js").is_success
                assert c.get("/api/session").status_code == 401
                c.headers["origin"] = "http://127.0.0.1:8080"
                login = c.post("/api/login", json=dict(username="admin", password="tianhe"))
                c.headers["X-CSRF-Token"] = login.json()["csrf_token"]
                if not attempt:
                    assert (
                        subprocess.run(
                            command, cwd=tmp_path, capture_output=True, timeout=8
                        ).returncode
                        != 0
                    )
                    node = "name: local\ntype: socks5\nserver: 127.0.0.1\nport: 18901"
                    assert c.post("/api/nodes", json={"yaml": node}).is_success
                    item = c.post("/api/inbounds", json=dict(name="entry", port=7890))
                    assert item.status_code == 201
                    c.headers["If-Match"] = item.headers["etag"]
                    assert c.put("/api/routes/1", json={"outbound_id": 1}).is_success
                dashboard = c.get("/api/dashboard").json()
                assert dashboard["routes"][0]["listening"]
                with httpx.Client(proxy="http://127.0.0.1:7890", trust_env=False) as proxy:
                    assert "ProxyHub" in proxy.get("http://127.0.0.1:8080/login").text

                def confirmed(path):
                    token = c.post("/api/impact", json=dict(path=path, method="POST")).json()[
                        "confirmation"
                    ]
                    return c.post("/api" + path, headers={"X-Confirmation": token}, json={})

                if attempt == 1:
                    job = confirmed("/service/stop").json()["task_id"]
                    for _ in range(80):
                        result = c.get("/api/tasks/" + job).json()["result"]
                        if result:
                            break
                        time.sleep(0.05)
                    assert result and result["gateways"] == 0
                if attempt < 2:
                    assert c.get("/api/settings").json()["can_exit"]
                    r = confirmed("/system/exit")
                    assert r.status_code == 202 and r.json() == dict(status="exiting")
                    assert proc.wait(timeout=10) == 0
                    assert available("127.0.0.1", 10000)
                    logs = (tmp_path / "logs/events.0.log").read_text()
                    assert (
                        logs.rindex("管理员确认退出程序")
                        < logs.rindex("Provider self 已停止")
                        < logs.rindex("管理服务已退出")
                    )
                    assert logs.rindex("Gateway #1 已停止") < logs.rindex("Provider self 已停止")
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
            assert available("0.0.0.0", 7890) and available("0.0.0.0", 8080)
            assert not list(tmp_path.glob("runtime/*/*/process.json"))
