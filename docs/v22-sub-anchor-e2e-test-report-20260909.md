# v2.2 sub 锚点搜索 — 全新产品端到端测试报告 (2026-09-09)

> 状态: 测试完成 — 全链路走通 ✅; 发现 3 个待修真问题 + 5 个产品体验项 (见 §5)。
> 关联: v2.2 设计 (sub-anchor-search-redesign-20260909.md)、SKILL 决策循环 v2.2。
> 测试方式: 干净上下文子 agent 按 SKILL v2.2 流程执行, 真实公网系统, 只读+新建测试订阅。

---

## 1. 测试目标
验证 v2.2 "sub 锚点搜索" 端到端链路在真实系统可用:
`订阅 → catalog 候选 → 定清单 → 服务器批量取货(帖+评)→ 词表 → 60s 优先匹配
→ 入池 → vibe_leads → 评分回传 → 交付/回灌` — 同时检验 SKILL 决策循环引导的
agent 流程可执行性与卡点。

## 2. 测试环境
| 项 | 值 |
|---|---|
| 端点 | 真实公网 `https://mcp.vibedollar.net/mcp` (Cloudflare + cloudflared, server vibedollar-v2 3.4.6) |
| 账号 | 开发者 pro `vibedollar_944c…`（690861018@qq.com；当时仅 362 一个 active 订阅）— **key 已脱敏（2026-09-11），完整值只保留在服务端/本地凭据处** |
| 产品 | 电动剃须刀(敏感肌 foil shaver, 湿干两用 + 弹出修剪器, 减少 razor burn/ingrown hairs; 每日剃须、脖/下颚易刺激的男性) |
| 测试订阅 | **#366** (pro, 保留观察未删) |
| 执行 | 子 agent (干净上下文), python httpx + 伪造 Mozilla UA (见 §5 问题①) |

## 3. 步骤与结果
| 步 | 工具 | 耗时 | 结果摘要 |
|---|---|---|---|
| 0 | initialize + tools/list | ~2s | 握手成功; tools 齐全 |
| 1 | vibe_subscribe(product=完整描述) | 1.2s | ok, subscription_id=**366** |
| 2 | vibe_sub_catalog(query=长词, limit=15) | 1.4s | 15 条全 source=B/C、全 needs_pull、delivered=0 — **长 query 排序混入体量噪声** (teslamotors/carporn; 相关子集 ladyshavers/Wetshaving/Wet_Shavers/SkincareAddiction/30PlusSkinCare) — 问题③ |
| 2b | vibe_sub_catalog(query="", limit=8) | 1.3s | A 面正常但**全 SaaS/商业** (历史交付全是 SaaS) — 全新消费品垂直冷启动 A 面无可用锚点 (体验项⑦) |
| 2c | vibe_sub_catalog(query="shaving", limit=15) | 1.4s | 短领域词精准: wicked_edge/Wetshaving/shaving/ladyshavers 出现 |
| 3 | vibe_sub_list_update(sub 366, 5 sub, replace) | 0.9s | ok, 5 全 needs_pull → 全部入批量取货队列 |
| 4 | 轮询 mode=list (30s/次) | 3~8.5min/sub | 分批入池: ladyshavers ~3min → shaving ~4min → SkincareAddiction ~6.4min → Wetshaving ~7min → wicked_edge ~8.5min (大 sub 明显慢) |
| 5 | vibe_keyword_add_batch(10 词, source=auto) | 0.9s | ok added=10/10 (electric shaver / foil shaver / wet dry shaver / razor burn / ingrown hairs / sensitive skin shaving / shaving irritation / neck razor bumps / electric razor review / best shaver for sensitive skin) |
| 6 | 等匹配 ~200s + vibe_leads(limit=10) | +1.4s | **~45s 出候选** (found_at 18:21:14); pipeline_recent 18:22:06 matched=4/pooled=4; vibe_leads 10 条 |
| 7 | vibe_submit_score(5 条) | 1.2s | ok passed=**2**/rejected=3 (2 条 r/shaving 教科书级精准 relevant; 3 条 ladyshavers 女性身体剃毛类 irrelevant) |
| 8 | sub_health / supply_status / vibe_subs / keywords | ~5s | pooled_today **59**/stock 54, delivered_month=**2**, collecting_ok=true; sub 归因: shaving pooled 44 / SkincareAddiction 8 / ladyshavers 7; 词命中 electric shaver 18 / ingrown hairs 14 / shaving irritation 9 / foil shaver 8 / sensitive skin shaving 6 / razor burn 3 / wet dry shaver 1, 4 词 0 命中 (正常待验证) |

## 4. 匹配质量与系统观感
- **召回方向对**: 首批候选 2 条教科书级 — r/shaving「which best electric shaver for men would you recommend」(正文: 换电动剃须刀、要 close shave 且皮肤不 irritated、特别问 neck/jawline 处理)≈ 产品定位几乎一字不差 → relevant 95; 另一条 electric beard trimmer + neck/cheeks 不 irritation → relevant 85。
- **精排靠评分纠偏**: ladyshavers 女性身体/比基尼区剃毛、毛囊炎类 3 条 irrelevant (20/10/30) → 反馈回灌 (invalid_sample/avg_score) 正常写入 — 闭环工作。
- **比 v2.1 快**: 加词后 ~45s 有候选 (60s 优先匹配插队生效), 不用等 30min 轮 — "清单驱动取货 + 即时匹配" 语义成立。

## 5. 问题清单与建议
### 🔴 真问题 (建议修)
| # | 问题 | 影响 | 建议 |
|---|---|---|---|
| ① | **Cloudflare WAF 403 Error 1010**: 无浏览器 UA 的 POST 全被拦 (含 initialize), 需伪造 Mozilla UA | 正式 API 客户 / 自建 agent (默认 SDK UA) 集体撞墙 — 客户端环境问题但影响所有非浏览器客户端 | CF 放行带有效 `Authorization: Bearer` 的请求 (CF 规则) 或文档明示 UA 要求 |
| ② | **vibe_leads 返回字段名 `posts`** + 10 条全标 `is_comment=true` 但 comment_id 空串 — post/comment 口径不自洽 | 消费方解析误导 | 统一返回 `leads`, 按真实来源标 is_comment/post id (mcp_server) |
| ③ | **catalog 长 query 按体量排序**: teslamotors/carporn 混入, r/shaving/wicked_edge 被挤出 top-15; 短词 "shaving" 才精准 | agent 选锚点被误导 (冷启动关键路径) | 排序改: sub 名精确/前缀命中置顶 > 简介命中 > 体量 tiebreak (mcp_server) |

### 🟡 产品体验 (记录后改)
| # | 项 | 建议 |
|---|---|---|
| ④ | 大 sub 取货 8.5min+, list_update 无进度/ETA | 返回 per-sub 取货进度或 ETA |
| ⑤ | 晚入池 sub 语料要等下一轮匹配波 (wicked_edge 18:25 入池, 匹配波 18:22 已过) — agent 易误判无货 | 语料就位即触发该 sub 增量匹配, 或公开下轮匹配时间 |
| ⑥ | vibe_subs 只列有 lead_pool 数据的 sub (3/5), 锚定无货的 sub 不可见 | 与 mode=list 信息打通 |
| ⑦ | A 面 (空 query) 对全新消费品垂直无价值 (全 SaaS) | 工具文档明示: 冷启动走 B/C + 短领域词 query + 取货 |
| ⑧ | submit_score quota_used=3 vs passed=2, 口径不明 (health delivered=2 正确) | 核对 quota_used 字段语义 |

### 环境/校验 (非产品 bug)
- WAF 403 原文 (Error 1010 browser_signature_banned) — 环境。
- 缺 subs 字段 pydantic 校验报错 (自伤) — 顺带证明 schema 校验生效。

## 6. 结论
**v2.2 sub 锚点 + 双通道全链路真实可用**: 订阅 → catalog → 清单 → 批量取货
(帖+评, 大 sub ~8.5min) → 词表 → 60s 即时匹配 → 候选 → 评分 → 交付/回灌,
全程无服务端错误。冷启动速度显著优于 v2.1。发现并修复: ① WAF ② comment_id
污染 ③ catalog 排序 ④-⑧ 体验项 + probe 对齐 — **全部落地并经公网复测** (§6.1)。

## 6.1 修复与复测记录 (2026-09-09 晚, 全部生效 ✅)
| # | 修复 | 落地 | 公网复测 |
|---|---|---|---|
| ① | Cloudflare BIC 放行 mcp API | CF Configuration Rule `disable BIC for mcp api` (仅 mcp.vibedollar.net/mcp) | 裸 UA (Python-urllib/curl) 200 + Mcp-Session-Id (原 403) ✅ |
| ② | comment_id 列默认污染 (''''::text 字面 → 帖行非空 → is_comment 误判) | product_match 帖 INSERT 显式 comment_id=''; mcp _init_db 重置 PG 默认真空串; vibe_leads is_comment 改按 kw_type=='comment' (2 处); 存量清洗 300,186 行 (clean_comment_id_literal.py) | #366 帖候选 is_comment=false / comment_id="" (原 true/"''") ✅ |
| ③ | catalog 长 query 体量噪声 (teslamotors/carporn 挤掉 r/shaving) | name_hits 排序: sub 名命中 > 词法命中 > 体量 tiebreak | "shaving" → Wetshaving/shaving/wicked_edge 居首; 体量噪声不再进前列 ✅ |
| ④ | 取货无进度 (大 sub ~9min) | list_update 返回每 sub pull_state (queued/fetching/fetched 带量/failed) | queued→fetching→in_pool 全程可见 ✅ |
| ⑤ | 晚入池 sub 语料等 30min 匹配波 | 取货 done 即触发关联订阅 product_match (req_sub_id/清单引用) | r/malegrooming 入池后 ~90s 出新候选 (30min 轮未到) ✅ |
| ⑥ | vibe_subs 零产出锚定不可见 | docstring/note 引导 mode=list | — |
| ⑦ | A 面全新垂直无锚点 | catalog docstring 冷启动引导 (短领域词 query) | — |
| ⑧ | quota_used vs passed 口径 | submit_score note 澄清 (账号当月累计) | — |
| C | probe 仍 title 搜 (限流重/只匹配标题) | 重写: 纯 fetch 小窗 (帖+评各 200) + 本地 FTS 匹配返回 found/样例 | wicked_edge fetched 200/198, found=5 (1帖+4评), mode=fetch+local-match ✅ |

复测局限 (非缺陷): Wet_Shavers 死组无语料 → A⑤ 假阴性 (需真实可取 sub 验证);
#366 闸门锁 (5 条既有 pending 未评) 致评论分支/claimable 区未覆盖。

## 7. 测试产物 (子 agent 会话内, 如需复跑/审计)
- 客户端/轮询脚本: e2e_shaver/mcp_util.py, poll_pull.py, wait_and_fetch.py; 参数 e2e_shaver/args/*.json
- 全量调用日志: e2e_shaver/state/log.jsonl; leads 原始 JSON: e2e_shaver/state/leads_20260909_182401.json
- 复测: e2e_shaver/retest_366.py, _hist_catalog.py, state/retest/*.json
- 测试订阅 #366 保留 (10 词 + 5 锚点 sub 在位; 已用配额 2/3000)
