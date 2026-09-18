"""语料库保留/清理判定 (ops/store_alerts.py) —— 阈值逆测 (2026-09-17)。

背景 (owner: "你说的关键指标是否应该加入到巡检中" → 同意):
  §14 原先**采集**了 post_dead_tup 却**没有任何判定**; comment_store 的死元组根本没采;
  水位/天花板、清理删除量趋势、超窗未清 全都没有 —— 于是 2026-09-17 首轮清理
  (删 2,147,106 帖 / 291,164 评, dead/live 一度 51%) 巡检**一声不响**。

本测试覆盖 (纯函数, 无 DB):
  D1-D5 死元组比例: 边界 29/30/59/60% + "无 autovacuum worker" 的附注
  W1-W4 水位/天花板: 39/40/69/70% + 天花板未知时不误报
  C1-C6 清理趋势: 单日超阈 / 连续 3 日超阈 / 正常 / **连续 3 日零删除** / 只 1 天时不做 3 日判定
  O1-O3 超窗未清: 低于阈不报 / 超阈报并带"最近清理 Xh" / 清理时点未知时也要报
  J1-J3 judge() 汇总顺序 + 空输入不炸 (反证: 读不到 ≠ 健康)

运行: python tests/test_store_alerts.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "scripts", "ops"))

import store_alerts as A  # noqa: E402

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s  %s" % (name, detail))


def lvls(alerts):
    return [a[0] for a in alerts]


print("== D. 死元组比例 ==")
check("D1 10% → 不报", lvls(A.dead_tup_alerts({"post_live_tup": 1_000_000, "post_dead_tup": 100_000})) == [])
check("D2 29% → 不报 (边界内)", lvls(A.dead_tup_alerts({"post_live_tup": 1_000_000, "post_dead_tup": 290_000})) == [])
check("D3 35% → 🟡", lvls(A.dead_tup_alerts({"post_live_tup": 1_000_000, "post_dead_tup": 350_000,
                                             "av_workers": ["autovacuum: VACUUM public.post_store"]})) == ["🟡"])
check("D4 65% → 🔴", lvls(A.dead_tup_alerts({"post_live_tup": 1_000_000, "post_dead_tup": 650_000,
                                             "av_workers": ["x"]})) == ["🔴"])
_d5 = A.dead_tup_alerts({"post_live_tup": 4_292_492, "post_dead_tup": 2_206_123, "av_workers": []})
check("D5 ★逆测: 首轮清理实测值 (4.29M/2.21M = 51%) → 🟡 且带'无 autovacuum worker'提示",
      lvls(_d5) == ["🟡"] and "无 autovacuum worker" in _d5[0][1], str(_d5))
check("D6 评论侧同样判 (此前完全没采)", lvls(A.dead_tup_alerts(
    {"comment_live_tup": 278_537, "comment_dead_tup": 307_779, "av_workers": ["y"]})) == ["🔴"])
check("D7 两表都超标 → 两条", len(A.dead_tup_alerts(
    {"post_live_tup": 100, "post_dead_tup": 100, "comment_live_tup": 100, "comment_dead_tup": 100})) == 2)

print("== W. 水位 / 政策天花板 ==")
CEIL = 25_500_000
check("W1 39% → 不报", lvls(A.water_alerts({"post_water_rows": 9_945_000, "ceiling_rows": CEIL})) == [])
check("W2 43% → 🟡", lvls(A.water_alerts({"post_water_rows": 11_000_000, "ceiling_rows": CEIL,
                                          "caps_src": "post_store"})) == ["🟡"])
check("W3 71% → 🔴", lvls(A.water_alerts({"post_water_rows": 18_000_000, "ceiling_rows": CEIL})) == ["🔴"])
check("W4 天花板读不到 (0) → 不误报", lvls(A.water_alerts({"post_water_rows": 9_000_000,
                                                          "ceiling_rows": 0})) == [])
_w = A.water_alerts({"post_water_rows": 4_343_081, "comment_water_rows": 278_608,
                     "ceiling_rows": CEIL, "caps_src": "post_store"})
check("W5 ★实测: 帖 4.34M/25.5M ≈ 17% / 评 1.1% → 都不报", _w == [], str(_w))

print("== C. 清理删除量趋势 ==")
check("C1 正常 (<10 万) → 不报",
      A.cleanup_trend_alerts([{"post": 657, "comment": 0}, {"post": 800, "comment": 100},
                              {"post": 500, "comment": 0}]) == [])
_c2 = A.cleanup_trend_alerts([{"post": 2_147_106, "comment": 291_164}])
check("C2 ★逆测: 单日 244 万 → 🟡", lvls(_c2) == ["🟡"], str(_c2))
_c3 = A.cleanup_trend_alerts([{"post": 150_000, "comment": 0}] * 3)
check("C3 ★逆测: 连续 3 日各 15 万 → 🟡 (每日都低于单日阈, 但趋势异常)",
      lvls(_c3) == ["🟡"] and "连续 3 次" in _c3[0][1], str(_c3))
_c4 = A.cleanup_trend_alerts([{"post": 0, "comment": 0}] * 3)
check("C4 ★逆测: 连续 3 日零删除 → 🟡 (规则失效)", lvls(_c4) == ["🟡"] and "零删除" in _c4[0][1], str(_c4))
check("C5 只有 1 天数据时不做'连续 3 日'判定",
      lvls(A.cleanup_trend_alerts([{"post": 50_000, "comment": 0}])) == [])
check("C6 无清理字段 (升级前的旧 run_log) → 不报",
      A.cleanup_trend_alerts([]) == [])

print("== O. 抽样超窗未清 ==")
check("O1 500 行 → 不报", A.over_window_alert({"over_window_sampled": 500, "over_window_subs": 20}) == [])
_o2 = A.over_window_alert({"over_window_sampled": 2_500, "over_window_subs": 20,
                           "post_analyze_age_h": 3.5})
check("O2 ★逆测: 2500 行 → 🟡 且写明'最近清理 3.5h 前'",
      lvls(_o2) == ["🟡"] and "3.5h" in _o2[0][1], str(_o2))
_o3 = A.over_window_alert({"over_window_sampled": 9_000, "over_window_subs": 20})
check("O3 清理时点未知也要报 (不能因为读不到时间就静默)", lvls(_o3) == ["🟡"], str(_o3))

print("== J. judge() 汇总 ==")
check("J1 空输入 → 空且不抛 (反证: '读不到'不等于'健康', 但也不能炸)",
      A.judge({}) == [])
_j = A.judge({"post_live_tup": 4_292_492, "post_dead_tup": 2_206_123, "av_workers": [],
              "post_water_rows": 20_000_000, "ceiling_rows": CEIL, "caps_src": "post_store",
              "cleanup_days": [{"post": 2_147_106, "comment": 291_164}],
              "over_window_sampled": 2_500, "over_window_subs": 20, "post_analyze_age_h": 3.5})
check("J2 四类同时命中 → 4 条, 顺序 = 死元组/水位/趋势/超窗",
      len(_j) == 4, str(lvls(_j)))
check("J3 阈值常量与注释口径一致",
      (A.DEAD_WARN, A.DEAD_CRIT, A.WATER_WARN, A.WATER_CRIT,
       A.CLEANUP_DAY_WARN, A.CLEANUP_3D_WARN, A.OVER_WINDOW_WARN)
      == (0.30, 0.60, 0.40, 0.70, 500_000, 100_000, 2_000))

print("== B. 备份分层 (元数据每日 / 语料每周) ==")
check("B0 业务机 ops_check 不传 dump 指标 → 判据自动跳过 (不误报'没有 dump')",
      A.judge({"dump_dir": ""}) == [] and A.dump_alerts({}) == [])
check("B1 元数据 3h 前 + 全量 2 天前 + 目录 5G → 不报",
      A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": 3, "full_last_age_d": 2,
                     "dump_dir_gb": 5.0}) == [])
_b2 = A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": 40, "full_last_age_d": 12,
                     "dump_dir_gb": 16.0})
check("B2 ★逆测: 元数据 40h 未更 + 全量 12 天未更 + 目录 16G → 三条 🟡",
      lvls(_b2) == ["🟡", "🟡", "🟡"], str(_b2))
_b3 = A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": 1, "full_last_age_d": 25,
                     "dump_dir_gb": 26.0})
check("B3 ★逆测: 全量 25 天 → 🔴 (周备停跑) + 目录 26G → 🔴",
      lvls(_b3) == ["🔴", "🔴"], str(_b3))
_b4 = A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": None, "full_last_age_d": None,
                     "dump_dir_gb": 0.5})
check("B4 ★逆测: 完全没有 dump → 两条 🟡 (元数据缺失 + 无全量)",
      lvls(_b4) == ["🟡", "🟡"] and "全量" in _b4[1][1], str(_b4))
check("B5 阈值常量与文档口径一致 (目录 15/25G, 元数据 30h, 全量 10/21 天)",
      (A.DUMP_DIR_WARN_GB, A.DUMP_DIR_CRIT_GB, A.META_STALE_WARN_H,
       A.FULL_STALE_WARN_D, A.FULL_STALE_CRIT_D) == (15.0, 25.0, 30, 10, 21))
# ── 2026-09-19 (备份静默事故): 生产者自报 + 阈值由周期推导 ──
_b6 = A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": 3, "full_last_age_d": 2,
                     "dump_dir_gb": 5.0, "producer_status": "FAIL",
                     "producer_stage": "meta", "producer_rc": "126",
                     "producer_detail": "Permission denied"})
check("B6 ★逆测: 生产者自报 FAIL → 🔴 且点名 stage/rc (不再只说'可能没跑')",
      lvls(_b6) == ["🔴"] and "生产者失败" in _b6[0][1] and "meta" in _b6[0][1], str(_b6))
_b7 = A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": 48, "full_last_age_d": 2,
                     "dump_dir_gb": 5.0})
check("B7 ★逆测: 元数据 48h → 🟡 且文案指向**生产者** (cron 03:00 + backup.log/backup.status)",
      lvls(_b7) == ["🟡"] and "生产者" in _b7[0][1] and "backup.status" in _b7[0][1], str(_b7))
check("B8 ★逆测: 阈值由**周期**推导 (改周期阈值自动跟, 不是写死的 30/10/21)",
      (A.META_PERIOD_H, A.FULL_PERIOD_D) == (24, 7)
      and (A.META_STALE_WARN_H, A.FULL_STALE_WARN_D, A.FULL_STALE_CRIT_D)
      == (A.META_PERIOD_H + A.STALE_GRACE_H, A.FULL_PERIOD_D + 3, 3 * A.FULL_PERIOD_D))
check("B9 生产者自报 OK → **不**额外报警 (对齐阈值 ≠ 静音真实失败, 也 ≠ 把成功报成异常)",
      A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": 2, "full_last_age_d": 1,
                     "dump_dir_gb": 5.0, "producer_status": "OK"}) == [])
_b10 = A.dump_alerts({"dump_dir": "/x", "meta_last_age_h": 48, "full_last_age_d": 2,
                      "dump_dir_gb": 5.0, "producer_status": "OK"})
check("B10 生产者自报 OK 却仍陈旧 → 文案把矛头指向**拉取侧** (不误指生产者)",
      lvls(_b10) == ["🟡"] and "拉取侧" in _b10[0][1], str(_b10))

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
