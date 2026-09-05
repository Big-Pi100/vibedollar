# vibedollar 架构重构设计：LLM 全部前端化，后端退化为纯数据服务

> 状态：设计稿 v2 — 待确认，未动任何代码
> 日期：2026-09-08（v2 修订交互层：LLM 调用随生命周期自动衔接，非零散按钮）
> 目标：所有 LLM 调用改由用户自有 key 在前端完成，且**编排/调度逻辑一并前端化**——
>      后端只提供「Reddit 采集 + FTS 搜索 + 存储 + 计费/账户」数据服务，
>      服务端零 LLM、零"大脑"。

---

## 0. 目标架构

```
┌─ 前端 = 大脑 (浏览器, 用户自己的 LLM key) ────────────────┐
│  前端编排器 (subscription life-cycle):                    │
│   · 新订阅 → 自动: 供需分析 → 初始词表 → 通知后端开始采集    │
│   · 工作台常开 → 自动管道: 领→评→提交 (已有)               │
│   · 词表衰退监测 → 自动扩词/优化 (节流: 每 N 天/每订阅)      │
│   · 无供需/无词 → 自动补齐 (按需, 一次性)                   │
│   · 全部失败可手动重试 (补充而非主路径)                     │
└──────────────┬───────────────────────────────────────────┘
               │ 数据 API (vibe_*: 领取/提交/词表增删/统计/回收)
┌──────────────▼───────────────────────────────────────────┐
│ 后端 = 数据服务 (零 LLM, 零编排)                          │
│  · sub_pull/post_store   Reddit 采集 + FTS 搜索 (保留调度) │
│  · lead_pool/product_keywords  raw 入池 + 词表存取         │
│  · 账户/计费/配额/限流/回收/统计                          │
└───────────────────────────────────────────────────────────┘
```

**核心原则（v2 修订）**
1. LLM 调用全部发生在前端、用用户 key —— 成本/口径用户掌控。
2. **编排也在前端**：原来后端"订阅创建→自动供需→自动初始词→自动扩词→预评分"这条自动链，整体搬到前端，由**订阅生命周期事件**驱动，不是让用户点一串按钮。
3. 后端退化为**被动的数据服务**：只采集、存储、按 API 增删查。
4. 交互形态：**流程中自动发生 + 用户可见状态 + 可手动重试**，而不是"全靠手点"。

---

## 1. 服务端现有 LLM 调用点清单

| # | 模块 / 函数 | 现在做什么 | 前端化方案（自动衔接点） | 后端处理 |
|---|-------------|-----------|------------------------|---------|
| 1 | `desc_fetch._gen_sd_json` | 官网→供需四段 | 新订阅建立后**自动生成**（见 §3.1）；供需 tab 显示状态 | 停调用，保留读写 API |
| 2 | `word_initializer._gen_kws` | 新订阅初始词 | 供需生成后**自动生成初始词**（见 §3.2） | 停调用，词表 API 已有 |
| 3 | `word_optimizer.optimize_product` + `optimizer.llm_optimize_kw_subs` | 扩词/低效替换 | 前端词表衰退监测**自动触发**（节流，见 §3.3） | 停调用 |
| 4 | `word_cleaner._call_llm` | 词表清洗 | 并入 #3 | 停调用 |
| 5 | `product_match.batch_score` (冷启动) | 评分历史<3 预打分 | 一律 raw 入池；前端引擎全评 | 删 batch_score 分支 |
| 6 | `sub_backend` (V2 管线) | 旧后台 | 已被 V3 取代 | 停调度 |
| 7 | `word_optimizer.audit_sample` | 内部抽检 | 砍 | 不调度 |
| 8 | `sub_system.optimize_sub_pool` | sub 池 LLM 优化 | 砍 LLM 部分 | sub 增删纯规则 |

---

## 2. 后端改造点

### 2.1 必改（消除服务端 LLM/编排）
- **product_match**：删冷启动 `batch_score` 分支 → 一律 raw 入池（score=0）。
- **desc_fetch**：`vibe_subscribe` 不再自动调；供需/初始词由前端产生后经 API 写入。
- **调度器**：停 word_initializer/word_optimizer/word_cleaner/audit/sub_pool_optimize 的定时调用；**只保留 sub_pull 数据采集调度**。
- **sub_backend**（#6）：停 V2 后台调度。

### 2.2 保留（数据服务）
Reddit 采集(sub_pull/post_store)、FTS 匹配、lead_pool、product_keywords/word_queue 存取、scoring_feedback、账户/配额/计费/限流/回收/命中统计 —— 全部保留不变。
**新增只读工具 `vibe_sub_health`**：纯查询返回订阅承诺/产出/缺口/采集健康（见 §3.6），供前端仪表与承诺驱动触发。**零 LLM**。

---

## 3. 前端编排器（核心新设计，替代"按钮堆"）

前端新增一个轻量「订阅生命周期编排器」，逻辑集中在 app.js 的 `orchestrate(sub)`：

### 3.1 新订阅建立 → 自动补齐 (需求分析 + 初始词)
**触发**：`handleCreateSub` 成功后（用户已填完整产品描述，是唯一的 LLM 输入）。
**流程**（串联，每步成功才进下一步；显示进度 toast）：
```
创建订阅成功
 → ① 自动生成供需 (LLM: product 描述 → 四段 JSON → vibe_sd_update)
 → ② 自动生成初始词 (LLM: product+供需 → entity/tail 词 → vibe_keyword_add 批量)
 → ③ 提示"已就绪, 开始采集候选" — 后端 sub_pull 自动采集(数据服务, 无需前端管)
```
**交互**：不是让用户点"生成供需"再点"生成词"——创建订阅后**自动跑完 ①②**，期间显示一步一行的进度（复用 engLog 风格的行式反馈）。任一失败 → 停在失败步 + 可重试按钮（重试只跑失败步，不重跑已成功的）。

### 3.2 打开已有订阅 → 自动补齐缺失环节
**触发**：`openWorkbench(sub)`。
**检查**（GET 数据不花 LLM 钱，先查后端）：
- 无 sd_json → 显示"供需未生成"，若引擎已配置 → **自动生成供需**（一个调用）
- 词表空 → 自动生成初始词
- 都齐 → 直接进自动管道评分（现状）
**原则**：只补齐**缺的**，一次性；不重复生成已有内容。

### 3.3 词表优化 — 承诺缺口驱动 (非时间节流)
**驱动源**：订阅交付承诺（配额日线）。后端原 `commitment_guard` 逻辑前端化：
- 承诺：tier 配额 (starter 800/mo, pro 3000/mo)，**承诺 = 系统每天能入池足量候选**
- **日线公式（2026-09-08 用户定稿：2× 余量）**：
  ```
  line = 2 × (quota ÷ 30)     # 日平均的两倍
  ```
  理由：交付不能保证线性——某几天少产/波动时，2× 日线保证总承诺仍能准时（甚至提前）完成，留足余量。
  示例：starter 800/mo → 日平均 ~27 → 日线 ~54/天；pro 3000/mo → 日平均 100 → 日线 200/天。
- 缺口判定（后端数据服务算好，前端读取）：
  - 今日该订阅入池数 < **2× 日线**，或
  - 候选存量 (new+sent) < 20
- 缺口 → 前端自动触发扩词（用户 key，不估算成本）：拉词表+命中统计 → LLM 出新增/停用 → **自动应用**（候选免费，扩词是为兑现承诺补召回，非用户主动消费）
- 防抖保留：每订阅每日 ≤ 6 次（防空转重复触发），记入优化历史
- **注意**：承诺能否兑现的根本 = 后端采集数据量；扩词只放大"已拉到数据里的命中面"。若词表已覆盖但数据仍不足 → 前端不重复扩词，健康表提示"采集不足"（见 §3.6）

### 3.6 订阅健康仪表（交付预期管理）
前端工作台顶部/订阅卡片显示承诺 vs 实际，用户随时知道"系统欠不欠产"：
- 承诺日线 = **2× (配额/30)**（余量线） · 今日入池 · 候选存量 (new+sent)
- 缺口状态徽章：正常 / 欠产(将自动扩词补召回) / 采集不足(词表已覆盖但后端拉取少)
- 优化历史：上次扩词时间 · 增 N 停 M · 之后候选变化
数据来源：后端新只读工具 `vibe_sub_health`（纯查询，零 LLM）：返回
  {quota, line, pooled_today, stock, gap, last_opt, collecting_ok}
  — line 按 **2×(quota/30)** 计算；"拉取是否足量"由后端采集统计给出（今日 post_store 新增 vs 入池），前端据此区分
  "词面窄需扩词" vs "后端采集不足需等/换 sub"。

### 3.4 管道评分 (已有, 不变)
领取→评分→提交循环已自动；失败可 Resume。

### 3.5 手动入口（仅补充, 非主路径）
- 供需 tab / 词表 tab 保留"重新生成/立即优化"按钮 —— 想强制重跑时用；平时靠自动。

---

## 4. LLM 链路（前端编排器统一驱动）

| 环节 | 触发（自动） | 调用 | 输出 → 写回 |
|------|------------|------|------------|
| 供需生成 | 新订阅 / 打开时缺失 | 用户 LLM | 四段 JSON → `vibe_sd_update` |
| 初始词 | 供需成功后 / 词表空 | 用户 LLM | 词列表 → `vibe_keyword_add` |
| 扩词/优化 | **承诺缺口驱动**（健康表缺口 → 自动） | 用户 LLM | {new[],weak[]} → add / remove |
| 评分 | 管道自动 | 用户 LLM | JSON array → `vibe_submit_score` |

- 统一走 `engCallLLM` 基建（19 预设 + custom、三协议、30s 超时、localStorage 全局 key）。
- **无引擎配置**：编排器跳过 LLM 步并提示"左栏配置 LLM 引擎后自动补齐"；数据采集不受影响，配好后打开订阅即自动补齐。

---

## 5. 风险与边界（诚实）

1. **编排器在浏览器**：页面关闭则自动链暂停 —— 数据采集仍在后端跑，LLM 环节等下次打开补。可接受（这是"用户掌控成本"的自然形态）；文档明确。
2. **新订阅初始词依赖供需**：若用户没配 LLM key，订阅先建好、词表空、采集无词 —— 配好 key 打开即自动补齐（§3.2 兜底）。
3. 旧模块文件保留（防回滚）；只断调度与调用。
4. 后端仍 FTS 命中入池（数据服务语义）；score=0 已对齐。
5. 营销/内部账号判定不在本设计（另行确认是否各自 key）。
6. 节流参数（扩词 N 天、单次 LLM 预算）做成前端常量，文档记录，后续可 UI 化。

---

## 6. 分阶段实施（每阶段独立验证、可回滚）

### Phase 1 — 前端编排器 + 自动补齐 (交互核心)
- 新增 `orchestrate()`：新订阅自动供需→初始词；打开缺失自动补齐
- 供需 tab / 词表 tab 加进度行反馈（复用 engLog 视觉）
- 后端零改动（现有 API 已够）
- 验证：新建订阅 → 自动出供需+词 → 采集开始；无 key 时提示且不阻塞

### Phase 2 — 词表衰退自动优化 (节流)
- 打开工作台检查节流 → 有建议出确认条 → 一键应用
- 手动"立即优化"按钮作为补充
- 后端零改动
- 验证：N 天节流生效、建议准确、无空跑烧钱

### Phase 3 — 后端去 LLM/编排 (数据服务化)
- product_match 删冷启动评分 (#5)；desc_fetch 停自动 (#1)
- 调度器停 word_* / audit / sub_pool_optimize (#2/#3/#4/#7/#8)、停 sub_backend (#6)
- 验证：新/旧订阅全链路；后端进程零 LLM 网络请求

---

## 7. 已定 & 待确认

**已确认（本轮）**
1. 交互形态：流程自动衔接 + 可见状态 + 手动补充（§3）✅
2. 无 key：不提供建订阅/自动 LLM 服务，提示先填 key ✅
3. 全用户 key，不估算 LLM 成本 ✅
4. 交付承诺 = 后端拉数据能力；优化由承诺缺口驱动（非时间节流）✅

**待确认（已定 2026-09-08）**
1. 扩词触发后**自动应用**（无预览确认；工作台提示本次增删清单）✅
2. 健康仪表：**左侧导航目录加入口 + 独立页面**（view-health）✅
3. 优化历史：后端 `optimize_events` 表继续记录，前端经新 API 写入 ✅
4. Phase 1 任务清单见下（文档附录）

---

## 附录 A — Phase 1 文件级任务清单

### A.1 后端（`_srv_mcp.py` → 部署 mcp_server.py，纯数据/只读 + 记录）

| # | 改动 | 位置 |
|---|------|------|
| B1 | 新增工具 `vibe_sub_health(subscription_id)`：纯查询返回 `{quota, line, pooled_today, stock(new+sent), gap, last_opt, collecting_ok}`。quota 按 tier (starter 800/pro 3000/free 0)；**line = 2×(quota//30)**（日平均两倍余量线，2026-09-08 用户定稿）；pooled_today=今日 lead_pool 入池；stock=status IN(new,sent) 计数；gap = pooled_today<line 或 stock<20；last_opt 查 optimize_events 最近一条；collecting_ok = 今日 post_store 采集帖数 > 0（区分"词面窄" vs "采集不足"） | `_srv_mcp.py` 工具区（vibe_subs 后） |
| B2 | 新增工具 `vibe_opt_log(subscription_id, n_new, n_replaced, detail)`：前端扩词应用后写 `optimize_events`（date/api_key/tier/product/product_id/outcome/reason/n_new_kw/n_replaced） | 同上 |
| B3 | 无后端计费/契约改动（评分、词表 add/remove、sd_update 均已有） | — |

验证：tools/list 出现 2 新工具；对 344 调 `vibe_sub_health` 返回合理值；`vibe_opt_log` 写入 optimize_events 可查。

### A.2 前端 `site/app.html`

| # | 改动 | 位置 |
|---|------|------|
| F1 | 左侧 sideMain 加导航项「健康 / Health」(`sideHealth` 按钮)，点击 → showView('health') | side-actions 上 |
| F2 | 新增独立页 `<div id="view-health" class="view">`：订阅健康卡片列表（每订阅一行：产品·承诺日线·今日入池·存量·缺口徽章·上次优化），顶部总览 | app-main 内 |

### A.3 前端 `site/js/app.js`

| # | 改动 | 说明 |
|---|------|------|
| F3 | `showView` 增加 'health' 分支 | 视图切换 |
| F4 | `renderHealth()`：调 `vibe_sub_health`(每订阅) → 渲染健康页；徽章：正常/欠产/采集不足 | 新函数 |
| F5 | `orchestrate(sub)` 编排器：打开订阅时（openWorkbench 内调）：
  ① sd_json 空且引擎已配置 → 自动生成供需（sdGenLLM → vibe_sd_update）
  ② 词表空 → 自动生成初始词（kwGenLLM → vibe_keyword_add 批量）
  ③ 健康缺口（gap）→ 自动扩词（kwOptLLM → add/remove + vibe_opt_log）
  —— 无引擎配置则跳过并提示"左栏填 key 后自动补齐"；各步进度走 engLog 行 + toast | 核心新逻辑 |
| F6 | LLM 模板常量：`SD_GEN_PROMPT`(product→四段 JSON)、`KW_INIT_PROMPT`(product+sd→entity/tail 词)、`KW_OPT_PROMPT`(词表+命中→{new[],weak[]}) | 复用 engCallLLM 链路 |
| F7 | `handleCreateSub` 成功后：无 key → 阻止并提示先配置引擎；有 key → 建好后调 orchestrate 补供需/初始词 | 无 key 策略 |
| F8 | 供需 tab / 词表 tab：保留手动「重新生成/立即优化」按钮（补 auto）；扩词自动应用后 toast 提示"本次新增 N / 停用 M" | 交互补充 |
| F9 | applyLang / 文本表：health 页与编排提示文案 | app-texts.js |

验证：新建订阅自动供需+初始词；无 key 建订阅被拦；打开欠产订阅自动扩词一次且 optimize_events 有记录；健康页数字与 DB 一致；评分管道不受影响。

### A.4 部署与回滚
- 部署：`_srv_mcp.py`(py_compile+重启) + app.html/app.js/app-texts.js(版本 bump)
- 回滚：git revert 对应 commit
