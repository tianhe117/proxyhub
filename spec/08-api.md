# 08 Web 管理接口

本章定义同源接口。A～F 实现如下接口。页面行为见 [02](02-frontend-requirements.md)，变更及选路规则见 [07](07-business-services.md)。示例 ID 和时间仅用于说明。

## 1. 公共约定

页面使用 GET /login、/dashboard、/subscriptions、/nodes、/inbounds、/outbounds、/routes、/logs、/settings。根路径按登录状态跳转。未认证页面跳转登录，API 和下载返回 401。手机宽度下访问桌面专用页由页面转至出站。跳转到指定出站使用 /outbounds#outbound-3，按 ID 展开并定位。

以下接口省略前缀 `/api`。请求和响应使用 JSON，日志下载除外。路径中的 {id} 为对象 ID。列表返回 items 和 revision，详情返回单个对象。时间使用带时区的 ISO 8601 字符串，流量为字节，间隔及超时为秒，延时为毫秒。无值用 null，未知结果另给状态。敏感响应禁止缓存。

| HTTP | 含义 |
|---|---|
| 200、201 | 查询、更新、删除或新建成功。操作结果仍须读取 status |
| 202 | 已受理。退出程序直接返回 exiting，其他操作返回 task_id。轮询 GET /tasks/{id}，禁止自动重复提交 |
| 401、403 | 未登录或会话失效、防伪校验失败 |
| 404、409 | 对象或任务不存在、引用冲突、确认过期、端口冲突或运行条件变化 |
| 422 | 参数、订阅或节点校验失败，返回对应字段或条目位置 |
| 500、503 | 保存或执行异常、内核或依赖不可用。附已完成步骤及恢复情况 |

配置读取返回 revision 和对应的 ETag，基于旧值的修改和删除用 If-Match 携带该版本。冲突返回 409 stale_revision，刷新后重选。PATCH 只改提交字段。请求体中未声明的字段拒绝。错误仅返回可展示内容，不回显请求体、密钥、订阅地址、原始 YAML 或内核输出。

需确认的运行操作先向 POST /impact 提交 method、path 和 body，服务端复用操作校验并返回 confirmation、影响对象、连接提示及目标版本。确认后将一次性凭据放在 X-Confirmation 请求头，服务端核实会话、目标、参数、配置版本与实例代次。范围变化返回 409 stale_confirmation。取消不执行。普通删除、解绑由页面确认并用版本保护。修改入站、绑定、成员及类型时，编辑页用 /impact 返回的范围就地提示，不额外增加确认弹窗。同步直接执行，无预览或二次确认。

运行操作的请求示例为 POST /impact，正文为 `{"method":"PUT","path":"/outbounds/2/selection","body":{"node_id":11}}`。返回的 affected.inbounds 列出 #1 和 #2，用户确认后向 PUT /outbounds/2/selection 发送同一 body。

任务返回 id、status、stage、total、completed、items 和 result。status 取 queued、running、success、partial、failed、unknown。终态结果与同步操作共用结构，含 message、affected、errors 和可用的实际状态。部分成功逐项列明，未知只允许重新查询。任务保存在内存中，应用重启后通过业务对象核对结果。

dashboard 额外返回 inbounds、outbounds、nodes、subscriptions 脱敏快照，保证两端展示同一版本。nodes 列表按来源分组，组内数组名为 nodes。GET /session 返回当前 revision。已有对象的编辑、移动、选择及删除需要 If-Match。运行中的 MANUAL 仅改默认时，selection 和 members 都要提交确认。服务停止同样要确认。impact 路径不含 /api，令牌有效期 180 秒，执行时消费。保存只改变成员集合时按差异应用，changed 中 0 表示自建 Provider，-N 表示订阅 #N 的 Provider，正数为 Gateway 出站 ID。手动检测任务 items 中每项以 status 和 health 反馈，单项失败时查看 result.errors。

### E 批运行字段

- dashboard 增加 auto_interval，固定 5。出站含 failure_count、failure_threshold、all_failed 和 switch_warning。阻断或未确认时 current_node_id 为空。自动选路不写 default_node_id。health.source 取 manual、scheduled 或 null。
- PUT /settings/health 要求完整八项，返回 cleared 和 reset_outbound_ids。AUTO 的 selection 及仅改保底的 members 仅更新保存值。PATCH 转换预检失败保留原状态，重启失败返回 HTTP 200、status=partial、saved=true、listening=false、item 和 message。
- POST /service/disconnect-all 先按同一路径请求影响确认。任务返回 gateways、service_enabled 和 errors，失败项包含 outbound_id、message。部分失败时 status=partial。restart-all 同样先确认，返回 providers、gateways、instances（正数为 Gateway，自建为 0，订阅为负 ID）及 core。

## 2. A 批 · 账号、设置与日志

仅登录接口允许匿名调用。登录仅接受 application/json（否则返回 415），成功设置随机会话 Cookie，使用 HttpOnly、SameSite=Strict，HTTPS 下启用 Secure。服务端内存保存会话，登录与会话查询返回 csrf_token，后续写请求校验 X-CSRF-Token。退出撤销当前会话，改账号撤销全部会话。收到 401 清理敏感表单并返回登录页，不重放请求。

| 方法与路径 | 请求 | 返回 |
|---|---|---|
| POST /login | username、password | username、csrf_token。失败 401 invalid_login，统一提示账号或密码错误 |
| GET /session | 无 | username、csrf_token |
| POST /logout | 无 | status，清除 Cookie |
| PUT /account | username、current_password、new_password、confirm_password | 验证当前密码和两次新密码。失败 422，原会话保留。成功返回 status 和 login_required=true |
| GET /settings | 无 | revision、管理状态、Web 监听、守护及 AUTO 周期、health、core、username、can_exit（管理进程支持页面退出时为 true） |
| PUT /settings/health | 完整八项，见下例 | 新 revision、实际 health、清除结果的节点数及重置计数的出站 ID。非法字段整次拒绝 |
| GET /logs | 可选 type、q、before_id、limit。默认最近 100 条 | items 按事件 ID 倒序，含 id、time、type、message、对象 ID。返回匹配总数 total 和 next_before_id |
| GET /logs/download | 无筛选 | text/plain 附件，包含当前保留的全部脱敏日志，失败返回 JSON |

日志 type 取 subscription、validation、instance、health、switch、connections、core、system。q 对脱敏文字和对象 ID 做子串匹配，与 type 同时生效。时间显示到秒。设置页默认值按钮只回填表单。以下为健康设置请求体，范围见 [01 SET-02](01-system-requirements.md)。

```json
{
  "url": "https://www.gstatic.com/generate_204",
  "timeout": 5, "expected_status": 204,
  "current_interval": 15, "standby_interval": 60, "ungrouped_interval": 300,
  "failure_threshold": 3, "max_concurrency": 10
}
```

例如提交 timeout=0 时返回 HTTP 422，原设置继续生效。

```json
{"status":"failed","code":"invalid_field","field":"timeout","message":"超时须为 1～30 秒","saved":false}
```

## 3. 仪表盘、入站与路由

| 方法与路径 | 请求与返回 |
|---|---|
| GET /dashboard | service_enabled、service_state、core、providers、gateways、stats、subscriptions、routes、errors。实例统计含运行数和总数，四项统计含总数及 02 §6 的次要统计 |
| GET /inbounds、GET /inbounds/{id} | 名称、协议、端口、脱敏认证方式、非敏感协议参数、绑定出站和监听状态 |
| POST /inbounds、PATCH /inbounds/{id} | name、protocol、port、options。新建默认 mixed，编辑不接受绑定或监听 IP。返回保存对象及受影响实例 |
| DELETE /inbounds/{id} | 有绑定返回 409 referenced 和引用列表 |
| GET /routes | 每个入站一行，含未绑定、空池和停服。与仪表盘共用结构 |
| PUT /routes/{id} | id 为入站 ID，body 为 outbound_id，null 表示解绑。返回该行及新旧出站影响 |

options 仅提交当前协议字段。http、socks5、mixed 的 auth 取 none、set、keep，set 需 username、password。socks5、mixed 和 shadowsocks 支持布尔字段 `options.udp`。新建或切换协议时省略该字段默认为 `false`，显式传 `true` 才开启。同协议 PATCH 省略该字段时保留原值。shadowsocks 需 cipher、password，算法限定 [02 §9.4](02-frontend-requirements.md) 五项。vmess 需 uuid、非负整数 alter_id、network（tcp 或 ws），仅 ws 传以 / 开头且无空白的 ws_path。相同协议编辑时 SS 密码或 VMess UUID 留空保留，新建或更换协议时必须提供。

服务状态区分 running、stopped、no_core、idle、partial。路由的监听与实际出口分开表达。出口状态取 unbound、empty、stopped、direct、selected、blocked、failed、unknown。只在确认时高亮当前节点。示例为 AUTO 已离开保底的路由行。

```json
{
  "inbound":{"id":1,"name":"客厅","protocol":"mixed","port":7890},
  "listening":true,"outbound":{"id":3,"name":"自动代理","type":"AUTO","default_node_id":12},
  "exit":{"state":"selected","current_node_id":10,"name":"A","source_id":4,"source_name":"甲"},
  "health":{"state":"success","latency_ms":128},"reason":null
}
```

## 4. 订阅、节点与检测

| 方法与路径 | 输入及结果 |
|---|---|
| GET /subscriptions | 名称、域名、include、exclude、reset_cycle_months、节点数、上传／下载／总量、到期时间、刷新和同步时间及错误、Provider 状态 |
| GET /subscriptions/{id} | 订阅列表的单项字段及 note |
| POST /subscriptions | name、url、include、exclude、reset_cycle_months。关键词用文本，创建时不接受 note。返回脱敏对象 |
| PATCH /subscriptions/{id} | 可按需更新创建字段及 note。URL 留空保留原地址。返回脱敏对象，不含 note |
| POST /subscriptions/refresh-all | 无业务参数，202 返回 task_id。仅刷新元信息，已有批次运行时返回 409 busy |
| POST /subscriptions/{id}/refresh | 202，仅读响应头，返回更新后的元信息和刷新时间 |
| POST /subscriptions/{id}/sync | 202，结果含 added、updated、removed、skipped、skipped_items、affected、empty_outbound_ids。失败含 stage 和原配置保留情况 |
| DELETE /subscriptions/{id} | 校验全部所属节点引用后删除，返回停止结果 |
| GET /nodes | 返回全部来源分组，包括空组。自建 source_id 为 self，订阅用整数。客户端按名称或 ID、来源、协议和健康筛选 |
| GET /nodes/{id} | id、name、source_id、source_name、protocol、server、port 或 port_range、health、关联出站。health 含状态、时间、来源、延时和脱敏原因 |
| GET /nodes/{id}/yaml | 仅主动编辑自建节点时返回 yaml，退出编辑清除。订阅节点拒绝 |
| POST /nodes/validate、POST /nodes、PUT /nodes/{id} | 输入单映射 yaml。分别校验、新建和替换自建节点，保存时再次校验，返回校验结果或脱敏对象 |
| DELETE /nodes/{id} | 仅未引用自建节点可删 |
| POST /checks | 202，scope 取 nodes、source、outbound、all，分别附 node_ids、source_id、outbound_id 或无附加字段。单项用单元素数组 |

流量重置周期（SUB-10）字段 `reset_cycle_months` 只接受 JSON 整数 1、3、6、12 或 null。POST 省略时默认 null，PATCH 省略时保留原值，显式传 null 清除周期。非法值拒绝保存。列表、详情、保存响应和 GET /dashboard 的 subscriptions 均返回该字段。前端结合 expire 计算提示。

订阅备注（SUB-11）仅在 GET /subscriptions/{id} 的返回对象中增加 `note`。列表、仪表盘、保存响应和任务结果均不含该字段。POST 创建时默认空字符串。PATCH 可提交最多 500 个字符的多行字符串，省略保留原值，空字符串清除，拒绝 null 和其他非字符串。

订阅列表和详情的公共字段含 id、name、domain、include、exclude、reset_cycle_months、node_count、upload、download、total、expire、expiry_state、refreshed_at、synced_at、refresh_error、sync_error、summary、provider、busy。expiry_state 为 unknown、valid、soon 或 expired。provider 为 inactive、running 或 failed。域名不含端口或路径。列表、详情及任务均不返回 url、raw、environment 或节点凭据。dashboard 的 stats.subscriptions.failed 统计最近同步失败的来源数量，刷新失败另列。

批量刷新通过 GET /tasks/{id} 查询。total 为受理时的订阅总数，completed 包含成功、失败和跳过项。items 按 subscription_id 标识来源，完成项的 status 为 success、failed 或 skipped，失败及跳过项附脱敏原因。result 中 succeeded、failed、skipped 分别给出数量。无订阅时以总数 0 成功结束。全部成功返回 success，全部失败返回 failed，混合结果或全部跳过返回 partial。完成后重读 GET /dashboard。订阅概览使用现有 subscriptions 字段，不因读取快照触发外部请求。

单个订阅刷新和同步的 202 响应只含 task_id，轮询读取 result。成功含最新元信息、revision 和 changed，页面再读快照。重复任务返回 409 busy，缺内核同步返回 503 no_core。同步失败示例如下。preserved 指本次任务没有提交候选配置。运行回滚情况见 message 和 unrecovered，过期任务不覆盖其他用户操作。

```json
{"status":"failed","code":"invalid_field","stage":"校验","saved":false,"preserved":true,"message":"校验失败，过滤或校验后没有有效节点"}
```

检测任务 items 按 node_id 返回排队、检测中或已完成状态和最新结果，逐项更新进度。整组和全部操作不传页面筛选。同步的 skipped_items 使用从 1 开始的原文列表位置、原名和脱敏原因。示例为同步成功并清理空池。

```json
{"status":"success","added":1,"updated":1,"removed":1,"skipped":1,
 "skipped_items":[{"position":4,"name":"E","reason":"协议不支持"}],
 "affected":[{"id":2,"name":"日常"},{"id":3,"name":"自动"},{"id":5,"name":"备用"}],"empty_outbound_ids":[5]}
```

## 5. 出站与选择

| 方法与路径 | 输入及结果 |
|---|---|
| GET /outbounds、GET /outbounds/{id} | id、name、type、members、default_node_id、current_node_id、关联入站、运行状态、全组告警、连续失败数和阈值。成员按顺序附来源及健康结果 |
| POST /outbounds | name、type（默认 MANUAL）、node_ids、default_node_id。允许空池 |
| PATCH /outbounds/{id} | name 或 type。类型互转失败分别返回已保存类型及实际监听状态 |
| PUT /outbounds/{id}/members | node_ids、default_node_id。增删保留原成员相对次序，新增追加。仅改运行中 MANUAL 默认也走切换确认 |
| POST /outbounds/{id}/move | node_id、direction（up 或 down）。相邻移动一步，返回新顺序和 revision，越界拒绝 |
| PUT /outbounds/{id}/selection | node_id。运行中 MANUAL 经确认后切换，未运行设默认。AUTO 只允许设置保底 |
| DELETE /outbounds/{id} | 有绑定则拒绝，返回引用入站 |

DIRECT 只读。MANUAL 切换前 /impact 返回目标和所有受影响入站。已切换但清理失败的 200 响应示例如下。

```json
{"status":"partial","current_node_id":11,"default_node_id":11,"saved":true,
 "errors":[{"outbound_id":2,"code":"cleanup_failed","message":"已切换，旧连接清理失败"}]}
```

若保存失败，返回 saved=false、实际 current_node_id 和原 default_node_id。无法核实切换时返回 status=unknown、current_node_id=null 和原默认值。引用冲突示例如下。

```json
{"status":"failed","code":"referenced","message":"请先移除成员","references":[{"type":"outbound","id":3,"name":"自动代理"}]}
```

## 6. 服务控制与版本

| 方法与路径 | 输入及结果 |
|---|---|
| POST /system/exit | 空对象。先对同路径 POST /impact，提交一次性 X-Confirmation。校验登录、防伪令牌和确认范围。202 返回 status=exiting，不创建轮询任务。重启后旧会话失效 |
| POST /service/{action} | start、stop、restart-all、disconnect-all。除 start 外先确认范围。202，终态含服务开关、实际实例数、失败对象及原因 |
| GET /core | installed、version、previous_version、可用操作和当前任务 ID |
| POST /core/{action} | install、upgrade、downgrade。安装或升级可指定 target_version，省略时解析发布目标。降级限唯一上一版。确认时固定目标及影响，202 返回任务 ID |

内核任务按下载、检查、停止、替换、恢复阶段报告进度。无上一版禁用降级。替换成功但恢复不完整时返回 partial、实际版本和失败对象。无内核时同步、需内核校验的保存和检测返回明确原因，页面仍允许维护其他配置。日志下载、任务查询和所有管理读取均检查会话。

版本操作先向 POST /impact 提交 method=POST、path=/core/install、/core/upgrade 或 /core/downgrade 和对应 body。可选 target_version 格式如 v1.19.36。返回 affected.target_version，确认凭据同时固定下载目标和摘要。原样提交 body 并携带 X-Confirmation。任务运行时 GET /core 的 actions 为空，task_id 可继续轮询，结束后为 null。下载期间状态变化会在停实例前拒绝过期操作。任务失败通过 result.message 提示，替换完成后检查 result.core 与 errors。
