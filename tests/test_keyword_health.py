"""词表体检 —— 零命中词上报 + 好词范例 (product_match.keyword_health, 2026-10-15)。

背景 (owner 定调):
  「最重要的是零命中的词要报告给 agent, 让 agent 修改关键词, 最好给 agent 反馈
    最佳的关键词范例, 例如 vibedollar 自订阅的关键词多轮优化后效果就很好」

实测触发点 (product_subs.id=461, 2026-10-15):
  清单内 4,125 篇语料 / 24 个词 → 只有 21 条命中, **18 个词零命中 (75%)**。
  根因**不是速度**(24 词匹配 0.44s)、**不是语料**, 而是**词写成了产品功能描述** ——
  匹配走 websearch_to_tsquery = **隐式 AND**, 词里每个实词都必须出现。

本测试覆盖 (纯函数 + 假连接, 无真 DB):
  K1-K2 判级: 零命中 ≥60% → keywords_too_narrow / ≥30% → keywords_weak / 否则 ok
  K3    空词表 → no_keywords (且提示先看 playbook)
  K4    sub 清单空 → no_corpus
  K5    语料 < KW_HEALTH_MIN_CORPUS → no_corpus (**不**指责词面)
  K6    语料计数**封顶** (裸 count 实测 12.25s → 加 LIMIT 后 18ms; 回归防退化)
  K7    zero_hit 列表与 top 排序正确
  K8    playbook 结构完整 (rules / templates / 两种风格好例 / 反例)
  K9    异常绝不抛 (拿不到匹配层 → 返回 err 而不是炸)
  K10   返回契约字段齐全 (agent 要读这些键)

运行: python tests/test_keyword_health.py
"""
import os
import sqlite3
import sys
import types

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from vibedollar_v2.pipeline import product_match as pm  # noqa: E402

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


# ── 假 post_store: 以 "how "/"<短名词>" 开头的词命中 1 篇, 其余 0 ──────────
class _FakePS:
    def fts_match(self, q, subs=None, **kw):
        if q.startswith("how ") or q in ("feedback tool", "feature requests"):
            return [{"url": "u1"}]
        return []


class _Wrap:
    """包住 sqlite 连接, 只拦截语料计数 (真 PG 才有 post_store)。"""

    def __init__(self, inner, corpus):
        self._i, self._corpus = inner, corpus
        self.seen_sql = []

    def execute(self, sql, *a):
        self.seen_sql.append(sql)
        if "count(*) FROM (" in sql and "post_store" in sql:
            return types.SimpleNamespace(fetchone=lambda: (self._corpus,))
        return self._i.execute(sql, *a)


def _mk(pid, subs, kws, corpus=4125):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE product_subs (id INTEGER, product_id INTEGER)")
    c.execute("CREATE TABLE product_sub_list (sub_id INTEGER, sub TEXT)")
    c.execute("CREATE TABLE product_keywords (product_id INTEGER, kw TEXT, "
              "status TEXT, hit_count INTEGER)")
    c.execute("INSERT INTO product_subs VALUES (461, %d)" % pid)
    for s in subs or []:
        c.execute("INSERT INTO product_sub_list VALUES (461, ?)", (s,))
    for k in kws or []:
        c.execute("INSERT INTO product_keywords VALUES (%d, ?, 'active', 0)" % pid, (k,))
    return _Wrap(c, corpus)


_REAL_PS = sys.modules.get("vibedollar_v2.pipeline.post_store")
sys.modules["vibedollar_v2.pipeline.post_store"] = _FakePS()

_BAD5 = ["how to learn vocabulary",
         "any app that adds words you tap to a review queue",
         "ebk reader with built in dictionary and review",
         "tool to collect new words from articles",
         "save looked up words automatically"]

print("== K. 判级 ==")
_h = pm.keyword_health(_mk(276, ["a", "b"], _BAD5), 461)
check("K1 ★逆测: 零命中 4/5 = 80% (≥60%) → keywords_too_narrow, 且 advice 指向 playbook",
      _h["verdict"] == "keywords_too_narrow"
      and _h["zero_hit_n"] == 4 and _h["measured"] == 5 and _h["zero_hit_pct"] == 80.0
      and "playbook" in _h["advice"], str(_h.get("verdict")))
check("K1b zero_hit 列表只含真正零命中的词, 不含命中词",
      "how to learn vocabulary" not in _h["zero_hit"]
      and "ebk reader with built in dictionary and review" in _h["zero_hit"],
      str(_h["zero_hit"]))

_h2 = pm.keyword_health(_mk(276, ["a"], ["how to a", "how to b",
                                       "dead weight one", "dead weight two",
                                       "dead weight three"]), 461)
check("K2 零命中 3/5 = 60% → 仍判 too_narrow (边界含等号)",
      _h2["verdict"] == "keywords_too_narrow", str(_h2["verdict"]))
_h3 = pm.keyword_health(_mk(276, ["a"], ["how to a", "how to b",
                                        "dead weight one", "dead weight two",
                                        "how to c", "how to d",
                                        "how to e", "how to f",
                                        "how to g", "how to h"]), 461)
check("K2b 零命中 2/10 = 20% (低于 30%) → ok",
      _h3["verdict"] == "ok", str(_h3["verdict"]))
_h4 = pm.keyword_health(_mk(276, ["a"], ["how to a", "how to b", "how to c",
                                        "dead weight one", "dead weight two"]), 461)
check("K2c 零命中 2/5 = 40% (≥30% <60%) → keywords_weak",
      _h4["verdict"] == "keywords_weak", str(_h4["verdict"]))

print("\n== K. 边界 ==")
check("K3 空词表 → no_keywords 且 advice 指向 vibe_keyword_add_batch + playbook",
      pm.keyword_health(_mk(276, ["a"], []), 461)["verdict"] == "no_keywords"
      and "playbook" in pm.keyword_health(_mk(276, ["a"], []), 461)["advice"])
check("K4 sub 清单空 → no_corpus (提示先 vibe_sub_list_update)",
      pm.keyword_health(_mk(276, [], ["how to x"]), 461)["verdict"] == "no_corpus")
_h5 = pm.keyword_health(_mk(276, ["a"], ["how to x"], corpus=50), 461)
check("K5 ★语料 <200 → no_corpus, 且 advice **不**指责词面 (词可能是好的, 是没料)",
      _h5["verdict"] == "no_corpus" and "词" not in _h5["advice"].split("太少")[0][-6:],
      _h5["advice"][:60])
check("K5b 语料 199 → no_corpus; 200 → 进入词面判定",
      pm.keyword_health(_mk(276, ["a"], ["how to x"], corpus=199), 461)["verdict"] == "no_corpus"
      and pm.keyword_health(_mk(276, ["a"], ["how to x"], corpus=200), 461)["verdict"] == "ok")

print("\n== K. 性能回归 (语料计数必须封顶) ==")
_c = _mk(276, ["a"], ["how to x"], corpus=5000)
_h6 = pm.keyword_health(_c, 461)
_cnt_sql = [s for s in _c.seen_sql if "post_store" in s]
check("K6 ★语料计数 SQL **必须**带外层 LIMIT (裸 count 实测 12.25s → 加 LIMIT 18ms)",
      any("LIMIT" in s for s in _cnt_sql) and len(_cnt_sql) == 1, str(_cnt_sql))
check("K6b 超上限 → corpus_capped=True 且 label 用 ≥ (不把 2001 说成真实总量)",
      _h6["corpus_capped"] is True and _h6["corpus_label"] == "≥%d" % pm.KW_HEALTH_CORPUS_CAP,
      str(_h6["corpus_label"]))
_h7 = pm.keyword_health(_mk(276, ["a"], ["how to x"], corpus=300), 461)
check("K6c 未超上限 → corpus_capped=False 且 label 是真实数字",
      _h7["corpus_capped"] is False and _h7["corpus_label"] == "300")

print("\n== K. 输出结构 ==")
_h8 = pm.keyword_health(_mk(276, ["a"], ["feedback tool", "feature requests",
                                        "dead weight one",
                                        "how to a"]), 461)
check("K7 top 按命中降序且只含 hit>0, 同类词全在",
      [t["hit"] for t in _h8["top"]] == sorted([t["hit"] for t in _h8["top"]], reverse=True)
      and all(t["hit"] > 0 for t in _h8["top"])
      and {t["kw"] for t in _h8["top"]} == {"feedback tool", "feature requests", "how to a"},
      str(_h8["top"]))
check("K7b zero_hit_n == len(zero_hit) 且 weak 只收 hit==1",
      _h8["zero_hit_n"] == 1 and _h8["zero_hit"] == ["dead weight one"]
      and all(w["hit"] == 1 for w in _h8["weak"]), str(_h8))
for _k in ("total", "measured", "corpus_posts", "corpus_capped", "corpus_label",
           "sub_list_count", "zero_hit", "zero_hit_n", "zero_hit_pct",
           "weak", "top", "verdict", "advice"):
    check("K10 契约字段存在: %s" % _k, _k in _h8, str(sorted(_h8)))

print("\n== K. playbook ==")
pb = pm.KW_PLAYBOOK
check("K8 rules ≥5 条; why 说明**隐式 AND** 才是根因 (不是速度/语料)",
      len(pb["rules"]) >= 5 and "AND" in pb["why"]
      and any("实词" in r for r in pb["rules"]), str(pb["why"])[:60])
check("K8b templates / good_examples / bad_examples 均非空",
      pb["templates"] and pb["good_examples"] and pb["bad_examples"])
check("K8c ★两种被实测验证的风格都在 (口语问句 + 短名词短语)",
      pb["good_examples_short"] and len(pb["proven_styles"]) == 3
      and any("风格 A" in s for s in pb["proven_styles"])
      and any("风格 B" in s for s in pb["proven_styles"]))
check("K8d ★好例来自已上线且**零命中 0** 的产品 (139/397/400), 不是编的",
      "how to get first customers" in pb["good_examples"]
      and "feedback tool" in pb["good_examples_short"])
check("K8e 反例是 product 461 实测零命中的原词",
      any("review queue" in b for b in pb["bad_examples"]))

print("\n== K. 降级 ==")
_old = sys.modules.get("vibedollar_v2.pipeline.post_store")


class _Boom:
    def __getattr__(self, n):
        raise RuntimeError("no post_store")


sys.modules["vibedollar_v2.pipeline.post_store"] = _Boom()
_h9 = pm.keyword_health(_mk(276, ["a"], ["how to x"]), 461)
check("K9 ★拿不到匹配层 → 返回 err, **不抛** (体检绝不能拖垮主工具)",
      isinstance(_h9, dict) and "err" in _h9, str(_h9))
if _old is not None:
    sys.modules["vibedollar_v2.pipeline.post_store"] = _old
else:
    sys.modules["vibedollar_v2.pipeline.post_store"] = _FakePS()

print("\n=== %d/%d PASS ===" % (PASSED, PASSED + FAILED))
sys.exit(1 if FAILED else 0)
