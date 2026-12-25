# B 批验收记录 · 直连与路由

2026-12-25，0.2.0，批次提交 `c6ba4b2`，开发自测。Ubuntu 26.04 x86_64、Python 3.12.16 venv、Mihomo Meta v1.19.36。每轮仅 lo，临时目录，真实内核，04 本地回显端与客户端，正式 API 建立 Gateway。浏览器同 [A](A.md)，本批操作为 1366×960 桌面键鼠。

| 用例 | 前置与操作 | 预期及实际 | 判定 | 脱敏证据 |
|---|---|---|---|---|
| T03 | 1、9999、越界、Web/重复冲突，五协议绑 DIRECT | 边界可保存，越界 422，重复和 Web 409。HTTP、SOCKS5、Mixed 双协议无认证和正反认证，SS 五种加密，VMess TCP/WS 各 0/64，合法收到 X，错误认证无回显，支持 UDP 的组合 XX | 通过 | test_config、test_protocols |
| T03/T05 | 预占 TCP、UDP 并绑定，停服改端口后带冲突开服 | 绑定前定位端口，管理仍可查，启动报告 UDP 冲突，解除后恢复 | 通过 | test_protocols、test_service |
| T05 初测 | 先跑浏览器再预占 10000 | 测试端 bind 返回地址在用，未进入分配断言 | 失败 | 测试套接字未处理上一轮 TCP 等待状态 |
| T05 复测 | 测试端开启地址复用，实际先监听 10000，再测试边界 | 首次分配 10001，65535 回绕后跳过占用、预留、引用端口，耗尽报错 | 通过 | test_ports，联合回归 12 项通过 |
| T10 | 绑定后尝试删入站，解除再删 | 引用冲突返回 DIRECT 的 ID，解绑保留原行，随后可删 | 通过 | test_config、test_routes |
| T16 | 停服、修改、启动，解绑所有入口 | 仅停 Gateway，停服未监听，解绑后套接字可重新绑定 | 通过 | test_service、test_protocols |
| W03 | 桌面停止取消、确认、开启 | 停止与无监听分别展示 | 通过 | test_routes |
| W06 | 五类新建、编辑、删除，WS 无效路径后切 TCP | Mixed 和 UDP 默认、认证不回显、UUID 生成、64、五个算法、校验保留输入均符合预期 | 通过 | test_routes |
| W08 | 绑定、取消与执行解绑 | 绑定后监听，取消仍绑定，解绑后恢复未绑定 | 通过 | test_routes |

复测命令按 README 的隔离环境，顺序为 tests/test_web.py tests/test_direct.py tests/test_system.py。改绑、共享和空池续见 C。Restart All、完整异常恢复及断开全部连接留 E/F。

复测版本 `e5ac156`。test_change_udp_conflict 已验证运行中的 Mixed 新启 UDP 时若 UDP 被占用，预检拒绝且原 PID 不变。test_cli 用正式命令重启并经 7890 访问隔离网络内的 HTTP 目标，两次均收到预期响应，退出后 8080 与 7890 可重绑。均通过。另在无内核时由仪表盘进入内核管理，提示未安装并指引预装。汇总见 [C](C.md)。

## 2026-12-25 · D 批后入站默认值复测

按用户反馈修订 IN-01 和 W06。Mixed、SOCKS5、Shadowsocks 新建时默认关闭 UDP，同协议编辑沿用保存值。早期记录中的默认值仅适用于当时版本。Provider 内部入口不变。

- T03　`test_udp_defaults` 验证省略字段时关闭、开启后改名仍保留。另在隔离网络逐个绑定 DIRECT，按进程核对三种协议的实际监听。默认均仅 TCP，启用后均为 TCP 和 UDP，再关闭后均仅 TCP。
- W06　`test_routes` 验证新建默认不勾选、编辑回显和 HTTP、VMess 无此开关。已更新 02 的两张表单截图。
- A～D 联合回归 47 项通过，0 跳过，141.89 秒。涉及 UDP 的转发和冲突用例显式开启 UDP。Ruff 检查与格式检查通过。
