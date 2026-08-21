# 评论线索 + Reddit 回复 Skill — 综合评估报告

> **日期**: 2026-08-21 16:45
> **性质**: 评论级线索接入方案落地核实 + Reddit 回复 Skill 方案评估（上下游串联）
> **状态**: 评论线索已实施；Skill 部分【已归档】（2026-08-21 用户决策: 不做触达，只卖线索）

---

## 一、总览

```
评论级线索（发现层）               Reddit 回复 Skill（行动层）
comment-leads-plan ✅已实施  ──>   reddit-reply-skill-plan 📋待执行
  comment_store + FTS                读线索（post_id/comment_id/permalink）
  _match_comments → lead_pool        praw 定位 → LLM 草稿 → 提交
  vibe_leads 返回 is_comment         客户自己账号 + 凭据 env
       │                                   │
       └──────── 上下游衔接：vibe_leads 字段 → Skill 直接消费 ────────┘
```

**结论**：
- 评论线索方案 ①②③④ 已全部落地（超预期：post_id、独立 comment_store、评论 FTS）
- Skill 方案架构决策正确、可批准执行；评论级依赖（comment_id 等）已就绪
- **1 个实质问题待修（N1：评论线索无 LLM 打分 + 无去重）** + 1 个流程缺口（R2：contacted 回写 id 体系）

## 二、评论线索落地核实（全部 ✅ + 1 ⏳）

| 方案项 | 实现位置 | 判定 |
|--------|---------|------|
| ① 评论字段（comment_id/permalink/parent_id）| arctic_shift_provider L293-331（含 permalink 兜底拼装）| ✅ |
| ② body 短语处理 | comment_store FTS（post_store）| ✅ |
| ③ 词搜管线接入评论层 | comment_store 表 + product_match `_match_comments` | ✅ 超预期（独立表）|
| ④ lead_pool 扩展 + vibe_leads 返回 | lead_pool.comment_id + is_comment/comment_id/post_id | ✅ 超预期 |

### ⏳ N1（实质问题）：评论线索无 LLM 打分 + 无去重

**现状**: `_match_comments` 匹配后直接 INSERT lead_pool——score 硬编码 50、未写 scored_posts、未走 LLM 打分

**影响**:
1. 质量不可控: 50 分固定未验证 → 无关评论也入池 → 用户评分负担增加
2. 重复匹配浪费: 无水位/去重 → 每 30min 全量重复匹配已入池评论（UNIQUE 兜底但白跑查询）
3. 与方案数据流不符: 方案设计"评论候选 → LLM 打分 → lead_pool"，实现跳过打分

**修复建议**: 评论候选走 LLM 打分（或词命中加权）；已入池评论写 scored_posts / 记 comment_id 水位

### ✅ 已排除
```
N3: post_id 提取对评论 URL 正确（/comments/ 后取 post_id）✅
comment_store FTS 双写幂等 / UNIQUE(sub_id,url) 覆盖评论查重 ✅
```

## 三、Reddit 回复 Skill 方案评估（✅ 可批准）

### 优点
```
1. 发帖下沉客户 agent — vibedollar 不碰凭据/不代发（ToS 合规、账号责任归零）
2. 与线索体系无缝衔接 — post_id/comment_id/permalink 正是评论线索字段
3. 合规硬规则完整 — 频率 1条/5min + 10条/日、不批量、时效 14 天、禁裸广告、记录可删、凭据只 env
4. 草稿约束正确 — "提供价值 → 产品自然融入"非推销
5. 测试先行 — 小号 + 本地脚本 + 测试后删除
```

### 🟠 R2（流程缺口，需补进 Skill 文档）
```
"标记 contacted"回写闭环未定义:
  vibe_mark_leads 的 lead_ids = delivered_log.id
  Skill 输入来自 lead_pool.id — 两个 id 体系不同
正确流程: 评分通过 → vibe_delivered 取 delivered id → 回复后 vibe_mark_leads(contacted)
建议: Skill 文档明确此链路（或加"按 lead_pool id 标记"能力）
```

### 🟡 细节补充（3 处）
```
1. script app 的 reply scope: script 凭据直连 scope 受限，需测试确认能否 reply
   （不行则 web app + OAuth）
2. markdown 转义: praw reply 用 markdown，草稿生成注意格式
3. 时效 14 天: 写进 Skill 流程（不只合规表）
```

## 四、综合行动项

| # | 项 | 归属 | 优先级 | 状态 |
|---|----|------|--------|------|
| 1 | **N1 修复**: 评论线索 LLM 打分 + scored_posts/水位去重 | 评论线索补充 | 🔴 本周（Skill 执行前）| ⏳ 待审批 |
| 2 | **R2 补文档**: Skill 回写 contacted 用 delivered id | Skill 方案 v2 | 🟠 与 Skill 同批 | ⏳ 待审批 |
| 3 | Skill 执行: 凭据 → 测试脚本 → Skill → 端到端 | Skill 实施 | 📋 | 待用户凭据 |
| 4 | 测试确认 script app reply scope | Skill 实施 | 📋 | 执行时 |

**依赖关系**: 1 → 2 → 3（N1 影响评论级线索质量，Skill 评论级回帖前应先修；R2 是 Skill 文档必补项）

## 审批

- [ ] N1: 评论线索 LLM 打分 + 去重（scored_posts / 水位）
- [ ] R2: Skill 文档补 contacted 回写链路（delivered id）
