# ProxyHub

ProxyHub 是基于 Mihomo 的自托管代理管理面板。你可以在网页上管理多个订阅和自建节点，为每个入站选择直连（DIRECT）、手动选点（MANUAL）或自动故障切换（AUTO）。面板还支持节点健康检测、连接与日志查看，以及 Mihomo 内核的安装、升级和回退。

## 部署准备

在 Linux amd64 主机上获取源码，选择 Docker Compose 或 Python venv 部署。

```sh
git clone -b mihomo https://github.com/tianhe117/proxyhub.git
cd proxyhub
```

数据库、配置、日志和内核默认保存在 `./data`。同一数据目录只能由一个实例使用。涉及数据库升级时，请先停服并备份整个目录。

## Docker Compose 部署

安装 Docker 和 Docker Compose 2.24.4 或更高版本。以下命令均在项目根目录执行。

**首次启动前请限制管理页面的访问范围。** [主配置](compose.yaml) 默认向宿主机所有网卡发布管理端口。容器以 root 运行，支持监听低端口，默认时区为北京时间。

### 配置与启动

如需映射代理入站、修改管理端口或时区，复制[覆盖配置示例](compose.override.example.yaml)，编辑生成的本地文件。沿用默认配置时可跳过复制。

```sh
cp -n compose.override.example.yaml compose.override.yaml
```

Compose 自动加载 `compose.override.yaml`，Git 会忽略该文件。`ports: !override` 会替换整个端口列表，请保留管理页面映射，再按面板中的入站端口和协议添加映射。

从旧版升级时，请将 `docker-compose.override.yml` 中的自定义设置迁移到新文件。确认容器名 `proxyhub` 和所需端口未被其他服务占用，再执行以下命令。

```sh
docker compose up -d --build proxyhub
```

项目根目录挂载到容器的 `/app`，数据目录单独挂载到 `/data`。可在项目根目录的 `.env` 中设置 `PROXYHUB_DATA` 指定宿主机数据目录。

### 更新

镜像构建时只复制 `requirements.txt` 安装依赖。拉取代码后，重启服务即可加载新代码。

```sh
git pull --ff-only
docker compose restart proxyhub
```

- 依赖、基础镜像或 `Dockerfile` 有变化时，改用 `docker compose up -d --build proxyhub`。
- 仅修改端口或其他 Compose 配置时，执行 `docker compose up -d proxyhub`。

## Python venv 部署

准备 Python 3.12 或更高版本、venv 和 pip。直接运行时，管理页面默认监听所有网络接口，请先限制访问范围。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m app.main --data-dir "$PWD/data"
```

若系统限制普通用户监听低端口，可在启动命令前加 `sudo`。以 root 运行前，请确保只有管理员能修改源码和虚拟环境。

更新时按 Ctrl+C 停止程序，执行 `git pull --ff-only`，再重新执行上面的依赖安装和启动命令。

## 首次使用

1. 按管理页面的监听地址和端口访问面板。Docker 部署用 `docker compose ps` 查看发布地址，venv 部署查看 `data/config.yaml` 中的 `web` 配置。
2. 使用初始账号 `admin` 和密码 `tianhe` 登录，立即在设置中修改密码。
3. 在「设置 → 内核管理」安装 Mihomo。安装时需要能访问 GitHub。
4. 创建入站，在「路由」中绑定出站。可直接选择 DIRECT，也可先同步订阅或添加自建节点，再创建 MANUAL 或 AUTO 出站。

更多说明见 [部署与维护](spec/09-deployment.md) 和 [验收与回归测试](spec/verification.md)。
