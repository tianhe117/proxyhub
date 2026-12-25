# ProxyHub

个人代理管理工具。当前 A 批次提供登录、仪表盘、系统设置与账号管理。代理转发从 B 批次开始实现。详见[项目计划](spec/00-project-plan.md)。

## 从源码运行

Linux 下使用 Python 3.12，在仓库根目录执行以下命令。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
proxyhub --data-dir "$PWD/data"
```

浏览器打开 [本机控制台](http://localhost:8080)，首次使用 `admin` 和 `tianhe` 登录。默认监听所有 IPv4 接口，仅在可信网络使用，建议先在系统设置中修改密码。可在 `data/settings.json` 中修改监听地址和端口，重启服务生效。前端文件在 `static/`，修改后刷新浏览器即可。

## 验证

在已激活的虚拟环境中执行。浏览器测试使用临时数据目录和回环端口，需要本机能运行 Chromium。

```bash
pytest -q tests/test_foundation.py
playwright install chromium --only-shell
python tests/browser_smoke.py
```
