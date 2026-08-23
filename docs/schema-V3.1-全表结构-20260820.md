# vibedollar V3.1 数据库 Schema 文档（全表结构）

> **版本**: V3.1 / 2026-08-20（抽取自生产 mcp_store.db，42 表真实结构）
> **DB**: SQLite（WAL 模式, /opt/vibedollar/data/mcp_store.db）
> **配套**: v3.1-product-design.md

---

## 表分组总览

| 分组 | 表 | 来源/活跃度 |
|------|-----|------------|
| 账户/计费 | api_keys | **v1+v3 共用**（老用户 key 不丢）|
| | verification_codes | v3 活动（v2 注册验证）|
| | subscriptions, credit_logs, usage_log, email_verifications | **v1 遗留**（支付/计费兼容，V3 不写）|
| 订阅/产品 | products, product_subs, product_keywords | v3 活动 |
| 候选/交付 | lead_pool, scored_posts, delivered_log, scoring_feedback, feedback_trust | v3 活动 |
| 数据仓库 | post_store, post_store_fts(5 影子表), word_queue, search_cache | v3 活动 |
| 表现反馈 | kw_feedback, kw_backup, sub_feedback, sub_monitor | v3 活动 |
| | expansion_feedback, keyword_monitor | **v1/v2 遗留**（被 kw_feedback+word_queue 取代，无 v3 写入方）|
| 管线状态 | sub_pull_state, source_circuit, source_health | v3 活动 |
| | job_queue | **v2 遗留**（V3_SWITCH 停用 sub_backend）|
| 优化审计 | optimize_log, sub_optimize_log, run_log, llm_usage, supply_demand_cache | v3 活动 |
| | recall_trace, eval_pool, distilled_rules | **v1/v2 遗留**（离线评估/蒸馏）|
| 系统 | sqlite_sequence | 系统 |

> **双 mcp_server 并存（2026-08-20 Review 明确）**：根 `mcp_server.py`（v1 计费：subscriptions/credit_logs/usage_log/email_verifications/eval_pool/expansion_feedback/recall_trace）+ `vibedollar_v2/mcp_server.py`（v3 业务：product_subs/scoring_feedback/lead_pool/verification_codes），共用 mcp_store.db。生产由 V3_SWITCH=1 走 v2 入口；v1 表保留兼容老数据。

---

## 一、账户 / 计费

### api_keys — 用户账户
| 字段 | 类型 | 说明 |
|------|------|------|
| api_key | TEXT PK | 主键（vibedollar_ 前缀）|
| email | TEXT | 注册邮箱 |
| credit_usd | REAL | 钱包余额（美元, 超额扣费扣减）|
| created_at | TEXT | 注册时间 |
| status | TEXT | active 等 |
| tier | TEXT | free / starter / pro |
| last_active_at | TEXT | 最近活跃（承诺检查防污染）|
| notify_leads | INTEGER | 邮件提醒开关（1 开 / 0 关, 默认 1, 2026-08-20）|

### subscriptions — 订阅档位（支付）【v1 遗留】
> 根 mcp_server.py（v1 计费）建表；V3 计费按档位走 TIER_LIMITS，此表仅兼容历史支付数据。
| 字段 | 说明 |
|------|------|
| api_key | 用户 |
| tier | starter/pro |
| status | active/cancelled |
| provider / provider_sub_id | 支付渠道（Creem 等）+ 订阅 ID |
| current_period_start/end | 计费周期 |
| plan_price_usd | 价格 |

### credit_logs — 充值流水 【v1 遗留】
> internal_api.py（v1 支付）建表；V3 钱包余额读 api_keys.credit_usd。
| 字段 | 说明 |
|------|------|
| api_key, amount_usd, provider, provider_sub_id | 充值记录 |
| credit_type | 类型 |
| ts | 时间 |

### usage_log — 工具计费流水 【v1 遗留】
> V3 计费改配额制（delivered_log 计数），此表不再写入。
| 字段 | 说明 |
|------|------|
| api_key, tool, cost_usd, leads_used, ts | 按工具计费记录 |

### verification_codes / email_verifications — 注册验证
| 字段 | 说明 |
|------|------|
| email, code, verified, attempts/fail_count, locked_until, created_at | 邮箱验证码 |

## 二、订阅 / 产品

### products — 产品实体（去重）
| 字段 | 说明 |
|------|------|
| product_id | 主键 |
| name | 产品描述 |
| created_at | 创建时间 |

### product_subs — 订阅（用户 × 产品）
| 字段 | 说明 |
|------|------|
| id | 订阅 ID（对外 subscription_id）|
| api_key | 用户 |
| product | 产品描述 |
| status | active / cancelled（cancelled 保留候选可领）|
| last_run_at | 管线最后运行（每轮回写）|
| last_run_n / total_leads | 运行统计 |
| sd_json | 供需结构（评分上下文恒值）|
| product_id | 关联 products |
| product_en | 产品英文描述（评分上下文）|

### product_subs — 订阅
- enable_competitor_kw INTEGER DEFAULT 1  # 竞品词开关 (2026-08-22)
- track_type TEXT DEFAULT 'outreach'  # 双轨: seo(热门→SEO 内容) / outreach(冷门→获客邮件) (2026-08-23)

### product_keywords — 专属词表（产品词库）
- kw_type TEXT DEFAULT 'tail'  # tail长尾/competitor竞品 (2026-08-22)
| 字段 | 说明 |
|------|------|
| product_id, kw | 复合主键 |
| status | active / removed |
| created_at, removed_at | 生命周期 |

## 三、候选 / 交付（v3.1 核心）

### lead_pool — 候选池 + 状态机
- kw_type TEXT DEFAULT 'tail'  # tail/competitor/comment 来源标注 (2026-08-22)
| 字段 | 说明 |
|------|------|
| id | 候选 ID（评分回传用）|
| sub_id, api_key | 归属订阅/用户 |
| url, title, subreddit | 线索内容（url 触达入口）|
| score, reason, intent | 系统预评分（参考）+ 理由 |
| **status** | **new(池中) / sent(已发未评,锁批) / delivered(通过计费) / rejected(不相关回灌) / expired(超7天)** |
| kw | 来源词（回灌关联）|
| sent_at | 发出时间（闸门/过期判定）|
| delivered_at | 处理时间 |
| UNIQUE(sub_id, url) | 订阅级去重 |

### scored_posts — 已评分排除（打分去重）
| 字段 | 说明 |
|------|------|
| sub_id, url | 复合唯一 |
| score, scored_at | 评分记录 |
> 用途: match_posts 排除已评分候选（含弱帖），防重复打分浪费（月成本 -70%）

### delivered_log — 交付列表（计费依据）
| 字段 | 说明 |
|------|------|
| api_key, url, title, subreddit, ts | 交付记录（relevant 时写入）|
| sub_id | 归属订阅 |
| outcome | 用户标记（valid/invalid/contacted）|
| revisit_count, last_revisit | 回访 |

### scoring_feedback — 评分反馈（回灌 + 抽检）
| 字段 | 说明 |
|------|------|
| api_key, sub_id, lead_id, url | 归属 |
| user_verdict / user_score / user_reason | 用户评分 |
| sys_verdict / sys_score | 系统抽检评分（audit_sample 写）|
| kw | 来源词（降权目标）|
| consumed | 是否已回灌消费（防重复）|
| reply, replied_at | 分歧校准回复（vibe_score_discuss）|

### feedback_trust — 用户反馈可信度（防恶意污染）
| 字段 | 说明 |
|------|------|
| api_key | 主键 |
| trust_rate | 一致率（抽检 user vs sys），<0.6 降权 |
| checked_at | 检查时间 |

## 四、数据仓库

### post_store — Reddit 帖仓库（90 天）
| 字段 | 说明 |
|------|------|
| post_id | 主键（md5(id:url:reddit)）|
| sub | subreddit（词搜入库从 url 提取补全）|
| title, body, author | 内容 |
| score, comments_count, created_utc | 帖指标 |
| fetched_at | 入库时间 |
| url | 触达入口 |
| INDEX(sub, created_utc) | 拉取水位查询 |

### post_store_fts — FTS5 全文索引（影子表 ×5）
title/body 双写，rowid 关联 post_store。

### word_queue — 词池（搜索队列）
| 字段 | 说明 |
|------|------|
| kw | 主键 |
| ref_count | 引用计数（被多少产品词表引用）|
| status | **pending（初始/成功不改变）/ failed** —— 成功由 last_searched_date 当日去重控制，无 success/running 态（2026-08-20 Review 明确）|
| attempts, max_attempts, next_run_at | 退避 |
| last_searched_date | 当日去重 |

### search_cache — 搜索缓存
keyword → results_json。

## 五、表现反馈 / 优化

### kw_feedback — 词表现
| 字段 | 说明 |
|------|------|
| kw, angle | 词 + 扩展角度 |
| query_count, hit_count, avg_score | 命中统计 |
| n_candidates, n_pooled | 候选/入池数（命中率 = pooled/candidates）|
| status | active（_weak_kws 按 avg_score 升序选弱词替换）|

### kw_backup — 词替换备份（回滚）
被替换词的旧表现，观察 3 次后评估是否回滚。

### sub_feedback — sub 表现
| 字段 | 说明 |
|------|------|
| sub, query_count, hit_count, avg_score | 命中统计 |
| n_candidates, n_pooled | 入池 |
| top_kws | 关联词（M5）|

### sub_monitor — sub 池（active/paused/retired 三态）
### expansion_feedback — 词扩展反馈 【v1 遗留】
> 无 v3 写入方（v2 词扩展已由 kw_feedback+word_queue 取代）。
### keyword_monitor — 词监控（v2 遗留, 被 word_queue+kw_feedback 取代）

## 六、管线状态 / 监控

### notification_log — 候选积压邮件通知记录（2026-08-20）
| 字段 | 说明 |
|------|------|
| api_key, sub_id | 归属订阅 |
| n_leads | 通知时候选数 |
| week | 周标识（UNIQUE(api_key, sub_id, week) 冷却去重）|
| sent_at | 发送时间 |

### sub_pull_state — sub 拉取状态（自适应频率）
| 字段 | 说明 |
|------|------|
| sub | 主键 |
| current_interval | 自适应频率（600s~86400s）|
| last_pull_at, last_post_ids, last_repeat_rate | 重复率反馈 |
| empty_streak | 空结果计数（冷启动判死；增量模式不累加）|
| paused_at | 暂停时间 |
| **last_max_utc** | **增量水位**（只拉水位后新帖）|

### source_circuit — 数据源熔断
| source, state(closed/open), fail_streak, next_probe_at | 熔断恢复 |

### source_health — 源健康记录
| source, ok, n, t, product, ts | 拉取健康 |

### job_queue — 任务队列（v2 遗留, V3 由 v3-backend 调度接管）

## 七、优化 / 审计

### optimize_log — 词优化日志
| date, api_key, product, n_new_kw, n_replaced, ts | 每次扩词 |

### sub_optimize_log — sub 换血日志
| date, n_new_sub, n_replaced_sub, ts | 每次换血 |

### run_log — 全事件审计
| ts, event(pipeline/pull/words/guard/optimize/blood/daily...), ok, detail, err, product | 可观测基础 |

### llm_usage — LLM 成本统计（v3.1 新增）
| ts, model, caller, prompt_tokens, completion_tokens, ok, err, err_ms | 每次调用（成本 = tokens × 官方价加权 in ¥1.94/M out ¥5.81/M）|

### recall_trace / eval_pool / distilled_rules — 评估/蒸馏 【v1/v2 遗留·离线】
### supply_demand_cache — 供需结构缓存（product → sd_json）【v3 活动】

---

## 表间核心关系

```
api_keys 1─N product_subs N─1 products
product_subs 1─N product_keywords N─N word_queue（ref_count）
word_queue →(词搜)→ post_store
sub_monitor/sub_pull_state →(拉取)→ post_store
post_store ←(专属词表匹配+打分)→ lead_pool(sub_id)
lead_pool →(relevant)→ delivered_log（计费）
lead_pool →(评分)→ scoring_feedback →(回灌)→ kw_feedback
scoring_feedback ←(抽检 sys_verdict)→ feedback_trust →(加权)→ consume_feedback
```

## 迁移模式（约定）

- 所有新增列用幂等 ALTER（PRAGMA table_info 检查后加）
- WAL + busy_timeout 10s（多进程 v3-backend/mcp-server 写冲突防护）
- UNIQUE 约束优先于代码去重（INSERT OR IGNORE）
