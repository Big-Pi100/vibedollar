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
check("W2 43% → **不报** (2026-10-15 阈值 0.40→0.80: 帽=保留上限本身, 未近满 ≠ 错位)",
      lvls(A.water_alerts({"post_water_rows": 11_000_000, "ceiling_rows": CEIL,
                           "caps_src": "post_store"})) == [])
check("W2b 85% → 🟡 (接近帽)", lvls(A.water_alerts({"post_water_rows": 21_675_000,
                                                    "ceiling_rows": CEIL})) == ["🟡"])
check("W3 71% → **不报** (同上)", lvls(A.water_alerts({"post_water_rows": 18_000_000,
                                                    "ceiling_rows": CEIL})) == [])
check("W3b 96% → 🔴 (超过/贴近帽 = 清理没跟上或帽被改小)",
      lvls(A.water_alerts({"post_water_rows": 24_480_000, "ceiling_rows": CEIL})) == ["🔴"])
check("W4 天花板读不到 (0) → 不误报", lvls(A.water_alerts({"post_water_rows": 9_000_000,
                                                          "ceiling_rows": 0})) == [])
_w = A.water_alerts({"post_water_rows": 4_343_081, "comment_water_rows": 278_608,
                     "ceiling_rows": CEIL, "caps_src": "post_store"})
check("W5 ★实测: 帖 4.34M/25.5M ≈ 17% / 评 1.1% → 都不报", _w == [], str(_w))
check("W6 ★实测 2026-10-15: 评 20,095,370 / 天花板 37,985,000 = 52.9% → 新阈值下**不再每天 🟡**",
      A.water_alerts({"comment_water_rows": 20_095_370,
                      "ceiling_rows": 37_985_000}) == [])

print("== C. 清理删除量趋势 ==")
check("C1 正常 (<10 万) → 不报",
      A.cleanup_trend_alerts([{"post": 657, "comment": 0}, {"post": 800, "comment": 100},
                              {"post": 500, "comment": 0}]) == [])
_c2 = A.cleanup_trend_alerts([{"post": 2_147_106, "comment": 291_164}])
check("C2 ★2026-10-15: 单日幅度大**不再单独报警** (纯幅度与健康无关且每天必响 ⇒ "
      "长期挂黄被忽略; 改由方向连续性主判据 + '删除 vs 取货' 两条覆盖)",
      _c2 == [], str(_c2))
_c3 = A.cleanup_trend_alerts([{"post": 150_000, "comment": 0}] * 3)
check("C3 ★逆测: 连续 3 日各 15 万 + **采集量未知** → 🟡 (不能比对就不排除帽错位)",
      lvls(_c3) == ["🟡"] and "连续 3 次" in _c3[0][1], str(_c3))
_c4 = A.cleanup_trend_alerts([{"post": 0, "comment": 0}] * 3)
check("C4 ★逆测: 连续 3 日零删除 → 🟡 (规则失效)", lvls(_c4) == ["🟡"] and "零删除" in _c4[0][1], str(_c4))
check("C5 只有 1 天数据时不做'连续 3 日'判定",
      lvls(A.cleanup_trend_alerts([{"post": 50_000, "comment": 0}])) == [])
check("C6 无清理字段 (升级前的旧 run_log) → 不报",
      A.cleanup_trend_alerts([]) == [])
_c7 = A.cleanup_trend_alerts([{"post": 150_000, "comment": 0}] * 3, intake_24h=500_000)
check("C7 ★2026-10-15: 删除≈出窗轮转 (145万 vs 取货 500万级) → 降级为**信息项** "
      "(level=\"\"), 只留痕不进异常汇总", lvls(_c7) == [""] and "正常 churn" in _c7[0][1], str(_c7))

print("== N. ★逐日净变化 (2026-10-15 owner 定调: 连续净减=问题 / 上下浮动=稳态) ==")


def _nd(seq, out=0):
    """seq: [(post_Δ, comment_Δ)] 最近→最旧; out 固定 → 只测**方向连续性**。"""
    return [{"date": "d%d" % i, "post": p, "comment": c,
             "post_out": out, "comment_out": out} for i, (p, c) in enumerate(seq)]


_n1 = A.net_trend_alerts(_nd([(-20, 3), (-25, 4), (-18, 2), (-30, 1)]))
check("N1 ★逆测: post 连续 4 天净减 → 🟡 且写明'连续 4 天'",
      lvls(_n1) == ["🟡"] and "连续 4 天净减" in _n1[0][1] and "post_store" in _n1[0][1], str(_n1))
_n2 = A.net_trend_alerts(_nd([(-20, 5), (25, -4), (-18, 2), (-30, 9)]))
check("N2 ★正测: 上下浮动 (正负交替) → 不报 (owner: 浮动=稳态)", _n2 == [], str(_n2))
check("N3 边界: 恰好连续 3 天 (=阈值) → 报",
      lvls(A.net_trend_alerts(_nd([(-20, 3), (-25, 4), (-18, 2)]))) == ["🟡"])
check("N4 边界: 连续 2 天 (<阈值 3) → 不报",
      A.net_trend_alerts(_nd([(-20, -3), (-25, -4)])) == [])
check("N5 帖净减 + 评论净增 → 只报 post_store 一条",
      len(A.net_trend_alerts(_nd([(-20, 1), (-25, 2), (-18, 3)]))) == 1)
check("N6 全是净增 → 不报", A.net_trend_alerts(_nd([(5, 1), (7, 2), (3, 1)])) == [])
check("N7 空序列 → 空且不抛", A.net_trend_alerts([]) == [])
_n8 = A.net_trend_alerts(_nd([(-200_000, -20_000)] * 3, out=1_200_000))
check("N8 文案带出'同期取货/删除'两个量 (便于判断净减是不是真问题)",
      "同期取货" in _n8[0][1] and "删除" in _n8[0][1], str(_n8))
check("N9 judge() 会消费 net_days (接上才能真正生效)",
      any("净减" in _m for _, _m in A.judge({"net_days": _nd([(-20, -1)] * 4)})))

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
              "post_water_rows": 21_675_000, "ceiling_rows": CEIL, "caps_src": "post_store",
              # 2026-10-15: judge 的判据表新增 net_trend_alerts (方向连续性 = 主判据)
              "net_days": [{"post": -20_000, "comment": 3}, {"post": -25_000, "comment": 4},
                           {"post": -18_000, "comment": 2}],
              "cleanup_days": [{"post": 150_000, "comment": 0}] * 3,
              "over_window_sampled": 2_500, "over_window_subs": 20, "post_analyze_age_h": 3.5})
check("J2 五类同时命中 → 5 条 (死元组/水位/净减方向/趋势/超窗)",
      len(_j) == 5, str(lvls(_j)))
check("J2b ★主判据 (逐日净减方向) 出现在**水位之后、趋势之前**",
      "连续 3 天净减" in _j[2][1], str([m[:26] for _, m in _j]))
check("J3 阈值常量与注释口径一致",
      (A.DEAD_WARN, A.DEAD_CRIT, A.WATER_WARN, A.WATER_CRIT,
       A.CLEANUP_DAY_WARN, A.CLEANUP_3D_WARN, A.OVER_WINDOW_WARN)
      # 2026-10-15 (owner 同意): WATER 0.40/0.70 → **0.80/0.95** —— 帽是"分档保留上限"
      #   本身 (帖评共用), 水位越接近帽越说明"按设计留满了", 不是错位; 只有接近/超过
      #   100% 才说明帽挡不住。原阈值让 comment 52.9% **每天** 🟡 (实测, 属设计内)。
      == (0.30, 0.60, 0.80, 0.95, 500_000, 100_000, 2_000))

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
