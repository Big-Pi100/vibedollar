# 会话接力说明 (2026-09-10) — 重启 DSH 会话后从这里继续

> 背景: 本会话中途进程被降权 → 外部进程执行被禁（`ssh`/`git`/`cmd`/`hostname` 全
> "not recognized"，绝对路径调用被静默吞掉）+ `%USERPROFILE%\.ssh` 读取被拒
> （.NET 直读 Access denied）。**ACL 与密钥本身健康**（owner 终端可读、icacls 正常）
> → 属会话级降权。owner 决定重启 DSH 会话恢复。
> 本文件用于重启后接力（若会话未延续，新会话读本文件即可接手）。

## 0. 恢复后第一步：能力自检

```powershell
hostname; ssh -V; git --version
Test-Path "$env:USERPROFILE\.ssh\vibedollar_ed25519"   # 期望 True
```
四项都通过 → 按下面顺序推进；若仍失败，说明重启未恢复，改用 owner 终端代执行。

## 1. 立即要做的：提交已部署但**未入库**的 lstrip 修复

服务器已部署（owner 执行: 备份 13 项 → scp 10 文件 → 自测 ALL OK 20 例 →
py_compile 6 文件 → 重启 mcp-server + v3-backend，双服务 active），但**代码还没提交**：

```
E:\vibedollar\vibedollar_v2\subname.py                      (新)
E:\vibedollar\scripts\test_norm_sub.py                      (新)
E:\vibedollar\docs\subname-lstrip-fix-20260910.md           (新)
E:\vibedollar\vibedollar_v2\mcp_server.py                   (改 3 处 + import)
E:\vibedollar\vibedollar_v2\v3_scheduler.py                 (改 1 处 + import)
E:\vibedollar\vibedollar_v2\pipeline\sub_system.py          (改 1 处 + import)
E:\vibedollar\vibedollar_v2\pipeline\sub_pull.py            (改 3 处 + import)
E:\vibedollar\vibedollar_v2\pipeline\sub_discovery.py       (改 1 处 + import)
E:\vibedollar\vibedollar_v2\pipeline\comment_enrich.py      (改 1 处 + import)
E:\vibedollar\vibedollar_v2\pipeline\product_match.py       (改 2 处 + import)
E:\vibedollar\vibedollar_v2\pipeline\post_store.py          (改 9 处 + import)
E:\vibedollar\scripts\backfill_sub_list.py                  (改 1 处 + import)
```
共 22 个生产调用点 / 9 个改动文件 + 2 新文件 + 1 文档；已 grep 复核
`vibedollar_v2/**`+`scripts/**` 可执行代码 `lstrip("r/")` = 0。

## 2. 服务器脏名清理（需 SSH；owner 已批准方向，执行前需再确认 UPDATE）

巡检（owner 只读执行）结果：`sub_monitor` 1452 / `sub_pull_state` 235 /
`product_sub_list` 173 distinct sub，发现 1 对：
- 🔴 `eactivedogs`（sub_monitor + sub_pull_state）= `lstrip` 剥坏的死名，Reddit 不存在 → 拉不到货
- 🟡 `Reactivedogs`（sub_monitor + sub_pull_state + product_sub_list）= 探针为规避 bug 用大写 R 绕开；
  真实名 = **`reactivedogs`**（小写），修复上线后新输入会原样存小写 → **规范名定为 `reactivedogs`**

待跑只读取证（决定归并目标与顺序，尤其语料键挂在哪边）：
```sql
\pset pager off
SELECT * FROM sub_monitor        WHERE lower(sub) LIKE '%activedogs%';
SELECT * FROM sub_pull_state     WHERE lower(sub) LIKE '%activedogs%';
SELECT * FROM sub_pull_request   WHERE lower(sub) LIKE '%activedogs%';
SELECT sub_id, sub, added_at, source FROM product_sub_list WHERE lower(sub) LIKE '%activedogs%';
SELECT subreddit, count(*) FROM post_store    WHERE lower(subreddit) LIKE '%activedogs%' GROUP BY 1;
SELECT subreddit, count(*) FROM comment_store WHERE lower(subreddit) LIKE '%activedogs%' GROUP BY 1;
SELECT subreddit, count(*) FROM lead_pool     WHERE lower(subreddit) LIKE '%activedogs%' GROUP BY 1;
```
归并框架（取证后定稿；**执行前先建 `*_bak_20260910` 快照 + 单事务 + 回滚语句 + owner 批准**）：
① 语料重键（post_store/comment_store）→ ② 池两行合一（sub_monitor/sub_pull_state）
→ ③ product_sub_list 去重统一 → ④ lead_pool 历史归因是否改名（owner 定）
→ ⑤ 只读核对（各表该名 1 行 + #367 下轮出候选）。
另：MCP 可先做的一步 = 把 #367 清单 `Reactivedogs` → `reactivedogs`（大小写不敏感，行为不变）。

## 3. 评论通道实测（窄垂直真天花板；MCP，无窗口）

背景：探针实测帖侧天花板 = 162 候选/7d（23.1/天）、45 relevant（6.4/天），距 pro 线
（入池 200/天、delivered 100/天）差 8.7×/15.6×；扩面 4→18 sub 饱和（14 个新增 owner/
训练 sub = 54 候选 **0 相关**）。**评论通道 0 候选**，但核心两 sub 评论 3,700/7d ≈ 帖 7×
（机制：评论用独立的 `kw_type='comment'` 词，limit 15；#367 词表全为帖侧词）。

做法：`vibe_keyword_add_batch` 加 10-15 个 **comment 型** 2-3 词短语（优先
"extra fees"/"how much to charge"/"getting paid"/"rover fees"/"booking fee"/
"client management"/"double booking"/"cancellation policy" 等；避免单词大面积误命中）
→ 等管线轮 → `vibe_leads` 观察 `kw_type='comment'`/`is_comment=true` 候选 → 抽样评分
（**≤60 条**，owner 批准上限）→ 出「帖+评」合并日供给 vs 承诺线。
产物写 `probe_comment/`，**每步落盘**。

## 4. 已完成并入库（无需重做）

| 提交 | 内容 |
|---|---|
| `e08db4b` | `docs/v22-perf-test-report-20260910.md` 全链路性能（端到端 ≈10m11s，词表 2 轮收敛） |
| `2cd63da` | `docs/v22-sub-face-strategy-20260910.md` 垂直供给 vs 承诺线一页分析 |
| `b919ca4`+`68851d8` | `docs/delivery-assessment-design-20260910.md` 交付评估定稿 + quota 口径核实 |
| `e11d9d8` | `docs/v22-face-ceiling-probe-20260910.md` 面上限探针报告 |

交付评估定稿口径：`月预期交付 = 存量清面 + 增量预期 × 本月剩余天数`；扩展
`vibe_sub_health`、始终并存、收敛后判定+滚动复核、自然月。quota = **当月已交付条数
配额**（starter 800/mo、pro 3000/mo）；`line = 2×(quota//30) = 200/天` 是入池供给线；
`delivered_month` 订阅级 / `quota_used` 账号级。

词级归因（38-39 轮累计，合计 172 pooled / 45 delivered，与 health 对齐）：
`rover app` 40% ｜ `extra fees` 100%(n=4) ｜ `getting paid` 29% ｜ `cancellation` 29%
｜ `how much to charge` 27% ｜ `off app` **10%** ｜ `dog walking schedule` **12%**
｜ `instant pay`/`late payment`/`route planning`/`scheduling conflicts` = 0 命中。

## 5. 遗留小项

- R2: `post_store._match_comments` SQLite 分支 `args.append(sub)` 未归一化（生产走 PG，低危）→ 是否顺手修。
- 探针原始产物：`E:\WorkBuddy\2026-07-22-12-51-59\vibedollar_v2\probe_supply\`（135 文件）
  + `probe_comment\baseline.json`（含 per-keyword 归因表）。
- 探针死亡记录：第一轮探针 02:11 静默死亡（未发最终报告），报告由父 agent 依产物整理
  （provenance 已在 `v22-face-ceiling-probe-20260910.md` 标注）。

## 6. 操作硬规则（本环境踩过的坑）

1. **不启动后台子 agent** —— 本环境它们只能靠 exec 探测干活，必然开控制台窗口
   （曾造成大量弹窗 → 系统卡死）。探针/测量一律用**会话内 MCP**（`Invoke-WebRequest`，
   进程内 .NET，不开进程）。
2. **外部命令零重试循环** —— git/ssh/python 最多一次，失败即上报（弹窗风暴根源）。
3. **不触发交互式提示**（host key / 凭据 / 确认框）。
4. **需 owner 执行的动作**（跑测试/部署/commit/push）一次性给清单，不后台跑、不自动重试。
