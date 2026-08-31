# 销售障碍客服知识库（objection_kb）设计 — 2026-08-31

## 背景（用户定调）

Andrei 案例暴露 B3 跟进缺陷：泛泛"价值递送"解决不了真实销售障碍（banned 封名 → 无法联系线索用户 → 拒绝成交）。用户要求：

> 从 vibedollar 自订阅（sub278）和竞品贴（comp_01）中找到真实抱怨 → 整合抱怨下的回复（社区解决方案）→ 找到更多解决方案 → 建立完整的"客服知识库" → 解决用户疑问和销售阻碍，而不是泛泛回复。持续优化（数据 → 新条目）。

## 数据源（盘点实证）

| 源 | 数据 | 用途 |
|---|---|---|
| **comp_01 竞品订阅** | 用户对 F5Bot/Syften 等工具的讨论 | **真实抱怨金矿**（现有工具缺陷/被封/定价——vibedollar 潜在客户） |
| **sub278 自订阅** | 需求讨论 + vibedollar 品牌提及（lead_pool 200 rejected 含讨论） | 需求信号 + 品牌障碍 |
| **post_store**（58,273 帖） | 90 天仓库（title/body/url） | 障碍关键词检索 |
| **Arctic Shift comments API** | 帖内评论（按 link_id 查——已验证接口存在） | **社区解决方案**（抱怨下的回复——用户说的"整合这些抱怨下的回复"） |

## 架构

```
objection_kb_builder.py（每周增量——cron 周一）
  ① 采集: comp_01 + sub278 候选 + post_store 障碍关键词命中
     (障碍词: banned/deleted/price/expensive/refund/limit/cannot/
      blocked/no api/steep/overpriced...)
  ② 评论采集: Arctic Shift comments/search?link_id → 帖内回复
  ③ 提取: LLM 判障碍 + 分类 (封号/联系障碍/定价/功能/信任/迁移/数据)
  ④ 整合: LLM 提炼 → {障碍, 社区共识方案, 证据 URL, 来源 sub}
  ⑤ 落表: objection_kb (去重——UNIQUE(objection_hash))
  
B3 增强（followup_sender 起草时）
  ⑥ 匹配: 回复障碍 → objection_kb 同分类条目 → 针对性起草
     (引用社区真实方案——不是泛泛价值递送)
  ⑦ 闭环: 新回复障碍 → 自动入库 (增量优化——用户: 不断优化)
```

## 表结构（marketing.db — objection_kb）

```sql
CREATE TABLE IF NOT EXISTS objection_kb (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,          -- 封号/联系障碍/定价/功能/信任/迁移/数据
    objection TEXT NOT NULL,         -- 障碍描述 (社区原话提炼)
    solution TEXT NOT NULL,          -- 社区共识解决方案
    evidence_urls TEXT DEFAULT '[]', -- JSON: 证据帖 URL
    source_sub TEXT DEFAULT '',      -- 来源 subreddit
    usage_count INTEGER DEFAULT 0,   -- 被 B3 引用次数 (价值证明)
    verified INTEGER DEFAULT 0,      -- 人工确认 (可信条目)
    created_at TEXT NOT NULL
);
```

## 应用（B3 跟进闭环）

- followup_sender 分类 objection 后 → 查 objection_kb（同/近义障碍）→ 起草时带社区真实方案上下文 → **针对性回复**
- 新回复障碍不在库 → 起草后自动入库（待人工 verified）
- usage_count 追踪——被引用越多价值越高（排序展示）

## 首期种子（手工+自动混合）

- 手工：Andrei 案例（banned → 联系障碍 → 私信方案）→ 首条已验证条目
- 自动：builder 首跑（comp_01 + post_store 障碍词检索 → 评论 → 条目候选 → 人工 verified）

## 保密红线

知识库内容 = 社区公开讨论提炼——**公开文案禁含方法论**（vibedollar 侧话术用 public Reddit threads 口径）；知识库本身是内部资产（不入公开仓库文档）。

## 实施清单

1. objection_kb 表（marketing_db 迁移）
2. objection_kb_builder.py（采集→评论→提炼→落表——cron 周跑）
3. B3 增强（起草匹配知识库——针对性回复）
4. 首期种子（Andrei 条目手工 + builder 首跑）
