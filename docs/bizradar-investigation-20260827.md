# BizRadar 搜索层/爬虫层调查报告（2026-08-27）

> 仓库: github.com/LomaxWang/BizRadar（ideahunter——24h 商业探测雷达，
> Python 3.10+, fork, 103 文件, 2 stars）
> 定位: 多智能体（Multi-Agent）开源社交媒体痛点挖掘与商业机会评估系统
> ——抓全网吐槽 → 提取痛点 → 输出 Micro-SaaS 立项书（PRD）

## 1. 整体架构（三层）

```
插件爬虫层 (plugins/)            编排层 (core/orchestrator.py)        智能体层 (core/agents/)
BaseScraper 基类 + 13 插件  →  run_pipeline: 抓取→过滤→流水线  →  Extractor→PM→TechLead→Critic→Planner
(reddit/hn/ph/zhihu/xhs...)      (去重/关键词/长度过滤)              (痛点→产品→可行性→评分→PRD)
```

## 2. 爬虫层实现（plugins/）

### 统一抽象：BaseScraper + RawItem
```python
class RawItem(BaseModel):  # 统一采集输出
    id / url / title / body / source / extra / created_at

class BaseScraper(ABC):
    def fetch_raw_items(self, *, max_items=None, search_keywords=None) -> list[RawItem]
    # multi_hop 多跳能力（拉评论/正文详情, max_comments=3）
```
- 每个数据源一个插件，继承基类实现 `fetch_raw_items`——**13 个插件全部统一接口**（registry 按 source 名取插件：`get_scraper(source)`）

### RedditScraper（3KB——最相关，vibedollar 同数据源）
```python
REDDIT_BASE_URL = "https://www.reddit.com/r/{subreddit}/new.json"
DEFAULT_SUBREDDITS = ("SaaS", "Entrepreneur", "SideProject")
# httpx 直接请求 Reddit 公开 JSON API（无 PRAW）, limit=25/子
# fetch_raw_items: 拉 3 个 sub 最新帖 → 转 RawItem → 按 id 去重
```
**关键事实**：
- **无真实搜索**：`search_keywords` 参数签名有但**实现完全忽略**——只拉 `new.json` 最新帖（不是关键词搜索）
- 无评论抓取（multi_hop 未启用）、无重试/限流（httpx 30s 超时 + raise_for_status）
- UA 伪装："IdeaHunter/0.1 (business radar)"

## 3. 搜索层实现（orchestrator.py——真正的"搜索"在这层）

### 关键词策略（两段式）
```python
# ① 搜索词来源: 从关键词池随机抽本轮词（多轮覆盖）
run_keywords = pick_search_keywords(settings)   # plugins/registry.py
items = scraper.fetch_raw_items(search_keywords=run_keywords)  # 传给插件（reddit 忽略）

# ② 真正的过滤: 抓取后本地子串匹配（不是搜索引擎）
def _keyword_match(item, keywords):
    blob = f"{item.title}\n{item.body}".lower()
    return any(k.lower() in blob for k in keywords)
```

### 数据管线（run_pipeline → _process_items）
```
抓取 fetch_raw_items
 → 去重 (db.is_processed — SQLite 记录已处理)
 → 关键词过滤 (_keyword_match 子串匹配)
 → 长度过滤 (text_len < min_text_chars)
 → Extractor (LLM 痛点提取, has_pain_point 判定)
 → 竞品研究 (serper_api_key — Google SERP API 查竞品)
 → PM (用户故事/画像) → TechLead (可行性/dev_weeks)
 → Critic (score/freq/gap/roi 四维评分 + 阈值 SCORE_APPROVE_MIN)
 → Planner (生成 PRD markdown) → 入库 + 输出 .md + 日报通知
 → 跨源痛点聚合 (aggregate_ideas — 合并重复痛点)
```

## 4. 与 vibedollar 对比

| 维度 | BizRadar | vibedollar |
|---|---|---|
| Reddit 获取 | 公开 JSON API（new.json 拉最新 25/子） | 词驱动（product_keywords → post_store FTS5 匹配） |
| 搜索方式 | **无搜索引擎**——拉取 + 本地子串过滤 | 词表驱动匹配 + LLM 打分（score/intent） |
| 过滤链 | 关键词子串 + 长度 → LLM 痛点判定 | 词匹配 → batch_score ≥20 入池 → intent 分级 |
| 评分 | Critic 四维（score/freq/gap/roi） | batch_score（产品上下文+供需） |
| 数据源 | 13 平台插件（统一 BaseScraper 接口） | Reddit 单源 |
| 去重 | SQLite is_processed | lead_pool/scored_posts |
| 产出 | 商业点子/PRD | 客户线索（找客户） |

## 5. 可借鉴点（对 vibedollar）

1. **插件化数据源架构**（BaseScraper + registry）：vibedollar 若未来扩源
   （HN/Twitter/ProductHunt）可参考——统一接口 + 按名取插件
2. **跨源痛点聚合**（aggregate_ideas）：重复痛点合并——vibedollar 的候选
   同帖多订阅重评可参考
3. **竞品研究前置**（serper）：打分前查竞品上下文——vibedollar 打分前
   已有 competitor 词（enable_competitor_kw），逻辑类似
4. **关键词池随机轮询**（pick_search_keywords）：多轮覆盖不同关键词——
   vibedollar 词驱动固定词表，可参考随机轮换防偏置

## 6. 结论

BizRadar 的"搜索层"实际是**弱搜索**（无搜索引擎/无 Reddit 关键词 API——
靠"拉最新帖 + 本地子串过滤"），质量依赖后续 LLM 痛点提取兜底；其价值
在于**插件化架构 + Multi-Agent 流水线组织**（对 vibedollar 的参考是架构
模式而非搜索实现）。vibedollar 的词驱动 FTS5 匹配 + LLM 打分在"搜索"这
一环显著强于 BizRadar（它有"搜索意图"但无真正搜索执行）。
