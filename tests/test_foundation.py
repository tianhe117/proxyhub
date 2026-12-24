import json
import sqlite3
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.storage import DB, database, initialize

api = "/api/v1"
login = {"username": "admin", "password": "tianhe"}


@pytest.fixture
def client(tmp_path):
    with (
        initialize(tmp_path) as config,
        TestClient(
            create_app(tmp_path, config), headers={"origin": "http://testserver"}
        ) as c,
    ):
        yield c


def signin(c):
    result = c.post(api + "/session", json=login)
    assert result.status_code == 200
    assert "httponly" in result.headers["set-cookie"].lower()
    c.headers["x-csrf-token"] = result.json()["csrf_token"]


def test_account(client, tmp_path):
    c = client
    assert c.get(api + "/settings").status_code == 401
    assert c.get("/", follow_redirects=False).status_code == 307
    assert (
        c.post(
            api + "/session", json=login, headers={"origin": "https://example.org"}
        ).status_code
        == 403
    )
    signin(c)
    assert "password" not in c.get(api + "/settings").text
    assert (
        c.delete(api + "/session", headers={"x-csrf-token": "wrong"}).status_code == 403
    )
    secret = "TEST-private-secret"
    assert (
        c.patch(
            api + "/account", json={"current_password": secret, "new_password": secret}
        ).status_code
        == 403
    )
    assert (
        c.patch(
            api + "/account",
            json={"current_password": "tianhe", "new_password": secret},
        ).status_code
        == 204
    )
    assert c.get(api + "/session").status_code == 401
    assert c.post(api + "/session", json=login).status_code == 401
    for path in [tmp_path / "settings.json", tmp_path / "logs/app.log"]:
        assert secret not in path.read_text() and "tianhe" not in path.read_text()


def test_settings(client, tmp_path):
    signin(client)
    path = tmp_path / "settings.json"
    before = path.read_bytes()
    for data in [
        {"health": {"url": "http://invalid"}},
        {"health": {"interval_s": 9}},
        {"health": {"interval_s": 3601}},
        {"health": {"timeout_s": 31}},
        {"health": {"expected_status": 600}},
        {"health": {"url": "https:bad"}},
        {"web": {}},
        {"supervisor": {"interval_s": 0}},
        {"health": {"check_when_idle": 1}},
    ]:
        assert client.patch(api + "/settings", json=data).status_code == 422
    assert path.read_bytes() == before
    data = {"health": {"interval_s": 90}}
    with patch("pathlib.Path.replace", side_effect=PermissionError):
        assert client.patch(api + "/settings", json=data).status_code == 500
    assert path.read_bytes() == before
    assert client.get(api + "/settings").json()["health"]["interval_s"] == 60
    assert client.patch(api + "/settings", json=data).status_code == 200
    assert json.loads(path.read_text())["health"]["interval_s"] == 90
    assert client.delete(api + "/session").status_code == 204
    assert client.get(api + "/events").status_code == 401


def test_init(tmp_path):
    with initialize(tmp_path) as config:
        assert config.web.port == 8080 and config.web.listen == "0.0.0.0"
        with pytest.raises(ValueError, match="其他实例"), initialize(tmp_path):
            pass
        with database(tmp_path) as db:
            assert db.execute("pragma foreign_keys").fetchone() == (1,)
            assert db.execute("pragma user_version").fetchone() == (1,)
            db.execute(
                "insert into inbound values(1,'i','mixed','127.0.0.1',8081,'{}')"
            )
            for sql in [
                "insert into route default values",
                "insert into route(inbound_id) values(1)",
                "insert into route values(1,'outbound',9)",
            ]:
                with pytest.raises(sqlite3.IntegrityError):
                    db.execute(sql)
            db.execute("insert into route values(1,'direct',NULL)")
    path = tmp_path / "settings.json"
    (tmp_path / DB).unlink()
    path.write_text(config.model_dump_json(include={"auth"}))
    with initialize(tmp_path) as second:
        assert second == config and "web" in json.loads(path.read_text())
    for raw in [
        "{",
        "{}",
        config.model_dump_json()[:-1] + ',"unknown":1}',
        config.model_dump_json().replace("8080", "65536"),
    ]:
        path.write_text(raw)
        with pytest.raises(ValueError), initialize(tmp_path):
            pass
        assert path.read_text() == raw
    path.unlink()
    with pytest.raises(ValueError), initialize(tmp_path):
        pass
    assert not path.exists()


def test_static_access(client):
    for path in [
        "/login",
        "/js/api.js",
        "/js/login.js",
        "/css/style.css",
        "/icons/logo.svg",
    ]:
        assert client.get(path).status_code == 200
    for path in ["/", "/js/app.js", "/static/index.html", "/data/settings.json"]:
        assert client.get(path, follow_redirects=False).status_code == 307
    signin(client)
    assert client.get("/js/app.js").status_code == 200
    for path in ["/static/index.html", "/data/settings.json", "/css/%2e%2e/index.html"]:
        assert client.get(path).status_code == 404


def test_damaged_password_hash(tmp_path):
    with initialize(tmp_path) as config:
        config.auth.password_hash = config.auth.password_hash[:-1] + "!"
    path = tmp_path / "settings.json"
    path.write_text(config.model_dump_json())
    before = path.read_bytes()
    with pytest.raises(ValueError, match="auth.password_hash"), initialize(tmp_path):
        pass
    assert path.read_bytes() == before
