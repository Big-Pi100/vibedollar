# 调查报告：匹配范围与竞品词表优化闭环（2026-08-22）

> **状态**: 调查完成，待用户定夺
> **触发**: 用户三问——①匹配是否全量 sub 池 ②竞品名是否在优化序列 ③竞品调查是否归入词表优化

---

## 一、用户提问

1. 词搜/匹配是在全量 sub 池搜索，还是只在限定的 sub 池筛选？
2. 加竞品名是在自动优化序列吗？
3. 竞品调查有归入词表优化的循环中吗？

---

## 二、核实结果（代码证据）

### ① 匹配范围：全 post_store 库，但库 = sub 池间接限定
```
match_posts → post_store.fts_match(kw_query(kw))——【无 sub 参数】→ 全库匹配
但 post_store 内容来源:
  - sub_pull 主线: sub_monitor/sub_pull_state 的 active sub（实测 ~20 个）
  - 词搜锚点: run_word_searches 锚点 sub（词关联 + 前缀搜）
→ 实际匹配范围 = 【sub 池内容的间接限定】, 不是全 Reddit
→ sub 池小（20 个）→ 相关帖少 → 候选增长慢（149 候选 2 条的根因之一）
```

### ② 竞品名在优化序列：不在
```
optimize_kw_subs.md（guard 触发的词优化提示词）:
  - 输入: kw_table/sub_table 性能表
  - 任务: "target the same customer pain points with better phrasing"
  - 【无竞品名维度】——不生成/不参考竞品名
word_initializer INIT_PROMPT（初始词生成）:
  - 明确规则: 【"不要品牌名"】——竞品名被主动排除
keyword_expander.md（M3 词扩展）:
  - 有 competitor_signals: ["alternatives to", "switched from"]
  - 但这是【搜索表达模板】, 不是竞品名本身
→ 竞品名永远不会进词表（设计如此）→ 错过高命中帖:
  "Buffer alternative" / "Hootsuite pricing" / "Later vs Buffer" 类
  （竞品名帖 = 明确购买意图, Reddit 获客金矿）
```

### ③ 竞品调查归入词表优化：没有
```
competitor 表（数据线 A 建的: 名称/官网/定位/定价/功能）:
  grep 全代码库【无消费方】（product_match/word_optimizer/optimizer 均未引用）
→ 竞品调研只用于 SEO 内容（对比文: 数据线 A）
→ 词表优化完全不知道竞品存在
→ 数据线 A（SEO）与词表优化（获客）两条链【未打通】
```

---

## 三、影响分析

| 现状 | 影响 |
|------|------|
| 匹配范围 = 20 sub 间接限定 | 候选来源窄 → 新订阅候选积累慢（149 案例: 2 条）|
| 词表明确排除品牌名 | 错过"X alternative"类高意图帖（竞品名=购买信号）|
| competitor 表无消费方 | 数据线 A 竞品调研成果浪费在词表外 |

**对照**: 竞品名词（"Buffer alternative"）命中的是**有明确对比/迁移意图**的帖
——比长尾痛点词（"social media scheduling without paying monthly"）意图强得多
——是目前 149 候选 85/70 分候选的高质量来源类型

---

## 四、改进建议（2 项小改动）

### ② 允许竞品名进词表（改提示词）
```
optimize_kw_subs.md 任务 2 加:
  "可从产品竞品名生成词（如 'Buffer alternative' / 'Hootsuite pricing' /
   'X vs Y' 类——竞品名帖=高购买意图）"
word_initializer INIT_PROMPT 改:
  "不要品牌名" → "允许竞品名变体（'X alternative', 'X pricing', 'X vs Y'）,
   ｜ 但不要你自己产品的品牌名"
```

### ③ competitor 表接入词优化（~10 行）
```
word_optimizer.optimize_product 上下文加竞品清单:
  SELECT name FROM competitor WHERE 相关（或全量）
  → 传给 llm_optimize_kw_subs（prompt 上下文）→ LLM 生成竞品名变体词
  → 明天 guard 优化 149 时自动带竞品词
```

### ① 匹配范围（机制已有, 明天触发）
```
sub 池扩展: guard 优化触发 → llm_optimize_kw_subs 生成新 sub（现有功能）
词搜锚点: 明天 212 词重置 → 更多锚点 sub 入库
→ 匹配范围自然扩大（无需代码改动）
```

---

## 五、结论

1. 匹配 = 全库但 sub 池间接限定（范围窄是候选少主因之一）
2. 竞品名被提示词主动排除（设计缺陷——错过高意图帖）
3. 竞品调查成果未接入词表（competitor 表无消费方）

三项改进均低成本（②提示词 ~10 行 / ③代码 ~10 行 / ①无需改）,
对 149 候选增长和整体获客质量有明显帮助。

---

## 审批

- [ ] ② 提示词允许竞品名（optimize_kw_subs + INIT_PROMPT）
- [ ] ③ competitor 表接入 optimize_product 上下文
- [ ] ① sub 池扩展（明天自动, 无需操作）

---

## 六、补充核实（2026-08-22 22:30 用户交叉审查 3 点）

### 6.1 product_why.md 品牌名规则（M3 主扩词提示词）
```
product_why.md L43: "NOT product names or marketing language"（不要产品名）
L45: "covering: pain venting, solution seeking, competitor comparison"
→ 【矛盾】: "不要产品名" vs "竞品对比维度" —— 模棱两可, LLM 可能排竞品名
product_why_v2.md: 无品牌名规则（verbatim 短语, 更宽松）✅
→ 实施②时一并改: product_why.md 澄清为
  "不要【你自己产品】的品牌名; 允许竞品名变体（X alternative / X vs Y）"
```

### 6.2 competitor 表 DB 归属：表【尚不存在】
```
全库 grep: 无 CREATE TABLE competitor（只有 geo_competitor_scans——GEO 无关）
→ seo-plan 数据线 A 基建（建 competitor 表）【未实施】
→ "无消费方"根因 = 表还没建（不是建了没人用）
→ ③ 实施前提 = 先建 competitor 表（数据线 A）或降级
```

### 6.3 word_cleaner 对竞品名词的判定：大概率 keep，需实测
```
CLEAN_PROMPT 规则: "相关 = 词的搜索意图与产品直接相关（...或目标客户会用
  这个词描述问题）"
→ "Buffer alternative" 对社媒工具: 目标客户搜它 = 对比/迁移意图 → 【应判相关】
→ LLM 判定有歧义空间 → 实施②后跑一次 clean dry-run 实测确认（防误清）
```

### 6.4 修正后的实施建议（②优先, ③降级）
```
② 提示词允许竞品名（必做, ~10 行）:
   optimize_kw_subs.md + INIT_PROMPT + product_why.md（三处）
   → LLM 自己生成竞品名变体词（不需要 competitor 表数据）
③ 降级为后续增强: competitor 表建好后（数据线 A）再接 optimize_product
   （数据驱动竞品词; 当前提示词生成已够用）
① sub 池扩展: 明天自动 + 若候选仍少可主动加 sub
验证: ②部署后跑 word_cleaner --dry-run 确认竞品词不被误清
```

### 6.5 结论
```
报告事实准确; 补充 3 点:
1. product_why.md 也需改（一并允许竞品名）
2. competitor 表不存在 → ③降级（提示词生成即可）
3. word_cleaner 需 dry-run 验证（大概率 keep）
实施范围收敛: ②（三处提示词 ~10 行）+ 验证, ③延后
```
