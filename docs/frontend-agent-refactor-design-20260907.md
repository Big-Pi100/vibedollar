# vibedollar Agent 化设计 v2：感知→思考→行动闭环 + 供给决策归 agent（2026-09-07）

> 用户裁决链：①"缝缝补补不行，要重构为真正 agent（观察→思考→行动→观察→重复）"
> ②"承诺线作为核心目标驱动有问题——第一天存量匹配量最大，之后只剩增量小流，日线判据失真"
> ③"后端能力是否限制 agent？也许直接开放搜索/sub 拉取、post_store 由 agent 驱动才是好主意"
> ④（v2 定稿）"同意分层：agent 决策在现有后端基础上给接口——拉帖方法已是 ArcticShift
> 限制 + VPS 容量综合权衡的产物"
> ⑤（v3 修订 — 执行载体变更）"先完善 vibedollar-skill 和后端适配，用本地 agent 验证，
> 然后再做前端化——前端直接接上 vibedollar-skill 就能用，只需前端适配"
> 本文 = v2 完整设计（目标模型修正 + 供给工具层 + 探索-验证闭环 + 后端接口规格），
> v3 修订：**领域层（vibedollar-skill）优先开发与验证，前端为最终部署形态**。

---

## 0. 执行载体定位（v3 修订：vibedollar-skill 是领域层真相）

**架构认识**：本文所有 agent 设计（目标模型/判据/工具/决策表/日志）是**领域层**内容——
与"跑在本地 agent 还是浏览器"无关。v3 起按用户裁决，领域层载体 = **vibedollar-skill**
（独立仓库 `Big-Pi100/vibedollar-skill`，本地权威副本 `E:\vibedollar\publish\vibedollar-skill`
submodule；`E:\vibedollar-skill-pub` 是过时副本勿用）。

```
┌─ 领域层 (vibedollar-skill) — 本文档的设计内容落地于此, 先开发先验证 ─┐
│  SKILL.md              工具契约 + agent 引导 ("agent 是 tuner" 叙事)    │
│  scripts/lead_agent.py headless agent loop (现: 纯评分; 待扩为完整决策)  │
│  scripts/*.md          prompt 资产 (judge_prompt.md 已有; 待加 plan)     │
│  → 本地 agent 跑 lead_agent.py + 用户 LLM key 对 355 dogfood 验证        │
└──────────────────────────────────────────────────────────────────────┘
        │ 契约一致
┌─ 后端适配 (v2 §6.2/§7 的 4 新接口) — 领域层的地基 ─────────────────────┐
│  vibe_search_probe / vibe_supply_status (阶段1)                        │
│  vibe_expand_sub / vibe_widen_pool       (阶段2) + 名录月度刷新         │
└──────────────────────────────────────────────────────────────────────┘
        │ 验证成熟后
┌─ 前端化 (最后) — 只做运行时适配 ──────────────────────────────────────┐
│  加载同一 skill 契约 + 浏览器运行时 (Agent 循环内核: 自研轻量或 pi)      │
└──────────────────────────────────────────────────────────────────────┘
```

**为什么 v3 这个顺序对**：领域逻辑（判据/工具/prompt/决策收敛）是真正难点与迭代主体，
本地 agent 验证迭代成本最低（无浏览器/构建/部署耦合）；验证成熟后前端只是换运行时。
v2 文档中"前端代码结构/拆文件"等章节相应降级为"最终部署形态参考"（§8 标注）。

---

## 1. 现状诊断（两份只读调查 + 入池实证）
### 1.1 可继承基础设施（~70%）
引擎调用（engChatText/Json 三协议+超时）、MCP 封装（call/mcpCallOnce 429 重试+预算+并发≤3）、
缓存（wbCache/kwCache/sessionStorage 持久化+订阅守卫）、评分队列（qWorkerLoop+qGate+qMutexOwn）、
决策守卫规则（manual/pooled 保护）、表现上下文行字段（query/hit/pooled/avg/deliv/inv/invalid_sample）。

### 1.2 需推倒（编排决策 ~80%）
- orchestrate/qSetupIfNeeded = "if-gap 跑一次"无记忆触发链；gap 无消费方；失败永不收敛。
- qWorkerLoop（评分）与 orchestrate（编排）两条异步链互不感知。
- 感知碎片化：词表绩效无周期流；invalid 无事件订阅。

### 1.3 后端供给链实证（agent 能力边界的根源）
| 通道 | 现状 | agent 能否影响 |
|---|---|---|
| sub_pull (60s) | 只拉 sub_monitor/sub_reserve 池内 sub（7/90 天） | ❌ 不能新增/指定 |
| sub_discovery (B3, 30min) | 新订阅时产品描述 ↔ sub_catalog 注册表词法匹配 + LLM 扩 sub，**每订阅一次**（log 去重）；LLM 扩腿已 P3 停用 | ❌ 不可重触发 |
| 词搜 (2h, ≤5 词) | word_queue 取词→锚点 sub 内搜；**默认 WORDS_LIB_MODE=internal（库内 fts, 零 API）→ 实测 new=0 空转**（池内帖已全量入库, 库内再捞一遍无增量） | ⚠️ 冗余待退役（库内腿）；external 定向能力归 probe（§7.2） |
| product_match (30min) | 词驱动 FTS 匹配 post_store 存量 | ✅ 扩词后 fresh_kw 立即触发 |

**ArcticShift 能力约束（代码实证）**：无纯全局搜索（search_posts 返回空）——一切搜索必须
`subreddit=X + title=关键词` 锚定 sub 内。所以"开放搜索"= agent 决定**去哪个 sub、按什么词、
拉多深**——这正是 LLM 的 sub 知识 + 目标判断强项，程序规则做不好。

### 1.3b 两条采集链关系（用户追问定论 — 谁全量拉、谁定向搜）
**"按 sub 全量拉"只覆盖池内, 不是 Reddit 全量**；词搜是历史遗留的另一条链:
```
链1 sub_pull (60s tick)  "池内全量" — sub_monitor active ~1,240 个到期 sub
     → 每 sub 拉最新帖 (不过滤词) → post_store
     ⚠️ 池外 sub 一概不拉 — "全量"是池内全量

链2 run_word_searches (2h) 历史词驱动通道 — V3 后应退役
     → 默认 WORDS_LIB_MODE=internal = post_store 库内 fts 再捞一遍
     → 池内帖已全量入库, 库内再捞 = 零新增 (实测 new=0) → 空转
     → external 模式 (ArcticShift 锚点搜) 才有价值: 能搜到池外 sub 的帖
       → 新帖入库 + 新 sub ensure_sub 扩池 — 但被 internal 关掉

结论: 采集能力矩阵 = sub_pull(池内全量, 自维持) + external 定向(池外渗透)
     internal 词搜 = 冗余历史腿 → 待退役 (agent 化时清理)
     probe (§7.2) = external 定向能力复活为 agent 即时驱动 — 补 sub_pull 池外盲区
```

### 1.5 注册表保鲜事实（用户指正 — widen_pool 边界前提）
- **sub_catalog = 全量 sub 名录**（27,591，ArcticShift `subreddits/search` 游标枚举的真实快照）——
  **用户定论：这是全量表，agent 不需要突破它**；sub_discovery/widen_pool 只需在注册表内
  检索 + 决定补拉哪些进拉取池（名录 → sub_monitor 靠 ensure_sub 搭桥）。
- **致命缺口：名录 09-03 后停更（无调度）**——`scripts/sub_catalog.py --scan` 是纯手动 CLI，
  无 cron/月度更新。文档 backend-llm-map.md §129 自认"补齐 = 给 sub_catalog 加纯数据更新调度"。
- **影响**：Reddit 每月新建的 sub 不在名录 → 词法匹配永远搜不到 → 冷启动/语料边界随名录老化。
- **修正**：注册表需要的是**月度纯数据刷新**（补新 + 更新体量），不是 agent 突破边界。
  widen_pool 的语义 = 在**刷新后的全量注册表**里重跑词法匹配（可重复，突破"每订阅一次"），
  对欠缺 sub 补拉——名录本身不自动进拉取池，agent 做的是桥接决策（见 §7.3）。

### 1.4 入池实证（承诺线判据失真的数据基础）
pro 订阅 line=2×3000/30=200/天，实际稳态增量普遍 10-40/天；首日存量占比 20-68%；
词面一变（如 M1 全类型取词）又对 90 天存量扫出爆发（单日 281-383 条）。供给端根本不是
"每天稳定 line 条"——**用 pooled_today < line 判 gap，稳态期恒真 → agent 永远扩词 → 死循环**。

---

## 2. 目标架构（v2：供给决策归 agent）

```
┌─────────────────────────────────────────────────────────────┐
│  Agent 核心 (前端, 新) — 纯逻辑零 DOM                          │
│                                                             │
│  感知 observe() → 思考 plan() → 行动 act() → 验证 verify()     │
│  ↑________________ 重复 (验证门控/策略切换/记忆) _____________↑  │
│                                                             │
│  双环: 快环=评分机械消费(复用)   慢环=决策轮(5min+事件)          │
│  记忆: localStorage agent_<sid> (动作/expect/结果/策略轮转)     │
└──────────────┬──────────────────────────────┬───────────────┘
               │ 观察 (MCP 读)                 │ 行动 (MCP 写)
               ▼                              ▼
    ┌──────────────────┐          ┌──────────────────────────┐
    │  后端数据面        │          │  后端执行面 (受控, 新增)     │
    │  post_store 语料  │◄─入库──  │  供给执行器:               │
    │  sub 池/储备分层   │          │   expand_sub / search_probe│
    │  product_keywords │          │   / widen_pool / (internal 词搜退役,
    │  lead_pool 候选    │          │    external 定向并入 probe — §1.3b)   │
    └──────────────────┘          │  (ArcticShift 物理限流+窗口+         │
                                  │   幂等去重+VPS 容量预算)              │
                                  └──────────────────────────┘
```

**关键原则（v2 定稿）**：
1. **agent 是"探索指挥官"，后端是"受控执行与记忆"**——拉帖方法（ArcticShift 限制、
   物理限流退避、90 天窗口、幂等去重、VPS 容量）是后端多年调优产物，agent 不直连、
   不重写，只通过新增 MCP 供给接口下意图（扩哪 sub/搜哪词/拉多深），后端受控执行并入库。
2. **供给决策归 agent（注册表内）**：语料边界（sub 池）不该是"订阅时发现一次"的死水——
   agent 在词面边际产出下降时触发 widen_pool（注册表内重跑发现）/ expand_sub（深挖已有
   sub）/ search_probe；名录本身（sub_catalog 全量 27,591）靠独立月度刷新保鲜（§7.5），
   agent 不突破名录、只做"名录 → 拉取池"的桥接决策。
3. **思考 ≠ 每步问 LLM**：机械动作（评分批次、库存轮询）不进思考层；只有判断决策才规划。
4. **每次决策有即时反馈**（search_probe）：扩词前先探测命中率，不"扩了 blind 等 30min"——
   这是 agent 能收敛的关键。
5. **无人类节奏节流（v2 修订）**：取消时间冷却/每日次数——agent 以验证门控 + 成本预算 +
   策略切换运行，物理限流（ArcticShift 429）是唯一硬等待，且通过 supply_status 感知透明。

---

## 3. 目标模型（v2 修正：承诺线只做累计核算，不是每日门槛）

**核心修正**：把"今日入池 ≥ 日线"（供给端达不到的交付折算）拆成三条独立判据，
承诺线退为**月度累计进度核算**：

```
判据① 可立即交付量 (评分压力): stock(new+sent) > 0 → 快环消化 (已有, 无变化)
判据② 词面边际产出 (扩词判据, 核心新增):
   近 30 天新扩词的命中率 (hit>0 占比) 与产出趋势
     高 → 词面未饱和, 存量还能挖 → 扩词有效 (继续探索)
     低 (新词大量 0 命中被 F3 退役) → 词面已扫净 → 停扩词,
         转判据③ 或诚实报告"该需求面可发现量到上限"
判据③ 采集健康 (sub/语料边界):
   collecting_ok=false → 扩词无用 → alert
   词面扫净但 collecting_ok → 语料边界窄 → expand_sub (深挖已有 sub) /
       widen_pool (注册表内重跑发现 — 见 §1.5: 不突破名录, 名录靠月度刷新保鲜)

承诺线用法 (累计核算, 非每日门槛):
   预测: 当前词面命中率 × 词搜增量节奏 → 月底可达 delivered 量
   差距归因: 词面未饱和(可扩) / 已有 sub 未深挖(expand_sub) /
             注册表未覆盖新 sub(widen_pool + 名录月度刷新) / 需求物理上限(诚实报告)
```

**为什么对**：判断"该不该扩词"从"今天入池够不够 line"（永远不够）改为"新词还能不能
带来新命中"——可测：F3 已在退役 0 命中新词，`新词 30 天命中率` 是现成的边际产出信号。
词面扫净后新词 0 命中率上升 → agent 自动停扩词、转向扩 sub/维持采集/如实报告。

---

## 4. 感知层：世界状态快照（context 组装）

### 4.1 观察数据（每订阅一轮）
| 数据 | 来源 | 用途 |
|---|---|---|
| 四区库存 new/sent/delivered/rejected | vibe_list_subs | 评分压力 |
| 词表全量表现 + invalid_sample | vibe_keywords | 判据②（词面边际产出）|
| sub 命中面（哪些 sub 在产出） | vibe_subs | expand_sub 决策 |
| 词搜/拉取节奏状态 | 后端供给状态（见 §7 新增接口）| 判据③ |
| 近 30 天扩词及其命中 | optimize_events / 本地记忆 | 判据②核心输入 |
| 供需四段 sd_json | 本地缓存 | 词推导基准 |

### 4.2 context 压缩（<1500 token/订阅轮）
词表分三组：TOP(产出前5)/SICK(无效率前5带 invalid_sample)/ZERO(零命中趋势+最近退役)；
另加 `NEW30`：近 30 天扩入的词及其 hit——判据②的直接输入。sd 全文。历史单行。

---

## 5. 思考层：决策轮（LLM 单轮规划）

### 5.1 输出行动计划（单一动作）
```json
{"action": "expand_keywords|retire_keywords|expand_sub|widen_pool|search_probe|wait|alert",
 "target": {...}, "reason": "...", "expect": "扩后 30min 观察新词命中率"}
```

### 5.2 决策表（v2：判据②③驱动，非日线）
| 观察信号 | 决策 |
|---|---|
| NEW30 命中率高 且 stock 低 | expand_keywords（继续挖存量）|
| NEW30 命中率骤降（新词被 F3 大量退）且 collecting_ok | 停扩词 → expand_sub/widen_pool（语料边界窄）|
| 某 sub 命中集中但仅 7 天窗口 | expand_sub(sid, sub, depth=deep)（拉 90 天深挖）|
| 词面扫净 + sub 池久未更新 | widen_pool（注册表内重跑发现 — 名录经 §7.5 月度刷新后含新 sub）|
| collecting_ok=false | alert（采集停, 扩词/扩 sub 都无用）|
| 全部健康且有货 | wait（快环消化）|
| 扩词前不确定 | search_probe（先探测该词在该 sub 的命中）|

### 5.3 节流原则（v2 修订：取消人类节奏冷却，改为 agent 语义门控）

用户裁决：冷却（扩词 30min/扩 sub 2h/widen 24h）与每日次数上限是"防人类连点"的设计，
**不符合 agent 目标驱动运行要求——全部取消**。替换为三层 agent 语义机制：

1. **验证门控（替代时间冷却）**：动作后**等结果**（不是等时钟）——扩词后等下一轮
   pipeline 统计该词命中（~30min 是数据延迟，不是冷却）；结果有效 → 立即继续同方向；
   无效（命中率未升/被 F3 退）→ 立即切换策略。**agent 永不停摆等待，只在等数据时
   转去做其他订阅/其他动作类型**（多订阅并行消化等待窗）。
2. **成本预算（替代每日次数）**：扩词/扩 sub/probe 每次有真实成本（用户 LLM token +
   ArcticShift 请求）。agent 决策 context 注入**预算余额**（账号 credit / 本月已用），
   由 LLM 自行权衡"这个动作值不值"——不是代码拍死"每日 ≤6"。预算用尽 → 降级为
   probe/观察，不扩词。
3. **策略切换（替代 noop 降频暂停）**：连续无效不是"暂停该订阅"，是**切换行动类型**
   （expand_keywords 无效 → probe 别词 → widen_pool 扩 sub 面 → expand_sub 深挖已有
   sub → 最终诚实报告"该需求面可发现量到上限"）。每个动作带 `expect`（可验证预期），
   验证失败即换道。

**保留的硬约束（物理/正确性，非节流）**：
- ArcticShift 429/频率：后端退避是 API 物理限制，agent 通过 supply_status 感知限流态，
  限流中不发起供给动作（probe/expand/widen），恢复后继续——不是"冷却"，是"物理等待"。
- 守卫：manual 词 / pooled>0 词不可见（正确性，LLM 无权限）。
- 单动作/轮：防 LLM 连招放大，一轮一个动作 + 验证后再下一轮（这是收敛纪律，非节流）。

## 5.4 决策审计日志（v2 修订 — 用户要求：每轮完整 context 记录，供分析调整）

**动机**：agent 是 LLM 决策，无完整日志无法分析"为何如此判/动作是否合理/判据是否失真"、
无法迭代 prompt 与判据。日志是 agent 核心基建，不是事后补丁——**每轮决策完整留痕**。

**记录内容（一轮一条, 结构完整可回放）**：
```
round: {
  ts, sid, round_no,
  // ① 感知输入 — 完整 context (压缩前后都要):
  world_raw: {...},            // 观察原始返回 (vibe_keywords/list_subs 全量, 未裁剪)
  context_prompt: {sys, user}  // 实际发给 LLM 的完整 prompt (含压缩后 context)
  // ② 思考输出:
  llm_raw: "...",              // LLM 原始返回全文 (未解析)
  plan: {...},                 // 解析后行动计划 (或 parse_error)
  // ③ 行动与结果:
  action: {...},               // 实际执行的动作 (工具/参数/守卫是否拦截)
  action_result: {...},        // 工具返回 (MCP 响应原文)
  // ④ 验证:
  verify: {...},               // 动作后观察结果 (下一轮验证)
  cost: {tokens_in, tokens_out, ms, est_usd}
}
```

**为什么完整记录而非摘要**：
- context 压缩规则（§4.2）是为 LLM token 预算设计的**投喂形态**；日志必须存**未压缩原始
  世界状态** + **实际 prompt**——分析"压缩是否丢关键信号"只能靠原始 vs prompt 对比。
- llm_raw 全文保留 → 分析 LLM 是否遵循输出契约、parse 失败时可人工回放。
- 守卫拦截留痕（plan 说 retire 但被 manual 守卫拦）→ 分析 guard 与 LLM 判断冲突。

**存储（前端为主 + 导出）**：
- localStorage `vibedollar_agent_log_` 滚动环形缓冲（保留最近 ~200 轮/订阅, 上限保护）；
  每轮平均 3-6KB（含 world_raw）→ 200 轮 ≈ 1MB 内, 可控。
- **导出**：UI 一键导出 JSON（全部轮次, 含未压缩原始）→ 离线/喂分析 agent 做行为审计。
- 分析视图（UI 或导出后）：
  - 决策流回放（每轮 context→plan→action→verify 时间线）
  - 动作类型分布 / 验证通过率（expand 命中率、probe 有效率）
  - prompt 迭代对比：同信号下改 prompt 前后 plan 差异
  - 异常定位：parse_error / guard 拦截 / no-op 连续轮

**实现归属**：agent-core 内 `logger` 模块（agent-logger.js），每轮四段（感知/思考/行动/
验证）增量写入——与 §8 结构并列；UI 渲染日志面板 + 导出按钮。

---

## 6. 行动层：工具清单（含 v2 新增供给工具）

### 6.1 前端工具封装（MCP 现有 + 新增）
| 工具 | 底层 | 守卫 |
|---|---|---|
| observe.* (subs/health/keywords/history/supply) | vibe_* 读 | — |
| act.expand_keywords(sid, add[]) | vibe_keyword_add_batch | 去重；kw_type 白名单；预算余额内（无每日次数硬限）|
| act.retire_keywords(sid, weak[]) | vibe_keyword_remove force | 仅 auto 且 (pooled=0 或 avg≤-6)；manual 拒 |
| act.calibrate_sd(sid, sd) | vibe_sd_update | 阶段 2 |
| act.score_batch(sid) | claim→LLM→submit | 预算/节流/守卫（快环复用）|

### 6.2 后端新增 MCP 供给工具（v2 核心 — 规格见 §7）
| 工具 | agent 意图 | 后端受控执行 |
|---|---|---|
| `vibe_expand_sub(subscription_id, subreddit, depth)` | "深挖这个已入池的 sub" | 校验在池+在名录 → pull_sub(90 天深挖) → 返回拉取统计；不在池拒绝（新增走 widen_pool）|
| `vibe_search_probe(subscription_id, query, subreddits[], limit)` | "这词在这些 sub 能搜出什么"（external 定向, 池外发现）| ArcticShift search_by_query 锚点搜 → 池外帖入库 → 返回每 sub 命中数/新帖数（§7.2）|
| `vibe_widen_pool(subscription_id, n)` | "再找新 sub" | 重跑 sub_discovery（去一次性限制 → 可重复, 记 last_widen_at）→ 返回新 sub 列表 |
| `vibe_supply_status(subscription_id)` | "当前语料/词搜/储备/限流态" | sub 池/储备分层/词搜 last_run/近 N 天新帖/ArcticShift 限流态 —— 判据③输入 |

**后端边界声明**：这些工具只把**已有能力**（ensure_sub/pull_sub/sub_discovery/词搜）暴露为
agent 可调接口，执行仍走 ArcticShift 物理限流退避 + 窗口 + 幂等 + VPS 容量预算（不改拉取
方法本身）。**无每日次数硬限**——供给频率由 agent 目标驱动 + 后端物理限流态共同决定
（限流中工具返回限流态, agent 感知后暂停该动作, 非代码拍死次数）。

---

## 7. 后端新增接口规格（供后端实施）

### 7.1 vibe_expand_sub（池内深度升级 — 不新增 sub）
```
入参: subscription_id, subreddit (r/x), depth ("deep" 为主 — 7 天浅已由
     sub_discovery 首拉覆盖, expand 的用途是深挖 90 天)
执行: 校验该 sub 已在拉取池 (sub_monitor active — 有命中证据的已有 sub)
     → ensure_sub (幂等) → pull_sub(sub, days=90) 走 fetch_subreddit_posts
       滚动窗口深挖 (非 search_by_query 标题搜 — expand 是全量历史, probe 才是关键词)
     → 返回 {sub, pulled, new, tier, limited?}
守卫: 不在池 → 拒绝 (err: "not in pool — 新增 sub 走 vibe_widen_pool")
     not in 名录 (sub_catalog) → 拒绝 (名录是唯一新 sub 源 — 边界一致性)
     ArcticShift 物理限流中 → 返回 {limited: true, retry_after} — agent 感知后暂停
用途: 某 sub 命中集中但仅 7 天窗口 (浅储备) → 升级 90 天深挖 (判据③场景)
语义 (用户定论): expand_sub 只操作"已入池"的 sub — 不提供绕过名录的后门;
     新增 sub 的唯一通道 = widen_pool (名录内检索 + ensure_sub 桥接)
```

### 7.2 vibe_search_probe（external 定向搜索 — 池外发现, 与 sub_pull 池内全量互补）
```
入参: subscription_id, query (词/短语), subreddits[] (≤5), limit (≤5/sub)
执行: 每 sub 调 ArcticShift search_by_query(sub, query) [external 模式] — 搜
     vibedollar post_store 还没有的池外候选帖 → 帖 upsert post_store (幂等)
     → 返回 [{sub, found, new_into_store, new_sub?}]  — 不入 lead_pool
用途: agent 扩词前验证"这词在这些 sub 有没有货" + 池外定向探索
     (即时反馈, 防 blind 扩词; 发现池外有货的 sub → 可 widen_pool 走名录核对入池)
语义澄清 (用户追问定论): probe 调 ArcticShift 是**设计内** — 与 sub_pull 不重复:
     sub_pull = 池内 (sub_monitor active ~1240) 全量拉 — 够不到池外;
     probe    = 池外定向搜索 (external) — 补 sub_pull 的边界盲区.
     不是 internal 词搜那种"库里再捞一遍" (零新增的空转).
守卫: 物理限流中返回 limited 态 (与 external 通道共享 ArcticShift 预算);
     无每日次数硬限 — 频率由 agent 决策 (probe 有真实 token/API 成本)
执行归属: mcp-server daemon 线程 (同 _v3_immediate/_fetch_desc 模式) + 并发
     信号量 ≤3; Arctic 429 感知走共享熔断 (source_circuit 表 — 跨进程, 非
     模块级全局) — agent 只拿结果, 不直连 API (v2 §1 分层)
```

### 7.3 vibe_widen_pool
```
入参: subscription_id, n (≤10)
执行: 重跑 sub_discovery 的 catalog 词法匹配 (注册表内 — 无 LLM 扩腿, P3 已停)
     → 候选 ensure_sub + 浅储备首拉 → 返回 {new_subs[]}
语义 (用户定论 §1.5): 名录 27,591 已是全量表 — widen_pool **不突破注册表**,
     只在其中检索 + 桥接进拉取池 (ensure_sub); 名录保鲜靠独立月度刷新 (见 §7.5)
改动: sub_discovery_log 一次性限制 → 记 last_widen_at 供 supply_status 展示
     (无 24h 冷却硬限 — agent 在词面扫净信号下可再次 widen; 后端仅物理限流约束)
```

### 7.4 vibe_supply_status
```
入参: subscription_id
返回: {sub_pool: {active_n, shallow_n, deep_n}, 最近 24h post_store 新帖,
      词搜: {last_run_at, pending_kw}, 储备: {deep: [sub...], shallow: [sub...]},
      近 7 天逐日 post_store 新帖 (语料增量趋势 — 判据③输入),
      catalog: {total, last_updated_at},   ← agent 感知名录新鲜度 (是否需刷新)
      arctic: {limited: bool, retry_after?}}   ← agent 感知物理限流态
用途: agent 区分"词窄 vs 语料边界窄 vs 名录旧 vs 采集停 vs 限流中"
```

### 7.5 sub_catalog 月度刷新（用户指正：注册表保鲜 — 独立于 agent 的后端调度）
**缺口事实**：sub_catalog（27,591 名录）09-03 建表后**停更至今**（`sub_catalog.py --scan`
纯手动 CLI, 无调度）——Reddit 新建 sub 永不入名录 → catalog_search 永远搜不到。
**修复 = 月度纯数据调度**（非 agent 职责, 后端维护；agent 只需感知新鲜度）：
```
调度: cron 每月 1 日 (或 v3_scheduler 月度段) — python scripts/sub_catalog.py
      --scan --min 5000
执行: ArcticShift subreddits/search 游标翻页 — 增量优先: --after 只拉
      created_utc > 上次 max 的新建 sub (补新) + 更新存量体量
成本: 纯数据 (无 LLM); 增量模式请求数可控 (与全量 27,591 相比只拉月度新增)
产出: 新 sub 入名录 → catalog_search 可命中 → agent widen_pool 词法重跑能发现
      → ensure_sub 进拉取池
落地: ① 确认 sub_catalog.py 增量模式 (--after 断点) ② 加 cron/月度调度
     ③ supply_status 暴露 last_updated_at (agent 在名录过期时 alert, 不自行刷)
```

---

## 8. 前端代码结构（v3 标注：**最终部署形态参考** — 领域逻辑见 §0 vibedollar-skill，此处为浏览器运行时适配的落地结构）

> v3 修订：本节不再是"第一步要做的前端重构"，而是"领域层验证成熟后，前端只做运行时适配
> 时的目标结构"。§8.2 的 prompt 资产化决策同理——prompt 资产实际落在 vibedollar-skill 的
> scripts/*.md（本地 agent 与前端共用同一份），前端加载方式见下。

### 8.1 结构（前端运行时适配形态）
```
site/js/agent/
  agent-runtime.js   (新) Agent 循环内核绑定 (自研轻量 或 pi-agent-core browser 构建)
  vibe-tools.js      (新) vibe_* MCP 工具封装 + 守卫 + 预算 (schema 与 skill 契约一致)
  vibe-session.js    (新) localStorage session 适配
  vibe-prompts.js    (新) 加载 skill 的 scripts/*.md + context 组装 (TOP/SICK/ZERO/NEW30)
  mcp-client.js      (沿用) 传输层
app.js               (瘦身) 渲染/事件 — 消费 agent-runtime 结果
```

### 8.2 prompt 资产化决策（用户裁决 a: 纯运行时资产文件, 不做 Claude skill）
- **消费者错位论**：sdGen/kwInit/kwOpt/ENG_SYS_CORE 的消费者是运行时 LLM（用户 key
  直连 DeepSeek），不是 Claude Code → 不做 Claude skill。
- **v3 修正落点**：prompt 资产统一放 **vibedollar-skill/scripts/*.md**（本地 lead_agent.py
  与前端 vibe-prompts.js 加载同一份——单源免漂移）；前端 fetch 加载。
- ENG_SYS_CORE（评分契约）资产化但不可编辑——绑定计费，改它=改计费契约，只读引用。

### 8.3 agent-runtime 接口
对外暴露 `agentTick()`（一轮: 感知→规划→行动→验证）与 `agentState`（只读渲染源）；
app.js 渲染 agent 决策日志/动作/告警。评分快环迁 agent-runtime（统一节流与预算）。

---

## 9. 实施分期（v3 修订：领域层优先本地验证 → 后端适配 → 前端化）

**阶段 A（本轮目标 — 领域层 + 后端适配, 本地 agent 验证）**
- **A1 后端适配**: mcp_server 新增 `vibe_search_probe` + `vibe_supply_status`
  （只暴露已有能力, 执行受控; 规格见 §7.2/§7.4）
- **A2 vibedollar-skill 完善**:
  - SKILL.md: 工具表加 2 新工具 + agent 决策引导段 (判据②③ / 验证门控叙事)
  - lead_agent.py: 纯评分 loop → 完整决策 loop (感知 supply_status → 判据②③ →
    probe 验证 → 扩/停词 → 验证); 决策 prompt 资产 (scripts/plan.md, judge_prompt.md 旁)
  - 决策审计日志 (每轮 context 记录, §5.4 落地为 lead_agent 的 --log 输出)
- **A3 本地验证 (355 dogfood)**: 本机跑 lead_agent.py + 用户 LLM key, 迭代 skill
  直到收敛 (词面扫净自动停扩 / probe 指导扩词 / 日志可回放) — 不碰前端
- 验收: 355 无人值守词表/sub 面随反馈演化; 决策日志完整可分析

**阶段 B（供给探索闭环, 本地验证通过后）**: expand_sub / widen_pool 接入 skill
(判据③); sub_catalog 月度刷新落地; internal 词搜退役; invalid 反馈 → sd 校准

**阶段 C（前端化 — 最后, 只做运行时适配）**: 前端接同一 skill 契约 (§8),
Agent 循环内核自研轻量或接 pi; 快环/UI 沿用

**阶段 D（可选）**: 多订阅编排; 全局 ArcticShift 预算; function-calling 多轮; 审计面板

---

## 10. 风险与验证
- LLM 决策失控 → 单动作/轮 + 守卫硬过滤（正确性）+ 验证门控（每动作 expect 校验）+
  策略切换（连续无效换行动类型, 非暂停）——四层防护, 无时间冷却
- ArcticShift 风暴 → 物理限流态经 supply_status 透明给 agent, 限流中 agent 暂停该动作
  (后端退避不 bypass); 无代码每日次数硬限
- 成本 → 预算余额进决策 context (LLM 自权衡); probe 比 blind 扩词更省 (失败前置)
- **领域层先行降低集成风险** → 逻辑先在本地 agent (lead_agent.py) 验证收敛, 前端只是
  换运行时; 避免"未验证的领域逻辑捆上浏览器/构建"
- 回归 → 本地验证阶段 DOM/快环不涉及; 355 dogfood 观察词表/sub 面自动演化
- 验证方法 → 355 自订阅: lead_agent 决策日志回放 (每轮 context→plan→action→verify),
  记录 probe 命中率 → 扩词 → pipeline 轮后验证, 对比手动时代收敛速度

---

## 11. 定稿记录（v3 收口 — 已裁决项）
1. ✅ 目标模型: 承诺线只做累计核算, 判据 = 词面边际产出 (NEW30 命中率) + 采集健康 (v2 §3)
2. ✅ 供给决策归 agent: 新增 4 个 MCP 供给接口, 后端受控执行 (v2 §6.2/§7);
   阶段 A1 先做 vibe_search_probe + vibe_supply_status
3. ✅ prompt 资产化: 纯运行时资产文件 (不做 Claude skill); **v3 落点 = vibedollar-skill
   scripts/*.md 单源** (本地 lead_agent 与前端共用); ENG_SYS_CORE 只读不可编辑 (v2 §8.2)
4. ✅ 节流重设计: 取消时间冷却/每日次数, 改 验证门控 + 成本预算 + 策略切换;
   仅物理限流 (ArcticShift 429) 透明化 (v2 §5.3)
5. ✅ 决策审计日志: 每轮完整 context 留痕 (§5.4) — 阶段 A 落地为 lead_agent --log
6. ✅ 供给边界定论: sub_catalog 27,591 全量名录, widen_pool 不突破; 名录月度刷新 (v2 §1.5/§7.5)
7. ✅ expand_sub 边界: 池内深度升级不新增; 可拉 sub = 名录 ∪ 已入池 (v2 §7.1)
8. ✅ 采集链定论: sub_pull 池内全量; internal 词搜冗余待退役; probe = external 定向
   (v2 §1.3b/§7.2)
9. ✅ **v3 执行载体 (用户裁决⑤)**: 领域层 = vibedollar-skill 优先开发+本地验证,
   后端适配先行, 前端最后只做运行时适配 (§0/§9)
10. ⏳ 阶段 A 开工细节: A1 后端接口先行 or A2 skill 判据先行 (待用户确认启动顺序)
