"""领取排序口径 (缺口#1, 2026-09-19) —— `vibe_leads` 候选领取顺序的**单一真源**。

本模块是**纯函数/常量** (无 DB/IO), 便于单测 —— 同 `billing.py` 的做法。
领取语句 `claim_sql()` / Python 复排 `order_rows()` 都从这里出, 守卫测试跑**同一份
SQL 文本** (sqlite 便携装置), 线上 PG 端到端见远程脚本。

## 问题 (实测, `docs/e2e-product-flow-report-20260918.md` §P9 末条)
原排序 = `ORDER BY score DESC`, 而 `lead_pool.score` 对 `status='new'` 的候选
**恒为 0** (G5: 0 是「未预评分」哨兵; `product_match` 入池时硬编码 0 —— 帖行与
评论行都是)。0 与 0 之间**没有 tiebreak**, PG 只保证"在当前计划下稳定", 不承诺
任何业务语义 → 某些 subreddit 的候选被整体排到物理序末尾。上一轮验收实测:
要够到 `r/Entrepreneur` 风格场景, **多花了 ~100 条领取** (`leads_used` 34→156)。
这不是"随机", 而是**稳定偏斜 = 饿死**: 每个 sub 的候选都在, 但领取方必须先消化
别的 sub 的全部候选。

## 修法 (确定性 + 跨 sub 公平 + 可解释)
```
WITH pool AS (           -- ① 排序基集: 在飞池 (new + sent), 名次在领取间**稳定**
  SELECT ..., row_number() OVER (PARTITION BY <sub_key> ORDER BY id) AS rr
  FROM lead_pool WHERE <订阅作用域> AND status IN ('new','sent') AND <交付性过滤>),
cand AS (                -- ② 真正可领的 (new / web 领回), 按轮转号取前 N
  SELECT id, rr, ... FROM pool WHERE <可领谓词>
  ORDER BY rr ASC, score DESC, <sub_key> ASC, id ASC LIMIT ?)
UPDATE lead_pool SET status='sent', ... RETURNING ..., rr
```
1. **轮转号 rr (第一层)**: sub 内部按 id 排号 → 第 1 轮取每个 sub 的第 1 条,
   第 2 轮取每个 sub 的第 2 条 …… **任何 sub 的首个可领候选都落在前 `n_subs` 行内**
   (硬保证, 与 score / 物理序无关)。
2. **score DESC (第二层)**: 同一轮内高分优先 —— "每个 sub 的**最好**那条"按分排。
   全局最高分那条仍在第 1 位。
3. **sub_key ASC**: 同一轮内按社区名分组, 输出可读。
4. **id ASC (末层)**: id 是主键 → **全序**。同参数两次调用顺序逐字节一致 (可判伪)。

### ⚠️ 为什么排序基集必须含 `status='sent'` (最容易被"优化"掉的一行)
若轮转号只对**当前可领** (status='new') 的行计算, 每领走一批, 该 sub 剩下的行
名次**整体前移**, 下一批里它又是 rr=1 —— 于是字母序靠前的 `limit` 个 sub 会
**批批霸占** 名额, 目标 sub 直到它们耗尽才轮到 (实测 sqlite: 6 sub × 8 条,
limit=2 时末位 sub 要第 17 批才到; 这跟没修一样)。把已 `sent` 的行留在基集里
(它们不再可领, 但**占住名次**) → 名次在批次间稳定, 轮转才真正生效 (末位 sub
第 3 批即到)。`tests/test_lead_order_fairness.py` 有这条的逆测。
终态 (delivered/rejected/closed) 不进基集: 它们已出货, 不该再占用轮转名额。

### 为什么公平层在 score 之前 (与"第一层 score DESC"的建议不同)
若 `score DESC` 领衔, 只要**一个 sub 独占**足够多的高分候选, 别的 sub 仍被整体
排在后面 —— 饿死只是从"score=0 的并列"挪到"分差"上, 依然无界。公平是产品要求
(某些 sub 长期领不到 = 订阅表面有货实则残废), score 只是 sub **内部**质量信号。
当前数据下 `score` 对 new 候选恒 0, 两种写法结果**完全相同**; 而一旦有预评分,
本写法是严格更优的。

### 为什么响应要 Python 复排 (`order_rows`)
PG 的 `UPDATE ... RETURNING` **不保证**与 CTE 的 ORDER BY 同序 → 响应数组顺序
必须自己按同一个键复排, 否则 `order_by` 口径与真实顺序打架。rr 随 RETURNING
一起回传 (第 14 列), 所以复排用的是**全局**轮转号, 不是"返回子集内的名次"
(后者会跨 sub 排错)。

### 已知边界 (本模块不处理)
- `lead_pool.subreddit` 自身仍有 `r/xxx` 前缀漂移 (缺口#4, 本轮不修):
  `r/Foo` 与 `Foo` 会被当成两个轮转分区。不影响饿死防护。
- `score` 层对"同分的海量候选"没有任何作用 —— 这正是当前常态, 也是轮转层存在的
  原因。
"""

from __future__ import annotations

# 轮转分区键 (SQL): 大小写/空白归一, NULL 归 ''。
SUB_KEY_SQL = "COALESCE(lower(btrim(subreddit)), '')"

# 排序基集 (在飞池): 领取把 new→sent, 行**留在基集里占名次** → 轮转跨批稳定。
# 终态 delivered/rejected/closed 不在其中 (已出货, 不再占轮转名额)。
RANK_BASIS_SQL = "status IN ('new','sent')"

# 轮转号列 (窗口函数): 每个 sub 内部按 id 排号 (**兼容保留** —— 新鲜层见 rank_col_sql)。
RANK_COL_SQL = "row_number() OVER (PARTITION BY " + SUB_KEY_SQL + " ORDER BY id)"

# ── 新鲜层 (2026-09-24 owner: "互动最关键的是帖子发出后 10 分钟内…我们的帖池都是老贴") ──
# 实测: 交付的线索 p50 帖龄 **14.6 天** (≤10 分钟 0 条), 但**数据源不慢** —— 全站最新帖入库只要
#   0.3 分钟; 在订阅的 188 个 sub 里, 命中活跃关键词且"发帖 10 分钟内"就到手的 = **13 条/小时**。
#   真凶是**交付排队**: 轮转号按 id 升序 (id ≈ 入池顺序) = 每个 sub 内 FIFO, 而池子里绝大多数是
#   历史回填帖 (一次匹配把 30-90 天 window 全灌进来) → 新帖排在几千条老帖后面。
# 修法 (不破坏公平轮转): 轮转号改成 **sub 内"新鲜优先"** ——
#     ORDER BY (新鲜?0:1) ASC, id ASC
#   同一 sub 里最新那批先占 rr=1..k, 于是**下一批交付**就轮到它们; 跨 sub 的公平保证不变
#   (每轮仍是每个 sub 各取一条 → 谁也不会饿死)。新鲜 = post_utc (发帖时间) 落在窗口内;
#   post_utc=0 (老行/未回填) 一律算"不新鲜" → 历史积压维持原 FIFO 行为。
FRESH_WINDOW_SEC = 7200          # 「新鲜」= 发帖 ≤2 小时 (拿到手就能抢互动窗口)


def fresh_rank_sql(cutoff: int | None = None) -> str:
    """轮转层内的**新鲜优先**表达式 (0=先, 1=后); 无 cutoff → 恒 1 = 旧行为 (纯 id 序)。"""
    if not cutoff:
        return "1"
    return ("CASE WHEN COALESCE(post_utc, 0) >= %d THEN 0 ELSE 1 END" % int(cutoff))


def rank_col_sql(cutoff: int | None = None) -> str:
    """轮转号 (单一真源): sub 内 **新鲜优先 + id 稳定序**。"""
    return ("row_number() OVER (PARTITION BY " + SUB_KEY_SQL
            + " ORDER BY " + fresh_rank_sql(cutoff) + " ASC, id ASC)")


def fresh_cutoff(now=None, window: int = FRESH_WINDOW_SEC) -> int:
    """新鲜窗口下界 (epoch 秒) —— 调用方算好传给 claim_sql (SQL 里不留时间函数, 便于守卫测试)。"""
    import time as _t
    return int((now if now is not None else _t.time()) - max(1, int(window)))




# cand 的 ORDER BY (单一真源)。
LEAD_ORDER_SQL = "rr ASC, score DESC, " + SUB_KEY_SQL + " ASC, id ASC"

# RETURNING 列序契约: 第 0–12 列 = 既有调用方 (posts_out / _kept / n_bill) 认的
# 顺序, **不可改**; 第 13 列 = rr (轮转号, 仅响应复排用); 第 14 列 = track_type。
RANK_IDX = 13
TRACK_IDX = 14      # COALESCE(track_type,'outreach') —— 领取端分流计费/回执用
RETURNING_COLUMNS = (
    "lead_pool.id, lead_pool.url, lead_pool.title, lead_pool.body,"
    " lead_pool.subreddit, lead_pool.score, lead_pool.reason, lead_pool.intent,"
    " lead_pool.created_at, lead_pool.kw, lead_pool.comment_id, lead_pool.kw_type,"
    " (SELECT fca0 FROM cand c WHERE c.id=lead_pool.id),"
    " (SELECT c.rr FROM cand c WHERE c.id=lead_pool.id),"
    # 2026-09-24 (归一化深度 2): 第 15 列 = track_type ('outreach' / 'warmup') —— 领取端据此
    #   分流回执与**计费口径** (养号按"发出的评论"计, 见 pipeline/warmup_sub.py)。
    #   ⚠️ 加列必须同时改 mcp_server.vibe_leads 的解包 (见本文件 RETURNING 末尾的事故注释);
    #   t_returning_contract 守卫会静态比对列数与解包元数。
    " COALESCE(track_type, 'outreach')"
)
# ⚠️ 2026-09-24 事故 (自伤, 已修): 这行曾在末尾追加 ", post_utc" (当时想顺手把发帖时间回传调试),
#   而 vibe_leads 的解包元数是**写死的 14** → 线上每次领取都 ValueError (too many values to unpack),
#   客户拉不到线索约 1 小时。结论: **RETURNING 列数 = 消费者解包元数** 是跨文件契约,
#   改这里必须同时改解包; 新鲜层**不需要**这一列 —— 新鲜度已经编码在 rr 里 (rank_col_sql)。
#   守卫 test_lead_order_fairness.py::t_returning_contract 现在会静态比对两边元数。

# 人类可读口径 (响应 order_by 字段)。
ORDER_BY = ("round_robin(subreddit by id) ASC, score DESC, "
            "lower(btrim(subreddit)) ASC, id ASC")

# 同一口径的机器可读拆解 (响应 order_by_keys 字段)。
ORDER_KEYS = [
    {"key": "round_robin_rank", "dir": "asc", "expr": RANK_COL_SQL,
     "basis": "status IN ('new','sent') (在飞池; 领取后仍占名次 → 跨批稳定)",
     "why": "跨 sub 公平: 每个 sub 的第 k 条排在第 k 轮 (硬保证首个可领候选在前 n_subs 行)"},
    {"key": "score", "dir": "desc", "expr": "score",
     "why": "同一轮内高分优先 (当前 new 候选 score 恒 0, 本层并列)"},
    {"key": "subreddit", "dir": "asc", "expr": SUB_KEY_SQL,
     "why": "同一轮内按社区名分组, 输出可读"},
    {"key": "id", "dir": "asc", "expr": "id",
     "why": "主键 → 全序; 同参数两次调用顺序完全一致 (可判伪)"},
]


def claim_sql(scope_filter: str, claimable: str, claimable_p: str,
              fresh_cutoff: int | None = None) -> str:
    """完整领取语句 (原子: 选批 + 标记 sent + 首领时间 + RETURNING)。

    三个过滤片段由调用方拼入 (都不含用户输入; `sub_id=? / api_key=?` 必须在前):
      · `scope_filter` —— 订阅作用域 + `RANK_BASIS_SQL` + 交付性/竞品过滤;
      · `claimable`    —— pool 之上的可领谓词 (引用 status/claimed_by);
      · `claimable_p`  —— 同一谓词的**目标表限定**版 (UPDATE 外层并发复核)。

    占位符顺序: `sub_id, api_key, <scope_filter 其余>, LIMIT, sent_at, claimed_by, 首领时间`。
    兼容 sqlite (守卫测试) 与 PG: **不用 UPDATE 别名** (sqlite RETURNING 不认别名列),
    统一 `lead_pool.` 限定。
    """
    return (
        "WITH pool AS ("
        " SELECT id, first_claimed_at, score, subreddit, status, claimed_by,"
        " " + rank_col_sql(fresh_cutoff) + " AS rr"
        # 2026-10-19: 养号功能下线（见 docs/mcp-tool-consolidation-plan-20261019.md §4.6）。
        #   track_type 在本文件里一直是**返回列**（TRACK_IDX=14），WHERE 里**从没过滤过** ——
        #   领取端只是靠它分流计费口径。养号下线后如果不加这道过滤，
        #   lead_pool 里存量的 92,017 条 track_type='warmup' 会**混进正常线索领取**，
        #   用户花钱领到的"客户线索"可能是养号社区的梗图帖。
        #   保留第 14 列不动（RETURNING 列数 = 解包元数 的契约不受影响），只让 warmup 行选不出来。
        " FROM lead_pool WHERE " + scope_filter +
        " AND COALESCE(track_type,'outreach')='outreach')"
        " , cand AS ("
        " SELECT id, rr, COALESCE(first_claimed_at,'') AS fca0 FROM pool"
        " WHERE " + claimable +
        " ORDER BY " + LEAD_ORDER_SQL + " LIMIT ?)"
        " UPDATE lead_pool SET status='sent', sent_at=?, claimed_by=?,"
        " first_claimed_at = CASE WHEN"
        "   (SELECT fca0 FROM cand c WHERE c.id=lead_pool.id) = '' THEN ?"
        "   ELSE lead_pool.first_claimed_at END"
        " WHERE lead_pool.id IN (SELECT id FROM cand) AND " + claimable_p +
        " RETURNING " + RETURNING_COLUMNS
    )


def sub_key(subreddit) -> str:
    """与 SQL 的 `SUB_KEY_SQL` 逐字节一致的分区键 (Python 侧复算用)。"""
    return (subreddit or "").strip().lower()


def round_robin_rank(ids_by_sub) -> dict:
    """`{sub_key: [id, ...]}` → `{id: 轮转号}` (无 rr 列时的兜底复算)。"""
    out = {}
    for ids in ids_by_sub.values():
        for rank, lid in enumerate(sorted(int(x) for x in ids), 1):
            out[lid] = rank
    return out


def order_rows(rows):
    """按领取口径重排 RETURNING 的候选行 (与 SQL 的 ORDER BY 同序)。

    优先用第 `RANK_IDX` (13) 列的**全局轮转号** (SQL 原样返回, 唯一正确来源);
    行里没有该列时 (老调用/纯 Python fixture) 退化为"返回子集内复算"。
    """
    if not rows:
        return []
    rr = {}
    if len(rows[0]) > RANK_IDX:
        for r in rows:
            try:
                rr[int(r[0])] = int(r[RANK_IDX] or 0)
            except Exception:  # noqa: BLE001 — 脏 rr 按 0, 不因排序炸领取
                rr[int(r[0])] = 0
    else:
        by_sub = {}
        for r in rows:
            by_sub.setdefault(sub_key(r[4]), []).append(int(r[0]))
        rr = round_robin_rank(by_sub)

    def _k(r):
        try:
            sc = int(r[5] or 0)
        except Exception:  # noqa: BLE001 — score 脏值按 0 处理
            sc = 0
        return (rr.get(int(r[0]), 0), -sc, sub_key(r[4]), int(r[0]))

    return sorted(rows, key=_k)


def order_note(n_batch: int, n_subs: int) -> str:
    """交付批次的排序说明 (响应 order_note) —— 让 agent 知道"为什么先给这些"。"""
    if n_batch <= 0:
        return "本批无候选。排序口径: " + ORDER_BY
    if n_subs <= 1:
        fair = "本批只覆盖 1 个社区, 轮转层无跨 sub 效果; 顺序由 score DESC, id ASC 决定。"
    else:
        fair = ("本批覆盖 %d 个社区: 轮转层保证每个社区的首个可领候选都落在前 %d 行内"
                "(旧排序 score DESC 无 tiebreak, 某些社区会被整体沉底/饿死)。"
                % (n_subs, n_subs))
    return ("领取顺序 = " + ORDER_BY + " —— " + fair +
            " score 为 null/0 表示未预评分, 此时 score 层并列, 顺序完全由轮转+sub+id 决定。")
