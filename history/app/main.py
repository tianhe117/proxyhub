import argparse
import os
import sqlite3
from pathlib import Path

import uvicorn

from .api import STATIC, create_app
from .storage import initialize


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        with initialize(args.data_dir) as config:
            if not (STATIC / "index.html").is_file():
                parser.error("缺少 static/index.html，请检查安装文件")
            uvicorn.run(
                create_app(args.data_dir, config),
                host=config.web.listen,
                port=config.web.port,
                access_log=False,
                proxy_headers=False,
            )
    except (OSError, ValueError, sqlite3.Error) as e:
        parser.error(str(e))
