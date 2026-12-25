# 12 部署与运维

本章定义 V1.0 的发布包结构、安装步骤及验收方法。当前仓库已实现 A 批次，完整应用、镜像和 wheel 尚未交付。以下命令面向完成实现后的发布包，尚未在两种环境中完成部署验收。单独复现内核能力请使用[02 第 2 节](02-mihomo-verification.md)。

## 1. 部署选择与发布约定

| 项目 | Docker Compose | Ubuntu 虚拟环境 |
|---|---|---|
| 主机 | Linux amd64，Docker Engine 和 Compose v2 | Ubuntu 20.04 及以上 amd64，Python 3.12 和 venv |
| 运行方式 | 一个应用容器，Linux 主机网络 | 普通服务账号运行单个 Web 进程 |
| 数据路径 | 宿主机 `./data` 挂载到容器 `/data` | `$PWD/data` |
| 管理地址 | 默认所有 IPv4 接口的 8080 端口 | 相同 |
| 应用入口 | 镜像内执行 `proxyhub --data-dir /data` | 虚拟环境的 `proxyhub --data-dir <绝对路径>` |

计划发布目录包含 `compose.yaml`、`proxyhub-image.tar`、`wheelhouse/`、`requirements.lock` 和 `SHA256SUMS`。镜像归档包含 `proxyhub:1.0` 标签。锁文件包括应用和全部依赖的精确版本及哈希，wheelhouse 提供对应的 Python 3.12 amd64 兼容包。

发布时将 `app/`（含 `schema.sql`）与根目录的 `static/` 一同打入 wheel 和镜像。打包配置显式包含静态资源子目录，安装后保持 `app/` 与 `static/` 同级。运行数据 `data/` 不随包分发。FastAPI 同时提供页面与 API，无需 Node.js、npm、前端构建步骤或独立静态服务器。代理内核从管理页面安装。

两种方式任选一种。不得同时操作同一数据目录。部署前确认宿主机时间正确、证书信任可用、数据目录可写且允许执行内核文件。管理端口仅对可信设备开放，首次登录后及时修改默认密码。内核控制端口只在本机使用，不发布到局域网。

## 2. Docker Compose

从已核实来源取得发行包并解压。在发布目录用普通部署账号执行，数据目录属主须与容器运行用户一致。发布包中的 Compose 文件应符合以下结构。归档内镜像的默认命令为 `proxyhub --data-dir /data`。

```yaml
services:
  proxyhub:
    image: proxyhub:1.0
    network_mode: host
    user: "${PH_UID}:${PH_GID}"
    init: true
    volumes:
      - ./data:/data
    stop_grace_period: 30s
```

```bash
set -eu
sha256sum -c SHA256SUMS
docker compose version
docker load -i proxyhub-image.tar
install -d -m 700 data
export PH_UID="$(id -u)" PH_GID="$(id -g)"
docker compose config --quiet
docker compose up -d
docker compose ps
docker compose logs --tail 60 proxyhub
```

新终端执行 Compose 命令前同样导出两个用户变量。主机网络直接使用宿主机端口，无需维护端口发布列表。容器中的 127.0.0.1 与宿主机共享网络命名空间。不要同时启动虚拟环境实例。停止容器用 `docker compose stop`，重新启动用 `docker compose up -d`，检查挂载目录仍指向原数据。

## 3. Ubuntu Python 虚拟环境

准备独立 Python 3.12 解释器及其 venv 模块。检查主机架构与可执行文件，不能假定系统自带的 python3 版本符合要求。若 Ubuntu 20.04 的系统源没有该版本，先由部署方提供独立的受维护解释器，设置 `PYTHON` 指向其绝对路径。不要替换系统 Python。发行验收应记录解释器来源并在最低支持版本上实测。

```bash
set -eu
umask 077
test "$(uname -m)" = x86_64
sha256sum -c SHA256SUMS
PYTHON="${PYTHON:-python3.12}"
"$PYTHON" -c 'import sys; assert sys.version_info[:2] == (3, 12)'
"$PYTHON" -m venv .venv
.venv/bin/python -m pip install --no-index --find-links=wheelhouse --require-hashes -r requirements.lock
.venv/bin/python -m pip check
install -d -m 700 data
.venv/bin/proxyhub --data-dir "$PWD/data"
```

最后一条以前台模式运行。首次验收时保留启动输出，使用另一个终端做请求。长期运行可用系统服务管理同一条绝对路径命令，设置普通服务用户和工作目录。关闭时向 Web 主进程发送终止信号并等待它回收子进程。不要另建单独的内核守护服务或启动多个 worker。

## 4. 首次登录与最小访问验证

1. 在可信网络访问 `http://<主机地址>:8080`，初始账号见 [01 的 AUTH-01](01-requirements.md)。在设置中修改密码（手机选择安全设置），核对旧会话退出、新密码可登录。需要改变管理地址时停止 Web，编辑 `data/settings.json` 的 web.listen、web.port 后重新启动。
2. Mihomo 设置应显示内核未安装、管理状态停止。检查官方发行版本并安装。完成后仍应停止。内核缺失期间不能同步或保存须校验的节点。
3. 新建无外部访问的本机 Mixed 入站，地址 `127.0.0.1`，示例端口 18080，在路由管理页（手机为配置 → 路由）显式绑定 DIRECT。确认端口未占用后启动。若启用入站认证，使用客户端的受保护凭据配置，凭据不要写入命令历史。
4. 验证无需机场的本地转发。以下示例使用仅回环的无认证测试入站。在空临时目录启动目标服务，第二个终端发送请求。应经入站返回 HTTP 200。完成后停止临时服务。

```bash
sample=$(mktemp -d)
python3 -m http.server 18081 --bind 127.0.0.1 --directory "$sample"
```

```bash
curl --noproxy '' --proxy http://127.0.0.1:18080 --max-time 10 --fail --head http://127.0.0.1:18081/
```

5. 停止内核，添加订阅并同步，确认预览后创建 MANUAL 和 AUTO。绑定不同入站并启动。用受控目标核对新连接的真实去向、手动选择、故障切换和恢复回切。手机访问需另行配置可达的入站监听地址和认证，仅开放需要的端口。
6. 重启 Web，核对账户、订阅、节点、默认选择与路由仍在。满足启动条件时内核自动启动。健康状态要等待本次运行的检测结果。

## 5. 升级、恢复和备份

- **升级内核。** 停止内核，在设置中检查并选择版本。文件验证成功才替换，不提前测试现有代理配置。安装后核对当前版和可恢复版本，主动启动并检查实际监听。
- **恢复上一版。** 启动失败先在日志页查看脱敏事件，确认无旧进程后选择恢复上一版。恢复不会改写业务数据，完成后需手动启动。没有上一版时禁用此操作。
- **备份。** 停止整个应用，确认 Web 和代理进程均已退出，再复制数据目录至受限存储。保留 SQLite 及其伴随文件、设置和内核版本文件。备份可能包含可用凭据，不得作为排障附件分享。
- **迁移或还原。** 使用相同应用版本和空目标目录，恢复业务库、设置及二进制，核对属主、权限和可执行性。不要将旧运行配置、PID 或锁文件当作运行依据。只启动一个实例，核对业务引用和实际监听。不要用复制数据库的方式回退单独的内核版本。

## 6. 排错

| 现象 | 检查顺序 |
|---|---|
| 管理页面打不开 | 查看 Web 启动输出、目录锁、设置校验、监听地址、8080 占用及宿主机网络策略 |
| 提示已有实例 | 查找是否同时启动容器和本机进程。确认实际进程归属，不能只删除锁文件 |
| 内核不可执行 | 检查 amd64、二进制权限、挂载是否禁止执行、目录属主及本地版本检查 |
| 控制 API 可达但入站失败 | 按入站名称核对地址、TCP/UDP 端口和占用进程，查看绑定错误。不要依据版本响应认定入站就绪 |
| 订阅为空或同步失败 | 检查证书、返回内容是否有 proxies、关键词、重名和逐项校验原因。查看脱敏预览，不复制完整 URL 到工单 |
| 有延迟但不可用 | 核对检测 URL 和期望状态码。延迟存在不保证响应符合要求 |
| 选择已切换但旧连接仍卡住 | 先尝试应用重连。必要时确认断开全部连接对所有出站的影响，再执行全局清理 |
| 自动恢复失败 | 查看实际进程状态和失败步骤，修正后手动启动。系统不会循环重试 |

两种环境分别执行 [11 的 B13 及关联验收](11-test-plan.md)。每次记录操作系统、Python、镜像或发布包摘要、内核版本、挂载和端口、实测结果及失败原因。部署文档通过检查的条件是从空环境按步骤完成操作，不能只检查命令语法。
