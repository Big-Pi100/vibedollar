# AOCI 试水：vibedollar 的 5 条候选条目（2026-10-19）

**目的**：验证 AOCI 的 S 字段（不可推论、防错的事实）能不能防住我这两天犯过的错。

**不是正式 aoci.txt** —— 正式流程要 `aoci init` → `scan` → `guide` → `update_entry`。

**格式**照 `aoci.meta.txt` 的字典：A Layer=C-Code / B Module=G-General / C Importance=9-core 8-high-frequency 7-business 5-routine 3-supporting 1-edge / E Scale=L>400 M200-400 S100-200 T<100 行。

```
scripts/pool_phase_supervisor.sh[CG9M]: F:六阶段无人值守语料接力（C2 → C6 → C2' → P1 → P2），是 pool-phase.service 的 ExecStart | R:code:vibedollar_v2/pipeline/sub_pull.py,code:scripts/sub_catalog.py,code:scripts/shallow_pool_sweep.py | A:bash /opt/vibedollar/_pool_phase_supervisor.sh, C6_MAX_SECONDS=600, P2_MAX_ROUNDS=24 | S:P2（--tier all --both）是**唯一**的全目录扫描：37,026 个 sub / 320,407 请求 / 约 9.5 天一遍，被切成每循环 24 轮（≈1 天）以便 C2 继续量体。tick 腿（sub_pull.tick_once）只覆盖约 284 个 **active** sub —— 绝不可把 sub_monitor 的 active 数当成全量语料。全量评论覆盖在 2026-10-19 之前**不存在**，现在由独立的 comment-sweep 线程提供，不是这条接力提供的。

vibedollar_v2/pipeline/sub_pull.py[CG9L]: F:sub 级自适应拉取调度：每 sub 独立间隔、三态废止、水位推进、评论增量腿 | R:code:vibedollar_v2/pipeline/post_store.py,code:vibedollar_v2/pipeline/providers/arctic_shift_provider.py,code:vibedollar_v2/v3_scheduler.py | A:PULL_BUDGET_PER_HOUR=1800, TICK_BATCH=60, COMMENT_MIN_INTERVAL_S=1800, COMMENT_SWEEP_PER_RUN=25 | S:**两条互不相干的评论腿，绝不可混为一谈**：(a) tick 腿 = 约 284 个 active sub、30 分钟~1 小时；(b) comment-sweep 线程 = 所有约 4.2 万个有帖的 sub、约 7.4 天一遍，状态在 comment_pull_state。水位 `last_max_utc` **必须**配 `order="asc"`：配 desc 时上游返回窗口内最新 N 条，水位跳到最新，中间的帖**永久丢失**（实测 r/sideproject 12 小时窗口覆盖率仅 39%，其中连续 6 小时为零）。水位是 `>=` 语义，每轮会重取边界那一条 —— 这是刻意的，绝不可改成 wm+1，否则同秒发布的多条帖会被跳过。

scripts/ops/check_systemd_scripts.py[CG8S]: F:把 systemd 执行的文件与仓库做内容比对（漂移/缺失/不可执行三项） | R:code:scripts/systemd-scripts.json,code:vibedollar_v2/v3_scheduler.py,code:vibedollar_v2/mcp_server.py | A:python scripts/check_systemd_scripts.py --check | S:`--check` 用 `os.path.exists()` 查**本机**的 `/opt/vibedollar` —— 它**只能在对端机执行**。从 Windows 跑会把 69 条全部报成「缺失」，而对端文件其实完好（实测踩过，误判过一次）。正确调用：`ssh vibedollar 'cd /opt/vibedollar && venv/bin/python scripts/check_systemd_scripts.py --check'`。另有 `systemctl is-active <不存在的 unit>` 也返回 inactive —— pool-phase 的真实 unit 名是 `pool-phase.service`（无 vibedollar- 前缀）。

scripts/deploy_python.py[CG9M]: F:Python/脚本变更的规范部署：LF 归一、自动刷新清单、双端 md5 自证、零停机重启 | R:code:scripts/systemd-scripts.json,code:scripts/ops/ops_check.py | A:python scripts/deploy_python.py <files>, --check-only | S:**禁止手工 scp** —— 它上传的是 Windows 工作区字节，会把 CRLF 带上 Linux，触发 §13 漂移门禁（实测 mcp_server.py 8,332 行全 CRLF）。本脚本会 LF 归一、自动刷 systemd-scripts.json、双端 md5 自证。另：`vibedollar_v2/v3_scheduler.py` 工作区是 **CRLF**，用 Python 字符串按 `"\n"` 打的补丁会**静默匹配失败**；先转 LF（core.autocrlf=true + eol:lf，转换后 git diff 为空）。`vibedollar_v2/pipeline/*` 只在反向期望集里比存在性、不比 md5，所以清单内容不变也无需提交。

vibedollar_v2/pipeline/heat_refresh.py[CG7S]: F:帖子热度刷新：按榜上名次挑候选、批量回捞当前赞数、单调回写 | R:code:vibedollar_v2/pipeline/post_store.py,code:vibedollar_v2/pipeline/providers/arctic_shift_provider.py,code:vibedollar_v2/v3_scheduler.py | A:BATCH=100, HEAT_TOP_K=100, refetch /posts/ids 每 50 个 id 一次请求 | S:post_store.score 是**首次抓取快照**（upsert_posts 用 INSERT OR IGNORE，抓到后永不更新），且 95% 的帖是发布后 6–24 小时才被抓的、分数只是半成品，所以「按快照分数排名」会系统性埋没爆款（实测边界区 rn 101–300 里 6% 的帖真实分数是快照的 100+ 倍）。**ArcticShift 无法按分数排序**（sort 只接受 asc|desc，sort_type 只接受 default|created_utc），因此热帖榜只能自己造：先本地排名、再按 id 回捞。候选池必须按**榜上名次**挑（每 sub 前 100 名），不按时间 —— 旧口径按时间挑，实测 400 条刷新全落在帖龄 0–2 小时、378/400 是 score=1。
```
