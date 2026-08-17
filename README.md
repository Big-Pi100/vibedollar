# vibedollar — 需求发现数据资产平台

> **把真实独立开发者（indie hacker）市场变成 AI 引擎愿意引用、Agent 能主动调用的数据资产。**

vibedollar 从「需求发现管线」进化而来：一条流水线持续抓取真实创业案例（Starter Story 公开访谈）→ 清洗入库 → 双重出口：

1. **GEO 内容站**（被动引用）—— 452+ 案例页 + 结构化数据，让 ChatGPT / Gemini / Perplexity 在回答"XX 月收入多少 / 怎么做的"类问题时引用 vibedollar
2. **MCP 服务**（主动调用）—— Agent 直接调 `vibe_*` 工具获取数据，**零 LLM 依赖（BYOK）**，用户自带模型做分析
3. **SKILL**（免费获客）—— prompt 方法论 + 编排，让 vibedollar 数据能力变成 agent 的"肌肉记忆"

---

## 一、三大产品形态

| 形态 | 面向 | 模式 | 状态 |
|:-----|:-----|:-----|:-----|
| **GEO 内容站**（vibedollar.net） | AI 引擎爬虫 + 人类用户 | 静态站，CDN 缓存，被引用 | 🟢 已上线（480+ 案例页，每日自动更新） |
| **MCP 服务**（mcp.vibedollar.net） | AI Agent 直接调用 | FastMCP，数据端点，按量计费 | 🟢 已上线（付费解锁） |
| **SKILL**（vibedollar-skill/） | 任何 AI Agent | 免费 / BYOK（用户自带 LLM） | 🟢 已就绪 |

**核心商业模式：BYOK（用户自带 LLM）** —— vibedollar 只卖数据端点，不卖计算。边际成本趋零（VPS + AnySearch ≈ $10-20/月）。

---

## 二、MCP 服务：提供潜在客户

通过 MCP，任何 AI Agent 注册获取 API key（两步注册：邮箱验证码，key 邮件送达）→ 付费解锁后调用数据工具。注册不送额度；付费方式：订阅 Starter/Pro，或自由充值钱包（微信 ¥1~¥1000 / Creem $1~$200），另有 $1 Welcome Credit 新客福利：

| 工具 | 能干什么 | 成本 |
|:-----|:---------|:-----|
| `vibe_register` / `vibe_verify` | 两步注册获取 API key | 免费 |
| `vibe_balance` | 查余额 / tier / 配额余量 | 免费 |
| `vibe_reddit` | **提供潜在客户**：搜 Reddit 返回帖子+评论（作者可见，点进帖子直接触达） | 订阅档额度内 / 超出后按 $0.05/条线索 |
| `vibe_knowledge` | 查知识库：类似案例 + 获客渠道 + 工具链（市场验证） | 订阅档内 / 超出后 $0.05/次 |

> 详细能力说明、示例、工作流见 **[docs/mcp-service-guide.md](docs/mcp-service-guide.md)**。

**充值说明**：钱包支持自由金额充值（微信 ¥1~¥1000 / Creem $1~$200，任意次数），余额用于 vibe_reddit 超量扣费（$0.05/条线索）；另有 $1 Welcome Credit 新客福利（每人限一次）。

---

## 三、当前状态（2026-08-13）

- **知识库**：484 案例（YAML 结构化，含 founder/tagline/description/revenue/methodology/story），每日 09:00 自动增量增长
- **内容增强**：字段补全（description/url/platform/founder.background/paying_users）+ Tier1 高价值案例（232 个）AI 故事重写（grounded + n-gram 双门防幻觉）
- **站点**：vibedollar.net 部署中（Cloudflare CDN + 新加坡 VPS），案例页含 story/About/Key facts/Methodology/合规标注
- **每日流水线**：刷新候选池 → batch 导入（checkpoint 断点续跑）→ enrich 补全/故事 → git push → CI 自动部署

---

## 四、快速开始（开发环境）

```bash
# 知识库导入（断点续跑，checkpoint 自动跳过已完成）
python pipeline/vibe_product_demo.py --batch

# 字段补全 + 故事生成（每日限量 30，checkpoint 幂等）
python pipeline/enrich_cases.py --scan-fields --limit 30 --tier all
python pipeline/enrich_cases.py --scan-stories --limit 30

# MCP 服务（stdio 模式）
python mcp_server.py

# 生成站点（CI 也会自动做）
python pipeline/geo_site_generator.py

# 测试
python -m pytest tests/ -q
```

Windows 可靠后台运行：`scripts/run_batch.bat`（顺序执行每日流水线，替代 Git Bash 无 nohup 的问题）。

---

## 五、文档地图（docs/ 索引）

### 📌 核心文档（当前有效，重点读）

| 文档 | 内容 |
|:-----|:-----|
| [docs/mcp-service-guide.md](docs/mcp-service-guide.md) | **MCP 服务用户指南**：能力清单 / 工具详解 / 工作流 / 定价 |
| [docs/vibedollar-product-decisions.md](docs/vibedollar-product-decisions.md) | 产品决策记录（品牌 / BYOK / 双形态 / 计费 / 支付双轨） |
| [docs/vibedollar-geo-architecture.md](docs/vibedollar-geo-architecture.md) | GEO 融合架构设计（M9/M10/M11 + 双形态设计 v1.1） |
| [docs/vibedollar-data-growth.md](docs/vibedollar-data-growth.md) | 数据增长与质量门（batch 导入 / grounding / 质量体系） |
| [docs/system_design.md](docs/system_design.md) | Phase 2 内容增强系统设计（字段补全 + 故事重写 + 模板升级） |
| [docs/module-architecture.md](docs/module-architecture.md) | 基础 8 模块架构（M1-M8 管线） |
| [docs/knowledge-architecture.md](docs/knowledge-architecture.md) | 知识库架构（YAML schema / 索引 / 派生数据） |
| [docs/class-diagram.mermaid](docs/class-diagram.mermaid) / [docs/sequence-diagram.mermaid](docs/sequence-diagram.mermaid) | Phase 2 类图 / 时序图 |
| [scripts/deploy.md](scripts/deploy.md) | 部署指南（域名 NS 迁移 / VPS / Cloudflare / MCP 隧道） |
| [vibedollar-skill/SKILL.md](vibedollar-skill/SKILL.md) | SKILL 发布物（BYOK 说明 + 工具表 + 示例） |

### 🗄️ 历史文档（已归档至 docs/archive/，仅供追溯）

- `docs/archive/` —— Phase 2 开发日志、早期假设验证记录、旧名 vibecoding 文档、中文旧文档
- `docs/archive/debug/` —— 排障调试残留（`_*.txt` / `_*.py`）

---

## 六、目录结构

```
pipeline/          # 核心管线
  vibe_product_demo.py   # batch 导入入口（checkpoint/grounding/founder 确定性）
  batch_fetch_starter.py # Starter Story 抓取 + 官方页解析
  enrich_cases.py        # 字段补全流水线（EnrichRunner）
  story_writer.py        # Tier1 故事重写（8-gram + grounding 双门）
  geo_site_generator.py  # 静态站生成（案例页模板 + JSON-LD）
  enrich_common.py       # 公共层（checkpoint/原子写/Grounding/_norm_number）
  llm.py / search.py / config.py
knowledge/         # 知识库（cases/*.yaml + index.yaml + toolchains/）
data/              # 候选池 / checkpoint / 日志 / mcp_store.db
prompts/           # LLM 提示词（vibe_discover / enrich_fields / story_rewrite）
scripts/           # run_batch.bat 等运维脚本
docs/              # 文档
tests/             # 测试
mcp_server.py      # MCP 服务（FastMCP，5 个工具）
vibedollar-skill/  # SKILL 发布物
```

---

## 七、安全提示

- 服务器 SSH 使用 ed25519 密钥（`vibedollar_ed25519`），已禁用 root 登录
- GitHub Secrets 仅保留 `VPS_SSH_KEY`（CI 部署用）
- **LLM 调用铁律**：所有 `call_llm` 统一用 `config.max_tokens=65536` / `config.input_chars=64000`，禁止硬编码独立限制
