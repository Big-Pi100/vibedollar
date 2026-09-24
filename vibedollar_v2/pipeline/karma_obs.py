#!/usr/bin/env python3
"""**可观测 karma 监控** (2026-09-24 owner: "能监控账号的 karma 值变化吗" → 批准做 1+2, 明确不做 OAuth)。

三条路的实测结论 (写在这里, 免得下次再问一遍):
  · Reddit 官方 /user/<name>/about.json → **对本机 403** (与 sub_rules.py 的注释一致; 要 OAuth 应用凭证,
    owner 2026-09-24 明确"3 就不做了");
  · 档案 /api/users/search?author=X → **有** comment_karma / post_karma, 但是**一次性聚合快照**:
    实测所有用户 (含 spez) 的 comment_stats_updated_at 都是 **2025-03-25** (距今 548 天), 且覆盖不全
    (4 个活跃作者里 1 个查无此人) → **不能当变化监控** (数字根本不会动 = 既误报又漏报);
  · 我们自己评论的赞数 (养号 6 小时复查 + 触达 T+24h/72h/7d) → **持续刷新** = 账号 karma 增长的**下界** ✅
    本模块监控的就是它: "**我们观测到的赞**"。

两条曲线 (同一张 account_karma_log, 用 source 区分):
  · source='self'     用户自报总 karma (他在账户页保存档案时记一笔 —— 靠用户更新);
  · source='observed' 我们观测到的赞 (养号 + 触达评论 score 之和) —— **每日快照**, 机器自己记。

口径纪律: 两个数**不是一回事** —— 总分包含他所有历史活动, 我们只算"我们知道的那些评论"。
界面/回执必须**分开显示**, 并写清差异 (不许把观测值当总分)。
"""
from __future__ import annotations

import time

OBSERVED = "observed"
SELF = "self"


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _conn():
    from vibedollar_v2.pipeline.metrics import _conn as _c
    return _c()


def observed(api_key: str, conn=None) -> dict:
    """我们**观测到的赞** (= karma 增长下界): 养号评论 score 之和 + 触达评论 outreach_score 之和。

    只算**带证据的行**: 养号看 comment_id 非空, 触达看 outreach_comment_id 非空 (§3.14 同口径 ——
    声明/待确认不算)。
    """
    own = conn is None
    try:
        c = conn or _conn()
    except Exception:  # noqa: BLE001
        return {"warmup_karma": 0, "outreach_karma": 0, "total": 0,
                "warmup_n": 0, "outreach_n": 0, "last_at": None, "error": "db"}
    out = {"warmup_karma": 0, "outreach_karma": 0, "total": 0,
           "warmup_n": 0, "outreach_n": 0, "last_at": None}
    # ⚠️ 聚合列**必须显式 AS 别名**: PG 会把 COALESCE(SUM(..),0) 命名为 coalesce、SUM(CASE..) 命名为 sum
    #   —— 靠这种隐式名字读值, 换一条 SQL 就静默变 0 (读数是 0 还是"没读到"分不出来)。
    try:
        # ⚠️ 求和**也要按证据行过滤**: 只写 SUM(score) 会把"声明/待确认"那些行的分数也算进来,
        #   与下面 n_rows 的口径 (§3.14) 就不一致了 —— 一个数是"带证据的赞", 另一个数是"带证据的条数",
        #   两者必须同口径, 否则界面上的均值/下界都是错的。
        r = c.execute("SELECT COALESCE(SUM(CASE WHEN COALESCE(comment_id,'')<>'' "
                      "THEN COALESCE(score,0) ELSE 0 END),0) AS karma_sum, "
                      "  SUM(CASE WHEN COALESCE(comment_id,'')<>'' THEN 1 ELSE 0 END) AS n_rows, "
                      "  MAX(checked_at) AS last_at FROM warmup_log WHERE api_key=?",
                      (api_key,)).fetchone()
        d = dict(r) if r else {}
        out["warmup_karma"] = int(d.get("karma_sum") or 0)
        out["warmup_n"] = int(d.get("n_rows") or 0)
        out["last_at"] = str(d.get("last_at") or "")[:19] or None
    except Exception:  # noqa: BLE001
        pass
    try:
        r = c.execute("SELECT COALESCE(SUM(CASE WHEN COALESCE(outreach_comment_id,'')<>'' "
                      "THEN COALESCE(outreach_score,0) ELSE 0 END),0) AS karma_sum, "
                      "  SUM(CASE WHEN COALESCE(outreach_comment_id,'')<>'' THEN 1 ELSE 0 END) AS n_rows, "
                      "  MAX(outreach_checked_at) AS last_at FROM delivered_log WHERE api_key=?",
                      (api_key,)).fetchone()
        d = dict(r) if r else {}
        out["outreach_karma"] = int(d.get("karma_sum") or 0)
        out["outreach_n"] = int(d.get("n_rows") or 0)
        _la = str(d.get("last_at") or "")[:19]
        if _la and (not out["last_at"] or _la > out["last_at"]):
            out["last_at"] = _la
    except Exception:  # noqa: BLE001
        pass
    out["total"] = out["warmup_karma"] + out["outreach_karma"]
    return out


def snapshot(api_key: str, conn=None, force: bool = False) -> dict:
    """记一条 **observed** 快照 (幂等: 同一天同值不重复写; force=True 强制写)。

    为什么按"值变了才写": 趋势看的是变化, 每天一条相同的 0 只是噪声; 但**当天第一条**总要写
    (否则"今天有没有动"就没有基线)。
    """
    own = conn is None
    try:
        c = conn or _conn()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:80]}
    try:
        o = observed(api_key, c)
        today = time.strftime("%Y-%m-%d")
        last = c.execute(
            "SELECT karma, substr(ts,1,10) AS d FROM account_karma_log "
            "WHERE api_key=? AND source=? ORDER BY id DESC LIMIT 1", (api_key, OBSERVED)).fetchone()
        ld = dict(last) if last else {}
        if (not force) and ld and int(ld.get("karma") or 0) == int(o["total"]) \
                and str(ld.get("d") or "") == today:
            return {"ok": True, "written": False, "karma": int(o["total"]), "observed": o}
        c.execute("INSERT INTO account_karma_log (api_key, karma, account_age_days, ts, source) "
                  "VALUES (?,?,?,?,?)", (api_key, int(o["total"]), 0, _now(), OBSERVED))
        c.commit()
        return {"ok": True, "written": True, "karma": int(o["total"]), "observed": o}
    except Exception as e:  # noqa: BLE001
        print("[karma_obs] 快照失败 %s: %r" % (str(api_key)[:18], e), flush=True)
        return {"ok": False, "error": str(e)[:100]}
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def daily_snapshot_all(limit: int = 300) -> dict:
    """给"有养号或触达评论"的账号各记一条当日 observed 快照 (调度每日腿调用)。

    只挑**有证据行**的账号: 没有任何评论的账号记 0 没有信息量。
    """
    own = True
    try:
        c = _conn()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:80], "written": 0}
    keys: list = []
    try:
        keys = [str(dict(r).get("api_key")) for r in c.execute(
            "SELECT api_key FROM warmup_log WHERE COALESCE(comment_id,'')<>'' "
            "UNION SELECT api_key FROM delivered_log WHERE COALESCE(outreach_comment_id,'')<>'' "
            "LIMIT ?", (int(limit),)).fetchall()]
    except Exception:  # noqa: BLE001
        keys = []
    written = 0
    for k in keys:
        try:
            if snapshot(k, c).get("written"):
                written += 1
        except Exception:  # noqa: BLE001
            continue
    try:
        c.close()
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "accounts": len(keys), "written": written}


def series(api_key: str, days: int = 90, conn=None) -> dict:
    """两条曲线的**窗口 + 增量** (账户页用): 自报 / 观测, 各自最近值、7 天与 30 天增量、观测 sparkline。"""
    own = conn is None
    try:
        c = conn or _conn()
    except Exception:  # noqa: BLE001
        return {"self": [], "observed": []}
    out: dict = {"self": [], "observed": [], "days": int(days)}
    try:
        # 窗口在 **Python 里**算 (ts 是 'YYYY-MM-DD HH:MM:SS' 文本, 字典序即时间序):
        #   不用 PG 的 interval 语法 —— 那样 sqlite 夹具跑不了, 而"两条曲线会不会串"这种逻辑
        #   只有真跑一遍才靠得住 (守卫 1bg 就是这么验的)。
        _cut = time.strftime("%Y-%m-%d %H:%M:%S",
                             time.localtime(time.time() - max(1, int(days)) * 86400))
        rows = c.execute(
            "SELECT source, ts, karma FROM account_karma_log WHERE api_key=? AND ts >= ? "
            "ORDER BY id ASC", (api_key, _cut)).fetchall()
        for r in rows:
            d = dict(r)
            src = str(d.get("source") or SELF)
            key = OBSERVED if src == OBSERVED else SELF
            out[key].append({"ts": str(d.get("ts"))[:16], "karma": int(d.get("karma") or 0)})
    except Exception:  # noqa: BLE001
        pass
    finally:
        if own:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass

    def _delta(pts, day_lo, day_hi):
        """窗口增量: 取窗口内最早与最新两点之差 (点少就回 None, 不硬编 0)。"""
        if len(pts) < 2:
            return None
        return int(pts[-1]["karma"]) - int(pts[0]["karma"])

    for k in (SELF, OBSERVED):
        pts = out[k]
        out[k + "_n"] = len(pts)
        out[k + "_last"] = (pts[-1] if pts else None)
        out[k + "_delta"] = _delta(pts, 0, days)
    out["observed_spark"] = [p["karma"] for p in out[OBSERVED][-8:]]
    return out
