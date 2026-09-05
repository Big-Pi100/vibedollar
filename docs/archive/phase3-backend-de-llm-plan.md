# Phase 3 改动清单 — 后端去 LLM/编排（数据服务化）

> 状态：待确认（先审清单，批准后实施）
> 原则：保留"采集 + FTS + 存储 + 词表存取 + 状态机"，停"服务端 LLM 调用"。
> 依据：全仓扫描 + 3 轮研读（agent ×2 + 主线程），含行号证据。

## 〇、关键发现（先同步基线）

- **本地 git 的 vibedollar_v2/ 滞后于服务器线上版**（13 处漂移 + 6 个服务器独有文件；服务器无 git，热修未回传）。
- **Phase 3 所有改动必须以服务器线上文件为基线**，改完把服务器版同步回本地 git（否则后续继续漂移）。
- 根 `_srv_mcp.py` = 服务器 `mcp_server.py`（eaac2ab5 已一致）✓。

## 一、服务端 LLM 调用点总表（全部要停的）

| # | 位置 | 做什么 | 频次 | 建议 |
|---|------|--------|------|------|
| 1 | `product_match.run_product_pipeline` 空词表自愈 L251-269 → `word_initializer.init_product` | LLM 生成 25 初始词 | 每 30min × 空词订阅 | **删自愈**（词表由前端 orchestrate 补；空词 → 跳过本轮并记 note）|
| 2 | `product_match` 冷启动 L311-318 → `batch_score` | LLM 预打分（评分历史 <3 时） | 30min × 无评分订阅 | **删 batch_score**：一律 `_pool_raw`（score=0，前端全评）|
| 3 | `commitment_guard.guard` L156 → `optimize_product` | 缺口触发 LLM 扩词 | 30min 检查 × 缺口 | **guard 只报告不触发**（缺口逻辑保留=数据；扩词由前端 health gap 驱动）|
| 4 | `v3_scheduler.run_daily` L416 → `word_optimizer.optimize_daily` | LLM 扩词（缺口最大用户 ≤3+冷却）| 24h | **停**（前端编排器已接管）|
| 5 | `v3_scheduler.run_daily` L378 → `audit_sample` | LLM 抽检 15% 反馈（防作弊护栏）| 24h | **停**（评分已全用户 key；护栏语义消失）|
| 6 | `v3_scheduler.run_daily` L436 → `sub_system.optimize_sub_pool` | LLM 生成新 sub 换血 | 每产品每日 ≤1 | **停 LLM 腿**（见 §三-6 讨论）|
| 7 | `v3_scheduler.run_daily` → `map_products.run_unmapped` | LLM 产品→行业分类 | 24h | **停或改一次性回填**（见 §三-7）|
| 8 | `mcp_server._fetch_desc` 线程 L841-857 → `desc_fetch.fetch_and_save_desc` | 官网抓取（纯 HTTP）+ sd 空时 `_gen_sd_json` LLM | 每新订阅 1 次 | **只留 product_en 抓取，停 sd 生成**（sd 前端已接管）|
| 9 | `sub_discovery.run_for_new` L176-186 → `expand_subreddits` | M-sub LLM 补目录外 sub | 30min × 新订阅 | **停 LLM 腿**（catalog 词法腿保留）|
| 10 | `sub_backend.py`（V2 引擎）| 6 个 LLM 点 | 已停用（V3_SWITCH=0 才启）| **删除文件 + 移除 mcp_server 两个复活口**（防回滚复活）|

## 二、保留（零 LLM，数据服务）

- `sub_pull.tick_once` / `run_word_searches`（ArcticShift/库内 FTS，纯数据）
- `comment_enrich` / `post_store` / `reserve_sync`（纯数据）
- `word_optimizer.consume_feedback` / `rollback_pending` / `decide_kw` / `decide_sub`（纯 SQL 状态机）
- `industry optimize --retire`（纯 SQL 淘汰；`--generate` 的 LLM 已不调度）
- `run_log` / 邮件通知 / FTS 重建 / 清理

## 三、需你拍板的 3 个讨论点

1. **audit_sample（#5）**：这是"用户评审：防作弊防线不空转"加的内部抽检。评分全用户 key 后它无样本可审（服务端不再评分）。停 = 防线消失；但防线本就是审服务端评分，前端化后逻辑上不需要。倾向：停。
2. **sub 换血（#6）**：v3_scheduler L473 已有 `search_subreddits_by_prefix`（ArcticShift 数据源）基建。可改为**纯数据换血**（弱 sub → 前缀搜索替换，零 LLM）或直接停（sub 靠 sub_pull 自适应 + reserve_sync 已够）。倾向：先停 LLM 腿，换血需求后续再议。
3. **map_products 行业分类（#7）**：这是 R35"帖驱动"基建（行业词→post_driven_match），但帖驱动已在 2026-08-28 用户拍板停用（`if False and is_pg()`）。行业分类只服务已停的帖驱动 → 倾向：停（保留表与离线脚本，可手动跑）。

## 四、实施步骤（批准后）

1. **基线同步**：把服务器 13 个漂移文件 + 6 个独有文件同步进本地 git（commit "sync server baseline"）→ 后续改动基于线上版。
2. **product_match.py**：删空词表自愈（改"跳过+note"）+ 删 batch_score 冷启动分支（`_has_user_scoring` 后一律 `_pool_raw`）→ 本地改 → py_compile → scp → 重启 v3-backend。
3. **commitment_guard.py**：guard 保留缺口检查/报告，删 `optimize_product` 触发（只 `_record_opt_event("skipped","frontend-owned")`）。
4. **v3_scheduler.py run_daily**：删 audit_sample / optimize_daily / optimize_sub_pool / run_unmapped 四块调用（保留其余）。
5. **sub_discovery.py**：删 M-sub LLM 腿（catalog 词法保留）。
6. **mcp_server.py（_srv_mcp.py）**：`_fetch_desc` 改为仅抓 product_en（停 `_gen_sd_json`）；删除 sub_backend 复活口（V3_SWITCH=0 分支）。
7. **删除 sub_backend.py**（确认无其他引用后）。
8. **验证**：
   - `v3_scheduler --once` 跑通（零 LLM 错误）；
   - 对 344/345 手动跑 `run_product_pipeline` → 确认走 `_pool_raw`（score=0 入池，无 batch_score）；
   - 观察 journalctl 无 deepseek 请求（可用临时 DEEPSEEK key 打空验证 or 代码级 grep 确认）；
   - 前端 orchestrate e2e 重跑（扩容词仍工作，opt_log 仍写）。
9. **同步服务器版回本地 git** + commit。

## 五、风险与回滚

- **新订阅首候选依赖前端补词**：空词订阅不再后端自愈 → 用户不开 app 就没词。Phase 1 已含兜底（F7 无 key 阻止建订阅 + openWorkbench orchestrate 补词）。旧订阅词表已有不受影响。
- **冷启动无预打分**：新订阅候选 score=0 raw 入池，前端全评 —— 正是"全用户 key"应有形态（体验变化已在 Phase 1 用户定稿确认）。
- 回滚：git revert 对应 commit + scp + 重启。
