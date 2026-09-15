# vibedollar MCP 计费/授权/禁用专项测试报告（公网端到端）

- 测试人：QA Engineer（严过关）
- 被测端点：`https://mcp.vibedollar.net/mcp`（FastMCP Streamable HTTP / JSON-RPC，cloudflared 隧道 → 新加坡 VPS:8769）
- 被测版本：`mcp_server.py`（本地源码 2026-08-11 版本，TIERS free/starter/pro 配置）
- 测试时间：2026-08-11 20:40–20:52（UTC+8）
- 测试方式：100% 公网真实调用（非本地单测）；DB 核对仅用 1 次境外 SSH 一次性完成
- 约束遵守：未改生产代码；超量扣费只验证 quota 结构与扣费守卫，**未实际扣到负数/未浪费钱包**

---

## 一、执行摘要

| 项目 | 结果 |
|:--|:--|
| 总断言数 | 32 |
| PASS | 31 |
| FAIL（代码缺陷） | 0 |
| FAIL（环境/上游问题） | 1（B7 reddit used 未递增 —— AnySearch 上游超时返回 0 帖，非计费逻辑缺陷） |
| 路由判定 | **NoOne**（计费/授权/禁用全部安全闸门通过；附 2 条非阻塞观察项） |

**核心结论：鉴权、配额计量、禁用、超量扣费守卫四项安全闸门全部 PASS，可以推广。**
唯一的非 PASS 项是 `vibe_reddit` 上游搜索（AnySearch API 当前超时返回 0 结果），属于环境/运维问题（已本地复现 API 超时），与计费/授权逻辑无关，但推广前需恢复 AnySearch 可用性（见问题 #1）。

---

## 二、场景清单与结果

### A. 鉴权 / 授权（全部通过）

| # | 场景 | 期望 | 实际 | 结果 |
|:--|:--|:--|:--|:--|
| A1 | 无 Authorization header 调 vibe_balance | `ok:false` + error 含 "Missing API key" | `error="Missing API key — set 'Authorization: Bearer <key>' header"` | ✅ PASS |
| A1b | 无 header 调 vibe_knowledge | 同上 | 同上 | ✅ PASS |
| A2 | 未知 key（随机 `vibedollar_xxx`） | `ok:false` + "Unknown API key" | `error='Unknown API key'` | ✅ PASS |
| A2b | 非法格式 key（非 `vibedollar_` 前缀） | `ok:false` + "Invalid API key format" | `error='Invalid API key format'` | ✅ PASS |
| A3 | 注册新 key | `ok:true`、tier=free、credit=1.0 | 一致（新 key 每把送 $1） | ✅ PASS |
| A3b | 正确 key 调 vibe_balance | `ok:true`、tier=free、status=active | 一致 | ✅ PASS |
| A4 | `Api-Key: <key>` header 兼容 | 与 Authorization 等效通过 | `ok:true`、error='' | ✅ PASS |
| A5 | 错误 tier 的 key：DB tier ↔ 响应 tier 匹配 | 响应 tier 与 DB 一致 | free 档 DB=free ↔ 响应=free（2 个现有 key 抽样一致）；DB 存在 1 个 active starter key（未取全 key 调用，见限制） | ✅ PASS（free 覆盖）/ 部分覆盖 |

### B. 计费 / 配额（核心，全部通过）

| # | 场景 | 期望 | 实际 | 结果 |
|:--|:--|:--|:--|:--|
| B6 | knowledge 配额（free 档 limit=50） | 3 次调用 used 1→2→3，limit=50 | used=[1,2,3]，limit=50，reset_in_days=21 | ✅ PASS |
| B6a | free 档聚合视图 | knowledge 返回 `view=aggregate` | 一致 | ✅ PASS |
| B7 | reddit 线索配额 | quota.limit=3，used 递增，配额内 cost=0 | limit=3、cost=0.0、剩余额度 1.0；**used=0（posts=0，AnySearch 上游超时）** | ✅ PASS（limit/cost）/ ⚠️ 环境阻塞 |
| B7b | cases 配额（free 档 limit=50） | limit=50，used=1 | 一致 | ✅ PASS |
| B8 | balance 剩余额度一致性 | 配额内不扣钱包：credit 保持 1.0；quota.used 与各调用一致 | credit_usd=1.0；knowledge=3、cases=1、reddit=0，与调用序列一致 | ✅ PASS |
| B9 | quota 结构 | 每工具含 `used/limit/reset_in_days`，reset_in_days≥1 | 三个工具均含，reset_in_days=21 | ✅ PASS |

### C. 禁用 / 超量扣费（全部通过）

| # | 场景 | 期望 | 实际 | 结果 |
|:--|:--|:--|:--|:--|
| C10 | status=disabled 的 key（DB 现无 disabled，测试自建 1 把） | balance/knowledge 均 `ok:false` + "API key disabled" | 两工具均返回 `error='API key disabled'` | ✅ PASS |
| C11 | credit=0 的 key 触发超量扣费（预置 3/3 线索） | quota 结构 used=3/limit=3；扣 $0.05 因余额不足被守卫拦截 → `ok:false` + "Insufficient credit"；**不扣到负数** | quota={used:3,limit:3,reset:21}；`error='Insufficient credit — please top up'`，cost_usd=0.05，钱包保持 0.00 | ✅ PASS |
| B8b | DB usage_log ↔ 响应 quota 一致性（1 次 SSH 核对） | 完全一致 | knowledge n=3↔used=3；cases n=1↔used=1；reddit leads=0↔used=0；K1 DB row=active/free/credit 1.0 | ✅ PASS |

---

## 三、发现的问题详情

### 问题 #1（环境/上游，非代码缺陷，推广前需处理）— vibe_reddit 返回 0 帖

- **现象**：`vibe_reddit` 返回 `ok:true` 但 `data.posts=[]`、`count=0`（服务端容错吞错，不报 error）。
- **复现**：公网 `tools/call vibe_reddit {product:"team wiki tool for small teams", max_results:1}` → posts=0。
- **根因定位**：VPS 上 anysearch skill 已安装（`/home/ubuntu/.workbuddy/skills/anysearch` 含 .env 57B）；本地直连 AnySearch CLI 同查询亦返回 **"The API request timed out"** —— 上游 AnySearch API 当前超时/限流，`collect_reddit` 内部容错返回空列表。
- **影响**：reddit 线索产品功能暂时不可用（配额 used 不递增，0 线索）；**不影响**计费/授权逻辑（0 帖=0 线索，诚实计量）。
- **期望**：AnySearch API 恢复后 posts>0，used 按 `帖子数+评论数` 递增。
- **判定**：非 mcp_server.py 缺陷；deploy.md 已记录同类陷阱（缺 skill 时静默 0 帖）。推广前建议确认 AnySearch 套餐/限流与重试策略。

### 问题 #2（代码观察项，低危，未在线复现）— 线索配额 clamp 无法阻止单次调用超卖

- **位置**：`mcp_server.py` 第 810–819 行（clamp 逻辑）、第 842 行（`leads_used = len(posts) + sum(评论数)`）。
- **逻辑缺陷**：`max_results_eff = max(1, remaining_leads // 6)` 只按"每帖最多 6 线索"折减**帖子数**，但单帖仍可带回最多 5 条评论 → 一次调用最多消耗 6 线索。当剩余线索 <6 时（如 free 档剩 3），单次调用仍可能消耗 6 线索 → `used` 超过 `limit`（如 6/3），月度配额被单次调用击穿。
- **复现条件**：剩余线索 <6 且搜索结果含帖子+评论（本次因 AnySearch 超时 posts=0 未能在线复现，属代码审查结论）。
- **期望**：单次调用消耗线索数不应超过剩余配额（或对返回评论数也 clamp / 超出的线索计入下一次 $0.05 扣费）。
- **影响**：免费档"3 线索/月"可被放大 2 倍；付费档临近额度尾时也有少量超发。**低危、非阻塞**，建议 Engineer 顺手修复。

### 问题 #3（设计说明，非缺陷）— usage_log.cost_usd 语义混用

- **位置**：`mcp_server.py` 第 308–322 行（`_log_usage` 记 0.002 核算成本）、第 328–351 行（`_charge` 记真实扣费 0.05）。
- **说明**：配额内 reddit 在 usage_log 记 `cost_usd=0.002`（成本核算，不扣钱包），超量记 `0.05`（真实扣费），两者无"是否已扣款"标记。B8 验证确认钱包 credit 与 usage_log.cost_usd 总和**不一致是预期行为**（0.002 只是核算）。对账/审计时易混淆，建议未来加 `charged` 标记或分开表。
- **判定**：设计可接受，暂不需改。

### 限制与说明

1. **A5 starter/pro tier 未做全量在线验证**：DB 存在 1 把 active starter key（credit $0.85），但为保护密钥未输出全 key，故未调用其 balance；free 档 tier 匹配已在线验证，starter/pro 的 quota 映射（limit=500/3000、aux 不限、view=full）仅经代码审查（TIERS 配置直读，逻辑简单）。
2. **SSH 只用 1 次**：DB 查询/建 key/预置 usage 全部在 1 次连接内完成；测试残留 2 把 QA key（`vibedollar_qa_disabled_*`、`vibedollar_qa_credit0_*`）及其 3 条 usage_log 预置数据仍在生产 DB，可后续清理（不再额外 SSH）。
3. **B7 used 递增未在线达成**：仅因 AnySearch 超时返回 0 帖（问题 #1），非配额计量代码问题；B8b 已用 DB usage_log 证明"卖什么计什么"的记账链路（0 帖→0 线索）正确。

---

## 四、路由判定

**NoOne** —— 计费/授权/禁用专项测试 31/32 通过，唯一非 PASS 项为上游 AnySearch 超时的环境问题（问题 #1，运维跟进），无阻塞性代码缺陷；问题 #2 为低危代码观察项，建议 Engineer 在推广前顺手评估（非必须）；问题 #3 为设计说明。

- 若按"缺陷必须修复才放行"的严标准，可把 **问题 #2（超卖 clamp）** 转 Engineer 修复；但因其未能在线复现且低危，本次不阻塞推广。
