# vibedollar 营销数据底座架构设计（2026-08-28）

> 定位：为 **SEO/GEO 内容 + 敲门砖邮件** 准备素材的营销数据底座
> 核心：素材层走 **vibedollar 公网 MCP 订阅**（现有内部营销测试账号）；信息源插件仅补案例故事静态字段
> 前置：数据质量调查见 `knowledge-data-quality-audit-20260828.md`
> 状态：**设计定稿（用户全部拍板 ✅），待实施**——见 §七 实施清单

---

## 〇、架构红线（用户定稿 2026-08-28）

### 🔴 订阅/素材操作必须走公网 MCP，严格按 vibedollar-skill，禁止直连数据库

```
❌ 禁止: 直接 import mcp_server._init_db() / db_conn() 操作 product_subs/lead_pool
        (现状: scripts/merge_case_to_sub.py L25/L49 直连 PG — 违规, 需改造)

✅ 必须: 通过公网 MCP 端点 https://mcp.vibedollar.net/mcp
         Authorization: Bearer <api_key> (SKILL.md L40/L64)
         严格按 publish/vibedollar-skill/SKILL.md 工具约定:
           vibe_subscribe / vibe_list_subs / vibe_leads / vibe_submit_score
```

**适用范围**：
- **素材核心层（候选帖/专属词/热度内容）→ 只走公网 MCP**（营销账号订阅 + vibe_leads 领取）
- **订阅生命周期**（vibe_subscribe / vibe_list_subs / vibe_unsubscribe）→ 只走公网 MCP
- **案例库文件**（knowledge/cases YAML 读写）→ 本地文件操作，不受此限（非 DB）
- **信息源采集插件**（StarterStory/whatlaunched 等抓网页补案例故事）→ 本地采集写 YAML，不受此限

**理由**：候选帖/词/热度是生产数据（lead_pool/product_keywords 在 VPS PG）——本地直连绕过 MCP 鉴权/限流/闸门/计费链路；SKILL 是唯一受支持接入契约。采集/文件层与素材层隔离。

---

## 一、定位与素材全景（目标对齐）

### 1.1 数据底座 = 两层

```
┌─ 素材层（核心——走公网 MCP）──────────────────────┐
│  vibedollar 订阅 → 候选帖/专属词/热度内容         │
│  (营销账号订阅产品 → lead_pool 自动积累 → 领取)    │
├─ 案例故事层（辅助——本地文件）───────────────────┤
│  knowledge/cases 案例库 (产品故事/背景)          │
│  + 邮箱 (EmailEnrich, 冷门轨门槛)               │
└─────────────────────────────────────────────────┘
```

### 1.2 六-f 素材源映射（marketing-plan L206-212）

| 六-f 素材源 | 实现方式 | 走 MCP？ |
|---|---|---|
| ① **候选帖**（lead_pool 高分帖 score≥90 + heat）| 营销账号订阅 → vibe_leads 领取（现有能力）| ✅ 是 |
| ② **专属词**（product_keywords tail 词）| **订阅自动生成**——订阅建立时系统建词表（无需额外设计）| ✅ 是（随订阅）|
| ③ **热度内容**（领域热度帖/评论）| 订阅 vibedollar 产品（我们自身）→ 按**热度+相关性综合排名**选材 | ✅ 是 |
| 案例故事（knowledge/cases）| 信息源插件补全 L2（StarterStory 六区块等）| ❌ 否（本地文件）|
| 邮箱（冷门轨门槛）| EmailEnrichProvider（官网/contact/Terms/GitHub 探测）| ❌ 否（本地采集）|

**用户定稿说明**：
- **候选帖**：用 vibedollar 公网 MCP 订阅，走现有内部营销测试账号（mkt_01~10 等）
- **专属词**：走 MCP 订阅即自动生成——**无需额外设计**（订阅产物）
- **热度内容**：订阅 vibedollar 产品（我们自身），订阅的帖子中按**热度+相关性综合排名**进行创作

---

## 二、素材层设计（核心——走公网 MCP）

### 2.1 数据流

```
营销账号 (mkt_01~10 内部测试)
  │ vibe_subscribe(product)
  ▼
vibedollar 生产管线 (VPS)
  ├─ 专属词 product_keywords (订阅自动生成 — 40词+每日优化)
  ├─ 候选帖 lead_pool (词驱动 FTS 匹配 + LLM 打分 score≥20 入池)
  └─ 热度 heat (post_store score/comments — R31b)
  │
  │ vibe_leads(subscription_id, limit) — 领取 (含 body/heat/kw/kw_type)
  ▼
素材采集器 (MaterialCollector — LLM 循环接入 MCP)
  ├─ 候选帖素材: 领取 score≥90 高分帖 (痛点证据)
  ├─ 专属词素材: vibe_list_subs 状态 + 词表 (SEO 骨架)
  ├─ 热度内容: 订阅 vibedollar 自身 → 热度+相关性综合排名选材
  └─ LLM 评分回灌: agent 自己 LLM 打分 → vibe_submit_score
       ├─ relevant → delivered_log + 素材库 (双副本)
       └─ irrelevant → 词降权 → 词表优化 → 候选更准 (闭环)
  └─ 滚动替换: 数据足够 → vibe_unsubscribe → 腾位 → 下个产品
  │
  ▼
素材库 (data/materials/{product_id}/ — 落盘 JSON)
  ├─ posts.json      (候选帖: id/title/body/score/heat/subreddit/kw)
  ├─ keywords.json   (专属词: tail 词清单)
  ├─ hot_content.json (热度内容: 领域热帖/评论, 综合排名)
  └─ meta.json       (产品/订阅/轨道/来源溯源)
  │
  ├─→ SEO 单产品垂直文生成器 (六-f: 词骨架+帖证据+案例故事)
  └─→ 敲门砖邮件生成器 (六-f: 候选帖需求证据 + 邮箱)
```

### 2.2 热度内容综合排名（用户定稿）

```
排名分来源（明确 — 用户定稿 2026-08-28）:
  ⚠️ 不用 vibe_leads 返回的 score（交还模式下 = 赞数, 失真 — 138 实测方向不稳定）
  ✅ 用 agent 自己 LLM 评分（读 title+body 判的相关度分 0-100）

流程: vibe_leads 领取（返回 score 可能=赞数, 忽略）
      → agent LLM 读 title+body → 相关度分（排名依据）
      → 素材落盘用 agent 分 → RANK 排名
      → vibe_submit_score 回传（评分必做 + 回灌优化）
```

```
订阅 vibedollar 产品(我们自身) → 候选帖按用途分场景排名:

  # 场景 A: SEO 证据帖选材 (score 主导 — 相关度优先)
  RANK_SEO = {"score": 0.7, "heat": 0.2, "comments": 0.1}
  # → 高相关低热度帖排前 (痛点证据优先, 热度佐证)

  # 场景 B: 热度二次创作选材 (用户修正: score 过滤真需求 → 其内热度排序)
  RANK_CREATE = {"score": 0.5, "heat": 0.3, "comments": 0.2}
  # → 先按 score(真需求) 过滤 → 真需求内按热度排
  #   = 学"真需求如何表达吸引人" (非泛泛热帖)
  # 例: "I have 0 customers, what am I doing wrong?"(真需求高共鸣)
  #   vs "How I scaled to 100 clients"(成功故事 — 非真需求, 过滤)

  # 场景 C: 敲门砖佐证选材 (均衡 — 真需求+有讨论)
  RANK_EMAIL = {"score": 0.5, "heat": 0.3, "comments": 0.2}

  # 归一化: 每维 (值-min)/(max-min) → 0-1 → 加权求和
  # score = agent 读 title+body 判的相关度分 (非 vibe_leads 返回的赞数)
  # heat/comments = post_store 热度字段 (R31b)
  # 依据: 138 手动评分实测 heat(赞数) 与相关性方向不稳定
  #       (irrelevant avg heat 19 > relevant 13) → 热度只能辅助不能主导
```

### 2.2b 订阅产品描述（vibe_subscribe product 参数）

**要求（用户定稿）**：product 参数传 **4000 字产品描述**，不只产品名。

```
现状: vibe_subscribe 仅校验 len(product) >= 3 — 无上限, 可传长描述 ✅
     订阅后 desc_fetch 异步抓官网 → product_en + sd_json (兜底)
问题: 若官网无 tagline/域名探测失败 → product_en 退回产品名 → 打分上下文贫瘠
要求: MaterialCollector 订阅时 product = 完整产品描述 (≤4000 字符)

示例:
  ❌ product="vibedollar"
  ✅ product="vibedollar is a Reddit lead generation tool for indie hackers and
      SaaS founders. It continuously monitors Reddit for posts and comments where
      people actively look for a solution like yours, scores them for relevance,
      and delivers qualified leads with why-it-matches annotations. Target users:
      indie founders who want to find first customers, B2B SaaS marketers who
      need demand signals, agencies doing outreach. Pain points: cold outreach
      without targeting, no visibility into where their buyers complain..."

效果: 词表初始化/LLM 打分/供需侧写 全部基于完整描述 — 候选帖质量显著提升
     (desc_fetch 官网 tagline 仍作为补充, 但不再依赖)
```

### 2.3 素材采集器接口（MaterialCollector）

```python
# case_sources/material/collector.py
class MaterialCollector:
    """素材采集器 — LLM 循环接入公网 MCP (用户定稿 2026-08-28)
    
    不是简单脚本调 MCP — 是 agent 用自己的 LLM 驱动的完整循环
    (对齐 vibedollar-skill: "your agent judges relevance with its own LLM;
     you pay only for leads scored relevant")
    """
    def __init__(self, api_keys: list[str]): ...   # 营销账号 key 池
    def subscribe(self, product_desc, enable_competitor_kw=True) -> int:
        # vibe_subscribe(product=完整描述 ≤4000 字符 — §2.2b)
        ...
    def claim_leads(self, sub_id, limit) -> list:  # vibe_leads (含 body/heat)
        ...
    def llm_score(self, leads) -> list[dict]:      # agent 自己 LLM 打分 (读 body 判相关)
        ...
    def submit_score(self, scores) -> dict:        # vibe_submit_score (回传)
        ...
    def save_material(self, product_id, leads) -> None:  # 保存素材落盘
        ...
    def unsubscribe(self, sub_id) -> dict:         # vibe_unsubscribe (数据足够后退订)
        ...
```

### 2.3b 素材采集流程（用户定稿：LLM 循环接入 MCP，评分必须）

```
LLM 循环 (agent 自己的 LLM 驱动 — 完整闭环):

  vibe_subscribe(产品, product=完整描述 ≤4000 字符)
    → vibe_leads(领取候选, 含 body/heat)
    → LLM 打分 (agent 读 body, 判 relevant/irrelevant + score 0-100)
    → vibe_submit_score(回传评分 — 必须执行, 走公网 MCP)
    → 保存素材 (相关度分 + 候选落盘 data/materials/{pid}/)
    → 候选收集足够 → vibe_unsubscribe(退订腾位)
    → 下个产品 (滚动循环)
```

**机制要点（缺陷 1/2 澄清——用户裁决"非冲突，评分必须"）**：
- **LLM 循环**：评分是 agent 自己的 LLM 做的（SKILL 契约）——系统只是采集+预打分，agent 是判定者
- **交还判定无影响**：_has_user_scoring≥3 → 系统不预打分（raw 入池）——**agent 反正自己打分，交还只是"系统少做一步"，不存在"无评分"状态**
- **营销账号候选 = 内部营销用途**——敲门砖/SEO/素材采集是同一批消费者，素材采集=营销流程消费候选=目的本身（非冲突）
- **vibedollar 按 product（subscription_id）隔离**，非按账号——comp_01 混竞品监控+自订阅正确
- **滚动替换**：订阅容量满不是问题——收集足够数据后退订腾位，下个产品继续（非一次性占满）

### 2.3b-2 澄清（agent review Q2/Q3 处理——用户定稿）

**Q2：滚动替换 vs 每日刷新（退订后素材从哪来）**
```
修正: 素材采集 = "收集足够 → 退订 → 换下个产品" 的滚动模型,
      非"每日刷新同一订阅"。
  - 每个产品: 订阅 → 领取评分 (LLM 循环) → 素材积累到可用量
    (如 score≥90 相关帖 ≥10 条 或 词表/热度数据齐) → 退订
  - 素材库 = 各产品已收集的快照 (不依赖订阅持续活跃)
  - 新素材需求 → 新订阅/重订阅该产品 (重新积累) 或换新产品
  - 每日刷新改为"按需": 当某产品素材不足时重订阅补充,
    非定时全量重领 (避免退订后断供 + 控制配额)
结论: 滚动替换与素材充足性由"退订阈值"保证 — 退订前素材必须够用
```

**Q3：自订阅评分语义（用户澄清——2026-08-28 二轮修正）**
```
修正理解: 热度二次创作学习的是"真需求"如何表达吸引人——
  不是泛泛的"热帖创作技巧"。

  例: "How I scaled my lead gen agency to 100 clients"(成功故事)
    vs "I have 0 customers, what am I doing wrong?"(真需求, 共鸣强)
  → 后者才是要学的: 真需求的高共鸣表达

Q3 张力不存在:
  自订阅评分 = 判"是否真需求"（agent 读 title+body）
    → irrelevant = 非真需求（成功故事/广告/无关）→ 降权该词
      → 词表聚焦真需求 ✅ 方向与素材目标一致（非冲突）
    → relevant = 真需求 → 素材
    → 素材内按热度（heat/comments）排序
      = "真需求被如何表达吸引人" —— 六-f ③ 正确语义

结论: 自订阅评分【正常降权】（不需 hot_content 跳过——P1 撤销）
      降权把非真需求词降掉 → 候选更聚焦真需求 → 素材质量提升
```

### 2.3c 配额预算（用户定稿：pro 3000/月，每日 Top N 评分要预算）

```
每个营销账号 pro = 3000 条/月配额 (relevant 才计费)
→ 每日评分预算 ≈ 3000 / 30 ≈ 100 条/日/账号
→ 素材采集评分量 ≤ 预算上限 (超标需降频/分流/退订控制)

预算公式:
  daily_budget = floor(quota_monthly / 30)          # 100 条/日/账号
  claim_n = min(limit, daily_budget - today_used)   # 领取/评分量受预算约束
  多账号分摊: 冷门 8 账号 + 热门 2 账号 + comp_01
    → 每日总预算 ≈ 11 × 100 = 1100 条评分容量 (理论)
    → 实际按素材需求控制 (通常远小于预算 — 素材 Top N 而非全量)

注意: vibe_leads 领取候选免费 (不扣配额); 只有 vibe_submit_score
      relevant 才计费 → 预算约束的是"评分通过数"而非领取数
```

### 2.3d 素材采集 cron 调度（用户定稿 2026-08-29）

```
部署: VPS (24h 在线, 素材落 VPS) — cron: 0 6 * * * (每日 1 次)
入口: python -m case_sources.material.scheduler
  [--dry-run 预览 / --keyfile 营销账号 key]

待采集队列 (data/materials/.queue/products.json):
  [{"desc": "完整描述≤4000", "track": "outreach|seo|hot_content",
    "sub_id": 123, "api_key": "vibedollar_mkt_01_...",  ← 所属账号 key (多账号调度)
    "threshold": {"relevant": 10, "score90": 5}}]
  → 由 merge_case_to_sub 填充 (产品→订阅 — 按负载分配 10 账号), scheduler 读取执行
  → api_key 缺省 → 用默认 key (env/keyfile — 单账号向后兼容)

调度逻辑 (滚动替换 §2.3b-2 Q2):
  ① 遍历队列: 素材已足够 (relevant≥10 + score90≥5) → 退订腾位
  ② 未足够 → 采集一轮 (领取→LLM 评分→落盘 — 预算约束 §2.3c)
  ③ 预算用完 (100/日/账号) → 停止本轮
  ④ 日志: data/materials/.schedule.log (采集/退订/预算记录)

滚动阈值 (用户定稿 2026-08-28):
  relevant ≥10 且 score≥90 ≥5 条 → 退订换下个产品
  (素材库保留快照 — 不依赖订阅活跃)
```

### 2.4 账号分配方案（用户定稿 2026-08-28）

| 账号 | 数量 | 用途 | 现状核实 | 容量 |
|---|---|---|---|---|
| **mkt_01~08**（冷门）| 8 | 冷门轨敲门砖邮件（有邮箱新品）| **75** 订阅 active（实测 2026-08-28），new 6323 | pro×8 = 80 订阅上限 |
| **mkt_09~10**（热门）| 2 | 热门轨 SEO（StarterStory 成熟产品）| 20 订阅 active，new 298 | pro×2 = 20 订阅上限 |
| **comp_01**（自订阅）| 1 | **热度内容素材**（订阅 vibedollar 自身→领域热帖）| 9/10 订阅——**1 空位现成** | pro = 10 订阅上限 |

**自订阅实施**（✅ 已确认 comp_01 加 1 订阅）：
```
账号: comp_01 (竞品监控 — GummySearch/Syften/F5Bot = Reddit 监控竞品)
产品: vibe_subscribe(product="reddit lead generation tool for indie hackers
      and SaaS founders" + 完整描述 ≤4000 字符 — §2.2b)
→ 候选帖 = reddit lead gen 领域热度内容 → RANK_CREATE 排名 → 二次创作选材
理由: 与现有竞品监控语义一致 (vibedollar 的竞品领域 = 领域热度内容)
      1 空位现成, 无需新账号
注: 同账号混用不是问题 — vibedollar 按 product (subscription_id) 隔离,
    非按账号 (用户定稿 2026-08-28)
```

**不需要账号的采集**（本地抓取，不占订阅）：
- 邮箱采集（EmailEnrichProvider）— 本地抓官网
- 案例故事（StarterStory 六区块）— 本地抓网页
- 交叉验证（Growjo）— 本地调 API

### 2.5 与案例故事层的合成

```
素材库 data/materials/{product_id}/  ← MCP 领取 (候选帖/词/热度)
  + knowledge/cases/{id}.yaml       ← 本地 (案例故事 L2)
  + data/source_lists/{id}.json     ← EmailEnrich (邮箱)
        ↓
  MaterialBundle (合成):
    {product, track, keywords[], posts[](score≥90), hot_content[],
     story(案例), email, source_meta}
        ↓
  SEO 垂直文生成器 / 敲门砖邮件生成器
```

---

## 三、案例故事层（信息源插件——辅助，本地文件）

> 素材层已覆盖六-f 核心（候选帖/词/热度）；案例故事层仅补"产品背景/故事"（SEO 文的案例佐证 + 敲门砖的开场身份）。

### 3.1 分层字段模型（L1/L2/L3——核实各源能力后）

**核心原则**：统一 schema 无法被所有源填满（实测每个源只填 2-4 字段）——三层字段模型，空字段不落盘。

```
┌─ L1 核心层 (所有源必填, 少字段) ──────────────────┐
│  {id, name, url, source_meta}                  │
├─ L2 增强层 (按源能力可选, 非空才写, 每字段带来源) ──┤
│  description / revenue_mrr / founder /         │
│  monetization / growth / tools                 │
├─ L3 邮箱层 (冷门轨门槛, 独立采集) ────────────────┤
│  email: {value, source, verified, fetched_at}  │
└────────────────────────────────────────────────┘
```

### 3.2 目录结构（独立目录 `case_sources/`）

```
E:\vibedollar\
├── case_sources/
│   ├── __init__.py                  # 注册表: get_case_providers()
│   ├── base.py                      # CaseSourceProvider 抽象 (L1/L2)
│   ├── schema.py                    # L1/L2/L3 字段模型
│   ├── starterstory_provider.py     # Starter Story 六区块 (热门故事, P0)
│   ├── whatlaunched_provider.py     # whatlaunched JSON-LD (冷门①, P1)
│   ├── producthunt_provider.py      # Product Hunt (冷门②, P1)
│   ├── sidehunt_provider.py         # Sidehunt (冷门③, P2)
│   ├── indiehackers_provider.py     # Indie Hackers 叙事 (P1)
│   ├── failory_provider.py          # Failory 叙事 (P1)
│   ├── growjo_provider.py           # Growjo revenue 交叉验证 (P2)
│   ├── email_enrich.py              # EmailEnrichProvider (冷门轨门槛, P1)
│   ├── fetchers/                    # 公共抓取 (HTTP/限流/重试 + 提取)
│   │   ├── http.py
│   │   └── extract.py
│   ├── material/                    # 素材层 (走公网 MCP — 核心)
│   │   ├── collector.py             # MaterialCollector (MCP 客户端)
│   │   └── ranking.py               # 热度+相关性综合排名
│   └── pipeline.py                  # 编排: 案例故事 + 素材 → MaterialBundle
├── data/
│   ├── materials/{product_id}/      # 素材库 (候选帖/词/热度/合成 bundle)
│   ├── source_lists/                # 冷门轨待订阅清单
│   └── starter_story_businesses.json
├── knowledge/cases/                 # 案例库 (插件写回 L2 + source_meta)
└── scripts/merge_case_to_sub.py     (改造 → 走公网 MCP, 红线)
```

### 3.3 插件清单与能力矩阵

| 插件 | 数据 | L1 | L2 字段 | L3 邮箱 | 轨道 | 优先级 |
|---|---|---|---|---|---|---|
| **StarterStoryProvider** | 516 slugs | id/name（url 缺）| description/revenue(估算)/founder名/growth/monetization/tools | ❌ | 热门故事 | P0 |
| **WhatLaunchedProvider** | 新品 JSON-LD 45+ | id/name/**url** | description | 需官网探测 | 冷门① | P1 |
| **ProductHuntProvider** | 新品 | id/name/**url** | description/tagline/upvotes | 需官网探测 | 冷门② | P1 |
| **SidehuntProvider** | launches | id/name/**url** | — | 需官网探测 | 冷门③ | P2 |
| **IndieHackersProvider** | 产品页 | id/name/**url** | description/founder 叙事 | 部分 | 叙事补充 | P1 |
| **FailoryProvider** | 故事 | id/name/**url** | founder 背景 | — | 叙事补充 | P1 |
| **GrowjoProvider** | 年收入 | id/name/**url** | annual revenue→revenue_mrr | 有(Contacts API) | 交叉验证 | P2 |
| **EmailEnrichProvider** | 官网/contact/Terms/GitHub | — | — | **多路径探测+验证** | **冷门轨门槛** | P1 |

---

## 四、轨道门槛逻辑（邮箱 + 素材能力）

```
信息源插件 → L1 (id/name/url) + 案例故事 (L2)
  │
  ├─ L3 邮箱采集 (EmailEnrich): 有邮箱?
  │    ├─ 有 ✅ → 冷门轨候选 (敲门砖邮件: 邮箱 + 候选帖需求证据)
  │    └─ 无 ❌ → 热门轨候选 (SEO 垂直文: 候选帖 + 词 + 案例故事)
  │
  └─ 轨道绑定:
       冷门 = 有邮箱新品 (whatlaunched/PH/Sidehunt) → 敲门砖
       热门 = StarterStory (67% 达标) + 无邮箱新品 → SEO
```

**修正**：分轨靠"邮箱有无"为主 + revenue 为辅（冷门轨本质=能触达的早期产品；热门轨=有素材可写的成熟产品）。

---

## 五、与现有管线的接入（含 MCP 边界）

```
┌─ 素材层 (只走公网 MCP — 架构红线) ────────────────┐
│ MaterialCollector (营销账号 key 池)              │
│   ├─ vibe_subscribe(产品) → 订阅 → 候选自动积累    │
│   ├─ vibe_leads() ← 领取候选帖 (score≥90 + heat)  │
│   ├─ vibe_list_subs() ← 订阅/候选状态             │
│   └─ vibe_submit_score() ← 评分回灌               │
│   鉴权: Authorization: Bearer <key> (SKILL.md)    │
└───────────────────────────────────────────────────┘
            │ 素材库 (data/materials/)
            ▼
┌─ 案例故事层 (本地文件) ───────────────────────────┐
│ 信息源插件 → knowledge/cases L2 + EmailEnrich L3  │
│   (StarterStory 六区块 / whatlaunched / PH ...)   │
└───────────────────────────────────────────────────┘
            │
            ▼
      MaterialBundle 合成 → SEO 垂直文生成器 / 敲门砖邮件生成器
```

**改造点（违规模块）**：
```python
# ❌ scripts/merge_case_to_sub.py L25/L49 — 直连 PG, 违规模块
# ✅ 改为: MaterialCollector (MCP 客户端) — vibe_list_subs 查负载 / vibe_subscribe 建订阅
```

---

## 六、实施原则

1. **素材层先行**：MaterialCollector（MCP 客户端）是数据底座核心——先落地候选帖/词/热度采集
2. **接口先行**：CaseSourceProvider 抽象 + get_case_providers() 注册（复用 providers/ 风格）
3. **插件独立**：每个源一个文件（`case_sources/`），失败不影响其他（try/except 隔离）
4. **幂等补缺**：只补缺口字段，已有非空值不覆盖（对齐 enrich 语义）
5. **溯源必带**：素材/字段带 source_meta（provider/fetched_at/confidence/raw_url）
6. **订阅只走 MCP**：任何订阅/素材操作通过公网 MCP + SKILL 契约——禁止直接 import mcp_server 或连 DB（架构红线 §〇）
7. **邮箱独立**：L3 邮箱独立接口 + 独立采集链——冷门轨门槛不被案例源阻塞
8. **轨道由邮箱+源组合决定**：冷门=有邮箱新品，热门=StarterStory+无邮箱——替代人工 --track

---

## 七、kw_feedback 冗余与降权失效（用户发现——2026-08-28，二轮修正）

### 7.1 发现（数据流实证——agent 调查修正）

```
❌ kw_feedback 是 v1 遗留冗余表:
  - product_keywords 已是取词源 (get_product_kws, 按订阅隔离)
  - kw_feedback 独立记录词表现 (query_count/hit_count/avg_score)
  - 同库 (db_conn 抽象 — 生产 PG) — 非跨库 ✅

⚠️ "降权写了没人读"【修正】— 不完全准确:
  - get_product_kws (词搜取词, word_pool L158): ORDER BY created_at — ❌ 不读 avg_score
  - _weak_kws (优化选弱词, word_optimizer L78): ORDER BY avg_score ASC — ✅ 读
    → 降权影响【优化替换选词】(_weak_kws), 但不影响【词搜取词顺序】(get_product_kws)

🔴 现存双写冲突 (avg_score 语义打架):
  - record_kw (feedback.py L69): avg_score = 命中率均值 (高=词好)
  - consume_feedback (word_optimizer L328): avg_score -= 3 (降权, 低=词差)
  → 同一列两种语义: 命中率高(涨) ↔ 降权(跌) 相互抵消 — 语义混乱

❌ P2 污染根源:
  kw_feedback 按 kw 全局 (PK: kw) — 无 product_id
  → mkt_01 的 irrelevant 降权共享词, 影响 mkt_05
```

### 7.2 方案 A''（用户定稿：kw_feedback 并入 product_keywords + 决策 A 语义分工）

```
product_keywords 加表现列:
  query_count / hit_count / avg_score / last_observed

→ 每个订阅词表自带表现 → 降权按 (product_id, kw) 天然隔离
→ P2 彻底解决 (订阅级降权) + 消灭冗余表 + 降权真正生效

word_queue (全局词池, 词搜用) 若需表现: 加同样列

【决策 A — avg_score 语义分工】(用户定稿 2026-08-28):
  record_kw 只写 query_count / hit_count / last_observed
  avg_score 专供降权 (consume_feedback 写)
  → 语义干净: avg_score = "该词在订阅下的评分质量" (低=差→待替换/后置)
  → _weak_kws ORDER BY avg_score ASC 成立 (低分=弱词)
  → get_product_kws ORDER BY avg_score (可加 — 低分词后置)
  → hit_count (命中率) 保留为独立观测列 — 双信号: 评分质量 + 命中率
     (_has_observation 用 query_count 判观测充分性)
  → 否决 B (双写冲突延续 — 命中率高↔降权低同列抵消, 语义混乱)

改动:
  ① feedback.py: record_kw 签名加 product_id (3 调用方同步) —
     删 kw_feedback 读写 → 写 product_keywords 列 (query_count/hit_count/avg_score 仅降权写)
  ② consume_feedback: UPDATE product_keywords SET avg_score...
     WHERE product_id=? AND kw=?  ← 按订阅降权 (需 sub_id→product_id 关联)
  ③ get_product_kws: ORDER BY avg_score (词表按表现排序 — 顺带增强)
  ④ _weak_kws: 改查 product_keywords 列 (COALESCE(avg_score,0) ASC)
  ⑤ word_optimizer L101/L202/L273 kw_feedback 引用 → product_keywords
  ⑥ scoring_feedback 已带 sub_id → 关联 product_id 即可 (无需新表)
```

### 7.3 收益
| 项 | 现状 | A'' 后 |
|---|---|---|
| 降权隔离 | 按 kw 全局（P2 污染）| 按 (product_id, kw) 订阅级 ✅ |
| 取词排序 | created_at（不管表现）| 可按 avg_score（表现好优先）✅ |
| 降权生效 | 写了没人读（失效）| 读（真正生效）✅ |
| 表冗余 | kw_feedback 独立表 | 消灭 ✅ |

### 7.4 风险与验证
```
风险: 改动涉及 feedback.py/word_pool/word_optimizer 三处联动 (产品侧重构)
验证: ① 取词前 100 词 avg_score 分布合理 (决策 A 后 avg_score=评分质量)
     ② 一个订阅降权不影响另一订阅同词 (P2 消除)
     ③ 词搜 (word_queue) 不受影响 (若不加列则保持现状)
     ④ record_kw 签名加 product_id — 3 调用方 (product_match L290-294/L413
        + sub_backend L263) 同步 — 无遗漏
监控: get_product_kws 改 ORDER BY avg_score → 弱词后置 → 候选量可能变化
     (降权生效后弱词不推 — 候选变准但可能变少)
     → 部署后观察各订阅候选量 (避免现有订阅候选骤减 — 对比 #16 前后 new_leads)
     + _weak_kws 行为变化 (avg_score 语义统一后弱词选择更准)
部署: 产品侧重构 — 本地验证 (铁律) → 用户确认 → 部署
优先级: P1 (时序前置 — 早于 #5 自订阅评分, 见 §八 #16)
```

---

## 八、实施清单（按优先级）

| # | 动作 | 优先级 | 说明 |
|---|---|---|---|
| 1 | **MaterialCollector（LLM 循环接入 MCP）** | **P0** | agent 自己 LLM 打分——订阅→领取→评分→保存→退订 完整循环（§2.3b）|
| 2 | **订阅 product = 完整描述（≤4000 字符）** | **P0** | vibe_subscribe 传完整产品描述（§2.2b）——词表/打分/供需侧写基于完整描述，不依赖官网 tagline |
| 3 | **素材库落盘（data/materials/ + 分场景排名 + 滚动替换）** | **P0** | 候选帖(score≥90)/专属词/热度内容 → JSON + RANK_SEO/CREATE/EMAIL + 数据足够退订腾位 |
| 4 | **配额预算（pro 3000/月 → 每日 Top N ≤ 预算）** | **P0** | daily_budget ≈ 100 条/日/账号——评分量受预算约束（§2.3c）|
| 5 | **自订阅（comp_01 加 1 订阅 vibedollar 自身）** | **P0** | 热度内容素材源——reddit lead gen 完整描述，候选帖按 RANK_CREATE（score 过滤真需求后热度排序）排名（§2.4）|
| 6 | **merge_case_to_sub 改造：直连 DB → 公网 MCP** | **P0** | 移除 `import mcp_server._init_db()` → MaterialCollector（红线合规）|
| 7 | **StarterStoryProvider 六区块批量抓取** | **P0** | 516 slugs → 补案例故事 L2（热门轨故事佐证）|
| 8 | **修复 meerkats 错位 + tagline/tech_stack 清洗** | P0 | 数据正确性（存量修复）|
| 9 | **WhatLaunchedProvider 冷门清单采集** | P1 | 冷门轨 L1 采集——落盘 data/source_lists/ |
| 10 | **EmailEnrichProvider 邮箱采集（冷门轨门槛）** | **P1** | 官网/contact/Terms/GitHub 多路径探测+验证——有邮箱才进冷门轨 |
| 11 | **ProductHuntProvider + SidehuntProvider** | P1 | 冷门轨补充源 |
| 12 | **IndieHackers/FailoryProvider 叙事补全** | P1 | founder.background 395 缺口 |
| 13 | **GrowjoProvider 交叉验证** | P2 | revenue 复核（防 LLM 桶估计）|
| 14 | **轨道由"邮箱+源组合"决定 + track_type 落地** | P1 | 替代人工 --track |
| 15 | **质量校验闸门** | P2 | 入库前校验（字段非占位/source_meta/email.verified 必带）|
| 16 | **kw_feedback 并入 product_keywords（A'' 方案）** | **P1（时序前置）** | 消灭冗余表 + 订阅级降权（P2 解决）+ 降权真正生效（§七）。**须早于 #5 自订阅大量评分**——Q3 反转前提=降权有效；#16 前评分按 kw 全局（污染面大）+ 降权无效 |

---

## 九、待用户拍板（2026-08-28 全部定稿 ✅）

| # | 决策项 | 定稿 |
|---|---|---|
| 1 | 素材层走现有营销账号 | ✅ 冷门 mkt_01~08(8) + 热门 mkt_09~10(2) + comp_01 自订阅(1) |
| 2 | product 参数传 4000 字描述 | ✅ 完整产品描述 ≤4000 字符（§2.2b）|
| 3 | **自订阅账号** | ✅ **comp_01 加 1 订阅**（vibedollar 自身，与竞品监控语义一致）|
| 4 | **综合排名权重** | ✅ **分场景**：SEO 0.7/0.2/0.1、创作 **0.5/0.3/0.2**（score 过滤真需求后热度排序）、邮件 0.5/0.3/0.2（§2.2）|
| 5 | 邮箱门槛 | ✅ 冷门轨"有邮箱才入"（EmailEnrich P1 门槛）|
| 6 | 冷门/热门源同步 | ✅ 同步推进（数据源并行建设）|
| 7 | **素材采集方式** | ✅ **LLM 循环接入 MCP**——agent 读 title+body 打分（订阅→领取→评分→保存→退订，§2.3b）|
| 8 | **订阅容量满** | ✅ **滚动替换**——收集足够数据后退订腾位，非问题（§2.3b）|
| 9 | **评分必须** | ✅ **没有评分不可接受**——LLM 循环保证每候选都评分（§2.3b）|
| 10 | **配额预算** | ✅ **pro 3000/月 → 每日 Top N 评分 ≤ 预算**（§2.3c）|
| 11 | **排名分来源** | ✅ **agent 读 title+body 判的相关度分**（非 vibe_leads 返回 score——交还时=赞数失真，§2.2）|
| 12 | **滚动替换 vs 刷新** | ✅ **按需重订阅**——退订阈值保证素材充足，非定时全量刷新（§2.3b-2 Q2）|
| 13 | **自订阅评分** | ✅ **正常降权**——热度素材 = 真需求表达（非泛热度）；降权聚焦真需求，方向一致（§2.3b-2 Q3；P1 撤销）|
| 14 | **kw_feedback 冗余** | ✅ **A'' 方案 + 决策 A**——kw_feedback 并入 product_keywords；avg_score 语义分工（record 只写计数/avg 专供降权）→ 订阅级降权 + 消灭冗余 + 降权生效（§七）|

> **设计已全部定稿，进入实施阶段**——见 §八 实施清单（16 项）。

---

## 附录：数据依据

| 依据 | 来源 |
|---|---|
| MCP 素材能力（vibe_leads 含 body/heat/kw/kw_type）| 公网 MCP 实测（sub277 等）|
| 营销账号订阅现状（mkt_01 等候选积累）| vibe_list_subs 实测 |
| 六-f 素材定义（候选帖/专属词/热度内容）| marketing-plan-20260823.md L197-241 |
| Starter Story 六区块可提取、无 url/访谈 | knowledge-data-quality-audit §四 |
| 各源字段能力（L1/L2/L3 填充）| knowledge-data-quality-audit §二、§三 |
| providers/ BaseProvider 插件模式 | pipeline/providers/__init__.py |
