# 程序化SEO开源工具对比

> 评估日期: 2026-07-28
> 目标: 找到适合 vibedollar 知识库数据生成SEO页面的工具

## 候选工具

### 1. Sophon (`@sophonn/sophon`)
- **定位**: 程序化SEO完整工具包
- **GitHub**: [Sophiasuu/Sophon](https://github.com/Sophiasuu/Sophon) ⭐ 5 (MIT)
- **核心工作流**: discover → propose → generate → technical → enrich → score → audit → optimize
- **框架支持**: Next.js / Astro / Nuxt / SvelteKit / Remix
- **AI增强**: Claude API 结构化内容填充（不瞎编，缺失标TODO）
- **SEO产物**: sitemap.xml / robots.txt / JSON-LD Schema / OG+Twitter卡片 / 内链图 / hreflang
- **意图感知**: 4种页面布局（商用/对比/细分/信息型）
- **与vibedollar匹配度**: ⭐⭐⭐⭐⭐ — 可直接将 YAML 数据作为实体输入，enrich 步骤对接我们现有LLM管线

### 2. pseo-next
- **定位**: Next.js 程序化SEO模板
- **GitHub**: [agamm/pseo-next](https://github.com/agamm/pseo-next) ⭐ 62 (MIT)
- **核心**: Next.js 13 + ISR + Prisma（Postgres）模板
- **SEO产物**: sitemap / robots.txt / JSON-LD / OG / GA
- **与vibedollar匹配度**: ⭐⭐ — 只是模板，没有实体发现/AI填充流程

### 3. MarketKit (`vibemarketing`)
- **定位**: 全栈营销工具包
- **GitHub**: 未找到公开仓库（npm 包名 vibemarketing）
- **核心**: 页面生成(Pricing/Blog/Landing) + SEO脚本 + AI Agent + 增长工具
- **与vibedollar匹配度**: ⭐⭐⭐⭐ — 功能全面但太重

### 4. PSEO (`programmatic-seo`)
- **定位**: CLI + REST API
- **GitHub**: 未找到公开仓库
- **核心**: seed keywords → AI生成页面 → REST API serve
- **与vibedollar匹配度**: ⭐⭐ — 缺sitemap/schema

### 5. markdown-seo (`llm-seo`)
- **定位**: 轻量Markdown SEO工具
- **核心**: Markdown → sitemap / robots / llms.txt
- **与vibedollar匹配度**: ⭐ — 无页面生成

### 6. SEO Page Builder (kaancat/SEO-Page-Builder)
- **定位**: Sanity CMS 专用
- **核心**: OpenRouter AI → Sanity NDJSON
- **与vibedollar匹配度**: ⭐ — Sanity专有

## 对比总表

| 维度 | Sophon | pseo-next | MarketKit | PSEO | markdown-seo |
|:----|:------|:---------|:---------|:----|:------------|
| ⭐ Stars | 5 | 62 | — | — | — |
| 页面生成 | ✅ 完整 | ✅ 模板 | ✅ 多种 | ✅ 基础 | ❌ |
| 框架适配 | 5个框架 | Next.js | TS库 | API | Express/Astro |
| AI内容 | Claude | ❌ | 多模型 | 多模型 | ❌ |
| sitemap | ✅ | ✅ | ✅ | ❌ | ✅ |
| Schema | ✅ | ✅ | ✅ | ❌ | ❌ |
| OG/Twitter | ✅ | ✅ | ✅ | ❌ | ❌ |
| 意图感知 | ✅ 4种 | ❌ | ❌ | ❌ | ❌ |
| **匹配vibedollar** | ⭐⭐⭐⭐⭐ | ⭐⭐ | ⭐⭐⭐⭐ | ⭐⭐ | ⭐ |

## 推荐

**Sophon 是第一选择。** 功能最全，与我们的需求最匹配。

## 接入方案

### 架构

```
knowledge/ (YAML数据 304案例/328工具/38渠道)
     │  enrich 步骤接入现有 LLM 管线
     ▼
Sophon (框架: Next.js App Router)
     │  generate → technical
     ▼
静态网站 (Vercel/Cloudflare部署)
     │  sitemap.xml + Schema.org + OG → Google
     ▼
30万+/月自然流量
     │  10% 转化
     ▼
付费用户 ($29-199/mo)
```

### 页面类型

| 页面 | 数据源 | 数量 |
|:----|:------|:----|
| 案例详情页 | knowledge/cases/*.yaml | 304 |
| 工具详情页 | knowledge/toolchains/*.yaml | 328 |
| 渠道详情页 | knowledge/acquisition/*.yaml | 38 |
| "使用X工具的SaaS" 组合页 | cross-dimension | 无限 |
| "收入$X-$Y的案例" 筛选页 | revenue range | 无限 |

### 技术决策

| 决策 | 选项 | 选择 |
|:----|:----|:----|
| SSG | Next.js / Astro / Hugo | Next.js App Router（Sophon原生适配） |
| 部署 | Vercel / Cloudflare Pages / Netlify | Vercel（与Sophon/Next.js最优配合） |
| 数据导入 | Sophon discover / 自定义脚本 | 自定义，直接从 knowledge/ YAML 读取 |
| AI填充 | Sophon enrich (Claude) / vibedollar LLM | vibedollar 自有 LLM 管线 |
| 更新频率 | 每次 extract_knowledge 后触发 | 自动化: extract_knowledge.py → generate |

### 参考项目

**Sophon** (`@sophonn/sophon` | ⭐ 5 | MIT)
- GitHub: https://github.com/Sophiasuu/Sophon
- 核心管线: discover → propose → generate → technical → enrich → score → audit → optimize
- 使用方法: `npx @sophonn/sophon run --seed "SaaS revenue" --framework nextjs`
- 替代: 可直接 npm install，enrich 步骤替换为 vibedollar 的 LLM 管线
- 注意: 星星数少（新项目，2026年发布），但功能完整度最高

**pseo-next** (⭐ 62 | MIT)
- GitHub: https://github.com/agamm/pseo-next
- 更成熟的模板，但缺少实体发现和AI内容填充
