# 10 Web 内部 API

所有路径相对于 `/api/v1`，仅供同源 WebUI 使用。业务规则由 [08](08-business-services.md) 统一执行。内核路径、密钥和原始请求不得作为前端参数。

## 1. 约定

- 路径中的 `{id}` 为业务 ID，枚举使用小写。JSON 使用 UTF-8，时间统一为 UTC Unix 秒，延迟为毫秒，流量为字节，未知为 null。列表返回 `{"items":[]}`，不暴露数据库行或内核原始响应。
- GET 不发起测速或修改状态。POST 创建成功返回 201，普通查询和有响应体的命令返回 200，无响应体时 204。需要预览确认的操作返回 200 和预览对象，此时未完成写入。日志下载单独返回附件。
- 登录后签发随机会话标识，服务端保存在内存，Cookie 使用 HttpOnly、SameSite=Strict，在 HTTPS 下启用 Secure。写请求核对同源并校验会话关联的 CSRF 令牌，登录请求核对来源。登出、凭据变化或 Web 重启后原会话失效。
- 除登录接口和显示登录所需的公开资源外，页面、管理 API 和日志下载均要求认证。非认证页面请求转登录，API 返回 401。数据目录和运行配置不提供静态访问。
- 所有写操作在执行时复核状态。除明确列出的运行时操作外，配置变更要求 stopped。请求超时不等于执行失败，客户端先重新查询，不盲目重复切换、重启或确认。

页面入口独立于 `/api/v1`。`app/api.py` 将 `GET /login` 映射到 `static/login.html`，`GET /` 校验会话后返回 `static/index.html`。静态资源只映射 CSS、JS 和图标目录，按上述认证规则放行登录所需资源，避免通过静态文件路径绕过管理页认证。

## 2. 会话、状态与系统

| 方法与路径 | 请求 | 成功结果 |
|---|---|---|
| POST /session | username、password | 会话 Cookie、用户名和 csrf_token |
| GET /session | 无 | 当前用户名和 csrf_token |
| DELETE /session | 无 | 注销当前会话 |
| GET /status | 无 | management、process、operation、generation、control、last_error、入口与出站摘要 |
| POST /runtime/start | 无 | 新状态，需停止且有路由及可用内核 |
| POST /runtime/stop | 无 | 新状态，允许停止异常残留进程 |
| POST /runtime/restart | `{"confirm":true}` | 运行时停止后重新检查并启动 |
| POST /runtime/disconnect | `{"confirm":true}` | 关闭所有已有连接，返回 204 |
| GET /settings | 无 | 公开设置、用户名及只读监听信息，无密码哈希 |
| PATCH /settings | supervisor、health 的可编辑字段 | 完整校验合并结果，返回保存值及生效时机 |
| PATCH /account | current_password 及至少一项 username、new_password | 验证后保存并注销所有会话 |
| GET /events | 可选 limit | 日志页按时间倒序读取脱敏事件，默认 20 条，页面请求 100 条，最多保留当前 Web 进程的 100 条 |
| GET /logs/download | 无 | 日志页下载受管日志附件（F 批次），不接受任意文件路径 |
| GET /core | 无 | installed、version、previous_version |
| POST /core/check | 无 | 停止时检查官方稳定版，返回可用版本 |
| POST /core/install | version | 安装或升级到已核实的官方版本，返回本地版本状态 |
| POST /core/restore | confirm、previous_version | 恢复指定的本地上一版，备份变化时拒绝 |

`management` 只取 running 或 stopped。`process` 表达实际进程状态，`operation` 独立表示进行中的操作，空闲时为 null。控制接口查询失败时仍返回可取得的管理数据，control 标明异常。generation 标识本次运行，停止且没有进程时为空。

## 3. 业务对象与命令

下表中根路径支持 GET 列表和 POST 创建，单项路径 `/{id}` 支持 GET 详情和 PUT 编辑。路由按入站 ID 定位。所有删除统一走第 4 节的预览端点。包含完整成员列表的 PUT 一次替换成员及顺序。

| 根路径 | 主要写入字段 | 附加限制 |
|---|---|---|
| /subscriptions | name、url、include_terms、exclude_terms | 创建需 URL，编辑省略 URL 保留原值。读取只返回遮蔽后的地址、用量和时间字段 |
| /nodes | yaml | 只允许写自建节点。列表支持 name、source、protocol、health 筛选。订阅节点详情不返回凭据 |
| /inbounds | name、kind、listen、port、auth | 认证参数按协议提交，编辑省略 auth 保留原值。类型变化须重新明确认证配置 |
| /outbounds | name、kind、node_ids、default_node_id | DIRECT 只读。node_ids 顺序代表优先级，AUTO 无默认值 |
| /routes | inbound_id、target | PUT 不能更换入口。target 为显式直连或用户出站引用 |

已登录用户编辑自建节点时，通过 `GET /nodes/{id}?include_yaml=true` 在详情中读取 `yaml`。默认详情和订阅节点始终省略该字段。含 YAML 的响应标记 `Cache-Control: no-store`。入口及订阅的凭据更新不回显明文。列表、错误、日志及变更预览不包含认证材料。

| 方法与路径 | 请求 | 行为 |
|---|---|---|
| POST /subscriptions/{id}/refresh | 无 | 运行或停止均可，只更新元信息 |
| POST /subscriptions/{id}/sync-preview | 无 | 停止时生成同步预览 |
| POST /nodes/validate | yaml | 停止时检查单对象，返回公共属性和校验结果，保存时仍复核 |
| POST /nodes/test | scope，按范围提供 node_ids 或 outbound_id | 运行时人工检测，返回 generation 和 items，每项含 node_id、health、delay_ms、checked_at、error |
| PUT /outbounds/{id}/selection | node_id、generation、inbound_ids | 仅 MANUAL。返回 current_node_id、default_node_id、applied、persisted |
| POST /deletions/preview | resource、id | resource 限上述五类资源，路由使用入口 ID。返回删除预览 |
| POST /previews/{token}/confirm | 无 | 按原预览整体提交，返回受影响对象的数量 |
| DELETE /previews/{token} | 无 | 取消本会话预览，不修改业务数据 |

选择节点时原样提交打开弹窗时的 `generation`（停止时为 null）和该出站的 `inbound_ids`（未绑定为 []）。两项必填，与当前状态不符返回 409 `state_conflict`，客户端重新查询后再选择。

检测 scope 可取 `all`、`selected`、`outbound`。all 不带其他参数，selected 只带非空 node_ids 数组并按首次出现去重，outbound 只带有节点池的 outbound_id。部分失败时逐项返回，控制渠道整体不可用时返回服务错误。涉及自动替换默认节点等影响的编辑操作也返回预览，客户端以响应中的 `preview_token` 识别。

### 对象详情与状态字段

| 对象 | 主要读取字段 |
|---|---|
| subscription | id、name、url_masked、include_terms、exclude_terms、upload_bytes、download_bytes、total_bytes、expires_at、refreshed_at、synced_at、node_count |
| node | id、name、subscription_id、source_name、type、server、port、health、checked_at、delay_ms、error。自建来源 ID 为 null |
| inbound | id、name、kind、listen、port、auth_configured、bound。未绑定不代表 DIRECT |
| outbound | id、name、kind、node_ids、default_node_id、current_node_id、inbound_ids、all_unavailable。DIRECT 使用内置目标，无用户出站 ID |
| route | inbound_id、target。未绑定入口从入站列表取得，不构造虚假路由 |

状态摘要包含 subscriptions、inbounds、outbounds、nodes，以 ID 关联。health 取 available、unavailable 或 unknown。没有当前数据时延迟为空，全部成员明确失败才把 all_unavailable 设为 true。DIRECT、无当前选择和查询失败分别通过目标类型、绑定关系与 control 区分。

入站 auth 为按协议区分的对象。HTTP、SOCKS5、Mixed 使用 users 数组，每项含 username、password。Shadowsocks 使用 cipher、password。VMess 使用 users 数组，每项含 username、uuid、alterId。无认证的本地 HTTP 类或 SOCKS5 测试入口显式传空 users。默认不返回可复用的认证数据。

### 示例

创建 MANUAL，成员顺序与默认选择分别表达。

```json
{"name":"家用","kind":"manual","node_ids":[101,102],"default_node_id":102}
```

创建路由时，以下两类目标必须显式区分。

```json
[
  {"inbound_id":1,"target":{"kind":"outbound","id":7}},
  {"inbound_id":4,"target":{"kind":"direct"}}
]
```

上例每个对象分别提交一次。禁止把省略或无效的 target 当作直连。

## 4. 预览、并发与错误

同步、删除或级联变更返回以下结构。示例对应 [04 的跨订阅关系](04-data-model.md)，删除来源 1。

```json
{
  "preview_token":"example-only",
  "action":"delete_subscription",
  "counts":{"added":0,"changed":0,"removed":1,"skipped":0},
  "nodes":{"added":[],"changed":[],"removed":[{"id":101,"name":"美国01"}],"skipped":[]},
  "default_changes":[{"outbound_id":7,"from":101,"to":102}],
  "removed_outbound_ids":[8],
  "removed_route_inbound_ids":[3]
}
```

同步操作的 action 为 `sync_subscription`。新增项含 name，修改项含 id、name 和变化字段路径 fields，删除项标明 reason，跳过项含从 1 开始的 position、可用的 name 和 reason。过滤项仅在导致旧节点删除时列出。确认返回四项计数及删除影响。Refresh 不消费预览。

删除与节点池级联变更的响应另含 `summary`，用纯文本展示目标和影响，客户端直接显示。预览自创建起 10 分钟有效。确认不接受修改后的差异数据。原会话失效、基础数据或校验版本变化、令牌过期均不得提交。若确认响应丢失，先重新读取业务数据。令牌不可重复消费。

| HTTP 状态 | code 示例 | 客户端动作 |
|---|---|---|
| 401 / 403 | unauthenticated / forbidden | 重新登录或拒绝请求 |
| 404 | not_found | 刷新列表 |
| 409 | state_conflict、preview_stale、port_conflict | 展示当前状态、要求重新预览或定位冲突项 |
| 422 | invalid_input、invalid_config | 指明字段或候选位置，保留编辑内容 |
| 502 / 503 / 504 | upstream_failed、core_unavailable、timeout | 区分上游、控制接口和超时，重新查询实际状态 |
| 500 | persistence_failed | 展示保存失败，保留已知的实际执行结果 |

切换后保存失败时的错误示例：

```json
{"error":{"code":"persistence_failed","message":"已切换，默认节点保存失败","applied":true,"persisted":false,"current_node_id":101,"default_node_id":102}}
```

无法判断是否已切换时，applied 和 current_node_id 使用 null，提示用户重新查询。内核原始输出、堆栈和凭据不得放入错误消息。
