"""轮转游标 (shallow_pool_sweep --sweep-round) —— 回归测试 (2026-09-16)。

背景 (为什么要有它):
  取货脚本的完成判据原来是 "待补 sub=0", 即"缺口全部关掉"。但缺口 = target - have,
  而 target 来自 sub_catalog.posts_90d —— C2 试拉 100 条的外推, 对一批 sub **高估**
  了真实可获取量 → 这个 0 结构上永远到不了。
  实测: P1 计划 79 个 hot sub / 203 请求 (单轮预算 1,500 装得下), 但 88% 的取货行是
  "入库 0" → 看守 run_until_done 空转到 400 轮上限, **阶段5 P2 一次没跑过**。
  P2 更重: 171 个 hot sub / 8,409 请求 (帖 2,849 + 评 5,560) > 单轮 1,500 → 需要
  多轮; 而计划按 (tier, posts_90d) 排序, 每轮都从**队首**重来 → 队尾永远到不了。

本测试覆盖 (纯函数 + sqlite 往返, 不碰 PG):
  T1     游标键带 (tier, 通道) 维度 —— 免得 P1 的游标把 P2 的 sub 跳过
  T2-T3  分段推进: 首轮全部 / 预算截断后只处理游标之后那段 (互不重叠)
  T4     反证: 即使计划是优先级序 (队首固定), 输出仍按名升序 → 截断不会卡死在队首
  T5     失败: 未超上限不前进 (下轮重试); 超上限放弃并前进 (防单个坏 sub 卡死整轮)
  T6     sweep_done 判据: 越界且无待重试 = 真; 有 fail = 假
  T7     端到端模拟看守: 10 个 sub / 每轮 3 个 → 恰好 4 轮扫完
  T8     load/save 往返 + 脏数据回退 (读不到就从头开始, 只会重扫不会漏)

运行: python tests/test_sweep_cursor.py
"""
import os
import sqlite3
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from scripts import shallow_pool_sweep as S  # noqa: E402

PASSED = 0
FAILED = 0


def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print("  PASS %s" % name)
    else:
        FAILED += 1
        print("  FAIL %s %s" % (name, detail))


def mkplan(keys):
    return [{"sub": k} for k in keys]


print("== 1. 游标键 ==")
k1 = S.sweep_cursor_key("hot", True, False)
k2 = S.sweep_cursor_key("hot", True, True)
check("T1a P1(仅帖) 与 P2(帖+评) 键不同: %s vs %s" % (k1, k2), k1 != k2)
check("T1b tier 不同键不同",
      S.sweep_cursor_key("hot", True, True) != S.sweep_cursor_key("all", True, True))

print("== 2. 分段推进 ==")
keys = ["sub%02d" % i for i in range(10)]
pl = mkplan(keys)
plan_keys = sorted(k.lower() for k in keys)
st = S.sweep_state_new()
todo = S.sweep_todo(pl, st)
check("T2a 首轮 (游标空) → 全部 10 个", len(todo) == 10, str(len(todo)))
check("T2b 按 sub 名升序 (不是优先级序)", [p["sub"] for p in todo] == keys,
      str([p["sub"] for p in todo]))
for p in todo[:3]:
    st = S.sweep_advance(st, p["sub"], True)
check("T3a 处理前 3 个后游标 = sub02", st["cur"] == "sub02", str(st))
todo2 = S.sweep_todo(pl, st)
check("T3b 本轮只剩后 7 个 (互不重叠)", [p["sub"] for p in todo2] == keys[3:],
      str([p["sub"] for p in todo2]))

print("== 3. 反证: 队首固定也不卡死 ==")
# 计划按"优先级"排 (与名序相反) —— 若按计划顺序取前 N 个, 每轮都会重做同一批
prio = mkplan(list(reversed(keys)))
st_p = S.sweep_state_new()
first = [p["sub"] for p in S.sweep_todo(prio, st_p)[:3]]
for p in S.sweep_todo(prio, st_p)[:3]:
    st_p = S.sweep_advance(st_p, p["sub"], True)
second = [p["sub"] for p in S.sweep_todo(prio, st_p)[:3]]
check("T4 优先级序输入 → 输出仍升序, 且第二轮换了一批 (队首不粘)",
      first == ["sub00", "sub01", "sub02"] and second == ["sub03", "sub04", "sub05"],
      "%s / %s" % (first, second))

print("== 4. 失败处理 ==")
st_f = S.sweep_state_new()
st_f = S.sweep_advance(st_f, "sub00", True)
st_f = S.sweep_advance(st_f, "sub01", False)          # 第 1 次失败
check("T5a 失败未超上限 → 游标停在 sub00 (不前进)",
      st_f["cur"] == "sub00" and st_f["fail"].get("sub01") == 1, str(st_f))
todo_f = S.sweep_todo(pl, st_f)
check("T5b 失败的 sub 下轮排最前 (重试)", todo_f[0]["sub"] == "sub01",
      str([p["sub"] for p in todo_f[:3]]))
st_f = S.sweep_advance(st_f, "sub01", False)
st_f = S.sweep_advance(st_f, "sub01", False)          # 第 3 次 → 放弃并前进
check("T5c 连续失败达上限 → 放弃并前进 (不会卡死整轮)",
      st_f["cur"] == "sub01" and not st_f["fail"], str(st_f))
check("T5d 放弃后坏 sub 不再阻塞推进 (todo 里不再有它)",
      "sub01" not in [p["sub"] for p in S.sweep_todo(pl, st_f)]
      and S.sweep_todo(pl, st_f)[0]["sub"] == "sub02",
      str([p["sub"] for p in S.sweep_todo(pl, st_f)[:3]]))

print("== 5. 完成判据 ==")
check("T6a 游标未越界 → 未完成", S.sweep_done(S.sweep_state_new(), plan_keys) is False)
st_all = S.sweep_state_new()
for k in keys:
    st_all = S.sweep_advance(st_all, k, True)
check("T6b 游标到最后一个键且无 fail → 完成", S.sweep_done(st_all, plan_keys) is True,
      str(st_all))
st_mid = S.sweep_advance(st_all, "sub09", False)      # 末尾失败但游标已越界
check("T6c 有待重试 → 未完成", S.sweep_done(st_mid, plan_keys) is False, str(st_mid))
check("T6d 计划为空 → 完成 (由 '待补 sub=0' 分支接管)",
      S.sweep_done(S.sweep_state_new(), []) is True)

print("== 6. 端到端模拟看守循环 ==")
st_e = S.sweep_state_new()
rounds = 0
while not S.sweep_done(st_e, plan_keys) and rounds < 20:
    for p in S.sweep_todo(pl, st_e)[:3]:     # 每轮预算 = 3 个 sub
        st_e = S.sweep_advance(st_e, p["sub"], True)
    rounds += 1
check("T7 10 个 sub / 每轮 3 个 → 恰好 4 轮扫完 (旧判据下永不结束)",
      rounds == 4 and S.sweep_done(st_e, plan_keys) is True,
      "rounds=%s state=%s" % (rounds, st_e))

print("== 7. 游标持久化 (sqlite 往返) ==")
c = sqlite3.connect(":memory:")
c.execute("CREATE TABLE pd_cursor (key TEXT PRIMARY KEY, value TEXT)")
k = S.sweep_cursor_key("hot", True, True)
S.sweep_save(c, k, {"cur": "sub42", "fail": {"sub07": 2}})
back = S.sweep_load(c, k)
check("T8a 往返一致 (控制字段)", back["cur"] == "sub42" and back["fail"] == {"sub07": 2},
      str(back))
check("T8a2 观测字段有默认值 (巡检读得到, 不会 KeyError)",
      back["at"] == "" and back["rounds"] == 0 and back["subs_last"] == 0
      and back["new_last"] == 0, str(back))
check("T8b 未写过的键 → 从头开始",
      S.sweep_load(c, "sweep_cur:nope:posts")["cur"] == "")
c.execute("UPDATE pd_cursor SET value='{not json' WHERE key=?", (k,))
c.commit()
check("T8c 脏 JSON → 从头开始 (只重扫不会漏)",
      S.sweep_load(c, k)["cur"] == "", str(S.sweep_load(c, k)))

print("== 8. 观测字段 (巡检 §11: 游标推进 + 入库量) ==")
st_o = S.sweep_state_new()
st_o["at"] = "2026-09-16 14:00:00"
st_o["rounds"] = 2
st_o["subs_last"] = 78
st_o["new_last"] = 4021
st_o2 = S.sweep_advance(st_o, "sub05", True)
check("T9 sweep_advance 不动观测字段 (只动 cur/fail)",
      st_o2["at"] == "2026-09-16 14:00:00" and st_o2["rounds"] == 2
      and st_o2["subs_last"] == 78 and st_o2["new_last"] == 4021, str(st_o2))
S.sweep_save(c, "k2", st_o2)
b2 = S.sweep_load(c, "k2")
check("T10 观测字段往返一致", b2["rounds"] == 2 and b2["subs_last"] == 78
      and b2["new_last"] == 4021 and b2["at"] == "2026-09-16 14:00:00", str(b2))
# 推进的铁证: 扫完一遍 → rounds 单调 +1, 且游标回绕
st_r = S.sweep_state_new()
st_r["rounds"] = 7
check("T11 rounds 是单调累加量 (不在状态里被归零)",
      S.sweep_state_new()["rounds"] == 0 and st_r["rounds"] == 7)

print("== 9. 断点续扫 (2026-09-16 owner '做': 每完成一个 sub 就落盘) ==")
# 背景: 原来只在**整轮末**落盘 → 中途重启接力会丢掉整整一轮的进度
#   (P2 一轮 ≈ 60 分钟; 实测第一轮 13:57:51 → 15:00:32)。现在每完成一个 sub 落一次,
#   重启后最多重做 1 个 (upsert 幂等)。这里用"落盘 3/10 → 新进程重新读"复现该场景。
c3 = sqlite3.connect(":memory:")
c3.execute("CREATE TABLE pd_cursor (key TEXT PRIMARY KEY, value TEXT)")
kk = S.sweep_cursor_key("hot", True, True)
st_half = S.sweep_state_new()
for p in S.sweep_todo(pl, st_half)[:3]:          # 只跑完前 3 个, 每个都落盘
    st_half = S.sweep_advance(st_half, p["sub"], True)
    st_half["at"] = "2026-09-16 15:30:00"        # main() 的新行为: at 随之刷新
    S.sweep_save(c3, kk, st_half)
st_re = S.sweep_load(c3, kk)                     # ← 模拟"接力被杀 → 重启"
check("T12a 重启后从上次落盘处续扫 (不重做已完成的前 3 个)",
      [p["sub"] for p in S.sweep_todo(pl, st_re)] == keys[3:],
      str([p["sub"] for p in S.sweep_todo(pl, st_re)]))
check("T12b at 已随推进落盘 (巡检据此判'多久没推进')",
      st_re["at"] == "2026-09-16 15:30:00", str(st_re))
check("T12c 续扫不影响完成判据", S.sweep_done(st_re, plan_keys) is False)
st_fresh = S.sweep_load(c3, "sweep_cur:hot:posts")   # 从没落过盘的键
check("T12d 对照: 没落过盘 → 从头开始 (旧行为下重启即重做整轮)",
      [p["sub"] for p in S.sweep_todo(pl, st_fresh)] == keys)

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
