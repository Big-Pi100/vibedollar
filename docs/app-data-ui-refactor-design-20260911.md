# app 端定位重构设计 v2：数据 UI + 人工判定（含跨端协同）（2026-09-11）

> **状态：设计稿 v2 —— 已按你 2026-09-11 的三项裁决更新；仍未动任何代码。**
> **v1 → v2 的变更**：
> - **D1 = 保留手动领取 + 手动评分**（相关 → 60；无关 → 1），因此新增 **§4 跨端协同设计**（重点）。
> - **D2 = 左栏「评分引擎」配置区整块移除**（含清掉浏览器里已存的第三方 key）。
> - **D3 = 接入引导以"让用户装上 skill"为主**；本文给出"只装 skill 够不够"的结论（**差一步**，见 §7-D3）。
>
> **v2.1（同日更正）**：D3 里"app 是唯一知道用户 key 的地方"**说法有误**（你指出）——
> 注册时 key 就发到用户邮箱（`vibe_verify`，`mcp_server.py:560-569`），注册响应也返回 `api_key`，
> 忘了还能 `vibe_recover_key` 重发。已更正为：**引导卡的价值是"省事 + 把分散三处的信息合成一份可粘贴的配置"**，不是唯一来源。
>
> **影响面**：`site/app.html`、`site/js/app.js`、`site/css/page-app.css`、`site/js/app-texts.js`、5 份旧文档标注。
> **服务端 / MCP 工具面：仍然不改**（理由见 §1；人工判定复用 agent 的同一套契约）。

---

## 0. 一句话（v2 修订）

app 页 = **数据 UI + 人工判定 + 人工口径调整**，**零 LLM**；它和 agent **共用同一套服务端契约**
（`vibe_leads` 领取 → 判定 → `vibe_submit_score` 回传）—— **区别只在判定者是人还是 LLM**。

```
改前（2026-09-05 架构）                        改后（v2，2026-09-11）
  数据底座（零 LLM·纯数据）                      数据底座（零 LLM·纯数据）  ← 服务端不变
    ├ ① Web 工作台 = 前端编排器 ❌          →      ├ ① Web 工作台 = 数据 UI + 人工判定/调整 ✅（人是判定者，零 LLM）
    ├ ② 外部 agent（skill，自带 key）✅            ├ ② 外部 agent = LLM 判定者 ✅
    └ ③ 内部营销自动化 ✅                          └ ③ 内部营销自动化（不变）✅
```

两种判定者走**同一条链路**，因此天然共享"谁领了、谁评了、还剩多少"：

| | 判定者 | 判定方式 | 判定产物 |
|---|---|---|---|
| agent（消费方②） | 用户的 LLM | 按 SKILL.md 的判据 + `vibe_sd_update` 口径 | `verdict` + `score`（LLM 自定）+ `reason` |
| app（消费方①） | **人** | 人看正文点「相关 / 无关」 | `verdict` + **`score` 固定 60 / 1** + 可选 `reason` |

---

## 1. 为什么不用改服务端（沿用 v1，已被代码证实）

1. **候选由服务端生产**：`vibe_leads` docstring（`vibedollar_v2/mcp_server.py:1076`）「系统持续跟踪，线索自动积累，随时领取」；
   采集链 `sub_pull`（60s）/ `run_word_searches`（30min）/ `product_match`（FTS→入池）都是服务端 cron。
2. **服务端零 LLM、零自动决策**：`vibe_submit_score` docstring（`:1408`）「**用户 agent 用自己的 LLM 评分后按此回传**…
   **词是否退役由 agent 决定**，服务端不做自动降权执行」；`vibe_score_discuss`（`:1536`）「2026-09-09 职责边界：服务端已零 LLM」。
3. **数据 UI 骨架已在**：「相关线索」tab 读的就是 agent 侧结果（`loadDelivered` = `vibe_delivered`，`app.js:2147`）。

**结论：本次重构 = 纯前端减法 + 一个"人工判定"小人机界面；服务端一行不改。**

---

## 2. 现状盘点（v2 修订：`vibe_leads`/`vibe_submit_score` 由"删"改为"留下，换判定者"）

### A. 要删 —— 浏览器里的 LLM 编排

| 块 | 位置 | 处置 |
|---|---|---|
| 评分引擎配置（provider/key/model/BaseURL → localStorage） | `app.html:49-69` `#sideEng`；`app.js:617`(ENG_KEY) `674/694/878/893/908` | **删 + 清 key**（D2） |
| 浏览器直连厂商的 LLM 调用链 | `app.js:1385 engFetch` / `1405 engChatText` / `1473-1601` `engParseAny·engChatJson·engCallLLM·engHandleResp·engParseJson` | **删**（人工判定不需要 LLM） |
| 队列的 **LLM 部分**：拼 prompt / 调模型 / 解析 / 自动回传 | `app.js:624`(评分请求组装) `1030 qScoreOne` `1495 engCallLLM` | **删** |
| 前端编排器（自动补供需/补初词/缺口扩词） | `app.js:1612 1619 orchPrompts 1785 orchestrate 1182 qSetupIfNeeded` | **删** |
| F8「↻ 立即优化」「↻ AI 重生成」 | `app.html:178 #kwmgr-opt`、`:203 #sdRegen`；`app.js:1974 sdRegenNow 2021 kwOptNow` | **删** |
| 管道进度 / 引擎日志 | `app.html:147-151 #engProg #engLog`；`app.js:839-867 engLogLine·engLogClear·engSetProg·engHideProg·engRender` | **删** |
| 客户端限流预算/并发池/队列互斥锁 | `app.js:134-178`（qIsScore/qScoreCap/qWaitMs/qGate/并发池）、`950 Q_MUTEX_KEY`、`963 qBudget 966 qMutexOwn` | **删**（保留只读调用的轻量节流） |
| 文件头架构注释 | `app.js:1-13`（"自动筛选管道"） | **改写**为"数据 UI + 人工判定" |

### B. 保留并强化 —— 人工判定（★ v2 的核心变更）

| 块 | 位置 | 说明 | 处置 |
|---|---|---|---|
| **领取候选** | `app.js:1290` `vibe_leads` | 从"队列自动领"改为**人在「待评分」tab 手动领**（或续评 pending） | **留，改交互** |
| **评分回传** | `app.js:1058` `vibe_submit_score` | 从"LLM 判定"改为**人点「相关/无关」**（60 / 1） | **留，换判定者** |
| 队列的**状态/渲染**骨架 | `app.js:1002 qRefreshInv 1009 qClaimableSubs 1021 qPick 1030 qScoreOne 1094 qWorkerLoop 1123 qStart 1137 qStop 1143 qToggle 1148 qRender` | 领取/批量提交/库存刷新这些**机械动作**可留；把"LLM 判定"换成"人判定 + 等待" | **改写**（不是全删） |
| 未提交候选的续评能力 | `eng.resumeResidue`（"上次未评完的候选 — 续评"） | 人工判定更需要它（人可能只评一半就走） | **留** |

### C. 保留 —— 数据 UI（展示 agent/人的产出）与口径调整

| 块 | 工具 | 说明 |
|---|---|---|
| 相关线索（交付列表） | `vibe_delivered` / `vibe_get_delivered` | 强化：展示 `score` / `reason` |
| 误杀回收 | `vibe_rejected` / `vibe_rejected_body` | 保留 |
| 词表 + 命中统计 | `vibe_keywords`、`vibe_subs` | 保留 |
| 订阅健康 | `vibe_sub_health` | 只读 |
| 优化历史 | `vibe_opt_log` | 只读 |
| 余额 / 订阅列表 | `vibe_balance` / `vibe_list_subs` | 保留 |
| 词表增删 | `vibe_keyword_add` / `_batch` / `_remove` | 人工调整判定口径 |
| 供需四段 | `vibe_sd_update` | 人工调整判定口径（**人评和 agent 评共用同一口径**） |
| 结果标记 | `vibe_mark_leads` | valid / invalid / contacted |
| 复核退回 | `vibe_recover_lead` | rejected → 交回（agent 或人）重评 |
| 订阅生命周期 | `vibe_subscribe` / `vibe_unsubscribe` | 保留 |

### D. 不动

`app-inline1.js`（主题/语言，10 行）、`mcp-client.js`（app 访问数据底座的通道）、`theme-boot.js`、i18n 基础设施、工作台缓存（sessionStorage）。

---

## 3. 目标形态：职责边界（v2）

**做**
1. 展示产出（交付 / 回收 / 词表命中 / 健康 / 优化历史 / 余额）。
2. **人工判定**：领取候选 → 人看正文判「相关 / 无关」→ 回传（60 / 1）。
3. 人工调整**判定口径**（供需四段、词表）与**结果标记**（valid/invalid/contacted、recover 退回重评）。
4. 接入引导（skill + MCP 配置 + key，见 §7-D3）。

**不做**
1. 不调任何 LLM（不存用户 LLM key、不直连厂商）。
2. 不自动编排（不自动补供需/补词/扩词）。
3. 不做后台/定时动作（页面关掉即停，除只读轮询）。
4. **不绕过服务端状态机**：app 领取/回传必须与 agent 走同一条 API 与同一把闸门（§4）。

---

## 4. 跨端协同设计（★ 你点名要的）

### 4.1 服务端已经强制了四条（**这是协同的底座，不用新做**）

| # | 机制 | 代码证据 | 对协同的意义 |
|---|---|---|---|
| 1 | **原子领取**：`UPDATE lead_pool SET status='sent' … WHERE status='new' … RETURNING` | `mcp_server.py:1233-1244`（O1 2026-08-26 原子抢占；外层 `status='new'` 防 EPQ 重复领取） | 同一条候选**不可能被两端各领一次**；谁先调谁拿到，另一端拿不到 |
| 2 | **未评分闸门 `PENDING_LOCK = 50`** | `:90` + `:1151-1192`（`pending_n >= 50` → **锁下一批**，且**返回 pending 列表含 id/正文**） | 一端囤积 → 另一端不会被饿死；被锁时把 pending 交还，可直接就地评完解锁 |
| 3 | **只受理 `sent`；已评分不可重复** | `:1465-1485`（非 sent → "该候选已评分处理过 (不可重复评分)" / "尚未领取" / "已过期"） | **同一候选不可能被两端各评一次**；后提交者收到明确错误 |
| 4 | **7 天未评 → `expired`，且不回 `new` 重发** | `pipeline/word_optimizer.py:317 SENT_EXPIRE_DAYS=7`、`:387-392`（每日调度） | 领取是**计费**的（`:1494` 计费点已移至 `vibe_leads`）→ 领了不评 = **钱花了、货过期**，这是人工领取最大的 UX 风险 |

> 补充：`vibe_leads` / `vibe_submit_score` / `vibe_recover_lead` 是管道密集工具，
> 有客户端预节流（free 5 / starter 10 / pro 20 per 60s；UI 读取豁免）—— 人工评分的批量提交要按这个节奏。
>
> ⚠️ 2026-09-2x 更新：服务端 write 桶已**一律 ×3 → 15/30/60**（``_RATE_LIMIT``）；
> 本行 5/10/20 是**客户端预节流**旧值，且只在 pipeline 工具上生效，不代表当前服务端额度。

### 4.2 端侧策略（app 要做的四件事）

1. **把 pending 当作共享事实源，别当错误处理。**
   `vibe_leads` 被闸门锁住时会返回 `source_status:"locked"` + `pending[]`（`:1184-1192`）。
   app 的「待评分」tab 就把这份 `pending` 渲染成待办清单（含正文），人在那儿评 → 评完自动解锁下一批。
   **不要**把它显示成"领取失败"。

2. **提交冲突要静默容错。**
   若 agent 同时把某条评掉了，app 提交会收到 `该候选已评分处理过` 的错误。
   处理：**跳过该条、刷新列表、不弹错误横幅**（在批量结果里归入"已被另一端处理"计数）。
   反过来，agent 也可能收到人已评过的错误 —— 那是 agent 侧的事，但要在 SKILL 里写明"遇到已评分错误就跳过"。

3. **计费与过期必须在领取前说清。**
   手动领取按钮 → 二次确认，文案给三个数：**将领取 N 条 / 消耗 N 条额度（本月已用 X/Y）/ 领取后 7 天内必须评完，否则过期不补**。
   订阅健康页与「待评分」tab 常驻显示 **pending 条数 + 最老一条的剩余天数**（把 §4.1 #4 的损失可视化）。

4. **判定终局与改判规则要写死在 UI 上。**
   - `relevant` → `delivered`（+ `delivered_log`，`:1493-1509`）；`irrelevant` → `rejected`（`:1510-1517`）。
   - **一旦落定不可重复评分**；想改只能对 `rejected` 用 `vibe_recover_lead` 退回重评。
   - `delivered` 目前**没有回退工具** → 人工改判 delivered 记入 §11「待议」（要做得加服务端工具）。
   - 因此 app 的按钮要写成"判定即提交"，并给一次确认（或采用 §5 的"先标记、批量提交"两段式）。

### 4.3 人工分与 agent 分怎么区分：`60 / 1` 分带

- `scoring_feedback` 表字段是 `user_verdict / user_score / user_reason / kw`（`:1487-1492`），
  **没有 provenance/source 字段** → 服务端无法区分"人评的"还是"LLM 评的"。
- 因此**用分值带做约定**：**人评：相关 = 60，无关 = 1**；agent 的 LLM 分通常落在高分带（≥80）或按自己的尺度。
  这样在词表 `avg_score`、候选列表、导出里都能一眼看出"这条是人判的"。
- **副作用（是好事）**：`vibe_submit_score` 会把 `score`/`reason` 写回 `lead_pool`（`:1498`/`:1515`），
  而 `vibe_keywords` 的 `avg_score` 读的就是它 → **人工判定同样在喂养词表质量信号**（人标无关 → 该词降权信号变强）。
- 若将来要**可审计地**区分来源（例如"人评占比"指标），需要给 `scoring_feedback` 加 `source` 字段 → 服务端改动，记 §11「待议」。

### 4.4 写给用户的分工规则（app 与 skill 文档都要一致）

- **两种用法**：(a) 让 agent 全自动跑（推荐，省人力）；(b) 自己在 app 里手动评（不想给 LLM key / 想自己把关）。
- **混用也安全**，因为闸门是共享的：**谁先领谁评**；一端囤到 50 条，另一端就拿不到新货、只会拿到"待评分"清单。
- **不要**两端同时"清空池子式"猛领 —— 无技术风险，但额度会被瞬扫（领取即计费）。

### 4.5 协同做不到的事（诚实边界）

- 服务端**不知道谁在线**，app 也无法感知"agent 正在跑" → 不做"另一端正在评"的实时提示；
  只能通过 pending 数量/状态间接体现。**不做**在线状态/锁租约（那要服务端改动，收益低）。
- 不做"人工与 agent 对同一条候选各评一次、对比差异"——服务端状态机是单次判定（评分即锁）。
- **未达闸门阈值时，app 列不出"别人领走的待评分"**：`vibe_leads` 只在 `pending ≥ PENDING_LOCK(50)`
  时才免费交还 pending 清单；阈值以下调用它会**继续领取（计费）**。所以 app 的「待评分」列表 =
  **本浏览器领过的草稿**（sessionStorage `vibedollar_pend_`）+ 被锁时后端交还的那一份。
  agent 领了却没评的零星条目，在闸门触发前 app 看不到（但服务端 `sent` 计数与健康页的"待评分"列可见）。
  要彻底解决需服务端加"只读列出 pending"的工具 → 记 §11「待议」。

---

## 5. 新 UI 结构（v2：新增「待评分」tab）

```
左栏（aside.app-side）
 删 #sideEng（评分引擎卡）、删 #sideQueue（自动线索抓取卡）
 留 #sideAuth / #sideMain(#sideEyebrow #sideStats #subList #sideHealth #sideActions)
 新增「接入引导」卡（D3）：装 skill + 复制 MCP 配置 + 复制 key

主区（main.app-main）
 #view-wb 工作台
   #wbHead        产品身份 + 库存 + 状态（去「引擎状态」）
   ✂ #engProg / #engLog（管道进度、引擎日志）—— 删
   #wbTabs（5 tab）
     ├ 待评分 pending   ★新增：pending 清单 + 「领取一批」按钮 + 每条 相关/无关 → 批量提交
     ├ 相关线索         数据 UI（强化 score/reason）
     ├ 回收             数据 UI + 恢复重评
     ├ 词表 / Sub       人工调整（删「↻ 立即优化」）
     └ 供需             人工调整（删「↻ AI 重生成」）
 #view-health 订阅健康（+ 待评分条数 / 最老剩余天数）
抽屉 #drawer：线索详情（正文全文 + 判定按钮 + 标记动作）
```

**「待评分」tab 的交互（建议两段式，避免误判不可撤回）**：
① 人逐条点「相关 / 无关」（可选填理由）→ 只做**本地标记**（该条高亮）；
② 底部「提交 N 条判定」→ 一次 `vibe_submit_score`（按节流批量）。
未提交的标记在切换订阅/刷新后**不丢**（沿用现有 sessionStorage 缓存思路），这样人评一半也能走。

**DOM 增删清单**：删 `#sideEng` `#sideQueue` `#engProg` `#engLog` `#kwmgr-opt` `#sdRegen`；
改 `#wbHead` 渲染（去引擎分支）、`#wbTabs` 增 pending；
增 接入引导卡、待评分面板、抽屉判定/标记区。
**CSS**：`page-app.css` 删 `.side-eng*`(9) `.side-queue*`(7) `.eng-prog` `.eng-log` `.eng-bar*`；
**留** `.eng-sd*` `.eng-hint`（供需表单样式）；新增待评分/引导卡样式。

---

## 6. 接口契约（v2）

| 工具 | 类型 | app 端用途 | 计费 |
|---|---|---|---|
| `vibe_leads` | 写 | **人工领取**（手动，二次确认）；被锁时取回 pending | **领取即计费** |
| `vibe_submit_score` | 写 | **人工判定回传**（相关 60 / 无关 1，可选 reason） | 免费 |
| `vibe_list_subs` / `vibe_delivered` / `vibe_get_delivered` / `vibe_rejected` / `vibe_rejected_body` | 只读 | 数据 UI | 免费 |
| `vibe_keywords` / `vibe_subs` / `vibe_sub_health` / `vibe_opt_log` / `vibe_balance` | 只读 | 数据 UI | 免费 |
| `vibe_sd_update` / `vibe_keyword_add` / `_batch` / `_remove` | 写 | 人工调整口径 | 免费 |
| `vibe_mark_leads` / `vibe_recover_lead` | 写 | 结果标记 / 退回重评 | 免费 |
| `vibe_subscribe` / `vibe_unsubscribe` | 写 | 订阅生命周期 | 见计费规格 |
| ~~引擎配置类~~ | — | **不再有**（app 不持 LLM key） | — |
| `vibe_export_leads` | 只读 | 可选：导出入口 | 免费 |
| `vibe_score_discuss` | — | 不接入（服务端参考分已停用） | 免费 |

> 服务端工具面 32 个（`vibedollar_v2/mcp_server.py`），**app 用到的全都在，无需新增**。

---

## 7. 三项裁决的落地明细

### D1 ✅ 保留「手动领取 + 手动评分」—— 见 §2B、§4、§5
- 判定映射：**相关 → `verdict:"relevant"`, `score:60`；无关 → `verdict:"irrelevant"`, `score:1`**。
- 理由字段：人工可选（agent 通常必填）；不填时后端 `reason=''` → 词表 `invalid_sample` 的仲裁依据会弱一些，
  建议在人评界面上给一句"建议写一句理由（会进词表质量信号）"。
- **必须配套**：跨端协同（§4）的四条端侧策略、二次确认、pending 可见性。

### D2 ✅ 左栏「评分引擎」配置区整块移除
- 删 DOM + 删 `engLoadCfg/engSaveCfg/renderSideEng/toggleSideEng/engBind` 中的配置部分。
- **清 key**：加载时 `localStorage.removeItem('vibedollar_eng_cfg')` + `sessionStorage.removeItem('vibedollar_eng_cfg')`
  （旧的会话迁移遗留）；文档记一笔。理由：功能没了，第三方 key 留在浏览器是纯风险。

### D3 ⚠️「只让用户装 skill」—— **差一步，不能只给 skill**
- **现状**：skill 已公开 —— `https://github.com/Big-Pi100/vibedollar-skill`
  （`SKILL.md` / `SKILL.zh-CN.md` / `README(.zh-CN)` / `references/mcp-config.md` / `scripts/`），
  且站点已经链接它：`site/index.html:95`（"Optional: install the vibedollar SKILL…"）、`site/about.html:96`、`site/llms.txt:57-58`。
- **为什么不够**：skill 是**指令集**，里面没有连接配置、更没有 key。`references/mcp-config.md` 要求用户自己写：
  ```json
  { "mcpServers": { "vibedollar": { "type": "http",
      "url": "https://mcp.vibedollar.net/mcp",
      "headers": { "Authorization": "Bearer <your-key>" } } } }
  ```
  真正需要三样，**三样都拿得到，但分散在三处**：
  1. **skill** → GitHub（`README` 的 Quick start 与 `references/mcp-config.md` 都写了端点与鉴权方式）；
  2. **MCP 端点** `https://mcp.vibedollar.net/mcp` → 站点 / skill 文档里都有；
  3. **带 key 的鉴权头** → **注册时 key 就发到用户邮箱**（`vibe_verify`，`mcp_server.py:560-569`：
     邮件正文已含 `配置方式: MCP 客户端请求头 Authorization: Bearer {api_key}`），
     且注册响应本身也返回 `api_key` 字段（`:572`）；忘了可用 `vibe_recover_key`（`:579`）→ `vibe_recover_verify`（`:618`）重发到邮箱。
- **关键点（更正）**：app **不是**唯一知道 key 的地方（邮件里有、注册响应里有）。
  app 接入引导的价值是**省事 + 不出错**：此刻用户已登录、key 在手，不用去翻邮件；
  而且邮件只给了 header 那一行，**各家客户端要的 `mcpServers` JSON 结构得自己拼**——引导卡直接生成好并一键复制：
  1. 一个下载/安装 skill 的按钮（跳 GitHub）+ "放进 agent 的 skills 目录"一句话；
  2. **一键复制填好 key 的 `mcpServers` 片段**（这是引导卡的主要价值：把分散的三样合成一份可直接粘贴的配置）；
  3. 复制 key 按钮（用户换机器/换客户端时用）+ 一句"key 也在你的注册邮件里，忘了可 `vibe_recover_key` 重发"；
  4. 一句"连上后先 `vibe_balance` 确认"。
- 不需要在站点另做 zip 托管（GitHub 已有）。

---

## 8. 清理与迁移

### 8.1 存储键

| 键 | 介质 | 处置 |
|---|---|---|
| `vibedollar_eng_cfg` | localStorage / sessionStorage | **主动删除**（D2） |
| `vibedollar_q_mutex` | localStorage | 删写入逻辑（纯 LLM 队列遗留） |
| `vibedollar_orch_<subId>` | localStorage | 删写入逻辑（编排遗留） |
| `vibedollar_wbc_<apiKey>` | sessionStorage | **保留**（工作台缓存）；新增"未提交判定"的持久位 |
| `vibedollar_app_dash` | sessionStorage | 保留 |
| `vibedollar_api_key` | sessionStorage | 保留（会话级） |

### 8.2 i18n（`app-texts.js` 229 行，zh/en 必须同步）
- 退役：`q.*`(14) 全删；`orch.*`(22) 全删；`eng.*`(43) **只删引擎配置类**，
  **留** `eng.supplyLbl/demandLbl/frictionLbl/painLbl`、`eng.sdSaveBtn`、`sd.*`；
  `eng.hint` **重写**（改成"这四段是你与 agent 共用的判定口径"）。
- 新增：待评分 tab（领取确认 / 将消耗额度 / 7 天过期提示 / 已由另一端处理 / 提交结果）、接入引导三件套。

### 8.3 文档标注（现在自相矛盾的四处 + skill）

| 文档 | 位置 | 动作 |
|---|---|---|
| `docs/backend-data-service-architecture.md` | §0 三类消费方、§1 原则 2、§4「前端编排器 Phase 1 已完成」、§7 P1 | 标注「已被 2026-09-11 决策取代：Web 端不承担 agent 循环，改为数据 UI + 人工判定」 |
| `docs/frontend-agent-refactor-design-20260907.md` | §0「前端化 — 浏览器 Agent 循环内核」、§8 | 同上 |
| `docs/archive/202609/account-scoring-queue-design-20260906.md` | 全文 | 标注「已废弃：LLM 队列移除；领取/回传保留为人工判定」 |
| `docs/frontend-workbench-refresh-design-20260906.md` | 缓存设计 | 标注「缓存保留；与评分管道耦合部分作废」 |
| `publish/vibedollar-skill/SKILL*.md` + `README*.md` | 工具/叙事/门面 | ✅ **已完成（2026-09-11）**：中英双语各补 —— `SKILL*.md` 两处（① 评分规则表新增「**Web 端是同一契约上的对等方**」：人评分值带 60/1 可辨识、**谁先领谁判**、`该候选已评分处理过` → 跳过该 id 不重试、`尚未领取`/`已过期` 的含义与代价；② 「待处理候选」补充「**pending 清单是共享的**」）；`README*.md` 一处（推荐流程的规则表补「**可能有人在与你的 agent 并行判定**」，含 60/1、谁先领谁判、跳过已评分、pending 共享）。子模块提交 `d6198c4` + `39ca08a` 已推 `origin/main`（公开仓库，raw 内容已独立复核）。 |

---

## 9. 分步实施（每步独立可部署 + 回滚）

| Step | 内容 | 可验证结果 |
|---|---|---|
| **S1** | 删 LLM 链（`engFetch/engChatText/engCallLLM/engHandleResp/…`）+ 左栏引擎卡 + 队列的 LLM 部分 + 编排器 + 两个 AI 按钮 + 进度/日志 | 页面无 JS 异常；CSP 0 违规；快照 diff 只掉这些块 |
| **S2** | 「待评分」tab：pending 渲染（含 locked 分支）+ 手动领取（二次确认）+ 相关/无关标记 + 批量提交 + 冲突静默容错 + 未提交标记持久化 | 手动评一条：`lead_pool` 状态 new→sent→delivered/rejected，`scoring_feedback` 落一条 60/1 |
| **S3** | 存储键清理 + i18n 退役/新增 | 控制台无残留键；中英文案无缺 |
| **S4** | 数据 UI 强化：抽屉展示 score/reason + 标记动作；健康页加 pending/剩余天数 | 抽屉能看到判定并操作 |
| **S5** | 接入引导卡（D3：skill 链接 + 复制带 key 的 `mcpServers` + 复制 key） | 复制内容粘到 agent 配置即可连通 |
| **S6** | 文档标注（8.3）+ `functional_check.js` 改成数据 UI/人工判定用例 | 全套验证过 |

> 顺序理由：S1 是减法（做完 app 端已是合法形态）；S2 是新核心能力；S3-S6 可各自独立回滚。

---

## 10. 验证方案

1. **静态**：`python scripts/check_asset_versions.py`（改 JS/CSS 必须 bump `?v=`）、`python scripts/csp_audit.py`。
2. **快照对比**：基线已在 `scripts/site-verify/before_appedit_20260911.json`（6 页 / 889 元素 / 0 CSP 违规）→
   部署后 `style_snapshot.js` + `style_diff.js`，期望只有本次故意改动的元素有差异。
3. **浏览器**：`csp_browser_check.js`（0 违规 / 0 异常）。
4. **功能**（改造后用例）：登录 → 左栏无引擎卡/无队列卡、有接入引导；「待评分」可领取（走二次确认）；
   标注两条（相关/无关）→ 提交 → 两条分别出现在「相关线索」/「回收」。
5. **协同回归**：①外层用 MCP 先把某条评掉，app 再提交同一条 → 静默归入"已被另一端处理"且不报错；
   ②pending 达 50 时 app 领取应显示"待评分清单"而非失败（可用测试账号小批模拟）。
6. **部署**：`scripts/deploy_site.sh`（备份 → scp → 双向 md5 → public smoke 4× 重试）。

---

## 11. 风险 / 不做 / 待议

**风险**
1. **领取即计费 + 7 天过期**：人工领取最容易出事故的地方（领了没评 = 钱花了、货过期）→ 二次确认 + pending 常驻可见 + 剩余天数。
2. **人评与 agent 评混用**：靠服务端闸门保证不重复；但**额度会被两端一起消耗**，需在引导里写明。
3. **60/1 是约定不是字段**：将来若 LLM 也给出 60 分，就分不清来源 → 需要 `source` 字段（待议）。
4. **两种判定者的标准漂移**：人的标准与 agent 判据可能不一致 → 都通过 `vibe_sd_update` 口径约束；
   若要度量差异需要额外字段（待议）。
5. **资产/文案纪律**：改 `app.js`/`page-app.css` 必须 bump `?v=`，否则 CF 缓存让"改了"像"没改"（今天已踩两次）。

**不做**
1. 在线状态/锁租约（服务端要知道谁在线）——收益低。
2. 人工直接改判 `delivered`（需新增服务端工具）。
3. 让 app 存用户 LLM key（D2）。
4. 服务端 / MCP 工具面改动（本次为零）。

**待议（要服务端配合才做）**
1. `scoring_feedback` 加 `source`（human/agent）→ 可审计的"人评占比"、判定质量对比。
2. `delivered` 的人工回退/改判工具。
3. 人工评分的配额显示（"本月人评 N 条 / agent 评 M 条"）。
4. 只读列出 pending 的工具（`vibe_leads` 的 locked 分支只覆盖 ≥50 条的情形，见 §4.5）。

---

## 12. 实施记录（2026-09-11，已完成并部署）

**两项 UI 决策（你当日确认）**：① 工作台 tab 从 4 个变 **5 个**（`待评分 / 相关线索 / 回收 / 词表·Sub / 供需`）；
② 「待评分」采用**两段式**：先逐条点「相关/无关」做**本地标记**（可改、可撤销），再底部一次「提交 N 条判定」；
未提交的标记在切订阅/刷新后不丢（sessionStorage `vibedollar_pend_<key>`，登出即清）。

| Step | 内容 | 状态 |
|---|---|---|
| S1 | 删浏览器 LLM 链 + 引擎卡 + 队列的 LLM 部分 + 编排器 + 两个 AI 按钮 + 进度/日志 | ✅ `app.js` 3147 → 1867 行；`page-app.css` −32 行；`app.html` 删 `#sideEng/#sideQueue/#engProg/#engLog/#kwmgr-opt/#sdRegen` |
| S2 | 「待评分」tab：本地草稿 + 手动领取（二次确认给额度与 7 天期限）+ 两段式判定 + 批量提交 + 冲突静默容错 + locked 分支当作待办清单 | ✅ 新增 `pend*` 模块（约 330 行） |
| S3 | 存储键清理 + i18n 退役/新增 | ✅ 主动清 `vibedollar_eng_cfg`(local+session) / `vibedollar_q_mutex` / `vibedollar_orch_*`；`app-texts.js` 230 → 205 行（删 eng 配置类 40+ / q 14 / orch 22；新增 pend 24 / on 9 / sd 2 / health.pending / wb.tabPending / sub.createdNext），中英同步 |
| S4 | 数据 UI 强化 | ✅ **抽屉的 score/reason 与 valid/contacted/invalid 标记本来就已实现**（无需改动）；健康页新增「待评分」列（`sent` + 最老批次剩余天数，≤2 天标红） |
| S5 | 接入引导卡 | ✅ 左栏新卡：skill 链接 + **填好 key 的 `mcpServers` 片段** + 复制配置/复制 key（clipboard 失败回退 textarea，class 移出视口，无内联样式） |
| S6 | 文档标注 + 回归用例 | ✅ 4 份旧文档加"已被取代"标注；`functional_check.js` 改为数据 UI/人工判定用例（**绝不点「领取一批」**，回归不花额度） |

**验证证据**
- 静态：`check_asset_versions.py` 通过（`page-app.css`→`20260911g`、`app-texts.js`→`20260911b`、`app.js`→`20260911j`；
  `app.html` 里 `app.js` 引用的旧版本号 `20260911d/e/f` 历史遗留也已对齐）；`csp_audit.py` 0 内联
  （`csp_audit.py` 的"自定义 endpoint"提示同步更新 —— 引擎配置区已不存在）。
- 本地 smoke（`python -m http.server` + headless Chrome）：0 异常 / 0 违规 / i18n 26/26 填充 / 7 个脚本全加载。
- 部署：站点 tar 备份 `site.bak_20260911_172447.tar.gz` → 逐文件 scp → **双端 md5 一致**（4 文件）→ 公网冒烟 200 且新版本号生效。
- 快照对比：**首页/pricing/account/upgrade-success/blog 逐元素完全一致**；app 页 196 → 170 元素
  （删掉的正是引擎卡/队列卡/进度日志），差异点 `#sideEng → #onboardCard` 与侧栏高度 347.6px → 335.8px，均为预期。
- CSP 浏览器检查：6 页 0 违规 0 异常，i18n 各页 100% 填充。
- **未做（需要你的 key 或你亲自点）**：带真实 key 的登录态用例（打开订阅落在「待评分」、五 tab 切换、接入引导内含 key 的配置片段）
  以及**真实领取+判定一次**（领取即计费，涉及花额度 → 留给你，或你给一个测试 key 文件路径我来跑只读部分）。
  本地没有 `~/.credentials/vibedollar_api_key.txt`，`functional_check.js` 的 keyed 分支未执行。

### 12.1 事故与修复：部署后 app 页布局错乱（右侧栏掉到左侧栏下方）

**现象**：部署后你看到 app 页右栏排到左栏下面。

**根因（我的操作失误）**：为 bump `?v=`，我用 PowerShell 做了
`(Get-Content site\app.html -Raw) -replace … | Set-Content -Encoding UTF8` 的往返读写。
PowerShell 5.1 的 `Get-Content` 默认按 **ANSI/GBK** 解码 UTF-8 → 全文中文变乱码；
更要命的是 `placeholder="vibe_…"` 里的 `…`（UTF-8 `E2 80 A6`）在 GBK 解码时**把收尾引号 `0x22` 当作尾字节吞掉**，
属性因此没有闭合 → 紧随其后的 `<div class="row">` 等结构被解析错位 → `<main>` 掉出 `.app-wrap` 网格
→ 右栏排到左栏下方。证据：`<div>`/`</div>` 计数 61/59 失衡（旧文件 69/69）；浏览器解析出
`#view-subs` 被抬到 `body` 级、`#wb` 嵌进 `#view-subs`。

**影响面**：只有 `site/app.html`（其他文件 0 乱码；`app.js`/`app-texts.js`/`page-app.css` 均未受影响）。
当时的静态审计（资产版本、CSP 内联扫描）与快照对比**都没抓到**这个结构错误 —— 前者不看结构，
后者的元素序列按 DOM 顺序比对、嵌套错位不改变顺序，只有 `#sideEng → #onboardCard` 一处被报出来。

**修复**：`git show HEAD~1:site/app.html` 取回干净版本 → 用 edit 工具重新施加全部改动 →
校验 `乱码=0`、`<div>=</div>=61`、本地 headless 解析出的 DOM 结构正确 → 重新部署
（备份 `site.bak_20260911_175638.tar.gz`，双端 md5 `67993721…` 一致）。

**复核**：线上 DOM = `div.app-wrap > (aside.app-side | main#appMain)`，`main` 内含四个 view，
`footer/#overlay/#drawer` 回到 `body` 级；1280/1400px 左右并排（同一 top=83，left=40 / 362），
1000px 仍并排（300+638），≤900px 才按既定媒体查询单列；app 页 0 CSP 违规 / 0 JS 异常 / i18n 26/26。

**教训（已写进操作习惯）**：
1. **永远不要用 PowerShell 文本 cmdlet 往返读写 UTF-8 文件** —— `Get-Content -Raw` 默认 ANSI 解码、
   `Set-Content -Encoding UTF8` 还会加 BOM，两者都会毁文件。改文件只用 edit 工具或 Python 按 `bytes` 读写。
2. 改 HTML 后除了静态审计，**必须验 `<div>`/`</div>` 配平与浏览器内真实 DOM 结构** ——
   静态扫描和元素序列快照都看不见嵌套错位。

---

## 13. v2.2 增补：pending 跨端模型（agent 优先 + 人工为准）

> 你 2026-09-11 的定调：**agent 端优先；app 端领了没评的仍留在 agent 的待领池；app 端评了的才算已评；
> 两端重复时以 app 端（人）为准**。以下是落地规格。**服务端口径已定（§13.4：首领即计费、web-pending 不过期）。**
> 配套的 `lead_pool` 正文策略（`new` 不存正文）见 `docs/sub-catalog-capacity-pull-plan-20260911.md` §2.4.1 ——
> 两者同批实施更省事（同一张表的迁移）。

### 13.1 现状为什么会互相卡住

- 闸门 `PENDING_LOCK=50` 统计的是 `lead_pool WHERE sub_id=? AND api_key=? AND status='sent'` —— **不分领取端**，
  所以 app 领了不评会同时压制 agent（<50 时把下一批上限压到 `50-pending`，≥50 直接锁死）。
- 领取是 `new→sent` 的原子 UPDATE，`claimed_by` 不存在 → **agent 领不回 app 领过的条目**（只能拿 pending 清单"替人评"）。
- 计费在每个 `new→sent` 上发生 → 若不改，agent 接手会**二次计费**。

### 13.2 目标语义（映射你的四句话）

| 你的要求 | 实现 |
|---|---|
| agent 优先、不被 app 拖住 | 闸门只统计 **`claimed_by='agent'`** 的 `sent`；web-pending 不计入 |
| app 没评的留在待领池 | 领取条件放宽为 `status='new' OR (status='sent' AND claimed_by='web')` → agent 可领回 |
| app 评了的才算已评 | 人提交判定走既有 `vibe_submit_score`，写 `delivered/rejected`（同路径） |
| 重复时以 app 为准 | `vibe_submit_score(override=true)`：允许人工覆盖 agent 已判条目；`scoring_feedback` 记两条（agent + 人）便于审计 |

### 13.3 服务端改动清单

| # | 改动 | 位置 |
|---|---|---|
| 1 | `lead_pool` 加 `claimed_by TEXT`（agent/web）+ `first_claimed_at TEXT`（首领标记，计费依据） | `mcp_server.py._init_db` 用现有 `_migrate_add_column` |
| 2 | 领取原子 UPDATE 谓词放宽 + `RETURNING ... first_claimed_at` | `vibe_leads`（`:1233-1244`） |
| 3 | **计费只算首领**：`leads_used = count(first_claimed_at IS NULL)`；月额度/日上限同口径 | `vibe_leads` + `plan_claim` 调用处 |
| 4 | 闸门 `pending_n` 只数 `claimed_by='agent'` | `vibe_leads`（`:1151-1153`） |
| 5 | `vibe_submit_score(override=False)`：`override=true` 时接受 `delivered/rejected` 条目并改写（含 `delivered_log` 增删与额度回正） | `vibe_submit_score`（`:1407-1533`） |
| 6 | （可选）`vibe_pending(subscription_id)` 只读：两端 pending 清单（解决 §4.5 的可见性缺口） | 新工具 |
| 7 | web-pending **不过期**（agent-pending 仍 7 天过期）；web-pending 计数上限（建议 100/sub） | `word_optimizer.consume_feedback` 过期分支 + `vibe_leads` 入口校验 |

### 13.4 两个口径（2026-09-11 已定）

1. **app 领取是否计费？→ 首领即计费**：同一账号**首次领取**该条目时计费（无论 web 还是 agent 先领），
   另一端再领**免费**。实现：`lead_pool.first_claimed_at` 为 NULL 才计入 `leads_used` 与日/月额度；
   这也与既有计费口径（"计费单位 = 账号当月首次领取的候选条目数"）一致。
2. **web-pending 是否 7 天过期？→ 不过期**：它随时可被 agent 领走、人也能回头判，不存在"烂在手里"；
   只有 **agent-pending** 仍按原规则 7 天过期（`SENT_EXPIRE_DAYS`）。
   另给 web-pending 一个计数上限（建议 **100/sub**）兜底，防止人在 app 里无限领。

### 13.5 app 端配套

- 单次手动领取上限 **5 条**；本地有未提交判定时**禁止再领**（客户端闸门）；
- 「待评分」常驻显示：本页已领 N 条 / 剩余 X 天 / **后端待评 M 条（含 agent 的）**；
- 提交判定恒带 `override=true`；冲突（另一端已判）按 §4.2 静默归入"已被另一端处理"；
- 建订阅后的三步清单：① 加词表 ② **定 sub 搜索面**（见 §14）③ 看 `last_run_at` 确认开始匹配。

### 13.6 测试清单

首领计费（web 先领 → agent 再领不重复扣）· 闸门不含 web-pending（web 领 50 条后 agent 仍可领）·
agent 领回 web-pending（状态与 `claimed_by` 迁移正确）· 人工覆盖 relevant→irrelevant（`delivered_log` 删除 + 额度回正）·
反向覆盖 · 双端并发同一条目（先提交者生效、后者按规则处理）· 回归：现有 creem/pay/计费用例全过。

---

### 13.7 实施记录（2026-09-11 完成并部署）

**服务端（`vibedollar_v2/mcp_server.py` + `pipeline/word_optimizer.py`）**

| # | 落地 | 与 §13.3 的差异 |
|---|---|---|
| 1 | `lead_pool.claimed_by` / `first_claimed_at` 均 `TEXT DEFAULT ''`；迁移用 `_migrate_add_column` + 一次性回填 | **用 `''` 而非 NULL** —— PG/SQLite 桥与既有 SQL（`COALESCE`）一致，免 NULL 三值逻辑踩坑 |
| 2 | 回填口径：`first_claimed_at = COALESCE(sent_at, delivered_at, created_at)`（`status<>'new'` 的 19,865 行）；`claimed_by='agent'`（存量 `sent` 103 行） | 生产实测：`blank_fca` 只剩 `status='new'` 的 291,387 行 —— **零重复计费** |
| 3 | 计费只算首领：CTE 先取旧值 `fca0`（`RETURNING` 只能看新值），`n_bill = Σ(first_claimed_at 原为空)`；`n_takeover = len(leads) - n_bill` | 响应新增 `billing.billable_items` / `takeover_items`，领取端能看见"本次几条是首领、几条是领回" |
| 4 | 闸门 `pending_n` 只数 `claimed_by='agent'` | 同 |
| 5 | `vibe_submit_score(scores, override=False)`：`override=true` 时受理 `sent/delivered/rejected`；判定**翻转**时改写状态并处理交付账（relevant→irrelevant **删** `delivered_log` 行 → 月额度自动回正；反向补写）；响应 `overridden` | 重复同一判定 `override=true` 也受理但 `overridden=0`（幂等重放不虚报）；`expired` **不复活**（终态），app 收到后静默出队并提示 |
| 6 | `WEB_PENDING_CAP=100` | **不做成"超限报错"**：`source='web'` 时若本端有未判条目 → **原样回吐**（不放新货、不计费），判完再领才发下一批。跨设备/清缓存也能找回；待判自然被限制在一批内，`CAP` 只是回吐列表上限 |
| 7 | 额度/钱包不足不再直接拒绝：`only_web` 路径只领回 `claimed_by='web'` 的条目（**免费**，首领已计费） | §13.3 未写；没有它，免费档额度用尽后 web 未判条目会**永久卡住**（人判不了、agent 领不回） |
| 8 | `word_optimizer.consume_feedback` 过期分支加 `AND COALESCE(claimed_by,'') != 'web'`（列不存在时退化原行为） | 同 |
| 9 | `vibe_recover_lead` 恢复 `rejected` 时补归属：空 `claimed_by` → `'agent'`（`'web'` 保持） | §13.3 未列 —— 不补的话，改造前的存量 `rejected` 恢复后会**逃过 agent 闸门**（闸门只数 agent） |

**app 端（`site/js/app.js` / `app-texts.js` / `app.html`）**：`vibe_leads` 恒带 `source:'web'`；
`vibe_submit_score` 恒带 `override:true`；`已过期` 错误按终态出队（新 key `pend.doneGone`，避免死循环重试）。
资产版本 `app.js?v=20260911n` / `app-texts.js?v=20260911d`。

**与 C5 的衔接（同日实施）**：`new` 行不再存正文，`vibe_leads` 领取时从 `post_store`/
`comment_store` 附着正文；取不到正文的候选不交付（`status='closed'`、不计费，响应带
`skipped_no_body`）—— 详见 `docs/sub-catalog-capacity-pull-plan-20260911.md` §4.1。
app 侧无需改动（仍读返回的 `body`）。

**验收证据**

1. `tests/test_pending_model.py`（PG 集成，临时库 `vibedollar_test`，库名不含 "test" 直接拒绝运行）
   —— **53/53 PASS**（§13 40 项 + C5 13 项），覆盖 §13.6 全部条目 + 恢复归属 + C5 正文策略：T1 首领计费 / T2 web 领取与 agent 免费领回 /
   T3 60 条 web 待判不锁 agent / T4 免费档额度用尽仍能领回 / T5 override 双向翻转与交付账回滚（含无 override 仍拒绝、
   幂等重放、`expired` 不复活、未领取不受理）/ T6 web 不过期 + agent 7 天过期 / T7 恢复补归属 /
   T8 领取时附着正文 / T9 池中无正文则不交付·不计费·清出池 / T10 单订阅上限与 30 天清理。
   运行方式（服务器）：`VIBEDOLLAR_PG_DSN=...vibedollar_test cd /opt/vibedollar/_stg && \
   /opt/vibedollar/venv/bin/python tests/test_pending_model.py`。
2. 生产迁移实测：`ALTER TABLE` ×2 + `UPDATE 19865` + `UPDATE 103`，`lock_timeout` 5s 首次被在线查询打断 →
   改 30s 重跑成功（教训见容量规划 §5.0）。
3. 重启后公面核验：`tools/list` **32 个工具**、`vibe_search_probe` 已下架、`vibe_leads.source`（默认 `agent`）、
   `vibe_submit_score.override`（默认 `false`）均在 schema 中；未鉴权调用返回鉴权错误而非参数错误。
4. app UI 回归（`scripts/site-verify/app_ui_check.js`，打桩 McpClient，跑**线上**资源）：
   free / pro 两档各 **15/15 PASS**，无 JS 异常。

**残留 / 待议**

- 同一秒内两端并发领取同一条目，理论上可能双计（首领会话窗口内 `first_claimed_at` 竞态）；概率极低，代码注释已标注。
  **→ 2026-09-11 复核更正：不存在**。`vibe_leads` 开头的 `UPDATE api_keys` 行锁把同账号领取串行化，
  第二个事务只会在首个 commit 后才跑 CTE，看到的是 `status='sent'`（详见 §13.8-A）。
- `expired` 是否允许人工复判（`override`）—— 当前**不允许**（终态，避免陈旧条目回流交付）。若要允许，一行谓词即可放开。
- §13.3 #6 的只读 `vibe_pending` 未做：web 端靠 `vibe_leads(source='web')` 回吐即可自愈，agent 端锁定分支已返回 pending；等有真实跨端需求再加。

---

### 13.8 边缘场景复核（2026-09-11，含 4 项修复）

按状态机把「谁在什么时候写这张表的哪些列」重走一遍，结论分三类。

**A. 复核后确认没问题（有证据）**

| 场景 | 结论与证据 |
|---|---|
| 同一秒两端并发领同一条目 → 双计费？ | **不会**。`vibe_leads` 开头 `UPDATE api_keys SET last_active_at` 取**同账号行锁**并持到 commit → 同账号领取/评分串行化；后续事务在锁释放后才跑 CTE，看到的是已提交的 `status='sent'`。§13.7 里写的"理论双计"残余风险实际不存在（原文已更正） |
| 并发 override 写同一行 | 同上被 `api_keys` 行锁串行化 → `delivered_log` 增删不会交错（该锁是 R19 引入的，删它就会打开这个竞态，注释里已标） |
| 多标签页/多设备 web 待判 | app 草稿在 `sessionStorage`（**按标签页**），换标签即丢 —— 但服务端 `source='web'` 会**原样回吐**未判条目，所以能自愈；`pendMerge` 按 `id` 去重，重复回吐不会出现双行 |
| 人工判 agent 已判条目 / agent 判人工已判条目 | 前者走 `override`（人胜）；后者（不带 override）被拒并提示"已评分处理过"，app 正则匹配后静默出队（不重试、不算失败） |
| `expired` / 未领取 / `closed` 的评分请求 | 三者分别给"已过期""尚未领取""已清理"三种明确文案（`closed` 是本次补的，见 C-3） |

**B. 发现并已修的 4 个问题**

1. **`lead_pool ↔ delivered_log` 关联失去索引（C5 url_hash 改造引入的回归）** —— 三处关联
   （`vibe_delivered` 列表、`vibe_keywords` 词级统计、`metrics.get_delivered_detail`）原先按
   `lp.url = dl.url`，url 索引换成 hash 后全部退化成 `lead_pool` 全表扫描。
   **修**：`delivered_log` 加 `url_hash` 冗余列（865 行回填）+ 三处关联改走 `(sub_id, url_hash)`。
   生产 EXPLAIN 实测（`vibe_keywords` 那条）：修复前 `Parallel Seq Scan on lead_pool`
   **48.8 ms / 7,365 buffers** → 修复后 `Nested Loop + Index Scan using uq_lead_pool_sub_urlhash`
   **1.2 ms / 495 buffers（约 40×）**。
2. **C5 跳过行被启动回填重新标首领** —— C5 把取不到正文的候选写成 `status='closed'` 并清空
   `first_claimed_at`（不计费），但 `_init_db` 的回填谓词是 `status <> 'new'`，**每次重启都会用
   `delivered_at` 把它填回来**，破坏"`first_claimed_at` ⇒ 已计费"不变式（生产 105 个 `closed`
   行实测全被填上）。**修**：回填谓词改 `status NOT IN ('new','closed')`，并加测试 T12.2
   （重跑迁移后仍为空）。
3. **`closed` 行的评分提示误导** —— 原先落到兜底分支提示"尚未领取该候选"（会被当成没领过而反复重试）。
   **修**：新增分支给出"该候选已清理（领取时语料池中已无正文，未交付未计费）— 无法评分"。
4. **C5 跳过行改「删行」（owner 2026-09-11 定调）** —— 原先写 `status='closed'`，而 `closed` 会让该 URL
   因唯一键 `(sub_id,url_hash)` **永久作废**：即使这篇帖后来又被拉回 `post_store`，这个订阅也再拿不到它。
   改为**删行**：只有当帖重新进池（= 真有正文）才会被重新匹配 → 天然自愈；也不会 churn（匹配只发生在
   `post_store` 的 FTS 上，没进池就不会被重插）。防御性保留一个分支：**从未计费**的行（本次首领）才删，
   若该行此前已被另一端首领计费过（理论不可达 —— `sent` 行都带正文）则保留 `closed` 不抹计费痕迹。
   观测不变（响应仍报 `skipped_no_body`；`n_pooled`/命中数在入池时已写 `product_keywords`，与行是否存在无关）。

**C. 复核发现但**未改**的（需要你定口径）**

| # | 场景 | 现状与影响 | 可选项 |
|---|---|---|---|
| C-1 | **C5 跳过 = 永久丢该候选** | `closed` 行因唯一键 `(sub_id, url_hash)` 挡住重新入库：即使该帖后来又被拉回 `post_store`，这个订阅也再拿不到它（当前 ~2.3%） | ✅ **已按 owner 定调改：跳过时删行**（见 B-4）—— 删掉后只有当帖重新进池（= 真有正文）才会被重新匹配，天然自愈 |
| C-2 | **agent 领回后，人工待判变成 agent 待判 → 7 天会过期** | "web pending 不过期"的承诺在 takeover 后失效；人的本地草稿仍可判（`sent` 受理），但若人一直没判就会被 agent 侧规则清掉 | ✅ **定调：保持**（2026-09-11）。理由：闸门是唯一防停滞机制，若"人碰过的条目"永不失效，agent 接手的 50 条可**永久堵死**下一批；口径 = 归属转移即适用该端规则 |
| C-3 | **agent 闸门满（50）会挡住 web 领新货** | `fetch_n = min(fetch_n, PENDING_LOCK - pending_n)` 对两端都生效 → agent 有 50 条未评时，app 点领取返回 0 条，文案只有"暂无可领取的候选"（真实原因是闸门）；而**额度耗尽**的 `only_web` 分支却绕过闸门 —— 两处口径不一致 | ⏸ **暂不改**（owner 2026-09-11：本轮只做 C-1）。记录两个候选方案：②web 端彻底不受闸门约束（与"web pending 不计入闸门"对称，web 侧已有回吐优先+客户端禁领+配额三重约束）③仅改文案 |
| C-4 | **override 翻转的词反馈不对称** | relevant→irrelevant 会追加 `scoring_feedback(irrelevant)` → 该词 `avg_score -3`；再翻回 relevant **不会撤销**。不是纯展示问题：F2 对 `query_count≥3 且 avg_score≤-6` 的 auto 词**自动退役** → 被反复误判又反复纠正的词会被静默退役 | ⏸ **暂不改**；✅ **口径已定**：将来做时**只做 (a)**（`consume_feedback` 取数加 `JOIN lead_pool ... AND lp.status='rejected'`，2 行，覆盖"翻转发生在日更消费之前"的主路径），**不做 (b)** 补偿行（不为罕见路径引入新 verdict 类型与统计分叉） |
| C-5 | **老缓存 JS 领取不带 `source`** | 记成 agent-pending，短暂占用 agent 闸门（`?v=` 已改，窗口一次会话量级） | ⚠️ **原评"✅ 保持（可忽略）"已被推翻** —— 2026-09-12 实测：记错归属不只是占闸门，而是让这些条目**掉进人对面看不见的地方**（当时 app 只能取回 `claimed_by='web'` 的 pending）→ owner 报障"昨天领的帖子不显示"。已按 §13.9 修好（`peek` 只读通道） |
| C-6 | **单订阅上限 5,000 改变了"池存量"口径** | `assessment` / `vibe_sub_health` 的供给信号（`IN ('new','sent')` 计数）现在被 cap 截顶 → 可能误报 shortfall | ✅ 保持；并入 **C3/C4** 一起重做供给信号（改为"近 7 天新增 + 封顶标注"），现在单独改会与 C3 打架 |

> 存量 105 个 `closed` 行（C5 之前就存在、provenance 不明）我**没有动** —— 无从判断它们当年是否交付过，
> 按"宁缺勿猜"保留原值（不影响计费：closed 行不可再被领取）。

---

## 13.9 「昨天领取的帖子在 app 里不显示」——根因与修复（2026-09-12）

owner 报障：app 页面里昨天领的帖子没显示。**已在线上复现并修好**（`peek` 只读通道）。

### 13.9.1 复现（线上实测，只读取证：切订阅、抓 DOM/网络，不点「领取一批」）

用 CDP 打开 `https://vibedollar.net/app.html`（owner 账号 key），选中 sub 367：

```
修复前:  徽标「待评分 1」 | 「本页已领 0」 | ＋ 这里还没有待判定的候选
         点「领取一批」从已积累的候选里取一批来判…
网络调用: vibe_balance, vibe_list_subs, vibe_sub_list_update, vibe_delivered, vibe_rejected
         —— **没有一次 vibe_leads**（服务端那 1 条 pending 从没被请求过）
```

徽标（来自服务端 stats）说"有 1 条待评分"，列表却是空的 —— 自相矛盾的界面，正是 owner 看到的现象。

### 13.9.2 根因（两层，缺一不可）

**A. 前端：待评分清单从来不问服务端。**
`selectSub` 里注释写着"若本地为空再向后端要一次 pending（locked 分支不计费）"，但代码只有
`pendRestore(sid)` + `renderPendingPane()` —— **这句承诺没实现**（`app.js` 原 852 行）。
清单唯一来源是本标签页 `sessionStorage` 草稿（`pendPersist`/`pendRestore`），而 API key 也在
sessionStorage → **关标签/换设备/换浏览器 = 昨天领的帖子在 app 里消失**。
「刷新库存」也只 `loadSubs(true)` 刷 stats（原注释自认"清单本身来自本地草稿"）→ 刷新也刷不出来。

**B. 后端：唯一能取回 pending 的通道只认 `claimed_by='web'`。**
点「领取一批」→ `vibe_leads(source='web')` 才会返回 `pending`，而后端只回吐
`claimed_by='web'` 的行（§13 `WEB_PENDING_CAP` 那段）。线上实测：

```
全库 status='sent' 共 129 条 —— claimed_by 分布: agent 129 | web 0 （历史累计 web = 0）
owner 账号 (690861018@qq.com): sub366 5 条 (09-09 18:24), sub367 1 条 (09-11 00:24), 全是 agent
```

所以**app 那条路也取不回**：人点「领取一批」找不到 web pending，就会去领新货（真计费），
而旧的那 6 条仍旧不显示。与 §13 的承诺不符 —— 工具描述写"web 未评条目不过期（agent 可接手，
**人也可回头判**）"，`app.js` 的注释也写"已领取未评分（**可能由本端或 agent 领取**）— 交还给人工
就地评完"，但这两种能力都**没有实现**。

**为什么全是 agent 领的**：app 直到 2026-09-11 22:58 才带 `source:'web'`（§13.8 表里的 C-5 行
已记录"老缓存 JS 领取不带 source"）。owner 那 6 条领取发生在 09-09/09-11 00:24 → 全记成 agent。
> **勘误**：C-5 当时评为"✅ 保持（可忽略）—— 短暂占用 agent 闸门"。实测证明**低估了**：
> 记错归属不只是占闸门，而是让这些条目**掉进人对面看不见的地方**（B 层通道只认 web）。
> 已在本节修正结论。

### 13.9.3 修复：`peek` 只读通道 + app 主动拉取（owner 定调「上 peek 修复」）

**后端**（`vibedollar_v2/mcp_server.py::vibe_leads`）新增 `peek: bool = False`：

- `peek=true` → 返回该订阅**全部** `status='sent'` 的行（**含 agent 领的**，字段带
  `claimed_by` / `sent_at`），上限 `WEB_PENDING_CAP`；
- **严格只读**：不领取新货、不计费、不改归属、**不更新 `last_active_at`**
  （活跃语义是"最近 7 天有领取才触发优化"，看一眼不算领取）；
- 没有 pending → 返回空清单（**绝不顺手领一批**）；
- 工具面仍是 **32 个**（加参数不加工具），`source` 语义与计费路径完全不变。

顺带把原先内联的 pending 条目构造抽成 `_mk_pending_item()`（闸门找回通道与 peek 共用，防两处漂移）。

**前端**（`site/js/app.js` + `app-texts.js` + `app.html` 版本号 `20260912a`）：

- 新增 `pendFetchServer(sid)`：`peek:true` 拉一次服务端队列 → `pendMerge` 上屏（去重）；
- `selectSub`：本地草稿渲染后，若 `curStats.sent > 0` 就拉一次（没 pending 的订阅不发这个请求）；
- `pendRefresh()`：「刷新库存」现在真的刷新清单（原来是只刷 stats 的谎言）；
- 服务端拉回的条目用 `sent_at` 当领取时间 → 「⏳ 最老一批 N 天后过期」对 agent 领的条目也准；
- 行内新增 `agent 领的` 归属标签（i18n `pend.fromAgent`），人看得懂"这条不是我领的"；
- 拉回时复用既有文案 `pend.lockedMsg`（"已交还给你（可能是你的 agent 领的）"）。

### 13.9.4 验证

**测试**（`tests/test_pending_model.py` 新增 T14.1–T14.10，跑的是部署后代码）**74/74 PASS**：

```
T14.1 peek 一次看到两端领的待评分   T14.2 pending_by={agent:2, web:1}
T14.3 带正文与 sent_at              T14.4 不领取新货 (posts=0, status=pending)
T14.5 不计费                        T14.6 不改归属/不改状态
T14.7 不更新 last_active_at         T14.8 无 pending 时返回空 (不顺手领取)
T14.9 无 pending 时不动 new 行      T14.10 闸门满时 peek 照常可用
```

**线上复验**（同一 CDP 脚本，修后重跑）：

```
修复后:  徽标「待评分 1」|「本页已领 1」| ⏳ 最老一批 6 天后过期
         后端有 1 条已领取未判定 — 已交还给你（可能是你的 agent 领的）。判完这批即可继续领取。
         petsitting client management  tail  [agent 领的]  看原帖 ↗
         So Inappropriate, I Almost Laughed
         I have a long sit starting Sunday, 3 weeks of overnights. …
网络调用: … + vibe_leads {subscription_id:367, limit:100, source:"web", peek:true}
```

截图：`shots/app-pending-367.png`（修复前，空列表） / `shots/app-pending-367-after.png`（修复后，条目上屏）。

### 13.9.5 残留（口径未变，需知情）

1. **agent 领的 pending 仍是 7 天过期**（§13.8 C-2 定调不变：归属转移即适用该端规则）。
   owner 那 6 条的到期日：sub366 的 5 条 **2026-09-16**，sub367 的 1 条 **2026-09-18** ——
   现在能在 app 里看到并判掉，但过期后同样不再复活。
2. **本地草稿仍在 sessionStorage**：这已不是问题（服务端 pending 现在每次打开订阅都能拉回），
   故**没有**改 localStorage（少动一处）。
3. 「领取一批」仍是唯一计费动作，`peek` 不改变任何计费口径。

---

## 14. v2.2 增补：app 端 sub 搜索面管理（补齐自服务闭环）

> 你 2026-09-11 的要求：**给用户展示完整的 sub 清单 + 按介绍搜索**，以便精准定位 sub（与给 agent 的
> `vibe_sub_catalog` 同源）。数据侧容量与取货规划见 `docs/sub-catalog-capacity-pull-plan-20260911.md`。

### 14.1 为什么必须做（不然自服务用户永远零候选）

```python
# vibedollar_v2/pipeline/product_match.py:258-273
subs = [读 product_sub_list WHERE sub_id=?]
if not subs:
    return {"ok": True, "matched": 0, "pooled": 0,
            "note": "sub 清单空 — v2.2 sub 锚点: 先用 vibe_sub_catalog 看候选, vibe_sub_list_update 定清单后自动开始匹配"}
```

v2.2 起匹配**只在清单 sub 内**，服务端零自动补面。app 目前只能建订阅 + 管词表 → **app 建的订阅永远零候选**。
实测：全站 60 个活跃订阅里 **7 个 sub 清单为空**（就是这一批）。

### 14.2 接口现状与要补的

| 能力 | 现状 | 要补 |
|---|---|---|
| 按名称/简介搜索 | ✅ `catalog_search` 已 `display_name + public_description` 双字段 LIKE；**2026-09-11 C1 起 `vibe_sub_search` 对外提供 OR 并集检索** | — |
| 简介文本 | ✅ **C1 已修**：`catalog_search` 返回 `description`（`desc_short` 单行截断 300 字），`vibe_sub_catalog` B/C 透出、A 面回填 | — |
| 完整清单浏览 | ✅ **C1 已提供**：`vibe_sub_search(query, offset, limit, sort)` —— 全量 27,566 条分页，每条带 description/subscribers/posts_90d+volume_measured/stock/tier/delivered/listed | app 端接这个工具 |
| 真实体量 | ⚠️ `posts_90d` 全 -1；`num_posts` 是累计值（差 3 个数量级） | 回填 `posts_90d`（容量规划 C2）；回填前 UI 按 `volume_measured=false` 标注"体量未实测" |
| 取货状态 | ✅ `vibe_sub_list_update` 已返 `pull_state: queued/fetching/fetched` + `in_pool/needs_pull` | app 显示 + 进度百分比 |

### 14.3 app UI（放在「词表 / Sub」tab，词表区下方）

1. **当前搜索面**：已加清单（`vibe_sub_list_update(mode=list)`），每条显示 `in_pool`（库内可立即搜）/
   `needs_pull`（队列中，附 `n_posts/n_comments` 进度）/ `fetched`；支持单条移除。
2. **搜索框**：输入产品/领域词 → 结果卡（**简介 + 订阅数 + 帖量 + 是否在池 + 是否已加**）→ 勾选加入；
   排序按"名命中 > 活跃用户 > 订阅数"（服务端已做）。
3. **浏览完整目录**：分页浏览 27.5k sub（按订阅数/体量排序），支持按简介关键词过滤。
4. **阻断原因可见**：`sub 清单空` / `词表空` / `collecting_ok=false` / `arctic.limited` 直接显示在
   「待评分」空态与顶栏（服务端 `vibe_sub_health` 与 pipeline note 已返回，app 只是没展示）。

### 14.4 与容量规划的接口

- 加清单即入队取货（现有 `sub_pull_request` 全局串行队列）；**P0 全量体检后**，绝大多数 sub 会已在池 →
  用户加清单基本即时可搜，"精准定位 sub"的体验才成立。
- UI 需要按容量规划的实测数据展示**预计取货时间**（例如"约 9 分钟"或"已在池"）。

### 14.5 实施记录（2026-09-11，app 端已完成并部署）

**已落地**（`site/app.html` / `site/js/app.js` / `site/js/app-texts.js` / `site/css/page-app.css`）：

| 项 | 内容 |
|---|---|
| 搜索面区块 | 「词表 / Sub」tab 词表下方新增：**清单表**（每 sub 显示 库内可搜 / 排队中 / 取货中 / 已入库+条数 / 取货失败，附 ✕ 移除）+ **搜索框**（按名称或简介，`vibe_sub_search`）+ **结果表**（简介 / 订阅数 / 近 90 天帖（未实测显示 `?`）/ 在池状态 / 已被订阅引用 → ＋ 加入 / ✕ 移除，`vibe_sub_list_update`） |
| 阻断原因可见 | 「待评分」空态显示 **"搜索面为空 → 永远不会有候选"** 或 "词表为空"（`blockReason()`）；**惰性加载**：只在待评分列表为空且无缓存时才取一次搜索面（60s 缓存）—— 因为服务端额度有限（write 桶 free 15/60s，2026-09-2x ×3 前为 5），打开订阅的调用数必须省 |
| §13.5 领取闸门 | 单批 **5 条**（原 20）；**有未提交判定时禁止再领**并提示"先提交已标记的 N 条" |
| 建订阅文案 | 改成三步清单：① 加词表 ② 加 sub 搜索面（清单空永远不会匹配） ③ 看运行时间确认已开始匹配 |

**验证**
- 新增 `scripts/site-verify/app_ui_check.js`：**打桩 `window.McpClient`**（不需要真 key、不花额度、不碰生产），走真实登录流程后断言 —— **15/15 通过**：打开订阅默认落「待评分」· 搜索面为空时阻断原因可见 · 按简介搜索出 2 条（含简介与体量占位）· 加入后清单出现 1 条且确实调用 `mode='add'` · 移除后清空 · 领取后出现 1 条待判定 · **有未标记判定时禁止再领**（`vibe_leads` 调用数不变）· 提交判定发出 · **0 JS 异常**。
- 线上：双端 md5 一致 · CSP 0 违规 0 异常 · i18n **28/28**（新键含 `sf.title`/`sf.search`）· DOM 结构 `#kw-pane > #sfNote/#sfList/#sfQ/#sfResults` ✓ · 布局完好（`app-wrap > main#appMain`）。
- 过程中发现并修正：**客户端限流闸门**（free 档 `limit-1 = 4` 次/分钟）会被新增调用顶到 → 首次打开订阅要等满 60s（看起来像卡死）。改为惰性加载 + 只加 1 次调用。
- 另新增 `scripts/site-verify/find_unfilled_i18n.js`（定位 `data-i18n` 未填充的具体键 —— 比只看"27/28"这种计数有用）。

**未做**：服务端 §13 语义（`claimed_by` / `first_claimed_at` / 闸门只数 agent / `override`）—— 与容量规划的 **C5** 同批实施（同一张表迁移 + 钱路改动，独立验证与回滚）。
