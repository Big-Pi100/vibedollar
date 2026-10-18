# vibedollar MCP 服务用户指南

> 版本：v3.0 ｜ 更新：2026-09-10
> 面向：想用 vibedollar 数据做「需求发现 / 获客 / 市场验证 / 竞品信号」的 AI Agent 或开发者
> 核心价值：**在 Reddit 上找客户（find customers on Reddit）**——持续发现正在找解决方案的潜在客户
> 数据用途：目标客户访谈 / 前 100 位客户 / SEO-GEO 优化
> 权威口径：计费见 `docs/billing-spec-20260910.md`；工具面以 `vibedollar_v2/mcp_server.py` 为准（**33 个工具**）
>
> ⚠️ 本文件曾长期停留在 v1.5（2026-08-13）口径（`vibe_reddit` / `vibe_knowledge` / `$0.05/条` /
> "30 条/月 demo" / "Starter $39 800 条"）——与当前实现严重不符，v3.0 为按代码与计费规范重写。

---

## 一、产品简介

**vibedollar 帮你找到正在等你的客户。** 你描述自己的产品，服务端持续监控 Reddit，把匹配到的
**候选线索**（帖子与评论，含作者、完整正文、系统参考分、来源类型）积累到你的订阅下；你
（或你的 agent）用**自己的 LLM** 判断"这条的作者是不是你的潜在客户"，确认相关的线索进入交付列表，
点开即可触达。

**本服务只提供数据与状态，不做判定** —— 相关性判断与调优决策由你的 agent 完成（BYOK，自带 LLM key）。
远程托管、免部署，通过 MCP 协议接入。

> **数据源说明**：线索是**采集时刻公开可见的帖子**的记录。帖子之后可能被平台或作者删除，
> 但历史记录仍是有效的需求信号；作者是可通过 Reddit 私信或公开渠道触达的真实个人。
> 使用线索请遵守 Reddit 平台条款与适用法律（见 terms.html / privacy.html）。

### 什么时候用它

| 场景 | 用法 |
|------|------|
| 冷启动获客 | `vibe_subscribe` 描述产品 → 后台持续积累候选 → `vibe_leads` 领取 → 触达 |
| 验证产品点子 | 订阅后看积累的线索：有 N 条强需求信号 → 值得做 |
| 持续获客 | 订阅持续监控，定期领取 + 评分，相关的进交付列表 |
| 给投资人/团队证明 | 你评分确认过的交付线索 = 现成的"需求真实性"证据 |
| 内容 / SEO-GEO | 用客户自己的话写落地页 / FAQ / 内容（见 `references/use-cases.md`） |

---

## 二、快速开始

1. **连接服务**（远程托管，无需本地部署）：在 MCP 客户端添加端点
   `https://mcp.vibedollar.net/mcp`（FastMCP HTTP transport）
2. **注册获取 API key**（两步注册；注册即含 Free 档额度，无需先付费）：
   ```
   调用工具: vibe_register(email="you@example.com")                 # 发送 6 位邮箱验证码
   调用工具: vibe_verify(email="you@example.com", code="123456")    # 验证后返回 api_key
   ```
   > 验证码 10 分钟内有效；同一邮箱 60 秒后可重新调用 `vibe_register` 重发。
   > 验证成功后 api_key **同时通过邮件发送**。key 只展示一次，请妥善保存。
   > 丢了 key：`vibe_recover_key(email)` → `vibe_recover_verify(email, code)`（无需重新注册）。
3. **配置鉴权 Header**：把 key 配到 MCP 客户端请求头
   （`Authorization: Bearer <key>`；若客户端不允许自定义 Authorization，用 `Api-Key: <key>`）。
   之后调用**所有**数据工具都不需要再传 api_key 参数。
4. **查额度**：`vibe_balance()`（key 自动从请求头读取）→ 返回 `tier`、**两个钱包**
   （`wallets{usd,cny}` + `credit_usd`/`credit_cny`）、结算币种（`settlement_currency` /
   `settlement_currency_source`）与 `claim_quota{month_used, month_limit, currency, over_price_per_1k, daily_used, daily_cap, wallet, wallet_usd}`。
5. **网页自助**（可选）：`https://vibedollar.net/account.html` 可完成注册 / 验证 / 支付 / 充值全流程，
   无需配置 MCP。

### 标准使用流程（订阅 → 领取 → 评分 → 交付）

```
vibe_subscribe(product="<完整产品描述>")        # 创建订阅 → subscription_id
   ↓ 后台持续采集 + 匹配，候选自动积累（无需你操作）
vibe_list_subs()                                # 看订阅状态与待领取候选数
   ↓
vibe_leads(subscription_id, limit)              # 领取候选 —— 此时计费（见 §四）
   ↓ 你的 agent 用自己的 LLM 评分
vibe_submit_score(scores=[{id, verdict, reason}, ...])  # 一次传 N 条(<=100) = 1 次调用; 评分免费；relevant → 交付列表
   ↓
vibe_get_delivered(lead_id)                     # 取相关线索完整正文 → 触达
```

要点：

- **产品描述必须完整**（中文 ≥20 字 / 英文 ≥20 词，服务端强制）：名称 + 一句定位 + 目标用户
  （可附官网 URL）。过短描述（只有产品名）会被拒绝——只会生成泛词与低相关候选。
- **候选积累不是即时的**：订阅建立后后台持续搜索，首批候选通常需要一段时间（冷门领域更久）
  ——真实需求信号要等真实帖子出现，不是即时生成。
- **领取后必须全部评分**（`relevant` 或 `irrelevant` 都要回传），未评分的候选累积到 **50 条**
  时暂停领取（`source_status: locked` + `pending` 列表）；评分完成即解锁下一批。
  `locked` 是**正常流程**，不是故障。未评分超过 **7 天**的候选会自动过期释放。
- **评分不可逆**：提交前先判断；判错可用 `vibe_recover_lead(lead_ids)` 从回收池恢复重评（不重复计费）。
- **候选的 `score` 是系统参考分**，仅供你参考，以你的判断为准。

### 接入方式（MCP 客户端配置）

```json
{
  "mcpServers": {
    "vibedollar": {
      "type": "http",
      "url": "https://mcp.vibedollar.net/mcp",
      "headers": {
        "Authorization": "Bearer vibedollar_你的key"
      }
    }
  }
}
```

> 兼容备选：若客户端不允许自定义 `Authorization` 头，也可用 `Api-Key: <key>` 请求头，服务端同样识别。
> 端到端排障提示：`initialize` → 响应头取 `Mcp-Session-Id` → 后续请求带
> `Authorization: Bearer <key>` + `Mcp-Session-Id`，SSE 响应体按 `data:` 行解析。

---

## 三、工具清单（本页列 32 个核心/常用；在役工具以 `tools/list` 为准 —— 编写时 58 个）

### 3.1 核心工具（16）

| 工具 | 参数 | 说明 | 费用 |
|------|------|------|------|
| `vibe_register` | `email` | 注册第 1 步：发送 6 位邮箱验证码 | 免费 |
| `vibe_verify` | `email, code` | 注册第 2 步：验证码验证，返回 api_key（同时邮件发送） | 免费 |
| `vibe_recover_key` | `email` | 丢失 key：第 1 步发验证码 | 免费 |
| `vibe_recover_verify` | `email, code` | 丢失 key：第 2 步验证后邮件发送 key | 免费 |
| `vibe_balance` | — | 查 tier / 双钱包 / `claim_quota` 领取额度 | 免费 |
| `vibe_set_currency` | `currency`（`usd` \| `cny` \| 空=自动） | 选**结算币种**：决定超量从哪个钱包扣（美元钱包 $5/$3.5 每千条 · 人民币钱包 ¥25/¥18 每千条） | 免费 |
| `vibe_subscribe` | `product, enable_competitor_kw=True, track_type="outreach"` | 创建订阅并开始持续监控。`enable_competitor_kw=false` 只收直接需求线索，排除竞品对比帖 | 免费 |
| `vibe_leads` | `subscription_id, limit=20` | **领取候选**（含系统参考分、来源类型、`billing` 记账块）。单次上限 = 档位上限（Free 20 / Starter 30 / Pro 50） | **按领取条目计费** |
| `vibe_submit_score` | `scores=[{id, verdict, reason, score}, …]`（**一次最多 100 条**；`id` 权威名，`lead_id` 兼容别名） | **评分回传**：`relevant` → 交付列表；`irrelevant` → 回收池并回灌优化。评分不影响计费。**批量契约**：一次调用 = 1 个 pipeline token（与条数无关）；超 100 条返回 `code=batch_too_large`（**整单拒绝**，不部分落库）；单条非法只进 `errors`（带 `index`/`code`），不影响其余条目 | **免费** |
| `vibe_score_discuss` | `limit=10, respond_id=0, response=""` | 评分分歧对齐：查看/回应你与系统参考分不一致的候选 | 免费 |
| `vibe_list_subs` | — | 订阅列表 + 候选积累状态 | 免费 |
| `vibe_unsubscribe` | `subscription_id` | 取消产品订阅（已积累线索保留） | 免费 |
| `vibe_delivered` | `limit=50, offset=0, subscription_id=0` | 已交付线索列表（回访历史客户） | 免费 |
| `vibe_get_delivered` | `lead_id` | 单条已交付线索详情（含完整正文） | 免费 |
| `vibe_mark_leads` | `lead_ids, outcome` | 标记线索结果（valid / invalid / contacted） | 免费 |
| `vibe_set_notify` | `enabled` | 候选积压邮件提醒开关（默认开） | 免费 |
| `vibe_export_leads` | `subscription_id=0, status="delivered", limit=200, offset=0, include_body=False` | 导出线索（delivered / rejected / new），带 kw + kw_type + 最近评分 + 跟进状态 | 免费 |

### 3.2 管理工具（15 —— 词表 / 搜索面 / 健康 / 回收 / 判定口径）

| 工具 | 参数 | 说明 | 费用 |
|------|------|------|------|
| `vibe_sub_health` | `subscription_id` | **供给健康 + 交付评估**（零 LLM）：`assessment`、候选存量、缺口、采集是否足量、上次优化 | 免费 |
| `vibe_supply_status` | `subscription_id` | 语料供给快照：拉取池规模、储备分层、近 7 天入帖趋势、名录新鲜度、限流态 | 免费 |
| `vibe_subs` | `subscription_id` | 来源 subreddit 命中统计（哪些 sub 真在贡献） | 免费 |
| `vibe_sub_list_update` | `subscription_id, subs, mode="replace"` | **维护本订阅的 sub 清单 = 它的显式搜索面**；返回 `in_pool` / `needs_pull`（服务器会批量取货） | 免费 |
| `vibe_sub_catalog` | `query="", limit=25` | 定清单前的候选 sub（A 有货面 / B·C 名录候选） | 免费 |
| `vibe_sub_search` | `query="", offset=0, limit=25, sort="subscribers"` | 全量目录检索（体量以回执 `total` 为准，按**名称或简介**；返回简介/订阅数/近 90 天帖/在池状态/是否已被订阅引用）—— 2026-09-11 新增 | 免费 |
| `vibe_sub_corpus` | `sub, cursor="", limit=200, include_body=False, order="new"` | **逐贴全量扫描某个 sub 的本地语料**（`post_store`）—— 「高精度人群 sub → 全量扫贴 → agent 自己提炼 kw」的入口。**服务端零语义**：只按 `created_utc` 确定性翻页（游标可续、不重不漏），不筛选 / 不排序语义 / 不抽词 / 不打分；`include_body` 默认 False（标题才是人们陈述需求的地方）。实测 `r/alphaandbetausers` 3417 帖 = 7 次调用 / 15 秒 —— 2026-09-21 新增 | 免费 |
| `vibe_sub_top_posts` | `sub, window_days=90, limit=20, sort="score", offset=0, include_body=False, body_max_chars=4000, refresh=False, refresh_max=50` | **某社区热帖榜**：按库里记录的 Reddit **赞数**（`score`）/ 评论数（`comments`）/ 时间（`new`）排该 sub 的帖子，`window_days=0` 不限时间（2026-10-18）。**服务端只排序、只返回，读多少条由调用方决定**：`limit` 要多少给多少（上限 1000 仅是安全阀，`limit_applied`/`limit_clamped` 回显实际条数），翻页用 `offset`，`total_in_window`/`has_more` 给出窗口内总量。`include_body=true` 同一次调用带回每帖 `body`（免费）：无内容时 `body=null`，`body_status` 说明原因（`ok`/`removed`/`deleted`/`link_only`/`missing`），另给 `body_len`（截断前）与 `body_truncated`，HTML 标签与实体已剥离。⚠️ **赞数有多新**：入库是"有则跳过"，所以行里是**首次抓取快照**（常在帖子几小时大时拍的，成功的帖反而显得弱）；服务端用有限后台预算重读一部分，**按榜上名次挑**（每个活跃 sub 的头名先刷，然后第 2、第 3……），故**榜头比榜尾准**。逐行 `heat_age_h` = 该数**多久前真的读到过**（`null` = 从没读到过），`heat_attempts>0` 且 `heat_age_h=null` = 试过但档案查不到；属"历史热度"而非实时榜。**要现在准就传 `refresh=true`**：当场重读本榜前 `refresh_max`（≤50）条并重排，耗时 5~15 秒，回执带 `refresh{refreshed_n, missing, skipped}`。也**不是**系统相关度分（那在 `vibe_leads` 的 `score`，赞数快照在同响应的 `heat_score`）。⚠️ `window_days<90` 时榜上最高赞偏低（新帖抓取时还没攒到赞），看社区天花板用 90 或 0。返回还带 `corpus_posts`（该 sub 在库里的帖数）——榜的"底"有多厚，一眼可见 | 免费 |
| `vibe_post_body` | `post_id, sub="", max_chars=8000` | **按 id 精确取一条帖的正文**（2026-10-18）：读你从榜上挑中的那条，或任何已有的帖子 id（`t3_` 前缀、含 `/comments/<id>/` 的链接都接受）。不用 `vibe_sub_corpus` 的原因：它的游标是**开区间** `(created_utc, post_id)`，语义为「从这页之后继续」，无法定位到单条。正文契约同上（`body=null` + `body_status`），author 已清洗（历史遗留的 `Score: N` 后缀会被去掉） | 免费 |
| `vibe_pair_exclude` | `subscription_id, kw, sub, mode(list/add/remove), note` | **声明「这个词, 但不要在那个 sub」—— (词 × sub) 排除格**（2026-09-21）。由来: 搜索面是 (词表 × 清单) 的**笛卡尔积**, 而质量信号是 per (词, sub) —— 实测**同一个词能在一个 sub 95%、在另一个 sub 0%**。**服务端只执行不决策**: 证据在 `todo.supply.stats.pairs` 的 `hint`(配对问题 / 词面问题 / sub 问题), 排除格由**调用方声明**, 服务端绝不按阈值自动停捞。`add`/`remove` 走写桶, **`mode=list` 是纯读**; 撤销是软删(留痕); 生效点在 `product_match` 入池前(**写 scored_posts 之前**, 所以撤销后这些帖还能被重新考虑), 回执带 `excluded_pairs_skipped` | 免费 |
| ~~`vibe_search_probe`~~ | **2026-09-11 下线** | 原"池外定向搜索探测"—— 它是一次**绕过统一拉取面的同步拉取**（≤5 sub × 7 天帖+评）。替代：`vibe_sub_search`/`vibe_sub_catalog` 找 sub → `vibe_sub_list_update` 加清单 → 服务端排队取货 → 下一轮看 `vibe_keywords` 命中统计 | — |
| `vibe_keywords` | `subscription_id, status="all"` | 词表 + 命中统计（query/hit/pooled/avg_score/source） | 免费 |
| `vibe_keyword_add` | `subscription_id, kw, kw_type="tail", source="manual", note=""` | 加词扩召回（manual = 你的词，受保护；auto = 编排器词）。**自动写词级变更日志**，`note` 记理由 | 免费 |
| `vibe_keyword_add_batch` | `subscription_id, keywords, source="auto", note=""` | 一次调用加 N 词（初建/扩词请用批量，留在账号限流窗内）；返回带 `batch_id`，日志按批可归组 | 免费 |
| `vibe_keyword_remove` | `subscription_id, kw, force=False, note=""` | 停用词（→ removed）；`force=True` 仅供编排器停 auto 弱词；**建议传 `note`**（唯一按词的"为什么停"留痕处） | 免费 |
| `vibe_sd_update` | `subscription_id, supply_side, demand_side, core_friction, demand_pain` | 设供需判定口径（四段，服务端持久化，评分时注入） | 免费 |
| `vibe_opt_log` | `subscription_id, outcome, reason, n_new_kw, n_replaced` | 记录一次扩词/优化事件（**按次**决策叙事 + reason ≤800 字；健康页"上次优化"读它）。按词的变更流水由 `vibe_keyword_*` **自动**写 `kw_change_log`（2026-09-12） | 免费 |
| `vibe_kw_history` | `subscription_id, limit=30`（上限 200） | **变更历史（按词 + 按次，时间倒序）**：`kind=kw` 词级变更（新增/复活/更新/停用 + 来源 + 批次）、`kind=opt` 按次决策。**app 词表 tab「优化历史」/ skill agent / 营销自建 agent 共用同一读面**（2026-09-12） | 免费 |
| `vibe_rejected` | `subscription_id=0, limit=100, offset=0, include_body=True` | 回收历史（判为不相关、含理由分） | 免费 |
| `vibe_rejected_body` | `lead_id` | 回收候选详情正文（按需取单条全文） | 免费 |
| `vibe_recover_lead` | `lead_ids`（列表） | 恢复误判线索到待评分队列（领取时已计费，不重复扣费） | 免费 |

> 除 `vibe_register` / `vibe_verify` / `vibe_recover_key` / `vibe_recover_verify` 外，
> 所有工具通过请求头鉴权，工具参数中**不再出现 api_key**。

---

## 四、计费与档位（2026-09-10 定稿）

### 4.1 计费单位：首次领取的候选条目

**一条线索在你首次领取它时计费**（1 条帖子 = 1 条；1 条评论 = 1 条，评论作者同样是潜在客户）。
计量在服务端进行，无需上报：

- **免费**：评分（回传判定）、重复查看、导出、健康/词表/sub 等全部状态类工具。
- **计费**：`vibe_leads` 领取——额度内 $0，超出月额度按档位单价从钱包扣。
- **同一订阅同一线索**只在首次领取时计费一次；回收（判 `irrelevant`）后恢复重评不再收费。
- **每日交付上限**：Free/Starter 1,000 条/日、Pro 3,000 条/日。**超出部分顺延次日，不丢货**。
- **月额度**：按自然月重置。

`vibe_leads` 每次返回 `billing` 记账块：

```json
"billing": {"claimed_batch": 10, "free_items": 10, "billable_items": 0, "charge_usd": 0.0,
            "claimed_this_month": 1207, "claimed_quota": 5000, "over_price_per_1k": 5.0,
            "daily_used": 87, "daily_cap": 1000, "wallet_usd": 0.0}
```

### 4.2 档位

| 档位 | 价格 | 月领取额度 | 每日上限 | 超出单价 | 请求限流（**三桶独立**，2026-09-11） |
|------|------|-----------|---------|---------|---------|
| **Free** | $0 | **1,000 条/月** | 1,000 条/日 | 无（用完即停，可升级） | 读 **120** · 管道 **30** · 写 **15** req/min |
| **Starter** | **$19/mo**（中国微信 ¥99） | **5,000 条/月** | 1,000 条/日 | **$5 / 千条**（美元钱包）· **¥25 / 千条**（人民币钱包） | 读 **240** · 管道 **60** · 写 **30** req/min |
| **Pro** | **$79/mo**（中国微信 ¥399） | **30,000 条/月** | 3,000 条/日 | **$3.50 / 千条**（美元钱包）· **¥18 / 千条**（人民币钱包） | 读 **480** · 管道 **120** · 写 **60** req/min |
| **Wallet Top-up** | $1–$200（¥1–¥1000，任意次） | — | — | 用于支付超出月额度的领取；充 $1 = $1（USD 钱包）/ 充 ¥1 = ¥1（CNY 钱包），超量从**结算币种**钱包扣 | — |

- **限流按成本分三桶（2026-09-11，owner 定调）**：`read` = 纯 SQL 读（balance / delivered / keywords / subs / sub_health / sub_catalog / **sub_search** / supply_status…，毫秒级、不触外部）→ 宽松; `pipeline` = 计费管道（`vibe_leads` / `vibe_submit_score` / `vibe_recover_lead`）→ 中等; `write` = 其余写（subscribe / keyword_* / sd_update / mark_leads / sub_list_update…）→ 保守。**三桶各自独立计数**，读不会挤占管道，反之亦然。**桶按「调用」计数，不按条目数**：`vibe_submit_score` 一次传 N 条（≤100）**只吃 1 个** pipeline token —— 「领 20 条 + 一次评 20 条」= **2 次** pipeline 调用（旧口径的"1 + 20 = 21 次"只在**逐条调用**时成立）。
- 为什么改：旧版是"一个 5/10/20 的额度管住所有调用"，结果 agent 的感知轮（5 读）和 app 打开订阅（5-7 读）会被自己的读操作顶满（实测：客户端要自我限流 60s，页面看起来卡死）。
- **写桶与管道桶 2026-09-2x 起「一律 ×3」**（写 free 5→**15** / starter 10→**30** / pro 20→**60**；
  管道 free 10→**30** / starter 20→**60** / pro 40→**120**）；**read 桶未动**（120/240/480）。
  上表与代码常量由 `tests/test_doc_contract_guards.py` **逐档逐桶**断言 —— 只改一边必红（本表曾漏改一次，就是这个守卫要防的）。
- **桶按调用方分离 `agent` / `web`**（2026-09-21，owner：「agent 端的桶不被 app 端占用」）：桶键 = `(api_key, kind, channel)`。
  app 是浏览器跨源调用（带 `Origin`/`Referer`）→ 算 `web`；MCP 客户端不带 → 算 `agent`。**各自独立计数**：
  `pipeline`/`write` 与 agent 同值，`read` 更宽（free **480** / starter **960** / pro **1920**）—— app 一屏就可能上百次读。
  回执 `rate` 带 `channel`；⚠️ `Origin` 可伪造，这是「谁在用」的判定不是安全边界。守卫 = `tests/test_rate_channel_split.py`。
- **成功响应也带本桶用量**（2026-09-2x owner 拍板）：顶层 `rate` = `{bucket, channel, tier, limit, used, remaining, window_s}`
  （`used` **含本次**；三桶独立，`remaining` 只对**本桶**成立）。错误体（`rate_limited`）字段一个都没动；
  动态守卫 = `tests/test_rate_usage_success.py`。

- 人民币（微信）价格为**定档价**：Starter ¥99 / Pro ¥399，不随汇率浮动（2026-09-10 起）。
- **单次领取上限**：Free 20 / Starter 30 / Pro 50 条（`limit` 超过按上限返回）。
- 订阅按月计费，随时可取消；取消后档位保留到当期结束，再降级 Free，**已领取的线索保留**。
- **钱包不足**时超出额度的领取会被拒绝（提示 `Insufficient credit — please top up`），
  线索保留在池中，充值后继续领取。
- **公平使用（条款级，不计费）**：为防极端配置，账号每日拉取/匹配量设有上限
  （Free 5,000 / Starter 25,000 / Pro 50,000 条）。正常使用远不会触及；超出部分顺延次日。
- **无用量诱导**：监控多少 sub、用多少词完全由你决定，服务端不按监控面收费、也不设
  sub/关键词额度。

---

## 五、支付与开通

Agent 可以替用户完成全流程——**用户唯一的动作是扫码或点支付链接**。

| 用户位置 | 渠道 | 入口 | 价格 |
|---------|------|------|------|
| 海外（默认） | **Creem**（美元卡） | `POST https://mcp.vibedollar.net/creem/checkout` | Starter $19/mo · Pro $79/mo · Top-up $1–$200 |
| 中国大陆 | **微信支付**（人民币） | `POST https://mcp.vibedollar.net/pay/native` | Starter ¥99/mo · Pro ¥399/mo · Top-up ¥1–¥1000 |

```
# Creem（返回支付链接，发给用户）
POST https://mcp.vibedollar.net/creem/checkout
{"api_key": "<key>", "plan": "starter|pro|topup", "email": "..."}
→ {"ok": true, "url": "<支付链接>"}

# 微信（返回 code_url，生成二维码给用户扫）
POST https://mcp.vibedollar.net/pay/native
{"api_key": "<key>", "email": "...", "tier": "starter|pro|topup", "amount_cents": <人民币×100>}
→ {"ok": true, "code_url": "..."}
```

- **不要把 api_key 放进 URL**（会落入访问日志与浏览器历史）。充值 `topup` 时金额由用户在
  支付页面输入（Creem $1–$200）或由 `amount_cents` 指定（微信 ¥1–¥1000）。
- **确认开通**：轮询 `GET https://mcp.vibedollar.net/pay/orders/<out_trade_no>`，或直接重查
  `vibe_balance()` —— 支付成功后档位/钱包自动生效（通常 1 分钟内）。
- **对外确认话术示例**："Starter 已开通：本月 5,000 条领取额度、每日上限 1,000 条，
  超出按 $5/千条从钱包扣。"
- 网页自助：`https://vibedollar.net/account.html`（注册 / 验证 / 支付 / 充值）。

---

## 六、交付评估（`vibe_sub_health.assessment`）

服务端**只报告数据，不做决策**。`vibe_sub_health` 返回的 `assessment` 用来回答一个问题：
**"当前搜索面能不能填满这个账号的月领取额度？"**（口径与计费单位一致 = 候选**条目**）

| 字段 | 含义 | 你该做什么 |
|------|------|-----------|
| `projected_items_month` vs `commitment_remaining` | 投影供给（存量 + 日均供给 × 本月剩余天数）vs 月额度剩余 | `committed_ok` → 等；`shortfall` → 采取行动 |
| `gap_reason` | 瓶颈归因：`supply_ceiling`（搜索面太窄 / 垂直语料薄）· `word_face`（相关率 < 15%）· `capacity`（需求速度超过每日上限）· `collecting`（采集异常）· `no_data`（尚无评分样本）· `ok` | `supply_ceiling` → **扩 sub 清单**（通常是这一步）；`word_face` → 换词/重生成词面；`capacity` → 供给侧无事可做（那是每日节流）；`collecting` → 告警等恢复 |
| `supply_per_day` / `daily_need` | 日均候选供给 / 每日需要量 | 判断缺口量级 |
| `projected_relevant_month` | 参考：按当前相关率投影的**相关**条数（信息项，非计费口径） | 用于判断质量是否够用 |

---

## 七、常见问题

**Q：注册后能直接用吗？**
A：能。注册即含 **Free 档：1,000 条领取额度/月（每日上限 1,000 条）**，足够跑通
订阅 → 领取 → 评分 → 交付全流程。需要更多时升级 Starter（$19/mo，5,000 条）或
Pro（$79/mo，30,000 条），或充值钱包（$1–$200 / ¥1–¥1000）。

**Q：怎么收费？评分要钱吗？**
A：**线索在你首次领取时计费**；**评分、重复查看、导出都免费**。额度内领取 $0，
超出月额度按 $5/千条（Starter）或 $3.50/千条（Pro）从钱包扣。计量在服务端完成，
不需要你上报任何东西。

**Q：日上限到了会怎样？**
A：当日暂停领取，**超出部分顺延次日自动继续，不会丢货**；也不会重复计费。

**Q：钱包余额不足会怎样？**
A：超出月额度的领取会被拒绝（`Insufficient credit — please top up`），线索保留在池中；
充值后继续领取。

**Q：领取了但没评分会怎样？**
A：候选进入 `pending`，未评分累积到 **50 条**时暂停领取（`source_status: locked` 并返回
pending 列表——**这是正常流程不是报错**）；把 pending 全部评完即解锁。超过 7 天未评分的
候选自动过期释放，id 不会丢（`locked` 响应里带 `id`）。

**Q：`vibe_submit_score` 会扣费吗？**
A：不会。评分只影响交付列表与后续词表优化，不影响计费——**花钱的是领取**。

**Q：api_key 为什么从 Header 传？**
A：早期版本把 api_key 作为工具参数传入，key 会暴露在调用参数/框架日志中。现在改为
HTTP Header `Authorization: Bearer <key>`（备选 `Api-Key: <key>`），key 不再出现在工具签名里。

**Q：帖子被删了，线索还有用吗？**
A：有用。线索是 Reddit 公开帖在**采集时**的记录——帖子之后可能被删除，但历史记录仍是有效
需求信号：作者是真实存在的人，仍可通过 Reddit 私信或公开渠道联系。这一点已写入
terms.html / privacy.html；使用线索请遵守 Reddit 平台条款与当地法律。

**Q：LLM 调用花谁的钱？**
A：**你的**。vibedollar 只提供数据与状态，相关性判断由你的模型完成（BYOK）——这也是定价能
压到这个水平的原因。

**Q：验证码收不到/过期了怎么办？**
A：验证码 10 分钟内有效；同一邮箱 60 秒后可重发。连续多次输错会被临时锁定，请稍后再试。

---

## 八、如何取消

```
① 产品订阅: vibe_unsubscribe(subscription_id) —— 取消后已积累候选保留
② 付费档位 (Starter/Pro): 通过支付平台取消 (Creem 客户门户 / 微信支付管理) ——
   档位保留到当前周期结束, 到期自动降级 Free; 已领取的线索保留
```

## 九、支持

- **邮箱**：support@vibedollar.net
- **网页自助**：https://vibedollar.net/account.html
- **定价页**：https://vibedollar.net/pricing.html

---

## 附：对外文案红线

本文件属对外可见文档，改动前请过
[`docs/public-copy-redline-checklist.md`](public-copy-redline-checklist.md)：
不得写入内部实现细节（计量表名、顺延实现手法、内部常量名、代码路径），
不得使用已废弃的旧计费表述（"按相关线索付费" / "通过才计费" / "候选免费" / "$0.05 每条" /
"Starter $39"）。
