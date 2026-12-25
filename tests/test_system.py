import secrets
import sqlite3

import pytest
from conftest import ORIGIN, login
from fastapi.testclient import TestClient

from app.main import application


def test_initialization(tmp_path):
    with application(tmp_path) as app:
        h = app.state.hub
        assert h.config.web.port == 8080 and h.config.web.host == "0.0.0.0"
        assert h.config.supervisor.interval == 15
        with pytest.raises(RuntimeError, match="目录正在使用"), application(tmp_path):
            pass
    path = tmp_path / "config.yaml"
    path.write_text("web: {port: 8888}")
    with application(tmp_path) as app:
        assert app.state.hub.config.web.port == 8888
        assert app.state.hub.config.supervisor.interval == 15
    for bad in ["web: {port: 0}", "web: {port: 2, port: 3}", "garbage", "web: {host: 'x y'}"]:
        path.write_text(bad)
        with pytest.raises(RuntimeError, match="config"), application(tmp_path):
            pass
        assert path.read_text() == bad


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM admin",
        "UPDATE admin SET password_hash='$argon2id$broken'",
        "UPDATE settings SET health='false'",
    ],
)
def test_damaged(tmp_path, sql):
    with application(tmp_path):
        pass
    path = tmp_path / "proxyhub.db"
    with sqlite3.connect(path) as db:
        db.execute(sql)
    db.close()
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match="损坏"), application(tmp_path):
        pass
    assert path.read_bytes() == before


def test_sessions(client, tmp_path):
    extra = TestClient(client.app)
    # Separate cookies, one ASGI event loop for the hub lock and its scheduler.
    extra.portal = client.portal
    assert extra.get("/dashboard", follow_redirects=False).headers["location"] == "/login"
    for path in ("logs/download", "session", "settings", "logs", "core"):
        assert extra.get("/api/" + path).status_code == 401
    invalid = secrets.token_hex()
    bad = dict(username="admin", password=invalid)
    assert extra.post("/api/login", json=bad).status_code == 403
    assert extra.post("/api/login", json=bad, headers=ORIGIN).status_code == 401
    login(extra)
    assert "httponly" in str(extra.cookies.jar._cookies).lower()
    assert extra.post("/api/logout", headers={"X-CSRF-Token": "x"}).status_code == 403
    assert extra.post("/api/logout", headers={"origin": "https://example.org"}).status_code == 403
    new = secrets.token_hex()
    body = dict(username="u", current_password=invalid, new_password=new, confirm_password=new)
    assert client.put("/api/account", json=body).status_code == 422
    body.update(current_password="tianhe")
    assert client.put("/api/account", json=body).json()["login_required"]
    for who in [client, extra]:
        assert who.get("/api/session").status_code == 401
    assert client.post("/api/login", json={"username": "u", "password": new}).status_code == 200
    logs = client.get("/api/logs/download").text
    assert new not in logs and invalid not in logs and "tianhe" not in logs
    assert new.encode() not in (tmp_path / "proxyhub.db").read_bytes()
    for f in tmp_path.rglob("*"):
        assert not f.stat().st_mode & 0o077
    client.headers["X-CSRF-Token"] = client.get("/api/session").json()["csrf_token"]
    assert client.post("/api/logout").is_success
    assert client.get("/api/session").status_code == 401


def test_settings_logs(client):
    old = client.get("/api/settings").json()["health"]
    for patch in [
        dict(timeout=31),
        dict(timeout=True),
        dict(url="http://example.org"),
        dict(current_interval=9),
        dict(standby_interval=3601),
        dict(ungrouped_interval=0),
        dict(failure_threshold=11),
        dict(expected_status=600),
        dict(max_concurrency=-1),
        dict(bogus=1),
    ]:
        assert client.put("/api/settings/health", json=old | patch).status_code == 422
        assert client.get("/api/settings").json()["health"] == old
    assert client.put("/api/settings/health", json={}).status_code == 422
    new = old | dict(timeout=1)
    assert client.put("/api/settings/health", json=new).json()["health"] == new
    assert client.put("/api/settings/health", json=old).status_code == 409
    logs = client.get("/api/logs?limit=2").json()
    assert logs["items"][0]["id"] > logs["next_before_id"]
    assert client.get("/api/logs?type=system&q=检测").json()["total"] == 1
    assert len(client.get("/api/logs/download").text.splitlines()) == logs["total"]


def test_no_core(client):
    assert (
        client.post(
            "/api/nodes", json={"yaml": "{name: A, type: socks5, server: localhost, port: 1070}"}
        ).status_code
        == 503
    )
    assert client.post("/api/checks", json={"scope": "all"}).status_code == 503
    assert client.get("/api/dashboard").json()["service_state"] == "no_core"
    assert client.post("/api/outbounds", json={"name": "M"}).status_code == 201


def test_missing_database(tmp_path):
    with application(tmp_path):
        pass
    path = tmp_path / "proxyhub.db"
    path.rename(tmp_path / "backup")
    with pytest.raises(RuntimeError, match="缺少数据库"), application(tmp_path):
        pass
    assert not path.exists()
