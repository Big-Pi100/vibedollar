# 搜索源基准评估 (2026-08-16, 本地实测)

> 阶段 1 步骤 3 [review #8]: 先评估再实现, 定主力与实现优先级
> 方法: 4 词 (wiki software/photo studio booking/lawn care scheduling/dog grooming) × 3 源, PROWLO_KEY 本地配置

## 结果

| 源 | 成功率 | 均耗时 | 均返回 | 观察 |
|----|--------|--------|--------|------|
| prowlo social_search | 4/4 (100%) | 1s | 1.2 条 | 4 词只命中 1 词 (wiki 5 条), 其他 0 — relevance 极不稳定 |
| anysearch | 4/4 (100%) | 5s | 4.8 条 | 全词命中, photo studio 4 条 (之前低估) |
| arctic_shift 拉帖 | 4/4 (100%) | 4s | 16.2 条 | 最稳定, 但需本地关键词过滤 |

## 结论 (颠覆原假设)

1. **prowlo 不是主力** — 平均 1.2 条/词, 75% 词返回 0, relevance 不稳定; 降级为"看运气补充"
2. **anysearch 被低估** — 4.8 条/词全命中, 5s, 是稳定主力候选 (LLM 过滤后质量可控)
3. **arctic_shift 拉帖最稳** — 16.2 条/词, 但需本地过滤 (过滤后召回待测)

## 主力定案 (待 v2 实现确认)

```
anysearch (主力: 全词命中 4.8条/词 5s)
+ arctic_shift 拉帖+过滤 (补充: 16条/词 深挖小sub)
+ prowlo (补充: 命中就赚不命中不亏, 免费实时)
+ Kevsosmooth MCP (待测: npx 需本地 node 环境)
```

## 待办

- [ ] Kevsosmooth MCP 实测 (npx github:Kevsosmooth/arctic-shift-mcp)
- [ ] arctic_shift 拉帖+本地过滤后的实际召回 (4 词 × 过滤)
- [ ] 成本估算: anysearch 免费 / prowlo 配额 / arctic 免费
