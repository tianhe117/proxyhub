# F 批验收记录 · 运行维护

2026-12-26，0.5.0，基于 9f19df3。Ubuntu 26.04 amd64、Python 3.12.16、Mihomo v1.19.35 和 v1.19.36。按 [README](../../README.md) 隔离网络运行，全部使用临时目录。旧版使用本机缓存的官方 amd64 包，重新比对发布摘要。版本测试用本地重压缩的两个真实可执行文件替代网络传输。Chromium 390×844 触控模拟，桌面基线 1366×960 鼠标键盘。

## 用例记录

| 用例 | 前置与预期 | 实测及判定 | 脱敏证据 |
|---|---|---|---|
| T01、T02 | 空目录、无内核、两会话，认证隔离，旧设置保护 | 通过，登录、改密、退出、目录互斥、坏配置保护均正常。重启实例后原会话可读 | test_system、test_cli、test_restart |
| T05 | 保持映射和端口游标，退出时防接管 | 本机通过。持有变更锁终止 Provider，阻断尚未执行时 TCP、UDP 均无法绑定原端口。完成阻断后释放，另占端口恢复失败，未误转发 | test_ports、test_exit_window、test_recovery_busy。受限系统见 [002](../10-issues.md#issue-002) |
| T16 初测 | Restart All 保留开关，停服仍恢复 Provider | 失败，开服恢复正常，停服后实例列表为空 | test_restart，首次 9 通过、1 失败 |
| T16 复测 | 允许启动阶段在关闭服务时加载所有来源 | 通过，开服旧连接断开，新 TCP、UDP 均为 A。停服只恢复 Provider，入口无响应，首次安装已有数据时可直测内部入口 A | test_restart、test_install_existing_stopped |
| T17 | 逐次杀 Gateway 两代及 Provider，守护间隔 1 秒。主动停止和一次失败不再重试 | 通过，三次均恢复到 A。外部占用导致恢复失败，解除占用后再跑守护仍未启动，手动重启成功 | test_guard、test_recovery_busy |
| T17、T18 | 下载期间停服、重入，候选校验失败不动旧服务 | 通过，重复操作 409，旧任务失效。摘要、平台、非法版本、不可执行检查均拒绝 | test_stale_download、test_integrity、test_invalid_candidate |
| T18 | 开／停安装、升级部分恢复、降级失败还原与重试 | 通过，旧版升级后 Gateway #3 注入失败，新版保留，另一出站仍为 A。重开后注入替换末尾异常，当前和上一版均恢复。再次降级成功，保留改名，只剩一个文件。中断日志可恢复 | test_install、test_upgrade、test_interruption |
| W03、W09、W10 | 重启、安装与降级取消及确认、禁用状态、目标和日志 | 通过，手机确认框列明版本，降级后禁用。日志下载可查降级和失败原因。日志筛选及服务开关见原浏览器回归 | test_core_management、test_desktop_mobile、test_refresh_failure_and_core_guidance |
| T04、T17 | 三种启动顺序、Provider 参数变更后新旧 UDP | 首次自动脚本切换未提交确认，409。补确认后通过，三种顺序各 3 次，沿用客户端经 B、A、B 三次变更均回显。间歇性风险见 [003、004](../10-issues.md#issue-003) | test_udp_restarts |

## 复测与移交

原 A～E 61 项通过，230.02 秒。修复后运行 tests/test_maintenance.py 与 tests/test_web.py::test_core_management，14 项通过，60.96 秒。Starlette TestClient 有 HTTPX 弃用提示。发布下载较慢，首次 curl 测试 150 秒超时，正式任务允许总时长 30 分钟，单次网络等待 45 秒。完整回归与干净安装见 [G](G.md)。
