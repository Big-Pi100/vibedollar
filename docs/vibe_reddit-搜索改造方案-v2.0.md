# vibe_reddit 搜索改造方案（v2.0 设计稿）

> **认知修正（2026-08-15）**：v1.0 基于错误前提——"ArcticShift 只能按 sub 拉帖，sub 是数据来源"。
> 实测发现 `posts/search?query=` 支持 **title+selftext 全文关键词搜索**，sub 只是 API 强制的**搜索范围锚点**。
> 本文档按正确理解重写：**搜索 = 锚点轮询 + query 关键词搜索 + 合并去重**。

---

## 0. 核心认知（一次说清）

### sub 是什么：**搜索范围锚点**，不是数据来源

```
ArcticShift API 强制: query/title/selftext 关键词搜索必须带 subreddit 或 author 锚点
  posts/search?subreddit=X&query=关键词
  = 在 Reddit 全量数据里搜关键词, 但 API 要求声明搜索范围 X

含义:
  - sub 不是"数据来源" (不需要"发现 r/dogs 才能采到狗美容数据")
  - sub 是"搜索窗口" (声明搜哪个范围的帖子, 关键词在全 Reddit 数据里匹配)
  - 用 N 个锚点各搜一次 → 跨 sub 搜索 (合并去重)
```

### 实测证据（2026-08-15）
```
query="dog grooming" + 5 锚点 (SaaS/startups/Entrepreneur/dogs/pets)
→ 15 条命中, 跨 5 个 sub
→ r/SaaS 里也能命中 dog grooming 相关帖 (title+selftext 全文匹配, 不看 sub 归属)
→ r/Dogtraining query="dog grooming" → "How to walk dog while reconditioning harness" 精确命中
```

### 结论：动态 sub 发现**不是必需机制**
- 现有锚点（22 采集 + 112 领域）**覆盖足够广**，query 全文搜索能命中大部分关键词
- "发现精确 sub" 退化为 **可选锚点扩展**（关键词太偏时才补充）

---

## 1. ArcticShift 搜索能力全景（官方 API 文档 + 实测）

| 端点 | 能力 | 锚点要求 |
|------|------|---------|
| `posts/search?query=关键词` | **title+selftext 全文搜索** | ✅ 必须 subreddit 或 author |
| `posts/search?title=关键词` | 仅标题搜索 | ✅ 必须 subreddit 或 author |
| `posts/search?selftext=关键词` | 仅正文搜索 | ✅ 必须 subreddit 或 author |
| `posts/search?subreddit=X&after=...` | 按 sub 拉帖（无关键词，采集用）| subreddit 本身 |
| `comments/search?body=关键词` | **评论全文搜索**（评论=线索！）| ✅ 必须 subreddit/author/link_id/parent_id |
| `subreddits/search?subreddit_prefix=X` | 按名字前缀找 sub | 无 |
| `subreddits/search?subreddit=X` | 按精确名找 sub | 无 |
| `users/search?author_prefix=X` | 按名字前缀找用户 | 无 |
| `users/user_subreddit_interactions` | 作者活跃 sub（画像）| author |

**之前漏掉的关键能力**：`query`（全文搜索）和 `body`（评论搜索）——这两个才是搜索的主力。

---

## 2. 目标架构

### 2.1 联网搜索（collect_reddit 改造）

```
vibe_reddit 联网路径:
  keywords (扩展词/产品词)
    → 锚点轮询: 对每个候选 sub (领域表 112 + 关键词变体补充) 跑
       posts/search?subreddit=X&query=关键词&after=30天
    → 合并去重 (URL)
    → 评论: comments/search?subreddit=X&body=关键词  (评论=线索, 独立拉)
    → 返回
```

**取代**：`fetch_subreddit_posts`（拉全部帖）+ `search_subreddit_by_title`（只 title）——都换成 `query` 全文搜索。

### 2.2 锚点扩展（可选，替代"动态 sub 发现"）

```
关键词太偏、现有锚点搜不到时:
  ① 关键词变体 (规则: 词根/单复数/连写) → subreddit_prefix 搜 sub
  ② 候选 sub 过滤 (min_subscribers + public_description 关键词)
  ③ 新锚点加入轮询
  (仅当 query 搜索 0 命中时触发, 不是每日全量)
```

### 2.3 采集段（每日 cron，维持现状）

```
静态 22 sub 拉帖入库 (数据积累, 查库路径用)
—— 采集不用 query (低频全量, 拉帖即可); 查询用 query (高频精确)
```

---

## 3. 与查库/意图过滤的关系

```
vibe_reddit:
  ① 查库 (posts.db, 零成本) → 命中 ≥1 返回
  ② 未命中 → 联网 (锚点轮询 + query 全文搜索)  ← 本方案改造
  ③ 结果 → 意图过滤 (帖子/评论独立打分, v1.1 已定稿)
```

**意图过滤照常**：query 搜到的帖子也可能相关度参差（SaaS 里搜 dog grooming 命中 AI 工具帖），意图过滤负责从结果里挑"正在等客户的人"。

---

## 4. 落地步骤

| 步骤 | 内容 | 工作量 |
|------|------|--------|
| 1 | provider 加 `search_by_query(subreddit, query, days)`（query 全文搜索）| 小 |
| 2 | provider 加 `search_comments_by_body(subreddit, body_kw)`（评论搜索）| 小 |
| 3 | `_collect_via_arctic_shift` 改为"锚点轮询 + query + 合并去重"| 中 |
| 4 | 锚点扩展（subreddit_prefix 补充，0 命中时触发）| 中 |
| 5 | 测试：dog grooming / note taking / email marketing | 中 |
| 6 | 部署 + 复测 | 小 |

---

## 5. 预期效果

| 查询 | 现状（v2.9.4）| 改造后 |
|------|--------------|--------|
| dog grooming | 靠 "business" 泛词命中 | **query="dog grooming" 精确命中**（r/Dogtraining 等）|
| self hosted note taking | 主题偏离 | **query 全文搜索命中笔记需求帖** |
| email marketing | 只命中 "marketing" | **query 精确命中工具帖** |

---

## 6. 风险与取舍

| 风险 | 应对 |
|------|------|
| query 模糊匹配（SaaS 里搜 dog 命中 AI 帖）| 意图过滤兜底（v1.1）+ 锚点选相关 sub |
| 限流（锚点多 → 请求多）| 锚点 ≤5 个/词 + 2s 间隔 + 15s 重试 |
| 评论搜索 body 参数限流 | 评论搜索独立开关（需要时再开）|
| 锚点扩展触发频繁 | 0 命中才触发 + 结果缓存（discover_subs 表）|

---

## 7. 方案演进记录

| 版本 | 前提 | 结论 |
|------|------|------|
| v1.0 | sub 是数据来源，必须动态发现 | 复杂：discover_subs 表 + 反馈闭环 |
| **v2.0** | **sub 是搜索锚点，query 全文搜索** | **简单：锚点轮询 + query 合并，发现退化为可选扩展** |
