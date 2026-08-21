# 评论级线索接入方案（vibedollar）

> **日期**: 2026-08-21 15:45
> **状态**: 已验证 + 方案审批实施完成（d02aea2，C1/C3 已定）
> **背景**: 用户指出评论区有强购买信号（"这 100% 是我们的客户"——r/SaaS 评论 p4t5cz9），需把评论纳入线索

---

## 一、验证结果（已完成实测）

### 验证 1: 目标评论可精确定位拉取 ✅
```
请求: GET /comments/search?link_id=t3_1vs9ji8&limit=50
命中: p4t5cz9 — "Congrats, how to find or acquire the first 100 customers?"
      作者: TheDaughterOfCain | link_id: t3_1vs9ji8 | subreddit: SaaS
关键: 原始数据带全字段 — id / permalink / parent_id / author / body
     → 评论级精确定位所需字段【全部可用】, 当前解析只是没取
```

### 验证 2: 按关键词搜索评论可用 ✅
```
请求: GET /comments/search?subreddit=SaaS&after={30天}&body=customers&sort=desc
结果: 5 条召回 — 样本 "how did you manage to solve migration of stored customer..."
发现: body 参数规则 —
  单引号短语 body='first 100 customers' → ✅ 正常召回
  无引号单词 body=customers             → ✅ 正常召回
  双引号 body="customers"               → ❌ 422 (FTS 语法, 双引号保留给列名)
  多词无引号 → 需测试 (接入时统一处理: 自动单引号包裹)
```

## 二、方案：管线接入评论搜索层

### 数据流
```
词表词 (word_queue)
  → 现有: search_posts (帖子级) → post_store → product_match 打分 → 帖子线索
  → 新增: search_comments_by_body (评论级, sub+body+时间窗)
       → 评论候选 → LLM 打分 → lead_pool (带 comment_id + permalink) → 评论线索
```

### 改动点（估 40 分钟）

**① ArcticShift `search_comments_by_body` 补字段**（10 分钟）
```python
# 当前只返回: {author, text, link_id, subreddit}
# 补: comment_id (c["id"]), permalink (c["permalink"]), parent_id (c["parent_id"])
out.append({
    "author": c.get("author") or "",
    "text": body[:500],
    "link_id": c.get("link_id") or "",        # 帖子 id (t3_xxx)
    "comment_id": c.get("id") or "",          # 评论 id (回帖定位用)
    "permalink": c.get("permalink") or "",    # 完整评论链接
    "parent_id": c.get("parent_id") or "",    # 上级 (帖子/评论)
    "subreddit": c.get("subreddit") or "",
})
```
**② body 短语处理**（5 分钟）：body_kw 含空格时自动单引号包裹（`'first 100 customers'`），防 422。

**③ 词搜管线接入评论层**（15 分钟）：v3_scheduler run_word_searches 加一档
```python
# 每词: 帖子搜索 + 评论搜索 (评论搜索 sub 用该词命中的 sub 或全词搜)
r_c = prov.search_comments_by_body(sub, kw, limit=5, days=7)
→ 评论候选入打分队列
```
（考虑: 评论搜索预算——每轮词搜 10 词 × 每词 5 评论 = 50 条/轮，LLM 打分成本 +¥0.2-0.5/天）

**④ lead_pool 扩展**（10 分钟）
- 加列: `comment_id TEXT DEFAULT ''`, `permalink TEXT DEFAULT ''`（幂等迁移）
- 评论候选: url=permalink, title=所属帖标题(或截取评论), kw=词
- 查重: 评论用 `UNIQUE(sub_id, comment_id)` 或 url 唯一（permalink 天然唯一）
- vibe_leads 返回加: `comment_id` / `permalink` / `is_comment`（下游精确回帖: praw comment.reply(id=comment_id)）

### 评论线索 vs 帖子线索区分
```
帖子线索: url=/r/sub/comments/{post_id}/{slug}/   is_comment=false, post_id=xxx
评论线索: url=/r/sub/comments/{post_id}/comment/{comment_id}/  is_comment=true,
          post_id + comment_id 双定位
```

## 三、成本与风险

| 项 | 估算 |
|----|------|
| LLM 打分增量 | 每轮词搜 +50 评论候选 → 打分 +¥0.2-0.5/天（当前 ¥2.76/天 → 约 +10-18%）|
| API 调用增量 | 每词 1 次评论搜索（30min 一轮 10 词 → 480 次/天，ArcticShift 免费额度内）|
| 查重风险 | 评论 permalink 唯一 → 无重复入池；同帖多条评论各自独立 |
| 删除/隐藏评论 | 返回 body=[deleted] 已过滤（现有逻辑）✅ |
| ToS | 与帖子搜索同为 ArcticShift 公共数据，无新增风险 |

## 四、实施顺序

1. ① ② provider 补字段 + 短语处理（独立，先做）
2. ③ 词搜管线接入（依赖 ①②）
3. ④ lead_pool 扩展 + vibe_leads 返回（依赖 ③）
4. 生产验证: 跑一轮词搜 → 确认评论线索入池 → 用你给的 p4t5cz9 同类评论核对召回

## 实施状态

- [x] ① ✅ 已实施（comment_id/permalink/parent_id + 单引号包裹）
- [x] ② ✅ 已实施（多词短语自动单引号，双引号 422 规避）
- [x] ③ ✅ 已实施（C1: 帖子结果 sub top3 锚点 → comment_store → FTS 匹配入池）
- [x] ④ ✅ 已实施（lead_pool.comment_id 迁移 + vibe_leads 返回 is_comment/comment_id）

## 实施要点（C1/C3 用户定稿）

- C1: 评论搜索 sub 锚点 = 帖子搜结果 sub（top3）
- C3: 评论候选基础分 50 直入 lead_pool（词命中=强信号，不二次 LLM 打分 → 零增量成本）；title=评论截断；scored_posts 语义由 url 唯一覆盖
- 验证: 采集幂等 / FTS 命中 / 入池（p4t5cz9）/ 单引号不崩 — 全绿
- 生产: 422 为 ArcticShift 限流（本地实测端点可用），词搜 except 兜底，下轮自动重试
