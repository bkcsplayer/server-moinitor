# CMM 项目分析报告：`F-claude-code-2026-server-moinitor`（2026-12-02）

> 上一版：`.cmm/REPORT-2026-10-08.md`。本版在容量大屏 /build（run 20261130-223328）收尾时生成。

## ⚠ 图谱覆盖缺口（先读）

codebase-memory 只索引 **git 已跟踪** 的文件。本次新增的容量大屏模块尚未提交，因此**不在图谱里**（moderate 与 full 两种模式重建都是 481 节点 / 1005 边）。提交后重跑 `/cmm` 即可补上。在那之前，改动下表文件要直接读源码 + 跑各自测试，不要依赖 `trace_path`。

| 文件 | 行数 | 职责 | 测试 |
|---|---|---|---|
| `agent/collect-capacity.py` | 681 | root oneshot 入口：COMMANDS 白名单、`run_cmd`（唯一 `subprocess.run`）、三层节奏（fast 60 s / probe 300 s / sizes 3600 s）、缓存、推送 | `agent/test_collect_capacity.py`（13） |
| `agent/capacity_discovery.py` | 1086 | 解析器（nginx 分词含 lua_block 跳过、ss、inspect、stats、pm2）+ `_Chain` 归属 + `build_doc` | `agent/test_capacity_discovery.py`（23） |
| `agent/capacity_firewall.py` | 319 | `parse_save` / `find_dnat` / `port_reach`：iptables 三态推断（INPUT；DNAT 走 FORWARD 到 DOCKER-USER） | `agent/test_capacity_firewall.py`（10） |
| `backend/capacity.py` | 80 | `validate_capacity` / `ingest_capacity` / `capacity_response` | `backend/test_capacity.py`（8） |
| `backend/dev_stack.py` | 334 | 本地真 HTTP 链路：种子 `capacity_mock.json`（`Mock-`）→ ingest → GET | `--check` |
| `frontend/src/capacityModel.js` | 628 | 纯模型（余量估算、72h 预测闸、端口行分类、`expectedOpen`） | `capacityModel.test.mjs`（15） |
| `frontend/src/Capacity.jsx` / `CapacityTables.jsx` | 448 / 349 | 容量页渲染（`.cap` 作用域 CSS） | 截图验收 |

## 基本信息（已跟踪部分）
- 节点 481，边 1005；语言：Python（backend/agent）、JS/JSX（frontend）。
- 外部包：fastapi、uvicorn、websockets。

## 入口点 & 路由（`backend/main.py`）
GET `/api/servers`、GET `/api/servers/{server_id}`、GET `/api/servers/{server_id}/history`、POST/GET `/api/servers/{server_id}/actions`、POST `/api/actions/claim`、POST `/api/actions/{action_id}/result`、POST `/api/ingest`、GET `/{path:path}`（SPA）。
**图谱未反映**：GET `/api/servers/{server_id}/capacity`（已在工作区代码里，路由总数 POST 4 / GET 5，测试计划有断言）。

## 热点（高扇入）
| 符号 | 扇入 | 文件 |
|---|---|---|
| `run` | 11 | agent/collect-linux.py |
| `_overlay_storage` | 10 | backend/main.py |
| `run` | 7 | agent/collect-macos.py |
| `formatAge` / `staleAgeOf` | 5 / 5 | frontend/src/staleness.js |
| `capabilities_for`、`human_size` | 4 | agent/collect-linux.py |
| `Chart`、`formatBytes` | 4 | frontend/src/charts.jsx、api.js |

## 架构簇（Leiden）
- agent：collect-macos（33，内聚 1.0）、collect-linux（24，0.97）、能力声明（4）。
- frontend：Detail 驾驶舱（29）、Overview/卡片/陈旧度（24）。
- backend：overlay + `merged_servers`（18）、哪吒快照 + `useLiveServers`（17）、详情/动作（8）、ingest 鉴权（7）、历史（2）。

## 使用建议
- 改 `merged_servers` / `api_server_detail` 时，**`has_capacity` 是只增字段**；另有只读消费者依赖 `/api/servers`，键只能加不能改。
- `_overlay_storage`（扇入 10）是后端枢纽，改前 `trace_path`。
- 容量采集器改动前：先读 `DESIGN.md` 修正 A1–A6；`capacity_discovery.py` 拆分欠账要作为下一次 /build 的第一张票，在 `chaining (build_doc)` 横幅处纯搬家。
- 生产采集器是 root 运行：任何改动都要重跑 `install-capacity-collector.sh`（沙箱试跑 + 不覆盖 `capacity.env`），并用 sha256 核对生产与工作区一致。
