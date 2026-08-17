# Vibecoding 成功案例知识库 + 独立管线设计方案

> 日期：2026-07-28

---

## 一、搜索源设计

### 1.1 可用搜索源

| 搜索源 | 方式 | 覆盖内容 | 优先级 |
|:------|:----|:---------|:------|
| **Starter Story** | WebSearch `allowed_domains=["starterstory.com"]` | 创始人深度访谈、收入数据、方法论 | P0 |
| **Indie Hackers** | WebSearch `allowed_domains=["indiehackers.com"]` | 独立开发者收入分享、构建日志 | P0 |
| **Product Hunt** | WebSearch `allowed_domains=["producthunt.com"]` | 新产品发布、创始人故事 | P0 |
| **iTunes Search API** | `itunes.apple.com/search?entity=software` | iOS App 信息（名称、价格、评分） | P0 |
| **Google Play** | WebSearch 或 Google Play API | Android App 信息 | P1 |
| **X/Twitter** | WebSearch `allowed_domains=["x.com"]` | 创始人公开收入、build in public | P1 |
| **YouTube** | WebSearch `allowed_domains=["youtube.com"]` | 创始人分享视频（含Starter Story播客） | P1 |

### 1.2 搜索词生成策略

每条搜索应包含三要素：
- **问题域**：what problem（free stuff, class action, invoicing...）
- **产品类型**：what solution（app, saas, chrome extension...）
- **成功信号**：proven success（revenue, MRR, profitable, acquisition...）

---

## 二、案例知识库 Schema

### 2.1 单案例结构

```yaml
# 文件: cases/snag.yaml
id: snag
name: Snag - Zero Dollar Items
status: active  # active / acquired / closed

# 产品信息
tagline: "Find free items near you"
description: "C2C marketplace for free furniture, electronics, home goods"
url: https://snagapp.com
app_store_id: "6755341741"

# 创始人
founder:
  name: Benjamin Chen (Benji)
  age: 20
  background: "NYU student, Economics+Math+Business"
  prev_experience: "45 apps built in 1 year, all failed before Snag"

# 构建信息
build:
  time: "4-5 hours (functional app)"
  tools: ["Cursor", "Claude Code Max", "Figma", "Supabase"]
  team_size: 1
  tech_stack: "iOS native + Supabase"

# 商业数据
business:
  revenue_mrr: 30000  # USD
  timeline: "4 months to $30K MRR"
  pricing: "Subscription $4.99-$9.99/mo, $18.99-$49.99/yr"
  paying_users: 9000
  total_users: "100K+"
  total_revenue: "$80K+"
  app_store_rating: 4.6

# 商业模式
model:
  type: "C2C marketplace + subscription"
  supply_side: "Users post free items"
  demand_side: "Users claim free items"
  monetization: "Paid subscription for full access"

# 获客策略
acquisition:
  primary: ["TikTok UGC creators → Meta paid ads"]
  secondary: ["App Store organic"]
  cold_start: "Founder-led seeding + creator partnerships"

# 方法论要点
methodology:
  core_insight: "Execution speed > idea originality"
  reverse_engineering: "Start with marketing hook, then build product"
  build_pipeline: "Figma → Cursor+Claude → Supabase (4-5h)"
  idea_source: "Sensor Tower + YouTube + Twitter"

# 方法论来源
sources:
  - type: interview
    平台: Starter Story
    url: https://www.starterstory.com/snag
    format: video+podcast
  - type: article
    平台: Biggo Finance
    url: https://finance.biggo.com/news/b93c7feea7e81dc4

# 标签（用于分类筛选）
tags:
  - vibecoding
  - marketplace
  - ios
  - solo_founder
  - subscription
  - ugc_growth
```

### 2.2 索引文件

```yaml
# 文件: cases/index.yaml
cases:
  - id: snag
    name: Snag - Zero Dollar Items
    revenue_mrr: 30000
    category: marketplace
    founder_age: 20
    build_time_hours: 5
    tags: [marketplace, ios, solo_founder]
    sources: [starter_story]
    
  - id: payout
    name: Payout
    revenue_mrr: 20000
    category: utility
    founder_age: 23
    build_time_days: 14
    tags: [utility, ios, hackathon]
    sources: [starter_story]
  ...
```

### 2.3 模式提取

```yaml
# 文件: patterns.yaml
patterns:
  - name: "单一痛点工具"
    description: "解决一个极其具体的问题，不做平台"
    examples: [payout, snag, toneadapt]
    common_traits:
      - "用户能立刻理解价值"
      - "冷启动不需要双边网络"
      - "构建时间短（天级）"
    
  - name: "先验证后构建"
    description: "上线前先做landing page收邮件/预订单"
    examples: [codeguide, payout]
    common_traits:
      - "先用landing page验证需求"
      - "有用户付费后再开发"
      - "大幅降低时间浪费"
  ...
```

---

## 三、独立管线设计

### 3.1 管线流程

```
输入：新产品描述
  │
  ▼
Phase 0: 特征提取
  ├── 识别产品类型 (工具/marketplace/SaaS/内容)
  ├── 识别目标用户画像
  └── 识别核心价值主张
  │
  ▼
Phase 1: 多维搜索
  ├── Starter Story → 直接搜索相似案例
  ├── Indie Hackers → 搜索收入模式
  ├── Product Hunt → 搜索竞品
  ├── Apple App Store → 搜索App信息
  └── X/Twitter → 搜索公开收入数据
  │
  ▼
Phase 2: 案例匹配
  ├── 对比知识库中的成功案例
  ├── 按产品类型/商业模式/目标用户匹配
  └── 输出top-3最相似案例
  │
  ▼
Phase 3: 方案生成
  ├── 推荐商业模式（订阅/付费/免费+广告）
  ├── 推荐构建路径（工具链+技术栈）
  ├── 推荐获客策略（渠道+冷启动）
  └── 收入预测区间（基于相似案例）
  │
  ▼
Phase 4: Grill验证（复用现有Grill层）
  ├── R1 Technical: 能否用现有AI工具构建？
  ├── R2 Behavioral: 用户会付费吗？
  ├── R3 Market: 竞争格局
  ├── R4 User Willingness: 付费意愿
  ├── R5 Acquisition: 获客冷启动
  └── 新增：R6 Viability: 基于知识库相似案例的可行性评估
```

### 3.2 与现有管线的关键区别

| 维度 | 现有管线（需求发现） | 新管线（vibecoding方案） |
|:----|:-------------------|:------------------------|
| **输入** | 产品技术文档 | 产品想法的自然语言描述 |
| **搜索源** | AnySearch (Reddit+Web) | WebSearch定向搜+App Store API |
| **核心机制** | 从Reddit发现未满足需求 | 匹配已知成功pattern |
| **Phase 1** | 根因分析（Reddit搜索） | 多维搜索（案例库+定向搜索） |
| **Phase 2** | 竞品调研（AnySearch general） | 案例匹配（知识库比对） |
| **Phase 3** | 方案生成（自由发挥） | **pattern-guided**方案生成 |
| **输出** | 商业方案+行动方案 | 方案+构建路径+收入预测区间 |

### 3.3 知识库自动更新机制

```
每发现一个新案例 → 
  存入 cases/{id}.yaml →
  更新 index.yaml →
  重新提取 patterns.yaml →
  管线在下一次运行时自动使用新知识
```

---

## 四、已收录案例清单（待充实）

| ID | 产品 | MRR | 创始人 | 构建时间 | 来源 | 状态 |
|:---|:----|:---|:-------|:--------|:----|:----|
| snag | Snag | $30K | Benji (20) | 4-5h | Starter Story | ✅ 已完整 |
| payout | Payout | $20K | Connor (23) | 14天 | Starter Story | 📝 待补全 |
| codeguide | CodeGuide.dev | $42K | CJ | — | Starter Story | 📝 待补全 |
| toneadapt | ToneAdapt | $25K | — | — | Starter Story | 📝 待补全 |
| hassam | (未具名) | $25K | Hassam | — | Starter Story | 📝 待补全 |
| letterly | Letterly | $30K | — | — | Starter Story | 📝 待补全 |
| shipper_now | Shipper.now | $50K | — | — | Starter Story | 📝 待补全 |
| pep_ai | Pep AI | $30K | — | 35天 | Starter Story | 📝 待补全 |
| photo_ai | Photo AI | $100K-$150K | Pieter Levels | — | X/Twitter | 📝 待补全 |
| base44 | Base44 | →$80M收购 | Maor Shlomo | 6个月 | TechCrunch | 📝 待补全 |

---

## 五、实现优先级建议

| 阶段 | 内容 | 工作量 |
|:----|:-----|:------|
| **P0** | 建知识库目录结构 + 补齐Snag完整案例 | ~1天 |
| **P1** | 补齐Starter Story上能找到的案例（8+个） | ~2天 |
| **P2** | 实现新管线搜索层（WebSearch定向 + App Store API） | ~2天 |
| **P3** | 实现案例匹配 + pattern-guided方案生成 | ~3天 |
| **P4** | 实现自动更新机制 + Grill R6 | ~2天 |
