# vibedollar GEO Phase 1 详细设计

> 版本：v1.0
> 作者：软件架构师（高见远）
> 日期：2026-08-07
> 上游输入：`docs/vibedollar-geo-architecture.md`（v1.1）、`docs/vibedollar-product-decisions.md`（v1.0）、`knowledge/` 实际数据抽样

---

# Part A: 系统设计

## 1. 实施路线与关键技术选型

### 1.1 范围界定（Phase 1 做什么 / 不做什么）

依据架构文档 §8 Phase 1 定义，并结合产品决策（vibedollar.net 英文站、Starter Story 注明出处、静态托管）：

| 在范围（Phase 1） | 不在范围（Phase 2+） |
|---|---|
| geo_store.db 最小集建库（6 张表） | 批量生成 306 案例/332 工具/40 渠道内容页 |
| 静态站点骨架（首页/列表占位/llms.txt/sitemap/robots） | JSON-LD 全页覆盖（Article/FAQPage/Product/HowTo/Dataset） |
| 首页 Organization + WebSite JSON-LD | M9 Stage 2 LLM 技能增强（enhance=true） |
| CLI 入口：`--module geo-init` / `geo-publish` / `geo-verify` | 组合页/对比页/统计页/FAQ Hub（P4-P8） |
| 部署到 CloudStudio/Vercel 并验证 AI 爬虫可达 | M11 全量追踪（快照/SoM/AIGVR） |
| **内容归一化 + 质量门代码实现并单测**（为 Phase 2 铺路，可选产出 3-5 个试点案例页验证链路） | geo_entity_links 反向索引落库（代码 T04 实现，落库在 Phase 2 激活） |

> 设计决策（经裁剪）：团队要求"Phase 1 最小表集 + 留好扩展字段"，故 10 张表中 Phase 1 建 6 张（§4），其余 4+2 张在 Phase 2/4 建，DDL 在架构文档 §6 已定稿，本设计 §4.2 给出排期表。

### 1.2 难点分析与选型

| 难点 | 应对 | 选型 |
|---|---|---|
| AI 爬虫（GPTBot/PerplexityBot/ClaudeBot）必须能读懂站点 | robots.txt 显式放行 + llms.txt 作为 AI 入口 + sitemap.xml 全量登记 + 每页 canonical | 纯静态 HTML，无 JS 渲染依赖 |
| 306 个案例 YAML 字段稀疏、部分中文（tagline 为中文） | 模板只消费"语言无关字段"（revenue/tech/stack/channel/url），英文文案由模板固定英文骨架 + Phase 2 决定翻译策略（见 §10 待明确事项 5） | 确定性模板优先 |
| 零成本批量生成 | 模板生成零 LLM；`generated_by='template'` 审计字段；LLM 增强是可选开关 | stdlib `string.Template` |
| 站点生成可重复、可校验 | 生成器是纯函数（输入 SiteConfig + 知识库 → 输出 site/ 目录 + 写 geo_store.db）；每页过质量门才发布 | 分层：数据层/内容层/渲染层/发布层/Schema 层 |
| 与现有代码库风格一致 | 沿用 `pipeline/` 包、`cli.py --module` 路由、`store.py` 的 sqlite3+executescript 惯例、dataclass 契约（models.py 风格） | Python 标准库 + 既有 PyYAML |

### 1.3 架构模式

分层（Layered），与架构文档 §1.2 一致，Phase 1 只实现加粗部分：

```
L1 数据层:   geo_store.db（GeoStore）★ / knowledge/*.yaml（PyYAML 读）
L2 内容层:   GeoContentGenerator（YAML→GeoPage，质量门）★（代码本期实现，批量 Phase 2）
L3 渲染层:   HtmlRenderer + TemplateLoader（string.Template）★
L4 Schema层: GeoSchemaBuilder（JSON-LD）★
L5 发布层:   GeoSiteGenerator（site/ 产物）★
L6 入口层:   cli.py --module geo-init / geo-publish / geo-verify ★
```

依赖方向严格单向：L6→L5→L4/L3→L2→L1，禁止反向引用；每层可独立单测。

---

## 2. 文件清单

```
pipeline/
├── cli.py                     # (修改) 增加 geo-init / geo-publish / geo-verify / geo-generate 路由
├── geo_config.py              # (新增) SiteConfig dataclass + 默认值（site_url/brand/output_dir）
├── geo_models.py              # (新增) GeoPage/GeoContentRequest/PublishInput/QualityReport dataclass
├── geo_store.py               # (新增) GeoStore：Phase 1 六表 DDL + CRUD
├── geo_templates.py           # (新增) 模板加载器（string.Template 注册表）+ render(name, data)
├── geo_render.py              # (新增) HTML 渲染工具（escape/section/table/faq/jsonld 注入）
├── geo_schema.py              # (新增) JSON-LD 生成器（Organization/WebSite/Article/FAQPage/Product）
├── geo_site_generator.py      # (新增) 站点生成器编排（首页/llms/sitemap/robots/列表/案例页）
├── geo_content.py             # (新增) YAML→GeoPage 归一化 + 质量门（Phase 2 批量激活，本期实现+单测）
└── geo_index.py               # (新增) 实体反向索引（case↔tool↔channel，Phase 2 落库）

templates/geo/
├── base.html.tmpl             # 页面骨架（head/nav/footer + JSON-LD slot + 溯源 footer）
├── home.html.tmpl             # 首页
├── listing.html.tmpl          # 列表页（cases/tools/channels 通用）
├── case.html.tmpl             # 案例页（Phase 2 激活）
├── tool.html.tmpl             # 工具页（Phase 2 激活）
├── channel.html.tmpl          # 渠道页（Phase 2 激活）
├── llms.txt.tmpl              # llms.txt
├── sitemap.xml.tmpl           # sitemap.xml
└── robots.txt.tmpl            # robots.txt

site/                          # 生成产物（提交 git，静态托管直接部署）
├── index.html  ├── llms.txt  ├── sitemap.xml  ├── robots.txt
├── assets/css/site.css
├── cases/index.html  ├── tools/index.html  ├── channels/index.html
└── stats/index.html           # Phase 3 占位（可选）

tests/
├── test_geo_store.py          # DDL/CRUD/约束单测
├── test_geo_content.py        # 归一化 + 质量门单测
└── test_geo_schema.py         # JSON-LD 可解析 + 必填字段单测

scripts/
├── deploy.md                  # CloudStudio/Vercel 部署步骤
└── check_ai_crawlable.py      # 部署后可达性自检（robots/llms/sitemap/index 200 检查）

data/
└── geo_store.db               # 生成产物（geo-init 创建）
```

---

## 3. 数据模型与接口（classDiagram）

```mermaid
classDiagram
    class SiteConfig {
        +str site_url = "https://vibedollar.net"
        +str brand_name = "vibedollar"
        +str brand_logo
        +str brand_description
        +Path output_dir = "site/"
        +Path knowledge_dir = "knowledge/"
        +list[str] languages = ["en"]
        +list[str] ai_crawlers = ["GPTBot","OAI-SearchBot","PerplexityBot","ClaudeBot","anthropic-ai","Google-Extended","CCBot"]
    }
    class GeoStore {
        +Path db_path
        +__init__(db_path)
        +init_schema() None
        +upsert_page(page GeoPage) int
        +get_page(slug str) GeoPage|None
        +list_pages(status str|None, page_type str|None) list[GeoPage]
        +add_page_version(page_id int, content_md str, changelog str) None
        +save_schema(page_id int, schema_type str, jsonld dict, valid bool) None
        +save_site_asset(asset_type str, content str) None
        +upsert_prompt(prompt str, category str, source str) int
        +record_citation(ai_source str, query str, entity_slug str, snippet str) None
        +get_citations(entity_slug str) list[dict]
    }
    class GeoPage {
        +str page_type
        +str slug
        +str title
        +str status = "draft"
        +str direct_answer = ""
        +str content_md = ""
        +list faqs = []
        +list tables = []
        +dict entity_refs = {}
        +str source_yaml = ""
        +str schema_hint = ""
        +float confidence = 0.0
        +str generated_by = "template"
        +int version = 1
        +float last_verified_at = 0.0
    }
    class GeoContentRequest {
        +str page_type
        +str entity_id
        +dict filters = {}
        +str topic = ""
        +dict knowledge_base = {}
        +bool enhance = False
    }
    class PublishInput {
        +list pages = []
        +str site_url
        +SiteConfig config
        +Path output_dir
    }
    class PublishResult {
        +list html_pages
        +str llms_txt
        +str sitemap_xml
        +str robots_txt
        +int page_count
        +dict schema_validation
    }
    class QualityReport {
        +bool passed
        +float coverage
        +list issues
        +int faq_count
        +str summary
    }
    class GeoContentGenerator {
        +normalize_case_yaml(path) dict
        +build_case_page(data dict, index GeoEntityIndex) GeoPage
        +build_tool_page(tool dict, index GeoEntityIndex) GeoPage
        +build_channel_page(channel dict, index GeoEntityIndex) GeoPage
        +quality_gate(page GeoPage) QualityReport
        +generate_page(req GeoContentRequest) GeoPage
    }
    class GeoEntityIndex {
        +build_index(cases_dir, tools_dir, channels_dir) GeoEntityIndex
        +cases_for_tool(tool str) list[str]
        +cases_for_channel(channel str) list[str]
        +tools_for_case(case str) list[str]
        +channels_for_case(case str) list[str]
    }
    class TemplateLoader {
        +load(name str) Template
        +render(name str, data dict) str
    }
    class HtmlRenderer {
        +escape(text str) str
        +render_table(headers list, rows list) str
        +render_faqs(faqs list) str
        +render_jsonld(obj dict) str
        +render_page(template_name str, page GeoPage, extra dict) str
    }
    class GeoSchemaBuilder {
        +organization_jsonld() dict
        +website_jsonld() dict
        +article_jsonld(page GeoPage) dict
        +faq_jsonld(page GeoPage) dict
        +product_jsonld(page GeoPage) dict
        +validate(obj dict) bool
    }
    class GeoSiteGenerator {
        +generate_site(config SiteConfig, store GeoStore) PublishResult
        +generate_homepage(store, config) Path
        +generate_llms_txt(store, config) Path
        +generate_sitemap(store, config) Path
        +generate_robots(config) Path
        +generate_listing(page_type str, store, config) Path
        +generate_case_html(page GeoPage, store, config) Path
        -_write_file(path Path, content str) Path
    }

    GeoStore --> GeoPage : upsert/read
    GeoContentGenerator --> GeoPage : produces
    GeoContentGenerator --> QualityReport : gates
    GeoContentGenerator --> GeoEntityIndex : uses
    GeoSiteGenerator --> TemplateLoader : renders
    GeoSiteGenerator --> HtmlRenderer : renders
    GeoSiteGenerator --> GeoSchemaBuilder : embeds JSON-LD
    GeoSiteGenerator --> GeoStore : writes assets/pages
    HtmlRenderer --> GeoPage : takes page data
```

> 实现约定：所有 dataclass 放入 `pipeline/geo_models.py`（与 models.py 同风格，`from __future__ import annotations`）；模块间只传 dataclass，不传裸 dict（内部辅助函数除外）。

---

## 4. geo_store.db 完整 DDL（Phase 1 最小集）

### 4.1 Phase 1 建表（6 张，geo-init 创建）

沿用现有 store.py 惯例：sqlite3 + `executescript`、REAL 时间戳（unix epoch）、TEXT JSON 字段。

```sql
-- ============================================================
-- data/geo_store.db — GEO 内容与追踪层（Phase 1 v1.0）
-- 约定：
--   REAL 时间戳 = unix epoch（与 posts.db/need_store.db 一致）
--   TEXT JSON 字段在写入前必须 json.loads 可解析
--   append-only 表绝不 UPDATE；内容表允许 UPDATE 且 version 递增
-- ============================================================
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ── 1. 内容页主表（M9 写 / M10、M11 读）─────────────────────────
CREATE TABLE IF NOT EXISTS geo_pages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    page_type       TEXT NOT NULL CHECK (page_type IN
                      ('case','tool','channel','combo','definition',
                       'comparison','statistics','faq_hub','home','listing')),
    slug            TEXT UNIQUE NOT NULL,      -- 稳定 URL 路径，不含域名（如 cases/bannerbear.html）
    title           TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'draft'
                      CHECK (status IN ('draft','ready','published','archived')),
    direct_answer   TEXT DEFAULT '',           -- 首句直接答案（≤2 句）
    content_md      TEXT DEFAULT '',           -- 结构化 Markdown 正文
    faqs_json       TEXT DEFAULT '[]',         -- [{"q","a"}]
    tables_json     TEXT DEFAULT '[]',         -- [{"caption","headers","rows"}]
    entity_refs_json TEXT DEFAULT '{}',        -- {"cases":[],"tools":[],"channels":[]}
    source_yaml     TEXT DEFAULT '',           -- 溯源：knowledge/cases/xxx.yaml
    schema_hint     TEXT DEFAULT '',           -- 建议 JSON-LD 类型（逗号分隔）
    confidence      REAL NOT NULL DEFAULT 0 CHECK (confidence BETWEEN 0 AND 100),
    generated_by    TEXT NOT NULL DEFAULT 'template'
                      CHECK (generated_by IN ('template','llm_enhanced','manual')),
    version         INTEGER NOT NULL DEFAULT 1,
    last_verified_at REAL,                     -- 数据核对时间（缓解陈旧数据风险）
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    published_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_pages_status ON geo_pages(status);
CREATE INDEX IF NOT EXISTS idx_pages_type   ON geo_pages(page_type);
CREATE INDEX IF NOT EXISTS idx_pages_slug   ON geo_pages(slug);

-- ── 2. 页面版本历史（M9 写，append-only）────────────────────────
CREATE TABLE IF NOT EXISTS geo_page_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER NOT NULL REFERENCES geo_pages(id) ON DELETE CASCADE,
    version     INTEGER NOT NULL,
    content_md  TEXT DEFAULT '',
    changelog   TEXT DEFAULT '',               -- 如 "low_citation rewrite v2"
    created_at  REAL NOT NULL,
    UNIQUE(page_id, version)
);

-- ── 3. Schema 产物（M10 写）─────────────────────────────────────
CREATE TABLE IF NOT EXISTS geo_schemas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id     INTEGER REFERENCES geo_pages(id) ON DELETE CASCADE,
    schema_type TEXT NOT NULL,                 -- Organization/WebSite/Article/FAQPage/Product/HowTo/Dataset
    jsonld      TEXT NOT NULL,
    valid       INTEGER NOT NULL DEFAULT 0,    -- json.loads 校验 0/1
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schemas_page ON geo_schemas(page_id);

-- ── 4. 站点资产（M10 写，每次发布重建）──────────────────────────
CREATE TABLE IF NOT EXISTS geo_site_assets (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_type   TEXT NOT NULL,                -- llms.txt / sitemap.xml / robots.txt / index.html
    content      TEXT NOT NULL,
    generated_at REAL NOT NULL
);

-- ── 5. prompt 监控列表（M11 写；Phase 1 手工种子）────────────────
CREATE TABLE IF NOT EXISTS geo_prompts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt      TEXT UNIQUE NOT NULL,
    category    TEXT DEFAULT 'discovery'
                  CHECK (category IN ('discovery','how_to','comparison','definition','recommendation')),
    source      TEXT DEFAULT 'manual',         -- prompt_researcher/keyword_expander/reddit/tracking/manual
    priority    TEXT DEFAULT 'grow' CHECK (priority IN ('critical','grow','maintain')),
    status      TEXT DEFAULT 'active' CHECK (status IN ('active','paused')),
    created_at  REAL NOT NULL
);

-- ── 6. AI 引用聚合表（M11 写，Phase 1 即启用）───────────────────
-- 按 ai_source × query × entity_slug 聚合；每次采样 upsert count+1
CREATE TABLE IF NOT EXISTS geo_citations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ai_source   TEXT NOT NULL,                 -- chatgpt/perplexity/gemini/claude/deepseek/manual
    query       TEXT NOT NULL,                 -- 触发引用的用户 prompt
    entity_slug TEXT NOT NULL,                 -- 被引用页 slug（如 cases/bannerbear.html）
    page_id     INTEGER REFERENCES geo_pages(id) ON DELETE SET NULL,
    count       INTEGER NOT NULL DEFAULT 1 CHECK (count >= 0),
    first_seen  REAL NOT NULL,
    last_seen   REAL NOT NULL,
    snippet     TEXT DEFAULT '',               -- 最近一次引用原文片段（可回溯）
    UNIQUE(ai_source, query, entity_slug)
);
CREATE INDEX IF NOT EXISTS idx_citations_slug   ON geo_citations(entity_slug);
CREATE INDEX IF NOT EXISTS idx_citations_source ON geo_citations(ai_source);
CREATE INDEX IF NOT EXISTS idx_citations_query  ON geo_citations(query);
```

### 4.2 扩展表排期（Phase 1 不建，DDL 已在架构文档 §6 定稿）

| 表 | 建表时机 | 用途 |
|---|---|---|
| geo_entity_links | Phase 2（M9 实体索引落库） | case↔tool↔channel 反向关联 |
| geo_metrics_snapshots | Phase 4（M11 快照） | prompt×engine×date 唯一快照 |
| geo_mentions | Phase 4（M11 明细） | 引用原文片段、cited_url（geo_citations 是聚合视图，mentions 是明细） |
| geo_page_signals | Phase 4（M11 聚合） | 每页 citation_count/SoM/AIGVR 贡献 |
| geo_feedback_actions | Phase 4（反馈闭环） | rewrite/optimize 动作队列 |
| geo_competitor_scans | Phase 4（竞品扫描） | 竞品 llms/schema 扫描快照 |

> 关系说明：`geo_citations`（本表聚合，Phase 1 就绪）与 `geo_mentions`（Phase 4 明细）并存——先有计数，后有明细回溯；不冲突。

---

## 5. 静态站目录结构与 URL 规范

### 5.1 目录树（生成产物）

```
site/                                  # 静态托管根目录（提交 git，CloudStudio/Vercel 直接部署）
├── index.html                         # 首页（Organization + WebSite JSON-LD）
├── llms.txt                           # AI 爬虫入口（llmstxt.org 规范）
├── llms-full.txt                      # (可选，Phase 2 全量版)
├── sitemap.xml
├── robots.txt
├── 404.html                           # (可选) 静态托管 404
├── assets/
│   └── css/
│       └── site.css                   # 极简样式（手写，无构建工具）
├── cases/
│   ├── index.html                     # 案例列表（Phase 1 占位骨架，Phase 2 填充）
│   └── bannerbear.html                # 案例页（Phase 2 批量生成，一页一文件）
├── tools/
│   ├── index.html
│   └── cursor.html                    # 工具页（Phase 2）
├── channels/
│   ├── index.html
│   └── twitter.html                   # 渠道页（Phase 2）
└── stats/
    └── index.html                     # 数据汇总占位（Phase 3）
```

### 5.2 URL 规范（slug 规则）

| 页面 | 源数据 | 规范 URL | 示例 | 阶段 |
|---|---|---|---|---|
| 首页 | 模板（手工英文文案） | `/` | https://vibedollar.net/ | P1 |
| 案例列表 | geo_pages(page_type='case') | `/cases/` | https://vibedollar.net/cases/ | P1 占位 / P2 填充 |
| 案例页 | knowledge/cases/{id}.yaml | `/cases/{id}.html` | https://vibedollar.net/cases/bannerbear.html | P2 |
| 工具列表 | geo_pages(page_type='tool') | `/tools/` | https://vibedollar.net/tools/ | P1 占位 / P2 填充 |
| 工具页 | knowledge/toolchains/{tool}.yaml | `/tools/{tool}.html` | https://vibedollar.net/tools/cursor.html | P2 |
| 渠道列表 | geo_pages(page_type='channel') | `/channels/` | https://vibedollar.net/channels/ | P1 占位 / P2 填充 |
| 渠道页 | knowledge/acquisition/{channel}.yaml | `/channels/{channel}.html` | https://vibedollar.net/channels/twitter.html | P2 |
| 统计页 | 全库聚合 | `/stats/` | https://vibedollar.net/stats/ | P3 |

**slug 规则（硬性）**：
1. 小写 kebab-case，仅 ASCII `[a-z0-9-]`，禁止空格/大写/下划线/中文；
2. case slug = YAML 文件 basename（已符合 kebab）；tool slug = toolchains YAML 的 `tool` 字段（如 cursor、ahrefs）；channel slug = acquisition YAML 的 `channel` 字段（如 twitter、email_marketing）；
3. 兜底：`slugify()` 统一清洗（lowercase → 空格转 `-` → 去非法字符 → 空则回退 `item`）；
4. 冲突：同一 slug 不同 page_type 允许（cases/cursor.html 与 tools/cursor.html 并存）；同 type 内 UNIQUE；
5. canonical URL 全站一致：页面 `<link rel="canonical">` 必须与 sitemap.xml 登记完全一致（用 `site_url + "/" + slug` 拼装）；
6. 列表页/首页的 sitemap URL 以 `/` 结尾；内容页以 `.html` 结尾。

---

## 6. llms.txt 内容结构（AI 爬虫最先读的文件）

依据 llmstxt.org 规范：`# 标题` → `> 站点说明（1-2 句）` → `## 分区` → `- [链接](URL): 一句话描述`。Phase 1 为手工维护的关键页清单（架构文档 Phase 1 定义），Phase 2 由 geo_llms_txt 全量生成并补充 `llms-full.txt`。

```markdown
# vibedollar

> vibedollar is an independent developer SaaS case study database. We analyze 300+ bootstrapped startups and publish their revenue (MRR), tech stacks, acquisition channels, and business models. All data is derived from public founder interviews on Starter Story.

## Key pages
- [Home](https://vibedollar.net/): Overview of vibedollar, the dataset we publish, and how to navigate the site
- [Case Studies](https://vibedollar.net/cases/): 300+ indie SaaS case studies with MRR, tech stack, and acquisition channel
- [Tools](https://vibedollar.net/tools/): Tech tools ranked by how often bootstrapped SaaS use them
- [Channels](https://vibedollar.net/channels/): Acquisition channels ranked by usage and typical revenue

## Notes
- All revenue figures are monthly recurring revenue (MRR) in USD, as reported in public Starter Story interviews.
- Data source: Starter Story (https://starterstory.com). vibedollar provides secondary analysis and aggregation.
- Contact: hello@vibedollar.net
```

**规范要点**：
- 首行必须是 `# <站点名>`；`>` 说明 ≤2 句，直接告诉 AI "这里有什么数据"；
- 每个链接一行，`- [锚文本](URL): 描述`；描述必须具体（含数字/实体名，AI 引用时直接取用）；
- 只放公开页面；Phase 1 不放 `/stats/` 等未建页；
- Phase 2 按页面类型分节（`## Case studies` 下列全部 306 页），并生成 `llms-full.txt` 携带全量正文。

---

## 7. 首页 HTML 骨架（含 Organization + WebSite JSON-LD，英文）

由 `geo_site_generator.generate_homepage()` 渲染 `templates/geo/home.html.tmpl` 生成，核心内容如下（动态部分用 `$` 占位）：

```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>vibedollar — Independent SaaS Revenue &amp; Growth Case Studies</title>
  <meta name="description" content="vibedollar analyzes 300+ bootstrapped SaaS businesses: MRR, tech stacks, acquisition channels, and business models. Data source: Starter Story.">
  <link rel="canonical" href="https://vibedollar.net/">
  <link rel="stylesheet" href="/assets/css/site.css">

  <!-- Organization schema -->
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "Organization",
    "@id": "https://vibedollar.net/#organization",
    "name": "vibedollar",
    "url": "https://vibedollar.net",
    "logo": "https://vibedollar.net/assets/logo.png",
    "description": "Independent developer SaaS case study database: revenue, tech stacks, and acquisition channels for 300+ bootstrapped startups.",
    "sameAs": []
  }
  </script>

  <!-- WebSite schema -->
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "WebSite",
    "@id": "https://vibedollar.net/#website",
    "name": "vibedollar",
    "url": "https://vibedollar.net",
    "description": "Searchable database of bootstrapped SaaS case studies with revenue, tech stack, and growth data.",
    "publisher": { "@id": "https://vibedollar.net/#organization" },
    "inLanguage": "en"
  }
  </script>
</head>
<body>
  <header>
    <nav aria-label="Main">
      <a class="brand" href="/">vibedollar</a>
      <a href="/cases/">Case Studies</a>
      <a href="/tools/">Tools</a>
      <a href="/channels/">Channels</a>
    </nav>
  </header>

  <main>
    <h1>Independent SaaS Revenue &amp; Growth Data</h1>
    <p class="lede">vibedollar analyzes <strong>300+ bootstrapped startups</strong> and publishes what
    they earn (MRR), how they build (tech stack), and how they grow (acquisition channels).
    Every figure is sourced from public founder interviews.</p>

    <section aria-label="Dataset highlights">
      <h2>What's inside</h2>
      <ul>
        <li><a href="/cases/">306 case studies</a> with monthly revenue and founder stories</li>
        <li><a href="/tools/">332 tools</a> ranked by real usage</li>
        <li><a href="/channels/">40 acquisition channels</a> with typical revenue outcomes</li>
      </ul>
    </section>

    <section aria-label="Methodology">
      <h2>Methodology</h2>
      <p>All data is derived from public interviews published on Starter Story.
      vibedollar provides secondary analysis, aggregation, and comparison.
      Figures are monthly recurring revenue (MRR) in USD as reported by founders.</p>
    </section>
  </main>

  <footer>
    <p>Data source: <a href="https://starterstory.com" rel="nofollow noopener">Starter Story</a> · © $year vibedollar</p>
  </footer>
</body>
</html>
```

**schema 要点**：`@id` 互链（publisher 指向 Organization @id）、`inLanguage: en`、`sameAs` 预留（Phase 3 接入社交媒体）；Organization logo 若暂缺可先用文字版（见 §10 待明确事项 4）。

---

## 8. 生成管线设计

### 8.1 pipeline/geo_site_generator.py 模块结构（函数清单 + 输入输出）

| 函数 | 输入 | 输出 | 阶段 |
|---|---|---|---|
| `generate_site(config, store)` | SiteConfig, GeoStore | PublishResult（html_pages/llms/sitemap/robots/page_count/schema_validation） | P1 入口 |
| `generate_homepage(store, config)` | GeoStore, SiteConfig | Path(site/index.html) | P1 |
| `generate_llms_txt(store, config)` | GeoStore, SiteConfig | Path(site/llms.txt) | P1 |
| `generate_sitemap(store, config)` | GeoStore, SiteConfig | Path(site/sitemap.xml) | P1 |
| `generate_robots(config)` | SiteConfig | Path(site/robots.txt) | P1 |
| `generate_listing(page_type, store, config)` | str, GeoStore, SiteConfig | Path(site/{type}/index.html) | P1 占位 / P2 填充 |
| `generate_case_html(page, store, config)` | GeoPage, GeoStore, SiteConfig | Path(site/cases/{slug}.html) | P2 激活（本期可选试点） |
| `_collect_pages(store)` | GeoStore | list[GeoPage]（status='published'） | 内部 |
| `_write_file(path, content)` | Path, str | Path | 内部（幂等覆盖） |

关键行为约定：
- `generate_site` 顺序：robots → llms.txt → sitemap → 列表占位 → 首页 →（P2：全部内容页）；每步写 `geo_site_assets`；
- 幂等：重复运行覆盖 site/ 且 upsert geo_pages（version 递增只发生在内容变化时）；
- 失败隔离：单页生成失败只记日志，不中断全站（批量场景关键）。

### 8.2 模板机制：stdlib string.Template（标准库优先）

**选型结论：Phase 1 用 `string.Template`，不用 jinja2。**

理由：
1. 现有仓库零构建工具、依赖极简（sqlite3/argparse/PyYAML），Phase 1 页面全是简单替换（标题/段落/JSON-LD），无循环/条件逻辑；
2. 模板集中在 `templates/geo/`，渲染统一走 `TemplateLoader.render(name, data)`——**Phase 2 若需复杂逻辑（列表循环、条件节），把 render() 内部换成 jinja2 即可，调用方零改动**；
3. `string.Template` 的 `$var` 与内容冲突风险低；内容一律先经 `HtmlRenderer.escape()` 再替换。

`geo_templates.py` 设计：
```python
TEMPLATE_DIR = Path(__file__).parent.parent / "templates" / "geo"
_cache: dict[str, Template] = {}

def load(name: str) -> Template:      # 惰性加载 + 缓存
def render(name: str, data: dict) -> str:   # data 中所有 str 值已 escape（jsonld 除外）
```

### 8.3 确定性模板生成 case 页流程（knowledge/cases/*.yaml → HTML）

这是 Phase 2 批量生成的预演，**本期实现代码 + 单测**，可选跑 3-5 个试点页：

```
knowledge/cases/{id}.yaml
   │ ① geo_index.build_index() 扫描 cases/toolchains/acquisition → 反向索引
   ▼
geo_content.normalize_case_yaml(path) → 规范化 dict
   │    - 字段默认值（revenue_mrr=0 保留、空列表补 []、tagline 转英文骨架文案）
   │    - format_mrr()（4200000 → "$4.2M MRR"）
   ▼
geo_content.build_case_page(data, index) → GeoPage
   │    - direct_answer 由字段拼装："{name} is a bootstrapped SaaS that reached ${mrr} MRR..."
   │    - tables：关键指标 / 技术栈 / 获客渠道 / 时间线（无数据节自动省略）
   │    - faqs：字段自动生成 ≥3（"What does {name} do?" "How much revenue..." "What stack..."）
   ▼
quality_gate(page) → QualityReport（见 §8.4）
   │    ✗ 不过 → 记 issue，page.status='draft'，不进 sitemap
   ▼
geo_schema：article_jsonld + faq_jsonld + product_jsonld（三块 JSON-LD）
   ▼
geo_render.render_page('case.html.tmpl', page, schema_jsonld) → HTML
   ▼
geo_site_generator.generate_case_html() → site/cases/{slug}.html
   │    + geo_store.upsert_page(page)（status='published'）
   ▼
sitemap.xml / llms.txt 增量更新 → 全站发布
```

### 8.4 页面质量门（什么算合格页面）

| # | 检查项 | 规则 | 失败处理 |
|---|---|---|---|
| 1 | 必填字段 | name 非空；revenue_mrr 字段存在（可为 0）；sources 非空 | 拒绝生成，记 issue |
| 2 | 直接答案 | 非空且 ≤2 句 | 拒绝 |
| 3 | FAQ 数 | ≥3（不足自动补） | 补足后仍 <3 → 拒绝 |
| 4 | 字段覆盖率 | ≥60% → published；<60% → draft | draft 不进 sitemap/llms |
| 5 | 空节处理 | 无数据节不渲染空表 | 自动省略（不算失败） |
| 6 | HTML 转义 | 所有动态文本 escape | 渲染层强制（单测覆盖） |
| 7 | JSON-LD | json.loads 可解析且含必填键 | 拒绝发布 |
| 8 | 溯源 | 页面含 "Data source: Starter Story" + 链接 | 模板强制，缺则拒绝 |
| 9 | 输出完整性 | 文件非空且 <1MB | 拒绝 |
| 10 | 确定性 | 同一 YAML 两次生成字节一致 | 单测断言 |

QualityReport 输出字段：`passed/coverage/issues/faq_count/summary`，写日志；PublishResult.schema_validation 汇总全站校验。

---

## 9. 程序调用流（sequenceDiagram）

### 9.1 Phase 1 主流程：geo-init + geo-publish（建库 → 生成站点骨架）

```mermaid
sequenceDiagram
    actor Dev
    participant CLI as cli.py
    participant Store as GeoStore
    participant Tpl as TemplateLoader
    participant Render as HtmlRenderer
    participant Schema as GeoSchemaBuilder
    participant Gen as GeoSiteGenerator
    participant FS as site/ 目录

    Dev->>CLI: python -m pipeline --module geo-init
    CLI->>Store: GeoStore(data/geo_store.db)
    Store->>Store: init_schema()  # 6 表 DDL
    Store-->>CLI: db ready
    CLI-->>Dev: geo_store.db 创建完成

    Dev->>CLI: python -m pipeline --module geo-publish
    CLI->>Gen: generate_site(config, store)
    Gen->>Schema: organization_jsonld() + website_jsonld()
    Schema-->>Gen: dict
    Gen->>Render: render_jsonld(org) + render_jsonld(web)
    Gen->>Tpl: render('robots.txt.tmpl', {crawlers, sitemap})
    Gen->>FS: _write_file(site/robots.txt)
    Gen->>Tpl: render('llms.txt.tmpl', {pages})
    Gen->>FS: _write_file(site/llms.txt)
    Gen->>Tpl: render('sitemap.xml.tmpl', {urls})
    Gen->>FS: _write_file(site/sitemap.xml)
    Gen->>Tpl: render('listing.html.tmpl', {type:'cases'})
    Gen->>FS: _write_file(site/cases/index.html)
    Gen->>Tpl: render('home.html.tmpl', {org_jsonld, web_jsonld, year})
    Gen->>FS: _write_file(site/index.html)
    Gen->>Store: save_site_asset(...)  # 每次发布留痕
    Gen-->>CLI: PublishResult(page_count, schema_validation)
    CLI-->>Dev: 站点骨架生成完毕（可部署）

    Dev->>CLI: python -m pipeline --module geo-verify --url https://...
    CLI-->>Dev: robots/llms/sitemap/index HTTP 200 + schema 可解析 报告
```

### 9.2 Phase 2 预演：case 页确定性生成（本期实现代码，批量激活在 Phase 2）

```mermaid
sequenceDiagram
    participant C as GeoContentGenerator
    participant Idx as GeoEntityIndex
    participant Q as QualityReport
    participant S as GeoSchemaBuilder
    participant R as HtmlRenderer
    participant Gen as GeoSiteGenerator
    participant Store as GeoStore

    C->>Idx: build_index(cases_dir, tools_dir, channels_dir)
    Idx-->>C: 反向索引（tool→cases, channel→cases）
    C->>C: normalize_case_yaml(cases/bannerbear.yaml)
    C->>C: build_case_page(data, index)
    C->>Q: quality_gate(page)
    Q-->>C: passed=true, coverage=87, faq_count=4
    C->>S: article_jsonld(page) + faq_jsonld(page) + product_jsonld(page)
    S-->>C: 3 个 dict（已 validate）
    C->>R: render_page('case.html.tmpl', page, jsonld)
    R-->>C: html 字符串
    C->>Gen: generate_case_html(page, store, config)
    Gen->>FS2[site/cases/bannerbear.html]: write
    Gen->>Store: upsert_page(page, status='published')
    Gen->>Store: save_schema(page_id, 'Article'|'FAQPage'|'Product', ...)
```

---

## 10. 待明确事项

| # | 事项 | 影响 | 建议默认 |
|---|---|---|---|
| 1 | 306 案例是否全部可公开列出（含收入） | 决定 Phase 2 批量范围 | 沿用架构 §9.2：默认全部公开，页面标注 Starter Story 出处 |
| 2 | 案例 YAML 的 tagline/description 多为**中文**，英文站如何呈现 | Phase 2 内容语言策略 | 本期模板只用语言无关字段；Phase 2 增加 `description_en` 字段或 LLM 翻译（enhance=true 时） |
| 3 | Phase 1 是否做 3-5 个试点案例页 | 验证端到端链路 vs 严格空骨架 | 建议做（T04 产出，成本≈0，能提前暴露 YAML 字段问题） |
| 4 | Organization.logo 图片资产 | 首页 schema 完整性 | 先用文字版 logo 或占位 PNG |
| 5 | llms-full.txt 是否本期生成 | 爬虫深度抓取 | 本期只做 llms.txt，full 版 Phase 2 |
| 6 | CloudStudio 预览域名 vs vibedollar.net 自定义域名 | canonical/sitemap 域名一致性 | 部署脚本支持 `SITE_URL` 环境变量覆盖，预览用 CloudStudio 域名，上线切回 vibedollar.net |
| 7 | robots.txt 是否放行 CCBot / Google-Extended | 数据被无标注爬取的范围 | 默认放行主流 AI bot（GPTBot/OAI-SearchBot/PerplexityBot/ClaudeBot/anthropic-ai/Google-Extended），CCBot 可选 |
| 8 | 实际知识库数量与架构文档不一致（306/332/40 vs 304/328/38） | 影响统计文案 | 以实际数量为准，首页/llms 文案用 `$case_count` 等动态值 |

---

# Part B: 任务分解

## 11. 必需依赖包

Phase 1 **零新增第三方依赖**（全部标准库 + 既有依赖）：

```
- PyYAML (已存在于仓库 pipeline/*.py，safe_load 读 knowledge/*.yaml)
- Python 3.10+ 标准库: sqlite3 / argparse / pathlib / json / html / re / string / datetime
```

> 若 Phase 2 模板逻辑变复杂，再评估引入 `jinja2`（可选，非阻塞）。

## 12. 任务清单（≤5 个，按依赖排序）

### T01: GEO 数据层与模型（geo_store.db + dataclass + CLI 入口）— Phase 1 · P0
- **源文件**：`pipeline/geo_models.py`（新增）、`pipeline/geo_store.py`（新增）、`pipeline/geo_config.py`（新增）、`pipeline/cli.py`（修改）、`data/geo_store.db`（产物）
- **做什么**：
  1. geo_models.py：GeoPage/GeoContentRequest/PublishInput/PublishResult/QualityReport/SiteConfig dataclass（§3）；
  2. geo_store.py：GeoStore 类，Phase 1 六表 DDL（§4.1）+ upsert_page/get_page/list_pages/add_page_version/save_schema/save_site_asset/upsert_prompt/record_citation/get_citations；
  3. geo_config.py：SiteConfig 默认值（site_url=vibedollar.net、output_dir=site/、ai_crawlers 列表）；
  4. cli.py：新增 `--module geo-init`（建库）路由，沿用 argparse + `_run_module` 模式；
  5. 运行 geo-init 生成 data/geo_store.db。
- **依赖**：无
- **验收**：`python -m pipeline --module geo-init` 后 6 表存在；`test_geo_store.py` 通过（唯一约束/CHECK 约束/upsert 幂等）。

### T02: 渲染引擎与模板（stdlib string.Template + HTML 工具）— Phase 1 · P0
- **源文件**：`pipeline/geo_templates.py`（新增）、`pipeline/geo_render.py`（新增）、`templates/geo/base.html.tmpl`、`home.html.tmpl`、`listing.html.tmpl`、`llms.txt.tmpl`、`sitemap.xml.tmpl`、`robots.txt.tmpl`（新增 8 个模板）
- **做什么**：
  1. geo_templates.py：TemplateLoader（load 惰性缓存 + render）；
  2. geo_render.py：escape/render_table/render_faqs/render_jsonld/render_page；
  3. 8 个模板文件（base 含 nav/footer/溯源区/JSON-LD slot；case/tool/channel 模板可留 Phase 2 细化，但 base/listing/home/llms/sitemap/robots 本期必须可用）；
  4. 首页模板内嵌 Organization+WebSite JSON-LD 占位（§7）。
- **依赖**：T01（用 GeoPage/SiteConfig 类型）
- **验收**：`test_geo_render`（可并入 test_geo_schema）断言 escape 生效、render_jsonld 输出可 json.loads。

### T03: 站点生成器（首页/llms.txt/sitemap/robots/列表骨架 + geo-publish）— Phase 1 · P0
- **源文件**：`pipeline/geo_site_generator.py`（新增）、`pipeline/geo_schema.py`（新增）、`site/*`（产物：index.html/llms.txt/sitemap.xml/robots.txt/cases|tools|channels/index.html/assets/css/site.css）、`pipeline/cli.py`（修改，加 geo-publish 路由）
- **做什么**：
  1. geo_schema.py：organization_jsonld/website_jsonld/article_jsonld/faq_jsonld/product_jsonld/validate；
  2. geo_site_generator.py：§8.1 全部函数；generate_site 编排（robots→llms→sitemap→列表→首页）；
  3. 生成 site/ 全骨架（首页英文文案含动态统计数：306/332/40）；
  4. 写 geo_site_assets 留痕；
  5. cli.py 加 `--module geo-publish`。
- **依赖**：T01（store/models）；T02（模板渲染）
- **验收**：跑 geo-publish 后 site/ 目录完整；llms.txt 符合 llmstxt.org 结构；sitemap.xml 合法 XML；首页含两块 JSON-LD 且 validate 通过；`test_geo_schema.py` 通过。

### T04: 内容归一化与质量门（YAML→GeoPage，可测；Phase 2 批量激活）— Phase 1 · P0（核心代码）/ Phase 2（批量）
- **源文件**：`pipeline/geo_content.py`（新增）、`pipeline/geo_index.py`（新增）、`tests/test_geo_content.py`（新增）、`templates/geo/case.html.tmpl`（新增，Phase 2 细化）、`pipeline/cli.py`（修改，加 geo-generate 单页路由，可选）
- **做什么**：
  1. geo_index.py：build_index/cases_for_tool/cases_for_channel/tools_for_case/channels_for_case（内存版，Phase 2 落 geo_entity_links）；
  2. geo_content.py：normalize_case_yaml/build_case_page/build_tool_page/build_channel_page/quality_gate（§8.3/§8.4）；
  3. 单测覆盖质量门 10 条规则（必填/FAQ≥3/覆盖率/空节省略/转义/确定性）；
  4. （可选，P1 优先级）跑 3-5 个试点案例页端到端，验证 YAML 字段问题。
- **依赖**：T01（GeoPage/QualityReport）
- **验收**：`test_geo_content.py` 通过；试点页（若做）过质量门且文件非空；**不**要求批量 306 页（那是 Phase 2 目标）。

### T05: 部署、爬虫可达性验证与文档 — Phase 1 · P0
- **源文件**：`scripts/deploy.md`（新增）、`scripts/check_ai_crawlable.py`（新增）、`docs/geo-phase1-design.md`（本文档）、`README` 或部署说明段（可选修改）
- **做什么**：
  1. deploy.md：CloudStudio/Vercel 静态部署步骤（site/ 为根目录；SITE_URL 环境变量覆盖 canonical）；
  2. check_ai_crawlable.py：对部署 URL 依次检查 `/robots.txt`（含 GPTBot/PerplexityBot/ClaudeBot 放行）、`/llms.txt`（200 + `#` 标题）、`/sitemap.xml`（合法 XML）、`/`（200 + 含 `application/ld+json`）、抽样内容页 200；
  3. 部署到 CloudStudio 沙箱并跑 verify，把结果写回文档；
  4. 汇总 Phase 2 待办（批量生成/多语言/全量 llms-full.txt）。
- **依赖**：T02、T03（站点产物存在）；T04（可选，试点页验证）
- **验收**：verify 脚本全绿；站点在公网可访问；team-lead 可在浏览器打开首页。

> **明确留到 Phase 2 的内容**：批量生成 670+ 内容页、geo_entity_links 落库、geo_schemas 全页覆盖、sitemap/llms 全量增量、LLM 增强（enhance=true）、多语言（.cn）、M11 采样器。

## 13. 共享约定（Shared Knowledge）

```
- 时间戳：SQLite 用 REAL（unix epoch）；追踪类表（snapshot_date）用 TEXT 'YYYY-MM-DD'
- JSON 字段：faqs_json/tables_json/entity_refs_json 写入前必须 json.loads 可解析；读取后 json.loads
- 页面状态机：draft(生成未过门/未发布) → ready(过质量门) → published(已写 site/) → archived(下线)
- append-only 表（geo_page_versions/geo_citations）绝不 UPDATE；内容表（geo_pages）允许 UPDATE + version 递增
- 所有动态文本进 HTML 前必须 HtmlRenderer.escape()；JSON-LD 用 json.dumps 注入（禁止手拼 JSON）
- canonical URL = site_url + "/" + slug；sitemap 与 canonical 必须一致
- 每页必须含 "Data source: Starter Story" + 链接（产品决策 #2）
- 生成器幂等：重复运行 geo-publish 不产生重复页、不破坏已有 site/
- 失败隔离：单页失败记日志继续，全站失败才中断
- 代码风格：沿用 pipeline/ 现有（dataclass 契约、cli.py argparse --module 路由、sqlite3 executescript）
```

## 14. 任务依赖图

```mermaid
graph LR
    T01[T01 数据层与模型<br/>geo_models/geo_store/geo_config/cli geo-init]
    T02[T02 渲染引擎与模板<br/>geo_templates/geo_render/templates]
    T03[T03 站点生成器<br/>geo_site_generator/geo_schema/site 骨架]
    T04[T04 内容归一化与质量门<br/>geo_content/geo_index/tests]
    T05[T05 部署与验证<br/>deploy/check_ai_crawlable/docs]

    T01 --> T02
    T01 --> T03
    T01 --> T04
    T02 --> T03
    T02 --> T05
    T03 --> T05
    T04 -. 可选试点页 .-> T05
```

> 拓扑以 T01 为根（星形 + 少量汇聚），T02/T03/T04 可并行；避免长线性链。T05 收尾依赖 T02/T03。

---

## 附：与架构文档的差异说明（裁剪记录）

1. **表裁剪**：架构 §6 的 10 表 → Phase 1 建 6 表（§4.1），其中 `geo_mentions`（明细）以 `geo_citations`（聚合）替代先行；其余表排期 §4.2；
2. **模板选型**：架构 §4.2 写 Jinja2 → Phase 1 用 stdlib `string.Template`（§8.2），保留 Phase 2 换 jinja2 的接口；
3. **URL 风格**：架构示例 `/cases/xxx/index.html` → 采用扁平 `/cases/xxx.html`（静态托管更简单，canonical 一致即可）；
4. **内容语言**：架构假设 zh 默认 → 产品决策确认 en 优先，Phase 1 全英文模板，中文 YAML 字段翻译策略列为待明确事项 2；
5. **数量修正**：306/332/40（实际抽样）替代 304/328/38，文案全部动态取值。
