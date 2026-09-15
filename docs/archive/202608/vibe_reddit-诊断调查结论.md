# vibe_reddit 诊断报告调查结论（v2）

> 针对 E:\test\vibedollar-vibe_reddit-诊断报告.md 的根因调查
> 调查时间：2026-08-15 ｜ 调查方式：代码审查 + 本地复现 + 生产验证

---

## 诊断报告 5 项问题 → 根因确认

| # | 诊断问题 | 根因 | 确认方式 |
|---|---------|------|---------|
| 1 | **多词查询 6/8 返回 0 帖**（含无关对照组）| **AnySearch 免费配额耗尽**：`user_daily_quota_exhausted` 返回错误文本，被当搜索结果解析 → 0 帖 | ✅ 本地复现：anysearch() 返回 `"user_daily_quota_exhausted\nYou have reached today's free quota limit..."` |
| 2 | **返回无关帖 + Re: 前缀**（#6 r/funny 病毒帖、#9 Re: 讨论串）| **reddit_comment 结果被当帖子解析**：anysearch 把 reddit_post + reddit_comment 两种格式混在一起，`parse_search_results` 用帖子格式（`### N. title`）解析 → 评论条目被错误标成 posts | ⚠️ 代码确认（配额耗尽无法抓原始格式，但 Re:/subreddit 空/score 对不上与"评论当帖子"完全吻合）|
| 3 | **subreddit 字段恒空** | 同 #2：评论结果无 subreddit 元数据 → 走 URL 兜底 → 评论 URL 非 reddit.com 或格式不符 → 空 | ⚠️ 同上 |
| 4 | **浮点精度误判 Insufficient credit**（0.2999999999999998）| 扣费 SQL `credit_usd >= cost` 浮点比较。诊断时代码无 round；**当前代码已 round(cost,6)**，本地模拟无法复现（均向上偏），但 SQL 浮点比较隐患仍在 | ⚠️ 当前代码已缓解，未完全消除 |
| 5 | **max_results=1 返回 2 帖** | **max_results 是软上限**：clamp 逻辑按"帖子+评论线索总量"裁剪，帖子数可能超 max_results（有评论的帖）| ✅ 代码确认：`leads_budget = max_results * (1 + MAX_COMMENTS)` 但帖子循环内补评论 |

---

## 核心根因（一句话）

**AnySearch 免费配额每日耗尽（约 5980 次/轮采集用光）→ vibe_reddit 联网搜索拿不到真实结果 → 召回 0 或兜底垃圾结果。** 评论当帖子 + subreddit 空是 AnySearch 结果格式混用的解析缺陷；浮点是次要隐患。

---

## 为什么采集正常但 vibe_reddit 召回 0？

| 场景 | 数据源 | 状态 |
|------|--------|------|
| **每日采集**（cron）| **ArcticShift**（免费无限，非 AnySearch）| ✅ 正常（10980 帖入库）|
| **vibe_reddit 联网搜索** | **AnySearch**（免费每日配额）| ❌ 配额耗尽 → 0 |

**架构矛盾**：采集已迁移到 ArcticShift，但 vibe_reddit 的联网搜索仍走 AnySearch（配额瓶颈）→ 采集有数据，查询无结果。

---

## 修复方案（3 个，供审批）

### 方案 A：vibe_reddit 联网搜索接 ArcticShift（推荐，治本）
- **改**：vibe_reddit 联网路径从 AnySearch 切到 ArcticShift（`fetch_subreddit_posts` + `fetch_post_comments`）
- **优点**：免费无限、无配额瓶颈、与采集同源（数据质量一致）、评论=线索资产直接可得
- **代价**：无全局关键词搜索（ArcticShift 按 sub 拉）→ 用"关键词→sub 映射"（现有 HIGH_SIGNAL_SUBREDDITS）+ product 扩展词匹配 sub
- **影响**：召回恢复稳定（近 30 天各 sub 数据全量可搜）

### 方案 B：修复 AnySearch 解析 + 错误检测（治标）
- **改 1**：`parse_search_results` 识别 `user_daily_quota_exhausted` 等错误文本 → 明确报错（不静默 0）
- **改 2**：reddit_comment 结果用 `_parse_comment_results` 解析（不混入 posts）
- **优点**：改动小、AnySearch 有结果时质量提升
- **缺点**：**配额耗尽时仍 0**（治标不治本，每天 5980 次采集配额根本不够）

### 方案 C：A + B 组合（推荐）
- vibe_reddit 联网主走 ArcticShift（A），AnySearch 作为补充（B 修复解析）
- 兜底：AnySearch 配额耗尽 → 自动切 ArcticShift（多渠道容错）

---

## 附：浮点修复（独立小项）

```sql
-- 扣费比较改为整数分 (消除浮点):
UPDATE api_keys SET credit_usd = credit_usd - ? 
WHERE api_key=? AND ROUND(credit_usd * 100) >= ROUND(? * 100)
```
或 Python 侧 `int(round(credit*100)) >= int(round(cost*100))` 预检 + SQL 兜底。

---

## 待审批

**请选择修复方案**：A（ArcticShift 接入）/ B（AnySearch 修复）/ C（组合，推荐）/ 或先只修浮点 + max_results 语义。
