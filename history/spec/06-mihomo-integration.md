# 06 Mihomo 集成

以 [02 的实测结果](02-mihomo-verification.md) 为兼容性基准。集成模块接收业务快照、当前设置和一次运行的控制参数，输出配置、标识映射、预期监听清单及结构化操作结果。数据库写入、进程守护和登录认证在模块外执行。

## 1. 映射规则

| 数据 | 输出 | 约束 |
|---|---|---|
| 全部节点 | `proxies` | 用 `node-<id>` 覆盖顶层名称，包括未编组节点。复制参数，不修改数据库中的原值 |
| 有路由的入站 | `listeners` | 用 `in-<id>` 和实际地址、端口，绑定到 DIRECT 或 `out-<id>` |
| 有路由的 MANUAL | `select` | 成员按位置排列，`default-selected` 明确指向默认成员。关闭选择缓存，不设定时检测 |
| 有路由的 AUTO | `fallback` | 按位置排列。保持单成员组，不写人工固定选择。仅此类组启用定时检测 |
| DIRECT | 内置 DIRECT | 仅显式绑定，未匹配流量由 `MATCH,REJECT` 拒绝，缺失引用直接报错 |

同一出站只生成一个组，多个监听器引用同一组。未绑定的入口和出站都不生成。全为直连路由时允许节点和组列表为空。

### 入站参数

| 类型 | 认证数据到配置的映射 | 检查重点 |
|---|---|---|
| HTTP | `type: http`，用户密码映射到 users | 正确与错误凭据的 CONNECT |
| SOCKS5 | `type: socks`，users | SOCKS5 握手，启用 UDP 时检查对应套接字 |
| Mixed | `type: mixed`，users | 同端口两种协议使用该入口的认证 |
| Shadowsocks | `type: shadowsocks`，cipher、password | 加密方式与密钥组合，02 已测 aes-128-gcm |
| VMess | `type: vmess`，用户的 username、uuid、alterId | 02 已测 TCP、alterId 为 0 |

各入口单独生成认证参数，不借用 Web 会话或全局账号。无认证和启用认证的配置必须区分，不能把缺失必填凭据当作关闭认证。根据最终配置列出每个入口实际需要的 TCP/UDP 套接字，交由 [07](07-runtime-control.md) 核实。

## 2. 最小配置样例

以下示例用于离线检查。两台示例 SOCKS5 服务须另行提供才能转发。实际运行时注入回环控制地址、随机密钥和入口认证，不能直接部署样例。

```yaml
profile:
  store-selected: false
proxies:
  - {name: node-101, type: socks5, server: 127.0.0.1, port: 31001}
  - {name: node-102, type: socks5, server: 127.0.0.1, port: 31002}
proxy-groups:
  - name: out-7
    type: select
    proxies: [node-101, node-102]
    default-selected: node-102
  - name: out-8
    type: fallback
    proxies: [node-101, node-102]
    url: https://www.gstatic.com/generate_204
    interval: 60
    timeout: 5000
    expected-status: 204
    lazy: false
listeners:
  - {name: in-1, type: mixed, listen: 127.0.0.1, port: 21001, proxy: out-7}
  - {name: in-2, type: http, listen: 127.0.0.1, port: 21002, proxy: out-7}
  - {name: in-3, type: socks, listen: 127.0.0.1, port: 21003, proxy: out-8}
  - {name: in-4, type: http, listen: 127.0.0.1, port: 21004, proxy: DIRECT}
rules: ["MATCH,REJECT"]
```

## 3. 文件与命令

| 调用 | 成功判据 | 失败处理 |
|---|---|---|
| `mihomo -v` | 退出码 0，版本和平台可识别 | 区分未安装、不可执行和版本未知 |
| `mihomo -d <临时工作目录> -f <候选绝对路径> -t` | 在限时内退出且返回 0 | 捕获并脱敏标准输出和错误。导入阶段按 05 归因，启动阶段保留旧文件并终止 |
| `mihomo -d <内核工作目录> -f <正式配置绝对路径>` | 通过 07 的全部就绪检查 | 停止本次进程，保留最近成功配置和诊断事件 |

调用时传参数数组，禁止 shell 拼接。候选文件权限 0600，完整配置检查成功后在同一文件系统中原子替换。校验的内容与待启动内容一致，密钥在检查前生成。禁止在命令行传入含凭据的配置正文。只有本次启动就绪后才更新成功副本。配置检查不验证端口可绑定或节点连通性。部分协议参数错误也可能在实际监听时才暴露，因此以启动就绪检查为准。

## 4. 本机控制接口

控制地址固定为回环 IP 与本次分配的端口，使用独立客户端、Bearer 密钥，禁用环境代理和跨地址重定向。仅允许已定义的方法和路径，外部请求只提供业务 ID。

| 调用 | 读取或发送 | 转换规则 |
|---|---|---|
| GET /version | version | 只证明控制接口可达 |
| GET /proxies | 组和节点映射 | 仅取本次生成的 ID。一次结果供多个入口使用 |
| GET /proxies/{组名} | now | 转回当前成员 ID，陌生值或缺失值为未知 |
| PUT /proxies/{组名} | `{"name":"node-101"}` | 仅 MANUAL。204 确认执行。超时或响应异常按 08 查证，不重复提交 |
| GET /proxies/{节点名}/delay | url、timeout、expected | 以查询参数分别传入测试地址、毫秒和期望码。504 为超时，检测失败与管理连接错误分别报告 |
| GET /proxies/{节点名} | extra 中对应地址的 alive 和 history | 用最后一条有效记录展示时间和延迟。无记录显示未知 |
| DELETE /connections | 无请求体 | 204 表示已执行全局清理。允许客户端立即重连，连接列表为 null 时按空集合读取 |

检测间隔按秒，超时从秒乘 1000，`lazy` 与空闲继续检测取反。人工批量测试对选中的唯一节点逐个调用单测接口，限制并发并汇总各项结果，不改变 MANUAL。不要通过向 AUTO 写入选择来“恢复”节点。

**状态反例。** 测速 HTTP 200 且返回 delay 仍可能不符合期望码，按 URL 对应的 alive 判断。所有节点明确失败时组的 now 可能仍指向第一项，页面保留选择信息并提示全组不可用。控制 API 不可达时返回查询异常，不改写内核进程状态。旧运行周期的响应不得覆盖新状态。

E 实现对一次人工检测最多并发处理 8 个节点。每项先调用 delay，再读取该节点的地址记录。超时、请求失败和状态码不符分别提示。后续状态查询从一次 /proxies 快照读取当前选择及地址记录，缺少记录或有效时间时显示未知，不根据全局 alive 推测。历史记录未提供具体失败原因时使用通用提示。
