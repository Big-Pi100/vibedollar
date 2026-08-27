# vibedollar Phase 2 内容增强 — 系统设计 + 任务分解

> 版本：v1.0
> 作者：软件架构师（Bob）
> 日期：2026-08-08
> 上游输入：Phase 2 内容增强 PRD（已确认）、`docs/vibedollar-product-decisions.md`、`docs/vibedollar-data-growth.md`、`docs/geo-phase1-design.md`、knowledge/ 实际数据抽样
> 约束：只读设计（不改代码）；复用现有能力（`fetch_business_page` / `_extract_page_signals` / `call_llm` / `anysearch` / checkpoint 模式）；不引入新第三方依赖；与现有 batch/grounding 架构保持一致。

> **术语定名（2026-08-27 用户拍板）**：本文档中 "batch 导入"（`vibe_product_demo.py --batch`）的功能名 = **客户线索库**（从 Starter Story 抓成功产品案例 → LLM 提取 → `knowledge/cases`）。CLI 参数名 `--batch` 保留（代码兼容），日常叫法/报告统一用"客户线索库"。与营销订阅 Reddit 候选（lead_pool）独立。

---

# Part A: 系统设计

## 1. 方案概述

### 1.1 现状基线（实测数据）

| 指标 | 数值 | 说明 |
|---|---|---|
| 案例总数 | 407（index.yaml）/ 408 个 yaml 文件 | 1 个坏文件或文件与索引不一致（securityscorecard 已移除） |
| status | pending 394 / complete 13 | 13 个 complete 为质量标杆（snag/payout/launchfast/photo_ai 等） |
| high_value | 232 | tags 含 `high_value` 或 `high_value: true`，即 Tier1 故事重写范围 |
| 字段缺口 | description 96.3% / url 98.5% / platform 96.8% / founder.background 96.6% / business.paying_users 98% / build.tech_stack 70% / story 100% | 与 PRD 一致 |
| 候选池 | `data/starter_story_businesses.json` 409 条（slug/title/revenue，desc/built_with 全空） | 仅提供入口，不做内容源 |
| 官方页能力 | `fetch_business_page(slug, name)` → `{page_text, desc, founder_names, revenue_line, monetization, growth, tools_note, signals}` | 权威源，优先 |
| 搜索能力 | `anysearch(query, config, reddit_only=False)` | 兜底 + 第二来源 |
| LLM | `call_llm(prompt, context, config)` → JSON dict | DeepSeek，自带 3 次重试 |
| 站点生成 | `geo_site_generator.py` 纯模板零 LLM | description 存在但不展示；无 story 区块；JSON-LD description 用 tagline 兜底 |
| 每日任务 | 刷新候选池 → batch 导入（checkpoint/log/v2 grounding）→ CI 部署 | 无 enrich 环节 |

### 1.2 设计目标与范围

Phase 2 内容增强包含四条流水线能力，全部落在「数据层 + 生成层」：

1. **字段补全流水线**（升级 `pipeline/enrich_cases.py`）：为缺口字段做结构化提取；**grounding 通过才写入，否则留空**；字段级 `ai_generated` / `verified` 标记；失败分级（`unresolvable` 不再重试）。
2. **LLM 故事重写**（新增 `pipeline/story_writer.py`）：仅 Tier1（high_value 232）；输出 2-4 段英文叙事；**8-gram 查重防复制原文** + **grounding 断言**（故事中的数字/日期/人名必须在输入文本中找到）；单案例 LLM 成本上限。
3. **案例页模板升级**（改 `pipeline/geo_site_generator.py`）：新增 story 区块（tagline 后）+ description 区块 + Key facts（新增 platform/paying_users）+ Methodology 区补 pain_points/product_insight；JSON-LD description 用真实 description；新增 `citation` / `isBasedOn` 指向 Starter Story。
4. **合规标注**：页尾来源 + 原文链接 + 「二次创作声明」；AI 生成字段标 `ai_generated`。
5. **纳入每日任务**：batch 导入成功即触发 enrich（增量）；另提供每日 `--scan` 批量回填存量缺口（成本预算封顶）。
6. **可恢复性**：enrich 独立 checkpoint + 文件日志 + 原子写 + 幂等（中断不重复烧 LLM）。

### 1.3 核心设计原则

- **Grounding 优先，宁缺毋滥**（与现有 batch 一致）：无依据字段一律留空，不写占位符。
- **官方页权威 > 搜索兜底 > 候选池入口**（与 `_grounding_check_v2` 一致）。
- **字段级溯源**：`enrichment.fields.<路径>` 记录每个字段的来源、标记、时间；不改变 `status` 现有语义（`pending`/`complete` 的晋升由质量门单独决定，本期不做批量晋升）。
- **新增块全部向后兼容**：现有生成器/提取器读的字段（description/url/platform/founder/build/business）保持不变，新增 `enrichment` 与 `story` 块是纯增量。
- **幂等 + checkpoint**：每条案例处理前查 checkpoint，处理后原子保存；中断重跑只处理未完成项。

### 1.4 技术难点与选型

| 难点 | 应对 | 选型 |
|---|---|---|
| 字段补全容易引入幻觉 | 逐字段 grounding：页面信号优先，搜索兜底；`verified` 需 ≥2 来源；无依据留空 + 标 `unresolvable` | 复用 `_token_hit` / `_extract_tokens` / `_grounding_check_v2` 模式，抽成公共 `Grounding` 模块 |
| 故事重写复制原文/编造 | 8-gram 查重（story 的 8 连 token 不得与源文本重合）+ grounding 断言（数字/日期/人名规范化后必须在源文本中出现） | 新增 `StoryWriter`，纯 Python 实现，无新依赖 |
| LLM 成本失控 | 单案例成本上限（max_tokens/input_chars）+ 每日预算封顶（limit）+ checkpoint 幂等 + `unresolvable` 不再重试 | Config 新增 enrich/story 参数 |
| 模板渲染与数据解耦 | 模板只消费「已存在的字段」，story/description 缺失时优雅降级（隐藏区块、JSON-LD 回退 tagline） | 沿用 `geo_site_generator.py` 纯函数模板 |
| 每日任务衔接 | batch 导入 `_write_case` 成功后回调 enrich；enrich 独立 `--scan` 可被 automation 调用 | CLI 路由 + 最小侵入式回调 |

### 1.5 架构模式

沿用现有分层 + 数据流模式（与 geo-phase1-design 一致）：

```
L1 数据层:    knowledge/cases/*.yaml（PyYAML 读写）+ data/enrich_progress.json + data/enrich.log
L2 增强层:    EnrichRunner（字段补全） + StoryWriter（故事重写） ★Phase 2 核心
L3 校验层:    Grounding（token 级 grounding + 2 来源 verify + n-gram 查重 + grounding 断言）
L4 渲染层:    geo_site_generator.py 升级（story/description/Key facts/Methodology/JSON-LD/合规）
L5 编排层:    vibe_product_demo.py --batch 回调 + enrich_cases.py CLI + automation 调度
```

依赖方向严格单向：L5 → L2/L3 → L1；L4 只读 L1 产物。每层可独立单测。

---

## 2. 数据流

### 2.1 字段补全单案例完整链路

```
输入: case_id + name + slug（候选池/索引提供）
  │
  ├─ ① 幂等检查: EnrichCheckpoint.load() → 该案例字段级状态
  │      done → 跳过（不重复烧钱）; unresolvable → 跳过该字段; 未处理 → 继续
  │
  ├─ ② 抓官方页: fetch_business_page(slug, name) → page / None
  │      （复用现有函数；失败降级 None，不阻塞）
  │
  ├─ ③ 搜索兜底: anysearch(f'site:starterstory.com "{name}" ...', reddit_only=False)
  │      （长度 <500 时换第二查询词再搜一次；失败降级空串）
  │
  ├─ ④ 读现有结构化字段（YAML 当前值，跳过已有非空字段）
  │
  ├─ ⑤ LLM 结构化提取: call_llm(enrich_fields prompt, page_text + search_text + candidate)
  │      → {description, url, platform, founder_background, tech_stack, paying_users, ...}
  │
  ├─ ⑥ 逐字段 grounding 判定（Grounding.check）
  │      ├─ 页面权威值（desc/founder_names/tools_note）→ 直接 verified
  │      ├─ 搜索/LLM 值 → token 级 grounding（核心 token 命中 ≥1 或命中率 ≥30%）
  │      │     关键事实（url 域名 / paying_users 数字）→ 需 ≥2 来源交叉才 verified
  │      └─ 无依据 → 字段留空 + 标记 unresolvable
  │
  ├─ ⑦ 原子写 YAML（合并 enrichment.fields 溯源块 + 字段值；tmp + os.replace）
  │
  └─ ⑧ 保存 checkpoint（mark_done / mark_unresolvable / last_ts）
```

### 2.2 每日任务中 batch → enrich 衔接

```
automation（每日）
  │
  ├─ ① 刷新候选池（已有）
  ├─ ② vibe_product_demo.py --batch（已有）
  │      └─ _process_one → _write_case 成功
  │            └─ [新增] 回调 enrich_cases.enrich_case(cid, include_story=按配置)
  │                  · 字段补全（官方页+搜索+LLM，单案例）
  │                  · 若 Tier1(high_value) 且 story 缺失 → StoryWriter.rewrite_story(cid)
  ├─ ③ [新增] enrich_cases.py --scan-fields --limit N --tier high_value|all
  │      （存量回填：pending 缺口批量扫，预算封顶，checkpoint 幂等）
  │      [新增] enrich_cases.py --scan-stories --limit N --tier high_value
  │      （Tier1 故事回填：每日 N 条，成本预算封顶）
  ├─ ④ 重提知识库（已有 _rerun_extract）
  └─ ⑤ git push → CI 部署（已有：knowledge/** 变化触发 geo_site_generator → rsync VPS）
```

**增量触发 vs 批量扫的取舍**：

| 模式 | 触发点 | 优点 | 缺点 | 结论 |
|---|---|---|---|---|
| 增量触发 | batch 导入 `_write_case` 后立即 enrich 该案例 | 新案例入库即「半完整」；每日新增量小、成本可控 | 存量缺口（394 pending）不会被覆盖 | **默认开启**（用户决策②） |
| 批量扫 | automation 每日调 `--scan-fields/--scan-stories --limit N` | 存量逐步补齐；预算按日封顶；checkpoint 幂等 | 需要额外调度 | **默认开启**，N 可配（建议 30 条/日） |

> 关键点：两模式共用同一个 `data/enrich_progress.json` checkpoint，互不重复处理；`unresolvable` 字段全局不重试。

---

## 3. 字段补全规则

### 3.1 字段总表

| 字段路径 | 来源优先级 | 提取方式 | grounding 判定 | 标记规则 |
|---|---|---|---|---|
| `description` | ①页面 desc ②搜索+LLM | 页面：`_extract_page_signals()["desc"]` 直接取；否则 LLM 一句话（≤200 字符） | 页面值→verified；LLM 值→核心 token ≥1 命中 page/sr | 页面→`verified`；LLM→`ai_generated` + grounding 通过才写 |
| `url` | ①搜索 ②LLM | URL 正则提取（`https?://...`），过滤 starterstory.com 自身 | 域名（去 www/路径）在 page 或 sr 中出现；**≥2 来源同意才 verified** | 单源→`ai_generated`；双源→`verified` |
| `platform` | ①页面 tools/category ②LLM | 分类到 `web / ios / android / chrome_extension / cross / other` | platform 词（ios/web/android…）在 page/sr 出现 | 页面→`verified`；LLM→`ai_generated` |
| `founder.background` | ①页面 founder ②搜索+LLM | 页面 founder_names 权威（沿用 batch 确定性覆盖）；background 由 LLM 从 page/sr 提炼 1 句 | founder 名 grounding（沿用 `_founder_name_match`）+ background 核心 token 命中 | 名→`verified`（页面）；background→`ai_generated`，双源→`verified` |
| `build.tech_stack` | ①页面 tools_note/Built with ②候选池 ③搜索+LLM | 页面 tools_note 直接取；否则 LLM 提炼技术列表（≤200 字符） | 技术 token（React/Python/Supabase…）在 page/sr 出现 ≥1 核心 token | 页面→`verified`；LLM→`ai_generated`，双源→`verified` |
| `business.paying_users` | ①页面 ②搜索 ③LLM | LLM 提取数字或范围；**无法精确时给近似值（如 "~5,000"）并标 `approximate: true`**（用户决策③） | 数字规范化（见 3.3）后在 page/sr 找到；**≥2 来源一致才 verified** | 单源/近似→`ai_generated` + `approximate`；双源→`verified` |

> 说明：`paying_users` 是用户明确拍板的「搜索/页面近似值 + 标注 approximate」。若完全无依据则留空 + `unresolvable`，不写 0（0 表示「未采集」而非「真实为 0」，与现有 YAML 中 0 默认值语义区分）。

### 3.2 ai_generated / verified 判定总规则

- **verified**：来源为官方页面（权威），**或** 关键事实（url/paying_users/tech_stack）在 ≥2 个独立来源（page / sr / candidate）交叉一致。
- **ai_generated**：LLM 提炼、单源、或近似值。页面渲染时展示 `AI-generated` 徽标（见 §5/§6）。
- **missing**：本轮未采集到（但来源未穷尽）→ 留空，下一轮可重试。
- **unresolvable**：明确查无（页面 404 + 搜索无结果 + 候选池无）→ 标字段级 `unresolvable`，checkpoint 记录，**不再重试**（防无限烧成本）。

### 3.3 数字规范化（grounding 断言 / verify 共用）

```python
def _norm_number(s: str) -> str:
    """'$30K' / '30,000' / '30k' / '$30,000/mo' → '30000'"""
    m = re.search(r"\$?\s*([\d,]+(?:\.\d+)?)\s*([KMBkmb])?", s)
    if not m: return ""
    v = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").upper()
    if unit == "K": v *= 1_000
    elif unit == "M": v *= 1_000_000
    elif unit == "B": v *= 1_000_000_000
    return str(int(v))
```

`paying_users` 与故事中的收入数字均按此规范化后比对，避免 `$30K` vs `30,000` 误判。

---

## 4. LLM 故事重写设计

### 4.1 范围与触发

- **范围**：仅 Tier1 = `high_value` 232 案例（用户决策①）；`story` 已存在的跳过（幂等）。
- **触发**：增量（batch 导入后）+ 每日 `--scan-stories --limit N`（默认 30 条/日）。

### 4.2 输入组装（_assemble_input）

优先级拼接，全部走 `config.input_chars` 截断（story 场景建议 20,000 字符上限）：

```
【Case 结构化字段】
  name / tagline / description / revenue_mrr / build_time / tools / tech_stack /
  acquisition.primary / methodology.core_insight / product_insight / pain_points /
  founder.background / business.paying_users / platform / url
【Starter Story 官方页面】(fetch_business_page 结果，可复用 enrich 已抓取的 page_text)
  desc / founder_names / monetization / growth / tools_note / page_text(截断)
【搜索结果】(anysearch 结果)
  site:starterstory.com + 通用搜索，截断
```

> 输入含「现有结构化字段 + 官方页 + 搜索」三部分（PRD 要求）。若 enrich 已抓过 page/search，直接复用（StoryWriter 接收 `EnrichSources` 或从 checkpoint 缓存读取），避免二次抓取烧时间。

### 4.3 Prompt 要点（prompts/story_rewrite.md）

- **角色**：英文商业叙事作者，面向 AI 引擎与创业者。
- **输出**：JSON `{"story": [para1, para2, para3, para4]}`，2-4 段，每段 60-120 词，共 300-500 词。
- **硬性要求（prompt 内写明）**：
  1. 每段至少包含 1 个可引用事实（收入/时间线/技术栈/获客渠道/付费用户），事实必须来自输入文本；
  2. **禁止逐字复制原文**（不得连续 8 个词与输入相同）；用自己的语言重写；
  3. **禁止编造**：输入中没有的数字/日期/人名一律不得出现；人名用官方页 founder；
  4. 以第三人称、过去时为主；段落结构建议：起源/构建 → 增长/获客 → 商业模式/收入 → 方法论/可复制经验；
  5. 结尾一段点出「可复用经验」（呼应 core_insight/product_insight，但用自己的话）。

### 4.4 输出结构（写入 YAML）

```yaml
story:
  paragraphs:
    - "Para 1 text..."
    - "Para 2 text..."
    - "Para 3 text..."
  ai_generated: true
  verified: false
  grounded: true
  ngram_pass: true
  facts: ["$30K MRR", "4 months", "TikTok UGC ads", "9,000 paying users"]
  created_at: "2026-08-08T00:00:00Z"
```

站点渲染时合并段落为 `<p>` 序列。

### 4.5 8-gram 查重实现

```python
def _ngrams(text: str, n: int = 8) -> set:
    tokens = re.findall(r"[a-z0-9']+", (text or "").lower())
    return {tuple(tokens[i:i+n]) for i in range(len(tokens) - n + 1)}

def ngram_dedup(story_text: str, source_text: str, n: int = 8) -> tuple:
    """返回 (通过, 重合 8-gram 数, 重合率)。
    允许「事实性 n-gram」：包含 $ / /mo / K / M 数字模式（如 $30K/mo in）视为事实表达，
    不判为复制。其余重合 ≥2 个或重合率 ≥5% → 拒绝。
    """
    story_ng = _ngrams(story_text, n)
    src_ng = _ngrams(source_text, n)
    dup = story_ng & src_ng
    factual = {g for g in dup if any(re.search(r"\$|\d+[KM]|/mo", tok) for tok in g)}
    dup_non_factual = dup - factual
    ratio = len(dup_non_factual) / len(story_ng) if story_ng else 0
    ok = len(dup_non_factual) < 2 and ratio < 0.05
    return ok, len(dup_non_factual), ratio
```

**阈值**（§6 质量门）：`dup_non_factual < 2` 且 `ratio < 5%`。拒绝时丢弃该 story（不写库），记 `story_ngram_fail`，进入下一轮（最多重试 2 次后标 `story_failed`，不无限烧钱）。

### 4.6 Grounding 断言实现

```python
def _extract_facts(text: str) -> set:
    """提取故事中的可断言事实 token：
    - 数字: $30K / 30,000 / 4 months / 2026 / 45%
    - 大写人名/专名: [A-Z][a-z]+（过滤句子首词与停用词）
    """
    facts = set()
    for m in re.finditer(r"\$?\s*[\d,]+(?:\.\d+)?\s*[KMB]?(?:\s*(?:/mo|%|months?|days?|weeks?|years?))?", text):
        facts.add(_norm_number(m.group(0)))
    for m in re.finditer(r"\b[A-Z][a-z]{2,}\b", text):
        w = m.group(0).lower()
        if w not in _STOPWORDS and w not in {"The","A","An","In","On","At","By","For","With"}:
            facts.add(w)
    return facts

def grounding_assert(story_text: str, source_text: str) -> list:
    """返回未在源文本中找到的事实；空列表 = 通过。"""
    src_norm = source_text.lower()
    missing = []
    for f in _extract_facts(story_text):
        if len(f) >= 5 and f.isdigit():   # 长数字子串命中
            if f not in src_norm: missing.append(f)
        elif f.isdigit():                  # 短数字整词命中
            if not re.search(rf"(?<![0-9]){f}(?![0-9])", src_norm): missing.append(f)
        elif f not in src_norm:            # 人名/专名整词命中
            missing.append(f)
    return missing
```

**规则**：`missing` 非空 → 拒绝该 story（不写库），记 `story_grounding_fail`；重试策略同 4.5（最多 2 次）。

### 4.7 单案例 LLM 成本上限

| 参数 | 值 | 说明 |
|---|---|---|
| `story_max_tokens` | 1500 | 输出上限（Config 新增） |
| `story_input_chars` | 20000 | 输入截断（Config 新增） |
| 每案例 LLM 调用 | ≤1 次 + 重试 ≤2 次（JSON 解析失败/断言失败才重试） | 不无限重试 |
| 每日故事预算 | `--limit N`（默认 30 条） | 每日 ≤30 次 LLM 调用 |
| checkpoint | `done_stories` 列表 | 中断重跑不重复调用 |

---

## 5. 案例页模板升级（geo_site_generator.py）

### 5.1 页面结构变化（generate_case_page）

| 区块 | 现状 | Phase 2 |
|---|---|---|
| H1 + tagline lede | 有 | 不变 |
| **Story** | 无 | **新增**：tagline 后插入 `<section><h2>Story</h2><p>...</p>...</section>`；story 缺失则隐藏；存在时展示 `AI-generated` 徽标 |
| **Description** | 无（description 字段存在但不展示） | **新增**：Story 后（或 Story 缺失时原位）`<section><h2>About</h2><p>{description}</p></section>` |
| url | 有 | 不变 |
| **Key facts**（dl.kv） | Revenue/Category/Founder/Build time/Platform | **新增 Platform 已有 + Paying users**（`business.paying_users` 非空时显示，近似值加 `~` 前缀 + `approximate` 徽标）；Founder 展开 background 子行 |
| Tech stack | 有 | 不变（tech_stack + tools badges） |
| Acquisition | 有 | 不变 |
| **Methodology** | core_insight/idea_source/distribution/key_quote/build_pipeline | **新增 pain_points（Pain points 列表）+ product_insight（Product insight 行）**；key_quote 保留并标 `Original quote`（用户决策：key_quote 标原文引用，story 不引用原文 quote） |
| 页尾 source-note | 来源 + 原文链接 | **新增「二次创作声明」+ AI 字段声明**（见 §6） |
| JSON-LD | Article，description=tagline 兜底 | description 用**真实 description**（缺失回退 tagline）；新增 `citation` + `isBasedOn` 指向 Starter Story |

### 5.2 涉及函数

| 函数 | 变更 |
|---|---|
| `load_cases()` | 增加读取 `detail.get("story")`、`detail.get("enrichment")`、`business.paying_users`；合并到 case dict（story/description/paying_users/enrichment） |
| `generate_case_page(case)` | 组装 story/description/Key facts/Methodology 新块 + JSON-LD 新字段 |
| `_wrap(...)` | 页脚增加全局合规声明文案（或在 source-note 中体现） |
| 新增 `_render_story(story) -> str` | story 段落 HTML（含 AI 徽标） |
| 新增 `_render_description(desc) -> str` | About 区块 HTML |
| 新增 `_build_jsonld_article(case) -> dict` | 重构 JSON-LD（真实 description + citation + isBasedOn） |

### 5.3 JSON-LD 变更

```json
{
  "@context": "https://schema.org",
  "@type": "Article",
  "headline": "Snag - Zero Dollar Items",
  "description": "C2C marketplace where users post and claim free items...",
  "url": "https://vibedollar.net/cases/snag/",
  "isPartOf": {"@type": "WebSite", "name": "vibedollar", "url": "https://vibedollar.net"},
  "about": {"@type": "Product", "name": "Snag - Zero Dollar Items"},
  "citation": [
    {"@type": "CreativeWork", "name": "Starter Story interview", "url": "https://www.starterstory.com/snag"}
  ],
  "isBasedOn": {
    "@type": "CreativeWork",
    "name": "Starter Story interview",
    "url": "https://www.starterstory.com/snag"
  }
}
```

---

## 6. 合规与质量门

### 6.1 合规标注位置

1. **页尾 source-note**（每个案例页）：
   ```
   Data source: Starter Story — <a href={source_url}>Original interview</a>.
   This page is a secondary analysis and creative rewrite based on public founder
   interviews. It is not affiliated with or endorsed by the product or Starter Story.
   Revenue figures are as reported by the founder and may be dated.
   ```
2. **AI 字段徽标**：story 区块头、ai_generated 的 Key facts 值旁加 `<span class="badge">AI-generated</span>`；`approximate` 值加 `<span class="badge">approx.</span>`。
3. **key_quote**：保留并标 `<em>Original quote</em>`（用户决策：key_quote 标原文引用；story 不直接引用原文 quote）。
4. **首页/列表页**：Data sources 段落已有「Starter Story interviews」声明，补充一句「Some fields are AI-synthesized from cited sources and marked accordingly.」。

### 6.2 质量门

| 门 | 规则 | 动作 |
|---|---|---|
| 字段 grounding | 核心 token ≥1 命中 或 命中率 ≥30%；关键事实 ≥2 来源 | 不通过 → 留空 + 标来源失败 |
| 8-gram 查重 | `dup_non_factual < 2` 且 `ratio < 5%` | 不通过 → 丢弃 story，重试 ≤2 次 |
| grounding 断言 | 故事中数字/日期/人名全部在源文本中找到 | 不通过 → 丢弃 story，重试 ≤2 次 |
| LLM 返回格式 | 必须可解析 JSON 且含 story 数组（2-4 段） | 失败 → 重试 ≤2 次，仍失败标 `story_failed` |
| **抽检机制** | 每批（≥10%）随机抽样，输出 `data/enrich_spotcheck_<ts>.md`：案例 ID、补全字段、来源、grounding 判定、story 是否通过查重/断言 | 供人工复核；抽检报告留档 |

### 6.3 抽检报告格式（示意）

```
# Enrich Spot-check 2026-08-08
## Snag (complete 标杆)
- description: verified (page)
- paying_users: verified (page + search) ≈ 9,000
- story: pass (ngram 0 dup, 12/12 facts grounded)
## Ahrefs (pending)
- description: ai_generated (search)
- url: verified (page + search) → ahrefs.com
- story: n/a (非 Tier1 或已跳过)
```

---

## 7. 数据结构与接口（classDiagram）

```mermaid
classDiagram
    class Config {
        +str deepseek_key
        +Path prompt_dir
        +int max_tokens = 65536
        +int input_chars = 64000
        +int search_results = 10
        +str llm_model = "deepseek-v4-flash"
        +float llm_temperature = 0.3
        +str enrich_log_path = "data/enrich.log"
        +str enrich_checkpoint_path = "data/enrich_progress.json"
        +int story_max_tokens = 1500
        +int story_input_chars = 20000
        +int daily_enrich_limit = 30
    }

    class EnrichSources {
        +dict page
        +str page_text
        +str search_text
        +dict candidate
        +bool has_page()
        +bool has_search()
        +str combined_text()
    }

    class EnrichRunner {
        +Config config
        +Logger log
        +run_case(cid, include_story) dict
        +run_scan_fields(limit, tier) dict
        +run_scan_stories(limit, tier) dict
        +_gather_sources(case, name, slug) EnrichSources
        +_extract_fields(sources) dict
        +_apply_grounding(extracted, sources) dict
        +_write_updates(cid, updates, provenance) bool
        +_load_case(cid) dict
    }

    class StoryWriter {
        +Config config
        +rewrite(cid, sources) dict
        +_assemble_input(case, sources) str
        +_call_story_llm(prompt, ctx) dict
        +ngram_dedup(story_text, source_text) tuple
        +grounding_assert(story_text, source_text) list
        +_save_story(cid, story, meta) bool
    }

    class Grounding {
        +check(field, value, sources) tuple
        +verify_two_source(field, value, sources) bool
        +_extract_tokens(text) list
        +_token_hit(token, text) bool
        +_token_hit_rate(text, ref) float
        +_norm_number(s) str
    }

    class EnrichCheckpoint {
        +load() dict
        +save(state) None
        +is_done(cid, scope) bool
        +mark_done(cid, scope, fields) None
        +mark_unresolvable(cid, field) None
        +is_unresolvable(cid, field) bool
        +_atomic_write_json(path, data) None
    }

    class CasePageRenderer {
        +render(case) str
        +_render_story(story) str
        +_render_description(desc) str
        +_render_key_facts(case) str
        +_render_methodology(methodology) str
        +_build_jsonld_article(case) dict
        +_compliance_footer(case) str
    }

    class SiteGenerator {
        +load_cases() list
        +generate_all() dict
        +generate_case_page(case) tuple
    }

    class BatchImporter {
        +cmd_batch_import(config) None
        +_process_one(config, c, log, prompt) tuple
        +_write_case(case) bool
    }

    Config <-- EnrichRunner
    Config <-- StoryWriter
    Config <-- EnrichCheckpoint
    EnrichRunner --> EnrichSources : gathers
    EnrichRunner --> Grounding : validates
    EnrichRunner --> EnrichCheckpoint : persists
    EnrichRunner --> StoryWriter : triggers (Tier1)
    StoryWriter --> Grounding : dedup+assert
    StoryWriter --> EnrichCheckpoint : persists
    BatchImporter --> EnrichRunner : callback after import
    SiteGenerator --> CasePageRenderer : renders
    SiteGenerator --> Config : reads
    EnrichSources --> EnrichRunner : input
```

---

## 8. 程序调用流（sequenceDiagram）

### 8.1 单案例 enrich（含 Tier1 story）

```mermaid
sequenceDiagram
    participant Daily as 每日任务 automation
    participant Batch as BatchImporter
    participant ER as EnrichRunner
    participant Page as fetch_business_page
    participant Src as anysearch
    participant LLM as call_llm
    participant CP as EnrichCheckpoint
    participant YAML as cases/{id}.yaml

    Daily->>Batch: 刷新候选池 → --batch
    Batch->>Batch: _process_one → _write_case ✅
    Batch->>ER: enrich_case(cid, include_story=true)
    ER->>CP: load() 幂等检查
    alt 已 done / unresolvable
        ER-->>Batch: skip（不重复烧钱）
    else 未处理
        ER->>Page: fetch_business_page(slug, name)
        Page-->>ER: page | None
        ER->>Src: anysearch(name, reddit_only=False)
        Src-->>ER: search_text
        ER->>YAML: 读现有字段
        ER->>LLM: enrich_fields prompt + combined_text
        LLM-->>ER: 字段提取 dict
        ER->>ER: Grounding.check 逐字段
        alt 通过且关键事实双源
            ER->>YAML: 写 verified 字段
        else 通过但单源
            ER->>YAML: 写 ai_generated 字段
        else 无依据
            ER->>YAML: 留空 + 标 unresolvable
        end
        ER->>CP: mark_done / mark_unresolvable
    end
    alt Tier1 且 story 缺失
        ER->>StoryWriter: rewrite_story(cid, sources)
        StoryWriter->>LLM: story_rewrite prompt
        LLM-->>StoryWriter: 2-4 段 story JSON
        StoryWriter->>StoryWriter: ngram_dedup(story, page_text+sr)
        StoryWriter->>StoryWriter: grounding_assert(story, page_text+sr)
        alt 双门通过
            StoryWriter->>YAML: 写 story + ai_generated + grounded
            StoryWriter->>CP: mark_done(cid, "story")
        else 失败(重试≤2次后)
            StoryWriter->>CP: 标 story_failed / story_ngram_fail
        end
    end
    ER-->>Batch: 完成
    Batch->>Batch: _rerun_extract()
    Daily->>Daily: git push → CI 部署 site
```

### 8.2 批量回填扫描（每日存量）

```mermaid
sequenceDiagram
    participant Daily as automation
    participant ER as EnrichRunner
    participant CP as EnrichCheckpoint
    participant YAML as knowledge/cases

    Daily->>ER: enrich_cases.py --scan-fields --limit 30 --tier all
    ER->>CP: load() → 待处理候选(排除 done/unresolvable)
    ER->>YAML: 读 index.yaml → 按 revenue 降序取 30 条
    loop 每条候选
        ER->>ER: run_case(cid, include_story=false)
        ER->>CP: mark_done / mark_unresolvable
    end
    Daily->>ER: enrich_cases.py --scan-stories --limit 30 --tier high_value
    ER->>CP: load() → 待写 story 的 Tier1
    loop 每条 Tier1
        ER->>ER: StoryWriter.rewrite_story(cid)
    end
    Daily->>Daily: git push → CI 部署
```

---

## 9. Anything UNCLEAR（待确认事项）

见 §12 待确认事项（与 Part B 共用）。

---

# Part B: 任务分解

## 10. Required Packages

**不引入新第三方依赖**（约束）。全部复用现有依赖：

```
- PyYAML: 知识库 YAML 读写（已有）
- requests: 官方页抓取 / LLM 调用（已有）
- 标准库 re/json/logging/tempfile/pathlib/subprocess/time: 已有
- anysearch skill（本地 CLI）: 已有 pipeline/search.py 封装
```

## 11. Task List（有序任务，≤5 个）

### T01 — 项目基础设施：enrich 公共工具 + 配置 + 骨架

- **Source Files**：
  - `pipeline/config.py`（修改）：新增 `enrich_log_path` / `enrich_checkpoint_path` / `story_max_tokens` / `story_input_chars` / `daily_enrich_limit` 字段
  - `pipeline/enrich_common.py`（新增）：`_atomic_write_text/_atomic_write_json`（从 vibe_product_demo 抽公共）、`_setup_enrich_logging`、路径解析、`EnrichCheckpoint` 类（load/save/is_done/mark_done/mark_unresolvable）
  - `pipeline/enrich_cases.py`（重写骨架）：CLI（`--case` / `--scan-fields` / `--scan-stories` / `--limit` / `--tier`）+ `enrich_case()` 入口 + `_load_case()` + `_load_existing_ids()` 复用
  - `tests/test_enrich_common.py`（新增）：checkpoint 原子读写、幂等、unresolvable 去重
- **Dependencies**：无（地基）
- **Priority**：P0
- **验收**：`python pipeline/enrich_cases.py --case snag` 能打印「已 done 跳过」；checkpoint 文件可读写；单测通过。

### T02 — 字段补全流水线（enrich 核心）

- **Source Files**：
  - `pipeline/enrich_common.py`（修改）：新增 `Grounding` 类（`check` / `verify_two_source` / `_extract_tokens` / `_token_hit` / `_norm_number`）
  - `pipeline/enrich_cases.py`（修改）：`EnrichRunner` 实现 `_gather_sources`（fetch_business_page + anysearch + candidate）→ `_extract_fields`（call_llm + `prompts/enrich_fields.md`）→ `_apply_grounding` → `_write_updates`（YAML 原子合并 + enrichment.fields 溯源块）
  - `prompts/enrich_fields.md`（新增）：字段提取 prompt（防幻觉规则、官方页优先、空串而非占位符）
  - `tests/test_enrich_grounding.py`（新增）：字段级 grounding 判定、双源 verify、数字规范化
- **Dependencies**：T01
- **Priority**：P0
- **验收**：对 3 个 pending 案例跑通字段补全；grounding 不过的字段保持留空；YAML 写入 `enrichment.fields` 溯源块；checkpoint 记录 done/unresolvable。

### T03 — LLM 故事重写（StoryWriter）

- **Source Files**：
  - `pipeline/story_writer.py`（新增）：`StoryWriter`（`_assemble_input` / `_call_story_llm` / `ngram_dedup` / `grounding_assert` / `_save_story`）+ 成本上限逻辑
  - `prompts/story_rewrite.md`（新增）：叙事 prompt（§4.3 要点）
  - `pipeline/enrich_cases.py`（修改）：`--scan-stories` 路由 + Tier1 筛选 + 触发 StoryWriter
  - `tests/test_story_writer.py`（新增）：8-gram 查重（正/反例）、grounding 断言（数字/人名命中/缺失）、JSON 解析失败重试
- **Dependencies**：T01（独立于 T02，可并行）
- **Priority**：P0
- **验收**：对 1 个 complete 标杆案例（snag）生成 story 通过双门；对「编造数字」的假 story 能被 grounding 断言拦截；对「复制原文」的假 story 能被 8-gram 拦截。

### T04 — 案例页模板升级 + 合规

- **Source Files**：
  - `pipeline/geo_site_generator.py`（修改）：`load_cases()` 读取 story/enrichment/paying_users；`generate_case_page()` 新增 Story/About/Key facts/Methodology 块 + `_render_story` / `_render_description` / `_build_jsonld_article`；`_wrap` 页脚合规声明
  - `pipeline/geo_site_generator.py` 内 CSS（修改）：badge/approx/story 样式
  - `tests/test_geo_site.py`（修改）：断言 story 区块存在（当 story 存在时）、JSON-LD 含 citation/isBasedOn、description 优先真实值、缺失时降级
- **Dependencies**：T01（渲染只依赖字段存在，缺失降级；可与 T02/T03 并行，联调在 T05）
- **Priority**：P0
- **验收**：`generate_all()` 成功；含 story 的案例页展示 Story 区块 + AI 徽标；JSON-LD description 为真实 description + citation/isBasedOn；无 story 案例页正常降级；现有测试全绿。

### T05 — 每日任务集成 + 回填调度

- **Source Files**：
  - `pipeline/vibe_product_demo.py`（修改）：`cmd_batch_import` 中 `_write_case` 成功后回调 `enrich_cases.enrich_case(cid, include_story=config.daily_enrich_limit>0)`
  - `pipeline/enrich_cases.py`（修改）：`--scan-fields/--scan-stories` 批量循环 + 预算 limit + 汇总统计（成功/失败/unresolvable）+ 抽检报告 `data/enrich_spotcheck_<ts>.md` 生成
  - `scripts/run_batch.bat`（修改）：batch 完成后追加 `enrich_cases.py --scan-fields --limit N --tier all` 与 `--scan-stories --limit N --tier high_value`（或文档化 automation 调用）
  - `docs/phase2-enrich-runbook.md`（新增）：每日任务操作手册（命令、日志、checkpoint 说明、抽检流程）
- **Dependencies**：T02、T03（T04 联调验证可并入本任务）
- **Priority**：P1
- **验收**：模拟 batch 导入 1 个新案例 → 自动 enrich；`--scan` 跑通且幂等（重跑不重复处理）；生成抽检报告；全量 `generate_all()` + CI 部署链路无回归。

## 12. Shared Knowledge（工程师须知）

- **统一 YAML 写入**：一律 `tmp + os.replace` 原子写（沿用 `_atomic_write_text` 模式），禁止直接 `write_text` 覆盖半途文件。
- **新增 YAML 块（向后兼容）**：
  ```yaml
  enrichment:
    last_run_at: "2026-08-08T00:00:00Z"
    fields:
      description: {status: verified, sources: ["page"], updated_at: "..."}
      business.paying_users: {status: ai_generated, sources: ["search"], approximate: true}
  story:
    paragraphs: ["...", "..."]
    ai_generated: true
    grounded: true
    ngram_pass: true
    created_at: "..."
  ```
- **标记语义**：`verified`=官方页或 ≥2 来源交叉；`ai_generated`=LLM/单源/近似；`unresolvable`=不再重试；`missing`=本轮可重试。
- **status 语义不变**：enrich/story 不修改 `status: pending|complete`；晋升由质量门单独决定（本期不做）。
- **key_quote 保留**：标 `Original quote`；story 不得引用原文 quote（8-gram 门覆盖）。
- **grounding 语料优先级**：官方页 `signals` > 官方页 `page_text` > 搜索结果（与 `_grounding_check_v2` 一致）。
- **grounding 阈值**：字段级核心 token（len≥5）≥1 命中 或 命中率 ≥30%；8-gram `dup_non_factual < 2` 且 `ratio < 5%`；story 事实（数字/人名）全部在源文本。
- **所有 API/脚本日志**：写 `data/enrich.log`（FileHandler + StreamHandler 双输出，沿用 batch 模式）。
- **成本护栏**：`story_max_tokens=1500`、`story_input_chars=20000`、`daily_enrich_limit=30`、每案例 story 重试 ≤2 次；checkpoint 幂等。
- **测试命令**：`python tests/test_enrich_common.py` / `test_enrich_grounding.py` / `test_story_writer.py` / `test_geo_site.py`（均可直接运行或 pytest 收集）。

## 13. Task Dependency Graph

```mermaid
graph LR
    T01[T01 基础设施<br/>config + enrich_common + CLI 骨架 + 测试] --> T02[T02 字段补全流水线<br/>EnrichRunner + Grounding + prompt + 测试]
    T01 --> T03[T03 LLM 故事重写<br/>StoryWriter + prompt + 测试]
    T01 --> T04[T04 案例页模板升级 + 合规<br/>geo_site_generator + 测试]
    T02 --> T05[T05 每日任务集成 + 回填调度<br/>batch 回调 + scan + runbook]
    T03 --> T05
    T04 -.-> T05
```

---

## 14. 改动文件清单（文件 + 函数级）

### 新增文件

| 文件 | 关键函数/内容 |
|---|---|
| `pipeline/enrich_common.py` | `EnrichCheckpoint`（load/save/is_done/mark_done/mark_unresolvable/is_unresolvable）、`_atomic_write_text/_atomic_write_json`、`_setup_enrich_logging`、`Grounding`（check/verify_two_source/_extract_tokens/_token_hit/_token_hit_rate/_norm_number） |
| `pipeline/enrich_cases.py`（重写） | `main()` CLI（--case/--scan-fields/--scan-stories/--limit/--tier）、`enrich_case(cid, include_story)`、`EnrichRunner.run_case/run_scan_fields/run_scan_stories`、`_gather_sources`、`_extract_fields`、`_apply_grounding`、`_write_updates`、`_load_case`、`_spotcheck_report` |
| `pipeline/story_writer.py` | `StoryWriter.rewrite(cid, sources)`、`_assemble_input`、`_call_story_llm`、`ngram_dedup`、`grounding_assert`、`_save_story` |
| `prompts/enrich_fields.md` | 字段提取 prompt |
| `prompts/story_rewrite.md` | 故事重写 prompt |
| `tests/test_enrich_common.py` | checkpoint 单测 |
| `tests/test_enrich_grounding.py` | grounding 单测 |
| `tests/test_story_writer.py` | 查重/断言单测 |
| `docs/phase2-enrich-runbook.md` | 每日任务操作手册 |
| `data/enrich_progress.json`（运行时生成） | checkpoint |
| `data/enrich.log`（运行时生成） | 日志 |

### 修改文件

| 文件 | 函数/位置 | 变更 |
|---|---|---|
| `pipeline/config.py` | dataclass 字段 | 新增 `enrich_log_path` / `enrich_checkpoint_path` / `story_max_tokens` / `story_input_chars` / `daily_enrich_limit` |
| `pipeline/vibe_product_demo.py` | `cmd_batch_import` / `_process_one` | `_write_case` 成功后回调 `enrich_cases.enrich_case(cid, include_story=...)`；try/except 包裹保证不影响导入主流程 |
| `pipeline/geo_site_generator.py` | `load_cases()` | 读取 `story` / `enrichment` / `business.paying_users` 并入 case dict |
| `pipeline/geo_site_generator.py` | `generate_case_page()` | 新增 Story/About/Key facts(paying_users+approximate)/Methodology(pain_points+product_insight) 渲染 |
| `pipeline/geo_site_generator.py` | 新增 `_render_story` / `_render_description` / `_render_key_facts` 扩展 / `_build_jsonld_article` | 新增辅助函数 |
| `pipeline/geo_site_generator.py` | `_wrap()` / `PAGE_CSS` | 页脚二次创作声明 + badge/approx 样式 |
| `scripts/run_batch.bat` | 末尾 | batch 后追加 enrich scan（或注释说明 automation 调用） |
| `tests/test_geo_site.py` | 新增测试函数 | story 区块/JSON-LD citation/isBasedOn/description 降级断言 |

### 不动（复用）

- `pipeline/batch_fetch_starter.py`：`fetch_business_page` / `_extract_page_signals` 直接复用，不改。
- `pipeline/search.py`：`anysearch` 直接复用，不改。
- `pipeline/llm.py`：`call_llm` 直接复用，不改。
- `pipeline/geo_store.py`：不改（Phase 2 不落库 story，仍走 YAML → 静态站）。
- `pipeline/modules/case_discoverer.py` / `mcp_server.py`：不改（新增字段不影响现有读取，字段缺失时自动忽略）。

---

## 15. 成本与风险

### 15.1 LLM 预算估算（量级估算）

按 DeepSeek 通用价（约 $0.3/M input tokens、$1.0/M output tokens，flash 模型更便宜）估算：

| 场景 | 数量 | 每次调用 | 估算成本 |
|---|---|---|---|
| 字段补全（存量 pending） | 394 | 1 次 LLM + 2 次搜索（搜索免费） | ≈ $2-4 |
| 字段补全（增量，每日新增 ~8-12） | 周 60 | 同上 | ≈ $0.3-0.6/周 |
| 故事重写（Tier1 232） | 232 | 1 次 LLM，≤1500 tokens 输出 | ≈ $1.5-3 |
| 重试（按 10% 失败率 ×2 次） | ~46 | 同上 | ≈ $0.3-0.6 |
| **Phase 2 一次性回填合计** | | | **≈ $5-10** |

> 每日预算：`--limit 30` 字段 + `--limit 30` 故事 ≈ 60 次 LLM 调用/日 ≈ $0.5-1/日，可控。

### 15.2 防重复烧钱机制

1. **checkpoint 幂等**：`data/enrich_progress.json` 记录 `done_ids`（按 scope 分 fields/story）+ `unresolvable` 字段级 + `failed`；重跑只处理未完成项。
2. **unresolvable 不重试**：明确查无的字段/案例永久跳过。
3. **单案例重试上限**：LLM JSON 失败/查重失败/断言失败各 ≤2 次，之后标 `story_failed`，不无限循环。
4. **页面/搜索结果缓存**：`EnrichSources` 在同一案例内复用（enrich 抓的 page/search 直接传给 StoryWriter），避免二次抓取。
5. **原子写**：写一半崩溃不产生半成品，checkpoint 先行标记再写库（或写库后标记，二选一固定：**先写库后标 done**，崩溃时重跑会因字段已存在而跳过）。

### 15.3 风险与权衡

| 风险 | 影响 | 缓解 |
|---|---|---|
| grounding 误杀（页面提取失败导致误判无依据） | 字段补不全 | 沿用 `_grounding_check_v2` 降级逻辑：signals 过短降级 page_text；搜索空时跳过该校验不误杀 |
| grounding 漏放（LLM 编造但 token 碰巧命中） | 低质字段入库 | 关键事实（url/paying_users）强制 ≥2 来源才 verified；抽检 ≥10% |
| 8-gram 查重误杀事实性短语（$30K/mo in 4 months） | story 被拒、成本重试 | 事实性 n-gram（含 $/K/M//mo/数字）豁免；阈值放宽到 ≥2 个或 ≥5% |
| 故事泛泛而谈（无具体事实） | GEO 价值低 | prompt 强制每段 ≥1 事实 + grounding 断言保证事实存在 |
| 每日 scan 与增量并发处理同一案例 | 重复烧钱 | checkpoint 幂等 + 字段已存在即跳过；scan 与增量共用同一 checkpoint 文件 |
| 大改 geo_site_generator 回归 | 站点生成失败 | T04 独立 + 保留降级路径 + `tests/test_geo_site.py` 全绿再合入 |
| 每日任务时长增加（enrich 每案例 ~1-2min） | batch 流水线变慢 | 增量 enrich 串行但仅对新案例；存量走独立 `--scan`（可后台跑），不阻塞 batch 主流程 |

---

## 16. 待确认事项

1. **每日 scan 条数**：默认 `--limit 30`（字段 + 故事各 30）是否合适？Tier1 232 条故事约 8 天回填完毕，是否可接受？
2. **paying_users 显示格式**：近似值用 `~9,000` 前缀 + `approx.` 徽标，还是 `9,000 (approx.)`？展示粒度（千位分隔）是否统一？
3. **抽检比例**：默认 ≥10% 人工抽检是否够？是否需要把抽检报告自动写入 git 留档（`.github` 之外）？
4. **story 语言**：PRD 要求英文叙事（英文主站），是否所有 Tier1 一律英文？中文 tagline 的案例（若有）story 是否也英文？
5. **是否本期启用 status 晋升质量门**：PRD 目标 5 只要求「字段补全 + story」，`pending→complete` 自动晋升不在本期（默认不做）——确认？
6. **enrich 触发点**：增量 enrich 在 `_write_case` 成功后同步执行（延长 batch 单条 ~1-2min），还是异步后台执行（不阻塞 batch）？默认同步（简单可控），如需异步请确认。
7. **complete 13 个标杆案例**：是否也纳入字段补全（补齐 description/url 等）？默认纳入（它们缺口同样存在，且是展示样板）。
8. **`daily_enrich_limit` 配置位置**：写死在 `Config` 默认值，还是允许 automation 通过 CLI `--limit` 覆盖？（默认两者都支持）
