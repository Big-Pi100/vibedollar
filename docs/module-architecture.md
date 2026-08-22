# Module Architecture

## Design Principle

Each module is a standalone function/service with:
- **Explicit input type** (dataclass or typed dict)
- **Explicit output type** (dataclass or typed dict)
- **Zero implicit dependencies** on other modules
- **Independent optimize-ability**: swap implementations without changing consumers

```
Module A ──→ Output(A) ──→ Module B ──→ Output(B)
  ↑                           ↑
Input(A)                   Input(B)

Composition: result = B(A(input))
```

---

## Modules

### M1: RedditCollector

```python
Input:  RedditQuery = {
    "keywords": list[str],        # search keywords
    "max_results": int = 10,      # posts per search
    "time_filter": str = "all",   # all/hour/day/week/month/year
    "sort": str = "RELEVANCE",    # RELEVANCE/HOT/TOP/NEW/COMMENTS
}

Output: list[RedditPost] = [{
    "title": str,
    "url": str,
    "subreddit": str,
    "author": str,
    "score": int,
    "comments_count": int,
    "body": str,
    "comments": [{"author": str, "text": str}],
}]
```

**Source file:** `pipeline/search.py` (`anysearch()` + `parse_search_results()`)
**Standalone service:** "给我搜一下 Reddit 上关于 X 的帖子"
**Optimize target:** search speed, result volume, data freshness

---

### M2: KeywordExpander

```python
Input:  KeywordInput = {
    "seed": str | list[str],  # product name, phrase, or seed keywords
    "context": str = "",      # optional product description for context
}

Output: KeywordSet = {
    "pain_signals": list[str],       # "I hate using", "frustrating"
    "demand_signals": list[str],     # "looking for alternative", "recommendation"
    "intent_signals": list[str],     # "I wish there was", "does anyone else"
    "competitor_signals": list[str], # "alternatives to", "switched from"
    "broad_keywords": list[str],     # general search terms
}
```
**Source file:** `prompts/keyword_expander.md` (new)
**Standalone service:** "帮我扩展这个产品的搜索关键词"
**Note:** Currently embedded in `why_question.md` — extract as independent LLM call

---

### M3: NeedInverter

```python
Input:  ProductInput = {
    "description": str,   # product description or Reddit post
    "title": str = "",
}

Output: NeedClue = {
    "need": str,               # root need (what users really want)
    "constraint": str,         # what blocks them
    "persona": str,            # who has this problem
    "angle": str,              # selected analysis angle
    "keywords": list[str],     # search keywords for this angle
    "confidence": float,       # confidence in this analysis
    "hypotheses": [            # alternative hypotheses (evidence-based)
        {"angle": str, "root_cause": str, "search_keywords": list[str]}
    ],
    "classification": {        # post intent distribution (optional)
        "by_category": {
            "pain_point": {"count": int, "signal": str},
            "solution_request": ...,
            "purchase_intent": ...,
            ...
        },
        "top_signals": [{"type": str, "count": int, "verdict": str}]
    }
}
```

**Source file:** `pipeline/loop.py` (`run_loop()`) + `prompts/why_question.md`
**Standalone service:** "分析一下这篇 Reddit 帖子的真实需求和根因"
**Optimize target:** root cause accuracy, constraint identification

---

### M4: BenchmarkAnalyzer

```python
Input:  BenchmarkInput = {
    "need": str,                # from NeedInverter
    "constraint": str,
    "keywords": list[str],
    "persona": str,
}

Output: BenchmarkReport = {
    "products": [{
        "name": str,
        "category": str,
        "url": str,
        "brief": str,
        "solves_need": str,     # "yes" / "partial" / "no"
        "why_still_complains": str,
        "verdict": str,         # "promote" / "improve" / "replace"
    }],
    "success_patterns": list[str],
    "failure_patterns": list[str],
    "summary": str,
}
```

**Source file:** `pipeline/benchmark.py` (`run_benchmark()`)
**Standalone service:** "帮我对标这个需求的竞品市场"
**Optimize target:** search coverage, product differentiation depth

---

### M5: SolutionGenerator

```python
Input:  SolutionInput = {
    "need": str,
    "constraint": str,
    "persona": str,
    "angle": str,
    "keywords": list[str],
    "benchmark": BenchmarkReport | None,
    "knowledge_base": {                   # optional, from KnowledgeService
        "cases": list[dict],
        "acquisition_channels": list[dict],
        "toolchains": list[dict],
    }
}

Output: SolutionSet = {
    "selected": str,            # winner name
    "options": [{
        "name": str,
        "core_idea": str,
        "bypasses_constraint_by": str,
        "gap": str,              # why existing solutions miss this
        "kvp": str,              # key value proposition
        "target_audience": str,
    }],
}
```

**Source file:** `pipeline/grill.py` (`generate_solutions()`)
**Standalone service:** "基于这个需求，给我推荐三个商业方案"

---

### M6: GrillValidator

```python
Input:  GrillInput = {
    "solution": str,            # the selected solution name
    "core_idea": str,
    "gap": str,
    "need": str,
    "constraint": str,
    "persona": str,
}

Output: SolutionCard = {
    "solution": str,
    "analogy": str,
    "zero_cost_verify": str,
    "target_audience": str,
    "key_risk": str,
    "confidence": float,
    "grill_rounds": [{
        "round": int,
        "layer": str,           # Technical / Behavioral / Market / Willingness / Acquisition
        "questions": list[dict],
        "revised": dict,
    }],
}
```

**Source file:** `pipeline/grill.py` (`run_grill_loop()` + `finalize_solution()`)
**Standalone service:** "帮我把这个商业方案做一轮压力测试"

---

### M7: KnowledgeService

```python
Input:  KnowledgeQuery = {
    "product_type": str,        # "saas" / "marketplace" / "tool" / "app" / None
    "revenue_range": tuple | None,  # (min, max)
    "tech_stack": list[str] | None,
    "limit": int = 5,
}

Output: KnowledgeResult = {
    "similar_cases": [{
        "name": str,
        "revenue_mrr": int,
        "tagline": str,
        "tools": list[str],
        "core_insight": str,
        "pain_points": list[str],
        "acquisition_primary": list[str],
        "similarity_score": float,
    }],
    "available_channels": [{
        "name": str,
        "case_count": int,
        "example_cases": list[str],
        "median_revenue": int,
    }],
    "available_tools": [{
        "name": str,
        "used_by_cases": list[str],
    }],
}
```

**Source file:** `pipeline/extract_knowledge.py` + `knowledge/`
**Standalone service:** "有哪些类似项目做成了？他们用了什么技术栈和获客渠道？"

---

### M8: CaseDiscoverer

```python
Input:  DiscoverInput = {
    "sources": list[str] = ["starter_story", "app_store", "indie_hackers"],
    "min_revenue": int = 0,
    "max_results": int = 10,
}

Output: list[CaseCandidate] = [{
    "name": str,
    "revenue_mrr": int,
    "tagline": str,
    "founder": str,
    "tools": list[str],
    "pain_points": list[str],
    "pattern": str,
    "confidence": str,          # "high" / "medium" / "low"
    "source_url": str,
}]
```

**Source file:** `pipeline/vibe_product_demo.py`
**Standalone service:** "帮我发现新的 vibecoding 成功案例"

---

## Composition Pipeline

The full pipeline is just module composition:

```
                  ┌──────────────────┐
                  │   Product Desc   │
                  └────────┬─────────┘
                           │
                    ┌──────▼──────┐
                    │  M2: Keyword│
                    │  Expander   │
                    └──────┬──────┘
                           │ keywords
                    ┌──────▼──────┐
             ┌──────┤  M1: Reddit │◄──── keywords
             │      │  Collector  │
             │      └──────┬──────┘
             │             │ posts
             │      ┌──────▼──────┐
             │      │  M3: Need   │
             └──────┤  Inverter   │
                    └──────┬──────┘
                           │ need_clue
              ┌────────────┼────────────┐
              │            │            │
       ┌──────▼──────┐    │    ┌───────▼───────┐
       │  M4: Bench  │    │    │  M7: Knowledge │
       │  Analyzer   │    │    │  Service       │
       └──────┬──────┘    │    └───────┬───────┘
              │           │            │
              └──────┬────┴────────────┘
                     │
              ┌──────▼──────┐
              │  M5: Soln   │
              │  Generator  │
              └──────┬──────┘
                     │ solutions
              ┌──────▼──────┐
              │  M6: Grill  │
              │  Validator  │
              └──────┬──────┘
                     │
              ┌──────▼──────┐
              │  Solution   │
              │  Card       │
              └─────────────┘
```

## Independent Services

Each module exposed as a standalone endpoint:

| Endpoint | Modules | Pricing Model |
|:---------|:--------|:--------------|
| `POST /discover/reddit` | M1 | per-search |
| `POST /discover/keywords` | M2 | per-expansion |
| `POST /analyze/need` | M1+M2+M3 | per-analysis |
| `POST /analyze/benchmark` | M4 | per-benchmark |
| `POST /generate/solutions` | M5+M7 | per-idea |
| `POST /validate/grill` | M6 | per-round |
| `POST /pipeline/full` | M1→M6 | per-report |
| `GET /knowledge/cases` | M7 | per-query |
| `GET /discover/cases` | M8 | per-discovery |

Key insight: **M7 (KnowledgeService) is the cheapest and most reusable** — it doesn't call any external APIs, just reads pre-built YAML files. Everything else calls LLM + Reddit data API (ArcticShift; AnySearch 弃用 2026-08-22).

---

## Database Schema

Two SQLite databases, two concerns:

```
data/
├── posts.db          ← 原始数据层：谁说了什么
└── need_store.db     ← 分析结果层：我们发现了什么
```

### posts.db — Raw Data

**Table: `posts`** — 每行一条帖子，只含原始数据不含分析结果

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `source_id` | TEXT UNIQUE | Reddit post ID (t3_xxx) | M1 | M3 |
| `title` | TEXT | post title | M1 | M3, M7 |
| `body` | TEXT | post body | M1 | M3, M7 |
| `url` | TEXT | full URL | M1 | — |
| `author` | TEXT | u/username | M1 | M3 |
| `platform` | TEXT | `reddit` / `x` | M1 | — |
| `search_keyword` | TEXT | which keyword found this | M1 | M3, M7 |
| `score` | INTEGER | Reddit upvotes | M1 | M3 |
| `likes` / `retweets` / `replies` / `views` / `bookmarks` | INTEGER | X-platform engagement | M1 | M3 |
| `comments_count` | INTEGER | total comments | M1 | M3 |
| `status` | TEXT | `pending` / `done` / `failed` | M1 | M3 (reads pending) |
| `discovered_at` | TEXT | discovery timestamp | M1 | — |
| `imported_at` | REAL | import timestamp | M1 | — |

**Table: `comments`** — 帖子的评论

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `post_id` | INTEGER FK→posts | parent post | M1 | M3 |
| `author` | TEXT | u/username | M1 | M3 (user linking) |
| `text` | TEXT | comment body | M1 | M3 |
| `position` | INTEGER | order in thread | M1 | — |

### need_store.db — Analysis Results

**Table: `posts`** — 被分析的帖子（每帖一条记录）

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `source_id` | TEXT UNIQUE | Reddit post ID | M1 (via M3) | M3 |
| `title` | TEXT | post title | M1 (via M3) | — |
| `platform` | TEXT | source platform | M1 (via M3) | — |
| `created_at` | REAL | timestamp | M1 (via M3) | — |

**Table: `needs`** — 核心分析结果（M3 的输出落盘处）

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `post_id` | INTEGER FK→posts | source post | M3 | M4, M5, M6 |
| `need_text` | TEXT | root need (what users want) | M3 | M4, M5, M6, M7 |
| `constraint_text` | TEXT | what blocks them | M3 | M4, M5, M6 |
| `persona` | TEXT | target audience description | M3 | M4, M5 |
| `angle` | TEXT | selected analysis angle | M3 | M4 |
| `confidence` | REAL | confidence (0-100) | M3 | M6 |
| `keywords` | TEXT | JSON list of search keywords | M3 | M4, M7 |
| `consistency` | TEXT | evidence consistency level | M3 | — |
| `evidence_strength` | TEXT | evidence strength level | M3 | — |
| `audience_estimate` | INTEGER | total unique Reddit posts | M3 | — |
| `analyzed_at` | REAL | analysis timestamp | M3 | — |

**Table: `solutions`** — 方案与验证结果（M5+M6 的输出）

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `need_id` | INTEGER FK→needs | which need this solves | M5, M6 | — |
| `solution` | TEXT | solution name | M5 | M6 |
| `analogy` | TEXT | cross-industry analogy | M5 | — |
| `zero_cost_verify` | TEXT | how to validate for free | M5 | — |
| `target_audience` | TEXT | refined audience | M5 | — |
| `key_risk` | TEXT | #1 risk from grill | M6 | — |
| `grill_json` | TEXT | JSON list of GrillRound | M6 | — |
| `confidence` | REAL | final confidence | M6 | — |
| `created_at` | REAL | timestamp | M5, M6 | — |

**Table: `users`** — 发现的真实 Reddit/X 用户（M3 填充）

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `username` | TEXT UNIQUE | u/xxx format | M3 | M3 (reuse) |
| `platform` | TEXT | `reddit` / `x` | M3 | — |
| `first_seen` | REAL | first discovery | M3 | — |
| `last_seen` | REAL | most recent sighting | M3 | — |

**Table: `need_users`** — 用户-需求关联（M3 填充）

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `need_id` | INTEGER FK→needs | discovered need | M3 | — |
| `user_id` | INTEGER FK→users | complaining user | M3 | — |
| `source` | TEXT | `comment` / `post_author` | M3 | — |

**Table: `found_urls`** — 搜索发现的非 Reddit 链接

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `need_id` | INTEGER FK→needs | associated need | M3 | — |
| `url` | TEXT | discovered URL | M3 | — |
| `domain` | TEXT | extracted domain | M3 | — |
| `title` | TEXT | page title | M3 | — |
| `found_at` | REAL | discovery time | M3 | — |

**Table: `search_log`** — 搜索足迹

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `need_id` | INTEGER FK→needs | which need triggered search | M3 | — |
| `query` | TEXT | search query text | M3 | — |
| `angle` | TEXT | which hypothesis | M3 | — |
| `result_count` | INTEGER | posts found | M3 | — |
| `timestamp` | REAL | search time | M3 | — |

**Table: `benchmark_results`** — 竞品分析结果（M4 的输出）

| Column | Type | Description | Producer | Consumer |
|:-------|:-----|:------------|:---------|:---------|
| `id` | INTEGER PK | auto-increment | — | — |
| `need_id` | INTEGER | which need | M4 | M5 |
| `product_name` | TEXT | competitor name | M4 | M5 |
| `category` | TEXT | product category | M4 | — |
| `source` | TEXT | where found | M4 | — |
| `brief` | TEXT | one-line description | M4 | M5 |
| `status` | TEXT | active/funded/dead | M4 | M5 |
| `solves_need` | TEXT | yes/partial/no | M4 | M5 |
| `why_still_complains` | TEXT | remaining gap | M4 | M5 |
| `verdict` | TEXT | promote/improve/replace | M4 | M5 |
| `recommendation` | TEXT | overall strategy | M4 | — |
| `created_at` | REAL | timestamp | M4 | — |

---

## Producer-Consumer Data Flow

### Per-Module Flow

```
M1 ──posts──► posts.db
  │             │
  └──posts──────┴──► M3

M2 ──keywords──► M1 (as input)

M3 ──need + users + urls──► need_store.db
  │                           │
  └──need clue────────────────┼──► M4, M5, M6

M4 ──benchmark_results──► need_store.db
  │                           │
  └──BenchmarkReport──────────┼──► M5

M5 ──solution──► need_store.db (solutions table)
  │
  └──SolutionSet──► M6

M6 ──SolutionCard──► need_store.db (solutions table, grill_json)

M7 ──KnowledgeResult──► M5 (optional enrichment)
  │
  └─── (read-only, no DB writes)

M8 ──CaseCandidate──► knowledge/cases/*.yaml (file system)
```

### Full Pipeline Data Flow

```
User Input (product desc)
    │
    ▼
M2: KeywordExpander ──────────► keywords (in-memory)
    │
    ▼
M1: RedditCollector ──────────► posts.db ──► structured RedditPost[]
    │
    ▼
M3: NeedInverter ─────────────► need_store.db
    │                              ├── needs (core analysis)
    │                              ├── users (u/xxx discovered)
    │                              ├── need_users (links)
    │                              ├── found_urls (product links)
    │                              └── search_log (audit trail)
    │
    ├──► M4: BenchmarkAnalyzer ──► need_store.db (benchmark_results)
    │
    ├──► M7: KnowledgeService ──► KnowledgeResult (from YAML files)
    │
    ▼
M5: SolutionGenerator ─────────► need_store.db (solutions: solution)
    │
    ▼
M6: GrillValidator ────────────► need_store.db (solutions: grill_json, confidence)
    │
    ▼
Solution Card (final output)
```

### Ownership Summary

| Table | Written By | Read By | Lifecycle |
|:------|:-----------|:--------|:----------|
| `posts.db.posts` | M1 | M3 | Append-only (immutable raw data) |
| `posts.db.comments` | M1 | M3 | Append-only |
| `need_store.db.posts` | M3 | — | Append-only |
| `need_store.db.needs` | M3 | M4, M5, M6 | Written once per analysis |
| `need_store.db.solutions` | M5, M6 | — | Written once per pipeline |
| `need_store.db.users` | M3 | M3 | Upsert (dedup by username) |
| `need_store.db.need_users` | M3 | M3 | Append-only |
| `need_store.db.found_urls` | M3 | — | Append-only |
| `need_store.db.search_log` | M3 | — | Append-only |
| `need_store.db.benchmark_results` | M4 | M5 | Append-only |
| `knowledge/cases/*.yaml` | M8 | M7 | Read-only for pipeline |

Key rules:
- **No module writes its own input.** M1 writes to posts.db; M3 reads from posts.db.
- **No module modifies another module's output.** Each writer owns its rows.
- **Raw data (posts.db) is immutable.** Once imported, never updated.
- **Analysis data (need_store.db) is append-only.** Never UPDATE, only INSERT.
- **Knowledge YAML files are read-only** during pipeline execution. Only M8 modifies them.

---

## Implementation Plan

1. **Phase 1**: Formalize all interfaces in `models.py` (type hints + dataclasses)
2. **Phase 2**: Extract `KeywordExpander` from `why_question.md` → standalone prompt
3. **Phase 3**: Add `--module <name>` flag to `cli.py` to route to single module
4. **Phase 4**: Add API layer (FastAPI or Flask) for HTTP access
5. **Phase 5**: Frontend + usage dashboard
