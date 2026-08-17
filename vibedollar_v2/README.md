# vibedollar v2

> 定位：**输入产品 → 输出客户**。v2 是从 v1 重构拆分出的核心闭环项目。
> 方案文档：`docs/vibedollar-产品重构方案-v1.md`（v1.10 定稿，10 轮 review 清零）

## 核心闭环

```
扩词 (M3) + 扩 sub (M-sub) → 多源搜索 → 线索评估 (LLM打分) → 输出客户
        ↑__________________ 优化反馈 (词+sub 返回率) __________________|
```

## 双模式（v2.2 起）

| 模式 | 工具 | 特点 | 配额 |
|------|------|------|------|
| **实时检索** | `vibe_reddit` | 单次查询，40-50s 出结果 | 按次交付扣月配额 |
| **订阅监控** | `vibe_subscribe` + `vibe_leads` | 订阅 product，后台每天搜索，线索积累 lead_pool，`vibe_leads` 秒回 | 领取时扣月配额（共用） |

订阅模式核心价值：**用户只给 product，关键词/sub 全内部管理**（方法论保密）；后台有时间重试失败源、轮换扩词角度，源波动不打扰用户。

```
vibe_subscribe(product) → 后台管线 (每天一次, 90s搜索+重试+40条打分)
    → lead_pool 积累 (score≥20 入池)
vibe_list_subs() 查看状态 → vibe_leads(sub_id) 领取 (new→delivered, 扣配额)
```

## 架构

```
vibedollar_v2/
  mcp_server.py            # MCP 服务: register/verify/balance/vibe_reddit/
                           #   vibe_mark_leads/vibe_get_delivered/vibe_delivered/
                           #   vibe_subscribe/vibe_leads/vibe_list_subs/vibe_unsubscribe
  sub_backend.py           # 订阅后台管线引擎: 定时遍历 active 订阅 →
                           #   M3→M-sub→多源搜索(可重试)→LLM打分→lead_pool
  pipeline/
    modules/
      hypothesis_generator.py  # M3: 产品 → 假设角度 → 10 词 (支持 A/B 版本: product_why.md / product_why_v2.md)
      sub_expander.py          # M-sub: 产品 → 10 个"小而相关" subreddit (带体量)
      reddit_collector.py      # 多源合并 + 排除前移 (B2)
    providers/
      prowlo_provider.py       # MCP social_search (主力候选)
      anysearch_provider.py    # 精确关键词
      arctic_shift_provider.py # 拉帖+本地过滤 (补充, 422 绕过)
      kevsosmooth_provider.py  # Kevsosmooth arctic-shift-mcp (422 重试带退避)
    monitor.py                 # 阶段 2: keyword_monitor + sub_monitor 池 (沉淀/淘汰/池满挤出 C5)
    distill.py                 # 阶段 3: eval_pool → 规则蒸馏候选 (P3, 人工审阅 tools/distill.py)
    llm_scorer.py              # LLM 批打分 (动态条数 ≤20)
    signal_lexicon.py          # 规则词库兜底
```

## 数据表

```
api_keys / verification_codes / delivered_log   — 计费 (v1 移植)
product_subs  — 用户订阅的 product (api_key, product, status, last_run_at, total_leads)
lead_pool     — 订阅线索池 (sub_id, url 去重, status: new→delivered)
kw_feedback / sub_feedback  — 扩词优化反馈 (含 A/B 版本标记 angle)
keyword_monitor / sub_monitor  — 阶段 2: 高返回率词/sub 沉淀池
distilled_rules  — 阶段 3: 规则蒸馏候选 (pending/accepted/rejected)
source_health / source_circuit / eval_pool  — 源健康 + 熔断 + 训练池
```

## 阶段 2/3 优化闭环（2026-08-17 落地）

```
每次订阅管线跑完:
  [2.5] 词/sub 返回率反馈 (kw_feedback/sub_feedback, 含 A:/B: 版本标记)
  [5]   monitor 优化: decide_kw/sub → 高返回率词沉淀入池 → 低价值挤出 (C5)
  每小时循环顺带:
    源健康告警 (check_alerts: degraded/熔断 → 日志+邮件)
    规则蒸馏 (distill: eval_pool 正例 → n-gram 高频候选)

A/B 测试: M3 提示词双版本 (A=痛点溯源 / B=用户原话引用)
  - 实时模式: product 稳定哈希分流 | 订阅模式: sub_id 奇偶分流
  - 查看: tools/optimize.py (词/sub 决策 + monitor 池状态 + A/B 返回率对比)
```

## 订阅模式实现要点

- **后台频率**：`SUB_RUN_INTERVAL = 20h`（≈每天一次），每小时检查一次
- **后台预算**：搜索 90s（vs 实时 40s）+ 打分 120s（vs 60s）+ 打分截断 40 条（vs 30）
- **失败源重试**：候选 <5 时重试失败源一次（实时模式不重试）
- **配额**：`vibe_leads` 领取时 new→delivered 并写 delivered_log（与 vibe_reddit 共用月配额）
- **订阅上限**：free 1 / starter 5 / pro 20
- **触发**：subscribe 时立即后台搜索一次（非阻塞），之后每日定时

## 保密红线

- **私有**（不进公开仓库）：M3/M-sub 提示词、sub 池、monitor 配置、provider key
- 公开仓库只留：工具表、定价、流程、产品描述
- 对外定位：**服务端打分**——"vibedollar 帮你找到正在等你的客户（含相关性/需求分析）"
- 订阅模式对外只讲：用户订阅 product → 系统持续监控 → 线索积累 → 随时查看

## 状态

- [x] 方案定稿 (v1.10)
- [x] 候选量修复（锚点并发/limit 50/stop words 精简/wait_sec）
- [x] 打分预算截断（>30 条启发式截断）
- [x] 订阅模式 v2.2（后台管线 + lead_pool + 4 工具，E2E 通过）
- [x] **阶段 2 扩词优化 loop（2026-08-17）**: monitor 池 + 反馈闭环 + M3 A/B 测试
- [x] **阶段 3 质量与规模化（2026-08-17）**: 规则蒸馏 (P3) + 源健康告警
- [x] **部署生产 (2026-08-17)**: 替换 v1 接管 mcp.vibedollar.net, VIBEDOLLAR_DB 共用生产 DB, 老用户兼容验证通过; 阶段 2/3/A-B 全量上线验证通过 (sub=2 B版13条 + sub=3 A版7条, 蒸馏3轮+48候选, 三方 md5 一致)
- [x] **vibe_knowledge 已独立**（方案既定，非待办）：`vibedollar_knowledge/` 独立项目（484 案例 + 查询服务 + 案例发现，2026-08-16 拆出，见 `vibedollar_knowledge/README.md`）——主项目不包含，符合重构方案 v1 L95/L124/L368
- [ ] 付费冗余（备案，暂不实施）
