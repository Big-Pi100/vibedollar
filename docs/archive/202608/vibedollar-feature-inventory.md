# vibedollar 项目功能全景盘点（2026-08-14）

> 依据：docs/ 23 份历史文档 + 实际代码（pipeline/modules 8 模块 + mcp_server + server + 生产 DB）。
> 用途：回顾项目已实现/规划的功能全貌。

---

## 一、产品形态（双轨制）

| 形态 | 用途 | 状态 |
|------|------|------|
| **SKILL（免费）** | 教 agent 用 vibedollar 能力，prompt 方法论，LLM 用用户自己的 key | ✅ publish/vibedollar-skill（公开仓库）|
| **MCP（收费，VPS 托管）** | mcp.vibedollar.net，5 个工具 | ✅ 生产运行 |

## 二、MCP 工具（当前 5 个，v2.3 合并后）

| 工具 | 功能 | 计费 |
|------|------|------|
| `vibe_register` / `vibe_verify` | 两步注册（邮箱验证码 → api_key）| 免费 |
| `vibe_balance` | 查余额/tier/配额 | 免费 |
| `vibe_knowledge` | **知识库查询 + 搜索兜底**（product_type / min_revenue 双参数，多字段匹配，弱命中自动 AnySearch）| 订阅档 / 超量 $0.05/次 |
| `vibe_reddit` | **找到潜在客户**：产品描述→关键词→搜 Reddit 帖子+评论（评论作者可触达）+ 相关性标注 + 需求论证报告 | 800/3000 线索/月，超量 $0.05/条 |

## 三、M1-M8 分析管线（server.py 全链路，均可单模块调用）

| 模块 | 功能 | 说明 |
|------|------|------|
| **M1 RedditCollector** | 搜 Reddit 拿帖子+评论 | 数据源 |
| **M2 KeywordExpander** | 产品描述 → 需求关键词扩展 | 保密环节（LLM）|
| **M3 NeedInverter** | 产品描述 → 根需求分析 | |
| **M4 BenchmarkAnalyzer** | need clue → 竞争格局 | |
| **M5 SolutionGenerator** | need + benchmark → 方案方向 | |
| **M6 GrillValidator** | 方案 → 验证卡片 | |
| **M7 KnowledgeService** | 知识库查询（vibe_knowledge 后端）| |
| **M8 CaseDiscoverer** | 候选池案例发现（已并入 M7）| |

端点：`POST /api/modules/M1-M8`、`POST /api/pipeline`（全链路）、`/api/health`

## 四、GEO 内容站（vibedollar.net）

| 功能 | 说明 |
|------|------|
| 案例页（487 个）| llms.txt / sitemap.xml / JSON-LD Schema / robots.txt |
| 页面类型 | pricing / account / privacy / cases / channels / tools |
| 生成管线 | geo_site_generator.py（CI 自动部署）|
| **M9 GeoContentGenerator** | GEO 内容工厂（规划）|
| **M10 GeoSchemaPublisher** | Schema 发布层（规划）|
| **M11 GeoTracking** | GEO 追踪反馈闭环（规划）|

## 五、知识库管线（每日流水线）

| 环节 | 工具 | 状态 |
|------|------|------|
| 抓取 | batch_fetch_starter.py（Starter Story sitemap 487）| ✅（已适配新版页面）|
| 入库 | vibe_product_demo.py --batch（checkpoint 断点续跑）| ✅ 每日运行 |
| 补全 | enrich_cases.py（LLM 字段补全 + 故事重写 + grounding 校验）| ✅ 每日运行 |
| category | backfill_categories.py（12 类规则）| ✅ 已回填 482/483 |
| tagline | fix_taglines.py / fix_bad_taglines.py（错位修复）| ✅ 已修复 255 个 |

## 六、支付体系（双轨 + 钱包）

| 渠道 | 状态 | 说明 |
|------|------|------|
| **微信支付** | ✅ 已上线 | Native 扫码，公钥模式，internal_api（127.0.0.1:8780）|
| **Creem.io** | ✅ 已上线 | 海外订阅，provider='creem' |
| **Lemon Squeezy** | ⏸ 未上线（被 Creem 取代）| 设计文档保留 |
| **自由充值** | ✅ 已上线 | 微信 ¥1-1000 / Creem $1-200 |
| **Welcome Credit** | ✅ 已上线 | $1 新客福利（每人一次）|

DB 表：api_keys / usage_log / subscriptions / email_verifications / credit_logs

## 七、定价（v1.6 纯付费落地）

| 档位 | 价格 | 配额 |
|------|------|------|
| Free（占位）| $0 | 0 配额（未订阅/未充值状态）|
| Starter | $39/mo | knowledge 不限 + reddit 500 线索 |
| Pro | $49/mo | knowledge 不限 + reddit 3000 线索 |
| 超量 | — | reddit $0.05/条线索、knowledge $0.05/次（钱包扣）|

## 八、安全与合规

- API key Header 鉴权（不裸奔）
- 方法论保密（docstring 无内部词汇）
- grounding 校验（官方页 > 搜索 > 候选池，≥2 来源 verified）
- Cloudflare 隧道（VPS 不暴露公网端口）
- 数据来源标注（Starter Story）

## 九、已关闭/合并项

- ~~vibe_cases~~ → 并入 vibe_knowledge（v2.3）
- ~~vibe_keywords / vibe_content~~ → 早期规划未实现
- ~~Lemon Squeezy~~ → 被 Creem 取代

---

## 待办/可探索方向（文档中提及未落地）

1. **M9-M11**（GEO 内容工厂/Schema 发布/追踪）——架构已设计未实现
2. **限速中间件**（rate_limit_rpm 配置预留未接入）
3. **年付 8 折**（订阅升级时启用）
4. **vibedollar.cn 中文站**（Phase 3+）
5. **M4-M6 的 SKILL 侧编排**（server.py 有，SKILL 未暴露）
