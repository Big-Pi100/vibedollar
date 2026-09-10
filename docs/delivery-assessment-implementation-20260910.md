# 交付评估实现记录 (2026-09-10)

> 对应定稿设计: `docs/delivery-assessment-design-20260910.md` (owner 已拍板 Q1-Q4)。
> 实现原则: 扩展 `vibe_sub_health` (不新增工具) · 始终并存 (承诺 + 现实投影) ·
> 只读零 LLM · 失败降级不影响健康查询主体。

## 1. 改动清单

| 文件 | 改动 |
|---|---|
| `vibedollar_v2/pipeline/assessment.py` | **新增** — `compute_assessment()` 纯函数 + `gather_and_assess()` 只读采集器 + `days_left_in_month()` |
| `vibedollar_v2/mcp_server.py` | `vibe_sub_health` 返回体新增 `data.assessment` 块 (try/except 降级为 `{"status":"unavailable"}`) |
| `scripts/test_assessment.py` | **新增** 自测 (33 例, 纯函数, 不连库) |

## 2. 计算口径 (全部只读 lead_pool)

```
月预期交付 = 存量清面 + 增量预期 × 本月剩余天数
  存量清面   = backlog_stock × pass_rate          (new+sent 存量 × 近期通过率)
  增量预期   = increment_per_day × days_left
  increment_per_day = supply_per_day × pass_rate  (供给予相关折算)
  supply_per_day    = 近 7d 新建候选 ÷ 7
  pass_rate         = delivered ÷ (delivered + rejected)   [近 7d; <5 条回落全量]
  commitment_remaining = quota − delivered_month  (自然月)
  gap = projected_month − commitment_remaining
```

| 字段 | 含义 |
|---|---|
| `status` | `committed_ok` / `shortfall` / `unavailable` |
| `basis` | `rolling` (滚动 7d 重算) |
| `backlog_stock` / `backlog_pass_rate` / `backlog_sweep` | 存量与清面 |
| `supply_per_day` | 日均新增**候选** (供给面) |
| `increment_per_day` | 日均新增**相关** (= supply × pass_rate) |
| `days_left_month` / `increment_projection` / `projected_month` | 增量与月度投影 |
| `commitment_remaining` / `gap` / `gap_reason` | 对照与归因 |
| `line_per_day` / `assessed_at` / `window_days` / `scored_in_window` | 辅助 |

**`gap_reason` 判定顺序**: `collecting`(采集断) → `no_data`(尚无评分样本) →
`word_face`(通过率 < 15%) → `supply_ceiling`(供给予 < 入池线) → `capacity`(供给够,
瓶颈在配额/评分侧) → `ok`。

## 3. 实测校验 (两个真实订阅, 已跑通)

| 订阅 | 输入 | 输出 |
|---|---|---|
| dog **#367** (窄) | quota 3000 · delivered_month 69 · 存量 1012 · 通过率 35% · 供给 173.4/天 · 剩 20 天 | 清面 354 + 增量 1214 = **1568** vs 剩余 **2931** → gap **−1363** · `shortfall` · **`supply_ceiling`** |
| SaaS **#371** (热) | quota 3000 · delivered_month 6 · 存量 8685 · 通过率 20% · 供给 1242.1/天 · 剩 20 天 | 清面 1737 + 增量 4968 = **6705** vs 剩余 **2994** → gap **+3711** · `committed_ok` · `ok` |

自测: `python scripts\test_assessment.py` → `ALL OK (交付评估 33 例)`;
`python -m py_compile` 两文件 exit=0 (Python 3.13.14)。

## 4. 部署与验证

```powershell
cd E:\vibedollar
# 备份 → 上传两个文件 → 重启 mcp-server (gunicorn); v3-backend 不涉及 (纯查询接口)
# 上传: vibedollar_v2/pipeline/assessment.py (新) + vibedollar_v2/mcp_server.py (改)
```
重启后调用 `vibe_sub_health {"subscription_id":367}` → 期望出现 `data.assessment`
(status=shortfall, gap_reason=supply_ceiling); `#371` → committed_ok。

## 5. 已知局限 (如实记录)

1. `supply_per_day` 用 lead_pool `created_at` 统计, **首次拉取的 7d backlog 波会放大它**
   (e.g. #371 的 8,695 条一次性入池 → 1,242/天)。滚动窗口在一轮之后自然收敛;
   如需更纯的稳态口径, 后续可改用 `run_log.pipeline_sub` 的逐轮 pooled 增量。
2. 通过率回落逻辑: 近 7d 已评分 < 5 条时用全量累计 (新订阅早期更稳, 但反应慢)。
3. `days_left_month` 不含今天; 月末当天为 0 (投影只剩存量清面)。
4. 未落库 (无新表): 每次 `vibe_sub_health` 实时算 — 符合"只读零 LLM"边界;
   若将来要历史评估曲线, 需另加轻量落库 (未做)。
5. 既有字段 (`gap`/`gap_reason`/`line`/`stock` ...) 语义未动 → **向后兼容**,
   新增块为纯增量。

## 6. 部署与线上验证 (2026-09-10 19:19-19:20)

**部署**: 备份 `vibedollar_v2/mcp_server.py.bak_20260910_191947` → scp 两文件 →
服务端 `python3 -m py_compile` OK → `sudo systemctl restart mcp-server` → 双服务 active
(mcp-server / v3-backend)。

**线上实测** (`vibe_sub_health`, 19:20):

| 订阅 | 关键输出 |
|---|---|
| **#367** (dog) | `status=shortfall` · backlog_stock 1084 · 通过率 0.284 (窗口内 232 条已评分) · 清面 308 · 供给 188.0/天 · 增量 53.5/天 · 投影 1378 · 剩余 2934 · **gap −1556** · `gap_reason=supply_ceiling` |
| **#371** (SaaS) | `status=committed_ok` · 存量 8665 · 通过率 0.2 · 清面 1733 · 供给 1242.1/天 · 增量 248.4/天 · 投影 6701 · 剩余 2994 · **gap +3707** · `gap_reason=ok` |

与设计预期完全一致: 窄垂直 → shortfall/supply_ceiling; 热垂直 → committed_ok。
`increment_per_day` 53.5 vs 早前探针口径 59 的差异来自**实时窗口通过率** (0.284, 混合了
清理前的样本) — 属预期内的口径差, 随滚动窗口收敛。

## 7. 遗留 (建议下一批)

1. **run_log 缺口 (小 bug)**: 订阅创建时立即触发的 `_v3_immediate` 运行只 print 不写
   run_log → #371 的 8,695 大波在轮次日志里显示 `pooled=0` (易误判"没匹配到")。
2. `supply_per_day` 稳态口径可改用 `run_log.pipeline_sub` 的逐轮 pooled 增量
   (现在含首拉 backlog 波; 已知局限 §5.1)。
3. 评估历史曲线需轻量落库 (当前实时算, 不落库)。

