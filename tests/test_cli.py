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
        for attempt in range(2):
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
                    item = c.post("/api/inbounds", json=dict(name="entry", port=7890))
                    assert item.status_code == 201
                    c.headers["If-Match"] = item.headers["etag"]
                    assert c.put("/api/routes/1", json={"outbound_id": 1}).is_success
                dashboard = c.get("/api/dashboard").json()
                assert dashboard["routes"][0]["listening"]
                with httpx.Client(proxy="http://127.0.0.1:7890", trust_env=False) as proxy:
                    assert "ProxyHub" in proxy.get("http://127.0.0.1:8080/login").text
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
