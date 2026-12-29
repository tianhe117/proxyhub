# G 批验收记录 · 联调与交付

2026-12-26，ProxyHub 0.5.0（正式程序 e68033d），Ubuntu 26.04 amd64、Python 3.12.16、Mihomo v1.19.35 与 v1.19.36。应用使用独立临时目录。自动回归使用仅回环的网络命名空间，安装复现增加一张隔离的虚拟网卡。浏览器为 Chromium 桌面鼠标键盘和手机触控模拟，未用真机。

## 联合回归

按 [README](../../README.md) 设置两个版本和浏览器环境执行 pytest。首轮 74 通过，1 失败，293.39 秒。test_recovery_busy 在模拟外部服务接管端口的 bind 阶段遇到 EADDRINUSE。测试端改用与正式端口预检一致的 SO_REUSEADDR，允许复用 TIME_WAIT 地址，仍需实际 listen 成功。未放松退出窗口的 TCP 或 UDP 排他断言。

复测同一套用例，**75 项通过，0 失败，0 跳过，297.49 秒**。Starlette TestClient 提示 HTTPX 弃用。Ruff check 覆盖 app 和 tests，格式检查涵盖 app、tests 根目录和新增部署脚本。原 verification/run.py 仍有历史格式差异，未修改。文档本地链接检查通过。

以下为本次覆盖的代表操作和证据。详细场景及预期见 [03](../03-testing.md)，原始记录见 [A](A.md)、[B](B.md)、[C](C.md)、[D](D.md)、[E](E.md)、[F](F.md)。

| 编号 | 操作与实际结果 | 证据 |
|---|---|---|
| T01、T02 | 空目录初始化、坏设置与数据库保护、同目录互斥、双会话改密失效和下载认证通过 | test_system、test_cli |
| T03 | 五协议认证和 DIRECT 实传、Mixed 双协议、UDP 默认值及监听冲突通过 | test_direct |
| T04、T05 | 独立解析、共享内部入口、TCP 与 UDP 标记、分配回绕和退出窗口复测通过。平台限制见 [002](../10-issues.md#issue-002) | test_dns_and_shared_nodes、test_ports、test_exit_window |
| T06 | 自建配置校验、混合错误定位与无法复核时拒绝提交通过 | test_nodes、test_rollback_subscription |
| T07、T08 | 订阅刷新、过滤、重复与错误隔离、配置裁剪和解析环境隔离通过 | test_fetch、test_filters_and_read_only、test_dns_and_shared_nodes |
| T09、T10 | 同步清理、空池和引用保护、启动及提交失败回滚、并行下载期间编辑和删除通过 | test_sync_cleanup、test_rollback_subscription、test_two_downloads_and_deleted_source |
| T11、T12 | 成员排序、类型转换失败保留、双入口切换和对照长流、回读与保存异常通过 | test_pool、test_transfer、test_switch_errors、test_disconnect_and_conversion_failure |
| T13、T14 | 人工和三档调度、并发压力、八项参数与旧结果失效通过 | test_scheduled_real、test_load、test_health_boundaries、test_late_result |
| T15 | 时间线、共享独立计数、失败切换、高优先级回切与跨来源阻断通过 | test_timeline、test_transfer_auto、test_shared_counters、test_block_and_resume |
| T16、T17 | 停服、重启、断连、守护恢复、恢复失败不重复、并发状态过期和两类 UDP 复测通过 | test_maintenance、test_auto、test_manual |
| T18 | 首次安装、版本替换、手动降级、替换失败还原与部分恢复通过，降级不撤销业务改名 | test_install、test_upgrade、test_interruption |
| T19 | Ubuntu 通过本机及虚拟网卡复现。Docker 引擎和物理局域网未验证 | 下节 |
| W01、W02 | 两端导航、登录退出、刷新失败保留页面、长列表通过 | test_desktop_mobile、test_refresh_failure_and_core_guidance、test_long_list |
| W03 | 仪表盘服务与路由回读，Restart All 取消及执行通过 | test_core_management、test_routes、test_mobile_auto |
| W04、W05 | 订阅管理、筛选与检测期间分组折叠通过 | test_subscriptions、test_fold_during_checks、test_filter_checks_and_members |
| W06、W08 | 入站与绑定、解绑、路由实际出口复测通过，五类协议实传另见 T03 | test_routes、test_mobile_switch |
| W07、W11 | MANUAL 手机切换、AUTO 触控排序、断连、桌面类型转换通过 | test_mobile_switch、test_mobile_auto |
| W09、W10 | 日志读取、筛选下载、账号及健康设置、安装升级降级、目标和禁用状态通过 | test_settings_logs、test_desktop_mobile、test_core_management |

另在 1366×960、390×844 分别截图核对服务区及内核面板，桌面面板与 02 配图同为 801×249，手机三个服务操作可见，未出现页面横向滚动。没有逐像素复核所有历史截图。

## 两个临时订阅

单独外网试验只用临时目录和复制的内核，地址经无回显输入提供。测试进程限定入口回环并使用随机认证。两个来源同步得到 123、49 个节点，分别抽测 6 个，均为 6/6 成功。MANUAL 依次选择两个来源，Restart All 均恢复 2 个 Provider、1 个 Gateway，经过认证入口的 HTTPS 均返回 204。停服重启为 2 个 Provider、0 个 Gateway。日志下载未命中两个完整 URL、主机名或路径。未逐个测试远端 UDP，未用外网 IP 区分出口。不同出口标记由隔离网络模拟目标验证。

## T19 部署复现

按 [09 §3、§7](../09-deployment.md) 复制 app、pyproject.toml 到空目录，新建 venv 并以 pip install . 安装。离线缓存缺包，改用联网 pip。pip check 通过，逐文件比对安装包与源码及资源一致。以 -I 启动 tests/verification/deployment.py。两个官方 compatible 包均按发布摘要校验，旧版下载遇到中断，续传后校验一致。测试在本地回放发布 API、HTTPS 重定向和包内容，真实执行版本检查、解压、预检、进程、代理请求及 CLI 重启。未验证浏览器到 GitHub 的完整在线下载链路。

| 场景 | Ubuntu venv | Docker Compose |
|---|---|---|
| 空目录及账号 | 登录改密后原会话 401，新密码可登录 | 配置解析通过，启动受阻 |
| 安装及转发 | 安装旧版，新增自建 Provider、Mixed 和 DIRECT，TCP 标记 T、UDP 标记 U | 未执行 |
| 内外隔离 | 回环和模拟局域网 192.0.2.1 实传通过。内部 SOCKS5、两类控制接口仅回环可达 | 未执行 |
| 停启与重建 | 停服无监听，开启恢复。重开独立安装的 proxyhub 命令后原账号、绑定和实传正常 | 未执行 |
| 版本和故障 | 35 → 36 → 35 均实传，通过 T19 0、T19 1。故障注入由 F 批单独验证 | 未执行 |

Docker 最后处理。使用临时提取且校验过的 Ubuntu Compose v2.40.3，指定独立 PROXYHUB_DATA 和项目名执行 config，核对单服务、非 root 用户、单挂载和仅本机管理端口。ps 无法连接本机 Docker 引擎，未执行镜像构建与启动，见 [005](../10-issues.md#issue-005)。

## 交付边界

本次未使用原 data 启动、迁移或执行测试，未向已有服务发送管理请求。未验证物理局域网、真机软键盘、Ubuntu 20.04 最低版本和容器运行。端口保留在受限系统可能不可用，UDP 间歇故障本轮未复现，见 [10](../10-issues.md)。等待用户独立验试反馈。

## 2026-12-28 增量验收 · 退出程序

依据 [RUN-09](../01-system-requirements.md#61-服务控制) 和 [03 §6](../03-testing.md#6-退出程序增量验收run-09)。在独立临时数据和仅回环的网络中执行，使用实际 CLI、Mihomo 及 Chromium。桌面 1366×960、手机 390×844 触控模拟。设置和确认界面截图已更新至 [02 §13](../02-frontend-requirements.md#132-全局设置)。

| 场景 | 实测结果 |
|---|---|
| T02 · test_exit_guards | 未登录、来源错误、防伪校验失败、未确认、确认后修改配置、跨操作使用确认均被拒，应用继续运行 |
| T16 · test_exit_during_sync | 下载中确认退出，返回 202。拒绝重复操作，取消未完成的下载，关闭后会话清空 |
| T16、T19 · test_cli | 第一次带监听退出，第二次先停服再退出。两次均收到退出受理响应、进程返回 0、Gateway 在 Provider 之前停止。管理、代理、内部端口释放，进程标识清理。原临时目录共启动三次，旧会话失效，重新登录后默认开服，原绑定可实际访问目标。第三次保留命令行中断测试 |
| W10 · test_exit_program | 两端均能查看影响范围，取消未发退出请求。确认后只提交一次，展示受理消息和重新登录入口，无页面横向滚动 |
| T19 · Docker | 当前 WSL 无 Docker 引擎，容器退出后自动拉起尚未实测，沿用 [005](../10-issues.md#issue-005) |

**全量复测**　pytest 共收集 80 项。按 README 的测试环境分三组在不同网络命名空间执行。test_cli、test_system、test_web 共 24 项通过（126.83 秒）。另两组首次终端提前结束，未计入结果。重新运行 test_maintenance、test_subscriptions 共 28 项通过（84.63 秒），test_auto、test_direct、test_manual 共 28 项通过（93.35 秒）。合计 80 项通过、0 失败、0 跳过。保留 Starlette TestClient 的 HTTPX 弃用提示。Ruff 静态检查、应用及测试根目录格式检查通过。
