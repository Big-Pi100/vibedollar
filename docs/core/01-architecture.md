# 01 · 系统架构

> 本文由文档整理而来（综合多份权威文档 + 实测核对），覆盖到 2026-09-15。
> 已归档的旧架构文档见 `docs/archive/` —— **注意 v1 架构不在本文描述范围内**（见文末 §7）。

## 1. 产品与部署形态

**vibedollar = 托管在 MCP 上的 Reddit 需求线索持续监控 API**（不是网页工具、不是数据售卖）。

- 对外入口：远程 MCP 服务 `https://mcp.vibedollar.net/mcp`（FastMCP HTTP transport）
- 注册两步：`vibe_register` → `vibe_verify` 拿 api_key；此后所有工具走**请求头鉴权**（工具参数里不再出现 api_key）
- 标准闭环：`vibe_subscribe`（一句话描述产品）→ 后台持续采集+匹配 → `vibe_leads` **领取**（此刻计费）→ 客户自带 LLM `vibe_submit_score` → `relevant` 进交付列表
- 获客面：`vibedollar.net`（GEO 内容站）是获客面，**不是付费产品**

**服务端边界（2026-09-08 定稿）**：**服务端零 LLM** —— 只做采集、存储、FTS 匹配、纯 SQL 状态迁移、按 API 增删查。
三类 LLM 消费方（用户 Web 工作台 / 外部 agent / 内部营销自动化）**全部经由公网 `vibe_*` MCP API** 操作数据底座；**营销红线①：不直连主库写**。

## 2. 三台机器 + 开发机

| 机器 | 地址 | 家目录 | 职责 |
|---|---|---|---|
| **业务机** | 43.160.214.151 | `/opt/vibedollar/` | 生产执行：7 个服务 + 采集 + 巡检**采集端** |
| **运维机** | 43.160.194.26（新加坡） | `/opt/vibedollar-ops/` | 巡检/备份/报表；跑 pi-mono Agent 壳（cron 每小时） |
| **国内支付/邮件机** | 111.230.197.4 | `/opt/vibedollar-pay/` | 微信支付(8100) + mailproxy(8200) + nginx |
| 开发机 | Windows | `E:\vibedollar` | 仓库；`core.autocrlf=true`；控制台 GBK |

**★ 陷阱**：`/opt/vibedollar-ops/` 在业务机与运维机上是**同名不同职责** —— 业务机那份是部署备份 + 发布检出，运维机那份才是巡检脚本的家（文档记着"曾打算 `rm -rf`，被 root 权限挡下"）。

**业务机没有**到运维机的 ssh 通路（设计如此）；运维机 SSH 进业务机采集。

## 3. 业务机服务（7 个）

| 服务 | 端口 | 作用 |
|---|---|---|
| `mcp-server` | 127.0.0.1:8769 | MCP 对外工具面（`vibe_*`）+ 订阅后台 |
| `v3-backend` | — | 调度器：pull 60s / pipeline 30min / reserve 8h / daily 24h |
| `internal_api` | 127.0.0.1:8771 | 内部 API：`/internal/set_tier`、`/internal/add_credit`（**支付链上游**） |
| `vibedollar-creem` | 127.0.0.1:8780 | Creem 支付（webhook / checkout） |
| `ops-server` | 127.0.0.1:8788 | 运维控制台 |
| `pool-phase` | — | **语料接力看守** C2→C6→C2'→P1→P2 |
| `cloudflared` | — | 隧道（**远端托管路由**，本机无 config） |

隧道按**路径**分流：`/mcp`→8769、`/creem/*` 与 `/pay/*`→8780、`/internal/*`→8771。

## 4. 数据流（一句话版）

```
ArcticShift(无 key) ──拉取──> post_store / comment_store   ← 服务根基（owner 定调）
sub_catalog（注册表：9.7 万 sub + rules_json）──┐
                                               ├─> 匹配打分 ─> lead_pool（候选池）
product_keywords / product_sub_list ───────────┘                   │
                                        客户 vibe_leads 领取（计费）│
                                                                    v
                                    客户 LLM 判定 ──> delivered_log（交付台账）
```

- **架构定位**：自建数据仓库 + 库内词搜 ——「外部只拉水，自建库蓄水+搜索」。ArcticShift 只做拉取（并发 2 就 429），**搜索全部由 PG 承担**。
- **服务根基 = `post_store` + `comment_store`**（owner 2026-09-13 原话：「我们所有服务根基是 post_store 和 comment_store 的数据健康，务必确保这一点」）。post_store 占全库约 82%。
- **语料是有保质期的原料，不能当客户资产的唯一副本** → 交付物正文落 `delivered_log.body` 快照。

## 5. 巡检链（运维机 → 业务机）

```
运维机 cron(每小时 :05)
  -> agent/runner.mjs inspect     （pi-mono Agent 壳；读 SOUL.md + AGENTS.md）
  -> scripts/inspect.py --quiet
  -> ssh 业务机 -> python3 /opt/vibedollar/ops/ops_check.py    （输出**单行 JSON**）
  -> 渲染报告 -> QQ SMTP 邮件 + reports/ 存档（留存 90 天）
```

另有 `mkt_check.py`（营销巡检 10 项，业务机 cron 每小时 :15），与 ops_check **并行不重叠**（一个管主程序、一个管营销）。

## 6. 三条硬不变量（架构级）

1. **恒 PG**：`vibedollar_v2/pipeline/db.py` 自 2026-09-06 起恒 PG，SQLite 分支是死代码。
   但 `VIBEDOLLAR_DB_MODE` **仍是活开关**（3 个生产路径读它作「PG / 否则静默回落 SQLite」的闸门）→ **不可当死配置清理**。
2. **stdout 是数据契约**：`ops_check.py` 的 stdout 必须**恰好 1 行合法 JSON**；任何诊断/告警一律走 **stderr**。
3. **单写者**：同一 checkout 只允许一个写者；提交前 `git diff --cached --name-only` 复核；**永不 `git add -A`**。

## 7. 什么**不算**当前架构

- `docs/archive/202608/module-architecture.md`（M1–M8 模块管线 + `posts.db`/`need_store.db` 双 SQLite）是 **v1 的「找需求→竞品→方案」产品**，与现产品**不是一回事**，已归档。`schema-全表结构-20260818.md` 亦明确写着"v1 遗留，不在主链路"。
- `docs/archive/202608/system_design.md`、`vibedollar-产品重构方案-v1.md` 的**定价与计费部分已作废** —— 见 `docs/README.md` 的「已被推翻的结论」。
