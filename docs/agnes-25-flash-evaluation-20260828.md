# Agnes-2.5-Flash vs DeepSeek v4-flash 评估报告（2026-08-28）

> 背景: 用户发现 agnes-ai.com 活动免费——评估 agnes-25-flash 能力与
> deepseek-v4-flash 对比, 若合适用于 vibedollar 以降成本。

## 1. Agnes-2.5-Flash 概况（2026-08 信息）

| 项 | 值 |
|---|---|
| 厂商 | Agnes AI（新加坡 / Sapiens AI），2026-07-13 发布 |
| 定位 | 文本/编码/Agent 模型（Coding + 智能体工作流优化） |
| **定价** | **不限期免费**（"indefinite free access"——API 无 Token 计费、无订阅、无信用卡） |
| 限流 | 免费用户 **20 次/分钟**（个人开发者够用） |
| 上下文 | 128K tokens（部分来源称 100 万——Flash 以 128K 为准） |
| 响应 | ~0.4s（国内节点 apihub.agnes-ai.cn；国际 apihub.agnes-ai.com 可能被墙） |
| API | **OpenAI 兼容**（Base URL + Bearer Key + 模型名三处改即可迁移） |
| 能力 | SWE-bench Verified 75.6（编码）；Bug 定位/跨文件重构/Agent 任务 |
| 姊妹模型 | Agnes-2.5-Pro（收费，输入 $0.45/M tokens）；Image 2.1 Flash（免费 4000 图/日）；Video V2.0（免费 500s/日） |

## 2. 与 DeepSeek v4-flash 对比

| 维度 | DeepSeek v4-flash（现用） | Agnes 2.5 Flash（候选） |
|---|---|---|
| **成本** | ¥85.98/日（15,308 调用，08-27） | **¥0**（免费） |
| 限流 | 无固定限制（偶发 429/connection pool） | **20 次/分钟**（硬约束） |
| 上下文 | 65536（config.max_tokens） | 128K+ |
| 响应 | 正常（短超时 12s 路径） | 0.4s（国内节点快） |
| 任务适配 | 抽取/分类/打分/扩词（已验证 15K 次/日） | 编码/Agent 优化——抽取分类应够用 |
| 迁移成本 | — | OpenAI 兼容——改 base_url+key+model 即可 |
| 风险 | 成本持续（¥86/日） | 免费但**新供应商稳定性/长期免费承诺未知** |

## 3. vibedollar 适配性判断（关键：限流）

### 主流水线（打分/匹配）——**不能切**
```
实际节奏: 319 次/轮（30min 一轮, 5min 内打完）≈ 1 次/秒 ≈ 60 次/min
→ 远超 Agnes 20 次/min 免费限流 → 撞限流 → 流水线瘫痪
```
打分/匹配路径保持 DeepSeek。

### 可切场景（低频任务——每天几十次）✅
| 场景 | 频率 | 切换收益 |
|---|---|---|
| 扩词优化（optimize_product） | ~69 次/日 | 省 DeepSeek 调用 |
| 词表初始化（word_initializer） | 少量 | 省 |
| desc 供需生成（_gen_sd_json） | 少量 | 省 |
| 关键词翻译（translate_product） | 低频 | 省 |

### 或: 免费降级层（推荐）
```
DeepSeek 主（429/过载时）→ 降级到 Agnes 免费层（兜底不中断, 零成本）
```
——guard/打分过载时有免费兜底，且不影响正常路径。

## 4. 建议（待用户定）

1. **注册 Agnes 拿 API Key**（需用户操作——agnes-ai.com 控制台）
2. **实测对比**: 同 prompt 同输入跑 3 个 vibedollar 真实任务
   （打分抽取 / 扩词生成 / desc 供需）——验证 JSON 输出质量/格式
3. 实测通过 → 方案:
   - A. 低频任务切 Agnes（省 ~10-15% DeepSeek 成本）
   - B. DeepSeek 429 降级到 Agnes（免费兜底层——**推荐**）
   - C. 全量切（不推荐——限流打不死流水线）

## 5. 结论

Agnes-2.5-Flash **免费 + OpenAI 兼容 + 能力足够（编码/Agent 定位, 抽取分类应胜任）**——
但 **20 次/min 限流决定它只能做低频任务或降级兜底, 不能承载主打分流水线**。
推荐路径: 注册实测 → B 方案（429 降级免费层）→ 可省大部分 429 重试成本 + 白拿降级兜底。
