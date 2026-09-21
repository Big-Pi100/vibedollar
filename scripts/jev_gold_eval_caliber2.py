#!/usr/bin/env python3
"""定稿口径下的 gold set 复跑 (n=50): 新问句 vs 旧口径基准 + 候选翻转项。

用法: 在服务器上 `venv/bin/python scripts/jev_gold_eval_caliber2.py` (需 /tmp/gold50.json
与 /tmp/gold50_verdicts.json, 由 scripts/jev_gold_eval.py 产出), 输出结果 JSON 到 scripts/。
见 docs/jev-shadow-eval-20260921.md §8。
"""
import json, sys, time
sys.path.insert(0, "/opt/vibedollar")
from dotenv import load_dotenv
load_dotenv("/opt/vibedollar/.env")
from typesafe_sdk import Noul, TypeSafeClient
items = json.load(open("/tmp/gold50.json", encoding="utf-8"))
G = json.load(open("/tmp/gold50_verdicts.json", encoding="utf-8"))["verdicts"]
LOW = set(json.load(open("/tmp/gold50_verdicts.json", encoding="utf-8")).get("low_confidence_sids") or [])
Q = {
 "is_buyer": Noul(instructions={
   "question": ("The state holds a PRODUCT and a Reddit POST. Is the post author a potential buyer for "
                "that product - do they express a need this product solves, or ask how to solve it themselves?"),
   "answer_yes_when": ["describes the exact problem this product solves and wants it solved",
                       "asks for recommendations of tools/services in this product category",
                       "is evaluating or comparing options in this category for their own use",
                       "is at the first-users stage: recruiting their first users or testers for their own product, or asking how others got theirs"],
   "answer_no_when": ["the post is in an unrelated domain from the product",
                      "the author announces, launches or promotes their own product or progress",
                      "the author offers services in this category themselves",
                      "the post is thought-leadership, a comparison or a news roundup with no own ask"]}),
 "acquisition_ask": Noul(instructions={
   "question": ("Is the post author asking for help GETTING CUSTOMERS, users, sales, traction or audience - "
                "is growth/acquisition their own problem here, whether stated outright or clearly implied?"),
   "answer_yes_when": ["asks how or where to find customers, users, leads, first users or sales",
                       "asks how to market, promote or grow their own thing",
                       "says they cannot get users/traction and asks what others did",
                       "asks others how THEY got their first users/customers/traction (implies the same unmet need)"],
   "answer_no_when": ["the author shows no such need - pure news, a technical writeup, or a story with no ask",
                      "the author offers their own services or agency work to others",
                      "the post is about something else entirely"]}),
}
res = []; t0 = time.time()
with TypeSafeClient() as client:
    for x in items:
        sd = {"product": (x["product"] or "")[:600],
              "supply_side": (x["supply_side"] or "")[:400],
              "demand_side": (x["demand_side"] or "")[:400],
              "demand_pain": (x["demand_pain"] or "")[:400],
              "post": {"subreddit": x["subreddit"], "title": x["title"], "body": x["body"]}}
        r = client.system_one(state=sd, questions=Q)
        p1 = float(r.answers["is_buyer"].noul); p2 = float(r.answers["acquisition_ask"].noul)
        res.append({"sid": str(x["sid"]), "gold": G[str(x["sid"])], "low": str(x["sid"]) in LOW,
                    "jev": "relevant" if (p1 >= .5 or p2 >= .5) else "irrelevant",
                    "p1": round(p1, 2), "p2": round(p2, 2), "title": (x["title"] or "")[:56]})
n = len(res)
def cm(rows, truth):
    tp = sum(1 for r in rows if r[truth] == "relevant" and r["jev"] == "relevant")
    fp = sum(1 for r in rows if r[truth] == "irrelevant" and r["jev"] == "relevant")
    tn = sum(1 for r in rows if r[truth] == "irrelevant" and r["jev"] == "irrelevant")
    fn = sum(1 for r in rows if r[truth] == "relevant" and r["jev"] == "irrelevant")
    return tp, fp, tn, fn
tp, fp, tn, fn = cm(res, "gold")
hi = [r for r in res if not r["low"]]
tp2, fp2, tn2, fn2 = cm(hi, "gold")
print("== 新问句 vs 旧口径 gold (n=%d, gold relevant %d) ==" % (n, sum(1 for r in res if r["gold"] == "relevant")))
print("   全体: 一致率 %.3f  TP=%d FP=%d TN=%d FN=%d | 精 %.0f%% 召 %.0f%%" % (
    (tp+tn)/n, tp, fp, tn, fn, 100*tp/max(1,tp+fp), 100*tp/max(1,tp+fn)))
print("   高置信 gold (n=%d): 一致率 %.3f  TP=%d FP=%d TN=%d FN=%d" % (
    len(hi), (tp2+tn2)/len(hi), tp2, fp2, tn2, fn2))
print()
cand = [r for r in res if r["jev"] == "relevant" and r["gold"] == "irrelevant"]
fnc = [r for r in res if r["jev"] == "irrelevant" and r["gold"] == "relevant"]
print("== 候选「旧口径误杀」(%d 条, Jev=relevant 而旧 gold=irrelevant) ==" % len(cand))
for r in cand:
    print("   sid=%-2s p1=%.2f p2=%.2f %s%s" % (r["sid"], r["p1"], r["p2"], r["title"], "  (gold 低置信)" if r["low"] else ""))
print()
print("== 反向: Jev=irrelevant 而旧 gold=relevant (%d 条) ==" % len(fnc))
for r in fnc:
    print("   sid=%-2s p1=%.2f p2=%.2f %s" % (r["sid"], r["p1"], r["p2"], r["title"]))
base = sum(1 for r in res if r["gold"] == "relevant")
print()
print(">>> 若这些候选成立, 真实一致率约 %.3f (旧 gold 的正例 %d → %d)" % (
    (tp + tn) / n, base, base + 0 + len([r for r in cand if not r["low"]]) - 0))
print("用时 %.0f s" % (time.time() - t0))
json.dump(res, open("scripts/jev_gold50_caliber2_result.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)