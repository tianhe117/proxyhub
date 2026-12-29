# 04 Mihomo 多实例验证

依据 [00 §3](00-project-plan.md)、[01](01-system-requirements.md)、[02 §9](02-frontend-requirements.md) 和 [03 §1](03-testing.md)。本轮仅验证内核能力。管理服务的并发保护、端口分配算法、同步事务、恢复次数及 AUTO 时序留给对应批次。

**第一轮衔接**　下文保留原验证结论。正式实现的 B、C 测试复用了本脚本中的本地客户端、回显端和可识别 SOCKS5 端，通过管理接口配置正式实例。见 [B](records/B.md)、[C](records/C.md)。原端口接管反例、两类 UDP 现象未追加专项验证。

## 1. 环境与判定

2026-12-25 从官方 [latest](https://github.com/MetaCubeX/mihomo/releases/latest) 选定 [v1.19.36](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.36)，Linux x86_64，发布文件 mihomo-linux-amd64-compatible-v1.19.36.gz，压缩包 SHA-256 为 `fd5dffb1d8b3a9428fc63b42dc31c7620165cb46a76e0fe313eb1d41ef4d0f69`。

使用 Python、OpenSSL、requests 和 PyYAML。只使用临时目录、动态端口、随机凭据及本地构造节点。每个进程使用独立目录和回环控制接口。仅在隔离网络内测试通配地址。检测使用临时证书并校验主机名。退出时停止本轮进程，清理临时数据。配置检查、控制回读、监听与真实流量分别取证。X 表示直连回显，A、B 等为测试节点响应标记，短横线表示无有效响应。每次故障后恢复基线。

## 2. 试验步骤与预期

| 组别及关联用例 | 操作 | 预期 |
|---|---|---|
| 1 直连 T03 | 同一 Gateway 加载五类入站。HTTP、SOCKS5、Mixed 测无认证与正反认证，Mixed 同端口双协议。按 02 §9 测五种 SS 加密、VMess TCP 和 WS、alterId 0 和 64。分别预占 TCP、UDP | 正确请求回显，错误凭据拒绝。启用 UDP 的入口实传。区分配置合法、控制可达与监听成功 |
| 2 固定入口 T04、T13 | Provider 两个回环 SOCKS5 入口分别指定 A、B。逐一直接访问，再串联 Gateway。停 Gateway 后用 Python 和内核接口测 HTTPS 成功、错误码和超时 | TCP 和 UDP 标记匹配。检测只命中指定节点，能判别期望码 |
| 3 来源及校验 T04～06、T08 | 甲乙用同名节点和相同服务器域名，配置不同解析。混入两种错误，按索引单独复核再整批校验，另造全局错误 | 解析互不干扰，合法离线节点通过。无法定位时停止，保留原运行实例 |
| 4 共享切换 T11～12 | M 两入站和对照组共用 A，保持 TCP 和 UDP 会话。重选、无效选择、切 B、回读、清理 M，再测单成员与重启 | 重选或失败不影响连接。变更后 M 旧连接清除，新请求走 B，对照组持续走 A。重启遵循指定选择 |
| 5 故障与恢复 T05、T15～17 | 分别中断控制读取、停节点、移除入口、停止 Provider、模拟旧端口被另一测试服务接管。比较热加载与重启，检查退出顺序 | 控制查询失败可与转发失败区分。不得直连或串节点。正常映射恢复后可转发，退出先 Gateway 后 Provider |

## 3. 实测记录

### 3.1 复现

实测 Python 3.14.4、requests 2.32.5、PyYAML 6.0.3、OpenSSL 3.5.5，Mihomo Meta v1.19.36 linux amd64，Go 1.26.12。从仓库根目录运行[验证脚本](../tests/verification/run.py)。需要 Linux 允许创建用户及网络命名空间，并提供 iproute2、util-linux、curl、gzip 和上述 Python 依赖。只启用 lo，通配监听不会发布到宿主网络。

```bash
set -eu
work=$(mktemp -d)
trap 'rm -f "$work/core.gz" "$work/mihomo"; rmdir "$work"' EXIT
curl -fLsS https://github.com/MetaCubeX/mihomo/releases/download/v1.19.36/mihomo-linux-amd64-compatible-v1.19.36.gz -o "$work/core.gz"
echo "fd5dffb1d8b3a9428fc63b42dc31c7620165cb46a76e0fe313eb1d41ef4d0f69  $work/core.gz" | sha256sum -c -
gzip -dc "$work/core.gz" > "$work/mihomo"
chmod 700 "$work/mihomo"
unshare -Urn sh -ec 'ip link set lo up; python3 -u tests/verification/run.py "$1"' sh "$work/mihomo"
```

脚本校验已观测的内核行为，包含复现误转发的反例。退出 0 只说明本次观测符合断言。第 5 组的保护要求仍有失败项。可加 `--reload-comparison` 复测早期热加载对照，默认只做进程重启。各进程启动前执行 `-t`，运行期禁止缓存选择，未匹配规则拒绝。进程退出后检查端口释放。协议辅助代码改编自历史验证脚本。

### 3.2 组 1～4

| 组别 | 结果 | 脱敏证据 |
|---|---|---|
| 1 直连 | 所测通过 | HTTP、SOCKS5、Mixed 无认证及正确认证均回显 X，错误凭据无回显。SOCKS5、Mixed 和五种 SS 的 TCP、UDP 均为 XX。VMess TCP、WS 分别测 0、64，正确 UUID 均为 X，错误 UUID 无回显。SS 错密同样失败 |
| 1 冲突 | 确认存在部分监听 | 两次预占均通过配置检查，控制查询均为 200。占 TCP 后 TCP 无回显，占 UDP 后得到 X-。需逐项检查监听和归属 |
| 2 固定入口 | 通过 | Provider 的 socks 监听以 proxy 指定 A、B，直测和经 Gateway 的 TCP、UDP 分别为 AA、BB。关闭 Gateway 后，两节点各收到 6 次检测，未命中其他节点 |
| 3 来源 | 通过 | 两个 Provider 都有节点 A，同一域名、同一端口，专用 DNS 分别返回 127.0.0.2、127.0.0.3。两台本地 DNS 均收到查询，跨来源切换得到 CC、DD、CC |
| 3 校验 | 所测通过 | 合法离线 VMess 与错误协议、非法端口混排，首错索引 1，单独复核为 0。移除后另一错误索引仍为 1，单独复核为 0。剩余配置通过。缺失规则目标无法定位到节点，停止应用，原实例继续转发 |
| 4 共享 | 切换通过，启动 UDP 有遗留项 | M1、M2、对照三条 TCP 和三条 UDP 初始 AAAAAA。重选及无效选择不变。切 B 后丢弃调用返回，首读注入 401，再读为 B、A。清理被拒时旧流仍全走 A，新流已走 B。仅对 M 执行 DELETE /connections 后为 --ABBA，新流 BB、BB、AA。单成员及非首项启动选择符合指定值 |

检测对照使用本地 SOCKS5 节点内置的 HTTPS 响应端，证书仅在试验中信任。期望 204，超时 300 ms。实际返回 204、503、延迟 800 ms 时，Python 分别读到 204、503 和超时。内核 delay 接口依次返回 200、200、504，前两项都有延迟，另读对应 URL 的 alive 依次为真、假、假。建议 Python 经固定入口直接核对状态码，避免把延迟当成功。

### 3.3 组 5 故障与重启

控制查询分别注入 401，原链路仍为 AA。构造节点拒绝 TCP 时请求失败，选择仍为 A，恢复后为 AA。控制错误仅模拟读取被拒，切换响应丢失由调用方丢弃结果模拟。

早期热加载对照中，移除 A 后原 TCP 仍返回 A，新连接失败，B 仍为 BB。更改 A 的上游后，旧连接仍为 A，新请求为 BB。按讨论改为验证直接重启，后续默认不走热加载。

| 实测场景 | 结果与影响 |
|---|---|
| 保持 Gateway，停 Provider，沿用端口更换 A 的上游 | 旧 A、B 的 TCP 同时断开，停机期新请求失败。重启后选择仍为 A，经 A 的新 TCP、UDP 都命中新上游 B。该来源的其他节点也会断连 |
| 沿用原 UDP 客户端 | 停机期间发包无回显，恢复后原套接字有时仍无回显，有时自行恢复。对该 Gateway 执行 DELETE /connections 后，同一套接字收到 B。该操作也会清理该 Gateway 的其他连接 |
| 移除 A 后重启 Provider | 原 A 连接断开，旧入口无服务时新请求失败，B 仍为 BB |
| **失败**，旧端口换成另一 SOCKS5 服务 D | Provider 退出后直接复现。端口冲突下重启 Provider 仍能查询版本，返回 200，Gateway 回读 A，实际收到 D。没有观察到直连，但发生错误代理转发。释放端口再重启后恢复 AA |
| 先停相关 Gateway，再停 Provider | 端口冲突时测试脚本保持 Gateway 关闭，客户端无回显。释放端口、重启 Provider、核对 AA 和 BB 后启动 Gateway，恢复 AA。出口标记是试验判据，真实系统仍需独立核验端口归属 |

### 3.4 待讨论的边界

直接重启解决了热加载遗留 TCP 的问题。仅重启 Provider 无法保护仍引用旧端口的 Gateway。对计划内变更，先停相关 Gateway 会影响 RUN-04 对映射及成员不变时继续运行的要求，也涉及 AUTO 当前选择与重启保底的区别。对意外退出，事后停 Gateway 仍有发现故障前的时间窗口。未证明任意时刻都能阻止错误映射，FAIL-07、RUN-05 仍待解决。

以上早期内核试验没有使用真实订阅，未验证外网或真实节点协议全集，未实施管理服务。以上证据仅对应所列子场景。

### 3.5 端口分配与外部占用的区别

- PORT-02 已禁止在回绕前将已释放端口另配给新节点。到达 65535 后也须跳过仍被引用的端口。分配算法留给 T05，04 未模拟管理服务违反规则提前复用。
- 单实例重启继续使用原映射。上述反例由独立测试服务在 Provider 退出后绑定原端口，分配器没有执行任何操作。该反例说明仅凭控制接口和端口可连接无法确认转发目标。保留为故障边界记录，无需将其作为正常重启步骤。

### 3.6 UDP 遗留项

在同一工作目录和监听端口依次启动双成员默认 A、双成员默认 B、单成员 A。多轮中出现第二次启动回读 B、TCP 命中 B、UDP 连续三次无响应。一次加测中 Gateway 新 UDP 会话仍失败，同期直测 Provider B 成功。另有轮次三种启动均正常。尚未定位原因，不能据此认定非首项启动的 UDP 已稳定。此现象与 Provider 重启前已建立的 UDP 会话分开记录。

### 3.7 D 批正式程序复测

2026-12-25，Mihomo v1.19.36。按 [自动回归](verification.md#自动回归) 的隔离环境运行 `tests/test_subscriptions.py::test_dns_and_shared_nodes`。同名、同域名、同端口的节点分别按域名策略与节点专用上游查询，两台本地 DNS 都收到请求。Gateway 的 TCP 和 UDP 分别收到 AA 与 BB。只改甲的 DNS 后，原入口从 A 变为 B，甲的旧 TCP 中断，乙的长连接仍为 B。停止甲 Provider 后相应出站阻断，重新应用原解析环境恢复 A。

外网另测两个临时订阅。第一个订阅依靠 nameserver-policy 解析节点域名，未导入 DNS 监听。样本域名在系统与该 Provider 中均返回 A 记录，结果无交集。同样三个节点仅用系统 DNS 时人工 HTTPS 检测 0/3，通过订阅 Provider 时 3/3。第二个来源未携带 DNS，独立运行。不要把系统能解析域名当作解析正确的证据。详见 [D 批记录](records/D.md)，§3.4～3.6 风险保留。
