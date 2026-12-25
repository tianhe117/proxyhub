import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_foundation import api, signin

from app.api import create_app
from app.storage import initialize


@pytest.fixture
def gateway(tmp_path):
    binary = os.getenv("MIHOMO")
    if not binary:
        pytest.skip("set MIHOMO for integration tests")
    with initialize(tmp_path) as config:
        (tmp_path / "bin/mihomo").symlink_to(Path(binary).resolve())
        with TestClient(
            create_app(tmp_path, config), headers={"origin": "http://testserver"}
        ) as client:
            signin(client)
            client.base_url = "http://testserver" + api + "/"
            yield client
