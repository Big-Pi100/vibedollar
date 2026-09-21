#!/usr/bin/env python3
"""新问句 Jev vs 独立盲判 gold (定稿口径) —— 干净基准。"""
import json
items = {str(x["sid"]): x for x in json.load(open(r"E:\vibedollar\_tools\gold50_items.json", encoding="utf-8"))}
old = json.load(open(r"E:\vibedollar\_tools\gold50_verdicts.json", encoding="utf-8"))
OLD = old["verdicts"]; OLDLOW = set(old.get("low_confidence_sids") or [])
new = {str(x["sid"]): x for x in json.load(open(r"E:\_blind_gold50\verdicts_new.json", encoding="utf-8"))}
jev = {str(x["sid"]): x for x in json.load(open(r"E:\vibedollar\scripts\jev_gold50_caliber2_result.json", encoding="utf-8"))}
sids = sorted(items, key=lambda s: int(s))

def cm(pred, truth, subset=None):
    tp = fp = tn = fn = 0
    for s in sids:
        if subset and s not in subset: continue
        p = pred(s); t = truth(s)
        if t == "relevant" and p == "relevant": tp += 1
        elif t == "irrelevant" and p == "relevant": fp += 1
        elif t == "irrelevant" and p == "irrelevant": tn += 1
        else: fn += 1
    return tp, fp, tn, fn

def show(tag, m, n):
    tp, fp, tn, fn = m
    pr = 100.0*tp/max(1, tp+fp); rc = 100.0*tp/max(1, tp+fn)
    print("%-34s n=%-3d 一致=%.3f TP=%-3d FP=%-3d TN=%-3d FN=%-3d 精=%.0f%% 召=%.0f%%" % (
        tag, n, (tp+tn)/float(n), tp, fp, tn, fn, pr, rc))

print("== 一、盲判(新口径) vs 旧 gold: 口径本身翻转了多少 ==")
show("新盲判 vs 旧gold", cm(lambda s: new[s]["verdict"], lambda s: OLD[s]), 50)
print("   (旧 gold 低置信 %d 条)" % len(OLDLOW))
flip_r = [s for s in sids if OLD[s] == "irrelevant" and new[s]["verdict"] == "relevant"]
flip_i = [s for s in sids if OLD[s] == "relevant" and new[s]["verdict"] == "irrelevant"]
print("   旧无关 → 新相关 (%d): %s" % (len(flip_r), " ".join(flip_r)))
print("   旧相关 → 新无关 (%d): %s" % (len(flip_i), " ".join(flip_i)))
print()
print("== 二、Jev(新问句) vs 盲判 gold(新口径) —— 干净基准 ==")
show("Jev vs 新gold (全体)", cm(lambda s: jev[s]["jev"], lambda s: new[s]["verdict"]), 50)
hi = {s for s in sids if float(new[s].get("confidence", 1)) >= 0.6}
show("Jev vs 新gold (盲判高置信)", cm(lambda s: jev[s]["jev"], lambda s: new[s]["verdict"], hi), len(hi))
lo = {s for s in sids if float(new[s].get("confidence", 1)) < 0.6}
show("Jev vs 新gold (盲判低置信)", cm(lambda s: jev[s]["jev"], lambda s: new[s]["verdict"], lo), len(lo))
print()
print("== 三、逐条分歧 ==")
for s in sids:
    j = jev[s]["jev"]; g = new[s]["verdict"]
    if j != g:
        mark = "低置信" if float(new[s].get("confidence", 1)) < 0.6 else "   高置信"
        print("   sid=%-2s Jev=%-10s 盲判=%-10s score=%-3s conf=%-4s %s | %s" % (
            s, j, g, new[s].get("score"), new[s].get("confidence"), mark, items[s]["title"][:48]))
print()
print("== 四、置信路由价值: Jev 与盲判不一致时, 盲判是否自己也不确定 ==")
dis = [s for s in sids if jev[s]["jev"] != new[s]["verdict"]]
print("   分歧 %d 条, 其中盲判低置信 %d 条 = %.0f%% 落在置信带内 (可路由给人复核)" % (
    len(dis), len([s for s in dis if s in lo]), 100.0*len([s for s in dis if s in lo])/max(1, len(dis))))
