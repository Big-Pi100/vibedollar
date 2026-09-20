# vibedollar 后端纯数据服务目标架构（整合版）

> ⚠️ **部分已被 2026-09-11 决策取代**：§0「三类 LLM 消费方」里的**第①类（用户 Web 工作台
> = 前端编排器）已废弃** —— app 端不再承担 agent 循环：浏览器内 LLM 评分队列、评分引擎配置、
> 自动补供需/补初词/缺口扩词（§1 原则 2 的"前端编排器"、§4、§7 的 P1）**全部移除**。
> 用户 Web 工作台改为「**数据 UI + 人工判定/调整**」：人工判定与 agent 走**同一套 MCP 契约
> 与同一把服务端闸门**（人评分值带 60/1），LLM 只发生在 agent（消费方②）与内部营销（③）侧。
> 详见 `docs/app-data-ui-refactor-design-20260911.md`。
> **本文其余内容仍然有效**：服务端零 LLM 数据底座、采集链（sub_pull/word_searches/product_match）、
> MCP 工具面分组、消费方②③、P3/P3b/P3c 计划。

> **定位**：统一目标架构文档——吸收并取代分散的
> `llm-frontend-refactor-design.md`（主设计）+ `backend-llm-map.md`（服务端 LLM 点）
> + `architecture-panorama.md`（废代码盘点）+ `phase3-backend-de-llm-plan.md`（Phase 3 计划）。
> 本文 = 一份完整目标架构：服务端零 LLM 纯数据底座 + 三类 LLM 消费方
> （前端编排器 / 外部 agent(skill) / 内部营销自动化）的调整方案。
> 日期：2026-09-05 整合。

---

## 0. 一句话架构

**vibedollar = 一个"数据底座" + 三类"LLM 消费方"**：

```
  LLM 消费方（三类，LLM 都发生在它们侧，不占服务端）:
   ┌─ ① 用户 Web 工作台 ── 前端编排器 orchestrate（用户自己的 LLM key）
   ├─ ② 外部 agent ────── vibedollar-skill（agent 自己的 LLM key, 无头）
   └─ ③ 内部营销自动化 ── marketing_flow 链（营销专用 key, 无头 cron）
          │ 全部通过公网 vibe_* MCP API 操作数据底座（营销红线①：不直连主库写）
   ┌──────▼──────────────────────────────────────────┐
   │ 数据底座（服务端 · 零 LLM · 纯数据）               │
   │  · Reddit 采集: sub_pull / post_store（数据链自维持）│
   │  · 匹配: product_match 全库 FTS → raw 入池 score=0 │
   │  · 状态: 词表/供需/订阅/回收/健康/优化历史 存取     │
   │  · 账户: 计费/配额/限流/邮件（MCP 24 工具）         │
   └──────────────────────────────────────────────────┘
```

## 1. 目标架构原则（已定稿 2026-09-08，跨文档收敛）

1. **服务端零 LLM**：供需生成/初始词/扩词停弱词/评分判真全部由 LLM 消费方完成；服务端只采集、存储、FTS 匹配、纯 SQL 状态迁移、按 API 增删查。
2. **编排归消费方**：订阅生命周期（补供需→补词→承诺缺口扩词）由前端编排器或 skill agent / 营销无头 agent 驱动——承诺缺口驱动（非时间节流），不是按钮堆。
3. **交付承诺 = 后端拉数据能力**：`line = 2×(quota/30)`；缺口由消费方读 `vibe_sub_health`（gap/collecting_ok）决定是否扩词；`vibe_opt_log` 记录优化事件。
4. **评分语义统一**：raw 入池 score=0；引擎回传分写 `scoring_feedback`（user_score/user_reason）；delivered/rejected 读它展示。
5. **营销 = 底座第一方消费者 + dogfood 试点**（红线①）：订阅/退订/评分/候选全走公网 MCP；LLM 归属分三类（§6）。
6. **旧模块保留防回滚，只断调度与调用**。

## 2. 数据底座边界（服务端保留 vs 停用）

> 全量证据见 backend-llm-map.md §4-§6（此处摘要；已并入的废除清单以 architecture-panorama.md §3 为准）。

**保留（零 LLM 数据服务）**：
- 采集链：`sub_pull.tick_once`（60s，reserve_sync 8h 数据链自维持）/ `run_word_searches`（30min，词搜锚点=lead_pool 历史命中+前缀搜+高频池，纯数据）/ `comment_enrich` / `post_store` cleanup+FTS 重建
- 状态机（纯 SQL）：`consume_feedback`（降权）/ `rollback_pending` / `decide_kw` / `decide_sub` / industry `--retire`
- 匹配：`product_match` FTS 全库匹配 → `_pool_raw` raw 入池（score=0）
- 账户/邮件：internal_api / mailer→mailproxy / payment+creem

**停用（服务端 LLM/编排——Phase 3 待执行清单）**：
| 点 | 位置 | 替代 |
|---|---|---|
| product_match 空词表自愈 → word_initializer | L251-269 | 消费方 orchestrate 补词 |
| product_match 冷启动 batch_score | L311-318 | 一律 raw 入池，消费方全评 |
| commitment_guard → optimize_product | L156 | guard 只报告；扩词由 sub_health 缺口驱动 |
| daily audit_sample / optimize_daily | run_daily L378/416 | 停（评分已归消费方）|
| daily optimize_sub_pool（换血） | run_daily L436 | 停（reserve_sync+词搜数据链已够）|
| daily map_products（行业分类） | run_daily | 停（产出无人消费）|
| desc_fetch `_gen_sd_json` | mcp _fetch_desc 线程 | 消费方 sd_gen → vibe_sd_update |
| ~~sub_discovery 整个模块~~ | ~~L1-274~~ | ⛔ **2026-09-21 已删除**（自动腿 09-09 退役；选 sub 归 agent 从目录搜 / 客户手动指定）|
| sub_backend（V2 引擎） | 整文件 | 删除+移除复活口 |

## 3. MCP 服务调整（25 工具按职责分组）

> 现状：vibedollar_v2/mcp_server.py 25 工具 + 本地编辑源 _srv_mcp.py——**双副本已收敛为同 blob 6508aed（2026-09-05 P1 实证——生产内容 = _srv_mcp 线：vibe_sd_update 等新功能只在 _srv_mcp）；2026-09-06 A +vibe_keyword_add_batch → 双副本 d925aee**。

### 3.1 账户/计费（不变 8）— register / verify / recover_key / recover_verify / balance / set_notify / mark_leads / cancel(支付平台指引)
### 3.2 订阅-线索主链（不变 7）— subscribe / list_subs / unsubscribe / leads / submit_score / score_discuss / delivered(+get_delivered)
### 3.3 误杀回收（新 2，skill 缺教学）— rejected（持久回收历史）/ recover_lead（恢复重评——"仅评一次"已放宽为可复核）
### 3.4 词表管理（新 4，编排器核心）— keywords（词表+命中统计）/ keyword_add（`source=manual|auto`：manual 用户保护，auto 编排器词可被停）/ **keyword_add_batch（2026-09-06 A：一次调用加 N 词——逐条语义同 keyword_add，编排器初始词/扩词 + 营销 seed 批量用，不逐词占限流窗；≤100 词/批，单词失败不影响整批，返回 added/total/results）** / keyword_remove（`force=true` 仅编排器停 auto 弱词）
### 3.5 供需口径（新 1）— sd_update（四段判定口径，注入评分引擎 [SUPPLY/DEMAND]——判真官方通道）
### 3.6 健康/优化记录（新 2，承诺驱动核心）— sub_health（纯查询：quota/line/pooled_today/stock/gap/collecting_ok/last_opt）/ opt_log（记录前端扩词事件 → optimize_events）
### 3.7 来源统计（新 1）— subs（subreddit 命中统计——**与 list_subs(订阅列表) 命名区分**）
### 3.8 服务端自身调整
- 文件头"10 个工具"注释过期 → 更新为 24 并分组
- 双副本收敛（2026-09-05 P1 定案）：**编辑源 = `_srv_mcp.py` → cp 同步 vibedollar_v2/mcp_server.py → scp 服务器 → 重启**（P1 服务器实证：vibe_sd_update/orch 功能只在 _srv_mcp 线——早前"唯一源 = v2 版"判断被 83c7958 撤销；当前双副本同 blob 6508aed——权威源之争无实际影响）
- 限流（**2026-09-11 改为按成本三桶，用户定调「按推荐」**）：`read` = 纯 SQL 读（120/240/480 每分钟，free/starter/pro，**未动**）· `pipeline` = leads/submit_score/recover_lead（**30/60/120**，2026-09-2x owner 拍板与 write 同幅 ×3，原 10/20/40）· `write` = 其余写（**15/30/60**，2026-09-2x owner 拍板 write 桶一律 ×3，原 5/10/20）。**三桶独立计数**；成功响应顶层另带本桶 `rate` 用量（`bucket/limit/used/remaining/window_s`，见 `docs/core/03` §11.4c）。旧口径"一个 5/10/20 管所有调用 + UI 读取豁免"作废 —— 代码里从来没有过读取豁免（限流写在 `_require_auth` 里），实测后果是 app 打开订阅（5-7 读）和 agent 感知轮（5 读）被自己的读顶满，客户端被迫自我限流 60 秒
- 服务器 13 个漂移文件回传本地 git（服务器无 git 热修丢失风险）

## 4. 前端编排器（Phase 1 已完成 —— site/js/app.js）

**已实现**（2026-09-05，v20261015——git log 实证 feat(orch) commit）：
- `orchestrate(sub)`：打开订阅自动补 sd_json（sdGenLLM→vibe_sd_update）→ 词表空补初词（kwInitLLM→**keyword_add_batch** source=auto——2026-09-06 A 由逐条循环改 1 次调用）→ 承诺缺口扩词（kwOptLLM→**keyword_add_batch** add / weak retire→vibe_opt_log，每订阅每日 ≤6）
- 健康仪表：侧栏入口 + view-health（line/today/stock/徽章/last_opt）
- F7：无 key 阻止建订阅；建后自动编排
- F8：手动"AI 重生成供需"/"立即优化"
- 引擎全局配置（sidebar + localStorage）+ engChatText 三协议复用
**本文不重复展开**——详见原文档 §3 + 代码。

## 5. vibedollar-skill 调整方案（对外 agent 契约）

> 现状：publish/vibedollar-skill/（SKILL.md 278 + zh 307 + lead_agent.py 迷你 MCP 客户端，2026-09-04 定稿）。教 15 工具；工作流 subscribe→leads→**自己 LLM 评分**→submit_score→delivered。lead_agent.py = 纯 stdlib MCP 客户端 + 自己 OpenAI-compatible key（judge_prompt.md）——已体现"agent 自己 LLM"。

**差距（skill 滞后 9 工具 + 4 叙事过时）**：

### 5.1 工具表补 9 行（§3.3-3.7 分组教学）
| 新工具 | 教学要点 |
|---|---|
| rejected / recover_lead | 误杀回收闭环：relevant→delivered，irrelevant→rejected 可复核重评 |
| keywords / keyword_add / keyword_remove | 词表管理：manual 受保护 vs auto 编排器词；remove force 语义 |
| sd_update | 判真口径官方通道：四段供需注入评分引擎 |
| sub_health / opt_log | 承诺健康：读缺口→扩词→记优化事件 |
| subs | subreddit 命中统计（与 list_subs 区分）|

### 5.2 叙事修订
1. 删"系统自动调优搜索方向"→ 改"健康缺口驱动：agent/前端读 sub_health → 扩词/停弱词 → opt_log"
2. "每条仅评一次"→ 放宽为"irrelevant 进 rejected 池，可 recover_lead 复核"
3. 判真口径：sd_update（服务端持久）为主通道，讲清与本地 judge_prompt.md 关系（本地模板可覆盖自定义；sd_json 是产品侧判定依据）
4. 命名区分表：vibe_subs(来源统计) vs vibe_list_subs(订阅列表)

### 5.3 工程
- **skill 双副本收敛**：`publish/vibedollar-skill/`（09-04 正式版，SKILL+zh+README+lead_agent.py）为唯一源；仓库根 `vibedollar-skill/SKILL.md`（08-30 旧单文件）归档或删除——避免对外契约漂移
- README 同步更新（现 08-23 更旧）；清 __pycache__；同步 zh/en
- 更新服务器 mcp_server.py 文件头注释（"工具面(10个)" → 24 分组）

## 6. 营销自动化系统调整方案（内部获客系统）

> 现状：marketing_flow 链（cron 每日 06:00 C1 全链），A0-A6 决策 + B1-B6 执行 + C1-C3 编排 + D0-D6 反馈；营销红线①"公网 MCP 全走接口（不直连主库写）"。
> 定位：**数据底座第一方消费者 + dogfood 试点**（llm-frontend-refactor §5.5"营销另行确认"的答案）。

### 6.1 LLM 归属三类分治

**① 判真/评分类 → 随产品前端化迁移（关键矛盾点）——✅ 用户已确认（2026-09-05）**
- `lead_judge_sync.py`（C1 stage_3，2026-09-03 版）：vibe_leads 领取 → **复用服务端 pipeline.llm_scorer.batch_score 判真**（score≥20=relevant）→ vibe_submit_score 交还 → relevant 落本地 pipeline_leads。**是 vibedollar 第一个真实 agent 客户 dogfood**。
- 矛盾：这恰是主产品已定稿"用户自带 key 评分/前端化"的那类调用；但营销跑**无头 cron**（06:00 无浏览器）→ 前端化只能落地为 **"营销自带独立 deepseek key 的无头 agent"** 形态（兼作 BYOK 无头试点）。
- 后端去 LLM 后 `pipeline.llm_scorer` 若退役 → 此模块断。**必须解耦：营销侧自备判真实现（自含 judge 逻辑/独立 key），不再 import 服务端 pipeline.llm_scorer。**（落地见 P3b）

**② 创作/提取类 → 保留服务端 LLM 作内部运营工具（key 独立化）——✅ 用户已确认（2026-09-05）**
- 统一 LLM 通道 = `email_drafter._llm_generate_text`（A2/A3/B2/B3/B5/objection_kb_builder/pricing/email_screen_cases 都走它）；`merge_case_to_sub` / `check_sub_desc_alignment` 例外走 `pipeline.llm.call_llm`。
- 现状 key = scripts/.env 的 `DEEPSEEK_API_KEY`（服务端默认）→ **独立化为营销专用 key**（不混产品默认）。（落地见 P3c）
- 量小（决策预算：草稿≤5/日 文章≤2/日 建议≤1/日 kb≤1/周）+ 全程人工审批闸——保留安全。
- 依赖治理：merge_case_to_sub / check_sub_desc_alignment 对 `pipeline.llm` 的依赖需切 email_drafter 通道或内联——防后端删模块时断裂。

**③ 零 LLM → 不动**：A0 marketing_db / A1 sub_selector / A5 风险拦截 / A6 锚定 / B1 mail_sender / B4 sub_operator / D feedback_loop / expand_post_store / C2/C3 / Bd 控制台。

**key 命名约定**：MCP claim/submit 用营销产品 key `vibedollar_mkt_01..10`/`comp_01`（已有）；判真无头 agent key + 创作 key 需新增（归属营销专用，独立于产品默认 DEEPSEEK_API_KEY）。

### 6.2 与底座边界（三层）
1. 营销 = 数据底座消费者 + 主程序 API 使用者 + 产品演进试点（dogfood）——不是产品开发者。
2. 动作全走公网 MCP；仅 B4 退订判定与 lead_judge_sync 读 sd_json 有**只读 PG 例外**（product_subs/delivered_log/lead_pool）。
3. 数据资产边界：营销内部 assets（marketing.db/pipeline_leads/objection_kb）≠ 产品交付数据；回传经产品 API。

### 6.3 隔离机制
- **进程隔离**：独立 cron/systemd（现有营销 cron 保留）
- **key 归属隔离**：营销专用 deepseek key（创作）+ 营销判真无头 agent key（自备）
- 与"后端纯数据服务"的隔离 = 进程+key，**不是删除营销 LLM**（营销是内部运营，服务端零 LLM 承诺针对对外数据服务）

## 7. 分阶段实施（每阶段独立验证可回滚）

| Phase | 内容 | 状态 |
|---|---|---|
| **P1 前端编排器+自动补齐**（原设计 §6）| orchestrate 补 sd/初词/缺口扩词；健康页；无 key 拦截 | ✅ 完成（2026-09-08 v20261015）|
| **P1b skill 契约修订**（新）| §5.1-5.3：工具表补 9 行 + 叙事修订 + 版本 bump | ⬜ 待做 |
| **P2 承诺缺口驱动扩词**（原 §6）| 已并入 P1（用户定稿承诺驱动替代时间节流）| ✅ 并入完成 |
| **P3 后端去 LLM/编排**（原 §6 + §2 清单）| 停 §2 表 10 点 + 删 sub_backend | ⬜ 待做（见 phase3 计划）|
| **P3b 营销判真解耦**（新）| lead_judge_sync 自备判真实现 + 独立 key（§6.1①）——**✅ 方向已确认** | ⬜ 待执行（随 P3，依赖 llm_scorer 退役时序）|
| **P3c 营销创作 key 独立化**（新）| 营销专用 deepseek key + pipeline.llm 依赖治理（§6.1②）——**✅ 方向已确认** | ⬜ 待执行（随 P3）|
| **P4 收尾** | 服务器 13 漂移回传 / _srv_mcp 归档 / 工具注释更新 | ⬜ |

**依赖关系**：P3b 必须与 P3 同批（llm_scorer 退役即断 lead_judge_sync）；P3c 可提前。

## 8. 风险与边界（诚实）

1. **编排器在浏览器/无头**：用户关页面则自动链暂停（采集仍跑，LLM 等下次开补——已接受）；营销无头 → P3b 落地为营销自带 key 的无头 agent（与产品 P1 同构但独立实现）。
2. **新订阅初始词依赖消费方**：无 key 订阅先建好词表空——配好 key 打开即补（P1 兜底已实现）。
3. **pipeline.llm_scorer 退役冲击**：不只 product_match——还波及 word_optimizer.audit/optimize、lead_judge_sync。P3 执行顺序必须先列全引用（backend-llm-map §4 已列）。
4. **旧模块保留防回滚**：只断调度与调用，文件保留至 P4 归档。
5. **营销判真质量**：自备判真实现与主产品基准一致性需抽检（可复用 audit 思路但独立 key）。
6. **节流参数**：扩词每日 ≤6、词搜每轮 ≤5 等前端常量，文档记录，后续 UI 化。

### 8.5 决策记录（用户拍板 2026-09-05——只更新文档，不执行代码）

| 决策项 | 结论 | 落地阶段 | 执行状态 |
|---|---|---|---|
| 营销判真（§6.1①）| ✅ 同意：lead_judge_sync 解耦为营销自带独立 deepseek key 的无头 agent，自含判真实现 | P3b | ⬜ 待执行 |
| 营销创作 key（§6.1②）| ✅ 同意：创作类保留服务端 LLM，key 独立为营销专用 | P3c | ⬜ 待执行 |
| 旧文档清除（§9）| ✅ 同意：分散旧文档归档/清除 | P4 | ⬜ 待执行（当前仅文档标注，未动文件）|

**2026-09-06 A（限流优化——批量工具）**：用户裁决实施 A 方案。事实链：starter 10 req/60s 全工具共享 + 前端把逐条 `keyword_add` 当细粒度操作（编排 14 词=14 次调用）+ 全局串行链 → 开订阅必撞窗。落地：`vibe_keyword_add_batch`（§3.4）——Web 编排器三处逐词循环（初始词/缺口扩词/手动优化）+ 营销 seed 全部改 1 次批量调用；SKILL 双语工具表补行 + README 注明；双副本 d925aee 部署重启 + 公网 live 验证（复活/INSERT 双路径 added=2）。

**2026-09-06 裁定①核实（计费链路——非断裂）**：早期"creem→internal_api→sqlite 0 行→付费失效(P0)"假说核实为**不成立**：internal_api 服务器版 = 双后端 `_connect()` + systemd drop-in `pg.conf`（DB_MODE=postgres）→ 生产 set_tier/add_credit 走 `db_conn()` **写 PG**（与 v3 同库，api_keys/credit_logs/subscriptions 三表齐）；08-21 唯一 creem checkout.completed → add_credit 200×2 → PG credit_logs 落账（端到端实证）。08-21 后零 webhook/零 internal 调用 → **无真实付费客户（非静默失败）**。同日 db.py PG-only（e2dfc48）移除 SQLite 双后端；sqlite 遗留盘点见 `docs/sqlite-legacy-inventory-20260906.md`。遗留噪音：每小时 `/creem/checkout` 422（来源待确认）。

## 9. 文档索引（整合后）

- 本文 = 目标架构主文档（唯一入口）
- `architecture-panorama.md` = 废代码/目录盘点（技术债清单，配合 P3/P4）
- `backend-llm-map.md` = 服务端 LLM 点全量证据（P3 执行依据）——**✅ 已确认归档**（并入本文 §2 后）
- `phase3-backend-de-llm-plan.md` = P3 详细任务清单——**✅ 已实际归档（2026-09-05 Step1b——`docs/archive/phase3-backend-de-llm-plan.md`）**（并入本文 §7 后）
- 原 `llm-frontend-refactor-design.md` = 历史设计稿——**✅ 已实际归档（2026-09-05 Step1b——`docs/archive/llm-frontend-refactor-design.md`）**（内容已并入本文）
- **历史方案（旧服务端打分架构，已被"用户 key 前端化"取代——✅ 已确认清除/仅供追溯勿执行）**：
  `vibe_reddit-LLM主流程打分与扩词优化方案.md`(08-16) / `vibe_reddit-信号词库LLM蒸馏自迭代方案.md`(08-15) /
  `llm-cost-optimization-plan-20260828.md`(已落地缓存优化，巡检中) /
  docs/archive/ 下 07 月旧管线文档
- **注**：backend-llm-map/architecture-panorama 保留现行（P3/P4 执行依据）；2 份已归档 docs 的实际文件移动已完成（Step1b——untracked 普通 mv，git 无 R 记录但文件在 archive/）。
