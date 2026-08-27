# Code Plan 成本优化调查（2026-08-28）

> 背景: 用户希望找"订阅制 code plan"降低 vibedollar LLM 成本（现
> DeepSeek 按量 ¥85.98/日 ≈ ¥2,580/月）。调查各厂商 plan 是否含
> 可嵌入第三方服务的 API 额度。

## 1. 核心结论：**code plan 订阅全部不含 API 额度——不适用于 vibedollar**

| 厂商 Plan | 价格 | 含什么 | API 额度 |
|---|---|---|---|
| Claude Pro/Max 5x/20x | $20/100/200 | claude.ai 对话 + Claude Code | **❌ 无**（API 独立按量 $3-25/M） |
| GitHub Copilot Pro/Pro+/Max | $10/39/100 | IDE + Copilot CLI（GitHub 生态） | **❌ 无**（AI Credits 仅 Copilot 生态内，1 credit=$0.01） |
| ChatGPT Plus/Pro | $20/200 | ChatGPT 对话 + Codex | **❌ 无**（API 独立按量） |
| Gemini AI Pro/Ultra | $19.99/99.99/199.99 | Gemini app + 存储 + credits | **❌ 无**（"paying for AI Pro does not give you API credits"——消费订阅≠API） |
| Agnes-2.5-Flash | $0 | API 免费 | ⚠️ 有（但 20 次/min 限流——上轮已评估） |

**共性**：大厂把"消费订阅"（人机对话/IDE）与"开发者 API"（程序化调用）**完全分离**——
订阅不产生 API 额度。vibedollar 是服务端 API 调用（15K 次/日），**code plan 订阅路线走不通**。

## 2. 真正的成本优化方向（替代订阅）

### A. 换更便宜的 API 供应商
| 模型 | Input/1M | Output/1M | 对比 DeepSeek（推算 ¥1.94/¥5.8） |
|---|---|---|---|
| **Gemini 2.5 Flash-Lite** | **$0.10** | **$0.40** | **便宜 ~3-5 倍** |
| Gemini 3.6/3.7 Flash | $0.75 | $3.75 | 略贵 |
| Gemini 3 Flash | $0.50 | $3.00 | 相近 |
| DeepSeek v4-flash（现用） | ~¥1.94 | ~¥5.8 | 基准 |
| Anthropic Haiku 4.5 | $1 | $5 | 贵 |
- Gemini API 还有 **Batch 模式 50% off** + **context caching（缓存读 $0.075-0.15/1M——~90% off）**
- vibedollar 打分 prompt 复用（产品上下文 + 供需恒值——**同一 prompt 跨请求高度重复**）→ **Gemini context caching 收益巨大**

### B. 用量优化（不换供应商）
- **DeepSeek context caching**：vibedollar 打分 prompt 含固定产品上下文（product_en + sd_json）——
  若 DeepSeek 支持缓存（或启用），重复输入成本 ~90% off
- **Batch 化**：非实时任务（候选积累）走 batch API（50% off）——30min 节奏天然可 batch

### C. 免费/折扣层（组合）
- Agnes 免费层做**降级兜底**（DeepSeek 429 时）
- 第三方聚合（OpenRouter/类似）拿折扣价（Claude Opus ~30% off 等）——但模型质量/稳定性需评估

## 3. 量化对比（vibedollar 实际量：16M prompt + 9.46M completion/日）

| 方案 | 估算日成本 | 月成本 | 降幅 |
|---|---|---|---|
| DeepSeek 现用 | ¥85.98 | ~¥2,580 | 基准 |
| **换 Gemini Flash-Lite + caching** | **~¥15-25** | **~¥450-750** | **~70%** |
| DeepSeek + batch + caching | ~¥40-50 | ~¥1,200-1,500 | ~45% |
| 组合（Gemini 主 + Agnes 降级） | ~¥15-25 | ~¥450-750 | ~70% |

## 4. 建议

1. **放弃 code plan 订阅路线**（无 API 额度——Claude/Copilot/Gemini/ChatGPT 全确认）
2. **优先验证 Gemini API 适配**（Flash-Lite 便宜 3-5 倍 + context caching）：
   - 注册 Gemini API key → 跑 3 个 vibedollar 真实任务（打分/扩词/供需）对比 JSON 质量
   - 验证 context caching 收益（打分 prompt 复用）
3. 若 Gemini 质量通过 → call_llm 加供应商抽象（DeepSeek/Gemini 可切换）+ caching/batch

## 5. 待确认
- Gemini 注册需要 Google 账号（**用户无 Google 账号——已知约束**）——需替代路径
  （或换其他便宜 API：国产便宜模型？SiliconFlow/阿里等按量价？）
- 或先做 **B 方案（DeepSeek 用量优化）**——不依赖新供应商
