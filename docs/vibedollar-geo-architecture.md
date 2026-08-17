# vibedollar × GEO 融合架构设计文档

> 版本：v1.1
> 作者：软件架构师（高见远）
> 日期：2026-08-07
> 上游输入：`docs/module-architecture.md`（vibedollar 现有 8 模块架构）、24 个 GEO 技能套件（`~/.workbuddy/skills/geo-*`）、`docs/vibedollar-product-decisions.md`（产品决策，v1.1 起引用）

---

## 0. 摘要与核心设计决策

### 0.1 一句话定位

**vibedollar 从"需求发现管线"进化为"需求发现 + 生成式引擎数据资产平台"：把知识库（304 案例 / 328 工具 / 38 渠道）变成一个 AI 引擎愿意引用、能引用的公开数据站点 + 一个可被 AI Agent 主动调用的 MCP 服务（BYOK，用户自带 LLM）。用追踪数据反向优化内容与发现质量。**

> **v1.1 定位升级**：v1.0 只覆盖"GEO 内容站（被动引用）"。v1.1 根据产品决策，升级为**双形态**——SKILL（免费/BYOK）+ MCP（收费/VPS 托管）+ GEO 内容站（获客）三合一。详见 `docs/vibedollar-product-decisions.md`。

### 0.2 核心设计决策（v1.1 更新）

| # | 决策 | 结论 | 理由 |
|---|------|------|------|
| D1 | GEO 是"新模块"还是"横向能力"？ | **双轨制**：3 个新模块（M9/M10/M11）+ 1 条横向能力层（GEO Content Factory） | 纯新增模块会让 M1-M8 的输出停留在"内部中间产物"；纯横向注入会让 GEO 逻辑散落各模块。双轨制让**生成（M9）、发布（M10）、追踪（M11）**成为独立可替换模块，同时定义一条统一的横向转换通道把 M1-M8 输出转成 AI 可引用格式。 |
| D2 | 知识库如何变成内容？ | **确定性模板 + 技能增强**：YAML → 结构化 Markdown（模板先行）→ JSON-LD（geo-schema-gen）→ 站点资产（geo-llms-txt）→ 发布（geo-content-publisher） | 304 案例/328 工具/38 渠道是**结构化数据**，绝大部分页面可以用确定性模板生成（零 LLM 成本、可校验、可追溯）；LLM/技能只用于"需要表达力的部分"。 |
| D3 | 追踪数据如何回流？ | **双向反馈闭环**：低引用 → 重写（geo-content-optimizer）；高引用 → 知识库置信度标记 + 需求信号回流 M2/M3 | 让"被 AI 引用"成为知识库案例的新一等公民字段（`cited_by_ai` / `citation_count`），M5/M6 生成方案时可优先引用被 AI 验证过的案例。 |
| D4 | **产品形态（v1.1）** | **双形态：SKILL（免费/BYOK）+ MCP（收费/VPS）** | MCP 提供零 LLM 数据端点（知识库/Reddit/案例）；SKILL 提供 prompt 方法论 + 编排，LLM 用用户的 key。vibedollar 卖数据不卖计算。 |
| D5 | **商业模式（v1.1）** | **BYOK（用户自带 LLM）** | 边际成本趋零（只剩 VPS + AnySearch ≈ $10-20/月）；与 TypingMind 模式一致；避免 GummySearch 式成本失控。 |
| D6 | **获客策略（v1.1）** | **双通道**：Reddit 人类用户 + Agent 用户 | 同一知识库，两个获客面：M1-M8 管线触达人类，GEO 内容站 + MCP 触达 AI Agent。 |

### 0.3 融合后的系统总览（概念层）

```
┌────────────────────────────────────────────────────────────────────┐
│                    GEO 战略层（人 + geo-studio / geo-som-strategist）│
│        决定"我们要占领哪些 prompt、哪些品类、SoM 目标是多少"          │
└───────────────────────────────┬────────────────────────────────────┘
                                │ 目标与优先级
┌───────────────────────────────▼────────────────────────────────────┐
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │           纵向发现管线（现有 M1-M8，保持不动）                  │  │
│  │  M2→M1→M3→{M4,M7}→M5→M6→SolutionCard                        │  │
│  └──────────────────────────────────────────────────────────────┘  │
│         │ NeedClue / BenchmarkReport / SolutionCard / 真实帖子     │
│         ▼                                                          │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │       GEO 横向能力层（GEO Content Factory — 统一转换通道）      │  │
│  │  任意内部产物 → AI 可引用内容片段（FAQ/定义块/数据表/对比表）     │  │
│  └──────────────────────────────────────────────────────────────┘  │
│         ▼                                                          │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │   M9 GeoContentGenerator      知识库 YAML → 内容页 GeoPage[]   │  │
│  │   M10 GeoSchemaPublisher      内容页 → JSON-LD/llms.txt/站点  │  │
│  └──────────────────────────────────────────────────────────────┘  │
└───────────────────────────────────┬────────────────────────────────┘
                                    ▼
                    公开 GEO 站点（静态 HTML + JSON-LD + llms.txt）
                                    ▼
                     AI 爬虫 / AI 引擎（ChatGPT/Gemini/Perplexity/Claude）
                                    ▼
                    ┌──────────────────────────────────────────────┐
                    │   M11 GeoTracking（追踪 + 反馈闭环）            │
                    │   快照 → 指标 → 低引用重写队列 → 高引用回流     │
                    └──────────────────────────────────────────────┘
```

---

## 1. 融合架构总览（Mermaid 图）

### 1.1 模块依赖与数据流总图

```mermaid
flowchart TB
    subgraph V["纵向发现管线（现有 M1-M8，不变）"]
        M2[<b>M2 KeywordExpander</b>] --> M1[<b>M1 RedditCollector</b>]
        M1 --> M3[<b>M3 NeedInverter</b>]
        M3 --> M4[<b>M4 BenchmarkAnalyzer</b>]
        M3 --> M7[<b>M7 KnowledgeService</b>]
        M4 --> M5[<b>M5 SolutionGenerator</b>]
        M7 --> M5
        M5 --> M6[<b>M6 GrillValidator</b>]
        M6 --> SC[SolutionCard]
        M8[<b>M8 CaseDiscoverer</b>] --> KB[(知识库 YAML<br/>304案例/328工具/38渠道)]
    end

    subgraph G["GEO 能力层（新增）"]
        direction TB
        CF["GEO Content Factory<br/>横向转换通道"]
        M9[<b>M9 GeoContentGenerator</b><br/>内容工厂]
        M10[<b>M10 GeoSchemaPublisher</b><br/>Schema + 发布层]
        M11[<b>M11 GeoTracking</b><br/>追踪 + 反馈闭环]
        SITE["公开 GEO 站点<br/>HTML + JSON-LD + llms.txt"]
        AI["AI 引擎<br/>ChatGPT/Gemini/Perplexity/Claude"]
    end

    KB --> M9
    M1 -- 真实帖子(FAQ问题池) --> CF
    M2 -- 关键词/信号(prompt种子) --> CF
    M3 -- NeedClue(定义页) --> CF
    M4 -- BenchmarkReport(对比页) --> CF
    M5 -- SolutionSet(方案草稿) --> CF
    M6 -- SolutionCard(方案文章) --> CF
    M7 -- KnowledgeResult(内容主输入) --> M9
    M8 -- 新案例(触发新页) --> M9
    CF --> M9
    M9 -- GeoPage[] --> M10
    M10 --> SITE
    SITE --> AI
    AI -- 引用/提及信号 --> M11
    M11 -- 低引用页面重写队列 --> M9
    M11 -- 高引用案例置信度 --> KB
    M11 -- 新prompt/新需求信号 --> M2
    M11 -- 新prompt/新需求信号 --> M3
```

### 1.2 分层视图（架构模式）

```mermaid
flowchart LR
    subgraph L1["L1 数据层（不变）"]
        DB1[(posts.db)]
        DB2[(need_store.db)]
        KB[(knowledge/*.yaml)]
        DB3[(geo_store.db ★新增)]
    end

    subgraph L2["L2 模块层"]
        M1M[M1-M8 发现模块]
        M9M[M9 GeoContentGenerator ★]
        M10M[M10 GeoSchemaPublisher ★]
        M11M[M11 GeoTracking ★]
    end

    subgraph L3["L3 接口层"]
        CLI[CLI --module]
        API[REST API]
    end

    subgraph L4["L4 对外资产层 ★新增"]
        HTML[静态页面]
        JSONLD[JSON-LD]
        LLMS[llms.txt / sitemap / robots]
    end

    DB1 --> M1M
    DB2 --> M1M
    KB --> M9M
    M1M --> M9M
    M9M --> DB3
    M9M --> M10M
    M10M --> L4
    L4 --> AI[AI 引擎]
    AI --> M11M
    M11M --> DB3
    M11M --> M9M
    CLI --> M1M
    CLI --> M9M
    CLI --> M10M
    CLI --> M11M
    API --> M1M
    API --> M9M
    API --> M10M
    API --> M11M
```

---

## 2. 设计决策详解

### 2.1 为什么是"双轨制"而不是二选一

**纯新增模块方案**的缺陷：
- M1-M8 的产出（NeedClue、BenchmarkReport、SolutionCard）是**私有内部产物**，不发布就永远不被 AI 引用；
- 每个模块各自做 GEO 转换会导致重复代码、口径不一。

**纯横向注入方案**的缺陷：
- GEO 是一整套独立能力（schema 生成、站点发布、追踪），不是一行转换函数；
- 违背 vibedollar "每模块零隐式依赖、可独立替换"的核心原则。

**双轨制的职责切分**：
- **横向能力层（GEO Content Factory）**：一个共享的"格式转换器"，只做一件事——把任意内部产物转成 AI 可引用片段（FAQ、定义块、数据表、对比表）。它是纯函数库，无外部依赖。
- **M9/M10/M11**：三个遵循 M1-M8 风格（显式 Input/Output、零隐式依赖、可独立替换）的新模块，各自可被 CLI/REST 独立调用。

### 2.2 关键架构洞察

1. **知识库本身就是 GEO 资产**：304 个案例含收入/技术栈/获客/痛点，这正是 AI 引用率最高的"原始数据/统计"型内容（geo-citation-writer 的 5 大高引用格式之一）。vibedollar 不需要"编内容"，只需要"把已有数据翻译成 AI 能引用的语言"。
2. **M7 是 GEO 的天然主输入**：M7 已证明"读 YAML、零外部调用、最便宜"——M9 继承同样的哲学，大部分页面**确定性生成**，LLM 只用于表达力部分。
3. **追踪即发现**：用户在 AI 引擎里问的问题（prompt）就是 M2 的"下一代关键词"。追踪数据回流后，vibedollar 的发现能力（M2/M3）会越来越懂"AI 时代用户怎么问问题"。

---

## 3. 新增模块定义（与 M1-M8 同风格）

### 3.1 M9: GeoContentGenerator（GEO 内容工厂）

```python
Input:  GeoContentRequest = {
    "page_type": str,              # "case" | "tool" | "channel" | "combo"
                                   # | "definition" | "comparison" | "statistics" | "faq_hub"
    "entity_id": str | None,       # 单实体页：case/tool/channel 的 YAML 文件名或 id
    "filters": dict | None,        # 组合页：{"tools": ["Cursor"], "revenue_range": (0, 10000),
                                   #          "acquisition": ["ProductHunt"], "limit": 20}
    "topic": str | None,           # 话题页：definition/comparison/faq_hub 的主题
    "knowledge_base": {            # 来自 M7 / 直接读 YAML
        "cases": list[dict],
        "tools": list[dict],
        "channels": list[dict],
    },
    "source_material": dict | None, # 可选：来自 M1-M6 的中间产物
    "enhance": bool = True,        # 是否调用 LLM 技能增强（direct_answer/FAQ 措辞）
}

Output: GeoPage = {
    "slug": str,                   # 稳定 URL 路径，如 /cases/notion-ai-template
    "page_type": str,
    "title": str,
    "direct_answer": str,          # 首句直接答案（geo-structured-writer Rule 1）
    "sections": [                  # 结构化 Markdown 段落（H2/H3 + 定义块 + 表格）
        {"heading": str, "content_md": str, "kind": "paragraph|definition|table|list"}
    ],
    "faqs": [{"q": str, "a": str}],   # ≥3 个 FAQ（geo-citation-writer 硬性要求）
    "tables": [{"caption": str, "headers": list[str], "rows": list[list] }],
    "entity_refs": {               # 页面 ↔ 知识库实体关联（写 geo_entity_links）
        "cases": list[str],
        "tools": list[str],
        "channels": list[str],
    },
    "source_yaml": str,            # 溯源：来自哪个 YAML（可追溯性）
    "schema_hint": str,            # 建议的 JSON-LD 类型，如 Article+FAQPage
    "confidence": float,           # 数据完整性置信度（字段覆盖率）
    "generated_by": str,           # "template" | "llm_enhanced"（成本审计用）
}
```

**Source file:** `pipeline/geo_content.py` + `templates/geo/*.md.j2`（新增）
**Standalone service:** "把知识库案例生成成 AI 可引用的案例页"
**依赖:** M7（KnowledgeService，主输入）、知识库 YAML（直接读）、M1-M6（可选素材）
**Optimize target:** 页面生成速度、零 LLM 页面占比、字段覆盖率、FAQ 质量

---

### 3.2 M10: GeoSchemaPublisher（Schema 生成 + 发布层）

```python
Input:  PublishInput = {
    "pages": list[GeoPage],        # 来自 M9 或读 geo_store.db
    "site_url": str = "https://vibedollar.com",
    "brand": dict = {"name": "vibedollar", "url": ..., "logo": ..., "description": ...},
    "output_dir": str,             # 静态站点输出目录
    "publish_mode": str = "static",# "static"（本地静态站）| "cms"（预留）
    "languages": list[str] = ["zh", "en"],   # 多语言（Phase 3+）
}

Output: PublishResult = {
    "html_pages": list[str],       # 渲染后的页面路径
    "jsonld_files": list[str],     # 每页一个 .jsonld / 内联 <script type="application/ld+json">
    "llms_txt": str,               # llms.txt 内容（已写入 output_dir/llms.txt）
    "sitemap_xml": str,            # sitemap.xml 路径
    "robots_txt": str,             # robots.txt 路径（允许 GPTBot/PerplexityBot/ClaudeBot/Google-Extended）
    "page_count": int,
    "schema_validation": {         # 用 geo-site-audit 的 schema 校验点做自检
        "valid": int, "invalid": int, "issues": list[str]
    },
}
```

**Source file:** `pipeline/geo_publish.py` + `templates/site/*.html`（新增）
**Standalone service:** "把内容页发布成带 JSON-LD 和 llms.txt 的静态站点"
**依赖:** M9 输出（或 geo_store.db 中的已发布页）
**Optimize target:** schema 覆盖率（100% 页面有 JSON-LD）、llms.txt 完整性、站点生成速度

---

### 3.3 M11: GeoTracking（GEO 追踪 + 反馈闭环）

```python
Input:  TrackingInput = {
    "prompts": list[str] | None,   # 监控的 prompt 列表；为空则用 geo_prompts 表
    "engines": list[str] = ["chatgpt", "perplexity", "gemini", "claude"],
    "brand": str = "vibedollar",
    "competitors": list[str] | None,  # 竞品域名，用于 SoM 对照
    "snapshot_mode": str = "manual",  # "manual"（手动采样）| "scheduled"（定时）
}

Output: TrackingReport = {
    "metrics": {
        "aigvr": float,            # AI 生成可见率（品牌出现在回答中的比例）
        "som": float,              # Share of Model（品类内品牌提及占比）
        "citation_count": int,     # 引用 vibedollar 页面的次数
        "coverage": {              # 按 prompt 类别的覆盖情况
            "discovery": {"monitored": int, "mentioned": int},
            "comparison": {...}, "how_to": {...}, "definition": {...},
        },
    },
    "snapshots": [                 # 本次快照明细（写 geo_metrics_snapshots）
        {"prompt": str, "engine": str, "mentioned": bool, "citation_count": int, "snippet": str}
    ],
    "low_performing_pages": [      # 反馈输出 1：重写队列（→ M9）
        {"page_id": int, "slug": str, "citation_count": int, "reason": str}
    ],
    "high_value_entities": [       # 反馈输出 2：高引用实体（→ 知识库置信度标记）
        {"entity_type": str, "entity_name": str, "citation_count": int}
    ],
    "new_prompt_signals": [        # 反馈输出 3：新 prompt/需求信号（→ M2/M3）
        {"prompt": str, "category": str, "source_engine": str, "note": str}
    ],
    "competitor_gaps": [           # 反馈输出 4：竞品领先的品类缺口（→ geo-som-strategist）
        {"category": str, "competitor": str, "gap": str}
    ],
}
```

**Source file:** `pipeline/geo_tracking.py`（新增）
**Standalone service:** "追踪 vibedollar 数据在 AI 引擎中的引用情况"
**依赖:** geo_prompts 表、geo_metrics_snapshots 表、外部采样（手动/脚本）
**Optimize target:** 采样成本、指标口径一致性、反馈闭环自动化程度

---

## 4. 知识库 → GEO 内容工厂：详细设计

### 4.1 页面类型总表（8 类）

| # | 页面类型 | 数量级 | 输入来源 | 页面结构 | 建议 Schema |
|---|----------|--------|----------|----------|-------------|
| P1 | **Case Page**（案例页） | 304 | 单个案例 YAML | 直接答案（"X 是什么/赚多少"）→ 关键指标表 → 技术栈 → 获客渠道 → 痛点 → 关联案例/工具 → FAQ | `Article` + `FAQPage` + `Product` |
| P2 | **Tool Page**（工具页） | 328 | 单个工具 + 关联案例聚合 | 定义块（"Cursor 是什么"）→ 使用该工具的案例数/收入统计 → 案例列表 → 对比表 → FAQ | `Article` + `FAQPage` + `Product` |
| P3 | **Channel Page**（渠道页） | 38 | 单个获客渠道 + 关联案例聚合 | 定义块 → 用该渠道的案例/中位收入 → 成功案例列表 → 操作建议 → FAQ | `Article` + `FAQPage` + `HowTo` |
| P4 | **Combo Page**（跨维度组合页） | 数百~数千（按规则控制） | 任意 filters（工具×收入×渠道×品类） | 直接答案（"用 Cursor 的 SaaS 案例"）→ 数据汇总表 → 案例卡片列表 → 洞察 → FAQ | `Article` + `FAQPage` + `Dataset` |
| P5 | **Definition Page**（定义页） | 数十 | M3 NeedClue / 品类词 | "What is X" 直接答案 → 关键特征 → 工作原理 → 对比表 → 案例 → FAQ | `Article` + `FAQPage` |
| P6 | **Comparison Page**（对比页） | 数十~数百 | M4 BenchmarkReport / 工具对比 | "X vs Y" → 维度对比表（收入/获客/技术栈）→ 各自适用场景 → 真实案例 → FAQ | `Article` + `FAQPage` |
| P7 | **Statistics Page**（数据汇总页） | 10-30 | 全库聚合（收入分布/工具排行/渠道排行） | 直接答案（"独立开发者 SaaS 中位收入"）→ 统计表/图 → 方法学说明 → FAQ | `Article` + `FAQPage` + `Dataset` |
| P8 | **FAQ Hub**（问题中心） | 数十 | M1 真实帖子 + M2 关键词 + M11 新 prompt | 按主题分组的 Q&A 列表（每个问题自包含答案）→ 关联页面链接 | `FAQPage` + `BreadcrumbList` |

**初始规模估算**：P1(304) + P2(328) + P3(38) = **670 个单实体页**（确定性模板，零 LLM 成本）；P4-P8 按规则控制在 **300-800 页**（组合页按"有真实数据支撑"过滤，避免生成空壳页）。

### 4.2 生成管线（M9 内部流程）

```
知识库 YAML ──┬── M7 规范化读取（KnowledgeResult 结构）
              └── 实体索引构建（case↔tool↔channel 反向关联）
                    │
                    ▼
        ┌─ Stage 1: 模板装配（确定性，零 LLM）────────────────┐
        │  Jinja2 模板 × 页面类型 → 结构化 Markdown 骨架       │
        │  - 直接答案首句（由数据字段拼装）                     │
        │  - 数据表（收入/技术栈/渠道/痛点，全来自 YAML）       │
        │  - 关联实体块（工具页→案例列表；案例页→相似案例）      │
        │  - FAQ 骨架（由字段生成 Q&A 对）                      │
        └──────────────────────┬─────────────────────────────┘
                               │ (confidence < 阈值 或 enhance=True)
                               ▼
        ┌─ Stage 2: 技能增强（可选 LLM，按需付费）─────────────┐
        │  geo-structured-writer  → 6 层结构重排、定义块润色     │
        │  geo-citation-writer    → direct_answer 措辞、FAQ 补足│
        │  geo-template-library   → 复用已验证的高引用模板        │
        └──────────────────────┬─────────────────────────────┘
                               ▼
        ┌─ Stage 3: 质量门（规则 + 技能）─────────────────────┐
        │  geo-fact-checker          → 页面事实与 YAML 一致性   │
        │  geo-hallucination-checker → 拦截 LLM 幻觉            │
        │  geo-human-editor          → 去 AI 味（可选）         │
        │  规则校验：FAQ ≥3、直接答案 ≤2 句、字段覆盖率 ≥80%    │
        └──────────────────────┬─────────────────────────────┘
                               ▼
                        GeoPage[] → geo_store.db（draft 状态）
                               │
                               ▼
        ┌─ Stage 4: 发布（M10）──────────────────────────────┐
        │  geo-schema-gen     → 每页 JSON-LD                  │
        │  geo-llms-txt       → llms.txt + sitemap + robots   │
        │  geo-content-publisher → 静态 HTML 渲染/多渠道分发    │
        └──────────────────────┬─────────────────────────────┘
                               ▼
                      公开站点 → AI 爬虫 → AI 引擎引用
```

### 4.3 输出格式

| 输出 | 格式 | 消费者 | 生成者 |
|------|------|--------|--------|
| 页面正文 | 结构化 Markdown（存 geo_store.db `content_md`） | M10 渲染、M11 分析 | M9 |
| 结构化数据 | JSON-LD（`FAQPage`/`Article`/`Product`/`HowTo`/`Dataset`） | AI 引擎（GPTBot 等） | M10（geo-schema-gen） |
| 站点地图 | `llms.txt`（AI 爬虫可读的站点结构） | Perplexity/Claude/ChatGPT 爬虫 | M10（geo-llms-txt） |
| 搜索引擎地图 | `sitemap.xml` + `robots.txt` | 传统爬虫 + AI 爬虫 | M10 |
| 渲染页面 | 静态 HTML（SSG，无运行时依赖） | 浏览器、AI 爬虫 | M10 |
| 多语言 | `zh` 默认，`en` 备用（Phase 3+） | 国际 AI 引擎 | M10（geo-multilingual-optimizer） |

### 4.4 技能 → 管线环节映射（核心链路）

| 管线环节 | 技能 | 角色 |
|----------|------|------|
| Stage 1 模板装配 | geo-template-library | 提供已验证的高引用模板骨架 |
| Stage 2 内容增强 | geo-structured-writer、geo-citation-writer | 结构化重排、FAQ/直接答案措辞 |
| Stage 3 质量门 | geo-fact-checker、geo-hallucination-checker、geo-human-editor | 事实一致性、幻觉拦截、人工化 |
| Stage 4 发布 | geo-schema-gen、geo-llms-txt、geo-content-publisher | JSON-LD、站点地图、分发 |
| 追踪 | geo-prompt-researcher、geo-metrics-tracker、geo-competitor-scanner | prompt 列表、指标系统、竞品对照 |
| 反馈 | geo-content-optimizer、geo-site-audit、geo-som-strategist | 重写、站点自检、SoM 策略 |

---

## 5. 完整数据流

### 5.1 谁产生什么、谁消费什么（全量清单）

#### 纵向管线（M1-M8）→ GEO 的消费关系

| 产生者 | 产物 | GEO 消费者 | 用途 |
|--------|------|-----------|------|
| M1 RedditCollector | 真实帖子/评论 | GEO Content Factory（P8 FAQ Hub 问题池） | 用户**真实问法** → FAQ 问题 |
| M2 KeywordExpander | 关键词/信号分类 | M11（prompt 种子）、P8（FAQ 分类） | 关键词是 prompt 的雏形 |
| M3 NeedInverter | NeedClue | P5 定义页、P8 FAQ Hub | 需求洞察页 |
| M4 BenchmarkAnalyzer | BenchmarkReport | P6 对比页 | "X vs Y"（AI 高引用查询类型） |
| M5 SolutionGenerator | SolutionSet | P6 对比页草稿 | 方案差异化论述素材 |
| M6 GrillValidator | SolutionCard | P6/P5 方案文章 | **grill 验证 = 事实核查**：验证过的方案卡片直接变成 AI 可引用的方案文章 |
| M7 KnowledgeService | KnowledgeResult | M9 主输入 | 知识库规范化读取 |
| M8 CaseDiscoverer | CaseCandidate | 知识库（新增 YAML）→ 触发新页面 | 新案例自动生成新 Case Page |

#### GEO 层内部数据流

| 产生者 | 产物 | 消费者 | 落库 |
|--------|------|--------|------|
| M9 | GeoPage[] | M10、geo_store.db | `geo_pages` + `geo_page_versions` + `geo_entity_links` |
| M9 | 质量门报告 | 人（审核）、M9（重试） | 日志 |
| M10 | JSON-LD / llms.txt / sitemap / HTML | 站点、AI 爬虫 | `geo_schemas` + `geo_site_assets` |
| M11 | TrackingReport | M9（重写队列）、M2/M3（需求信号）、知识库（置信度）、人（报表） | `geo_metrics_snapshots` + `geo_mentions` + `geo_page_signals` + `geo_feedback_actions` |

### 5.2 端到端链路（知识库 YAML → AI 引擎引用）

```
knowledge/cases/xxx.yaml ──► M9 Stage1 模板装配 ──► 结构化 Markdown
      │                                                    │
      │                                              Stage2 技能增强
      │                                                    │
      │                                              Stage3 质量门
      │                                                    │
      ▼                                                    ▼
GeoPage[] ──► M10 ──► /cases/xxx/index.html + xxx.jsonld
                              │
                              ▼
              llms.txt（含该页一行描述 + URL）
              sitemap.xml + robots.txt（允许 AI 爬虫）
                              │
                              ▼
              公开站点 vibedollar.com
                              │
                              ▼
        AI 爬虫抓取 → AI 引擎检索/引用
                              │
                              ▼
        M11 采样（用 geo_prompts 里的问题问各引擎）
        → 检测 "vibedollar" 是否出现、是否带 URL
                              │
                              ▼
        快照落库 → 指标聚合（AIGVR/SoM/citation）
        → 低引用页面进重写队列 → M9 重生成（v2）
        → 高引用案例 → 知识库标记 cited_by_ai=true
        → 新 prompt → M2 关键词扩展 / M3 新需求假设
```

### 5.3 反馈闭环的三种回流路径

| 回流路径 | 触发条件 | 动作 | 目标 |
|----------|----------|------|------|
| **A. 内容重写** | 页面引用数 = 0 且持续 N 个快照周期 | geo-content-optimizer 重写 → M9 生成 v2 → 重新发布 | 提升单页被引用概率 |
| **B. 知识库置信度** | 案例被引用 ≥ 阈值 | 案例 YAML 标记 `cited_by_ai: true` + `citation_count` | M5/M6 生成方案时优先引用"被 AI 验证过的案例" |
| **C. 需求信号** | 追踪中发现新 prompt / 用户新问法 | 新 prompt → M2 关键词扩展 / M3 新需求假设 / P8 FAQ Hub 新问题 | 让发现管线跟踪 AI 时代的真实问题 |

---

## 6. 表结构扩展（geo_store.db）

新增第三个 SQLite 数据库 `data/geo_store.db`，与现有两库分离（不同关注点：原始数据 / 分析结果 / **对外资产与追踪**）。

```sql
-- ============================================================
-- data/geo_store.db — GEO 内容与追踪层
-- ============================================================

-- 内容页主表（M9 写，M10 读）
CREATE TABLE geo_pages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    page_type       TEXT NOT NULL,      -- case/tool/channel/combo/definition/comparison/statistics/faq_hub
    slug            TEXT UNIQUE NOT NULL,  -- 稳定 URL 路径
    title           TEXT NOT NULL,
    status          TEXT DEFAULT 'draft',  -- draft/ready/published/archived
    direct_answer   TEXT,                  -- 首句直接答案
    content_md      TEXT,                  -- 结构化 Markdown 正文
    faqs_json       TEXT,                  -- [{"q","a"}]
    tables_json     TEXT,                  -- [{"caption","headers","rows"}]
    entity_refs_json TEXT,                 -- {"cases":[],"tools":[],"channels":[]}
    source_yaml     TEXT,                  -- 溯源：来自哪个 YAML
    schema_hint     TEXT,                  -- 建议 JSON-LD 类型
    confidence      REAL,                  -- 字段覆盖率 0-100
    generated_by    TEXT,                  -- template / llm_enhanced（成本审计）
    version         INTEGER DEFAULT 1,
    created_at      REAL,
    updated_at      REAL,
    published_at    REAL
);

-- 页面版本历史（M9 每次重写新增一行，append-only）
CREATE TABLE geo_page_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    version     INTEGER NOT NULL,
    content_md  TEXT,
    changelog   TEXT,                     -- 本次改动原因（如 "low_citation rewrite v2"）
    created_at  REAL
);

-- Schema 产物（M10 写）
CREATE TABLE geo_schemas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    schema_type TEXT,                     -- FAQPage/Article/Product/HowTo/Dataset
    jsonld      TEXT,
    valid       INTEGER,                  -- JSON-LD 校验结果
    created_at  REAL
);

-- 站点资产（M10 写）
CREATE TABLE geo_site_assets (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_type   TEXT,                    -- llms.txt / sitemap.xml / robots.txt
    content      TEXT,
    generated_at REAL
);

-- prompt 监控列表（M11 写，来源：geo-prompt-researcher / M2 / M1 / 追踪发现）
CREATE TABLE geo_prompts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt      TEXT UNIQUE NOT NULL,
    category    TEXT,                     -- discovery/how_to/comparison/definition/recommendation
    source      TEXT,                     -- prompt_researcher / keyword_expander / reddit / tracking
    priority    TEXT DEFAULT 'grow',      -- critical/grow/maintain
    status      TEXT DEFAULT 'active',    -- active/paused
    created_at  REAL
);

-- 追踪快照（M11 写，append-only；按 prompt×engine×date 唯一）
CREATE TABLE geo_metrics_snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id       INTEGER REFERENCES geo_prompts(id),
    engine          TEXT,                 -- chatgpt/perplexity/gemini/claude
    mentioned       INTEGER,              -- 品牌是否出现在回答中 (0/1)
    citation_count  INTEGER DEFAULT 0,    -- 引用 vibedollar 页面的次数
    position        INTEGER,              -- 若可获取（提及位次）
    snapshot_date   TEXT NOT NULL,
    UNIQUE(prompt_id, engine, snapshot_date)
);

-- 提及/引用明细（M11 写，可回溯原文）
CREATE TABLE geo_mentions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id   INTEGER REFERENCES geo_prompts(id),
    engine      TEXT,
    snippet     TEXT,                     -- AI 回答原文片段
    cited_url   TEXT,                     -- 被引用的 vibedollar 页面 URL
    page_id     INTEGER REFERENCES geo_pages(id),
    captured_at REAL
);

-- 页面信号聚合（由快照聚合，M11 更新）
CREATE TABLE geo_page_signals (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id             INTEGER UNIQUE REFERENCES geo_pages(id),
    citation_count      INTEGER DEFAULT 0,
    som_contribution    REAL,             -- 该页对 SoM 的贡献
    aigvr_contribution  REAL,             -- 该页对 AIGVR 的贡献
    last_snapshot_date  TEXT,
    updated_at          REAL
);

-- 反馈闭环动作（M11 写，M9 消费）
CREATE TABLE geo_feedback_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    action_type TEXT,                     -- rewrite/optimize/schema_fix/split/merge/promote
    reason      TEXT,                     -- low_citation/high_citation/prompt_gap/competitor_gap
    source      TEXT,                     -- metrics/site_audit/competitor_scan
    status      TEXT DEFAULT 'pending',   -- pending/done/dropped
    executed_at REAL
);

-- 竞品扫描快照（M11 写）
CREATE TABLE geo_competitor_scans (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    domain         TEXT,
    scan_date      TEXT,
    has_llms_txt   INTEGER,
    schema_types   TEXT,                  -- 检测到的 schema 类型列表
    citation_signals TEXT,                -- 引用信号摘要
    raw_report     TEXT,
    created_at     REAL
);

-- 实体-页面关联（M9 写，知识库 ↔ 页面 反向索引）
CREATE TABLE geo_entity_links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id),
    entity_type TEXT,                     -- case/tool/channel
    entity_name TEXT,
    entity_file TEXT                      -- knowledge/cases/xxx.yaml
);
```

**写入/读取所有权规则（沿用现有架构约定）**：

| 表 | 写入者 | 读取者 | 生命周期 |
|----|--------|--------|----------|
| `geo_pages` | M9 | M10, M11 | 可更新（内容迭代是 GEO 常态，但用 version 字段 + 版本表留痕） |
| `geo_page_versions` | M9 | 审计 | append-only |
| `geo_schemas` / `geo_site_assets` | M10 | 站点/审计 | 每次发布重建 |
| `geo_prompts` | M11 | M11, M2(可选) | upsert |
| `geo_metrics_snapshots` | M11 | M11 | append-only |
| `geo_mentions` | M11 | M11 | append-only |
| `geo_page_signals` | M11 | M11, M9 | upsert（每快照周期更新） |
| `geo_feedback_actions` | M11 | M9 | append-only |
| `geo_competitor_scans` | M11 | 报表 | append-only |
| `geo_entity_links` | M9 | M10, M11 | 页面重生成时重建 |

> 说明：现有架构有一条规则"分析数据 append-only、绝不 UPDATE"。GEO 内容层**有意例外**——内容页必须可迭代重写（这是 GEO 的核心机制），但通过 `version` + `geo_page_versions` 保证每次重写都可追溯、可回滚。其余表保持 append-only。

---

## 7. 与 24 个 GEO 技能的映射表

| # | 技能 | 架构角色 | 所在模块/环节 | 输入 | 输出 | 优先级 |
|---|------|----------|--------------|------|------|--------|
| 1 | **geo-schema-gen** | Schema 工厂（核心） | M10 Stage 4 | GeoPage 元数据（标题/FAQ/表格/实体） | 每页 JSON-LD（FAQPage/Article/Product/HowTo/Dataset） | P0 |
| 2 | **geo-llms-txt** | 站点地图生成（核心） | M10 Stage 4 | 页面清单（slug/标题/一句话描述） | llms.txt + 站点结构描述 | P0 |
| 3 | **geo-citation-writer** | 高引用格式内容生成（核心） | M9 Stage 2 | 知识库实体/主题 | 5 种高引用格式正文（定义/FAQ/对比/指南/数据汇总） | P0 |
| 4 | **geo-structured-writer** | 结构化重排（核心） | M9 Stage 2 | 模板产出的 Markdown | 6 层结构化的 AI 友好内容 | P0 |
| 5 | **geo-content-optimizer** | 低引用页面重写器（核心） | 反馈闭环 A | 低引用页面 Markdown | 优化后的 Markdown（进 M9 v2） | P0 |
| 6 | **geo-metrics-tracker** | 指标系统设计（核心） | M11 | 快照数据/追踪需求 | 指标目录（AIGVR/SoM/citation）、看板与告警规则设计 | P0 |
| 7 | **geo-prompt-researcher** | prompt 监控列表来源（核心） | M11 输入 | 品类/品牌/竞品 | prompt 监控列表（discovery/comparison/how_to/definition） | P0 |
| 8 | **geo-competitor-scanner** | 竞品 GEO 情报（核心） | M11 | 竞品域名列表 | 竞品 GEO 策略扫描报告（schema/llms.txt/引用信号） | P0 |
| 9 | **geo-content-publisher** | 发布编排 | M10 Stage 4 | GeoPage[] + 渠道配置 | 多渠道发布计划（站点/博客/社媒/邮件变体） | P0 |
| 10 | **geo-fact-checker** | 质量门：事实核查 | M9 Stage 3 | 页面内容 + 知识库 YAML | 事实一致性核查报告 | P0 |
| 11 | **geo-hallucination-checker** | 质量门：幻觉拦截 | M9 Stage 3 | LLM 增强后的内容 | 幻觉标记与修正建议 | P0 |
| 12 | **geo-site-audit** | 站点自检（29 点审计） | M10 发布后 / 定期 | 站点 URL | GEO 就绪度评分 | P1 |
| 13 | **geo-som-strategist** | SoM 增长路线图 | 战略层（季度） | 品牌/品类/竞品扫描结果 | SoM 增长策略 | P1 |
| 14 | **geo-report-builder** | 定期报告生成 | M11 输出 | 快照数据 | 定期 GEO 绩效报告 | P1 |
| 15 | **geo-template-library** | 模板库（复用高引用模板） | M9 Stage 1 资源 | 模板需求 | 已验证的高引用内容模板 | P1 |
| 16 | **geo-bulk-processor** | 批量生成扩展 | M9 扩展 | 大批量页面请求 | 批量处理管道（千页级） | P1 |
| 17 | **geo-human-editor** | 去 AI 味（可选质量门） | M9 Stage 3（可选） | AI 生成内容 | 去 AI 味版本 | P2 |
| 18 | **geo-multilingual-optimizer** | 多语言扩展 | M10（Phase 3+） | 中文页面 | 多语言版本（en 等） | P2 |
| 19 | **geo-multimodal-tagger** | 多媒体标签（备用） | M10（Phase 3+） | 页面图片 | alt 文本 + ImageObject schema | P2 |
| 20 | **geo-local-optimizer** | 本地化（边缘场景） | 可选 | 本地化内容 | LocalBusiness schema | P2 |
| 21 | **geo-conversion-optimizer** | 转化优化（边缘） | 可选 | 页面 | 转化建议 | P2 |
| 22 | **geo-sentiment-optimizer** | 品牌情绪优化 | 战略层（Phase 4） | 品牌信号 | 情绪优化建议 | P2 |
| 23 | **geo-studio** | 战略总控编排 | 战略层（季度） | 品牌目标/优先级 | GEO 战略优先级路线图 | P1 |
| 24 | **geo-ai-plugin-builder** | AI 插件封装（远期） | Phase 4+ 远期 | 高价值内容/API | AI 工具/插件 | P2 |

**P0 = 架构刚需（Phase 1-2 必须接入）**；**P1 = 提升与扩展（Phase 3）**；**P2 = 增强与远期（Phase 4+）**。

---

## 8. 分阶段实施计划

### Phase 1：GEO 基础设施（1-2 周）
**目标：让 vibedollar 有"被 AI 看到"的最小骨架。**

- [ ] 新增 `data/geo_store.db` 全部表结构（§6）
- [ ] 新增 `models.py` 中 GeoPage / GeoContentRequest / PublishInput / TrackingReport 等 dataclass
- [ ] 搭建静态站点骨架（SSG 模板：首页/案例列表页/llms.txt/sitemap/robots 基础版）
- [ ] 新增 CLI 入口：`--module geo-init`（初始化库+站点骨架）、`--module geo-publish`（发布静态站）
- [ ] 用 geo-llms-txt 生成首版 llms.txt（手工维护的关键页清单）
- [ ] 用 geo-schema-gen 为首页生成 Organization + WebSite schema
- [ ] 部署静态站到可公开访问地址（CloudStudio / Vercel 类），验证 AI 爬虫可达

**产出**：可公开访问的空站点骨架 + llms.txt + 首页 schema + geo_store.db。

### Phase 2：内容工厂 V1（2-3 周）
**目标：把 304 案例 / 328 工具 / 38 渠道批量变成内容页。**

- [ ] 实现 M9 Stage 1 模板装配（Jinja2 模板 × 8 页面类型；优先 P1/P2/P3 单实体页）
- [ ] 实现实体反向索引（case↔tool↔channel 关联，写 geo_entity_links）
- [ ] 实现 M9 Stage 3 规则质量门（FAQ≥3、直接答案≤2 句、字段覆盖率≥80%）
- [ ] 接入 geo-structured-writer / geo-citation-writer 做 Stage 2 增强（按需付费开关 `enhance`）
- [ ] 接入 geo-fact-checker / geo-hallucination-checker 做事实核查与幻觉拦截
- [ ] 实现 M10 批量发布：每页 JSON-LD（geo-schema-gen）+ HTML 渲染 + sitemap 增量更新
- [ ] 批量生成并发布 670 个单实体页

**产出**：~670 个可公开访问的内容页，每页带 JSON-LD；llms.txt 全量更新。

### Phase 3：组合页与发布自动化（2-3 周）
**目标：覆盖 AI 高引用查询类型（对比/定义/数据/FAQ），并自动化发布。**

- [ ] 实现 P4 Combo Page（filters → 数据汇总表 + 案例列表；只生成有真实数据支撑的组合）
- [ ] 实现 P5 定义页（接入 M3 NeedClue）、P6 对比页（接入 M4 BenchmarkReport + M6 SolutionCard）
- [ ] 实现 P7 统计页（全库聚合：收入分布/工具排行/渠道排行）、P8 FAQ Hub（接入 M1 真实帖子问题池）
- [ ] 接入 geo-template-library 复用高引用模板；geo-bulk-processor 处理千页级批量
- [ ] 接入 geo-content-publisher 做发布编排（站点 + 可选博客/社媒分发变体）
- [ ] 接入 geo-site-audit 做发布后自检（schema 覆盖率、llms.txt 完整性），生成修复队列
- [ ] 多语言试点（geo-multilingual-optimizer，en 版）

**产出**：300-800 个组合/话题页；发布全自动化；站点 GEO 就绪度评分 ≥ 90%。

### Phase 4：追踪与反馈闭环（2-3 周）
**目标：让系统自己知道"什么被引用、什么没被引用、该怎么改"。**

- [ ] 实现 M11：geo_prompts 监控列表（geo-prompt-researcher 产种子 + M2 关键词 + M1 帖子）
- [ ] 实现采样器：用监控 prompt 问各引擎（手动/脚本），检测品牌提及与引用 URL
- [ ] 实现快照聚合：AIGVR / SoM / citation_count / coverage，写 geo_metrics_snapshots + geo_page_signals
- [ ] 接入 geo-metrics-tracker 设计指标看板与告警规则（引用突降/突升）
- [ ] 实现反馈闭环 A：低引用页面 → geo-content-optimizer 重写 → M9 v2 重新发布
- [ ] 实现反馈闭环 B：高引用案例 → 知识库 YAML 标记 `cited_by_ai`（M5/M6 可消费）
- [ ] 实现反馈闭环 C：新 prompt 信号 → M2/M3 需求发现
- [ ] 接入 geo-competitor-scanner 做季度竞品对照；geo-som-strategist 生成 SoM 路线图；geo-report-builder 出管理层报告
- [ ] （远期）geo-ai-plugin-builder：把高价值数据页封装成 AI 插件/tool

**产出**：完整追踪体系 + 自动重写循环 + 知识库置信度标记；GEO 成为 vibedollar 的持续自优化能力。

### 里程碑总览

```
Phase 1 ──► 空站点骨架 + llms.txt（可被爬）
Phase 2 ──► 670 内容页 + JSON-LD（可被引用）
Phase 3 ──► 组合页/对比页/统计页 + 全自动发布（覆盖高引用查询）
Phase 4 ──► 追踪 + 反馈闭环（持续自优化）
```

---

## 9. 风险与未尽事项

### 9.1 风险

| 风险 | 等级 | 缓解 |
|------|------|------|
| 知识库数据陈旧（案例收入过时）→ AI 引用过时数据损害可信度 | 高 | 每页标注 `last_verified_at`；M8/人工定期刷新 |
| 组合页产生"空壳页"（数据不足） | 中 | 组合页生成前做数据门槛校验（案例数 ≥ 3 才生成） |
| AI 引擎采样成本（付费 API 问 prompt） | 中 | 采样用低价引擎批量 + 高价引擎抽样 |
| LLM 增强引入幻觉 | 中 | Stage 3 强制 geo-fact-checker + geo-hallucination-checker；`enhance=false` 可全确定性生成 |
| 静态站被 AI 爬虫忽略 | 低 | robots.txt 显式允许 GPTBot/PerplexityBot/ClaudeBot/Google-Extended；sitemap 提交 |
| 多技能编排复杂度 | 低 | 技能是**编排参考**而非运行时依赖：每个环节都有纯代码兜底实现 |

### 9.2 未尽事项（需 Product Manager 确认）

1. **公开站点的品牌定位**：vibedollar 是作为"独立开发者数据平台"公开品牌，还是匿名数据源？影响 Organization schema 与 sameAs 设置。
2. **数据隐私/许可**：304 个案例是否都允许公开？（涉及真实产品收入数据）需要确认数据公开范围与脱敏规则。
3. **采样预算**：M11 每周期采样多少 prompt × 多少引擎？决定追踪频率与成本上限。
4. **多语言优先级**：zh 优先还是 en 优先？（en 对国际 AI 引擎引用率更高）
5. **geo-ai-plugin-builder 的远期形态**：是否要把知识库查询能力封装成 AI 插件（从"被动引用"升级为"被内嵌工具"）——建议 Phase 4 后再评估。

---

## 附录 A：融合后模块一览

```
M1  RedditCollector      （不变）
M2  KeywordExpander      （不变；输出多一个消费者：M11 prompt 种子）
M3  NeedInverter         （不变；输出多一个消费者：P5 定义页 / P8 FAQ Hub）
M4  BenchmarkAnalyzer    （不变；输出多一个消费者：P6 对比页）
M5  SolutionGenerator    （不变；输出多一个消费者：P6 对比页草稿）
M6  GrillValidator       （不变；输出多一个消费者：方案文章）
M7  KnowledgeService     （不变；成为 M9 主输入）
M8  CaseDiscoverer       （不变；新案例触发新内容页）
M9  GeoContentGenerator  ★新增：知识库/内部产物 → GeoPage[]
M10 GeoSchemaPublisher   ★新增：GeoPage[] → JSON-LD/llms.txt/静态站点
M11 GeoTracking          ★新增：AI 引用追踪 + 三类反馈闭环
```

## 附录 B：CLI / REST 扩展（新增端点）

| Endpoint | Modules | Pricing Model |
|:---------|:--------|:--------------|
| `POST /geo/generate` | M9 | per-page（template 免费 / llm_enhanced 计费） |
| `POST /geo/publish` | M10 | per-site-build |
| `POST /geo/track` | M11 | per-snapshot |
| `GET /geo/pages` | M9+M10 | per-query |
| `GET /geo/metrics` | M11 | per-query |
| `GET /geo/llms.txt` / `GET /geo/sitemap.xml` | M10 | 公开只读 |

CLI 新增：`--module geo-generate --page-type case --entity xxx`、`--module geo-publish`、`--module geo-track --snapshot`。

---

## 10. 附录 C：MCP + SKILL 双形态设计（v1.1）

> 产品决策（见 `docs/vibedollar-product-decisions.md`）：vibedollar 以 **SKILL（免费/BYOK）+ MCP（收费/VPS 托管）** 双形态对外。MCP 提供零 LLM 数据端点，SKILL 提供 prompt 方法论 + 编排（LLM 用用户 key）。

### 10.1 MCP 工具清单

| MCP 工具 | 对应模块 | 输入 | 输出 | LLM 依赖 |
|:---------|:--------|:-----|:-----|:---------|
| `vibe_knowledge` | M7 | 品类关键词 | 类似案例+收入参考 | **零 LLM**（读 YAML）核心 |
| `vibe_reddit` | M1 | 关键词 | Reddit 结构化帖子 | **零 LLM**（AnySearch+解析）核心 |
| `vibe_cases` | M7 | 过滤器 | 案例检索结果 | **零 LLM**（读 YAML）核心 |
| `vibe_keywords` | M2 | 种子词 | 扩展关键词 | 可 BYOK（用户 LLM） |
| `vibe_content` | M9 | 主题 | GEO 内容页 | 可 BYOK（用户 LLM） |

**核心原则：MCP 核心工具（vibe_knowledge / vibe_reddit / vibe_cases）设计成零 LLM 依赖**——vibedollar "卖数据不卖计算"，成本 = VPS + AnySearch，与用户 LLM 用量无关。

### 10.2 SKILL 分发物（免费）

```
vibedollar SKILL.md（一行粘贴到 agent）
├── 前置: 注册 vibedollar 拿 API key
├── 数据获取: 怎么调 MCP 的 vibe_* 工具
├── prompt 方法论: 需求反转/竞品分析/grill 验证 的提示词
└── 分析编排: LLM 调用全用用户的 key（BYOK）
```

SKILL 免费 = 病毒式获客：用户 agent 装上 skill，vibedollar 数据能力变成 agent"肌肉记忆"。

### 10.3 计费

- 固定免费额度体验（如 $1 或 5 次调用）→ 订阅制收费
- 收费点：MCP 数据端点访问（订阅），SKILL 免费开放

### 10.4 获客双通道

```
Reddit 人类用户 ←── vibedollar 发现管线（M1-M8）──→ 人类产品
Agent 用户     ←── GEO 内容站 + MCP + SKILL ──→ AI 引擎引用/调用

同一个知识库，两个获客面
```

### 10.5 部署

- MCP server 远端托管（租 VPS）
- GEO 内容站静态托管（CloudStudio / Vercel 类）
- 与 GEO 内容站互补：内容站 = 被动引用（AI 爬取），MCP = 主动调用（agent 直接调）

---

## 核心结论回顾

针对 5 个核心问题，本设计给出的答案：

1. **新模块还是横向能力？** → 双轨制：M9/M10/M11 三个新模块 + 一条统一的 GEO Content Factory 横向转换通道，M1-M8 保持不动、只增加输出消费者。
2. **知识库 → 内容工厂？** → 8 类页面（670 单实体页确定性生成 + 300-800 组合/话题页），4 阶段生成管线（模板装配→技能增强→质量门→发布），输出 Markdown + JSON-LD + llms.txt + 静态 HTML。
3. **数据流？** → 知识库 YAML → M9 内容页 → M10 站点资产 → 公开站点 → AI 爬虫 → AI 引擎引用 → M11 快照 → 三类反馈回流（重写/置信度/需求信号）。
4. **追踪反馈？** → M11 监控 AIGVR/SoM/citation 指标，低引用页面自动进重写队列，高引用案例回流知识库置信度标记，新 prompt 回流 M2/M3 发现管线。
5. **与现有模块关系？** → 每个 M1-M8 产物都有明确的 GEO 消费者：M6 验证过的 SolutionCard 直接变成 AI 可引用方案文章（grill = 事实核查）；M1 真实帖子变成 FAQ 问题池；M4 BenchmarkReport 变成对比页。

**建议下一步**：由 Product Manager 确认 §9.2 的 5 个未尽事项（尤其数据公开范围与品牌定位），然后工程师按 Phase 1 开始实施。
