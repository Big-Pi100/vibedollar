#!/usr/bin/env python3
"""C6 停滞带的**解卡**守卫 (2026-09-2x owner 报 "2/8 带停滞")。

实测根因 (线上 2026-09-20, /subreddits/search @2018-01, 两个停滞带 50-100 / 500-5k):
    窗 180d -> HTTP422 {"error":"Timeout. Maybe slow down a bit"} (3.8s)
    窗 30d  -> 422 / 200 (看带)
    窗 7d   -> **200 + 25 行** (1.6~1.7s)
    窗 1d   -> 200 + 10~23 行
    窗 6h/1h/10m -> 200 但**合法地 0 行**
旧代码三处让它永远卡住:
  (1) _get 对 422 **睡 15s** 再重试 -> 一次失败 ~23s, 60s 时间片只塞得下 2 次;
  (2) 首次加窗用 **180 天** -- 恰好是被上游拒绝的那个宽度; 折半要 5+ 次才到 7d, 片内走不完;
  (3) **收窄后的空窗被当成带末端** (done=True) -> 既可能把没扫完的带标成完成,
      也让"7d 窗里有行"这条唯一能推进的路走不到。
实测修复后同一调用 (看守原样: timeout 60 ... --band X --pages 1600 --interval 3.0):
    50-100  pages=3 catalog 158715->158911 (+196) cursor 1515647906->1517244240
    500-5k  pages=2 catalog 158911->159137 (+226) cursor 1516591758->1517832121

本守卫钉住三处修法 + 告警文案的归因 (owner 要求"文案要能归因")。

跑法: python tests/test_c6_window_unstick.py
"""
from __future__ import annotations

import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))   # ops_check 内部 import vibedollar_v2
FAILS = []


def ck(cond, label, detail=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + label
          + ((" -- " + str(detail)) if (detail and not cond) else ""))
    if not cond:
        FAILS.append(label)


def src(rel):
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


SC = src("scripts/sub_catalog.py")
OC = src("scripts/ops/ops_check.py")


def t_sleep():
    print("== (1) 422 不再睡 15s (它是[查询太宽]的超时, 不是限流) ==")
    ck("time.sleep(15)" not in SC, "(1)a 源码里没有 time.sleep(15)")
    blk = SC.split('if "422" in str(e):')[1][:700]
    ck("time.sleep(1)" in blk, "(1)b 422 分支里是短睡 (1s)", blk[:80])
    ck("Timeout. Maybe slow down a bit" in blk or "查询区间太宽" in blk,
       "(1)c 注释写明 422 的真实语义")


def t_win0():
    print("== (2) 首次加窗宽度 = 7 天 (实测被上游接受且满页) ==")
    ck('os.environ.get("CATALOG_WINDOW_SECONDS", 604800)' in SC, "(2)a 默认 _WIN0 = 604800 (7d)")
    ck('os.environ.get("CATALOG_WINDOW_SECONDS", 15552000)' not in SC,
       "(2)b 逆测: 默认值不再是 180 天 (注释里的历史 15552000 保留)")
    ck("604800" in SC, "(2)c 7 天默认在位")


def t_empty_window():
    print("== (3) 收窄后的空窗 != 带末端 (跳过空窗, 游标必推进) ==")
    blk = SC.split('if d and not d.get("data") and not d.get("error"):')[1][:2400]
    ck("if win_end and win_end > after:" in blk, "(3)a 先判[是否是收窄后的窗]")
    ck("after = win_end" in blk and "win_end = 0" in blk,
       "(3)b 跳过空窗 = 游标推进到 win_end (asc 语义不丢行)")
    ck("continue" in blk, "(3)c 跳过空窗后继续扫 (不 break)")
    ck("catalog_band_progress(band, after, 0)" in blk, "(3)d 空窗推进也刷 last_progress_at")
    ck("本页 0 入库 (窄窗无行" in blk, "(3)e 打一条[本页]行 -- 看守按它计页数")
    ck("done = True" in blk.split("if win_end and win_end > after:")[-1],
       "(3)f 无窗空应答仍判带末端 (保留原语义)")


def t_alert_wording():
    print("== (4) 告警文案必须归因 (不许无根据地说[轮转没喂到]) ==")
    ck("— 轮转没喂到这些带" not in OC and "点名 (轮转没喂到这些带)" not in OC,
       "(4)a 逆测: 旧的无根据断言已从**告警文案/docstring**里删除")
    ck("def c6_stale_level(stale_n, total, running, npass, w_h, src=\"rhythm\", refused_n=0):" in OC,
       "(4)b 判级函数接受 refused_n (来自 locked 戳)")
    ck("_stale_names" in OC and "_stale_refused" in OC,
       "(4)c 调用方把[停滞带 与 locked 戳]的交集算出来喂进去")
    ck("其中 %d 个带被上游拒绝 (upstream_refused: 页数 0 / 422-timeout)" in OC,
       "(4)d 有归因时的文案")
    ck("逐带原因见 _pool_phase.log 的 C6 轮次行" in OC,
       "(4)e 无归因时如实指路 (不自造原因)")
    ck("该戳是当时的状态快照" in OC,
       "(4)f 戳与当前状态不一致时明确说明 (当前 0 个就不像实时故障)")
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("oc_probe", ROOT / "scripts/ops/ops_check.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        lvl, msg, _ = m.c6_stale_level(2, 8, True, 2, 9.6, "rhythm", refused_n=2)
        ck(lvl == "\U0001F7E1" and "上游拒绝" in msg and "轮转没喂到" not in msg,
           "(4)f 有归因: 文案归给上游", msg)
        lvl2, msg2, _ = m.c6_stale_level(2, 8, False, 2, 9.6, "rhythm", refused_n=0)
        ck(lvl2 == "\U0001F7E1" and "轮次行" in msg2, "(4)g 无归因: 指路日志", msg2)
    except Exception as exc:  # noqa: BLE001
        ck(False, "(4)h 能 import ops_check 并调用纯函数", repr(exc)[:120])


def main():
    t_sleep()
    t_win0()
    t_empty_window()
    t_alert_wording()
    print()
    if FAILS:
        print("FAILED %d:" % len(FAILS))
        for x in FAILS:
            print("  - " + x)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
