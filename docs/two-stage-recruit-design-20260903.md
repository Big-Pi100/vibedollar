# vibedollar 两步召回重构设计 — 实体词召回 + 信号过滤（2026-09-03）

> 状态：待审（用户方向已定：实体词 LLM 扩展是关键、需求动机通用、信号强度可调、全量迁移）
> 触发：sub 345（AI 美甲机）0 入池诊断 — kw_query 截词缺陷 + 词表实体/动机混合

## 1. 诊断结论（证据）

sub 345 链路全通但 0 入池：词表 40 词 FTS 命中、LLM 打分 80 条，但分数几乎全 ≤5（门槛 20）。
根因：**词表把实体与需求动机混在一个长尾词里**（"cheap alternative to nail salon"），
kw_query 截前 2 词后丢失核心实体（→"cheap alternative"），FTS 召回无关帖（LinkedIn 工具/
房产/草皮种植），LLM 全判低分。**这是通用缺陷**（345 词表结构最典型）。

## 2. 用户定调

1. 两步召回：先**实体词表**（保证不跑偏）→ 再**需求动机过滤**（保证是客户）
2. **需求动机词表通用**：大部分固定，可优化但主体不变
3. **实体词表 LLM 扩展是关键**：每产品 LLM 生成核心名词短语
4. **信号强度可调**（非写死门槛）
5. **全量迁移**：存量 active 订阅（含 345）重生成实体词表

## 3. 资产复用（重大利好）

主程序**已有 `pipeline/signal_lexicon.py`**：6 类需求信号纯正则词典
（pain_point 35 / solution_request 35 / alternatives 30 / money 25 /
optimization 25 / advice_request 20 — weight 即商业强度），零 LLM，
`match_signals(text) → [SignalHit(category, weight, phrase)]`。
这就是现成的"通用需求动机层"——不用新建。

## 4. 新链路

```
第一步 召回 (实体词 — 保证不跑偏):
  product_keywords kw_type='entity' (每产品 LLM 生成纯核心名词短语:
  "nail painting machine" / "home nail printer" / "ai nail art machine")
      ↓ FTS 匹配实体词 → 候选帖 (在谈论这类东西)
第二步 过滤 (通用信号 — 保证是客户):
  候选帖 title+body × signal_lexicon.match_signals()
      ↓ 命中信号 weight ≥ 订阅信号门槛 (默认 ≥25 = pain/solution/alt/money)
      → 入 lead_pool (带命中信号标签 reason + kw_type='entity')
      ↓ (可选) LLM 补判低信号候选 → 入池
```

## 5. 信号门槛可调（用户定调 4）

- 默认 `SIGNAL_MIN_WEIGHT = 25`（pain/solution_request/alternatives/money 强信号）
- 每订阅可调：product_subs 加列 `signal_min_weight INTEGER DEFAULT 25`
  - 设 0 = 不过滤（只实体召回，全入池待人工/评分）
  - 设 20 = 含 advice_request（研究阶段买家）
  - 设 35 = 只要最强两类
- 全局 Config 项兜底（订阅列空时用）

## 6. 词表生成改造（word_initializer — 用户定调 3）

INIT_PROMPT 改为只生成**实体核心名词短语**：
- 要求：产品/品类的核心名词短语（名词+修饰，不含意图动词/停用词结构）
- 例（美甲机）："nail painting machine"、"home nail printer"、"ai nail machine"、
  "nail art device"、"automated nail painter"、"manicure gadget"
- 落库 kw_type='entity'（word_pool.add_kw 加 kw_type 参数）
- 数量：每产品 ~20 实体词（比 40 混合词少而精）

## 7. product_match 改造（两步召回）

```
run_product_pipeline:
  kws_entity = get_product_kws(pid, kw_type='entity')   # 召回层
  if not kws_entity: 自动初始化实体词 (word_initializer 新逻辑)
  posts = FTS 匹配实体词 (kw_query 截词仍适用 — 实体词截 2 词不跑偏)
  for post: hits = signal_lexicon.match_signals(post.title+body)
            if max(hit.weight) >= signal_min_weight: 入池候选 (带 reason)
            else: 丢弃 (或进 weak 待 LLM)
```

## 8. 全量迁移（用户定调 5）

- 脚本：对所有 active 订阅 LLM 重生成实体词表（kw_type='entity' 灌入，
  保留原混合词不动但取词源只读 entity 类型）
- 风险控制：分批（每批 N 订阅）、dry-run 预览、345 先行验证入池

## 9. 文件改动清单

| 文件 | 改动 |
|---|---|
| `vibedollar_v2/pipeline/word_pool.py` | add_kw 加 kw_type 参数 + get_product_kws 支持按 type 过滤 |
| `vibedollar_v2/pipeline/word_initializer.py` | INIT_PROMPT 改实体词 + init_product 传 kw_type='entity' |
| `vibedollar_v2/pipeline/product_match.py` | 两步召回：实体词匹配 → signal_lexicon 过滤 → 入池带信号 |
| `vibedollar_v2/mcp_server.py` | product_subs 加 signal_min_weight 列（迁移）|
| `vibedollar_v2/pipeline/config.py` 或订阅列 | 信号门槛配置读取 |
| 迁移脚本 | 存量订阅实体词重生成（分批+dry-run）|

## 10. 验证

1. 345 重生成实体词 → 手动 pipeline → 应入池相关美甲帖
2. signal 门槛可调：设 0/20/25/35 对比入池量
3. 回归：正常订阅（344 等已有线索）不受损
4. e2e：vibe_list_subs / vibe_leads 正常
