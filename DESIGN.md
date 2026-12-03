# DESIGN: 云主机容量大屏（单机容量页）

> run_id 20261130-223328 · architect = Fable 5 · 本文件会入库（仓库公开）：不含真实节点名 / IP / 域名 / 容器名 / token。
> 占位约定：域名 `*.example.com` / `*.invalid`，公网 v4 `203.0.113.x`，v6 `2001:db8::/32`，Tailscale `100.64.0.x`，名字一律 `Mock-…`。
> 真实值只存在三处：生产机 `/etc/monitor-collect/*.env`、本机 gitignored 的 `.build/ops/hosts.sh`、`.build/cap-samples/`（真机取样）。
> 权威输入：`SPEC.md`（grill 拍板，不重开）、`design/BRIEF-vultr-capacity.md`（红线 §4、不做 §5、验收 B1–B9）、冻结 UI 契约 `design/mockups/v2.html`（顶部虚线"稿件演示"条不是成品的一部分）、`CONTEXT.md` 术语。

## 0. Task tier & Skill Manifest
- Tier: **CRITICAL** — 在共享生产机上新增一个 **root 身份的常驻定时采集单元**（新服务）+ 后端 schema（3 张新表）+ 新 API + 新整页 + 生产部署；采集器给出"公网可达"这种带安全含义的结论。未触及认证/支付/数据迁移，现有符号改动 < 10 个（`api_ingest`、`merged_servers`、`api_server_detail`、`Store.__init__/SCHEMA`、`Shell/router`、`ServerCard`、`Detail` 顶栏）。
- Skills: `cmm`, `codebase-memory`, `ponytail-review`（MANDATORY-INFRA）；`ui-ux-pro-max`（唯一 UI 权威，T5）；`ecc:python-patterns`（stdlib 采集器 + FastAPI 小改，T1–T4）；`security-review`（全局硬规则：代码触及 token / env / 输入处理 → T6 部署前对采集器、安装器、ingest 分支过一遍；不可用时退 `ecc:security-review`）。**其余一律不用**（无 Docker/Postgres/Redis 构建类技能——本任务只读它们的元数据；无 ECC 前端技能；无内容技能）。
- Planned advisor consults: **2**（① T3 完成后、T4/T6 之前的中途评审：防火墙推断的可靠性 + 只读保证，带真机样本回放结果；② 完工核签）。
- cmm：`.cmm/REPORT.md`（2026-10-08）已读；图谱已索引（项目名 `F-claude-code-2026-server-moinitor`），本设计的影响面用 `trace_path` 核过（见 §2.5）。新文件收尾 `/cmm` 后入图。
- ui-ux-pro-max：已通过 Skill 加载并对照其规则库（`ux-guidelines.csv` / `web-interface.csv`）；架构阶段没有 shell，`search.py` 未运行——UI 契约已冻结，不需要再生成设计系统；T5 实现时可按清单调用它查 `--domain ux` / `--stack react`。

## 1. Goal
大屏新增只读的**容量大屏**独立整页 `#/capacity/<id>`（只有带容量数据的那台云主力机有入口），1:1 实现冻结稿 v2 的七个区块（一眼结论 / 资源余量 / 流量与带宽 / 项目 + 孤儿 / IP 地址 / 58XX 端口块账本 / 监听端口），回答简报 §3 的六个问题。数据由该机上一个**只读采集器**自动发现并串联（nginx vhost → 反代端口 → 容器 / PM2 / 进程）、本机探测域名健康与证书、统计各项目资源与库大小、推断每个监听端口的绑定范围与公网可达、上报网卡计数器；后端只加 **1 个 GET 路由 + 字段**，按自然月累计流量。现有每分钟推送、`/api/servers`、`/api/servers/{id}` 的既有字段和其余 19 个节点**零变化**。验收 B1–B9 全部有效。

## 2. Current real flow（读源码 + cmm 图谱，无猜测）

### 2.1 采集器 `agent/collect-linux.py`（679 行，stdlib，全舰队 Linux 节点共用）
- `main()` L632–674：读 `MONITOR_URL/TOKEN/SERVER_KEY` → 组载荷（`disks/pools/containers/services/network/logs/system/runtimes/storage_summary/capabilities`）→ `http_json` POST `/api/ingest` → `process_actions()`。
- 云主力机上以 **root** 运行：`deploy/monitor-collect.service`（oneshot，无 `User=`）+ `monitor-collect.timer`（`OnUnitActiveSec=60s`，`RandomizedDelaySec=10s`），env 在 `/etc/monitor-collect/env`。每次运行是全新进程 → 没有任何跨次状态。
- 今天完全没有的数据：项目归属、端口监听、防火墙、域名健康、证书、每容器资源、目录/库大小。`collect_containers()` L208–223 只有 `name/state/status`；`collect_network()` L244–271 给出每网卡**累计**计数器（已排除 `lo/veth/br-/docker/virbr`）但没人累计成"本月"。
- cmm 热点：`run`（fan-in 11）、`_probe_cmd` 与 `collect-macos.py` "keep in sync"。**本设计不改这个文件。**

### 2.2 后端 `backend/main.py` / `store.py` / `nezha.py`
- `/api/ingest` L285–296：Bearer 校验（`check_ingest_auth` L93–99，`hmac.compare_digest`）→ `server_key` 为空则 400 → `store.save_ingest(server_key, payload)`（`store.py` L73–81：**每个 key 整包覆盖**）。
- `merged_servers()` L163–173：`store.load_all_ingest()` 把**所有节点的 ingest 载荷全部 JSON 解析一遍**；它被 `/api/servers`（L176）和 `/api/live` 的**每一次 WS 广播**（L299–313）调用 → 热路径，不能往 `ingest` 表里塞大文档。
- `/api/servers/{id}` L181–193：原样返回 `ingest`。`/api/servers/{id}/history` L196–199：`metrics` 表（`nezha.py` L201–219 每 15 s 写一行，保留 48 h：`cpu/mem/disk/net_in/net_out/load1/temp`）。
- 路由现状：顶层 GET ×4、POST ×4（`actions` 入队 / `claim` / `result` / `ingest`）、WS ×1；SPA 兜底 GET 缩进在 `if STATIC_DIR.is_dir():` 里（L316–324，必须排在最后）。
- 服务器行来自哪吒快照 `summarize_server()`（`nezha.py` L82–138，32 个键）+ `has_detail` + ingest 覆盖字段。哪吒的 `transfer_in/out` 是探针启动以来的累计，不按月对齐 → 不能当月流量。
- 生产 `/opt/monitor-dashboard` 非 git 仓库；`backend/nezha.py` 含真实显示名**绝不覆盖**；另有一个只读消费者在用 `/api/servers`、`/api/servers/{id}`。

### 2.3 前端 `frontend/src`
- `main.jsx` L23–32：`createHashRouter`，两条路由（`/`、`server/:id`）；`Shell` L8–21 对非详情页包一层 `.container`。
- `api.js`：`useLiveServers()` L35–92（WS + 轮询兜底，每调用一次开一条 WS）、`fetchDetail`、`fetchHistory`、`formatAge/staleAgeOf`（`staleness.js`，`node --test` 先例）。
- `Overview.jsx` `ServerCard` L35–75：**整张卡片是一个 `<Link>`**（里面不能再嵌链接/按钮）。`Detail.jsx` 顶栏 L248–261 右侧是 `.pad-status-chip` 一组。
- `styles.css` L1–15 的设计 token 与稿件 v2 的 `:root` 完全一致（稿件多 `--mono`、`--track`）；但全局已有同名类 `.container .grid .panel .span-4/8/12 .dot .back-btn .badge .chip .spark .bar`，与稿件里同名类含义不同（例：全局 `.grid` 是自适应卡片网格，稿件 `.grid` 是 12 栏）→ 必须作用域隔离（§3.7）。
- 图表：ECharts 只注册了 Gauge/Line/Pie；稿件的 sparkline 是两条内联 SVG 折线，不需要 ECharts。

### 2.4 部署现状（编排者 2026-11-30 只读 SSH 核实，原样引用，不含真实名）
- 采集器 root + systemd timer 60 s；ufw 启用；`iptables` / `ip6tables` 可用；`pm2` 在 `/usr/bin/pm2`（PM2 应用以 root 跑）；**没有** vnstat。
- Docker 发布的端口绕过 ufw；一个自定义 `docker-port-lockdown` 脚本往 `DOCKER-USER` 链里装规则；Docker 发布端口的 IPv6 走 docker-proxy → INPUT，受 ufw 默认拒绝约束。
- nginx 是宝塔的：vhost 在面板的 vhost 目录下 `*.conf`（约 20 个，另有若干 `.bak`）。
- 共享库容器：一个 pg16、一个 mysql，数据在命名卷；部分项目容器是 `network_mode: host`。
- 大屏后端与采集器在**同一台机器**；5850 仅 Tailscale 可达。放置规则（`~/.claude/infra/SERVERS.md` 规则 3、4）：一项目一端口块、公网生产落这台 → 本设计**不占新端口**（仍是 5850；开发假哪吒用本项目块内的 5851，仅本机回环）。

### 2.5 影响面（`trace_path`）
- `save_ingest` ← 仅 `api_ingest`；`load_all_ingest` ← `merged_servers` ← `api_servers`、`api_live`；`load_ingest` ← `api_server_detail`；`useLiveServers` ← `Detail`、`Overview`。
- 本设计触碰的既有符号：`api_ingest`（加一个前置分支）、`merged_servers` / `api_server_detail`（各加一行 `has_capacity`）、`Store`（加表和方法，不改旧方法）、`Shell/router`、`ServerCard`、`Detail` 顶栏、`styles.css`（追加入口样式）。**不碰** `_overlay_storage` / `_overlay_ingest_liveness`（cmm 热点）、`nezha.py`、任何现有采集器。

## 3. Chosen solution

### 3.1 YAGNI 台阶落点
总体落点：**第 6 级（新代码但最小）**——仓库里没有任何"发现/串联/推断"的代码可复用，也没有 stdlib 之外允许引入的库；但每个子项都先用了更便宜的台阶：

| 子项 | 落点 | 为什么更便宜的台阶不行 / 用了哪一级 |
|---|---|---|
| 传输与鉴权 | **2 复用**：现有 `POST /api/ingest` + Bearer，加 `kind` 判别 | 新 POST 路由被 SPEC 禁止；复用即零新路由 |
| CPU 当前值 / 24h 峰值 / 实时进出 / 1h 曲线 | **2 复用**：哪吒实时行 + `metrics` 表 + `fetchHistory` | 自己采 `/proc/stat` 是重复造轮子 |
| 每容器 CPU/内存 | **3 平台能力**：`docker stats --no-stream`（文档化格式） | 自己读 cgroup 文件要猜 v1/v2 与驱动路径 |
| 监听端口 / 地址 / 防火墙规则 | **3**：`ss`、`ip -j addr`、`iptables-save`、`ip6tables-save` | — |
| 证书剩余天数 | **3**：stdlib `ssl` 握手里直接拿 `notAfter` | `openssl` 子进程、读证书文件都更重 |
| 额度 / 带宽 / 共享容器名 / 预留表 | **4 配置**：采集器 env + 一份所有者维护的文件 | 写死或自动猜都会说谎 |
| 月流量 | **6**：后端 ~40 行按计数器差累计 | vnstat = 装包（红线 7）；云厂商 API 被排除 |
| 公网可达 | **6**：有界三值走链器（~200 行纯函数） | 见 §4；第 7 级"完整 netfilter 模拟器"被否决 |
| 项目串联 | **6**：纯函数（nginx 小解析器 + 连通分量） | 无现成代码 |
| 页面 | **6**：稿件 CSS 原样搬入并加作用域 + 纯函数模型 | 现有 Detail 组件是平板外壳布局，不可复用 |
| 明确**删掉**的 | **1** | 容量文档历史、告警、云 API、测速、vnstat、cgroup 直读、每域名展开表、端口别名表、"本大屏"自识别、TLS 失败后的非校验重试、流量回填 |

### 3.2 总体结构与接缝
```
云主力机（root）
  monitor-collect.timer ──> collect-linux.py ──POST /api/ingest（基础载荷）──┐          【原样不动】
  monitor-capacity.timer ─> collect-capacity.py ─POST /api/ingest {kind:"capacity"}─┤   【本次新增，仅此机】
        ├ capacity_discovery.py  纯函数：各命令输出解析 + 串联 + 组装容量文档
        ├ capacity_firewall.py   纯函数：iptables-save 解析 + 三值走链
        └ <StateDirectory>/capacity-cache.json   探测层 300 s / 大小层 3600 s 的磁盘缓存
同机后端（monitor 用户）                                                       │
  api_ingest ──kind=="capacity"──> capacity.ingest_capacity ──> 表 capacity / traffic_daily / traffic_last
  GET /api/servers/{id}/capacity ──> capacity.capacity_response（文档 + 月流量 + 24h 峰值）   【唯一新路由】
  merged_servers / api_server_detail：每行多一个 has_capacity
前端
  #/capacity/:id ─> Capacity.jsx + CapacityTables.jsx ─> capacityModel.js（纯推导）
                    数据：fetchCapacity（30 s）+ useLiveServers（实时 CPU/网速）+ fetchHistory(1h)
```
深模块与删除测试：
- **`build_doc(facts, now)`**（discovery）：一个函数吃"已解析的事实"，吐完整容量文档。串联、归属、聚合全藏在里面。删掉它，复杂度会散到外壳和前端 → 保留。
- **`port_reach(...)`**（firewall）：一个函数回答"这个端口这个地址族对公网的结论"。走链细节全部内藏。
- **外壳 `collect-capacity.py`** 只做 I/O：跑白名单命令、读 `/proc`、分层缓存、推送。
- **真接缝**只有两个，且都已存在或有两端实现：① `/api/ingest` JSON（现在第四种载荷）；② 容量文档 schema 1（生产者 = 采集器 / 开发种子；消费者 = 后端 / 前端）。不新建任何 port/interface 抽象。
- **可执行契约**：`backend/capacity_mock.json` 就是 schema 的样例，采集器测试做键集对齐、后端测试拿它入库、前端测试拿它推导——三方对同一份文件。

### 3.3 契约 A：容量文档（schema 1）
采集器推送体（**故意没有顶层 `server_key`**：旧后端会回 400 "server_key required"，而不是把该节点的 ingest 行覆盖掉）：
```jsonc
POST /api/ingest   Authorization: Bearer <现有 ingest token>
{ "kind": "capacity", "capacity_key": "<节点 key>", "capacity": { ...文档... } }
```
文档（所有字节数为整数字节；未知一律 `null`，绝不用 0 冒充）：
```jsonc
{
  "schema": 1,
  "is_mock": false,                       // 仅开发种子为 true
  "collected_at": 1795996800,             // 快层采集时刻（epoch 秒）
  "probe_at": 1795996620,                 // 探测层最近完成时刻；从未跑过 = null
  "sizes_at": 1795994340,                 // 大小层最近完成时刻；从未跑过 = null
  "host": {
    "cpus": 3, "load": [0.52, 0.48, 0.44],
    "mem_total": 0, "mem_available": 0, "mem_free": 0,          // /proc/meminfo
    "disk_total": 0, "disk_used": 0, "disk_free": 0,            // statvfs("/")：total=f_blocks*frsize, free=f_bavail*frsize, used=total-f_bfree*frsize
    "wan_iface": "eth0",                                        // 默认路由网卡；找不到 = null
    "ipv4": ["203.0.113.10"], "ipv6": ["2001:db8:42::/64"], "tailscale": ["100.64.0.10"]
  },
  "plan": { "quota_bytes": null, "bandwidth_bps": null },      // 所有者 env；null = 未配置
  "counters": { "iface": "eth0", "rx_bytes": 0, "tx_bytes": 0 },   // WAN 网卡累计计数器；无 WAN 网卡 = null
  "sites": 21,                                                  // 去重后的 server_name 个数
  "projects": [ {
      "name": "Mock-crm",
      "kind": "compose",                  // compose | container | pm2 | process | static | external
      "domains": [ { "name": "crm.example.com", "http": 200, "ms": 84, "cert_days": 61, "error": null } ],
      "running": 3, "expected": 3,        // static / external / process 为 0 / 0
      "pm2_status": null,                 // kind=pm2 时为最差状态字符串
      "restarts": 0, "unhealthy": 0,
      "cpu": 0.04, "mem_bytes": 954204160, "disk_bytes": null,
      "dbs": [ { "engine": "pg", "name": "crm_prod", "bytes": 1200000000 } ],
      "workloads": [ { "type": "container", "name": "Mock-crm-web", "state": "running" } ],
      "ports": ["127.0.0.1:5861"],
      "note": null                        // static: "static"|"php"；external: 目标 "host:port" 或 "unresolved" 或 "shared:<容器名>"
  } ],
  "orphans": {
    "workloads": [ { "name": "Mock-bot", "type": "compose", "running": 1, "expected": 1, "state": "running", "started_at": 1792454400, "mem_bytes": 125829120 } ],
    "domains":   [ { "name": "legacy.example.com", "reason": "dead_upstream", "target": ":5822", "http": 502, "ms": 12, "cert_days": 30, "error": null } ],
    "nginx_bak": 7,
    "dbs": [ { "engine": "pg", "name": "zzz_unknown", "bytes": 5000000 } ]     // 未能自动归属的共享库
  },
  "shared": [ { "name": "Mock-pg", "role": "pg", "state": "running", "cpu": 0.01, "mem_bytes": 104857600 } ],
  "ports": [ { "port": 22, "proto": "tcp", "scope": "any", "v4": "open", "v6": "open",
               "owner": "sshd", "owner_type": "process", "project": null, "tag": null } ],
  "disk_projects_bytes": null,            // 所有已统计路径去嵌套后的总和；大小层没跑过 = null
  "reservations": null,                   // 预留表未配置 = null；否则 {"entries":[{"start":5820,"end":5822,"name":"Mock-lab"}],"skipped":0}
  "errors": []                            // 非致命采集问题：固定短语，不含命令输出、不含密钥
}
```
枚举：`scope` ∈ `any`（`0.0.0.0` / `::` / `*`）| `addr`（指定的非回环非 Tailscale 地址）| `ts` | `lo`；`v4`/`v6` ∈ `open | blocked | unknown | na`；`owner_type` ∈ `process | container | pm2`；`tag` ∈ `null | "shared" | "orphan"`；`workloads[].type` ∈ `container | pm2 | static | process | external`；`orphans.workloads[].type` ∈ `container | compose | pm2`；`orphans.domains[].reason` ∈ `dead_upstream | no_backend | extra`；探测 `error` ∈ `null | "timeout" | "refused" | "connect failed" | "bad response" | "tls: <≤60 字符校验消息>"`。

### 3.4 契约 B：后端
**`store.py`**（只追加；旧表旧方法一字不动）：
```sql
CREATE TABLE IF NOT EXISTS capacity (server_key TEXT PRIMARY KEY, ts INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS traffic_daily (server_key TEXT NOT NULL, day TEXT NOT NULL,      -- UTC 'YYYY-MM-DD'
    rx INTEGER NOT NULL DEFAULT 0, tx INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (server_key, day));
CREATE TABLE IF NOT EXISTS traffic_last (server_key TEXT PRIMARY KEY, iface TEXT NOT NULL,
    rx INTEGER NOT NULL, tx INTEGER NOT NULL, ts INTEGER NOT NULL);
```
| 方法 | 契约 |
|---|---|
| `self.capacity_keys: set[str]` | `__init__` 里从 `capacity` 表载入；`save_capacity` 时 add。供热路径 O(1) 查，不每次查库 |
| `save_capacity(server_key, doc, now: int) -> None` | upsert |
| `load_capacity(server_key) -> tuple[int, dict] \| None` | `(ts, doc)` |
| `add_traffic(server_key, iface, rx, tx, now: int) -> None` | 单事务。无上次记录或 `iface` 变了 → 增量 0（只立基线）；否则逐项 `d = cur - last if cur >= last else cur`（计数器变小 = 重启清零，从零算起）；`traffic_daily[(key, utc_day(now))] += (d_rx, d_tx)`（基线样本也要插一行 0，使 `since` 有定义）；更新 `traffic_last` |
| `traffic_summary(server_key, now: int) -> dict \| None` | `{"month":"YYYY-MM","day":"YYYY-MM-DD","since":<本月最早有行的那天>,"month_rx","month_tx","today_rx","today_tx"}`；本月无行 → `None` |
| `peaks(server_id: int, hours: float = 24.0) -> dict` | `SELECT MAX(cpu), MAX(net_in), MAX(net_out) FROM metrics WHERE server_id=? AND ts>=?` → `{"cpu","net_in","net_out"}`，可为 `None` |

`utc_day(ts)` = `datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")`（`# ponytail: UTC day buckets; month edge may differ from the owner's local time by a few hours`）。

**`backend/capacity.py`**（新，纯逻辑，不 import `main`）：
```python
MAX_CAPACITY_BYTES = 512 * 1024
def validate_capacity(payload: dict) -> tuple[str, dict]      # 返回 (server_key, doc)；不合法 raise ValueError(原因)
def ingest_capacity(store, payload: dict, now: float) -> dict  # 校验 → save_capacity → (counters 合法才) add_traffic → {"status":"ok","kind":"capacity"}
def capacity_response(store, server: dict, now: float) -> dict | None
```
校验规则（信任边界红线）：`capacity_key` 为非空 str 且 ≤128 字符；`capacity` 是 dict 且 `schema == 1`；`host`/`orphans`/`plan`（若在）必须是 dict，`projects`/`ports`/`shared`/`errors`（若在）必须是 list，`collected_at` 必须是数字；任一不符 → `ValueError`。`counters` 单独处理：是 dict 且 `iface` 为 ≤32 字符非空 str、`rx_bytes`/`tx_bytes` 为 ≥0 的 `int`（排除 `bool`）才累计流量，否则**不拒收文档、只跳过累计**。文档其余内容按不透明 JSON 存取。

**`main.py`** 三处最小改动：
```python
# 1) api_ingest：json 解析之后、server_key 检查之前
body = await request.body()                       # 原来是 json.loads(await request.body())
...
if isinstance(payload, dict) and payload.get("kind") == "capacity":
    if len(body) > MAX_CAPACITY_BYTES:
        raise HTTPException(413, "capacity payload too large")
    try:
        return ingest_capacity(store, payload, time.time())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
# 之后原有路径逐字不变

# 2) 新 GET（顶层定义，放在 history 路由之后；SPA 兜底仍在文件末尾）
@app.get("/api/servers/{server_id}/capacity")
def api_server_capacity(server_id: int) -> dict[str, Any]:
    server = _server_by_id(server_id)                       # 未知节点 404（复用）
    body = capacity_response(store, server, time.time())
    if body is None:
        raise HTTPException(404, "no capacity data")
    return body

# 3) merged_servers() 与 api_server_detail() 各加一行
item["has_capacity"] = server["key"] in store.capacity_keys
```
GET 响应：
```jsonc
{ "server_id": 1, "received_at": 1795996803, "age": 23.4,
  "capacity": { ...文档原样... },
  "traffic": { "month": "2026-11", "day": "2026-11-30", "since": "2026-11-30",
               "month_rx": 0, "month_tx": 0, "today_rx": 0, "today_tx": 0 },     // 本月尚无计数 = null
  "peaks": { "hours": 24, "cpu": 46.7, "net_in": 4750000.0, "net_out": 1200000.0 } }   // 百分比 / 字节每秒；可为 null
```
B8 保证：两个旧接口只多 `has_capacity: bool` 一个键；`ingest` 表与 `load_all_ingest` 热路径不变。

### 3.5 契约 C：采集器（`agent/collect-capacity.py` + `agent/capacity_discovery.py`）
语法下限 **Python 3.8**（不用 `match`、运行时 `X | Y`、`removeprefix/removesuffix`、`dict | dict`、带括号多 `with`；有 `from __future__ import annotations`）。模块必须能在 Windows 上 import（`os.statvfs`、`/proc` 访问只出现在函数体内）。

**只读由构造保证**——全文件唯一的子进程入口 `run_cmd(name, *extra, timeout, env=None) -> tuple[int, str]`，只接受下表的键；测试把这张表与期望字面量逐项比对，并断言源码里 `subprocess.` 只出现一次、没有 `shell=True` / `os.system` / `Popen`：
```python
PG_SIZES_SQL = "SELECT datname, pg_database_size(datname) FROM pg_database WHERE NOT datistemplate"
COMMANDS = {
    "ss":             ["ss", "-H", "-tulnp"],
    "ip_addr":        ["ip", "-j", "addr", "show"],
    "ipt4":           ["iptables-save"],
    "ipt6":           ["ip6tables-save"],
    "docker_ps":      ["docker", "ps", "-aq", "--no-trunc"],
    "docker_inspect": ["docker", "inspect", "--format", INSPECT_FORMAT],      # + 容器 id…
    "docker_stats":   ["docker", "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"],
    "pg_sizes":       ["docker", "exec"],          # + <容器名> psql -U <用户> -Atc PG_SIZES_SQL（由 run_pg_sizes 拼，SQL 是常量）
    "du":             ["du", "-sx", "-B1", "--"],                              # + 一个路径
    "du_depth1":      ["du", "-x", "-B1", "--max-depth=1", "--"],              # + mysql 数据目录
    "pm2_jlist":      ["pm2", "jlist"],
}
```
`INSPECT_FORMAT` 是 Go 模板，每个容器输出一行 JSON，**只取下列字段，容器 env 永不离开 dockerd**：
```
{"id":{{json .Id}},"name":{{json .Name}},"state":{{json .State.Status}},"exit":{{json .State.ExitCode}},"started":{{json .State.StartedAt}},"pid":{{json .State.Pid}},"health":{{with index .State "Health"}}{{json .Status}}{{else}}null{{end}},"restarts":{{json .RestartCount}},"policy":{{json .HostConfig.RestartPolicy.Name}},"netmode":{{json .HostConfig.NetworkMode}},"project":{{json (index .Config.Labels "com.docker.compose.project")}},"workdir":{{json (index .Config.Labels "com.docker.compose.project.working_dir")}},"image":{{json .Config.Image}},"ports":{{json .NetworkSettings.Ports}},"bindings":{{json .HostConfig.PortBindings}},"networks":{{json .NetworkSettings.Networks}},"mounts":{{json .Mounts}}}
```
（模板字段路径与 `docker stats` / `pm2 jlist` / `ss` 的输出形状由 T2 第一步**真机取样**确认；不符即停下报告，不猜。）

**环境变量**（基础三项沿用现有 `/etc/monitor-collect/env`；容量专属的放新文件 `/etc/monitor-collect/capacity.env`，不动旧文件）：
| 变量 | 默认 | 含义 |
|---|---|---|
| `MONITOR_URL` / `MONITOR_TOKEN` / `MONITOR_SERVER_KEY` | 必填 | 与基础采集器相同 |
| `MONITOR_CAPACITY_NGINX_VHOSTS` | `/etc/nginx/sites-enabled/*,/etc/nginx/conf.d/*.conf` | vhost 文件 glob，逗号分隔（宝塔机在生产 env 里改成面板 vhost 目录的 `*.conf`） |
| `MONITOR_CAPACITY_SHARED` | 空 | 共享基础容器名，逗号分隔；名字校验 `[A-Za-z0-9_.-]+` |
| `MONITOR_CAPACITY_PG_USER` | `postgres` | 同上校验 |
| `MONITOR_CAPACITY_QUOTA_GB` / `MONITOR_CAPACITY_BANDWIDTH_MBPS` | 空 | 十进制 GB → `×1e9` 字节；Mbps → `×1e6` bps；空或非正数 = `null`（非法值另记 `errors: "config: bad <变量名>"`） |
| `MONITOR_CAPACITY_RESERVATIONS` | `/etc/monitor-collect/port-reservations` | 预留表路径；文件不存在 = `reservations: null` |
| `MONITOR_CAPACITY_EXTRA_PROBES` | 空 | 额外探测主机名（B2 用），校验 `[A-Za-z0-9.-]{1,253}` |
| `MONITOR_CAPACITY_PROBE_INTERVAL` / `MONITOR_CAPACITY_SIZES_INTERVAL` | `300` / `3600` | 校准旋钮（真实磁盘的 du 成本纸上看不出来） |

**一次运行的流程**（单一线性流，一次推送）：
1. 读缓存 `<$STATE_DIRECTORY 或 /var/lib/monitor-collect>/capacity-cache.json`（损坏/缺失 = 空缓存，不崩）。
2. **快层**（每次）：`/proc/meminfo`、`/proc/loadavg`、`os.cpu_count()`、`statvfs("/")`、`/proc/net/route` → 默认路由网卡、`/proc/net/dev` → 该网卡计数器、`ip_addr`、`ss`、`docker_ps` → `docker_inspect` → `docker_stats`、`ipt4`、`ipt6`。
3. **探测层**（距上次 ≥ `PROBE_INTERVAL` 或 `--force`）：读 vhost 文件并展开 include → `parse_sites`；数 `.bak`；PM2（见下）；对每个域名探测；写缓存。
4. **socket 归属补全**（每次，便宜）：对每个 socket 的 pid 读 `/proc/<pid>/cgroup`（64 位十六进制 → 容器 id）与 `/proc/<pid>/stat` 的 ppid 链（最多 8 层，命中 PM2 应用 pid 即归它；PM2 列表来自探测层缓存，最多旧 5 分钟）。
5. **大小层**（距上次 ≥ `SIZES_INTERVAL` 或 `--force`）：`du_targets(facts)` 的每个路径各跑一次 `du`（单次超时 120 s，整层预算 600 s，超出的路径沿用旧值并记 `errors: "sizes: budget exceeded (N paths)"`）；共享 pg 容器在跑则 `pg_sizes`；共享 mysql 容器的 `/var/lib/mysql` 挂载源跑一次 `du_depth1`；写缓存（临时文件 + `os.replace` 原子替换）。
6. `build_doc(facts, now)` → 推送（`http_json` 逐字拷自 `agent/collect-macos.py` 的 `_NoRedirect` + `http_json`：拒绝重定向、响应上限 1 MiB、绕过代理；标注 keep in sync）。后端回 400 且含 `server_key required` → stderr 打 `capacity push rejected: backend does not support capacity yet`，退出码 1。
7. stdout 打一行摘要（B6 取证用）：`capacity ok: fast=0.9s probe=skip sizes=skip push=0.03s projects=18 ports=52 errors=0`。**永不打印 token、env、文档内容**。
CLI：`--print`（不推送，文档打到 stdout，缓存照常读写；供装机前干跑）、`--force`（三层全跑）。

**PM2（防误起守护进程）**：扫 `/proc/*/cmdline` 找标题匹配 `God Daemon \((.+?)\)` 的进程；找不到 → 不调用 `pm2`，`pm2 = []`（不算错误）。找到 → `run_cmd("pm2_jlist", env={"PM2_HOME": <括号里的路径>, "HOME": dirname(该路径), "PATH": 原 PATH})`。输出里第一个 `[` 到最后一个 `]` 之间按 JSON 解析，**立刻**缩成白名单字段 `{name, pid, status(pm2_env.status), restarts(pm2_env.restart_time), cwd(pm2_env.pm_cwd), cpu(monit.cpu/100), mem_bytes(monit.memory)}`，其余（含整份应用环境变量）丢弃；同名多实例（cluster）合并（cpu/内存求和、状态取最差：非 `online` 优先）。命令失败或解析失败 → `errors: "pm2: jlist failed"`。

**域名探测** `probe(domain, port, tls, connect_host="127.0.0.1", timeout=5.0, now=None) -> dict`：`socket.create_connection((connect_host, port), timeout)` → `tls` 时 `ssl.create_default_context().wrap_socket(sock, server_hostname=domain)`（**校验开启**；`getpeercert()["notAfter"]` → `ssl.cert_time_to_seconds` → `cert_days = floor((到期 - now)/86400)`）→ 发 `GET / HTTP/1.1\r\nHost: <domain>\r\nUser-Agent: monitor-capacity-probe/1\r\nConnection: close\r\n\r\n` → 只读第一行（上限 1024 字节）匹配 `HTTP/\d\.\d (\d{3})`。`ms` = 从开始连接到读到状态行。不跟随跳转。异常映射到 §3.3 的 `error` 词表（`socket.timeout/TimeoutError` → `timeout`；`ConnectionRefusedError` → `refused`；`ssl.SSLCertVerificationError` → `"tls: " + verify_message[:60]`；其它 `ssl.SSLError` → `tls: handshake failed`；其它 `OSError` → `connect failed`；状态行不匹配 → `bad response`）。4 线程并发（`ThreadPoolExecutor(max_workers=4)`）。探测端口/是否 TLS/连接地址取自该站点的 `listen`：优先第一个带 `ssl` 的 listen，否则第一个普通 listen；listen 写了具体地址就连那个地址，否则连 `127.0.0.1`。

**`capacity_discovery.py` 纯函数**（文本进、结构出；不跑命令、不读文件）：
| 函数 | 规则（钉死） |
|---|---|
| `tokenize_nginx(text) -> list[str]` | `{` `}` `;` 各自成词；单/双引号串整体成词（支持反斜杠转义）；引号外 `#` 到行尾丢弃 |
| `expand_includes(text, read, depth=2) -> str` | 把 `include <绝对路径或 glob>;` 原位替换成 `read(pattern)` 返回的各文件内容（递归至多 2 层）；相对路径的 include 原样跳过。`read` 由外壳注入（glob + 读文件，单文件 ≤512 KB，总数 ≤200）——测试里注入字典 |
| `parse_sites(texts, local_addrs, container_ips) -> list[Site]` | 逐文本：词法 → 块树（解析失败的文本整体跳过并让调用方记 `errors: "nginx: parse failed (N files)"`）。收集全部 `upstream NAME { server ADDR …; }`。每个 `server {}` 块取：直接子指令 `server_name`、`listen`；任意深度的 `root`（取第一个）、`proxy_pass / grpc_pass / fastcgi_pass / uwsgi_pass / scgi_pass`。`server_name` 去掉 `_`、`localhost`、空串、IP 字面量、含 `*` 或以 `~` 开头的；没有剩余名字的块丢弃。**共享任一名字的块合并成一个站点**（并查集；80 跳转块与 443 主块因此合一）。`listen` 形如 `80` / `443 ssl http2` / `[::]:443 ssl` / `127.0.0.1:8080` / `unix:…`（忽略）/ 带 `quic` 的（忽略）→ `(addr|None, port, ssl)`。pass 值解析：去掉 `http:// https:// grpc:// grpcs://`；以 `unix:` 开头或含 `$` → `unresolved`；主机名命中 upstream 名 → 展开为其各 `server`；无端口时 http→80、https→443，fastcgi/uwsgi/scgi 无端口 → `unresolved`。目标主机属于 `127.0.0.0/8`、`::1`、`localhost`、`0.0.0.0` 或 `local_addrs` → 本机端口；属于 `container_ips` → 容器目标；否则 `external`。站点 = `{names(排序), probe:{addr,port,tls}, local_ports:[int](按出现顺序去重), container_targets:[(ip,port)], external:["host:port"], unresolved:bool, root, php:bool(有 fastcgi_pass)}` |
| `parse_ss(text)` | 每行按空白切：`[0]` 协议、`[4]` 本地地址:端口（端口 = 最后一个 `:` 之后；地址去 `[]` 与 `%iface`）、正则 `\(\("([^"]+)",pid=(\d+)` 取首个进程（没有进程列 → `comm = None, pid = None`） |
| `parse_inspect(text)` | 逐行 `json.loads`（坏行跳过）；`name` 去前导 `/`；`project`/`workdir` 空串 → `None`；`started` 取前 19 字符按 UTC 解析，`0001-…` → `None`；`published` = `ports` 里有 `HostPort` 的项 `[(proto, host_ip, host_port, container_port)]`；`bindings` 同形（容器没在跑时用它）；`ips` = `networks.*.IPAddress` 非空者；`mounts` 取 `Type ∈ {bind, volume}` 的 `Source`、`Destination` |
| `parse_stats(text)` | 逐行 JSON：`CPUPerc` 去 `%` ÷100 = 核数；`MemUsage` 取 ` / ` 左边，单位 `B/kB/KiB/MiB/GiB/TiB` → 字节。键 = `Name`。`# ponytail: 1-second CPU snapshot; switch to cgroup cpu.stat deltas if the numbers flap` |
| `parse_pm2(text)` / `pm2_home_from_cmdline(cmdline)` | 见上"PM2"段 |
| `parse_ip_addr(text, wan_iface)` | `ip -j addr` 的 JSON：`all` = 所有地址；`tailscale` = `tailscale*` 网卡上的地址及一切落在 `100.64.0.0/10`、`fd7a:115c:a1e0::/48` 的地址；`ipv4` = WAN 网卡上 `scope global` 且 `is_public` 的 v4；`ipv6` = WAN 网卡上 `scope global` 且 `is_public` 的 v6 **所在网段**（`ip_interface(local/prefixlen).network`，去重）；`wan4` / `wan6` = 各自第一个地址（给防火墙推断用） |
| `is_public(addr)` | 不在 `10/8, 172.16/12, 192.168/16, 100.64/10, 127/8, 169.254/16, ::1, fc00::/7, fe80::/10` 之内（**自带网段表，不用 `ipaddress.is_global`**——文档保留段 `203.0.113.0/24`、`2001:db8::/32` 在 stdlib 里算"私有"，夹具就没法测） |
| `bind_scope(addr, ts_addrs)` / `families(addr)` | `*`/`0.0.0.0`/`::` → `any`；回环 → `lo`；属于 Tailscale → `ts`；其余 → `addr`。地址族：`*` → {4,6}；v4 → {4}；v6 → {6} |
| `default_iface(route_text)` / `parse_netdev(text, iface)` / `parse_meminfo(text)` | `/proc/net/route` 中 `Destination == "00000000"` 的首行网卡；`/proc/net/dev` 该网卡的 `cols[0]`、`cols[8]`；`MemTotal/MemAvailable/MemFree` ×1024 |
| `container_id_from_cgroup(text)` / `ppid_from_stat(text)` | 正则 `[0-9a-f]{64}` 的首个命中；`stat` 文本最后一个 `)` 之后的第 2 个字段 |
| `parse_reservations(text)` | 去 `#` 注释与空行；行正则 `^(\d{1,5})(?:-(\d{1,5}))?\s+(\S.{0,63})$`，要求 `1 ≤ start ≤ end ≤ 65535`；不匹配的行计入 `skipped`（**不静默丢**，页面会说出来）；最多 500 行 |
| `parse_plan(env)` | 见环境变量表；返回 `(plan, errors)` |
| `is_du_path(path)` | 绝对路径；按 `/` 分段后深度 ≥ 2；首段不在 `{proc, sys, dev, run, etc, usr, bin, sbin, lib, lib64, boot, snap, tmp}`；不等于 `/var/lib`、`/var/log`、`/var/run`、`/var/lib/docker`；以 `/var/lib/docker/` 开头时必须整体匹配 `/var/lib/docker/volumes/[^/]+/_data` |
| `du_targets(facts) -> list[str]` | 所有容器的挂载源 + compose 工作目录 + PM2 `cwd` + 站点 `root` 中通过 `is_du_path` 的，去重排序（外壳再跳过不存在或不是目录的） |
| `parse_pg_sizes(text)` / `parse_mysql_du(text, datadir)` | `名字|字节` 逐行，跳过 `postgres`；`字节\t路径` 逐行，只取数据目录的直接子目录，名字解 `@xxxx` 编码，跳过 `mysql / performance_schema / sys / information_schema / lost+found` 与 `#` 开头的 |
| `attribute_dbs(dbs, projects)` | `STOP = {prod, production, test, dev, staging, data, db, database, main, app, api, web, www, backend, frontend, server, service, com, net, org, io}`；`tokens(s)` = 按非字母数字切分、转小写、长度 ≥3、不在 STOP、非纯数字；项目词集 = 项目名 ∪ 各 workload 名 ∪ 各域名**第一段** ∪ 各路径 basename 的词；`score = \|tokens(库名) ∩ 项目词集\|`；**得分严格最高且 ≥1 的唯一项目**得到这个库，平局或全 0 → 进 `orphans.dbs`。`# ponytail: token-overlap heuristic; upgrade path = owner mapping lines in the reservation file` |
| `build_doc(facts, now) -> dict` | 见下"串联算法" |

**串联算法（`build_doc` 内部，钉死）**
1. **分组**：有 `project` 标签的容器按标签分组 `compose:<项目>`；无标签的各自一组 `container:<名>`；PM2 应用各自 `pm2:<名>`。名字在 `shared_names` 里的容器抽出放进 `shared`（`role` 由镜像 basename 前缀定：`postgres/postgis/timescale/pgvector` → `pg`；`mysql/mariadb/percona` → `mysql`；`redis/valkey/keydb` → `redis`；其余 `other`），只含共享容器的组消失。
2. **端口行**：socket 集合 = `ss` 行 ∪ 运行中容器的 `published` 中 `ss` 里没有的（userland-proxy 关闭时端口没有宿主 socket）。归属：进程名是 `docker-proxy` 或来自 `published` → 该端口的容器；否则 pid 的容器 id → 容器；否则 PM2 祖先 → PM2 应用；否则进程名。按 `(proto, port)` 合并成一行：`scope` 取最宽（`any > addr > ts > lo`），`owner` 取首个。`v4`/`v6`：该行没有覆盖此地址族的 `any`（或 `is_public` 的 `addr`）socket → `na`；否则 `capacity_firewall.port_reach(...)`（§3.6）。
3. **站点目标解析**（对每个站点的每个本机端口，按序）：① 运行中容器的 `published` 主机端口；② `ss` socket 的归属；③ **未运行**容器的 `bindings` 主机端口（这样"域名 + 全部容器已停"仍能串成项目，对应稿件的"0/2 已停"行）。`container_targets` 直接按容器 IP 命中。命中共享容器 → 该站点成为 `external` 项目，`note = "shared:<容器名>"`。命中裸进程 → 组 `process:<进程名>`。
4. **连通分量**：站点与组之间"站点指向组"连边，求连通分量。含 ≥1 站点且 ≥1 组 → **项目**（`kind` = 最大组的类型；名字 = 容器数最多的组名，平局取字典序最小）。
5. 其余站点：有本机反代目标但一个都没解析到 → 孤儿域名 `dead_upstream`（`target` = `":<第一个端口>"`）；没有任何 pass（`fastcgi` 的 `unresolved` 不算）、有 `root` → `static` 项目（名字 = `root` 的 basename，`note` = `php` 或 `static`）；只有外部目标或非 fastcgi 的 `unresolved` → `external` 项目（名字 = 第一个域名，`note` = 目标或 `unresolved`）；既无 pass 又无 root → 孤儿域名 `no_backend`。`EXTRA_PROBES` 里的主机名 → 孤儿域名 `extra`。
6. 没连上任何站点的组 → 孤儿 workload（compose 组算**一条**；`started_at` = 在跑容器里最早的启动时间）。
7. **聚合**：`expected` = 满足 `state == "running" or policy != "no" or exit != 0` 的容器数（排除正常结束的一次性容器）；`running` = 其中在跑的；`restarts` 求和；`unhealthy` = `health == "unhealthy"` 的个数；`cpu`/`mem_bytes` = 各容器 `docker stats` 求和（一个都没有 = `null`）；PM2：`running/expected` = `1/1`（`online`）或 `0/1`。`disk_bytes` = 该项目所有路径（去掉嵌套在同项目其它路径之下的）在 `sizes.paths` 里已知值之和，全未知 = `null`。`disk_projects_bytes` = 全局路径集去嵌套后求和。域名的 `http/ms/cert_days/error` 取自 `probes`（没探过 = 全 `null`）。
8. `ports[].project` / `tag`：归属 workload 在某项目里 → 项目名；在孤儿里 → `tag: "orphan"`；共享 → `tag: "shared"`。项目的 `ports` = 其 workload 拥有的 socket 的 `"地址:端口"`。
9. `sites` = 全部站点名字去重计数（不含 extra）。

### 3.6 契约 D：公网可达推断（`agent/capacity_firewall.py`）
**包模型（写进模块 docstring 与页面脚注语义）**："一个从没来过的普通公网客户端"——新连接、任意公网源地址（不在任何名单/集合里）、临时源端口、fwmark 为 0、从默认路由网卡进入。结论 `open` = 对整个公网敞开；`blocked` = 这样的客户端连不上（特定来源仍可能被放行）；推不出来 = `unknown`（页面显示"未核实"）。
```python
def parse_save(text: str) -> dict          # {"filter": {"policies": {链: "ACCEPT"|"DROP"|None}, "chains": {链: [Rule]}}, "nat": {...}, ...}
def evaluate(table: dict, chain: str, pkt: dict) -> str     # "ACCEPT" | "DROP" | "RETURN" | "UNKNOWN"
def find_dnat(nat: dict, proto: str, port: int, wan_addr: str | None) -> tuple[str, int] | None
def port_reach(rules, *, proto, port, published, has_socket, wan_iface, wan_addr) -> str    # "open"|"blocked"|"unknown"|"na"
```
- `parse_save`：`*表`、`:链 策略 [..]`（登记链，`-` 策略 = `None`）、`-A 链 …`（`shlex.split`）。规则 = `{"matches": [(negated, opt, args)], "target", "goto"}`；`!` 作用于紧随的选项；`-m X` 只吃掉模块名；遇到 `-j/--jump/-g/--goto` 取目标并**停止**解析（其后是目标自己的参数）；其它选项的参数 = 后续不以 `-` 开头且不等于 `!` 的词。
- **匹配三值**（规则整体：任一 `no` → `no`；否则任一 `maybe` → `maybe`；否则 `yes`；`!` 把 yes/no 对调，`maybe` 不变）：

| 选项 | 结果 |
|---|---|
| `-p` | 等于包协议或 `all` → yes（`6`=tcp、`17`=udp），否则 no |
| `-i` | 等于 WAN 网卡（支持结尾 `+` 通配）→ yes，否则 no |
| `-o` | maybe |
| `-s` | 前缀长度 0 → yes；其它具体网段 → **no**（普通公网客户端不在特定名单里） |
| `-d` | `pkt.dst` 在该网段内 → yes，否则 no；`dst` 未知 → maybe |
| `--dport` / `--destination-port` / `--dports` / `--ports` | 包的目的端口在其中（支持 `a:b`、逗号）→ yes，否则 no |
| `--sport` / `--sports` / `--source-port` | **no**（临时源端口） |
| `--ctstate` / `--state` | 列表含 `NEW` → yes，否则 no |
| `--ctorigdstport` | `pkt.orig_dport` 命中 → yes，否则 no |
| `--ctdir` | `ORIGINAL` → yes，`REPLY` → no |
| `--dst-type` | `LOCAL` → `pkt.local`；其它类型 → no |
| `--syn`；`--tcp-flags <含 SYN 的掩码> SYN` | tcp → yes，否则 no；其它 `--tcp-flags` 组合 → maybe |
| `--match-set NAME src`；`--src-range` | **no**（不在名单里）；`--match-set NAME dst`、`--dst-range` → maybe |
| `--mark` / `--connmark`（`v[/m]`） | 按 mark = 0 计算（`(0 & m) == v` → yes，否则 no） |
| `--set`（recent） | yes |
| `--update` / `--rcheck`（recent） | **no**（没来过，不在最近名单里） |
| **忽略、不产生结论（闭集）**：`--comment`、`--name`、`--mask`、`--rsource`、`--rdest`、`--seconds`、`--hitcount`、`--rttl`、`--reap`、`--icmp-type`、`--icmpv6-type` | — |
| `--limit*`、`--hashlimit*`、`--remove` 及**一切不在本表内的选项** | **maybe** |

- **走链**（`maybe` 时两条分支都走，结论一致才采纳——不认识的东西只可能把结果推向 `unknown`，永远推不出确定结论）：
```python
NON_TERMINATING = {"LOG","NFLOG","ULOG","MARK","CONNMARK","TCPMSS","TRACE","AUDIT","CT","NOTRACK","SET","CHECKSUM","CLASSIFY","TOS","DSCP","TTL","HL"}
def _walk(table, chain, start, pkt, depth, budget):            # budget = [20000]；depth > 32 → "UNKNOWN"
    rules = table["chains"].get(chain)
    if rules is None: return "UNKNOWN"
    for i in range(start, len(rules)):
        budget[0] -= 1
        if budget[0] < 0: return "UNKNOWN"
        m = _match(rules[i], pkt)
        if m == "no": continue
        t = rules[i]["target"]
        if t is None or t in NON_TERMINATING: outcome = None
        elif t == "ACCEPT": outcome = "ACCEPT"
        elif t in ("DROP", "REJECT"): outcome = "DROP"
        elif t == "RETURN": outcome = "RETURN"
        elif t in table["chains"]:
            sub = _walk(table, t, 0, pkt, depth + 1, budget)
            outcome = ("RETURN" if rules[i]["goto"] else None) if sub == "RETURN" else sub
        else: outcome = "UNKNOWN"                               # 不认识的终结目标（NFQUEUE 等）
        if m == "yes":
            if outcome is None: continue
            return outcome
        rest = _walk(table, chain, i + 1, pkt, depth, budget)   # maybe：假设它没匹配
        taken = rest if outcome is None else outcome            #        假设它匹配了
        return rest if taken == rest else "UNKNOWN"
    return "RETURN"
```
- **路径选择** `port_reach`（`rules` = 该地址族 `parse_save` 的结果；命令失败 = `None`）：
```
rules is None 或 wan_iface is None            → "unknown"
wan_addr is None（该族没有公网地址）           → "na"
没有 filter 表                                 → "unknown"
published 且 find_dnat(nat, proto, port, wan_addr) 命中 (ip, cport)：
    filter 里没有 DOCKER-USER 链               → "unknown"
    v = evaluate(filter, "DOCKER-USER", {iface: wan, proto, dport: cport, orig_dport: port, dst: ip, local: False})
    DROP → "blocked"；ACCEPT 或 RETURN → "open"（Docker 自己的链放行已发布端口）；UNKNOWN → "unknown"
published、没有 DNAT、也没有该族的宿主 socket   → "na"
其余（宿主 socket，含 docker-proxy）：
    v = evaluate(filter, "INPUT", {iface: wan, proto, dport: port, orig_dport: port, dst: wan_addr, local: True})
    RETURN → 取 INPUT 链策略；ACCEPT → "open"；DROP → "blocked"；其余 → "unknown"
```
`find_dnat`：扫 `nat` 表全部规则中目标为 `DNAT`、协议相符、`--dport` 命中、且（没有 `-d` 或 `-d` 包含 `wan_addr`）的第一条，解析 `--to-destination`（`ip:port` / `[v6]:port`）。
`# ponytail: INPUT / DOCKER-USER only, no FORWARD simulation; verdicts are inference, B3 checks them with real external connects`

### 3.7 契约 E：前端
**文件**：`Capacity.jsx`（页壳、页头、一眼结论、资源余量、流量与带宽、IP 地址、端口块账本）、`CapacityTables.jsx`（项目表 + 孤儿三卡 + 监听端口表）、`capacityModel.js`（纯推导，零依赖，`node --test`）、`capacity.css`。改：`main.jsx`（加路由 `{ path: "capacity/:id", element: <Capacity /> }`；`Shell` 不改——非详情页本就包 `.container`）、`api.js`（`fetchCapacity(id)`：404 返回 `null`，其它非 2xx 抛错）、`Overview.jsx`、`Detail.jsx`、`styles.css`。
**1:1 规则**：`Capacity` 根节点 `<div className="cap">`，其内 DOM 树、类名、文案与 `design/mockups/v2.html` 的 `<header class="head">` 起到 `<div class="foot">` 止**逐元素对应**（不含 `.demo-bar`，不抄稿件 `<script>` 里的 `P / PORTS / BLOCKS` 假数据——**前端零写死数据**）。稿件脚本里的呈现逻辑（`httpCell / certCell / portClass / renderBlocks` 等）移植为 `capacityModel.js` 的纯函数。
**CSS 作用域**：`capacity.css` = 稿件 `<style>` 原样拷贝后：① 每个选择器前加 `.cap `（媒体查询内同样）；② 删除 `:root`、`*`、`html, body`、`a`、`.container`、`.demo-bar*`、末尾的 reduced-motion 块（全局已有等价规则）；③ `button {…}` → `.cap button {…}`，`:focus-visible` → `.cap :focus-visible`；④ 新增 `.cap { --mono: "JetBrains Mono","Cascadia Mono","Consolas",ui-monospace,monospace; --track: #0c1526; }`。类名保持与契约一致，靠 `.cap` 后代选择器（特异性 0,2,0）压过全局同名类。
**数据**：`fetchCapacity` 首次 + 每 30 s；`useLiveServers()` 给节点名、实时 `cpu`（%）、`net_in/net_out`（字节/秒）；`fetchHistory(id, 1)` 每 30 s 给 sparkline（两条 SVG 折线：进 `#3da5f5`、出 `#35d07f`，共用纵轴最大值）；一个 5 s 的 `now` 心跳刷新"X 秒前"。页头小字 = `<节点名> · <cpus> vCPU / <round(mem_total/2^30)> GB / <round(disk_total/1e9)> GB`。
**契约没画的状态**（ui-ux-pro-max：loading-states / empty-states / error-feedback；用现有类做最小文本实现，不新增视觉结构）：首次加载 `<div className="loading">正在加载容量数据…</div>`；404 → "这个节点没有容量数据" + 返回按钮；刷新失败 → 保留上次数据（页头三颗新鲜度圆点会随年龄变黄变红）；筛选无结果 → 表内一行 `没有符合条件的行`；`null` 数值一律显示 `—`。
**`capacityModel.js` 规则（钉死）**
| 项 | 规则 |
|---|---|
| 常量 | `MEM_RESERVE_BYTES = 1 GiB`；`CERT_CRIT_DAYS = 14`；`CERT_WARN_DAYS = 30`；`COMMON_PORTS = {22, 80, 443}`；端口块 `5800–5899` 共 10 块 |
| `fmtBytes(b)`（磁盘/流量/库，十进制） | 单位 `B/KB/MB/GB/TB`（÷1000）；数值 ≥100 取整，否则 1 位小数并去掉 `.0`（`412 GB`、`14.6 GB`、`640 MB`、`5 TB`）；`null` → `—` |
| `fmtMem(b)`（项目表内存，二进制算、标 MB/GB，与稿件一致） | `MiB = b/2^20`；≥1024 → `(MiB/1024).toFixed(2) + " GB"`，否则 `round(MiB) + " MB"`；`null`/0 → `—` |
| 内存余量 | `app = mem_total − mem_available`（应用实占）；`cache = max(mem_available − mem_free, 0)`（页缓存，可回收）；`room = max(mem_total − app − 保留, 0)`。条宽：`app/total`、`min(cache, total − app − 保留)/total`、`保留/total`。**页缓存从不计入已用（B4）** |
| CPU | `used = 实时 cpu% / 100 × cpus`（1 位小数）；`room = cpus − used`；`峰值 = peaks.cpu / 100 × cpus`（无则不显示这一项） |
| 余量估算 | 样本 = `kind ∈ {compose, container, pm2}` 且 `running > 0` 且 `mem_bytes > 0` 的项目；中位数：偶数个取中间两数平均；`n_dim = room_dim / median_dim`，中位数 ≤0 或 `null` 的维度跳过；`N = floor(min(n_*))`，最小的那一维标"最紧"；样本为空 → `—` + "暂无在跑的项目，无法估算"。公式文案照稿件，把"中位数取自当前 18 个项目"改为"取自当前 N 个在跑的项目"（文案微调，白名单内） |
| 项目状态 | `off`：`expected > 0 且 running == 0`；`crit`：任一域名 `error` 非空 或 `http ≥ 500` 或 `unhealthy > 0`；`warn`：任一域名 `cert_days ≤ 14` 或 `0 < running < expected`；否则 `ok`。**优先级 `off > crit > warn > ok`**（与稿件"0/2 已停 + 503 = 已停"一致）。4xx 不改变行状态，只让 HTTP 标签变黄 |
| 项目行 | 多域名取最差：HTTP 严重度 `探测失败 > 5xx > 4xx > 其余`，`ms` 取最大，证书取最小。运行列：compose/container → `running/expected`（`off` 时追加" 已停"）；pm2 → `PM2 <状态>`；static → `静态站` / `PHP 站`；external → `外部后端`；process → `进程`。重启数 >0 才显示"· 重启 N" |
| 排序/筛选 | 默认 `crit(0) warn(1) off(2) ok(3)`，同级内存大者在前；点列头首次降序、再点反转；筛选 `全部 / 有问题(st≠ok) / 证书 ≤14 天`，芯片上的数字由数据算 |
| 探测失败文案 | `timeout` → `探测失败：连接超时`；`refused` → `探测失败：连接被拒绝`；`tls:` 开头 → `探测失败：证书校验失败`；`bad response` → `探测失败：响应异常`；其余 → `探测失败：连接失败` |
| 端口行样式 | 令 `eff = (v4 == "na") ? v6 : v4`。`(v4 == open 或 v6 == open) 且 端口 ∉ COMMON_PORTS` → `row-crit`；否则 `scope ∈ {any, addr} 且 eff ∈ {blocked, unknown}` → `row-warn`；否则无（对稿件里的每一行，结果与稿件的 `portClass` 相同）。可达标签：`open` → "放行"（常规端口绿、其余红）；`blocked` → "挡住"；`unknown` → "未核实"；`na` → `—`。绑定标签：`any` 全部网卡 / `addr` 指定地址 / `ts` Tailscale / `lo` 本机。归属：容器 → `容器 <名>`；pm2 → `PM2 <名>`；进程 → 进程名。所属项目：项目名；`tag shared` → `（共享）`；`tag orphan` → `（孤儿）`；进程名为 `nginx` → `（全部网站）`；其余 `—`。筛选 `全部 / 全部网卡(scope any) / 公网可达(任一族 open) / 需留意(有行样式)`。排序：红、黄、其余，再按端口升序 |
| 端口块账本 | 每块 10 格：格 `i` 亮 = 有监听端口 `start + i`；块状态 `used`（有任一监听）> `reserved`（预留表有与该块相交的条目，相交的格画斜纹）> `free`；`who` = 该块监听端口的项目名（无项目则归属名）去重后用 ` · ` 连接，或 `<预留名>（预留）`，或 `空闲`。预留表为 `null` → 显示"预留表未配置…"那一行、图例隐藏"已预留未启用"；`skipped > 0` → 追加"预留表有 N 行无法解析" |
| 流量 | `used = month_rx + month_tx`；配置了额度才有百分比与进度条，否则显示稿件的"未配置额度"块（**绝不显示 0%，B5**）；预计月底 = `used + used / 已过天数 × 剩余天数`（已过天数自 `since` 当日 00:00 UTC 起，至少按 1 小时算）；标签恒为 `自 MM-DD 起统计`；实时 = `net_out / net_in` 换算 Mbps（<10 一位小数，否则取整）；24h 峰值 = `max(peaks.net_in, peaks.net_out)`；带宽上限 `≥1e9` → `N Gbps`，否则 `N Mbps`，`null` → `未配置`；`traffic` 为 `null` → 大数字 `—`、副文案"等待首次计数" |
| 新鲜度圆点 | 基础数据：≤180 s 绿、≤600 s 黄、其余红；域名探测：≤900 s / ≤3600 s；目录/库大小：≤7200 s / ≤21600 s；时间为 `null` → 灰点 + "尚未采集" |
| 孤儿文案 | 单容器在跑 → `运行 N 天 · <内存>`；不在跑 → `已退出 / 未启动 / 重启中 / 已暂停`；compose → `x/y 在跑 · <内存>`；pm2 → `<状态> · <内存>`。域名：`dead_upstream` → `反代 → :PORT 无人监听`；`no_backend` → `无反代、无目录`；`extra` → `额外探测目标`；有 `error` 再接 ` · 探测失败：…`。"配置残留"卡：一行 `nginx .bak 配置 — N 份`，其后每个未归属库一行 `未自动归属的库 · <引擎> · <库名> — <大小>`；卡头数字 = `nginx_bak + 未归属库个数` |
| 一眼结论 | 六格文案照稿件，由数据算；"健不健康"格有任何非 ok 项目 → `is-warn`；"端口"格有任何 `row-crit` → `is-crit`；"在不在跑"副行在有共享容器时追加 ` · 共享容器 x/y` |
**入口（冻结稿没画，按现有 chip 风格做最小入口，见 §8 Q4）**：`Overview.jsx` 的 `ServerCard`——`server.has_capacity` 为真时用 `<div className="card-wrap">` 包住原卡片 `<Link>` 并在其后加**兄弟** `<Link className="cap-entry" to={"/capacity/" + server.id}>容量大屏</Link>`（不在 `<a>` 里嵌交互元素；其它节点的 DOM 一个字节不变）。`Detail.jsx` 顶栏 `.pad-status-icons` 里在 `has_capacity` 时加 `<Link className="pad-status-chip" to=…>容量大屏</Link>`。`styles.css` 追加 `.card-wrap`（纵向 flex、gap 6px）、`.cap-entry`（药丸、`min-height: 32px`、hover 变 accent）与 `.cap-entry:focus-visible, .pad-status-chip:focus-visible` 的 2px accent 描边。
**可访问性（红线）**：可排序表头 `tabIndex=0` + `aria-sort` + Enter/空格触发（稿件只有鼠标点击——纯无障碍补充，不改外观）；可展开行 `tabIndex=0` + `aria-expanded` + Enter/空格；筛选芯片是 `<button aria-pressed>`；状态点 `role="img"` + `aria-label`；堆叠条 `role="img"` + 带数字的 `aria-label`；表头 `scope="col"`；一切状态都有文字（放行/挡住/未核实、N 天、状态码），不只靠颜色；表格外包横向滚动容器；域名只渲染成文本（不拼 `href`）；不使用 `dangerouslySetInnerHTML`。

### 3.8 契约 F：开发栈与 Mock 种子（Mock 数据铁律）
- `backend/capacity_mock.json`：一份合法的 schema 1 文档，把稿件 v2 的演示数据搬进来——18 个项目（8 个具名 + `Mock-app-01…10`）、3 个孤儿 workload、2 个孤儿域名、`nginx_bak: 7`、3 个共享容器、稿件里的 25 行端口、主机数字照稿件（3 核 / 7.7 GiB / 240 GB，已用 101 GB，`disk_projects_bytes` 63 GB）。**所有名字以 `Mock-` 开头**，`is_mock: true`，域名 `*.example.com`，地址只用占位段；`plan` 全 `null`，`reservations: null`。
- `backend/dev_stack.py`（单进程：假哪吒 WS + 真后端 uvicorn + 种子）：
  - `--check`：临时库、随机空闲端口、运行时随机 token（`secrets.token_hex`，仓库里**没有任何 token 字面量**）→ 等 `/api/servers` 出现节点 → 用**真实 HTTP** POST 种子两次（计数器差 = 进 112 GB + 出 300 GB）→ 断言：`GET /api/servers/1/capacity` 200、`is_mock` 为真、有 `Mock-` 开头的项目名、`traffic.month_rx + month_tx == 412e9`、`plan.quota_bytes is None`；`/api/servers` 该行 `has_capacity` 为真且包含 `nezha.summarize_server` 的全部 32 个旧键 + `has_detail`（B8 本机回归）；再发"已配置"变体 → `quota_bytes == 5e12`、`reservations.entries` 非空；负例：`schema: 2` → 400、错 token → 401、超过 512 KB → 413；**先发一条普通 ingest，再发容量，再读 `/api/servers/1`，`ingest` 原样还在（不串台）**。全过打印 `DEV-STACK-CHECK-OK`，退出码 0。
  - `--serve [--configured] [--port 5850]`：同上但持续服务（假哪吒在 `127.0.0.1:5851`），`MONITOR_STATIC_DIR` 指向 `frontend/dist` → 浏览器开 `http://127.0.0.1:5850/#/capacity/1` 做 UI 契约验收。
  - `--seed <url> [--configured]`：向已在跑的开发后端重复播种；**先检查 URL 主机，不是 `127.0.0.1 / localhost / ::1` 就拒绝并以退出码 2 结束**（不读 token、不发任何请求——防止把 Mock 数据灌进生产）。
  - 播种时把 `collected_at / probe_at / sizes_at` 改写成 `now − 23 / 180 / 2460`（对应稿件的"23 秒前 / 3 分钟前 / 41 分钟前"）。"已配置"变体 = 同一文档覆盖 `plan = {5e12, 1e9}` 与 `reservations = {"entries":[{"start":5820,"end":5822,"name":"Mock-lab"}],"skipped":0}`。
  - 假哪吒：`websockets.asyncio.server.serve`，每 2 s 发一帧 `{"now": 毫秒, "servers": [{"id": 1, "name": "Mock-cloud-node-01", "host": {...}, "state": {...}, "last_active": 当前 epoch}]}`；`websockets` 主版本 < 14 → 打印明确提示并退出 3（现有 `nezha.py` 用的 `additional_headers` 本来就要求新版客户端）。
- 页面上看到 `Mock-crm` 等名字 = 种子 → HTTP → sqlite → GET → UI 全链路为真。构建产物里不许出现 `Mock-`（测试计划有 grep 门）。

### 3.9 契约 G：systemd 单元与安装器
`deploy/monitor-capacity.service`
```ini
[Unit]
Description=Monitor Dashboard capacity collector (read-only, one-shot push)
After=network-online.target docker.service

[Service]
Type=oneshot
EnvironmentFile=/etc/monitor-collect/env
EnvironmentFile=-/etc/monitor-collect/capacity.env
ExecStart=/usr/bin/python3 /opt/monitor-collect/collect-capacity.py
StateDirectory=monitor-collect
StateDirectoryMode=0700
TimeoutStartSec=900
Nice=10
IOSchedulingClass=idle
CPUWeight=20
# Read-only by construction: the filesystem is read-only for this unit; only the state directory is writable.
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=true
NoNewPrivileges=true
```
`deploy/monitor-capacity.timer`：`OnBootSec=90s`、`OnUnitActiveSec=60s`、`RandomizedDelaySec=5s`、`WantedBy=timers.target`。
`deploy/install-capacity-collector.sh`（root，在目标机上跑；`set -euo pipefail`，**不含 `set -x`、不 echo 任何变量值、不接触 token**）：① `/etc/monitor-collect/env` 不存在 → 退出 1（要求基础采集器已装）；② `install` 三个 py 到 `/opt/monitor-collect/`（`collect-capacity.py` 755，两个模块 644），`install -d -m 700 /var/lib/monitor-collect`；③ `/etc/monitor-collect/capacity.env` **已存在则保留并提示，不覆盖**；不存在则从 `capacity.env.example` 生成（600），调用者传入的 `NGINX_VHOSTS` / `SHARED` 先过字符白名单 `[A-Za-z0-9._:/,*@+=-]`；④ **装单元之前先干跑**：在子 shell 里 `set -a` 源入两个 env 后跑 `python3 /opt/monitor-collect/collect-capacity.py --print > /dev/null`，非 0 即退出 1 不接线；⑤ 装两个 unit → `daemon-reload` → `enable --now monitor-capacity.timer` → 打印 `systemctl status` 尾部。
`deploy/capacity.env.example`：§3.5 表里的容量变量，值全为空或占位。

## 4. Rejected (cheaper) alternatives
**Design it twice（CRITICAL：承重接口 = 容量文档 + 传输接缝）**
- 草图 A"事实文档"：采集器只上报原始事实（vhost 指令、`ss` 行、iptables 规则文本），后端或前端做串联与推断。优点：调规则不用重装采集器。缺点：更多敏感原文离开节点（规则全文、nginx 细节，擦红线 1 的边）；逻辑拆在两处；调试时数据不在手边。
- 草图 B"视图文档"（**选中**）：串联与推断在节点上做完，只上报结论（名字 + 数字 + 枚举）。离开节点的数据最少；调规则 = scp 一个文件、不重启任何服务；`--print` 可在真机上直接看结果。
- 传输：搭在 `collect-linux.py` 载荷里（一个推送、一个进程）vs 独立程序 + 同一路由的 `kind` 判别（**选中**）。前者要把 ~900 行只给一台机用的代码发到 18 台节点、让每分钟推送变慢、把大文档塞进每次 WS 广播都要解析的 `ingest` 表。

**逐项否决**
- **改 `collect-linux.py`**：文件会超 800 行；全舰队共用，部署面 = 18 台；B6/B8 的回归面从 0 变成全部。→ 独立文件、只装一台。
- **重活放在每分钟那次运行里（推送后再做）**：整点 du 可能跑几分钟，那次推送间隔被拉长、逼近 300 s 过期线，B6 的"推送耗时不超过间隔"字面不保。独立单元后基础推送**按构造**不受影响。
- **`systemd-run` 临时单元**：不用装 unit 文件，但把调度逻辑藏进采集器、`list-timers` 里看不见。→ 两个静态 unit，平淡可查。
- **新 POST 路由**：SPEC 明令禁止。**存进 `ingest` 表**：会被每次 WS 广播解析。
- **解析 `ufw status`**：输出形态多（应用配置、范围、LIMIT、接口规则），而且看不见 ufw 之外的规则——会给出错误的"挡住"，这是最危险的错法。
- **完整模拟 FORWARD 路径**：Docker 新版在自己的链里用 ipset，遇到就全是 `unknown`。→ 只评估所有者真正下规则的 `DOCKER-USER`，其余按 Docker 文档行为处理，并用 B3 实测兜底。
- **从本机连自己的公网 IP 来测**：走的是回环路径，防火墙几乎全放行，结论必然偏"通"。**外部探测节点**：要另一台带 v4+v6 出口的机器常驻跑探针，超范围。
- **vnstat / 云厂商 API / 主动测速**：红线 7、简报 §5。
- **直接读 cgroup 文件拿容器资源**：要猜 cgroup v1/v2 与驱动路径，未实测不敢写；`docker stats` 是文档化接口（代价：CPU 是 1 秒快照，已标 ponytail 上限）。
- **PM2 读 pid 文件 + `/proc`**：依赖 PM2 内部目录约定，且看不到已停的应用。→ `pm2 jlist`（文档化），加"守护进程在才调用 + 钉 `PM2_HOME` + 字段白名单"。
- **`docker system df` / `docker ps -s`**：遍历工作由 dockerd 做，无法降优先级。→ 自己 `du`（单元级 `Nice` + `IOSchedulingClass=idle`）。
- **按 DNS 解析去探测域名**：产生外部流量与 DNS 依赖；回环 + SNI 测的正是这台机器负责的那一段。**`openssl` 读证书文件**：握手里就有到期日，而且是用户真正看到的那张证书。
- **读容器 env 里的 `DATABASE_URL` 来做库归属**：违反红线 1（只读元数据）。→ 名字词重叠启发式 + 未归属单列（§8 Q1）。
- **自动识别共享库容器**：项目自带的 pg 容器会被误判成共享。→ 一行 env 配置。
- **把稿件类名全改成 `cap-` 前缀**：与契约逐元素对照变难。→ 类名不动，加 `.cap` 作用域。**sparkline 用 ECharts**：两条 SVG 折线 15 行就够。
- **在 `main.py` 里加开发用假节点开关**：生产代码里留后门式开关。→ 进程外的假哪吒（`dev_stack.py`），后端零特判。**FastAPI `TestClient`**：要引入 `httpx` 新依赖。
- **预留表顺手支持库归属映射行**：没人要求；Kuo 在 Q1 选了再加。

## 5. Components, data contracts, test seams & ticket split

### 5.1 文件
| 组件 | 文件 | 性质 |
|---|---|---|
| 后端容量逻辑 | `backend/capacity.py`（新） | 校验 + 入库编排 + GET 组装 |
| 后端存储 / 路由 | `backend/store.py`、`backend/main.py`（改） | 3 表 + 6 方法；3 处最小改动 |
| 可执行契约 / 开发栈 | `backend/capacity_mock.json`、`backend/dev_stack.py`（新） | Mock 样例；假哪吒 + 真后端 + 种子 |
| 防火墙推断 | `agent/capacity_firewall.py`（新，纯） | 解析 + 三值走链 |
| 发现与串联 | `agent/capacity_discovery.py`（新，纯） | 各解析器 + `build_doc` |
| 采集器外壳 | `agent/collect-capacity.py`（新） | 命令白名单、分层缓存、探测、du、推送 |
| 部署物 | `deploy/monitor-capacity.service`、`deploy/monitor-capacity.timer`、`deploy/install-capacity-collector.sh`、`deploy/capacity.env.example`（新） | — |
| 页面 | `frontend/src/Capacity.jsx`、`CapacityTables.jsx`、`capacityModel.js`、`capacity.css`（新）；`main.jsx`、`api.js`、`Overview.jsx`、`Detail.jsx`、`styles.css`（改） | UI |
| 自检 | `backend/test_capacity.py`、`agent/test_capacity_firewall.py`、`agent/test_capacity_discovery.py`、`agent/test_collect_capacity.py`、`frontend/src/capacityModel.test.mjs`（新） | 无框架 assert / `node --test` |
| 文档 | `README.md`（改，仅 T6） | — |
**不改**：`agent/collect-linux.py`、`agent/collect-macos.py`、`agent/collect-windows.ps1`、`backend/nezha.py`、`frontend/src/staleness.js`、`deviceImage.js`、`charts.jsx`、现有 unit 与安装脚本。

### 5.2 测试接缝（Test plan 只在这些接缝上写；期望值全部手算或取自规范，不许照实现重算）
| 接缝 | 测什么（含独立期望值） | 怎么跑（Windows） |
|---|---|---|
| **S1** `Store` 流量与容量方法 | 序列（`iface="eth0"`）：`t0=1796083080`（2026-11-30 23:58 UTC）`(1000,2000)` → 只立基线；`t1=1796083140` `(1500,2600)` → 11-30 = `(500,600)`；`t2=1796083230`（12-01 00:00:30）`(1700,2900)` → 12-01 = `(200,300)`；`t3=1796083290` `(100,50)`（重启）→ 12-01 = `(300,350)`；`t4=1796083350` 换成 `eth1 (5000,5000)` → 不变。`traffic_summary(now=t4)` = `{month:"2026-12", day:"2026-12-01", since:"2026-12-01", month_rx:300, month_tx:350, today_rx:300, today_tx:350}`；`traffic_summary(now=t1)` 的 `month_rx/tx = 500/600`、`since:"2026-11-30"`。`save_capacity` 后 `capacity_keys` 含该 key，`load_capacity` 取回同一文档。`peaks`：写入三行 metrics（cpu 10/46.7/20）→ `cpu == 46.7`；无行 → 全 `None` | `MONITOR_STATIC_DIR=/nonexistent python backend/test_capacity.py` |
| **S2** `validate_capacity` / `ingest_capacity` / `capacity_response` | 合法文档通过；`schema: 2`、`capacity` 非 dict、`projects` 是 dict、`capacity_key` 为空 → `ValueError`；`counters.rx_bytes = -1` / `True` / `"5"` → 文档照存、流量不累计；`capacity_response` 无数据 → `None`，有数据 → 含 `age`、`traffic`、`peaks.hours == 24`。回归：`python backend/test_overlay_storage.py` 原样全过 | 同上 |
| **S3** 后端 HTTP 全链路 | §3.8 `--check` 的全部断言（含不串台、401/400/413、32 个旧键 + `has_capacity`） | `python backend/dev_stack.py --check` |
| **S4** `capacity_firewall.port_reach` | 夹具 **F1**（仿 ufw 的 v4 filter，`INPUT` 策略 DROP，含 `ts-input`、`ufw-before-input`、`ufw-not-local`、`ufw-user-input`；用户规则：22 为 `ufw limit` 形态〔`recent --set` / `recent --update … -j ufw-user-limit` / `-j ufw-user-limit-accept`〕、`multiport 80,443` ACCEPT、`-s 100.64.0.0/10 --dport 5850` ACCEPT、`--dport 6000:6007` ACCEPT、`-i tailscale0` ACCEPT），WAN = `eth0` / `203.0.113.10`：tcp **22 → open、80 → open、443 → open、6003 → open、5850 → blocked、8888 → blocked**；udp 41641（`ts-input` 里 ACCEPT）→ open。夹具 **F2**（`DOCKER-USER`：`-i eth0 -p tcp -m conntrack --ctorigdstport 3000 --ctdir ORIGINAL -j DROP`；`! -s 100.64.0.0/10 -i eth0 -p tcp -m tcp --dport 9000 -j DROP`；`-j RETURN`；nat 的 `DOCKER` 链有 3000→172.18.0.2:3000、6380→172.18.0.3:6379、9000→172.19.0.2:9000、`-d 127.0.0.1/32 … 5861`）：已发布 **3000 → blocked、6380 → open、9000 → blocked**；`find_dnat(…, 5861, "203.0.113.10")` → `None`。夹具 **F3**：在 F1 的 `INPUT` 顶部插入 `-m geoip --src-cc XX -j DROP`（不认识的匹配）→ 443 → **unknown**；改成 `-m set --match-set mock-blocklist src -j DROP` → 443 → **open**。v6：F1 的 ufw6 版（无 nat DNAT）下已发布且有 `[::]` socket 的 3000 → blocked；`rules=None` → unknown；`wan_addr=None` → na；filter 里没有 `DOCKER-USER` 但 DNAT 命中 → unknown。走链器：深度 / 预算超限 → unknown；`-g` 子链 RETURN 即返回 | `python agent/test_capacity_firewall.py` |
| **S5** `capacity_discovery` 各解析器 | nginx 夹具（`upstream mock_api { server 127.0.0.1:5860; }`；80 跳转块 + 443 主块同名；主块含被注释掉的 `# proxy_pass http://127.0.0.1:9999;`、`include /fake/proxy/crm/*.conf;`〔注入内容 `location / { proxy_pass http://127.0.0.1:5861; }`〕、`location /api/ { proxy_pass http://mock_api; }`、`root /www/wwwroot/crm.example.com;`）→ **恰好 1 个站点**：`names == ["crm.example.com","www.crm.example.com"]`、`probe == {addr: None, port: 443, tls: True}`、`local_ports == [5861, 5860]`、不含 9999、`php is False`。`parse_ss`：`0.0.0.0:22`、`[::]:22`、`*:5841`、`127.0.0.53%lo:53`、`[::1]:6379`、无进程列的行各一条的字面期望。`bind_scope` / `families` / `is_public`（`203.0.113.10` 与 `2001:db8::1` 为公网，`100.64.0.10`、`172.18.0.2`、`fe80::1` 不是）。`parse_stats`：`"12.5%"` → `0.125`；`"910MiB / 7.7GiB"` → `954204160`。`parse_pm2`：夹具的 `pm2_env` 里放 `"MOCK_SECRET": "CANARY-do-not-leak"` → 输出的 JSON 文本里**不含** `CANARY`。`parse_reservations`：`5820-5822 Mock-lab`、`5890 Mock-x`、注释行、`70000 bad`、`abc` → 2 条 + `skipped == 2`。`is_du_path`：`/`、`/www`、`/etc/nginx`、`/var/lib/docker/overlay2/x`、`/proc/1` 为假；`/www/wwwroot/a`、`/var/lib/docker/volumes/v1/_data`、`/root/app` 为真。`attribute_dbs`：`crm_prod` → `Mock-crm`；`portal` → `Mock-portal`；`zzz_unknown` 与 `mock_shared`（平局）→ 未归属 | `python agent/test_capacity_discovery.py` |
| **S6** `build_doc` 串联 | 合成场景：容器 `Mock-crm-web`（compose `Mock-crm`，发布 `127.0.0.1:5861`）、`Mock-crm-api`（同项目，host 网络，socket `127.0.0.1:5860` 经 cgroup 归它）、`Mock-crm-init`（同项目，`exited 0`、策略 `no`）、`Mock-worker`（compose `Mock-bot`，无端口）、`Mock-pg`（共享，`127.0.0.1:5432`）、`Mock-cache`（compose `Mock-portal`，发布 `0.0.0.0:6380` + `[::]:6380`）、`Mock-portal-web`（同项目，`exited 1`、策略 `always`，`bindings` 有 `127.0.0.1:5812`）；PM2 `Mock-blog`（socket `0.0.0.0:5830` 的 pid 的父进程是它）；站点 crm→5861+5860、blog→5830、portal→5812、legacy→5822、docs（只有 `root /www/wwwroot/docs.example.com`）；规则用 F1+F2。期望：项目恰为 `Mock-crm`（`running/expected == 2/2`，ports 含 5861、5860）、`Mock-blog`（kind `pm2`）、`Mock-portal`（`1/2`）、`docs.example.com`（kind `static`）；孤儿 workload 恰为 `Mock-bot`；孤儿域名恰为 `legacy.example.com`（`dead_upstream`，`target == ":5822"`）；`shared` 恰为 `Mock-pg`；端口行 6380：`scope any`、`v4 open`、`v6 blocked`、`project == "Mock-portal"`；5432：`scope lo`、`v4/v6 == na`、`tag == "shared"`；5830：`owner_type pm2`。**键集对齐**：`build_doc` 输出的顶层键、项目项键、端口项键、`host` 键 == `backend/capacity_mock.json` 对应键集 | 同 S5 文件 |
| **S7** 采集器外壳 | `COMMANDS` == 钉死的字面量；源码中 `subprocess.` 出现 1 次、不含 `shell=True` / `os.system` / `Popen`；不含打印 token 的语句。`probe()`：对线程内的本机 `http.server`（200）→ `http == 200`、`error is None`、`ms` 为非负整数；对已关闭端口 → `error == "refused"`（Windows 上若表现为超时则接受 `refused` 或 `timeout`）。`cert_days`：`"Jun  1 12:00:00 2027 GMT"` 对 `now = 2027-05-22 12:00:00 UTC` → `10`。缓存：损坏文件 → 空缓存；`tier_due`：上次 299 s 前 → 否，300 s 前 → 是。`parse_plan`：`"5000"` → `5e12`；空、`"abc"`、`"-1"` → `None`（后两者带一条 `config:` 错误）。缺 `MONITOR_URL` → 退出码 1。三个文件 `ast.parse(feature_version=(3, 8))` 通过 | `python agent/test_collect_capacity.py` |
| **S8** `capacityModel.js` | 余量：`mem_total 8 GiB / available 6 GiB / free 2 GiB`、`cpus 4`、实时 CPU 25%、`disk_free 100e9`，三个在跑项目内存 `[512 MiB, 1 GiB, 2 GiB]`、CPU `[0.1, 0.2, 0.5]`、磁盘 `[1e9, 2e9, 10e9]` → `room_mem == 5 GiB`、`n_mem == 5`、`n_cpu == 15`、`n_disk == 50`、**`N == 5`、最紧 = 内存**；条宽 25% / 50% / 12.5%；四个样本 `[1,2,3,10]` GiB → 中位 2.5 GiB。项目状态十例（见 §3.7：正常、证书 9 天 → warn、502 → crit、`timeout` → crit、`0/2` + 503 → off、static 200 → ok、`unhealthy 1` → crit、`1/2` → warn、404 → ok、pm2 非 online → off）。端口：稿件里的五行逐一（22 any open/open → 无、6380 any open/blocked → `row-crit`、5830 any blocked/unknown → `row-warn`、8008 ts → 无、5432 lo → 无）+ `v4 blocked / v6 open` 的 9000 → `row-crit` + 只听 v6 的 443（`any`、`v4 na`、`v6 open`）→ 无 + 私网 `addr`（`na/na`）→ 无。账本：监听 5800(A) 5801(B) 5804(A) 5850(进程)、预留 5820–5822 → 用 2 / 预留 1 / 闲 7，5800 块 `who == "A · B"`；预留表 `null` → 用 2 / 闲 8。流量：`since 2026-11-21`、`now = 2026-11-26T00:00:00Z`、已用 50e9、额度 1e12 → 5.0%、预计月底 100e9、标签 `自 11-21 起统计`；额度 `null` → 百分比为 `null`。格式：`412e9 → "412 GB"`、`14.6e9 → "14.6 GB"`、`5e12 → "5 TB"`、`640e6 → "640 MB"`、`null → "—"`；`fmtMem(954204160) → "910 MB"`。稀疏文档 `{schema: 1, host: {}}` 走完全部推导不抛异常。以 `backend/capacity_mock.json` 为输入：项目行数 18、默认排序首行状态为 `crit` | `node --test frontend/src/capacityModel.test.mjs` |
| 活体（T6） | B1–B8，见 §5.5 | SSH + 外部连接 |
明确**不**单测：systemd 单元（`systemd-analyze verify` 在目标机上跑）、安装器（`bash -n` + 目标机干跑）、TLS 探测分支（本机造不出受信证书；由生产 B2 验证）、`/proc` 读取薄壳。

### 5.3 票（稳妥第一；流水线并行上限 2）
| 票 | 交付（端到端） | 阻塞 | 文件集（独占） | 并行 |
|---|---|---|---|---|
| **T1 地基：后端契约 + Mock 链路** | 3 表 + Store 方法、`capacity.py`、ingest 分支、GET 路由、`has_capacity`、`capacity_mock.json`、`dev_stack.py`、S1–S3 全绿。开工第一步：把 §5.1"不改"清单里的文件做 sha256 基线存 `.build/ops/cap-baseline.sha256`（gitignored；`collect-linux.py` 等工作区已有上一轮未提交改动，不能用 git status 证明"本轮没动"） | — | `backend/store.py`、`backend/main.py`、`backend/capacity.py`、`backend/capacity_mock.json`、`backend/dev_stack.py`、`backend/test_capacity.py` | **单独先行** |
| **T2 防火墙推断模块** | 第一步**真机只读取样**（清单见下）+ `check_samples.py` 核对假设；`capacity_firewall.py` + S4；用真机 `iptables-save` / `ss` 样本回放出一张结论表（只在终端 / `.build/`，供中途评审） | T1 | `agent/capacity_firewall.py`、`agent/test_capacity_firewall.py`；本机 gitignored：`.build/cap-samples/*` | PARALLEL-SAFE（与 T5） |
| **T3 发现与串联模块** | `capacity_discovery.py` + S5、S6（含与 Mock 样例的键集对齐）；真机样本回放 | T1、T2 | `agent/capacity_discovery.py`、`agent/test_capacity_discovery.py` | PARALLEL-SAFE（与 T5）；与 T2/T4 串行 |
| **T4 采集器外壳 + 单元 + 安装器** | `collect-capacity.py` + S7、两个 unit、安装器、`capacity.env.example` | T2、T3 | `agent/collect-capacity.py`、`agent/test_collect_capacity.py`、`deploy/monitor-capacity.service`、`deploy/monitor-capacity.timer`、`deploy/install-capacity-collector.sh`、`deploy/capacity.env.example` | PARALLEL-SAFE（与 T5）；与 T2/T3 串行 |
| **T5 前端容量大屏** | 路由 + 页面 1:1 + 模型 + S8 + 两处入口；`npm run build` 通过；`dev_stack.py --serve` 下页面显示 `Mock-` 数据 | T1 | `frontend/src/Capacity.jsx`、`CapacityTables.jsx`、`capacityModel.js`、`capacityModel.test.mjs`、`capacity.css`、`main.jsx`、`api.js`、`Overview.jsx`、`Detail.jsx`、`styles.css` | **PARALLEL-SAFE（与 T2 / T3 / T4）**：文件集与 `agent/`、`deploy/`、`backend/` 不相交；唯一接口 = §3.3 文档 + §3.4 GET 响应，已钉死并由 T1 的 `capacity_mock.json` 物化 |
| **T6 文档 + 部署 + 验收** | README；安全审查；生产部署；B1–B8 | T1–T5 | `README.md` + 远端；本机 gitignored：`.build/ops/*` | **串行，最后** |
建议调度：`T1` → `{T2 → T3 → T4}` ∥ `T5` → **中途顾问评审放在 T3 完成之后** → `T6` → 完工核签。并行判定依据：T5 与采集器三票文件集可证不相交、接口已物化。**若 T2–T4 的真机取样迫使 schema 变更，必须停下回到编排者（串行改 T1 的样例与 §3.3），不许各改各的。**

**T2 真机只读取样清单**（经 `.build/ops/hosts.sh` 的 `on_dash`；输出只进 `.build/cap-samples/`，含真实名字，绝不进任何入库文件、测试或消息；夹具一律手写合成）：`python3 --version`；`ss -H -tulnp`；`ip -j addr show`；`cat /proc/net/route`；`iptables-save`；`ip6tables-save`；取 3 个容器 id 跑一次带 `INSPECT_FORMAT` 的 `docker inspect`；`docker stats --no-stream --no-trunc --format '{{json .}}'` 前 3 行；`ps -eo pid,args` 里含 `God Daemon` 的行；**该行存在时才**跑 `pm2 jlist`，并在远端用 `python3 -c` 立刻缩成白名单字段再落盘（原始输出含应用环境变量，不许落盘）；vhost 文件里以 `server / upstream / listen / server_name / root / include / proxy_pass / fastcgi_pass / grpc_pass / uwsgi_pass` 开头的行；`systemctl cat monitor-collect.service monitor-collect.timer`。`check_samples.py` 断言：每行 inspect 输出是合法 JSON 且含模板里的全部键；`ss` 行的第 5 列能拆出地址与端口；`iptables-save` 含 `*filter` 与 `:INPUT`；PM2 标题能被 `God Daemon \((.+?)\)` 匹配；Python ≥ 3.8。**任一不符：停票并报告断言文本（不带真实名），不许自行改解析规则。**

### 5.4 测试计划草案（reviewer 定稿进 STEPS.md；ds-tester 在 Windows + bash 本机可跑）
```
run: node --version && python -c "import sys, fastapi, uvicorn, websockets; assert int(websockets.__version__.split('.')[0]) >= 14, websockets.__version__; print(sys.version)"
run: MONITOR_STATIC_DIR=/nonexistent python backend/test_capacity.py
run: MONITOR_STATIC_DIR=/nonexistent python backend/test_overlay_storage.py
run: python backend/dev_stack.py --check
run: python agent/test_capacity_firewall.py
run: python agent/test_capacity_discovery.py
run: python agent/test_collect_capacity.py
run: python agent/test_collect_linux.py && python agent/test_collect_macos.py
run: node --test frontend/src/capacityModel.test.mjs
run: node --test frontend/src/staleness.test.mjs && node --test frontend/src/deviceImage.test.mjs
run: cd frontend && npm run build
run: ! grep -rn "Mock-" frontend/src --include=*.jsx --include=*.js --include=*.css | grep -v "\.test\.mjs"
run: ! grep -rln "Mock-" frontend/dist/assets
run: sha256sum -c .build/ops/cap-baseline.sha256
run: test "$(grep -cE '^@app\.post\(' backend/main.py)" = 4 && test "$(grep -cE '^@app\.(put|delete|patch)\(' backend/main.py || true)" = 0 && test "$(grep -cE '^@app\.get\(' backend/main.py)" = 5
run: python -c "import ast; [ast.parse(open(f, encoding='utf-8').read(), feature_version=(3, 8)) for f in ('agent/collect-capacity.py','agent/capacity_discovery.py','agent/capacity_firewall.py')]"
run: bash -n deploy/install-capacity-collector.sh && ! grep -nE 'set -[a-zA-Z]*x' deploy/install-capacity-collector.sh && ! grep -q $'\r' deploy/install-capacity-collector.sh
run: python backend/dev_stack.py --seed http://203.0.113.10:5850; test $? -eq 2
run: <公开仓库卫生脚本：扫描本轮新增/修改的入库文件，IPv4 字面量必须落在 127.0.0.0/8、0.0.0.0、203.0.113.0/24、192.0.2.0/24、198.51.100.0/24、100.64.0.0/24、10.0.0.0/8、172.16.0.0/12、192.168.0.0/16、224.0.0.0/4、255.255.255.255 之内（注意 100.64 只放行 /24：真实 tailnet 地址也在 100.64.0.0/10 里）；域名必须以 example.com / example.org / example.net / .invalid 结尾（白名单：已有文件里的厂商域名）>
```
（路由计数说明：顶层 `@app.get` 现有 4 个 + 新增 1 个 = 5；SPA 兜底那个缩进在 `if` 里，不计入。）
生产 / 手工行（编排者执行；真实主机经 `.build/ops/hosts.sh`，T6 给它补 `CAP_ID`、`PUB4`、`PUB6`）：见 §5.5 的 B1–B8。UI 契约验收（`UI:` 轴）：`python backend/dev_stack.py --serve --configured` 与不带 `--configured` 各一次，编排者用浏览器对照 `design/mockups/v2.html` 的两种演示状态截图。

### 5.5 T6 部署与验收（按序；任何一步不符即停，不改期望值）
0. **前置**：§5.4 本机行全绿；`security-review` 过 `agent/collect-capacity.py`、两个 `capacity_*.py`、安装器、`backend/capacity.py` 与 ingest 分支；中途顾问评审已完成。
1. **基线（只读）**：`/api/servers` 存 `.build/ops/cap-before.json`；**B6 前**：每 60 s 读一次 `/proc/loadavg` 的 load1，共 10 次取均值，并记 `monitor-collect.service` 最近一次运行时长；生产 `backend/main.py`、`store.py` 的 sha256 必须等于 `git show HEAD:backend/<file>` 的 sha256——**不等就停**（生产有未知改动，不覆盖，报行数差）；记下这两个文件的属主/权限、`nezha.py` 的 sha256。
2. **备份**（文件名带时分秒）：`main.py`、`store.py` 各 `cp -p` 一份；sqlite 用 `python3 -c` 的 `sqlite3.Connection.backup` 在线备份；`frontend/dist` 打 tgz。
3. **后端**：scp `main.py`、`store.py`、`capacity.py` 到临时目录 → `install` 成原属主/权限 → `systemctl restart monitor-dashboard` → 60 s 内 `/api/servers` 节点数不变、每行多且仅多 `has_capacity`、在线集合 ⊇ 基线在线集合；`nezha.py` sha256 未变。**绝不上传 `nezha.py`，绝不在生产目录跑 git。**
4. **前端**：本机 build → scp tgz → 解包 → 生产首页引用的 `assets/index-*.js` 与本机 `dist/index.html` 一致。
5. **采集器**（必须在第 3 步之后——旧后端虽会 400 拒收，仍按此序）：scp 三个 py、两个 unit、安装器、env 样例到临时目录 → 写 `/etc/monitor-collect/capacity.env`（600；vhost glob、共享容器名取自机群清单，额度/带宽留空）→ **手工干跑**：源入两个 env 后在临时目录跑 `collect-capacity.py --print --force`（输出只进终端 / `.build/`）→ 把 `errors` 与项目 / 孤儿 / 端口三张清单给 Kuo 过目一次（等价于"逻辑原型"环节）→ 跑安装器（内含一次 `--print` 干跑，缓存已热）→ timer 启用。若 `errors` 含 `pm2: jlist failed`：停下报 Kuo，不放开 PM2_HOME 写权限（中途评审第 7 条）。
6. **验收**
   - **B1**：在机上取 `docker ps -a` 的 compose 项目标签集合、PM2 应用名集合、vhost 的 `server_name` 集合，与 `GET /api/servers/$CAP_ID/capacity` 比：每个 compose 项目 / PM2 应用都出现在某项目的 workload 所属组、或孤儿 workload、或共享里；每个 `server_name` 都出现在某项目域名或孤儿域名里。差集必须为空。
   - **B2**：每个域名三项齐全或带明确 `error`；在 `capacity.env` 里临时加 `MONITOR_CAPACITY_EXTRA_PROBES=capacity-probe-test.invalid`，下一轮探测后页面"没有后端的域名"里出现它且显示"探测失败"，整页正常；随后删掉该行并确认它消失。
   - **B3**：对端口表里**全部** `scope == any` 的 TCP 行（上限 20 个，不少于 5 个），从机器外部对公网 IPv4 做 5 s 连接测试：页面 `open` ⇔ 连得上，`blocked` ⇔ 连不上；`unknown` 行只记录实测结果。IPv6 同法，需要一台有 v6 出口的机器（SPEC 开放风险：找不到就如实报告"IPv6 未核实"，交所有者）。任何不一致 = FAIL，修推断器。UDP 行不在此项。
   - **B4**：页面公式在场；页面的"应用实占"与机上 `MemTotal − MemAvailable` 相差 ≤ 5%。
   - **B5**：生产未配置额度 → 显示"未配置额度"、无百分比（已配置分支由 S3、S8 与开发栈截图覆盖）。
   - **B6 后**：timer 启用 2 分钟后再取 10 次 load1 均值（窗口包含首次定时运行）；`后均值 − 前均值 ≤ 0.20`；`monitor-collect.service` 运行时长与基线同量级且 < 60 s；容量单元稳态运行（日志摘要行）< 30 s；另记一次整点大小层的耗时。load 超阈重测一次，仍超即停并报数字。
   - **B7**：§5.4 的卫生脚本与路由计数行。
   - **B8**：`/api/servers` 每行键集 ⊇ 基线键集；节点总数不变；全量节点在线集合 ⊇ 基线。
7. **README**：新增容量大屏 / 容量采集器 / 自检命令 / 安全模型（只读白名单）段落；不含真实名。
**回滚（仅供参考，未经 Kuo 明示不执行）**：先 `systemctl disable --now monitor-capacity.timer` → 再还原后端两个文件并重启 → 还原 dist。新表留着无害。

## 6. Risks & red lines
| # | 风险 / 红线 | 处置 |
|---|---|---|
| R1 | **可达结论错误**，尤其把"通"说成"挡住" | 三值走链：不认识的匹配只能得到"未核实"；包模型写明；页面脚注标"推断"；B3 用外部真实连接对 v4/v6 全量 `any` 端口核对；中途顾问评审专看这一块 |
| R2 | **root 采集器在共享生产机**（红线 1、2：只读、不改任何东西） | 命令白名单 + 测试钉死；无 shell；参数全是 argv；全部带超时；`docker exec` 只跑常量 SQL 的 `psql`；`ProtectSystem=strict` + `ProtectHome=read-only`（文件系统层面只读）；不读 env / compose / 日志 / 库内容；`docker inspect` 用模板不取 env；`pm2 jlist` 立刻缩成白名单并有 canary 测试 |
| R3 | PM2 CLI 连不上守护进程会**自己起一个** | 只有在 `/proc` 里找到活着的 God Daemon 才调用，并把 `PM2_HOME` 钉成它的；找不到就不调用 |
| R4 | **负载**（红线 5、B6） | 独立单元 `Nice=10` / IO idle / `CPUWeight=20`；探测 5 分钟一次且 4 并发 + 5 s 超时；du 一小时一次、单路径 120 s、整层 600 s 预算；基础每分钟推送**一个字节不变** |
| R5 | 旧后端把容量载荷当普通 ingest **覆盖节点数据** | 载荷没有顶层 `server_key` → 旧后端 400；部署顺序后端先于采集器；回滚顺序相反 |
| R6 | **生产后端部署**（非 git、`nezha.py` 不可覆盖） | 覆盖前比对 sha256、不等即停；带时分秒备份（文件 + sqlite 在线备份 + dist）；只传三个文件；重启后全量节点核对 |
| R7 | 另一只读消费者（红线 4、B8） | 只多一个 `has_capacity`；S3 本机断言 32 个旧键仍在；B8 活体比键集 |
| R8 | **公开仓库**（红线 6、B7） | 夹具只用占位段；真机样本只在 `.build/`；卫生脚本（100.64 只放行 /24）；开发 token 运行时生成；错误短语不带命令输出 |
| R9 | nginx 配置形态多（include、upstream、lua 块） | 容错词法、单文件失败隔离并进 `errors`、include 只跟绝对路径且限深限量；B1 用真机集合核对 |
| R10 | 库归属启发式归错 | 只在"唯一最高分"时归属，否则单列为"未自动归属"；§8 Q1 给 Kuo 选 |
| R11 | 每项目 CPU 是 1 秒快照，会抖 | 中位数对抖动不敏感；已标 ponytail 上限与升级路径 |
| R12 | 月流量精度 | 重启丢失 ≤1 个采集间隔的字节；UTC 日界；首月不完整（恒显"自 X 起统计"）；额度口径待 Kuo 确认（Q2） |
| R13 | 加固选项挡住 `pm2` / `docker` CLI | 不预置写权限回退；干跑用单元同款沙箱属性（`systemd-run --wait --pipe -p ...`）提前暴露；出错即停报 Kuo |
| R14 | 节点 Python 低于 3.8 / 本机 `websockets` < 14 | 取样核对版本；`ast` 版本门；测试计划首行预检 |
| R15 | **信任边界** | 后端：Bearer 不变 + 大小上限 + schema / 类型校验 + 计数器类型校验；采集器：一切命令输出按不可信文本解析（坏行跳过、JSON 失败不崩）、域名 / 容器名 / 路径进命令前过正则或 `is_du_path`、路径前加 `--`；前端：React 默认转义、不拼链接 |
| R16 | **数据丢失** | 无任何删除；缓存原子替换；新表只增；`capacity.env` 已存在不覆盖；预留表坏行计数上报而不是静默丢 |
| R17 | **可访问性** | §3.7 清单（键盘、aria、颜色 + 文字、横向滚动、reduced-motion 沿用全局规则） |
| R18 | CSS 串味 | `.cap` 作用域；总览与详情除两处入口外 DOM 不变；T5 完成后目视总览 / 详情无回归 |
| R19 | 页面暴露拓扑（端口 + 防火墙结论） | 仍只在 Tailscale 内的 5850；不开新端口；与现有 GET 同一信任域（未加鉴权，与现状一致） |
| R20 | 容量单元长跑 / 重叠 | oneshot 单实例；`TimeoutStartSec=900`；长跑只影响容量数据新鲜度（页头圆点会显示），不影响节点在线判定 |

观察（未改，交编排者知晓）：`backend/requirements.txt` 写 `websockets>=12.0`，但 `nezha.py` 的 `additional_headers` 实际需要新版客户端；`api_ingest` 旧路径对非对象 JSON 会 500（既有行为）；工作区里未跟踪的项目 `CLAUDE.md` 含真实 tailnet 地址——提交前请确认是否应加入 `.gitignore`。

## 7. ADRs recorded
> 已先查 ADR 库（`manage_adr get`）：现有 6 条（2026-10-08）不涉及本次的任何决策，其中"采集器按平台分文件、只读由构造保证"的先例（第 2 条）被本设计沿用。
> **写入失败**：`manage_adr update` 三次均返回 `write_error`（包括把现有内容原样写回的幂等尝试；`get` 复核现有内容完好）。下列 10 条全文记录于此，请编排者在可写的会话里原样追加持久化。

- **C1 容量采集器独立成程序 + 独立 timer，只装云主力机**；`collect-linux.py` 与每分钟推送不动。否决：并入基础采集器、推送后顺带做重活、`systemd-run`。
- **C2 传输复用 `POST /api/ingest`**：`kind: "capacity"` + `capacity_key`，故意没有顶层 `server_key`（旧后端 400 而非覆盖）；独立 `capacity` 表（不进 `load_all_ingest` 热路径）；只新增一个 GET；行上只增 `has_capacity`。
- **C3 容量文档是节点上生成的视图模型（schema 1）**：串联与推断在采集器，后端不透明存取并补月流量与峰值，前端管阈值与格式。否决：上报原始事实。
- **C4 公网可达 = 对 `iptables-save` / `ip6tables-save` 的有界三值走链**，"从没来过的普通公网客户端"包模型；宿主 socket 走 `INPUT` + 策略；有 DNAT 的 Docker 发布端口只评估 `DOCKER-USER`（DROP = 挡住；ACCEPT/RETURN = 放行）；不认识的匹配只能得到"未核实"；B3 外部实测核对。否决：解析 `ufw status`、完整 FORWARD 模拟、自连、外部探针。
- **C5 月流量由后端按 WAN 网卡计数器差累计到 UTC 日桶**；首样本或换网卡只立基线；计数器变小从零算；额度 / 带宽是采集器 env，随文档 `plan` 上报（`null` = 未配置，绝不显示 0%）。否决：vnstat、云 API、哪吒累计值。
- **C6 三层节奏**：快层每次、探测层 300 s、大小层 3600 s，缓存放 systemd StateDirectory；单元加固 `ProtectSystem=strict` / `ProtectHome=read-only` / `Nice=10` / IO idle。
- **C7 只读由构造保证**：单一 `COMMANDS` 白名单；`docker inspect` 用 Go 模板不取 env；`pm2 jlist` 仅在发现活的 God Daemon 时调用、钉 `PM2_HOME`、结果立刻缩成白名单；不读 env / compose / 日志 / 库内容。
- **C8 域名健康 = 回环 + SNI + 开启校验的 TLS**（证书天数取自握手），只读状态行、不跟跳转；B2 的假目标经 `MONITOR_CAPACITY_EXTRA_PROBES` 注入。否决：按 DNS 探测、`openssl` CLI、非校验重试。
- **C9 库 → 项目归属 = 名字词重叠、唯一最高分才归属**，否则"未自动归属"；共享容器由 `MONITOR_CAPACITY_SHARED` 点名。否决：读容器 env。
- **C10 前端**：稿件 CSS 原样加 `.cap` 作用域（类名与契约一致）；纯函数模型 `node --test`；可排序表头补键盘可达。开发：`dev_stack.py` 单进程假哪吒 + 真后端 + 真 HTTP 播种，拒绝非回环 URL。

## 8. Open questions for Kuo
**UI 契约可行性告警（只报警，不擅自砍）**
- **Q1 "库"这一列的归属做不到百分百。** 不读容器 env 就不知道哪个项目连哪个库。原样实现（精确归属）要么让采集器读容器环境变量里的连接串（我不建议：违反"只读元数据"红线），要么你维护一张"库 → 项目"对照表（违背"不手工维护"）。简化方案（**我的默认**）：按名字里的词自动匹配，只在唯一匹配时归属；匹配不上的库在"配置残留"卡里逐个列出，标"未自动归属的库"。上线后看真实命中率，不满意再加对照表（约 15 行）。
- **Q2 额度口径。** 契约写的是"本月已用（进 + 出）"。你这个套餐的月流量额度是按**进 + 出**算，还是只算**出站**？只算出站的话百分比会被高估，需要你确认（改动只在前端一行）。另外简报 §7.1 的额度和带宽数值给了就填，不给先显示"未配置额度"。
- **Q3 每项目 CPU 是"采样那一秒"的数。** 契约里的 CPU 列和"中位 CPU"用的是 `docker stats` 的瞬时值，会跳。改成一分钟平均要读 cgroup 文件（需先在真机确认路径，约 40 行）。**默认先用瞬时值**——内存才是这台机的瓶颈维度。
- **Q4 两个入口不在冻结稿里。** SPEC 定了"总览卡片 + 详情顶部各加一个入口"，但 v2 稿只画了容量页本身。我按现有 chip 样式做最小入口（总览那张卡片下方一枚"容量大屏"药丸链接；详情顶栏右侧一枚）。要进稿重冻结请说。
- **Q5 公网 IPv6 的结论可能出现较多"未核实"。** 规则里只要有推断器不认识的写法，就宁可说"未核实"也不乱下结论。上线时的 B3 实测会告诉你真实情况；IPv6 实测需要一台有 v6 出口的机器（SPEC 已列为开放风险）。

**需要你知情同意的事（批准设计 = 同意）**
- **Q6 生产机上新增一个 root 定时单元** `monitor-capacity.timer`（每分钟一次，只读，文件系统对它只读，降优先级）。不装任何系统包、不改现有采集器、不碰任何项目。
- **Q7 整点会对各项目目录和数据卷做一次 `du`**（空闲 IO 优先级，整层最多 10 分钟）。这是"每项目磁盘"和"项目占 / 系统占"两个数的唯一来源；嫌重可以把间隔调成 6 小时（一个 env）。

**默认值（不反对就照做）**
- 自然月按 **UTC** 切日；安全保留量 **1 GiB**（契约值）；"同量级项目"的中位数只取**在跑且有内存占用**的项目（公式文案相应写"取自当前 N 个在跑的项目"）；共享基础容器取机群清单里登记的那三个。
- 装机前会先在真机上干跑一次，把"项目清单 / 孤儿 / 端口结论"给你过目再启用定时器（相当于逻辑原型环节）。

## Review
### Reviewer verdict (orchestrator: append this block to DESIGN.md under `## Review`)
**BLOCKER: none.** The reviewer toolset had no Edit/Bash, so the Review lives here. To append: `{ printf '\n## Review\n'; sed -n '/REVIEW-[B]EGIN/,/REVIEW-[E]ND/p' STEPS.md | sed '1d;$d'; } >> DESIGN.md`.

**Red lines intact.** Trust boundary: Bearer unchanged + 512 KiB cap + schema/type checks + counters type check; collector treats every command output as untrusted text; identifiers validated before they reach argv (P4); frontend renders text only (no HTML injection, no href built from data). Data loss: no deletes anywhere, cache replaced atomically, new tables append-only, `capacity.env` never overwritten, prod backups before overwrite. Security: root unit sandboxed, one `run_cmd` + `COMMANDS` whitelist pinned by test, docker inspect template excludes env, PM2 output cut to a whitelist with a canary test, no token/env printing, no secrets in repo. Accessibility: DESIGN §3.7 list, enforced by grep gates in the Test plan. **Out of Scope clean:** only GET added, no new port, no vnstat/cloud API/speedtest, no env/compose/nginx-text/log upload, existing API fields untouched.

**Gate-2 rulings folded in:** Q1/Q3/Q4/Q5/Q6/Q7 and UTC month / 1 GiB reserve exactly as DESIGN §8 defaults; Q2 → P1 (outbound basis, one env switch); dry-run on the real node is shown to Kuo before the timer is enabled (Step 6.12).

**Over-design deletion list (supersedes DESIGN text).**
- D1 cut `dev_stack.py --seed <url>` + its loopback guard + its Test-plan line; `--serve` re-seeds itself every 15 s (nothing can seed a non-local URL, so no guard is needed).
- D2 cut cached `Store.capacity_keys`; use `Store.capacity_key_set()` = one SELECT per call (no init load, no invalidation).
- D3 cut env `MONITOR_CAPACITY_PROBE_INTERVAL`; constant 300 s (`--force` covers tests/acceptance). `SIZES_INTERVAL` stays (Kuo's Q7 lever).
- D4 cut the installer's caller-supplied `NGINX_VHOSTS`/`SHARED` interpolation + char whitelist; the installer only creates an empty-valued `capacity.env` (mode 600) from the example when absent; T6 writes the values.
- D5 T2's real-sample "replay table" moves to T3 (needs parse_inspect/build_doc); T2 is gated by fixtures + sample-shape assertions.

**Pins (gaps closed; supersede DESIGN where different).**
- P1 (Kuo Q2) quota basis = OUTBOUND: collector env `MONITOR_CAPACITY_QUOTA_BASIS` = `out|both`, default `out` (other value → `out` + error `config: bad MONITOR_CAPACITY_QUOTA_BASIS`), reported as `plan.quota_basis`. `pct = basisBytes*100/quota`, basisBytes = month_tx (`out`) or month_rx+month_tx (`both`); the projection uses the same basis. The big number stays rx+tx with the split in the `.of` text: `本月已用（进 + 出）· 出 <tx> / 进 <rx>`. Quota-set copy: legend `<pct>% 已用（按出站）` / `（按进 + 出）`, `按当前速度月底约 <projected>`; bar aria-label `已用 <basisBytes>（出站|进 + 出），额度 <quota>，<pct>%`; verdict sub-text `额度 <quota> · 已用 <pct>%（出站）` (copy only, no structure change).
- P2 a parsed iptables rule dict also carries `"target_args": [str]` (tokens after the target name) — `find_dnat` needs `--to-destination`.
- P3 the `build_doc` facts schema is pinned at Step 3.9. `parse_sites` returns `(sites, failed_count)`; `expand_includes` reader returns `list[str]`; `parse_pm2` returns `None` on parse failure and `[]` when there are no apps.
- P4 identifiers: container/db-user names `^[A-Za-z0-9][A-Za-z0-9_.-]*$` (no leading dash); container ids passed to `docker inspect` must match `^[0-9a-f]{64}$`; probe hostnames `^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$`; argv is always built by `build_argv`.
- P5 whitelist testability: `build_argv(key, *extra)` and `pg_sizes_extra(name, user)` are pure; `collect-capacity.py` source has exactly one `subprocess.run(` and none of `shell=True`, `os.system`, `os.popen`, `Popen`, `subprocess.call`, `check_output`, `check_call` (also not in comments/docstrings).
- P6 T2 sampling takes ALL containers/stats/ss/iptables output (the T3 replay needs them), written only under `.build/cap-samples/`; the vhost sample = directive lines plus `location|if|}` lines (keeps brace structure); pm2 output is cut to whitelist fields before it touches disk.
- P7 hygiene: IPv4 literals allowed only in 127/8, 0.0.0.0, 203.0.113/24, 192.0.2/24, 198.51.100/24, 100.64.0/24, 10/8, 172.16/12, 224/4, 255.255.255.255 — **the 192.168 range is NOT allowed**; checked by `.build/ops/hygiene.py` (Step 1.2). DESIGN.md is excluded from the scan (reviewer grep: only placeholders, plus the §5.4 prose that mentions the 192.168 range inside a whitelist description).
- P8 the installer dry-run is NOT sandboxed, so the hardened unit's own first runs are checked after enabling (Step 6.14); Kuo's gate sits before the installer (Step 6.12).
- P9 Windows: open files with `encoding="utf-8"`, tests print ASCII only; implementers never edit STEPS.md (parallel tickets) — the orchestrator ticks boxes.
- P10 static and external projects carry `workloads: []`; the UI prints `（nginx 直出目录）` / `（外部后端）` for them.

**Ticket-split check.** T2/T3/T4 are mutually serial (shared rule/facts interfaces). T5 is provably disjoint from T2–T4 (`frontend/` vs `agent/`+`deploy/`) and its only inputs are the doc schema + GET response materialised by T1's mock → PARALLEL-SAFE with T2–T4 confirmed. T6 last. T1 is the heaviest ticket; its steps stay independently verifiable. Dispatch (cap 2): T1 → T2 ∥ T5 → T3 → CHECKPOINT → T4 → T6.


### Amendment A1 (orchestrator, T2 sample gate)
- `INSPECT_FORMAT` health field changed to `{{with index .State "Health"}}{{json .Status}}{{else}}null{{end}}`: on the real host's Docker (29.x) `.State` renders as a map and `{{if .State.Health}}` errors on containers without a healthcheck (only healthcheck containers were emitted). `index` returns nil for a missing key. Output keys unchanged; verified read-only on the real host: all containers emitted, no stderr.
- `check_samples.py` must also assert inspect line count == `docker ps -aq` count.

### Amendment A2 (orchestrator, T2 real-host smoke)
- §3.6 option table: `-m rt --rt-type <n>` (non-negated) → **no** under the packet model (a fresh public TCP client sends no IPv6 routing header, so the rt match cannot hit); negated `! --rt-type` → maybe (unchanged default). Reason: ufw's standard `ufw6-before-input` holds `-m rt --rt-type 0 -j DROP`, which otherwise turned every v6 port into "未核实". Pinned by one new test.

### Amendment A3 (Fable mid-review #1, APPROVE-WITH-CHANGES)
- C4: DNAT'd docker-published ports are judged by walking filter `FORWARD` up to and including its unconditional `-j DOCKER-USER` jump (no jump → unknown); inside that walk `-o X` is no unless X (or its `+` prefix) is an `-o` arg in filter chain `DOCKER` (empty set → maybe).
- §3.6 option table: `--sport/--sports/--source-port` → maybe; `--ports` → yes if dport listed else maybe; `--ctstate/--state` → yes if NEW listed, maybe if DNAT/SNAT/UNTRACKED listed, else no; `--dst-type` list-aware (`LOCAL` if local else `UNICAST`, in comma list). Recommended: unknown `-m` module with no options → maybe; `find_dnat` parse failure → unknown.
- parse_ss: `[v6]%iface:port` parsed as `split("%")[0].strip("[]")`; any unparsable socket address in a row → v4/v6 unknown (not na).
- Host nginx process excluded from process grouping: a site targeting only a host-nginx socket becomes an external project with note `shared:nginx`.
- T4 folds: psql `-X -w`; probes connect only to loopback/own addresses (else 127.0.0.1); `valid_host` on every probed name; every du path through `is_du_path` + isdir; cache/logs hold only `parse_pm2` output; non-pm2 commands get a minimal child env (PATH, HOME, LC_ALL=C); dry-runs run under the unit's sandbox properties via `systemd-run --wait --pipe -p ...`; no `ReadWritePaths=/root/.pm2` fallback — pm2 jlist failure = stop and report.
- Debt: capacity_discovery.py ~1040 lines accepted; split at the `chaining (build_doc)` banner next time a feature touches it.
- Pending Kuo (at Step 6.12 gate): tailscaled's UDP port rendered as expected-open (keyed on owner process tailscaled, not the literal port) instead of red.
- Outside this build, report to Kuo only: the real DOCKER-USER lockdown DROPs match `--ctorigdstport N` without `--ctdir ORIGINAL`, so they also drop replies to container-initiated outbound connections whose remote port equals a locked port.

### Amendment A4 (orchestrator, Kuo-facing UX, during T5)
- §3.7 traffic projection: the month-end projection is shown only once ≥ 72 h of data exist (`PROJECTION_MIN_HOURS = 72` in capacityModel.js); before that the legend reads "统计不足 3 天，暂不预测". Reason: with `elapsed = max(now−since, 1h)` the first-day projection read e.g. "月底约 32.7 TB", which is misleading. Formula otherwise unchanged. Pinned by a node test.
- §3.7 CPU cell: only `null` renders "—"; a measured 0 renders "0.00".

### Amendment A5 (Kuo, Step 6.12 gate, 2026-12-01)
- Kuo approved enabling `monitor-capacity.timer` after reviewing the real dry-run list.
- Port rule: a `proto udp` row whose `owner_type == "process"` and `owner == "tailscaled"` is rendered **expected-open** (neutral, not red) and excluded from the red "非常规端口公网可达" count. Keyed on the owner process, not the literal port. Upgrade path (ponytail): an env allow-list of intended public ports if more such cases appear.

## Amendment A6 — completion sign-off + owner-approved lockdown fix (2026-12-02)

- **Sign-off (Fable, consult 2/2): APPROVE-WITH-CHANGES.** Close-out actions done: final-tree Test plan `ALL-RUN-OK` (discovery 23, firewall 10, collector 13, backend 8, node 15); production == tree for the 3 collector files, 3 backend files, 2 unit files and the dist asset (read-only sha256 compare); full commit-set hygiene (only hit: the project `CLAUDE.md` real tailnet address, owner decides ignore vs placeholder before any commit); B6 numbers saved (`.build/ops/cap-load-{before,after}.txt`).
- **Cadence kept at 60 s**: load1 +0.15 (≈5 % of one vCPU), inside the pre-registered 0.20. Owner knob: a timer drop-in `OnUnitActiveSec=120s` needs no code change.
- **A5 UI note**: the `预期开放` tag on tailscaled udp rows is an owner-ordered micro-addition not present in `design/mockups/v2.html`; the mockup was not re-frozen for it.
- **Lockdown fix (outside this build's code, explicit owner approval 2026-12-02)**: the host's `docker-port-lockdown.sh` DROP rules (DOCKER-USER, v4+v6, 7 ports) now carry `--ctdir ORIGINAL`, so replies to a container's outbound connection to a remote host on one of those ports are no longer dropped. Applied insert-new-then-delete-legacy (no open window); host backup kept on the node; external connect retest 14/14 still blocked; capacity inference unchanged (`_opt` treats `--ctdir ORIGINAL` as yes).
- **Carried debt** (next /build touching `agent/capacity_*.py`, first ticket, before any behaviour change): (a) pure-move split of `capacity_discovery.py` (1087 lines) at the `chaining (build_doc)` banner; (b) `find_pm2_home` must skip daemons inside containers (reuse `container_id_from_cgroup`); (c) disk attribution: ignore `root` inside `.well-known` locations and never attribute a path that is an ancestor of another project's path; (d) per-project memory from `docker stats` includes reclaimable cache.
