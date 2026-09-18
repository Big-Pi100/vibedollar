#!/bin/bash
# C2 → C6 → rules补齐 → C2' → P1 → P2 无人值守接力 (owner 2026-09-12 定调; 阶段6 2026-09-18 加)
#
#   阶段1: 等 C2 体量回填 (P0) 跑完 —— fetched=1 覆盖 27,637 全部
#   阶段2: C6 小 sub 区间补全 —— 枚举 500–5,000 订阅的 sub 入目录 (长尾;
#          owner 定调: 只做区间枚举, 不做语料提及/关键词通道 —— 枚举是超集)
#   阶段3: C2' 新行体检 —— **重跑同一支 C2 脚本**: 它的选择条件就是 fetched=0,
#          所以 C6 刚写入的行会被自动接手 (无需新脚本), 得到 posts_90d + 最新 100 帖
#   阶段4: P1 浅池达标 (分档封顶)
#   阶段5: P2 深池 (全目录口径 tier=all: 帖 + 评论, 与 P1 同一套分档帽 300/800/1500)
#   阶段6: rules 补齐 (2026-09-18 owner) —— 抓 rules_json + 配对腿填结构化, 紧随阶段2
#          (C6 才把新 sub 枚举进目录)。判据/预算/stamp 见 RULES_* 常量那段。
#
# 速率: C2/C2' 与取货脚本按 --min-interval 塑形 (≈1,200–1,400 请求/小时), tick 另占 ~212/h。
# 撞 429: C2 由自身看守退避; 取货脚本退出码 3 → 本看守冷却 20 分钟重试。
# 日志: /opt/vibedollar/_pool_phase.log
#
# ── 2026-09-13 修订 (owner: "枚举门槛降到 50 后, 阶段1门控必须同步放宽, 否则按下葫芦起了瓢") ──
#   背景: 枚举门槛 5000→50 (sub_catalog.py + 月度 cron) 后, sub_catalog 会涌入
#   **数万个** fetched=0 的枚举新增行 (每行≈1 请求, 可能跑数周)。原门控是
#   "轮询到**全表** fetched=0 计数为 0 才进下一阶段" + C2' 同样按全表判完成
#   → P1/P2 会被无限期饿死; 且 `shallow_pool_sweep` 在 C2 在跑时 REFUSE(退出码 3),
#   原脚本把 3 一律当 429 冷却 20 分钟 → 接力空转。
#   修订三点:
#     ① **门控只计"在用 sub"** (拉取池 ∪ 订阅清单 ∪ 评论语料 ∪ 出过线索) ——
#        我们的 sub 只有几百个; 枚举新增的几万个**不该挡 P1/P2**。
#        全表待补仍照旧打印 (plan_left_all) 供观测。
#     ② 阶段1 有**硬预算** WAIT_C2_MAX_ROUNDS (默认 48 轮 × 600s = 8 小时), 到点即继续
#        (原 `seq 1 2880` × 600s = **20 天**, 注释却写"8 小时窗口" — 一并修正)。
#     ③ C2 仍在跑时 P1/P2 带 `--allow-concurrent` (共享额度靠各自 429 退避 —
#        owner 已定"不加跨进程令牌桶"); 并把 rc=3 的两种含义 (429 / C2 REFUSE)
#        分开记日志, 便于事后判定。
set -u
cd /opt/vibedollar
set -a; . /opt/vibedollar/.env; set +a
export VIBEDOLLAR_DB_MODE=postgres
LOG=/opt/vibedollar/_pool_phase.log
PY=/opt/vibedollar/venv/bin/python
# 2026-09-15: 分带轮转后游标搬进 sub_catalog_band_state, 此文件仅作历史留档(不再被写)
C6_CURSOR=/opt/vibedollar/_sub_catalog_c6.cursor
C6_MAX_SECONDS=${C6_MAX_SECONDS:-14400}   # 阶段2 硬预算 4h (防单带占住接力饿死 P1/P2)
# 2026-09-18 (P0 修复 "C6 每循环都留 stale 带"): **单带时间片**。
#   旧写法一次 --band auto 跑到带末 → 实测一次阶段2 用掉 769s(预算 600s)只推进了部分带,
#   每循环都剩带未喂 → stamp 常驻, 巡检恒 🟡(真截断被噪音掩蔽)。
#   8 带 ×(60s 片 + 10s 间隔) = 560s < 600s → 预算内 8 带都能被喂到一次;
#   last_progress_at 是**每页推进都刷新**(scripts/sub_catalog.py 分带轮转注释), 所以被截断的带
#   下轮从游标续跑, 不丢进度。
C6_BAND_SECONDS=${C6_BAND_SECONDS:-60}
# 预算到点时的 stamp (ops_check 第14段读它) —— 必须让"因预算提前结束"**可见**,
# 否则预算只是把"静默饿死"换成"静默截断"(同 §C.2 那类看不见的降级)。
C6_BUDGET_STAMP=/opt/vibedollar/_sub_catalog_c6.budget_hit
# 2026-09-18 (owner 拍板 ③): **零推进带留痕** (上游不可达区间) —— 不改游标、不丢目录行,
# 只把"这一遍里哪个带一片跑满却一行没动"记下来供巡检归因 (长期 🟡 但可解释)。
C6_LOCKED_STAMP=${C6_LOCKED_STAMP:-/opt/vibedollar/_sub_catalog_c6.locked}
WAIT_C2_MAX_ROUNDS=${WAIT_C2_MAX_ROUNDS:-48}     # 阶段1 预算 (8 小时 @600s/轮)
# 2026-09-17 (owner: "加" —— P2 切片预算): 阶段4/5 每循环最多跑多少轮。
#   P2 全目录一轮 = 36,964 sub / 320,212 请求 ≈ 9.5 天; 一口气跑完的话, 阶段1-4
#   (C2 体检 / C6 / C2' / P1) 要等它 9.5 天 —— 而目录里还有 9.6 万行**没量体**
#   (posts_90d<0 不进 P2 计划) → "真·全目录"要等第二遍才收敛。
#   所以给 P2 每循环一片 (默认 24 轮 ≈ 1 天), 之后接力回到阶段1 让 C2 继续量体;
#   游标落 pd_cursor (每个 sub 完成即落盘) → 下个循环**从断点续**, 不丢进度。
#   0 = 不限 (退回 run_until_done 原有的 400 轮硬上限)。
P1_MAX_ROUNDS=${P1_MAX_ROUNDS:-0}
P2_MAX_ROUNDS=${P2_MAX_ROUNDS:-24}
# 阶段1 的**尾巴切片**: 每循环最多几批 C2 去量"不在用"的目录行 (0 = 关)。
#   为什么: 在用门控=0 时阶段1 一条请求都不发, 而那几万行既不在门控里、也不进 P1/P2 计划。
# 2026-09-17 (owner "可以", 按 ETA 算的旋钮): 8 → **16**。
#   当时两条腿的剩余: C2 量体 98,739 行 (8,000/循环 → 12.3 循环 ≈ 9.3 天) 是长杆;
#   P2 全目录 311,555 请求 (36,000/循环 → 8.7 循环 ≈ 6.6 天)。加倍 C2 后:
#   C2 6.2 循环 / P2 8.7 循环 → 两腿一起在 ~7 天收敛 (≈09-24)。
C2_TAIL_ROUNDS=${C2_TAIL_ROUNDS:-16}
# ── 2026-09-18 (owner: "全目录的 sub rules 必须自动补齐, 随 sub_catalog 更新自动跟进") ──
#   阶段6 = rules 补齐腿。为什么放在**阶段2 (C6) 之后**: 只有 C6 在往目录里加新行, 而
#   分带枚举走的是 /api/subreddits/search —— 那个端点**不带 rules**; 新行的 rules_json 恒为
#   NULL。放在接力末尾(C2'/P1/P2 之后)会让新行空一整个循环。
#
#   成本 (**2026-09-18 业务机实测, 不是估算**; 首轮真跑 12:05:33–12:45:05):
#     · 走**归档批量**端点 /api/subreddits/rules?subreddits=a,b,c (URL 上限 MAX_URL=6000)
#       → 实测平均 **333–458 个 sub/请求** (首批 420/428/439/414/425), 单请求 2.4s + sleep 1.2s。
#     · 线上待补 62,791 行 → **~140–190 个请求**; 但**真正的成本在写库**: 实测
#       **1000 sub/片 ≈ 95s** (每 sub 一条 UPDATE) → 全量 ≈ **100 分钟**;
#       本循环默认预算 24,000 sub = **72 请求 / 39 分 32 秒** (实测值, 见首轮日志)。
#     · 对照: 阶段5 (P2 全目录) 一个循环 **320,407 个请求** → 本腿请求量只占 **~0.02%**,
#       所以**不跟阶段1/5 抢上游**: 它既不是同一支查询(这是 subreddit 元数据, 不是帖/评拉取),
#       量级也相差四个数量级。要防的是**写库占用** → 由本预算 + 阶段6 墙钟上限双保险。
#     · ⚠️ 2026-09-18 顺手修掉的性能坑: 合并腿原先按 `lower(display_name)=?` 回写 →
#       该表达式**没有函数索引** → 每行 UPDATE 都**全表 Seq Scan** (EXPLAIN 实测 179ms/行,
#       Rows Removed by Filter: 158,007) → 只有 **7 行/秒**, 24,000 行要 57 分钟。
#       已改按**主键 id** 回写 (= Index Scan), 语义等价, 数量级提速。
#
#   预算 (每循环切片, 与 C2_TAIL_ROUNDS / P2_MAX_ROUNDS 同一先例):
#     RULES_ROUNDS × RULES_SLICE_SUBS = 本循环最多处理多少 sub。
#     默认 24 × 1000 = **24,000 sub/循环**; 62,791 待补 → **3 个循环**收敛;
#     收敛后只剩 C6 新枚举的增量 (每循环几百~几千) → 1 个循环内清空。
#     想**一个循环**跑完 6.3 万: RULES_ROUNDS=140 (≈137 请求, 仍只占 P2 的 0.04%)。
#     关掉: RULES_ROUNDS=0 (配对腿仍会跑, 见 rules_close)。
RULES_ROUNDS=${RULES_ROUNDS:-24}
RULES_SLICE_SUBS=${RULES_SLICE_SUBS:-1000}
# 配对腿 (结构化闭环) 每次最多分析/合并多少行 —— 防止全表 15.8 万行逐行 UPDATE 白烧。
RULES_ANALYZE_MAX=${RULES_ANALYZE_MAX:-20000}
# ── 互斥锁 (2026-09-18 P0, owner 已同意) ───────────────────────────────────────
# 把"停接力"从**流程**变成**原语**: 阶段6 与三个手工入口 (fetch_sub_rules / sub_rules /
#   merge_sub_rules 的批量模式) 写的是同一批行, 必须互斥。原先只靠注释里的
#   "先分析后合并 / 别在接力跑时手工跑" —— 一条命令就能绕过; 线上实测已因此攒下 **3,804 行**
#   "假已分析" (合并腿写了 rules_analyzed_at=now()、分析腿从没跑过)。
# 锁的**唯一实现** = vibedollar_v2/pipeline/sub_rules_lock.py (原子 O_EXCL 获取 / 死 pid 与
#   锁龄回收 / 进程树重入); 这里只调用它的 CLI —— 不在 bash 里再写一套 pid 判活逻辑。
# fail-closed 的量级: 取不到锁 → **跳过本循环 rules 腿并打日志**, 而不是退出看守进程
#   (为一个手工入口把整条接力停摆 = 把小事故升级成大事故)。
RULES_LOCK_PATH=${RULES_LOCK_PATH:-/opt/vibedollar/_sub_catalog_rules.lock}
RULES_LOCK_STALE_SECONDS=${RULES_LOCK_STALE_SECONDS:-21600}   # 6h: 超过即视为陈旧可回收
RULES_LOCK_TOKEN=""
# 截断必须可见 (2026-09-15 口径): 预算到点仍待补 >0 → 落 stamp; 正常清空 → 删 stamp。
# 先例 = _sub_catalog_c6.budget_hit (ops_check 第 14c 段读它)。
RULES_BUDGET_STAMP=${RULES_BUDGET_STAMP:-/opt/vibedollar/_sub_catalog_rules.budget_hit}
# 待补判据 —— **与 scripts/fetch_sub_rules.py 的 PENDING_SQL 逐字同一条** (守卫: tests/test_rules_leg.py)。
#   · `rules_json IS NULL` = 从未拉过 (含请求失败)。**阴性缓存** (请求成功但归档无规则)
#     写成 rules_json={"raw":[],"missing":true} → **不是 NULL** → 不会被反复重拉 (逆测见 D3)。
#   · 为什么**不能**用 rules_fetched_at: 那是**枚举器** (scripts/sub_catalog.py:428) 写的
#     "文本字段刷新时间", 线上全表 158,008 行 100% 有值 → 拿它判 pending 会一个都选不出来。
RULES_PENDING_SQL="rules_json IS NULL"
#   ⚠️ 结构化待补用 jsonb_exists(..) 而**不是** `jsonb ? 'structured'` —— 与 merge_sub_rules.py
#      的 STRUCT_PENDING_SQL 逐字一致 (那条经 PgConn, 它的 ? → %s 桥会把 jsonb 的 `?` 换坏)。
#   ⚠️ 2026-09-18 P0: 判据从"缺 structured"升级成"**缺 structured 或 structured 比它对应的
#      raw 旧**" —— 后半句 (merged_at < rules_json.fetched_at) 才挡得住"raw 被原地刷新"。
#      与 scripts/merge_sub_rules.py 的 STRUCT_STALE_SQL / STRUCT_PENDING_SQL **同源**
#      (守卫 tests/test_rules_leg.py 用 import 后的常量值比对, 不再靠人肉同步两处字符串)。
RULES_STRUCT_PENDING_SQL="rules_json IS NOT NULL AND (NOT jsonb_exists(rules_json, 'structured') OR (rules_json->'structured'->>'merged_at') < (rules_json->>'fetched_at'))"
# 2026-09-17 (A3, owner "开始"): 本进程允许的 arctic 请求**在途数** (provider 侧读这个环境变量,
#   默认 1 = 老行为)。依据: 实测生产 IP 2 在途 ×22 + 3 在途 ×15 全 200 零错; A2 (0.5s) 连续 3h
#   429=0/422=0。设 2 让"fetch 1.1s + sleep"的空档被填上 (预期 2,230 → ~4,000+/小时)。
#   回滚: 改成 1 (或删掉这行) + 重启 pool-phase。⚠️ provider 侧硬夹在 1..4。
export ARCTIC_MAX_INFLIGHT=${ARCTIC_MAX_INFLIGHT:-2}

# ── 取货节奏**自适应阶梯** (2026-09-17 owner 同意"建议" = 吞吐稿 §3 方案 A) ──────────
# 实测 (docs/fetch-throughput-efficiency-20260917.md §1.1): 生产 1,400/h 是**自设闸**
#   (`--min-interval 2.5` + provider `_ARCTIC_LOCK=1` 全进程 1 在途);
#   从运维 IP 打上游同形状查询: 4 请求/秒 + 3 并发 **全部 200, 零 429/422**。
# 所以节奏交给看守**自己调**, 不靠手工改常量:
#   · 起步 = 最快档 1.0s (≈2,000–2,800 请求/小时);
#   · 撞 429 (脚本退出码 3) → **慢一档**, 落盘 (重启不清零);
#   · 连续 RATE_GOOD_ROUNDS 轮无 429 → **快一档** (回到 1.0 为止)。
# 阶梯**从快到慢**: 0.5 → 1.0 → 1.5 → 2.5 (2.5 = 改动前原值, 兜底)。
#   A1 (1.0 起步) 2026-09-17 14:33 上线, 1h42m 窗口实测 **429=0 / 422=2 / 2,000 请求 (0.1%)**,
#   吞吐 1,010 → 1,660/h (+64%) → owner 批准的阶梯继续走 **A2: 最快档 1.0 → 0.5s**。
#   ⚠️ 这个列表**同时是状态语义**: _fetch_rate.step 存的是**下标**, 改列表会让旧下标换含义
#      (A2 上线时该文件还不存在 = 下标 0, 所以是安全的; 以后要改列表先清掉那个文件)。
# 环境变量/测试可覆盖: FETCH_RATE_STEPS / RATE_GOOD_ROUNDS / RATE_STEP_FILE / RATE_GOOD_FILE。
FETCH_RATE_STEPS=${FETCH_RATE_STEPS:-"0.5 1.0 1.5 2.5"}
RATE_GOOD_ROUNDS=${RATE_GOOD_ROUNDS:-3}
RATE_STEP_FILE=${RATE_STEP_FILE:-/opt/vibedollar/_fetch_rate.step}
RATE_GOOD_FILE=${RATE_GOOD_FILE:-/opt/vibedollar/_fetch_rate.good}

rate_step() {                          # 当前档位 (0=最快); 脏数据→0, 越界→末档
  local i n
  n=$(set -- $FETCH_RATE_STEPS; echo $#)
  i=$(cat "$RATE_STEP_FILE" 2>/dev/null || echo 0)
  case "$i" in ''|*[!0-9]*) i=0 ;; esac
  [ "$i" -ge "$n" ] && i=$((n - 1))
  echo "$i"
}

fetch_interval() {                     # 当前档的 --min-interval (纯函数, 可单测)
  local i
  i=$(rate_step)
  set -- $FETCH_RATE_STEPS
  shift "$i"
  echo "$1"
}

rate_backoff() {                       # 429 → 慢一档 (落盘)
  local i n
  i=$(rate_step)
  n=$(set -- $FETCH_RATE_STEPS; echo $#)
  if [ "$i" -lt $((n - 1)) ]; then
    echo $((i + 1)) > "$RATE_STEP_FILE" 2>/dev/null || true
    log "⚠️ 上游 429 → 取货节奏降档: --min-interval $(fetch_interval)"
  else
    log "⚠️ 上游 429, 但已在最慢档 ($(fetch_interval)s) — 保持"
  fi
  echo 0 > "$RATE_GOOD_FILE" 2>/dev/null || true
}

rate_good() {                          # 一轮无 429 → 计数; 够数则提速一档
  local i n g
  i=$(rate_step)
  n=$(set -- $FETCH_RATE_STEPS; echo $#)
  g=$(cat "$RATE_GOOD_FILE" 2>/dev/null || echo 0)
  case "$g" in ''|*[!0-9]*) g=0 ;; esac
  g=$((g + 1))
  if [ "$i" -gt 0 ] && [ "$g" -ge "$RATE_GOOD_ROUNDS" ]; then
    echo $((i - 1)) > "$RATE_STEP_FILE" 2>/dev/null || true
    echo 0 > "$RATE_GOOD_FILE" 2>/dev/null || true
    log "✅ 连续 $RATE_GOOD_ROUNDS 轮无 429 → 取货节奏升档: --min-interval $(fetch_interval)"
  else
    echo "$g" > "$RATE_GOOD_FILE" 2>/dev/null || true
  fi
}


# 该阶段本循环的轮次上限 (纯函数 —— 单独可测, 见 tests/test_pool_phase_flags.py):
#   0 / 未设 / 非数字 → 400 (run_until_done 原有硬上限, 即"不限")。
rounds_budget() {
  local v="${1}_MAX_ROUNDS" b
  b="${!v:-0}"
  case "$b" in ''|*[!0-9]*) b=0 ;; esac
  [ "$b" -gt 0 ] || b=400
  echo "$b"
}

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
psql_t() { sudo -u postgres psql -d vibedollar -tAc "$1" 2>/dev/null | tr -d ' '; }

# 在用 sub = 拉取池 ∪ 订阅清单 ∪ 评论语料 ∪ 出过线索 (与 post_store.catalog_register_used 同口径)
IN_USE_SQL="EXISTS (SELECT 1 FROM (
    SELECT lower(sub) AS s FROM sub_monitor
    UNION SELECT lower(sub) FROM product_sub_list
    UNION SELECT lower(sub) FROM comment_store
    UNION SELECT lower(subreddit) FROM lead_pool) u
  WHERE u.s = lower(sub_catalog.display_name))"
# 门控还要叠加 **C2 可处理** 口径 (与 backfill_sub_catalog 的 USABLE 同口径):
# over18=0 且 (num_posts>=50 或未知)。否则 NSFW/黑名单/体量已知<50 的**在用**行
# 会让阶段1 永远等不到 0 (实测 3 行) → 白耗 8 小时预算, P1/P2 照样被拖住。
C2_ACTIONABLE="over18 = 0 AND (num_posts >= 50 OR num_posts < 0)"
# C2 自己认的**全部**待补 (与 backfill_sub_catalog.PENDING 同口径): fetched=0, 缺体量,
# 或缺 P0-3 的评论量纲。⚠️ 与 plan_left() 的门控口径**不同**: 门控只看在用 sub。
C2_PENDING_SQL="COALESCE(fetched,0)=0 OR posts_90d IS NULL OR posts_90d < 0 \
                OR comments_90d IS NULL OR comments_90d < 0"

plan_left() { psql_t "SELECT count(1) FROM sub_catalog WHERE COALESCE(fetched,0)=0 AND ${C2_ACTIONABLE} AND ${IN_USE_SQL}"; }
plan_left_all() { psql_t "SELECT count(1) FROM sub_catalog WHERE COALESCE(fetched,0)=0"; }
catalog_n() { psql_t "SELECT count(1) FROM sub_catalog"; }

c2_alive() {
  # 回填子进程在跑 → 是; 或者旧的 nohup 看守还在 (它会在 429 冷却后自己起下一轮)
  # → 也算"有人负责", 否则接力会在冷却间隙误判"没人跑"而并跑第二个回填 (双倍请求)。
  # 用 ps -o args= 精确比对, 避免 pgrep -f 匹配到命令行里提到该名字的 shell。
  pgrep -f 'scripts.backfill_sub_catalog' >/dev/null && return 0
  local p a
  for p in $(pgrep -f '_c2_supervisor' 2>/dev/null); do
    a=$(ps -o args= -p "$p" 2>/dev/null || true)
    case "$a" in
      "bash /opt/vibedollar/_c2_supervisor2.sh"|"bash /opt/vibedollar/_c2_supervisor.sh")
        return 0 ;;
    esac
  done
  return 1
}

# ── 停滞自告警 (2026-09-12) ───────────────────────────────────────────
# 巡检在运维机侧 (ops/inspect.py → ops_check.py), 它的副本更新与否不由本机决定;
# 所以这里再自带一条**兜底告警**: C2 还有剩余但 >2 小时零进展 → 邮件告警,
# 每 6 小时最多一次 (状态文件 _pool_alert.stamp)。告警通道 = 既有 mailer。
ALERT_STAMP=/opt/vibedollar/_pool_alert.stamp
alert_stalled() {                      # $1=停滞分钟数 $2=剩余
  local now last=0
  now=$(date +%s)
  [ -f "$ALERT_STAMP" ] && last=$(cat "$ALERT_STAMP" 2>/dev/null || echo 0)
  if [ $((now - last)) -lt 21600 ]; then
    return 0                            # 6 小时内已告警过
  fi
  echo "$now" > "$ALERT_STAMP"
  $PY - <<PY >> "$LOG" 2>&1
import os
os.chdir("/opt/vibedollar")
try:
    from mailer import send_mail
    send_mail("690861018@qq.com",
              "[vibedollar] ⚠️ 语料接力停滞 (C2 剩余 $2)",
              "C2 目录体量回填已 $1 分钟无进展, 剩余 $2 个 sub 待体检。\n"
              "接力看守仍在运行 (systemd pool-phase), 可能是限流长冷却或卡在某个桶。\n"
              "排查: tail -50 /opt/vibedollar/_pool_phase.log;"
              " systemctl status pool-phase; journalctl -u v3-backend | grep 429 | tail")
    print(f"[$(date '+%F %T')] 停滞告警已发送 ($1 分钟无进展, 剩余 $2)")
except Exception as e:
    print(f"[$(date '+%F %T')] 停滞告警发送失败: {str(e)[:80]}")
PY
}

check_stall() {                        # 在阶段1 每轮循环里调用
  local last_ts stale_min left
  left=$(plan_left)
  [ "${left:-0}" = "0" ] && return 0
  last_ts=$(psql_t "SELECT COALESCE(max(updated_at),'') FROM sub_catalog WHERE COALESCE(fetched,0)=1")
  [ -z "$last_ts" ] && return 0
  stale_min=$(( ($(date +%s) - $(date -d "$last_ts" +%s 2>/dev/null || echo 0)) / 60 ))
  if [ "$stale_min" -gt 120 ] 2>/dev/null; then
    log "⚠️ C2 停滞 $stale_min 分钟 (在用待补 $left) — 触发自告警"
    alert_stalled "$stale_min" "$left"
  fi
}

wait_c2_inuse() {
  # 阶段1 (2026-09-12 systemd 化): 不再是"傻等外部 C2 看守", 而是
  #   · 还有剩余且**有**回填进程在跑 → 等 (别抢同一份额度);
  #   · 还有剩余但**没有**进程在跑 (机器重启/看守被杀) → **本看守接手跑一轮**。
  # 2026-09-13: "剩余"= **在用 sub** 的待补量 (见文件头修订①), 且有 8 小时预算上限 (修订②)。
  log "阶段1: C2 (P0 体量回填) — 门控=在用 sub (全表待补 $(plan_left_all) 不挡接力)"
  local i left rc
  for i in $(seq 1 "$WAIT_C2_MAX_ROUNDS"); do
    left=$(plan_left)
    if [ "${left:-1}" = "0" ]; then
      if c2_alive; then
        log "在用待补=0 但回填进程仍在收尾, 等它退出 (全表待补 $(plan_left_all))"
        sleep 120
        continue
      fi
      log "阶段1 完成: 在用 sub 体量全覆盖 (目录 $(catalog_n) 行; 全表待补 $(plan_left_all))"
      return 0
    fi
    if c2_alive; then
      check_stall                     # 停滞兜底告警 (有进展则内部自判不告警)
      [ $((i % 6)) -eq 1 ] && log "阶段1 等待中: 在用待补 $left (轮次 $i/$WAIT_C2_MAX_ROUNDS; 全表待补 $(plan_left_all))"
      sleep 600
      continue
    fi
    log "C2 无进程在跑 (在用待补 $left) → 接力接手本轮"
    $PY -u -m scripts.backfill_sub_catalog --bucket all --max-requests 1000 \
        --min-interval $(fetch_interval) >> "$LOG" 2>&1
    rc=$?
    if [ "$rc" = "3" ]; then
      log "C2 撞 429 (在用待补 $(plan_left)) → 冷却 20 分钟"
      rate_backoff
      sleep 1200
    else
      rate_good
      sleep 5
    fi
  done
  log "阶段1 预算用尽 ($WAIT_C2_MAX_ROUNDS 轮) — 在用待补 $(plan_left), 继续接力"
  return 0
}

# ── 阶段1 的**尾巴切片** (2026-09-17, 与 P2 切片配套) ─────────────────────
# 为什么必须要它: 上面那段的门控是**在用** sub; 在用待补=0 时它直接 return, 一条 C2
#   请求都不发。而目录里还有**几万个没量体**的行 (posts_90d<0) —— 它们既不进 C2 的在用
#   门控, 也**不进 P1/P2 计划** (计划要求 posts_90d>=1) → 没有这条切片,
#   "全目录"永远只是"已量体那一半", 而且 owner 刚批的 P2 切片 (= 让 C2 有机会跑) 也白加。
#   (历史: 修 C2 选目标顺序之前, 在用门控**结构上永远是 2** → 接力每轮都在跑 C2 批次,
#    尾巴是被这个 bug **顺带**量掉的; 门控修好后必须显式补回这条腿。)
# 做法: 每次进阶段1, 只要 C2 还有**任何**待补 (c2_pending), 就跑最多 C2_TAIL_ROUNDS 批
#   (默认 8 批 × 1000 请求 ≈ 6 小时), 然后照常进入下一阶段。C2_TAIL_ROUNDS=0 可关。
c2_tail_slice() {
  local n="${C2_TAIL_ROUNDS:-0}" i left rc
  case "$n" in ''|*[!0-9]*) n=0 ;; esac
  [ "$n" -gt 0 ] || return 0
  left=$(psql_t "SELECT count(1) FROM sub_catalog WHERE ${C2_ACTIONABLE} AND (${C2_PENDING_SQL})")
  [ "${left:-0}" = "0" ] && { log "阶段1 尾巴切片: 全表待补 0, 跳过"; return 0; }
  log "阶段1 尾巴切片: 全表待补 $left — 本循环跑 $n 批 (C2_TAIL_ROUNDS=0 可关)"
  for i in $(seq 1 "$n"); do
    $PY -u -m scripts.backfill_sub_catalog --bucket all --max-requests 1000 \
        --min-interval $(fetch_interval) >> "$LOG" 2>&1
    rc=$?
    left=$(psql_t "SELECT count(1) FROM sub_catalog WHERE ${C2_ACTIONABLE} AND (${C2_PENDING_SQL})")
    log "阶段1 尾巴切片 $i/$n 批结束 rc=$rc (全表待补 $left)"
    [ "${left:-0}" = "0" ] && break
    if [ "$rc" = "3" ]; then rate_backoff; sleep 1200; else rate_good; sleep 5; fi
  done
  return 0
}

wait_c2() {
  wait_c2_inuse          # ① 先把**在用** sub 的体量补齐 (门控)
  c2_tail_slice          # ② 再给尾巴一小片 (否则没量体的几万行永远进不了计划)
}

# 分带轮转 (2026-09-15, 计划文档 §5.2 第 2/3 条)
#   为什么: 增量腿 --after-latest **结构上补不了**"门槛放宽后才达标的老 sub"
#   (实测 24,689 行 100% 属此类) → 覆盖只能靠全量腿**按订阅数分带轮转**兜住。
#   策略(定死): 每次认领 last_progress_at **最旧**的一带(NULL=最旧 → 没碰过的先跑);
#   **撞 422/没走完不算完成** —— cursor 已持久化, 该带下轮续跑, 不会饿死其它带。
band_brief() { grep -o '认领 \[[^]]*\]' "$LOG" 2>/dev/null | tail -1; }
# 还没"喂过"的带数 —— 0 = 本轮轮转完成。
# 2026-09-18: 判据扩成"last_progress_at **与** last_pass_done_at 都超 6h"。
#   为何必须两处一起改: catalog_band_complete (写 last_pass_done_at) 在"带已枚举到末端"
#   时此前**从不被调用** —— 上游返回空 data 被当成请求失败 (见 scripts/sub_catalog.py 同日修复),
#   于是 last_pass_done_at 恒 NULL; 只看 last_progress_at 会把"已走完、没有新行"的带
#   **永久算 stale**、每遍白跑 35s。实测 old_predicate=5 / new=5 正是"这个状态从没被写下来过"的证据。
bands_stale_n() {
  psql_t "SELECT count(1) FROM sub_catalog_band_state
          WHERE COALESCE(last_progress_at, '-infinity') < now() - interval '6 hours'
            AND COALESCE(last_pass_done_at, '-infinity') < now() - interval '6 hours'"
}

# 截断必须可见 (2026-09-15 口径): 把"因预算提前结束"落成 stamp 让巡检读到。
# 格式**保持原样** (elapsed=/max=/stale_bands=/catalog=) —— ops_check 按字段解析, 不要加字段。
c6_stamp() {
  printf '%s elapsed=%ss max=%ss stale_bands=%s catalog=%s\n' \
    "$(date '+%Y-%m-%d %H:%M:%S')" "$1" "$C6_MAX_SECONDS" \
    "$(bands_stale_n)" "$(catalog_n)" > "$C6_BUDGET_STAMP"
}

# 本遍"还没喂到"的带, **按最旧优先** (一行一名) —— 供 c6_enumerate 做"一遍内每带最多一片"。
c6_bands_pending() {
  psql_t "SELECT band FROM sub_catalog_band_state
          WHERE COALESCE(last_progress_at, '-infinity') < now() - interval '6 hours'
            AND COALESCE(last_pass_done_at, '-infinity') < now() - interval '6 hours'
          ORDER BY last_progress_at NULLS FIRST"
}

c6_enumerate() {
  log "阶段2: C6 分带轮转 (补覆盖) —— 目录当前 $(catalog_n) 行, 待轮转带 $(bands_stale_n) 个"
  local i b before after t0 elapsed rc slice_note band tried
  # 硬预算: 单带可能跑很久(blank 带每页都有新行 / 深带被上游拖慢) —— 没有墙钟上限时,
  # 8 带轮完可能把 P1/P2 饿死(阶段1 也吃过这个亏, 见 WAIT_C2_MAX_ROUNDS)。
  t0=$(date +%s)
  tried=" "
  : > "$C6_LOCKED_STAMP"   # 本遍重记 (只反映最近一遍)
  for i in $(seq 1 40); do
    if [ "$(bands_stale_n)" = "0" ]; then
      rm -f "$C6_BUDGET_STAMP"   # 正常完成 -> 清掉"上次因预算截断"的标记
      rm -f "$C6_LOCKED_STAMP"   # 全部喂到 -> 没有"不可达带"要归因
      log "C6 各带均已推进(6h 内) — 阶段完成 (目录 $(catalog_n) 行)"
      return 0
    fi
    # 2026-09-18 (P0-2, 现场实测发现): **本遍没试过的带优先**。被上游 422 锁死的带
    # (实测 10k-50k @2017-12-04: 清窗 90s / 7 次 422 / 一页都推不动) 在"最旧 → 仍最旧"
    # 里会被反复认领 → 整段 600s 空转在一个带上, 其它 7 带永远喂不到。
    # 于是: 一遍内每带最多试一片; 全试完仍 stale → 落戳收手(可归因), 不空转。
    band=""
    for b in $(c6_bands_pending); do
      case "$tried" in *" $b "*) continue;; esac
      band="$b"; break
    done
    if [ -z "$band" ]; then
      elapsed=$(( $(date +%s) - t0 ))
      c6_stamp "$elapsed"
      log "阶段2 一遍已试完全部 stale 带, 仍有 $(bands_stale_n) 个未喂到 (试过: ${tried# }) — 多为上游 422 锁死的带; 留 stamp 收手"
      return 0
    fi
    tried="${tried}${band} "
    # 2026-09-18 (P0): **开片前先判预算** —— 否则会开一片注定跑不完的活(旧实测 769s/600s 才收手)。
    elapsed=$(( $(date +%s) - t0 ))
    if [ $((elapsed + C6_BAND_SECONDS)) -gt "$C6_MAX_SECONDS" ]; then
      c6_stamp "$elapsed"
      log "阶段2 因**时间预算到点提前结束(非完成)**: 剩 ${elapsed}s 放不下 ${C6_BAND_SECONDS}s 一片 (预算 ${C6_MAX_SECONDS}s); 仍有 $(bands_stale_n) 个带未喂到 (未试: $(c6_bands_pending | tr "\n" " ")); 目录 $(catalog_n) 行"
      return 0
    fi
    before=$(catalog_n)
    # 2026-09-15 (P4-1): page_limit 100→25（"深游标+大页"会被上游当超时返回 422，
    # 旧代码退避耗尽即 break，看着像"翻到底了"）→ 单页小 4 倍，--pages 400→1600。
    # 2026-09-15 (§5.2 第 2/3 条): 固定 500-5k → **--band auto**(最久未推进的带)。
    # 2026-09-18 (P0): 单片时间片 + **指定带** (不再 auto —— auto 会把 422 锁死的带反复喂上来)
    timeout "$C6_BAND_SECONDS" $PY -u -m scripts.sub_catalog --scan --band "$band" \
        --pages 1600 --interval 3.0 >> "$LOG" 2>&1
    rc=$?
    after=$(catalog_n)
    # 2026-09-18 (③): 一片跑满(rc=124) 且**目录一行没动** = 该带卡在上游不可达区间
    #   (实测 10k-50k@2017-12-04: 90s / 7 次 422 / 零推进)。不改游标, 只留痕供归因。
    if [ "$rc" = "124" ] && [ "$after" = "$before" ]; then
      printf '%s band=%s cursor=%s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$band" "$after" >> "$C6_LOCKED_STAMP"
    fi
    if tail -60 "$LOG" | grep -q '枚举到末尾'; then
      # 2026-09-12: 一带走完顺手本地重跑标注 (名+简介 → topic_kw/score; 零 API 请求, 幂等)
      $PY -u -m scripts.sub_catalog --reannotate >> "$LOG" 2>&1
      log "C6 一带走完并重跑标注 (目录 $before → $after)"
    else
      slice_note=""
      if [ "$rc" = "124" ]; then slice_note=" 时间片到点(${C6_BAND_SECONDS}s)"; fi
      log "C6 轮次 $i 带 [$band] 未走完 (rc=$rc$slice_note, 目录 $before → $after) — 10s 后续跑"
    fi
    if [ "$(bands_stale_n)" = "0" ]; then
      rm -f "$C6_BUDGET_STAMP"   # 正常完成 -> 清掉"上次因预算截断"的标记
      log "C6 各带均已推进(6h 内) — 阶段完成 (目录 $(catalog_n) 行)"
      return 0
    fi
    # 墙钟上限: 单带可能跑很久(blank 带每页都有新行, 或深带被上游拖慢) ——
    # 没有上限时 8 带轮完可能把 P1/P2 饿死(阶段1 也吃过这个亏, 见 WAIT_C2_MAX_ROUNDS)。
    elapsed=$(( $(date +%s) - t0 ))
    if [ "$elapsed" -ge "$C6_MAX_SECONDS" ]; then
      # 措辞必须与"完成"**区分开**; 并落 stamp 让巡检能读到(否则就是静默截断)。
      c6_stamp "$elapsed"
      log "阶段2 因**时间预算到点提前结束(非完成)**: ${elapsed}s >= ${C6_MAX_SECONDS}s; 仍有 $(bands_stale_n) 个带未喂到; 目录 $(catalog_n) 行"
      return 0
    fi
    sleep 10
  done
  # 轮次上限也必须留 stamp —— 否则又是一次静默截断 (2026-09-15 口径)
  c6_stamp "$(( $(date +%s) - t0 ))"
  log "C6 达到轮次上限 (目录 $(catalog_n) 行) — 各带未确认 6h 内均被喂到, 已留 stamp"
  return 0
}

c2_rerun() {
  # 2026-09-13: 完成判据同样改为**在用 sub** —— 否则 min=50 的枚举新增会让本阶段
  # 追着几万行长跑, P1/P2 继续饿死 (阶段3 与阶段1 同一门控口径)。
  log "阶段3: C2' 新收录行体检 (在用待补 $(plan_left) 个 / 全表 $(plan_left_all))"
  local i left rc
  for i in $(seq 1 400); do
    left=$(plan_left)
    if [ "${left:-1}" = "0" ]; then
      log "C2' 完成 (在用 sub 全部 fetched; 全表待补 $(plan_left_all) 留给下一轮月度枚举)"
      return 0
    fi
    $PY -u -m scripts.backfill_sub_catalog --bucket all --max-requests 1000 \
        --min-interval $(fetch_interval) >> "$LOG" 2>&1
    rc=$?
    left=$(plan_left)
    if [ "$rc" = "3" ]; then
      log "C2' 撞 429 (在用待补 $left) → 冷却 20 分钟"
      rate_backoff
      sleep 1200
    else
      log "C2' 轮次 $i 结束 rc=$rc (在用待补 $left)"
      rate_good
      sleep 10
    fi
  done
  log "C2' 达到轮次上限 (在用待补 $(plan_left))"
  return 0
}

# ── 阶段6: rules 补齐腿 (2026-09-18 owner) ─────────────────────────────────
# 待补条数 (判据与 fetch_sub_rules.PENDING_SQL 逐字一致; 每轮日志都打印 → 可见)。
rules_pending() { psql_t "SELECT count(1) FROM sub_catalog WHERE ${RULES_PENDING_SQL}"; }
rules_struct_pending() { psql_t "SELECT count(1) FROM sub_catalog WHERE ${RULES_STRUCT_PENDING_SQL}"; }

# 截断可见: 格式**新增自解析** (ops_check 第 14d 段按 rounds=/pending=/struct_pending= 取字段),
# 不改 C6 那个 stamp 的格式 (test_pool_phase_flags U19 守着它)。
rules_stamp() {
  printf "%s rounds=%s/%s pending=%s struct_pending=%s catalog=%s\n" \
    "$(date "+%Y-%m-%d %H:%M:%S")" "$1" "$2" "$3" "$(rules_struct_pending)" "$(catalog_n)" \
    > "$RULES_BUDGET_STAMP"
}

# ── 互斥锁 (2026-09-18 P0): 阶段6 进入前**必须**获取, 退出 (含异常) 释放 ─────────────
# fail-closed: 取不到锁 → **整段跳过** (绝不"无锁照样写")。为什么不是退出看守进程:
#   看守是常驻的, 为一个手工入口持锁就整体退出 = 把"某人在手工跑一条命令"升级成"接力停摆";
#   跳过这一段 + 在日志里明确报出, 才是对的量级。
# 锁实现是**单一真源** vibedollar_v2/pipeline/sub_rules_lock.py (原子 O_EXCL 获取 / 死 pid 与
#   锁龄回收 / 进程树重入); 这里只做 CLI 调用与 token 透传 —— 不在 bash 里再写一套判活逻辑。
rules_lock_acquire() {
  local out rc tok
  RULES_LOCK_TOKEN=""
  out=$($PY -u -m vibedollar_v2.pipeline.sub_rules_lock --path "$RULES_LOCK_PATH" acquire \
        --entry "阶段6 rules 补齐" --pid $$ --stale-seconds "$RULES_LOCK_STALE_SECONDS" 2>&1)
  rc=$?
  if [ "$rc" != "0" ]; then
    log "⚠️ 阶段6 未取得互斥锁 (rc=$rc) —— fail-closed 跳过本循环 rules 腿: $out"
    return 1
  fi
  tok=$(printf '%s' "$out" | sed -n 's/^LOCKED token=\([^ ]*\).*/\1/p')
  if [ -z "$tok" ]; then
    log "⚠️ 阶段6 锁输出无法解析 —— fail-closed 跳过: $out"
    return 1
  fi
  RULES_LOCK_TOKEN="$tok"
  # 透传给子进程 (fetch / merge / sub_rules): 它们靠这个 token 走**重入**分支 ——
  #   阶段6 自己是持锁者, 子进程再抢一次会被拒 (fail-closed), 那不是我们想要的。
  export VIBEDOLLAR_SUB_RULES_LOCK_TOKEN="$tok"
  log "阶段6 已持有互斥锁 $RULES_LOCK_PATH (token=$(printf '%s' "$tok" | cut -c1-8), pid=$$)"
  return 0
}

rules_lock_release() {
  [ -n "${RULES_LOCK_TOKEN:-}" ] || return 0
  unset VIBEDOLLAR_SUB_RULES_LOCK_TOKEN
  $PY -u -m vibedollar_v2.pipeline.sub_rules_lock --path "$RULES_LOCK_PATH" release \
      --token "$RULES_LOCK_TOKEN" >> "$LOG" 2>&1 || true
  RULES_LOCK_TOKEN=""
  return 0
}

# 退出 (含异常/被 kill) 也必须释放 —— 否则这把锁要等到"死 pid 回收"才回来。
trap 'rules_lock_release' EXIT INT TERM

# 配对腿: 结构化闭环。owner 口径是"rules 是触达不可缺的数据" —— 只落 raw 还不算补上:
#   消费侧 (outreach_advice / MCP / 卡片) 读的是
#     · rules_json.structured                       ← scripts/merge_sub_rules.py 写
#     · rule_flags / rule_evidence /
#       rules_analysis_source / rules_analyzed_at   ← vibedollar_v2/pipeline/sub_rules.py 写
#   两条必须有**同一条自动腿**跟, 否则新抓的 rules 只有原文没有结构化 = 等于没补。
#   2026-09-18 P0 起:**顺序不再需要人工纪律**。原先"必须先分析后合并"是因为合并腿也写
#   `rules_analyzed_at=now()`, 反序会让分析腿误判"已分析" → 该行**永远不再被分析**(静默漏,
#   线上实测 3,804 行)。现在: 合并腿**不再写**那个时间戳 (它归分析腿独占), 判据是**内容指纹**
#   (`analyzed_raw_hash`), 两腿谁先谁后都不会互相遮蔽。这里仍按"先分析后合并"跑 (先补
#   rule_flags 再补 structured, 日志更好读), 但 **不再依赖它正确性** —— 守卫 S5c 继续锁顺序。
rules_close() {
  local sp0 sp1 rc1 rc2
  sp0=$(rules_struct_pending)
  log "阶段6 配对腿: 结构化闭环开始 (缺 structured $sp0 行, 每次上限 $RULES_ANALYZE_MAX 行)"
  $PY -u -m vibedollar_v2.pipeline.sub_rules --missing --limit "$RULES_ANALYZE_MAX" >> "$LOG" 2>&1
  rc1=$?
  $PY -u -m scripts.merge_sub_rules --only-new >> "$LOG" 2>&1
  rc2=$?
  sp1=$(rules_struct_pending)
  log "阶段6 配对腿结束 rc=$rc1/$rc2 (结构化待补 $sp0 → $sp1; 分析腿=rule_flags/rule_evidence/rules_analysis_source/rules_analyzed_at, 合并腿=rules_json.structured)"
  return 0
}

rules_backfill() {
  # `set -u` 下必须给**每个** local 初值: 预算=0 时 for 循环一次都不跑, 但下面的
  # `rules_stamp "$i"` 仍会执行 —— 未初始化变量会直接让看守进程退出 (实测踩过同类)。
  local n=0 i=0 left=0 before=0 after=0 rc=0 sp0=0
  # ★互斥锁 (2026-09-18 P0, fail-closed): 取不到 → **整段跳过** (不抓取/不分析/不合并),
  #   下个接力循环再试。绝不"无锁照样写" —— 那正是这次要消灭的静默并发写。
  if ! rules_lock_acquire; then
    log "阶段6 **跳过**(未取得互斥锁; fail-closed —— 本循环不抓取也不写库) —— 下个接力循环再试"
    return 1
  fi
  n="${RULES_ROUNDS:-0}"
  case "$n" in ""|*[!0-9]*) n=0 ;; esac
  left=$(rules_pending)
  log "阶段6: rules 补齐 (归档批量端点) —— 待补 $left 行 (判据 WHERE ${RULES_PENDING_SQL}; 目录 $(catalog_n) 行)"
  if [ "${n:-0}" -gt 0 ] && [ "${left:-0}" != "0" ]; then
    log "阶段6 本循环预算: $n 片 × $RULES_SLICE_SUBS sub = $((n * RULES_SLICE_SUBS)) sub (≈ $((n * RULES_SLICE_SUBS / 458 + 1)) 个请求; 458 sub/请求 为 2026-09-18 实测)"
    for i in $(seq 1 "$n"); do
      before=$(rules_pending)
      [ "${before:-0}" = "0" ] && break
      $PY -u -m scripts.fetch_sub_rules --scope all --limit "$RULES_SLICE_SUBS" >> "$LOG" 2>&1
      rc=$?
      after=$(rules_pending)
      log "阶段6 切片 $i/$n: 待补 $before → $after (本片处理 $((before - after)))"
      if [ "$rc" = "3" ]; then
        rate_backoff
        log "阶段6 撞上游不可用 (rc=3) → 冷却 5 分钟 (不会冻住整个接力)"
        sleep 300
      else
        rate_good
      fi
    done
  else
    log "阶段6: 本循环不抓取 (待补 $left / RULES_ROUNDS=$n) —— 配对腿照常跑"
  fi
  left=$(rules_pending)
  if [ "${left:-0}" != "0" ]; then
    rules_stamp "${i:-0}" "${n:-0}" "$left"
    log "阶段6 **因预算到点提前结束(非完成)**: 待补 $left 行 (下个接力循环续跑); 已留 stamp $RULES_BUDGET_STAMP"
  else
    rm -f "$RULES_BUDGET_STAMP"
    log "阶段6 完成: 待补 0 (阴性缓存的 sub 不在待补集合内, 不会被反复重拉); stamp 已清"
  fi
  rules_close
  rules_lock_release          # ★成功路径也释放 (异常/被 kill 由 trap 兜)
  return 0
}

run_until_done() {                     # $1=标签, 其余=取货脚本参数
  local tag="$1"; shift
  local i rc tmp extra maxv maxr
  tmp=/tmp/_phase_${tag}.out
    maxr=$(rounds_budget "$tag")        # 切片预算 (见文件头; 纯函数, 单独可测)
  for i in $(seq 1 "$maxr"); do
    extra=""
    # 2026-09-13 修订③: C2 仍在跑 → 带 --allow-concurrent, 否则取货脚本 REFUSE(3) 空转
    if pgrep -f 'scripts.backfill_sub_catalog' >/dev/null; then
      extra="--allow-concurrent"
    fi
    $PY -u -m scripts.shallow_pool_sweep --apply --max-requests 1500 \
        --min-interval $(fetch_interval) $extra --sweep-round "$@" > "$tmp" 2>&1
    rc=$?
    cat "$tmp" >> "$LOG"
    # 完成判据 (2026-09-16 owner 决策 —— "每个在范围内的 sub 本轮至少扫过一遍"):
    #   旧判据只有"待补 sub=0"。但缺口 = target - have, 而 target 来自
    #   sub_catalog.posts_90d (C2 试拉 100 条的外推) —— 对一批 sub **高估**了真实
    #   可获取量 → 那个 0 结构上永远到不了。实测: P1 计划 79 个 hot sub / 203 请求
    #   (单轮预算 1,500 装得下), 但 88% 的取货行是"入库 0" → 看守空转到 400 轮上限,
    #   **P2 一次没跑过** (阶段5 被永久饿死)。
    #   现值取 --sweep-round: 脚本按 sub 名升序分段扫 + 游标存 pd_cursor, 扫完一遍
    #   打印"[P] 本轮扫完"。P2 计划 8,409 请求 (> 单轮 1,500) → 需 ~6 轮推进,
    #   游标保证这 6 轮互不重叠 (优先级序下高优 sub 恒在队首, 队尾永远到不了)。
    if grep -q '待补 sub=0' "$tmp"; then
      log "$tag 完成 (无缺口)"
      return 0
    fi
    if grep -q '本轮扫完' "$tmp"; then
      log "$tag 完成 (计划内 sub 已全部扫过一遍 — 轮转判据)"
      return 0
    fi
    if grep -q 'REFUSE' "$tmp"; then
      log "$tag 被 REFUSE (C2 在跑) → 20 分钟冷却 (轮次 $i)"
      sleep 1200
    elif [ "$rc" = "3" ]; then
      log "$tag 撞 429 → 冷却 20 分钟 (轮次 $i)"
      rate_backoff
      sleep 1200
    else
      log "$tag 轮次 $i 结束 rc=$rc, 10s 后继续"
      rate_good
      sleep 10
    fi
  done
  if [ "$maxr" -lt 400 ]; then
    # 切片结束 (非真完成) —— 必须显式说清楚, 否则"被预算截断"看起来跟"跑完了"一样
    # (2026-09-15 C6 那次的教训: 静默截断 = 另一种看不见的降级)。
    log "$tag **切片结束** (本循环预算 $maxr 轮用尽, 非真完成) — 游标已落盘, 下个接力循环从断点续"
  else
    log "$tag 达到轮次上限 ($maxr 轮), 接力停止"
  fi
  return 1
}

log "=== 接力看守启动 (pid $$) · 阶段: C2 → C6 → rules补齐 → C2' → P1 → P2 · 门控=在用 sub / 预算 ${WAIT_C2_MAX_ROUNDS} 轮 ==="
log "阶段6 预算: rules 每循环 $((RULES_ROUNDS * RULES_SLICE_SUBS)) sub ($RULES_ROUNDS 片 × $RULES_SLICE_SUBS; 实测 458 sub/请求) — 调 RULES_ROUNDS 可改"
log "取货节奏: --min-interval $(fetch_interval)s (阶梯 $FETCH_RATE_STEPS, 当前第 $(( $(rate_step) + 1 )) 档; 撞 429 自动降档)"
wait_c2
c6_enumerate
# 2026-09-18 (owner: "全目录的 sub rules 必须自动补齐, 随 sub_catalog 更新自动跟进") →
# 阶段6 rules 补齐**紧跟 C6**: 只有 C6 在往目录加新行, 而它的枚举端点不带 rules →
# 新行 rules_json 恒 NULL; 这里补完, 下一阶段(C2' 体检/P1/P2) 的消费侧就有规则可读。
rules_backfill
c2_rerun
# 2026-09-16 (owner 决策): **P1 也按「在用」门控**。
#   原来跑的是 `--tier all` —— 会把 catalog 里**从未产生过任何候选**的 tail sub
#   (实测 15,413 个, 占 P1 待补的 **97%**)也逐个补到 3000 帖, 合计 **612.9 万帖 ≈ 49 小时**;
#   而 C6 还在不停往目录加 sub (当日 98,631 → **139,231**) → 「待补 sub=0」永远到不了
#   → `run_until_done P1` 一直循环 → **阶段5 P2 永远排不上**(实测: P1 已循环 3 轮,
#   P2 一次都没跑过)。
#   这同时是**接力自身的口径不一致**: 阶段1(C2) 早就按看守里那条 `IN_USE_SQL` 门控了,
#   唯独 P1 没有。
#   tier 定义 (见 shallow_pool_sweep.plan): hot = `product_sub_list`(我们在监控的 sub)
#   ∪ 近 7 天有交付的 sub —— 即真正的服务面。tail/warm 留作后续按需扩面。
# 2026-09-16 续 (上一版只改了 tier, **不够** —— 判据本身也要改):
#   tier=hot 把 P1 计划压到 79 个 sub (实测 203 请求, 单轮预算装得下), 但
#   88% 的取货行是"入库 0": 缺口 = target - have, target 来自 posts_90d 的外推,
#   对一批 sub 高估了真实可获取量 → `待补 sub=0` 仍然结构上不可达 →
#   P1 从 11:20 起已空转 13+ 轮, 每轮 79 sub / 204 请求, P2 一次没跑过。
#   现由 run_until_done 传 `--sweep-round` + 认"[P] 本轮扫完"为完成 (见该函数注释)。
log "阶段4: P1 浅池达标 (轮转扫一遍; tier=hot —— 只补在用的 hot 档)"
run_until_done P1 --tier hot
# 2026-09-16 (owner: "把 --cap-hot 也拿掉"): P2 不再有独立目标帽 —— 与 P1 **同一套**
#   目标口径 (帖 min(posts_90d, 分档帽 300/800/1500) / 评论同帽), hot 只决定**优先级与范围**。
#   原因: --cap-hot 3000 会让 hot 档"拉 3000、留档位帽" = 拉了又删 (实测非 deep 的 132 个
#   hot sub / 234,149 行 属于此类), 且是"帖/评一套机制"之外的最后一处两套。
# 2026-09-17 (owner: "P2按全目录口径的计划"): P2 **不再只跑 hot**, 改成 `--tier all` ——
#   全目录口径 = 37,026 个 sub / 帖 76,956 + 评 243,448 = **320,407 请求 ≈ 9.5 天**一轮。
#   为什么: 评论面只覆盖 hot ∪ 锚点 (实测 ~448 个 sub, 水位 1.1%) —— 扩面必须扫全目录;
#   P1 保持 `--tier hot` (它只补帖; hot = 真正的服务面, 见上面那段)。
#   ⚠️ 一轮很长, 但游标落在 pd_cursor (键 sweep_cur:all:both), **每完成一个 sub 落一次盘**
#      → 中途重启/换阶段都不丢进度, 下个循环从游标处续。
#   ✅ 2026-09-17 (owner: "加"): 给 P2 加了**切片预算** P2_MAX_ROUNDS=24 (≈1 天/循环) ——
#      阶段5 跑满 24 轮就收尾 (游标落盘), 接力回到阶段1 让 C2 继续量体, 下个循环从断点续;
#      不加这个, C2 要等 9.5 天才跑得上, 而**没量体**的 9.6 万行不进 P2 计划 → 全目录收敛不了。
#      tick 腿 (P1-1) 不在接力里 → hot/warm 的新鲜度不受影响。
log "阶段5: P2 深池 (轮转扫一遍; tier=all 全目录口径 —— 帖评同一套分档帽 300/800/1500)"
run_until_done P2 --tier all --both
log "=== 接力全部完成 (目录 $(catalog_n) 行) ==="
