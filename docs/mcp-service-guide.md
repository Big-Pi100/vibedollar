# vibedollar MCP 服务用户指南

> 版本：v1.5 ｜ 更新：2026-08-13
> 面向：任何想用 vibedollar 数据做「市场验证 / 需求发现 / 竞品分析 / 产品点子评估」的 AI Agent 或开发者
> 核心价值：**在 Reddit 上找客户（find customers on Reddit）**——持续发现正在找解决方案的潜在客户
> 数据用途：目标客户访谈 / 前 100 位客户 / SEO-GEO 优化（详见官网「What you can do with the data」）

---

## 产品简介

**vibedollar 帮你找到正在等你的客户。** 产品做出来了，但那些正在解决你问题的帖子和评论，你用常规搜索找不到。输入你的产品描述，vibedollar 返回一批**潜在客户线索**：Reddit 上相关帖子与评论，每条都带作者和"为什么相关"的标注——点进去就能直接触达。

配套 **484+ 真实独立开发案例库**：搜到需求立刻看谁做成过、收入多少、什么打法。

**本服务只提供数据，不做分析** —— 所有分析由你自己的 LLM 完成（BYOK，用户自带模型，零 LLM 依赖）。远程托管免部署，通过 MCP 协议接入即可使用。

### 什么时候用它

| 场景 | 用法 |
|------|------|
| 冷启动获客 | `vibe_reddit` → 一批正在抱怨/求方案的潜在客户，点进帖子直接触达 |
| 验证产品点子 | 先搜需求再写代码：有 N 条强需求信号 → 值得做 |
| 市场调研 / 竞品机会 | `vibe_knowledge` 查类似案例的收入、渠道、打法 |
| 给投资人/团队证明 | `vibe_reddit` 的 report 就是现成的"需求真实性论证" |

---

## 快速开始

1. **连接服务**（远程托管，无需本地部署）：在 MCP 客户端添加端点
   `https://mcp.vibedollar.net/mcp`（FastMCP HTTP transport）
2. **注册获取 API key**（两步注册：先发验证码，验证后发 key；注册不送额度，之后选择订阅或充值解锁）:
   ```
   调用工具: vibe_register(email="you@example.com")   # 发送 6 位邮箱验证码
   调用工具: vibe_verify(email="you@example.com", code="123456")  # 验证码验证, 返回 api_key
   ```
   > 验证成功后，API key **同时通过邮件发送**到你的邮箱（也可在注册成功页一次性查看）。请妥善保存 key。
   > 注册即用 **free 档**（30 条/月 demo——体验完整流程：订阅→候选→评分）；升级 Starter/Pro，或自由充值钱包额度（微信 ¥1~¥1000 / Creem $1~$200，任意次数）。钱包余额用于 Reddit 线索超量扣费。
3. **配置鉴权 Header**: 把拿到的 key 配到 MCP 客户端请求头（见下方「接入方式」），
   之后调用数据工具**不需要再传 api_key 参数**
4. **查余额/配额**: `vibe_balance()`（key 自动从请求头读取，返回 tier + 各工具配额余量）
5. **也支持网页自助注册**：打开 `https://vibedollar.net/account.html` 可完成注册/验证/支付全流程（用户可直接在网页操作，无需配置 MCP）

### 标准使用流程（订阅 → 领取 → 评分 → 交付）

核心循环（推荐照此执行，避免踩坑）:

1. **订阅产品**: `vibe_subscribe(product="你的产品描述")` → 返回 `subscription_id`
   - ⚠️ **描述必须完整**（≥40 字符——服务端强制）：产品名 + 一句话定位 +
     目标用户（可附官网 URL）。短描述（只有产品名）会被拒绝——会导致
     关键词泛化、候选相关性差（素材质量崩）——这是 2026-08-30 固化的规范
   - ⏳ **候选积累不是即时的**（2026-09-01 特性说明）：订阅建立后后台持续
     搜索 Reddit——**首条候选通常 30 分钟~数小时**（取决于词表匹配命中——
     冷门领域/专词可能更久）——这是产品特性（真实需求信号 = 等真实帖子
     出现——不是即时生成）——**就绪后 `vibe_leads` 即可领到**
   - 🔔 **就绪邮件通知**（2026-09-01 承诺——防等待流失）：订阅首次有新候选
     入池 → **自动邮件提醒**（"你订阅的 X 有 N 条新候选——来 vibe_leads 领取"）
     ——无需自己回来轮询——就绪即通知（去重：每订阅首次就绪通知一次——
     后续新批可选低频）
2. **领取候选**: `vibe_leads(subscription_id, limit)` → **保存返回的全部字段**
   （id/title/url/subreddit/score 等——id 是后续取详情的凭证——勿只存标题）
3. **评分解锁**: `vibe_submit_score(scores=[{id, verdict, reason}, ...])`
   - 评分标准 = **候选帖作者是否该订阅产品的潜在客户**（帖子主题是否在该
     产品解决的问题领域 + 信号强度）
   - **claim 后必须全评**（relevant 或 irrelevant 都要回传）——否则订阅暂停
     （locked）——全评后自动解锁下一批
   - **评分不可逆**——提交前先判断，评了不能改
4. **取详情**: 评 relevant 的走 `vibe_get_delivered(lead_id)` 拿完整正文做触达

常见状态说明:
- `source_status: locked` + `pending` 列表 = **正常流程**（有待评候选）——
  照第 3 步评完即解锁——不是故障
- 订阅状态非 active（如已取消）→ 领取会被拒——用 `vibe_list_subs` 查状态——
  需要继续采集则 `vibe_subscribe` 重建

### 接入方式（MCP 客户端配置）

MCP 客户端配置示例（**关键：在 headers 里配 `Authorization: Bearer <key>`**）：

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

部分客户端（如 Claude Desktop / Cursor）也支持在环境变量或配置里单独声明 headers，
按客户端文档把 `Authorization: Bearer <key>` 配到该 server 的请求头即可。

> 兼容备选：若客户端不允许自定义 `Authorization` 头，也可用 `Api-Key: <key>` 请求头，服务端同样识别。

连接后先 `vibe_register` 注册获取 `api_key`，再把它配到请求头，之后调用数据工具（全部零 LLM 依赖，BYOK）。

---

## 工具详解

### 工具总览

| 工具 | 参数 | 说明 | 成本 | 鉴权 |
|------|------|------|------|------|
| `vibe_register` | `email` | 注册第 1 步: 发送 6 位邮箱验证码 | 免费 | 无需 |
| `vibe_verify` | `email, code` | 注册第 2 步: 验证码验证, 返回 api_key（同时邮件发送） | 免费 | 无需 |
| `vibe_balance` | `（无）` | 查余额/tier/配额余量（key 走 Header） | 免费 | Header |
| `vibe_knowledge` | `product_type, limit` | 查知识库类似案例/渠道/工具链（484+ 案例） | 订阅档内可用 | Header |
| `vibe_reddit` | `product, keywords, max_results` | **找到潜在客户**：输入**产品描述**（推荐）或直接给关键词，返回相关帖子+评论（title/url/subreddit/score/comments/body，评论含作者 + **相关性标注**：为什么像潜在客户）+ **需求论证报告**（论证确实有潜在客户真实存在） | 含在档位额度内 / 超出额度后按 $0.05/条线索扣费 | Header |

> 除 `vibe_register` 外，所有工具通过 HTTP 请求头 `Authorization: Bearer <api_key>` 鉴权，
> **工具参数中不再出现 api_key**（key 不裸奔、不进调用日志）。

### 注册与账户

#### `vibe_register(email)` — 注册第 1 步：发送验证码

发送 6 位邮箱验证码（无需鉴权）。验证通过后由 `vibe_verify` 发放 API key，注册本身**不发 key**。

```
输入: vibe_register(email="founder@example.com")
返回: {"ok": true, "status": "pending", "message": "验证码已发送到邮箱", "email": "founder@example.com", "error": ""}
```

- `status=pending` 表示验证码已发送，等待 `vibe_verify` 验证
- 已注册邮箱返回 `"email already registered"`（防重复注册）
- 同一邮箱 60 秒内只能重发一次验证码（防验证码轰炸）；全局发送也有速率限制
- 邮箱会做归一化处理：Gmail 别名（如 `user.name+tag@gmail.com`）与 `username@gmail.com` 视为同一账号（防批量注册绕过查重）

#### `vibe_verify(email, code)` — 注册第 2 步：验证并拿 key

用邮箱验证码完成注册，发放 API key。验证码 **10 分钟内有效**；同一邮箱只能注册一次（防重放）。

```
输入: vibe_verify(email="founder@example.com", code="123456")
返回: {"ok": true, "api_key": "vibedollar_ab12...", "credit_usd": 0.0, "tier": "free",
       "email": "founder@example.com", "error": ""}
```

- `api_key` **同时通过邮件发送**到注册邮箱，请妥善保存
- 验证码错误返回统一 `"invalid or expired code"`（不泄露记录是否存在）；连续多次输错会被临时锁定，请稍后再试
- **注册不送额度**：拿到 key 后需订阅 Starter/Pro，或自由充值钱包额度（微信 ¥1~¥1000 / Creem $1~$200，任意次数）来解锁数据工具

#### `vibe_balance()` — 查余额 / 档位 / 配额余量

鉴权走 HTTP 请求头（无业务参数；key 自动从请求头读取）。

```
输入: vibe_balance()
返回: {"ok": true, "api_key": "vibedollar_ab12...", "credit_usd": 0.0, "tier": "starter",
       "status": "active",
       "quota": {"vibe_knowledge": {"used": 1, "limit": 0, "reset_in_days": 24},
                 "vibe_reddit": {"used": 121, "limit": 500, "reset_in_days": 24},
                 "vibe_reddit": {"used": 3, "limit": 0, "reset_in_days": 24}},
       "error": ""}
```

- `credit_usd`：钱包余额（用于 vibe_reddit 超量扣费）
- `tier`：当前档位（starter / pro）
- `quota`：各工具当月配额余量（`limit=0` 表示不限；`reset_in_days` 为距下月 1 号的天数）

### 数据工具

#### `vibe_knowledge(product_type, limit)` — 市场验证

查知识库，返回**类似案例 + 可用获客渠道 + 可用工具链**。Starter/Pro 返回**全量明细**（limit 上限 20/50）；未订阅账号返回聚合视图（统计值 + TOP3 案例摘要，不导出全量明细）。

```
输入: vibe_knowledge(product_type="saas", limit=5)   # key 走 Authorization Header
Starter/Pro 返回 (全量明细): {
  "similar_cases": [{name, revenue_mrr, tagline, category, ...}, ...],
  "available_channels": [...],
  "available_tools": [...]
}
未订阅返回 (聚合视图): {
  "view": "aggregate",
  "matched_count": 12,             # 匹配案例总数
  "median_revenue_mrr": 8500,      # 收入中位数
  "top_channels": [...],           # 渠道分布 Top
  "top_tools": [...],              # 工具链 Top
  "top_cases": [{name, revenue_mrr, tagline}, ...]   # TOP3 案例摘要
}
```

**典型用法**：做产品点子评估时，先查"类似案例里收入中位数多少、用什么渠道获客"——30 秒得到别人踩过坑的实证数据。

#### `vibe_reddit(product, keywords, max_results)` — 找到潜在客户

搜 Reddit，返回帖子 + 评论——**每条帖子和评论都带作者，点进帖子就能触达，这就是你的潜在客户**；每条评论附带**相关性标注**（`relevance`：为什么像潜在客户），并返回**需求论证报告**（`report`，纯规则聚合），用统计证据论证"确实有 N 个潜在客户真实存在"。

```
输入（推荐）: vibe_reddit(product="team wiki tool for small teams", max_results=10)   # key 走 Header
输入（备选）: vibe_reddit(keywords="team wiki collaboration", max_results=10)
返回: {"ok": true,
       "data": {"posts": [
         {"title": "...", "url": "...", "subreddit": "r/SaaS", "score": 90, "comments_count": 12,
          "body": "...",                                     # body 截断 500 字符
          "comments": [
            {"author": "...", "text": "...",                 # text 截断 300 字符
             "relevance": {"score": 82, "tags": ["solution_request"],
                           "reason": "为什么像潜在客户"}}
          ]},                                                # 每帖最多 5 条评论
         ...],
         "count": 3,
         "report": {
           "summary": "找到 4 个相关讨论、5 条表达需求的评论——潜在客户真实存在",
           "signal_stats": {"posts_total": 4, "comments_total": 9, "signal_comments": 5,
                            "strong_signal_comments": 3, "avg_signal_score": 61.4},
           "intent_breakdown": [{"category": "pain_point", "label": "痛点抱怨", "count": 3}, ...],
           "top_subreddits": [{"subreddit": "r/SaaS", "posts": 2}, ...],
           "top_evidence": [{"post_title": "...", "subreddit": "r/SaaS", "author": "...",
                             "comment": "...", "score": 90, "tags": [...]}, ...],
           "verdict": {"level": "strong", "conclusion": "明确存在真实需求——..."}
         }},
       "cost_usd": 0.0, "remaining_credit": 0.0,
       "quota": {"used": 121, "limit": 500, "reset_in_days": 24}, "error": ""}
```

`report` 各块说明：
- `summary` / `verdict`：一句话结论（含 strong / medium / weak 需求证据强度判断）
- `signal_stats`：命中需求信号的评论数 / 强信号评论数 / 平均信号分
- `intent_breakdown`：按需求信号类别（痛点抱怨/求方案/对比找替代等）统计
- `top_subreddits`：需求集中的 subreddit Top
- `top_evidence`：最强的几条需求证据（作者 + 评论原文 + 相关度），可直接点进帖子触达

**典型用法**：搜目标人群的痛点关键词 → 拿到帖子和评论 → 点进帖子看作者 → 直接私信/回复触达；先用 `report.verdict` 判断需求证据强度（strong/medium/weak），再决定要不要投入。配额用尽后仍可调用，超出额度后按 **$0.05/条线索** 从钱包扣（Starter/Pro 同样）。

#### `vibe_knowledge(product_type, min_revenue, limit)` — 验证市场（知识库优先 + 搜索兜底）

按收入门槛发现高收入 vibecoding 案例候选。Starter/Pro 返回全量明细；未订阅账号只给 3 条摘要。

```
输入: vibe_knowledge(min_revenue=10000, limit=5)   # key 走 Header
Starter/Pro 返回: {"cases": [{name, revenue_mrr, tagline, pattern, confidence, source_url}, ...], "count": 5}
未订阅返回: {"view": "aggregate", "cases": [{name, revenue_mrr, tagline}, ...]}   # 最多 3 条摘要
```

**典型用法**：按收入门槛过滤，看哪些细分领域存在高收入玩家（证明有市场），再决定要不要进。

### 完整示例

```
# 1. 注册（两步: 先发验证码, 验证后发 key; 无需鉴权）
vibe_register(email="founder@example.com")
# → {"ok": true, "status": "pending", "message": "验证码已发送到邮箱", "email": "founder@example.com", "error": ""}
vibe_verify(email="founder@example.com", code="123456")
# → {"ok": true, "api_key": "vibedollar_ab12...", "credit_usd": 0.0, "tier": "free", "email": "founder@example.com", "error": ""}
#   (api_key 同时通过邮件发送到邮箱, 请妥善保存)

# 2. 配置好 Authorization: Bearer <key> 后直接调用，不再传 api_key
# 市场验证: 查类似案例（订阅后全量明细）
vibe_knowledge(product_type="saas", limit=5)
# → {"ok": true, "data": {"similar_cases": [...], "available_channels": [...], "available_tools": [...]},
#     "cost_usd": 0.0, "quota": {"used": 1, "limit": 0, "reset_in_days": 24}}

# 3. 找到潜在客户: 搜 Reddit（订阅档内按线索配额; 超出额度后按 $0.05/条线索从钱包扣）
vibe_reddit(product="team wiki tool for small teams", max_results=10)
# → {"ok": true, "data": {"posts": [...], "count": 3, "report": {...}}, "cost_usd": 0.0,
#     "quota": {"used": 121, "limit": 500, "reset_in_days": 24}}

# 4. 发现新案例（订阅后全量明细）
vibe_knowledge(min_revenue=10000, limit=5)
# → {"ok": true, "data": {"cases": [...], "count": 5}}

# 5. 查余额/tier/配额（key 从 Header 读取）
vibe_balance()
# → {"ok": true, "api_key": "vibedollar_ab12...", "credit_usd": 0.0, "tier": "starter",
#     "quota": {"vibe_knowledge": {...}, "vibe_reddit": {...}}}
```

### Agent 使用提示

- **始终先注册再配置 Header**：注册返回的 key 配到客户端请求头（`Authorization: Bearer <key>`），
  未带 Header 会返回 `"Missing API key"`，未注册的 key 返回 `"Unknown API key"`。
- **看 `quota` 块做自我管理**：每次调用响应带 `quota: {used, limit, reset_in_days}`，
  用尽前主动提示用户升级（Starter/Pro）或接受超量扣费。
- **检查 `remaining_credit`**：余额不足时超量扣费返回 `"Insufficient credit — please top up"`。
- **`vibe_reddit` 返回帖子 + 评论（带相关性标注）+ 需求论证报告**：每条帖子和评论都带作者，**每条评论标注为什么像潜在客户**——点进帖子即可触达，这些人就是你的潜在客户。body 截断 500 字符、每条评论截断 300 字符、每帖最多 5 条评论；**报告（report）论证"确实有 N 个潜在客户真实存在"**——信号统计 + 最强需求证据 + 结论（strong/medium/weak），帮你向自己/团队/投资人证明需求真实。
- **输入产品描述即可（推荐）**：`vibe_reddit(product="你的产品一句话")` —— 无需自己找词，直接拿到潜在客户；也可直接给 `keywords`。
- **典型工作流**：vibe_reddit（找到潜在客户：谁在抱怨/求方案 + 为什么相关）→ vibe_knowledge（看同行做成没、收入多少）→ 用你自己的 LLM 综合分析。

---

## 定价

| 档位 | 价格 | **帮你找到潜在客户**（vibe_reddit 帖子+评论） | 知识库 | 限速 |
|------|------|----------------------------------------|--------|------|
| **Starter** | **$39/mo**（微信 ¥280.8/mo） | **800 个/月**（帖子+评论+相关性标注+需求论证报告，点进即触达） | 全量明细（limit≤20+筛选） | 60 req/min |
| **Pro** | **$79/mo**（微信 ¥568.8/mo） | **3000 个/月**（帖子+评论+相关性标注+需求论证报告，点进即触达） | 全量明细（limit≤50） | 120 req/min |
| **Wallet Top-up** | **自由金额**（Creem $1~$200 / 微信 ¥1~¥1000，任意次数） | 不占订阅档位；钱包额度用于 vibe_reddit 超量扣费 | 无 | 无 |

- **"个"= 潜在客户线索**：1 个帖子或 1 条评论 = 1 线索（发帖人/评论者都是潜在客户，点进帖子即可触达）；线索额度按实际返回的帖子数+评论数消耗，剩余不足时单次自动限制，不会超卖。
- **注册即用 free 档**（30 条/月 demo——体验完整流程：订阅→候选→评分）；需要更多时升级 Starter/Pro，或自由充值钱包额度（微信 ¥1~¥1000 / Creem $1~$200，任意次数）用于 vibe_reddit 超量扣费（**超出额度后按 $0.05/条线索扣费**）。
- **计费口径（v1.5 统一）**：
  - `vibe_reddit` 超出档位线索额度后，按 **$0.05/条线索** 从钱包扣（帖子+评论都算线索；Starter/Pro 额度内不额外扣费）
  - `vibe_knowledge` 超出档位辅助次数后，按 **$0.05/次** 从钱包扣（辅助工具按次计费，非线索）
  - 余额不足时超量扣费返回 `"Insufficient credit — please top up"`
- **vibe_knowledge**：辅助工具（市场验证），订阅档内可用（Starter/Pro 不限次数）。
- **订阅升级（Starter/Pro）**：Creem（海外）或微信扫码支付开通（`mcp.vibedollar.net`，支付后自动置档）；**年付 8 折**（后续启用）；**无试用**；订阅按月计费，随时可取消，到期降级不立即切断。

---

## 支付与充值

**用户唯一需要做的动作是「扫码付款」**——注册、下单、生成二维码、确认开通全部由你（Agent）完成。当用户表达升级/充值/付费意图时，按以下流程执行：

### 步骤 1：确认/注册 api_key
- 调 `vibe_balance()` 确认当前账号是否有 api_key 与 tier；报 `"Missing API key"` 则说明未配置 Header
- 若用户还没有 key：调 `vibe_register(email=...)` → 把收到的验证码给用户（用户转发邮箱里的 6 位码）→ 调 `vibe_verify(email, code)` 完成注册拿到 `api_key`
- **不要要求用户自己注册**——注册是你的职责，用户只需要提供 email 和验证码

### 步骤 2：按用户位置选择支付渠道

| 用户位置 | 渠道 | 价格 |
|---------|------|------|
| 海外（默认） | **Creem**（美元卡）| Starter $39/mo / Pro $79/mo / Wallet Top-up $1~$200（Pay What You Want） |
| 中国大陆 | **微信支付**（人民币）| Starter ¥280.8/mo / Pro ¥568.8/mo / Wallet Top-up ¥1~¥1000 |

### 步骤 3：生成支付入口
- **Creem（海外）**：调 `POST https://mcp.vibedollar.net/creem/checkout`（body: `{"api_key": "<key>", "plan": "starter|pro|topup", "email": "..."}`）→ 返回 `{"ok": true, "url": "<支付链接>"}` → 把 `url` 发给用户（充值 `plan=topup` 时，用户会在 Creem 页面自行输入金额 $1~$200）。**不要把 api_key 放进 URL**（GET 直链已下线：api_key 进 URL 会落入隧道/访问日志与浏览器历史）
- **微信（国内）**：调 `POST https://mcp.vibedollar.net/pay/native`（body: `{"api_key": "<key>", "email": "...", "tier": "starter|pro|topup"}`）→ 返回 `code_url` → **把 code_url 生成二维码**（或提示用户用微信扫一扫）→ 发给用户扫码（充值 `tier: "topup"` 时 body 需加 `"amount_cents": <人民币×100>`，如 ¥36 → 3600）

### 步骤 4：用户扫码付款 → 确认开通
- 用户扫码付款后，轮询订单状态：`GET https://mcp.vibedollar.net/pay/orders/<out_trade_no>` 或再次调 `vibe_balance()` 确认 tier/credit 已更新
- **支付成功后自动置 tier / 加 credit**（微信回调 / Creem webhook 自动完成，无需人工干预）
- 给用户确认：升级到 Starter（500 线索/月）、升级到 Pro（3000 线索/月），或充值成功（钱包已到账 $X 额度）

### 常见情况处理
- 用户已在别处有 key：直接用那个 key 下单，不重复注册
- **用户自己会用网页**：也可以直接引导用户打开 `https://vibedollar.net/account.html` 自助完成注册/验证/支付全流程（无需 agent 介入）——与上述 Agent 流程等价
- 支付后 tier 未更新：等 1-2 秒重查 `vibe_balance()`；若仍异常，报告 `out_trade_no` 给用户联系 support@vibedollar.net
- 取消订阅：Starter/Pro 到期降级（不立即切断），无需 agent 操作

---

## 常见问题

**Q：注册后能直接用数据工具吗？**
A：注册即得 **free 档**（30 条/月 demo——体验完整流程）。需要更多时升级 Starter（$39/mo，800 线索/月）或 Pro（$79/mo，3000 线索/月），或自由充值钱包额度（微信 ¥1~¥1000 / Creem $1~$200，任意次数）用于 vibe_reddit 超量扣费。

**Q：reddit 线索配额用完了怎么办？**
A：不会断供——超出额度后按 **$0.05/条线索** 从钱包扣（需钱包有余额）；或升级 Starter（$39/mo，500 线索/月）/ Pro（$79/mo，3000 线索/月）。

**Q：vibe_knowledge 超出配额怎么办？**
A：Starter/Pro 订阅档内不限次数；超出辅助配额后按 **$0.05/次** 从钱包扣。

**Q：钱包余额不足会怎样？**
A：超量扣费返回 `"Insufficient credit — please top up"`，该次调用不会成功；充值后即可继续。

**Q：为什么 vibe_reddit 超量要按线索收费？**
A：它底层调用 Reddit 公开数据 API（ArcticShift），配额内由 vibedollar 承担成本；超量按实际返回的线索数（帖子+评论）**$0.05/条** 转嫁，其余工具读本地案例库，零成本。

**Q：api_key 为什么改从 Header 传？**
A：早期版本把 api_key 作为工具参数明文传入，key 会暴露在调用参数/框架日志里。现在改为
HTTP Header `Authorization: Bearer <key>`（兼容备选 `Api-Key: <key>`），key 不再出现在工具签名和调用上下文中。

**Q：Starter/Pro 怎么开通？**
A：海外用户走 Creem（`mcp.vibedollar.net/creem/checkout`），国内用户走微信扫码（`mcp.vibedollar.net/pay/native`）；支付成功后 webhook 自动置档，`vibe_balance` 即返回对应 tier 与配额。也可打开 `https://vibedollar.net/account.html` 网页自助完成注册/验证/支付全流程。

**Q：数据会不会过时？**
A：知识库持续更新，当前 **484+ 真实独立开发案例**；Reddit 数据实时抓取（ArcticShift 订阅式监控）。

**Q：帖子被删了，线索还有用吗？**
A：有用。线索来自 Reddit 公开帖在**采集时**的记录——帖子之后可能被平台或作者删除，但历史记录仍然有效：作者是真实存在的人，仍可通过 Reddit 私信或公开渠道联系（删除的是帖子，不是作者）。这一点已写入我们的服务条款与隐私政策（terms.html / privacy.html），使用线索时请遵守 Reddit 平台条款与当地法律。

**Q：LLM 调用花谁的钱？**
A：**你的**。vibedollar 只返回数据，分析由你的模型做（BYOK）——这也是定价能这么低的原因。

**Q：验证码收不到/过期了怎么办？**
A：验证码 10 分钟内有效；同一邮箱 60 秒后可重新调用 `vibe_register` 重发。连续多次输错会被临时锁定，请稍后再试。

---

## 如何取消

```
① 产品订阅（Reddit 产品监控）: 调 vibe_unsubscribe(subscription_id)——
   取消后已积累线索保留
② 付费套餐（Starter/Pro）: 通过支付平台取消——
   Creem 客户门户（海外）/ 微信支付管理（国内）——
   取消后套餐保留到当前周期结束——到期自动降级 free——
   已交付线索保留
（2026-08-30 方案②b——合规指引——消费者知情权）
```

## 支持

- **邮箱**：support@vibedollar.net
- **网页自助**：https://vibedollar.net/account.html（注册 / 验证 / 支付 / 充值全流程）
- **定价页**：https://vibedollar.net/pricing.html
