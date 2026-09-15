# 产品介绍缺失修复方案（2026-08-27）

> 状态：**待审批**——用户确认方向后实施
> 根因调查见下（三层实锤：清单/订阅/扩词全无产品描述）

## 1. 根因（调查实锤）

| 层 | 现状 | 证据 |
|---|---|---|
| Outreach 清单 | 列=产品/官网/创始人/邮箱/订阅状态/备注——**无产品介绍列** | product-list-outreach-20260823.md |
| product_subs | product（名）/product_en（空''）/sd_json（空''）——**无描述字段填充** | 实测 Nektr/Voris/Zyncli 全空 |
| products 表 | product_id/name/created_at——**无 description** | \d products |
| 扩词 | `llm_optimize_kw_subs(product)`——**仅产品名** | word_optimizer.py:107/153 |
| 打分 | batch_score 用 product + sd_json（空）上下文 | product_match.py:12/54-64 |

## 2. 影响链

```
无产品描述 → 扩词基于产品名硬猜 → 词表泛/杂
           → 候选帖杂（Crisp 2450 候选仅 12 strong）
           → batch_score 打分上下文不足
           → 邮件/敲门砖无从了解产品（Wisegrid 猜错——用户批评的根源）
```

## 3. 修复方案（三个动作）

### A. 清单加"产品介绍"列（数据源）
- 入清单时抓官网 tagline/description（复用 email_screen_cases 域名探测+抓取）
- 新字段：产品介绍（1 句官网定位）

### B. 订阅增强（vibe_subscribe）
- 支持可选参数 `product_desc`（如 "Crisp - AI customer support platform"）
- 或订阅后**自动抓官网简介**填入 product_en + sd_json（LLM 提取供需描述）
- 扩词/打分自动受益（有上下文）

### C. 存量回填（scripts/backfill_product_desc.py）
- 遍历 active 订阅（~107 个）→ 域名探测 → 抓官网 tagline → 填 product_en + sd_json
- 幂等（已填的跳过）；失败记录（域名未知的手工补）
- 回填后下轮 pipeline 扩词/打分即用新上下文

## 4. 实施选项

| 选项 | 范围 | 影响 |
|---|---|---|
| **全做（A+B+C）** | 清单列 + 订阅增强 + 存量回填 | 一次性根治——词表/打分/邮件素材全改善 |
| 最小集（C 存量回填） | 只回填现有订阅 sd_json | 词表/打分立即受益；新建订阅仍缺描述 |

## 5. 待确认
1. 全做 or 最小集？
2. product_desc 参数：手动传 or 自动抓官网（建议**自动抓**——清单产品大多有官网，减少人工）
3. 回填范围：营销池 98 + 竞品池 9 = 107 全回填？

## 实施记录（2026-08-27 批准全做）

```
✅ B1 vibe_subscribe 异步抓官网 (desc_fetch.py) — 订阅后自动填 product_en,
   不阻塞返回, 失败降级留空
✅ B2 扩词接收描述 — llm_optimize_kw_subs ctx 加 Product description
   (读 product_en/sd_json)
✅ C 存量回填 — backfill_product_desc.py: 已填 63 | 跳过 37 | 失败 19
   (119 active) → product_en 非空 100/119; Crisp 等已填
📌 失败 19 待人工补 (域名探测猜错: Marketing Max/Kommodo/Gymdesk 等)
📌 待部署: mcp_server.py/optimizer.py 生产生效需重启 v3-backend (请示中)
```

## 部署与补查（21:10）

```
✅ v3-backend + mcp-server 重启 (用户 review 授权) — B1/B2 生产生效
   (v3-scheduler 启动 + Uvicorn 8769 正常)
✅ _get_product_desc 支持 product_id 优先 (review 观察 1)
✅ TestimonialTo 补填 (官网确认: capture/measure/showcase customer love)
📌 product_en 非空 101/119
📌 待人工补 6 (不猜 — 刚学教训): Frictionless Guest / CDP Bluebot /
   Flower Wand / AudioToText.run / Perimetery PRO / Pizzaboxbanksiagrove
📌 sd_json 仍空 (review 观察 2 — 打分 supply_demand 上下文待 LLM 提取路,
   后续)
```

## 污染事故与修复（21:30）

```
❌ 发现: 41 个订阅的 product_en/sd_json 是字面 "''" (2 引号字符) —
   PG 迁移时空串被包成引号字符 → truthy → desc 回填"已填跳过"虚高
   (原统计 101/119 含 ~37 个垃圾值)
✅ 修复: 清理 41 个 (置空) → 重跑回填 (37 填/15 失败) →
   再补 sd_json (37 填/0 失败)
✅ 最终真实值: product_en 101 | sd_json 102 (排污染)
📌 教训: 迁移空串 → 字面 "''" 的 PG 坑 (统计/回填幂等判断需排除)
```
