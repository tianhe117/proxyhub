# ProxyHub 0.2.0 · 第一轮 A～C

正式入口在根目录。支持账号、设置、日志、五类入站、DIRECT、路由、服务开关、自建节点、人工检测、MANUAL 和手机排序切换。订阅页仅保留导航。定时检测、AUTO、断开全部连接、Restart All、自动拉起、内核安装升级及 Compose 尚未交付。当前只使用预装的 Linux amd64 Mihomo。

## 在当前工作区启动

本次已准备本地 .venv 和 data/bin/mihomo，均不纳入 Git。用项目所有者账号在仓库根目录运行。

```sh
.venv/bin/proxyhub --data-dir "$PWD/data"
```

打开 [本机管理台](http://127.0.0.1:8080/)。首次账号见 [01 AUTH-01](spec/01-system-requirements.md#73-认证与日志)。默认 Web 在所有接口监听 8080，仅在可信网络开放，先在设置中修改账号。手机可用同一网络内主机的可达地址。虚拟机或 WSL 的外部可达性取决于宿主机端口转发和防火墙。也可直接用桌面浏览器的 390×844 触控模拟。

Ctrl+C 退出整个应用。页面上的停止服务仅关闭代理入站。再次启动应用会自动开启服务并按保存的绑定恢复监听。需要改 Web 端口时先退出，编辑 data/config.yaml 的 web.port 后重新启动。不要用其他程序同时打开这个数据目录。

## 独立验试

1. **基础管理**　设置中核对 Web 监听、守护间隔和 Mihomo 版本。另开无痕窗口登录，修改账号并回到旧窗口刷新，两处均应重新登录。修改检测超时并保存，再填入默认值但不保存，刷新核对旧值。日志筛选后下载应仍包含其他类型。
2. **直连**　桌面新建 Mixed 7890、7891。未绑定时均不监听。将 7890 绑定 DIRECT，在仪表盘确认监听。先用下方两条命令经同一端口访问自己控制的目标，应收到目标响应。使用未配置认证的示例时仅在隔离网络内测试，实际局域网使用请设置入站认证。
3. **自建**　在节点页逐个粘贴两个可独立使用的远程代理节点，每次仅单个 YAML 映射，校验并保存。不要粘贴整份订阅或分享链接。点击检测整组，检查时间、状态码错误或延时。测试地址、超时、期望码和最大并发对人工检测生效，另四项为后续调度保存。
4. **共享与切换**　桌面新建 MANUAL，按顺序加入两个可区分出口的节点并指定默认。将两个入站都绑到该出站。手机从仪表盘点路由进入展开列表，先上移，再取消一次切换，桌面刷新核对默认和当前均未变化。重新切换，确认框应列出两个入站。核对两条旧连接中断、新请求走第二个出口。建议另建一个共用首节点的对照出站，绑定第三个入站验证其长连接保持。
5. **空池与停服**　编辑出站，移除全部成员，核对两个绑定仍在且不监听。尝试删除出站应提示引用。补回成员后恢复监听。停止服务后应仍能检测，手机只能设默认。启动服务后按新默认转发。解绑后入站保留并停止监听。
6. **异常**　重复端口、Web 端口或非法 YAML 应拒绝保存并保留输入。运行中切换确认前在另一窗口调整成员，原确认应提示过期。发生控制异常时刷新查看实际结果。内核进程异常退出时检查日志与端口，处理原因后退出再启动应用。

```sh
# TARGET 使用可从选定出口访问并能验证响应的完整目标 URL
curl --noproxy '' --proxy http://127.0.0.1:7890 "$TARGET"
curl --noproxy '' --proxy socks5h://127.0.0.1:7890 "$TARGET"
```

无真实节点也可执行下方自动验收。真实 Mihomo 使用临时 SOCKS5 测试端和 HTTPS 证书，以目标响应标记 A、B 核实出口，不访问外网。

## 其他环境从源码安装

Linux amd64、Python 3.12+、venv、pip。准备只供服务账号使用的独立目录，避免复制 history/data。没有内核可先登录和维护基础配置。内核获取和校验见 [04 §3.1](spec/04-mihomo-verification.md#31-复现)，本轮目标为 v1.19.36。将已验证的可执行文件路径放在 MIHOMO 环境变量中。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
install -d -m 700 data data/bin
install -m 700 "$MIHOMO" data/bin/mihomo
.venv/bin/proxyhub --data-dir "$PWD/data"
```

## 自动回归

仅首次需要安装测试依赖。需要 iproute2、util-linux、OpenSSL、Chromium 及其系统依赖、中文字体和可用的用户与网络命名空间。不要在宿主网络直接执行通配监听测试。

```sh
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/python -m playwright install chromium --only-shell
```

本次工作区已装好测试包和浏览器。当前机器在临时目录提供 Chromium 动态库，可在运行下一段前执行 `export LD_LIBRARY_PATH=/tmp/ph-dev/deps/usr/lib/x86_64-linux-gnu FONTCONFIG_FILE=/tmp/ph-fonts.conf`。其他机器有正常系统依赖时跳过此设置。

```sh
unshare -Urn sh -ec '
  ip link set lo up
  export MIHOMO="$PWD/data/bin/mihomo" WEB_TEST=1
  .venv/bin/python -m pytest -q
'
.venv/bin/ruff check app tests/*.py
```

自动测试只读上述内核文件，每项使用新临时目录和临时进程。未设置 MIHOMO 或 WEB_TEST 时相应集成用例会跳过。结果与限制见 [A](spec/records/A.md)、[B](spec/records/B.md)、[C](spec/records/C.md)。[04 的已知风险](spec/04-mihomo-verification.md#36-udp-遗留项) 仍适用。内部端口不发布，避免其他本机服务占用它们。
