# 04 数据模型

依据 [03 架构设计](03-architecture.md) 第 5 章。业务记录使用 SQLite，设置保存在独立文件，进程状态、会话和预览仅在内存中维护。

## 1. 关系与标识

```mermaid
erDiagram
    SUBSCRIPTION o|--o{ NODE : supplies
    NODE ||--o{ MEMBER : reused
    OUTBOUND ||--|{ MEMBER : orders
    INBOUND ||--o| ROUTE : binds
    OUTBOUND o|--o{ ROUTE : targets
```

- API 使用正整数 ID。名称只作展示及订阅内匹配。普通改名不改 ID，订阅节点改名按删除和新增处理。自建节点的来源为空。不同订阅可以有完全相同的节点名称。
- 路由由入站 ID 唯一标识。无路由行表示不监听。target_kind 对应 API 的 target.kind，只有显式写入 direct 才允许直连。
- 节点池用关联表表达，位置从 1 起按升序读取，允许有间隔。MANUAL 的默认节点与位置独立。AUTO 不保存默认值或当前节点。

## 2. 建库基线

每个连接打开外键检查。首次初始化在空库事务中建表，读取既有库时核对 `user_version`。版本不匹配不得删库重建。下列 SQL 可直接在空 SQLite 数据库执行。

```sql
PRAGMA foreign_keys = ON;
BEGIN;
CREATE TABLE subscription (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL CHECK(length(trim(name))>0),
  url TEXT NOT NULL,
  include_terms TEXT NOT NULL DEFAULT '',
  exclude_terms TEXT NOT NULL DEFAULT '',
  upload_bytes INTEGER, download_bytes INTEGER, total_bytes INTEGER,
  expires_at INTEGER, refreshed_at INTEGER, synced_at INTEGER
);
CREATE TABLE node (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  subscription_id INTEGER REFERENCES subscription(id) ON DELETE RESTRICT,
  name TEXT NOT NULL COLLATE BINARY CHECK(length(trim(name))>0),
  params_json TEXT NOT NULL,
  UNIQUE(subscription_id,name)
);
CREATE TABLE inbound (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('http','socks','mixed','shadowsocks','vmess')),
  listen TEXT NOT NULL,
  port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
  auth_json TEXT NOT NULL,
  UNIQUE(listen,port)
);
CREATE TABLE outbound (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('manual','auto')),
  default_node_id INTEGER,
  CHECK((kind='manual' AND default_node_id IS NOT NULL) OR
        (kind='auto' AND default_node_id IS NULL)),
  FOREIGN KEY(id,default_node_id) REFERENCES member(outbound_id,node_id)
    DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE member (
  outbound_id INTEGER NOT NULL REFERENCES outbound(id) ON DELETE CASCADE,
  node_id INTEGER NOT NULL REFERENCES node(id) ON DELETE RESTRICT,
  position INTEGER NOT NULL CHECK(position>0),
  PRIMARY KEY(outbound_id,node_id),
  UNIQUE(outbound_id,position)
);
CREATE INDEX member_by_node ON member(node_id);
CREATE TABLE route (
  inbound_id INTEGER PRIMARY KEY REFERENCES inbound(id) ON DELETE CASCADE,
  target_kind TEXT NOT NULL,
  outbound_id INTEGER REFERENCES outbound(id) ON DELETE CASCADE,
  CHECK ((target_kind = 'direct' AND outbound_id IS NULL)
      OR (target_kind = 'outbound' AND outbound_id IS NOT NULL))
) WITHOUT ROWID;
CREATE INDEX route_by_outbound ON route(outbound_id);
PRAGMA user_version = 1;
COMMIT;
```

### 字段约定

| 数据 | 存储及读取规则 |
|---|---|
| 订阅 | URL 保存完整值，仅用于请求。两个关键词字段保留输入文本，匹配时拆分。流量为非负字节数，时间为 UTC Unix 秒，缺少值用 NULL，零流量与未知分开 |
| 节点 | `name` 存原名，`params_json` 存去掉顶层 name 的完整映射，保留 type、server、port、ports 和嵌套参数。按需提取展示字段，避免公共字段与原始参数冲突 |
| 入站 | listen 为规范化 IP。auth_json 保存相应协议的认证对象，结构见 [06](06-mihomo-integration.md)。凭据按需用于生成配置，不在列表中回传 |
| 出站 | 单成员仍有出站记录。默认成员的复合外键在提交时检查，允许在同一事务中先创建出站再写成员 |
| 自建同名 | SQLite 唯一约束允许多个空来源。自建节点用 ID 区分，页面在重名时显示来源和 ID |

配置对象以 UTF-8 JSON 保存。比较时递归按键名排序后序列化，保留列表顺序和标量类型，忽略注释与映射键顺序。不把节点密码做不可逆哈希，内核需要原始凭据。数据库和备份按敏感文件保护。

## 3. 跨表约束和事务

数据库负责引用完整性、成员去重、位置唯一和每入口最多一条路由。服务层在提交前检查以下条件。

1. 每个用户出站至少一名成员，成员存在，MANUAL 默认值在池内。重排可在短事务中删除原成员行再按新顺序写入，避免交换位置触发唯一约束。事务结束前检查全部受影响的池。
2. 先按完整删除集合计算影响，再移除空池出站、改写保留池及其默认值，最后删除节点和订阅。外键级联只执行已预览的关系删除。任何约束或提交失败均回滚。
3. 同一监听地址及端口的精确冲突由唯一键兜底。通配地址、Web 端口等重叠由 [08](08-business-services.md) 在保存前检查。
4. 配置生成在一次读事务内取完整快照，取完即释放。业务写操作由进程内控制锁协调，在短写事务中复核预览依据。预览和事务之间禁止持有数据库连接等待用户。

**例子。** 订阅 1 和 2 分别提供名为“美国01”的节点 101 和 102。出站 7 是 MANUAL，顺序为 101、102，默认 101。出站 8 是 AUTO，只有 101。入口 1、2 指向 7，入口 3 指向 8，入口 4 直连。删除订阅 1 后，出站 7 保留 102 并改为默认，出站 8 和路由 3 删除，入口 3 保留，路由 4 仍为 DIRECT。

## 4. 数据库以外的数据

`settings.json` 的字段及生效规则见 [07](07-runtime-control.md)。控制密钥、进程引用、运行周期、当前选择、按地址的检测记录、预览候选数据和登录会话都不进入业务表。进程内维护业务配置修订号，相关写事务成功后递增，Web 重启后丢弃全部旧预览。Refresh 只写元信息，不重写节点或使无关的业务差异失效。
