# vibedollar LLM 成本优化方案（2026-08-28）

> 状态：**已落地（缓存优化）+ 巡检观察中**
> 背景：DeepSeek 按量成本 ¥85.98/日（15,308 调用/日，08-27）≈ ¥2,580/月——
> 用户要求调查成本优化（code plan / 免费模型 / 国产厂商）。

---

## 一、成本现状（优化前）

```
LLM 日成本 ¥85.98 = 输入 ¥31.04（16.0M tokens）+ 输出 ¥54.94（9.46M tokens）
调用结构: 打分(score:*) 为主力（~85% 调用量）+ 扩词/初始化/供需/翻译
特征: 30min 一轮 pipeline, 319 次/轮 — 高频低单次, 输入含大量固定上下文
```

## 二、调查结论（三个方向）

### 1. Code Plan 订阅 —— ❌ 不适用
| Plan | 价格 | API 额度 |
|---|---|---|
| Claude Pro/Max 5x/20x | $20-200/月 | ❌ 无（API 独立按量） |
| GitHub Copilot Pro/Pro+/Max | $10-100/月 | ❌ 无（AI Credits 仅 Copilot 生态） |
| ChatGPT Plus/Pro | $20-200/月 | ❌ 无 |
| Gemini AI Pro/Ultra | $20-200/月 | ❌ 无（"paying for AI Pro does not give you API credits"） |

**共性**：大厂消费订阅（人机对话/IDE）与开发者 API 完全分离——订阅不产生 API 额度。vibedollar 是服务端 API 调用，**code plan 走不通**。

### 2. Agnes-2.5-Flash —— ⚠️ 部分可用（限流）
- 不限期免费 + OpenAI 兼容（Base URL: apihub.agnes-ai.com/cn）+ 128K 上下文
- **20 次/分钟限流** → 主流水线（60/min）不能承载
- 可用作：低频任务（扩词/初始化/供需）或 DeepSeek 429 降级兜底层

### 3. 国产厂商 API —— ✅ DeepSeek 已是最优之一
2026-08 报价（¥/百万 token）：

| 模型 | 输入 | 输出 | 缓存命中输入 | 备注 |
|---|---|---|---|---|
| **DeepSeek V4-Flash（现用）** | **¥1** | **¥2** | **¥0.02** | 高峰 2 倍 / 低谷半价 |
| 豆包 Seed 2.0 Lite | ¥0.6 | ¥3.6 | — | 输入最低 |
| 零一 Yi-Lightning | ¥0.99 | ¥0.99 | — | 输出同价 |
| 腾讯混元 T1 | ¥1 | ¥4 | — | 旗舰最低 |
| Qwen3.7-Plus(8折) | ¥1.6 | ¥6.4 | — | 阿里生态 |
| 智谱 GLM-4.6-Flash | 免费 | 免费 | — | 免费 Flash |
| 腾讯 Hunyuan-Lite / 百度 ERNIE Lite | 免费 | 免费 | — | 免费 Flash |

## 三、核心方案：DeepSeek Context Caching（已落地）

### 机制（官方文档确认）
- **默认对所有用户开启**（无需改代码/加参数）
- 自动检测公共前缀 → 命中后输入按 **¥0.02/1M（vs ¥1——50 倍便宜）**
- 5 分钟 TTL；前缀完整匹配才命中；>1024 token 才激活
- 设计原则：**静态内容（system/产品上下文）放消息数组开头，变量放结尾**

### vibedollar 为什么没吃到（优化前）
```
call_llm 结构: messages = [system=任务模板(固定), user=产品+供需+帖子(混合)]
→ 模板可能 <1024 token（缓存不激活）
→ 产品/供需固定内容在 user 端与帖子混合 → 前缀不固定 → 0 命中
→ 输入按全价（实测 ¥31/16M = ¥1.94/1M ≈ 全价，缓存 0 命中）
```

### 优化落地（llm_scorer.py）
```python
# 改前: user = "product: X\n供需...\npost: {帖子}"（前缀不固定）
# 改后: system = 任务模板 + "[产品与供需背景] product: X ..."（固定前缀）
#       user   = "post: {帖子}" + comments（变量）
```
**实测命中 92%**（同前缀 1408/1531 token 跨请求命中）——打分输入 ~90% 为固定前缀。

### 收益估算
| 项 | 优化前 | 优化后 |
|---|---|---|
| 打分输入成本 | ¥31/日（全价） | ~¥3（92% 命中） |
| 日总成本 | ¥85.98 | **~¥60（省 ~30%）** |
| 叠加低谷调度（半价，后续） | — | ~¥40（省 55%） |

## 四、巡检观察指标（已落地）

ops_check cost 段新增：
```
cache_hit_tokens / cache_miss_tokens   # 今日缓存命中/未命中
cache_hit_rate                          # 命中率 %（预期 ≥80%）
yuan_real                               # 实际成本 = miss×¥1 + hit×¥0.02 + completion×¥5.81
                                        # （vs yuan 旧口径全价——差值 = 降本额）
```
- llm_usage 表加 cache_hit_tokens/cache_miss_tokens 列（PG ALTER）
- 数据源：DeepSeek usage.prompt_cache_hit_tokens / prompt_cache_miss_tokens

## 五、后续可选优化（未实施）

| 项 | 内容 | 收益 | 优先级 |
|---|---|---|---|
| 低谷调度 | 打分任务挪低谷时段（夜间半价） | 输出成本 -50% | 中（需改调度） |
| 免费 Flash 降级层 | 智谱 GLM-4.6-Flash / Hunyuan-Lite 做 DeepSeek 429 兜底 | 零成本兜底 | 低（能力验证后） |
| 豆包 Lite | 输入 ¥0.6（比 DeepSeek 便宜 40%）——仅输出需求小时 | 输入 -40% | 低（输出价高） |

## 六、相关文档

- `docs/code-plan-cost-optimization-20260828.md`（调查详表）
- `docs/agnes-25-flash-evaluation-20260828.md`（Agnes 评估）

## 七、结论

**不换供应商**——DeepSeek ¥1/2 + 自动缓存 ¥0.02 已是国产最优按量组合；
**零依赖降本 = prompt 结构优化**（固定内容拼 system 前缀）——命中 92%、
输入成本降 ~90%、总成本省 ~30%；**巡检已可观察实际降本**（cache_hit_rate/yuan_real）。
