# app 端定位重构设计：从「前端编排器」到「数据 UI + 人工调整」（2026-09-11）

> **状态：设计稿 — 等你确认，本轮未动任何代码。**
> **决策来源**：2026-09-11 你的定调 ——「我们现在是数据层 + agent 的服务形式，app 端不应该继续提供
> agent 端的服务功能，而应该提供 agent 分析后的数据 UI 和手动调整」。
> **影响面**：`site/app.html`、`site/js/app.js`、`site/css/page-app.css`、`site/js/app-texts.js`、
> `docs/backend-data-service-architecture.md`、`docs/frontend-agent-refactor-design-20260907.md`。
> **服务端 / MCP 工具面：不改**（依据见 §1、§5 —— 目标形态所需工具已全部存在）。

---

## 0. 一句话

app 页从「第三类 LLM 消费方 / 浏览器编排器」降级为**数据底座的人机界面**：只做
① 展示 agent 的产出、② 人工调整判定口径与结果；**LLM 只在 agent 侧发生**。

```
改前（2026-09-05，backend-data-service-architecture.md §0）
  数据底座（服务端 · 零 LLM · 纯数据）
    ├ 消费方① 用户 Web 工作台 = 前端编排器（用户自带 LLM key，浏览器直连厂商）❌ ← 本次废弃
    ├ 消费方② 外部 agent（vibedollar-skill，自带 key，无头）✅
    └ 消费方③ 内部营销自动化（营销专用 key，无头 cron）✅

改后（2026-09-11，本设计）
  数据底座（服务端 · 零 LLM · 纯数据）   ← 三方全部经公网 vibe_* MCP 操作，服务端不改
    ├ 消费方① 用户 Web 工作台 = 数据 UI + 人工调整（零 LLM，不派发评分任务）✅
    ├ 消费方② 外部 agent = 唯一评分/决策方（订阅 → 领取 → 评分 → 回传 → 扩词）✅
    └ 消费方③ 内部营销自动化（不变）✅
```

---

## 1. 为什么现在能这么改：服务端其实已经就位

三条实证（**都是原样可查的代码/文档，不是推测**）：

1. **候选由服务端生产，浏览器从来不产数据。**
   `vibe_leads` docstring（`vibedollar_v2/mcp_server.py:1076`）：「领取订阅线索 — 秒回已积累的潜在客户线索…
   **系统持续跟踪, 线索自动积累, 随时领取**」。采集链 `sub_pull.tick_once`（60s）/
   `run_word_searches`（30min）/ `product_match`（全库 FTS → raw 入池）都是**服务端 cron**
   （`backend-data-service-architecture.md` §2「保留」）。浏览器此前只负责"评分"这一步。

2. **服务端已零 LLM、零自动决策，契约本来就是 agent 侧语义。**
   `vibe_submit_score` docstring（`mcp_server.py:1408`）：「**用户 agent 用自己的 LLM 评分后按此回传**…
   候选本身免费（`vibe_leads` 不扣费）… **词是否退役由 agent 决定**（`vibe_keyword_remove`）。
   **服务端不做自动降权执行**」。`vibe_score_discuss`（`:1536`）更明确标注
   「2026-09-09 职责边界：服务端已零 LLM — 系统参考分不再产生…保留兼容旧调用」。

3. **数据 UI 的骨架已经在 app 页里了。**
   「相关线索」tab 读的已经是 agent 侧结果：`openWorkbench()` → `loadDelivered()`
   = `vibe_delivered`（`app.js:2104/2147`）、`loadRejected()` = `vibe_rejected`（`:2148`）。

**结论：删掉前端编排，不丢数据、不缺工具、不用改服务端** —— 只是把"谁来评分/决策"从浏览器交还给 agent。

---

## 2. 现状盘点（证据 + 处置）

### A. 要删 —— agent 侧服务功能（app 端不该再做）

| 块 | 位置 | 说明 | 处置 |
|---|---|---|---|
| 评分引擎配置（provider/key/model/BaseURL） | `app.html:49-69` `#sideEng`；`app.js:617`(ENG_KEY) `674/694/878/893/908` | 用户 LLM key 存 **localStorage**，浏览器直连厂商 | **删** |
| 浏览器直连 LLM 的调用链 | `app.js:1385` `engFetch` / `1405` `engChatText` / `1473-1601` `engParseAny·engChatJson·engCallLLM·engHandleResp·engParseJson` | openai/anthropic/gemini 三协议直连 `/chat/completions` | **删** |
| 账号级评分队列（Start/Pause） | `app.html:71-78` `#sideQueue`；`app.js:947`(节) `1002 qRefreshInv` `1009 qClaimableSubs` `1021 qPick` `1030 qScoreOne` `1094 qWorkerLoop` `1123 qStart` `1137 qStop` `1143 qToggle` `1148 qRender` | `vibe_leads` 领取（`:1290`）→ 自己拼 prompt → LLM 打分 → `vibe_submit_score`（`:1058`） | **删** |
| 管道进度 / 引擎日志 | `app.html:147-151` `#engProg` `#engLog`；`app.js:839 engLogLine` `849 engLogClear` `853 engSetProg` `861 engHideProg` `867 engRender` | 只服务于评分管道 | **删** |
| 前端编排器 | `app.js:1612`(节) `1619 orchPrompts` `1785 orchestrate` `1182 qSetupIfNeeded` | 自动补供需 / 自动补初词 / 承诺缺口自动扩词（≤6/日） | **删** |
| F8 手动 AI 入口 | `app.html:178` `#kwmgr-opt`「↻ 立即优化」、`:203` `#sdRegen`「↻ AI 重生成」；`app.js:1974 sdRegenNow` `2021 kwOptNow` | 按钮背后也是浏览器调 LLM | **删**（或降级为"复制提示词给 agent"，见 §6-D3） |
| 客户端限流预算 / 并发池 / 互斥锁 | `app.js:134 qIsScore` `135 qScoreCap` `141 qWaitMs` `164 qGate` `963 qBudget` `966 qMutexOwn`、并发池 `:179` | 为跑评分管道而存在 | **删**（保留只读调用的轻量节流） |
| 文件头架构注释 | `app.js:1-13` | 描述"自动筛选管道" | **改写**为数据 UI 定位 |

### B. 保留并强化 —— 数据 UI（展示 agent 的产出）

| 块 | 位置 | 工具 | 动作 |
|---|---|---|---|
| 相关线索（交付列表） | `#related-pane`；`app.js:2103-2196` | `vibe_delivered` / `vibe_get_delivered` | 保留；**强化**：展示 agent 的 `score` / `reason`（`scoring_feedback.user_score/user_reason`） |
| 误杀回收 | `#recycle-pane` | `vibe_rejected` / `vibe_rejected_body` | 保留 |
| 词表 + 命中统计 | `#kw-pane`；`app.js:2196-2374` | `vibe_keywords`（含 `avg_score`/命中）、`vibe_subs` | 保留 |
| 订阅健康 | `#view-health`；`app.js:2375-2547` | `vibe_sub_health` | 保留（读 `gap`/`collecting_ok`/`stock`/`last_opt`，**只读**） |
| 优化历史 | （健康页内） | `vibe_opt_log` | 保留（展示 agent 的扩词/退役事件） |
| 余额 / 钱包 | 左栏统计；`app.js:289-314` | `vibe_balance` | 保留 |
| 订阅身份 + 库存统计 | `#wbHead`；`app.js:2157 renderWorkbenchHead` | `vibe_list_subs` | 保留 |
| 工作台缓存 | `app.js:2548-2600`（sessionStorage `vibedollar_wbc_`） | — | 保留（纯缓存，无 LLM） |

### C. 保留 —— 人工调整（人覆盖/校准 agent）

| 块 | 工具 | 语义 |
|---|---|---|
| 词表增删 | `vibe_keyword_add` / `_batch` / `vibe_keyword_remove` | `source=manual` 人工词受保护；这是**判定口径**的人工调整 |
| 供需四段编辑 | `vibe_sd_update` | supply/demand/friction/pain —— agent 评分的判定依据，人工可直接改 |
| 线索结果标注 | `vibe_mark_leads` | `valid` / `invalid` / `contacted`（北极星"有效线索率"数据源） |
| 复核恢复 | `vibe_recover_lead` | rejected → 交回 agent 重评 |
| 订阅新建 / 退订 | `vibe_subscribe` / `vibe_unsubscribe` | 保留 |
| 通知 / 币种 | `vibe_set_notify` / `vibe_set_currency` | 保留（account 页已有，app 侧按需） |

### D. 不动

- `app-inline1.js`（10 行，只有主题/语言切换器）—— 与定位无关，保留。
- 主题/语言/i18n 基础设施、`mcp-client.js`（仍是 app 访问数据底座的通道）、`theme-boot.js`。

---

## 3. 目标形态：app 端职责边界

**做**：
1. 展示 agent 的分析产出（交付、回收、词表命中、健康、优化历史、余额）。
2. 人工调整**判定口径**（供需四段、词表）与**结果标记**（valid/invalid/contacted、recover 退回重评）。
3. 引导接入（把 MCP 地址 + key + 给 agent 的指令交给用户）—— 见 §6-D3。

**不做**：
1. 不调任何 LLM（浏览器不再持有用户 LLM key、不再直连厂商）。
2. 不自动编排（不自动补供需/补词/扩词，不跑评分队列）。
3. 不做定时/后台动作（页面关掉就什么都不跑，除了只读轮询）。
4. 不替 agent 做判定（人只能"改口径"和"退回重评"，不能直接改 relevant/irrelevant）。

**原则：判定权归 agent，人工只做校准。**
理由：判定标准由 agent 的 prompt/skill 承载，人工直接改判会让"谁的判定"变成两套事实源；
而"改口径（供需/词表）→ agent 下次按新口径评"是单一路径、可追溯。若你要求人工直接改判，
需要新增服务端工具（记入 §10「不做/待议」）。

---

## 4. 新 UI 结构

### 4.1 左栏（`aside.app-side`）

```
删： #sideEng   （评分引擎配置：provider / key / model / BaseURL）
删： #sideQueue （自动线索抓取：Start + 状态 + 最近记录）

留： #sideAuth   未登录引导（key 门）
留： #sideMain   已登录
      ├ #sideEyebrow + #sideStats     订阅统计（余额/额度）
      ├ #subList                      订阅导航（点开进工作台）
      ├ #sideHealth + #sideHealthMeta + #sideHealthBadge   健康入口（交付承诺）
      └ #sideActions  ＋ New subscription / Sign out
新增（可选，D3）： 接入引导卡（MCP 地址 + key 复制 + 给 agent 的指令）
```

### 4.2 主区（`main.app-main`）

```
留： #view-auth        key 门
留： #view-subs        新建订阅（人工调整）
改： #view-wb          工作台
      ├ #wbHead        产品身份 + 库存 + 引擎状态 → 去掉"引擎状态"，保留库存/状态
      ├ ✂ #engProg/#engLog   删（管道进度/日志）
      ├ #wbTabs        四 tab 平级
      │    ├ related   相关线索（数据 UI，强化展示 score/reason）
      │    ├ recycle   回收（数据 UI + 恢复到重评）
      │    ├ kw        词表 / Sub（人工调整，删"↻ 立即优化"按钮）
      │    └ sd        供需（人工调整，删"↻ AI 重生成"按钮）
      └ （空态：加一句"候选由你的 agent 评分后出现在这里"）
留： #view-health     订阅健康
```

### 4.3 抽屉（`#drawer`）

线索详情。**强化**：把 agent 的判定展示完整 —— 标题/正文/URL/sub/时间 +
`score` + `reason` + 当前标记（valid/invalid/contacted），底部给人工动作：
「标为有效」「标为无效」「已触达」「退回 agent 重评」。

### 4.4 DOM 增删清单（给实现用）

- **删**：`#sideEng`、`#sideQueue`、`#engProg`、`#engLog`、`#kwmgr-opt`、`#sdRegen`、`#wbHead` 内引擎状态片段。
- **改**：`#wbHead` 渲染函数去掉引擎分支；`view-wb` 空态文案。
- **增**：接入引导卡（D3 决定是否本轮做）、抽屉内评分理由 + 人工动作区。
- **CSS**：`page-app.css` 里这些规则要删：`.side-eng*`（9 处）、`.side-queue*`（7 处）、`.eng-prog`、`.eng-log`、`.eng-bar*`；
  **要留**：`.eng-sd*`、`.eng-hint`（供需四段表单的样式，属于人工调整面）—— 别整片删 `.eng-*`。
  新增引导卡与抽屉动作区样式。**注意**：新样式若走工具类，遵循 `utilities.css` 的
  `!important` 约定（`display` 除外）—— 见 `docs/security-headers-hsts-csp-20260911.md` §9。

---

## 5. 接口契约：app 端调用矩阵（**无需新增 MCP 工具**）

| 工具 | 类型 | app 端用途 | 计费 |
|---|---|---|---|
| `vibe_list_subs` | 只读 | 订阅列表 + 库存统计 | 免费 |
| `vibe_delivered` / `vibe_get_delivered` | 只读 | 相关线索（列表 / 详情） | 免费 |
| `vibe_rejected` / `vibe_rejected_body` | 只读 | 回收列表 / 正文 | 免费 |
| `vibe_keywords` | 只读 | 词表 + 命中统计 + `avg_score` | 免费 |
| `vibe_subs` | 只读 | subreddit 来源统计 | 免费 |
| `vibe_sub_health` | 只读 | 健康（gap/stock/collecting_ok/last_opt） | 免费 |
| `vibe_opt_log` | 只读 | 优化历史 | 免费 |
| `vibe_balance` | 只读 | 钱包/额度 | 免费 |
| `vibe_sd_update` | 写 | 供需四段（人工调整） | 免费 |
| `vibe_keyword_add` / `_batch` / `_remove` | 写 | 词表增删（人工调整） | 免费 |
| `vibe_mark_leads` | 写 | valid/invalid/contacted | 免费 |
| `vibe_recover_lead` | 写 | 退回 agent 重评 | 免费 |
| `vibe_subscribe` / `vibe_unsubscribe` | 写 | 订阅生命周期 | 见计费规格 |
| `vibe_leads` | — | **app 端不再调用**（领取归 agent；见 §6-D1） | 领取即计费 |
| `vibe_submit_score` | — | **app 端不再调用**（评分归 agent） | 免费 |
| `vibe_score_discuss` | — | 不采用（服务端参考分 2026-09-09 已停用，只剩历史） | 免费 |
| `vibe_export_leads` | 只读 | **可选新增**：数据 UI 的导出入口 | 免费 |

> 服务端工具面对照：`vibedollar_v2/mcp_server.py`（当前 32 个 `@mcp.tool()`）。app 端用到的都在其中，
> **本次不需要任何服务端改动**。

---

## 6. 三个待定决策（请拍板；括号内是我的推荐）

### D1 —— app 端是否保留「手动领取候选」（`vibe_leads`，**领取即计费**）

- **背景**：计费点 = 领取（`vibe_leads` 写 `usage_log.leads_used`），评分/标记不产生费用。
  删掉评分队列后，app 端如果还调 `vibe_leads`，那就是"人在网页上花额度"。
- **推荐：不保留。领取完全归 agent，app 只展示已交付 + 已回收。**
  理由：计费动作只应该发生在 agent 侧（那是"服务"），app 是"看数据"；
  避免误点扣额度，也避免"app 领了但没评"造成池子占位。
- 备选：保留为显式按钮 + 「将消耗 N 条额度」二次确认；或不加确认，与现状一致。

### D2 —— 左栏「评分引擎」配置区（`provider/key/model/BaseURL`，localStorage `vibedollar_eng_cfg`）

- **推荐：整块移除，并主动清掉 localStorage 里已存的第三方 key。**
  理由：功能消失后，用户的厂商 API key 留在浏览器里是**纯风险、零收益**。
  实现：加载时 `localStorage.removeItem('vibedollar_eng_cfg')` +
  `sessionStorage.removeItem('vibedollar_eng_cfg')`（旧会话迁移遗留），并在文档记一笔。
- 备选：只删 UI 不清数据（不推荐）；或改成"给 agent 用的配置说明"只读展示。

### D3 —— 是否新增「接入引导」块

- **背景**：删掉自动编排入口后，用户打开 app 的体验会变成"什么都没有，要等 agent"。
  数据 + agent 形态下，app 端最该承接的恰恰是**接入引导**。
- **推荐：要。** 内容：MCP 地址（`https://mcp.vibedollar.net/mcp`）+ 你的 API key 一键复制 +
  一段可直接粘给 agent 的指令模板（订阅 → 领取 → 评分 → `submit_score` → 读 `sub_health` → 扩词）
  + 指向 `vibedollar-skill`。
- 备选：先做最简版（只给地址 + key 复制）；或本轮只做减法，新增留到下一轮。

---

## 7. 清理与迁移

### 7.1 存储键

| 键 | 介质 | 现值 | 处置 |
|---|---|---|---|
| `vibedollar_eng_cfg` | localStorage | 用户 LLM key/provider/model | **主动删除**（D2） |
| `vibedollar_eng_cfg` | sessionStorage | 旧会话迁移遗留 | 主动删除 |
| `vibedollar_q_mutex` | localStorage | 队列互斥时间戳（`app.js:950`） | 删除写入逻辑 |
| `vibedollar_orch_<subId>` | localStorage | 编排每日次数防抖（`app.js:1615`） | 删除写入逻辑 |
| `vibedollar_wbc_<apiKey>` | sessionStorage | 工作台缓存（`app.js:2551`） | **保留** |
| `vibedollar_app_dash` | sessionStorage | 仪表缓存（`app.js:338`） | **保留** |
| `vibedollar_api_key` | sessionStorage | 登录 key（`app.js:18`） | **保留**（会话级，本来就不落盘） |

### 7.2 i18n（`app-texts.js`，229 行，zh/en 双份必须同步）

- 待退役文案：`eng.*` 43 条、`q.*` 14 条、`orch.*` 22 条 —— **约 79 条，但要逐条甄别**：
  `eng.supplyLbl/demandLbl/frictionLbl/painLbl`（供需四段标签）、`eng.sdSaveBtn`、`sd.*` 要**留**；
  `eng.hint` 的文案要**重写**（它现在讲的是"评分请求 = 契约 + 供需 + 左栏引擎配置"，
  应改成"这四段是 agent 评分的判定口径"）。
- 新增文案（D3 若通过）：接入引导标题/说明/复制按钮/指令模板。
- 规矩：`site/js/app-texts.js` 中英两份同步改，别只改一边（现有约定，见 `account.` 等组的写法）。

### 7.3 文档标注（现在自相矛盾的四处）

| 文档 | 位置 | 动作 |
|---|---|---|
| `docs/backend-data-service-architecture.md` | §0「三类 LLM 消费方」、§1 原则 2「编排归消费方（含前端编排器）」、§4「前端编排器（Phase 1 已完成）」、§7 P1 状态 | 标注「已被 2026-09-11 决策取代：Web 端不承担 agent 循环，降级为数据 UI + 人工调整」 |
| `docs/frontend-agent-refactor-design-20260907.md` | §0「前端化（最后）— 浏览器运行时（Agent 循环内核）」、§8 前端代码结构 | 同上标注 |
| `docs/account-scoring-queue-design-20260906.md` | 全文（账号级评分队列设计） | 标注「已废弃：队列随 app 端去 LLM 移除」 |
| `docs/frontend-workbench-refresh-design-20260906.md` | 工作台缓存设计 | 标注「缓存机制保留；其中与评分管道耦合的部分作废」 |

---

## 8. 分步实施（每步可独立部署 + 回滚）

| Step | 内容 | 可验证结果 |
|---|---|---|
| **S1** | 删左栏 `#sideEng` + `#sideQueue` DOM；删评分队列/引擎/编排/LLM 调用链 JS；删对应 CSS | 页面正常渲染；无 JS 异常；CSP 0 违规；快照 diff 只掉这些块 |
| **S2** | 删 F8 两个 AI 按钮 + 相关 JS；`#wbHead` 去引擎状态 | 词表/供需 tab 仍可读写（人工调整闭环不断） |
| **S3** | 存储键清理（D2）+ i18n 退役/新增（7.2） | 控制台无残留键；中英文案无缺 |
| **S4** | 数据 UI 强化：抽屉展示 score/reason + 人工动作区 | 抽屉能看到 agent 判定并操作 |
| **S5** | （D3 若通过）接入引导块 | 复制 key/地址可用 |
| **S6** | 文档标注（7.3）+ `functional_check.js` 的 app 用例改造 | 全套验证过 |

> 顺序理由：S1/S2 是"减法"，先做完 app 端就已是合法形态；S4/S5 是"加法"，可独立回滚。

---

## 9. 验证方案（每步都跑）

1. **静态**：`python scripts/check_asset_versions.py`（改了 JS/CSS 必须 bump `?v=`）、
   `python scripts/csp_audit.py`（0 内联 style/script）。
2. **快照 diff**：基线已存 `scripts/site-verify/before_appedit_20260911.json`
   （6 页 / 889 元素 / 0 CSP 违规）。部署后
   `node style_snapshot.js after.json $URLS` + `node style_diff.js before_appedit_20260911.json after.json`
   —— 期望**只有本次故意改动的元素**有差异。
3. **浏览器**：`node csp_browser_check.js out.json $URLS`（0 违规 / 0 异常）。
4. **功能**：`functional_check.js` 现在测的是「app 认证侧栏可见」——**本次要改**为
   数据 UI 用例：登录后左栏无引擎卡、工作台三 tab 可切、词表可加一条、供需可保存、抽屉可开。
5. **部署**：`scripts/deploy_site.sh`（tar 备份 → scp → 双向 md5 → public smoke 4× 重试）。

---

## 10. 风险 / 明确不做

**风险**
1. **用户体验落差**：老用户习惯了"打开就自动跑"。缓解 = D3 接入引导 + 空态文案讲清"由 agent 评分"。
2. **配额语义变化**：领取从"网页自动"变"agent 调用"，用户可能不理解额度为何消耗 → 引导块里写明。
3. **遗留 key 风险**：localStorage 里的第三方 LLM key 必须主动清（D2），否则是隐患不是功能。
4. **文案/资产纪律**：app.js 内容一改就要 bump `?v=`，否则 Cloudflare 缓存会让"改了"看起来像"没改"（今天已踩两次）。

**不做 / 待议**
1. **人工直接改判**（人在 app 里把 relevant 改成 irrelevant）—— 需新增服务端工具，记待议；本设计用
   「改口径 + 退回重评 + 结果标记」替代。
2. `vibe_score_discuss` 不接入（服务端参考分已停用，只剩历史分歧）。
3. 服务端 / MCP 工具面不改动。
4. 营销自动化（第三类消费者）不受影响 —— 它是无头 agent，本来就该自己带 key。
