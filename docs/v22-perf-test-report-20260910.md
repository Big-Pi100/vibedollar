# v2.2 全链路性能测试报告 (2026-09-10, dog walking 产品)

> 状态: 测试完成 — 数据来自干净上下文子 agent 真实公网执行 (mcp.vibedollar.net,
> 开发者 pro key, 订阅 #367, 2026-09-10 00:06 起, ~40min)。完整原始数据在
> 子 agent 会话产物 perf_dogwalk/ (calls.jsonl / poll_pull.jsonl / scores_*.json)。
> 关联: v2.2 设计 + e2e 报告 (v22-sub-anchor-e2e-test-report-20260909.md)。

## 1. 测试目标
量化"产品描述输入 → 订阅 → 领取相关帖 → 交付"全链路各环节耗时; 词表优化到
稳定收敛需要几轮; 投影到日线稳定的规模需求。

## 2. 测试环境
产品: "dog walking scheduling app for independent dog walkers"(niche 垂直)。
订阅 #367 (pro)。流程: subscribe → catalog → 清单 4 sub (doggrooming/
petsitting/RoverPetSitting/WagWalker) → 双通道取货 → 12 词 → 评分 65 条
(delivered 24 / rejected 41; 配额 27/3000) → 词表优化 2 轮。

## 3. 环节耗时矩阵
| 环节 | 耗时 | 说明 |
|---|---|---|
| vibe_subscribe | 1.76s | 建订阅 |
| vibe_sub_catalog 首调 (冷) | 23.5s | 冷启动; 其后 1.4-3.7s |
| 清单定 (list_update replace) | ~1s | 4 sub 入队 |
| **取货 (4 sub 串行)** | **347.9s** | doggrooming ≤81s / petsitting 56-96s / RoverPetSitting ≤132s / WagWalker ≤32s; 双通道帖+评 |
| 加 12 词 → 首候选 | ~70s | 取货 done 触发匹配 (A⑤ 修复) + 60s 插队 |
| **端到端: 订阅 → 首条 relevant** | **≈10m11s** | 含取货+匹配+评分 |
| 后续 MCP 调用 | 65 次 avg 1.5-4.9s | 0 传输错误 |
| 评分吞吐 | API 20条 1.6-3.3s | 判断为主 (~3s/条 LLM 速览) |

若 sub 已在池 (无取货等待): 端到端可压到 ~3-4min。

## 4. 词表优化曲线 (2 轮收敛)
| 轮 | 动作 | 候选 | relevant | 率 |
|---|---|---|---|---|
| R1 基线 | 12 词 | 45 | 17 | 37.8% |
| R2 | +8/-3 (删 0 命中词) | 54 (前 20 评) | 7 | 35% |
| 收敛判据 | relevant ≥30% 且 ≥5 | → 达标, 0 额外轮 | | |

per-sub 贡献: RoverPetSitting 17del/26rej, petsitting 5/7, WagWalker 2/2,
**doggrooming 0/6 (纯噪声 — 建议移出清单)**。词级: rover app 6del 最佳。

## 5. 稳定投影 (关键业务结论)
- 词表质量收敛快 (~2 轮, 同小时)。
- **但 4-sub niche 稳态日增 = 个位数~二十几位候选/天 (≈2-9 relevant/天)** —
  距 pro 日线 (100 交付/天 或 health line=200 pooled/天) **差一个数量级**。
- 含义: 冷门垂直真实交付天花板有限。到日线稳定需: 扩 10-20× sub 面 (广度),
  或**调整对 niche 的日线承诺** (承诺/定价按垂直热度分层, 非一律 pro=100/天)。
- 瓶颈在 **sub 面供给量**, 不在词表 (词表 2 轮即收敛)。

## 6. 卡点/异常
- 取货串行 + 匹配事件驱动 (~70s-2m22s 出波; 30min 滚动波窗口内依赖触发)。
- catalog B/C 词法噪声 (dogecoin 等混入); 无 dog 垂直 A 面 (历史全 SaaS)。
- 7/99 候选 [removed] 正文 + 同文跨 sub 重复 (去重残留)。
- 1 次客户端误传 subscription_id → 服务端正常返回校验错误 (3.5s, 非故障)。

## 7. 待决事项
1. doggrooming 纯噪声 → 移出 #367 清单 (agent 决策, SKILL 已教)。
2. **日线差距 → 业务层定夺**: 扩 sub 面广度 vs 按垂直热度调整承诺/定价分层。
