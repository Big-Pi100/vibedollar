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
素材采集器 (MaterialCollector — MCP 客户端)
  ├─ 候选帖素材: 领取 score≥90 高分帖 (痛点证据)
  ├─ 专属词素材: vibe_list_subs 状态 + 词表 (SEO 骨架)
  ├─ 热度内容: 订阅 vibedollar 自身 → 热度+相关性综合排名选材
  └─ 评分回灌: vibe_submit_score (LLM 打分 — 必须执行, 走 MCP)
       ├─ relevant → delivered_log + 素材库
       └─ irrelevant → 词降权 → 词表优化 → 候选更准 (闭环)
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
订阅 vibedollar 产品(我们自身) → 候选帖按用途分场景排名:

  # 场景 A: SEO 证据帖选材 (score 主导 — 相关度优先)
  RANK_SEO = {"score": 0.7, "heat": 0.2, "comments": 0.1}
  # → 高相关低热度帖排前 (痛点证据优先, 热度佐证)

  # 场景 B: 热度二次创作选材 (heat 主导 — 学写法)
  RANK_CREATE = {"score": 0.3, "heat": 0.5, "comments": 0.2}
  # → 高热度帖排前 (学"为什么火"), 相关度兜底

  # 场景 C: 敲门砖佐证选材 (均衡 — 真需求+有讨论)
  RANK_EMAIL = {"score": 0.5, "heat": 0.3, "comments": 0.2}

  # 归一化: 每维 (值-min)/(max-min) → 0-1 → 加权求和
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
    """素材采集器 — 只走公网 MCP (架构红线)"""
    def __init__(self, api_keys: list[str]): ...   # 营销账号 key 池
    def list_subscriptions(self) -> list[dict]:    # vibe_list_subs
    def claim_leads(self, sub_id, limit) -> list:  # vibe_leads (含 body/heat)
    def submit_score(self, scores) -> dict:        # vibe_submit_score — 必须执行 (用户红线)
    def export_material(self, product_id) -> dict: # 聚合 → 素材库 JSON
    def subscribe(self, product_desc, enable_competitor_kw=True) -> int:
        # vibe_subscribe(product=完整描述 ≤4000 字符 — 用户定稿 §2.2b)
        ...
```

### 2.3b 素材采集流程（用户定稿：评分必须执行，走公网 MCP）

```
领取 (vibe_leads) → sent
  │
  └─ LLM 评分 (vibe_submit_score) — 必须执行, 严格走公网 MCP
       ├─ relevant → delivered_log (永久副本) + 素材库落盘 → 敲门砖/SEO 用
       └─ irrelevant → 词降权 (consume_feedback) → 词表优化 → 下次候选更准
  │
  ▼
素材库落盘 (data/materials/{pid}/{date}.json) — 定期刷新 (每日重新领取 Top N)
```

**机制要点（缺陷 1 澄清——用户裁决"非冲突"）**：
- 营销账号（mkt_01~08）候选 = **内部营销用途**，敲门砖/SEO/素材采集是**同一批消费者**——素材采集=营销流程消费候选=目的本身
- vibedollar **按 product（subscription_id）隔离**，非按账号——comp_01 混竞品监控+自订阅正确
- 评分后**双副本**（delivered_log + 素材库）——完全可用，无冲突
- **必须评分**（用户红线）同时天然消解 sent 7 天过期问题（评分后帖进 delivered_log，不丢失）

### 2.4 账号分配方案（用户定稿 2026-08-28）

| 账号 | 数量 | 用途 | 现状核实 | 容量 |
|---|---|---|---|---|
| **mkt_01~08**（冷门）| 8 | 冷门轨敲门砖邮件（有邮箱新品）| 87 订阅 active，new 6323 | pro×8 = 80 订阅上限 |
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

## 七、实施清单（按优先级）

| # | 动作 | 优先级 | 说明 |
|---|---|---|---|
| 1 | **MaterialCollector（MCP 素材采集器）** | **P0** | 营销账号 key 池（冷门 mkt_01~08 / 热门 mkt_09~10）+ vibe_list_subs/vibe_leads/**vibe_submit_score（必须评分，走 MCP）**——素材层核心 |
| 2 | **订阅 product = 完整描述（≤4000 字符）** | **P0** | vibe_subscribe 传完整产品描述（§2.2b）——词表/打分/供需侧写基于完整描述，不依赖官网 tagline |
| 3 | **素材库落盘（data/materials/ + 分场景排名）** | **P0** | 候选帖(score≥90)/专属词/热度内容 → JSON + RANK_SEO/CREATE/EMAIL 三场景排名 + **定期刷新（每日重新领取 Top N，§2.3b）** |
| 4 | **自订阅（comp_01 加 1 订阅 vibedollar 自身）** | **P0** | 热度内容素材源——reddit lead gen 完整描述，候选帖按 RANK_CREATE 排名（§2.4，按 product 隔离非账号）|
| 5 | **merge_case_to_sub 改造：直连 DB → 公网 MCP** | **P0** | 移除 `import mcp_server._init_db()` → MaterialCollector（红线合规）|
| 6 | **StarterStoryProvider 六区块批量抓取** | **P0** | 516 slugs → 补案例故事 L2（热门轨故事佐证）|
| 7 | **修复 meerkats 错位 + tagline/tech_stack 清洗** | P0 | 数据正确性（存量修复）|
| 8 | **WhatLaunchedProvider 冷门清单采集** | P1 | 冷门轨 L1 采集——落盘 data/source_lists/ |
| 9 | **EmailEnrichProvider 邮箱采集（冷门轨门槛）** | **P1** | 官网/contact/Terms/GitHub 多路径探测+验证——有邮箱才进冷门轨 |
| 10 | **ProductHuntProvider + SidehuntProvider** | P1 | 冷门轨补充源 |
| 11 | **IndieHackers/FailoryProvider 叙事补全** | P1 | founder.background 395 缺口 |
| 12 | **GrowjoProvider 交叉验证** | P2 | revenue 复核（防 LLM 桶估计）|
| 13 | **轨道由"邮箱+源组合"决定 + track_type 落地** | P1 | 替代人工 --track |
| 14 | **质量校验闸门** | P2 | 入库前校验（字段非占位/source_meta/email.verified 必带）|

---

## 八、待用户拍板（2026-08-28 全部定稿 ✅）

| # | 决策项 | 定稿 |
|---|---|---|
| 1 | 素材层走现有营销账号 | ✅ 冷门 mkt_01~08(8) + 热门 mkt_09~10(2) + comp_01 自订阅(1) |
| 2 | product 参数传 4000 字描述 | ✅ 完整产品描述 ≤4000 字符（§2.2b）|
| 3 | **自订阅账号** | ✅ **comp_01 加 1 订阅**（vibedollar 自身，与竞品监控语义一致）|
| 4 | **综合排名权重** | ✅ **分场景**：SEO 0.7/0.2/0.1、创作 0.3/0.5/0.2、邮件 0.5/0.3/0.2（§2.2）|
| 5 | 邮箱门槛 | ✅ 冷门轨"有邮箱才入"（EmailEnrich P1 门槛）|
| 6 | 冷门/热门源同步 | ✅ 同步推进（数据源并行建设）|

> **设计已全部定稿，进入实施阶段**——见 §七 实施清单（14 项）。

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
