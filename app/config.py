import fcntl
from contextlib import contextmanager
from pathlib import Path

import yaml

from .models import Config


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value) or not all(isinstance(k, str) for k in result):
            raise ValueError
        return result


@contextmanager
def directory(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "proxyhub.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("数据目录正在使用") from None
        root.chmod(0o700)
        (root / "proxyhub.lock").chmod(0o600)
        for folder in ["bin", "logs", "runtime"]:
            (root / folder).mkdir(mode=0o700, exist_ok=True)
        path = root / "config.yaml"
        if not path.exists():
            path.touch(mode=0o600, exist_ok=False)
            path.write_text(yaml.safe_dump(Config().model_dump()))
        try:
            config = Config.model_validate(yaml.load(path.read_text(), Loader=UniqueLoader))
        except Exception:
            raise RuntimeError("config.yaml 无效，请检查字段、Web 地址、端口和守护间隔") from None
        path.chmod(0o600)
        yield config
