"""端到端集成测试：跑完整 `find` 主流程（外部依赖全部打桩，完全离线）。

这是防「裁剪导致暗断链」最有效的一条：它真的走
  英文化 → 供需 → 扩词 → 匹配版块 → 检索 → 去重 → 打分 → 过阈 → 入库 → 记账
九个步骤，断言「候选数 → 新鲜数 → 打分条数 → 过阈条数 → 入库条数」逐级一致，
并验证数据真的落进了 tmp_path 下的 sqlite 库。

外部依赖打桩点：
  · pipeline.modules.hypothesis_generator.translate_product / analyze_supply_demand
    / generate_search_keywords_with_angles
  · pipeline.domain_subs.match_subreddits
  · vibelocal.collect.collect（检索层，本应由 ArcticShift 提供）
  · pipeline.llm_scorer.batch_score（LLM 打分）
"""
import pytest

import pipeline.domain_subs as ds
import pipeline.llm_scorer as ls
import pipeline.modules.hypothesis_generator as hg
from vibelocal import pipeline as vp
from vibelocal import store
from vibelocal.config import MEDIUM_SCORE, MIN_SCORE, STRONG_SCORE, Settings


def _post(i, title=None, author=None):
    return {
        "url": f"https://reddit.com/r/SaaS/comments/{i}/x/",
        "title": title or f"post {i}",
        "subreddit": "r/SaaS",
        "author": author or f"u/user{i}",
        "score": 3,
        "comments_count": 1,
        "body": f"body of post {i}",
    }


def _wrap_collect(posts):
    """把 collect 打桩成固定候选。meta 用真实结构。"""
    def fake_collect(subreddits, keywords=None, **kwargs):
        meta = {"sweeps": len(subreddits), "kw_queries": 0, "empty": 0,
                "errors": 0, "stopped": "", "failed_subs": []}
        return posts, meta
    return fake_collect


@pytest.fixture
def stub_engine(monkeypatch):
    """stub 掉所有非本地依赖，让 run() 可以在纯离线跑完整链路。"""
    monkeypatch.setattr(hg, "translate_product", lambda product, cfg=None: "english product")
    monkeypatch.setattr(hg, "analyze_supply_demand", lambda product, cfg=None: {
        "supply_side": "a tool", "demand_side": "people who need it",
        "core_friction": "too slow", "demand_pain": "manual work",
    })
    monkeypatch.setattr(
        hg, "generate_search_keywords_with_angles",
        lambda product, cfg=None, supply_demand=None:
        [{"kw": "notion alternative"}, {"kw": "note taking app"}],
    )
    monkeypatch.setattr(ds, "match_subreddits", lambda keywords, top_n=10: ["SaaS", "startups"])


def _settings(tmp_path):
    return Settings(deepseek_key="sk-test-not-real",
                    db_path=tmp_path / "vibelocal.db")


def test_full_pipeline_counts_and_db_writes(tmp_path, stub_engine, monkeypatch):
    posts = [_post(i) for i in range(5)]
    monkeypatch.setattr(vp._collect, "collect", _wrap_collect(posts))

    # 5 条候选里只给 4 条分数；其中 10 分低于 MIN_SCORE 被过滤
    def fake_batch_score(items, product, cfg, timeout=60, supply_demand=None):
        return {
            0: {"score": 90, "reason": "strong signal"},
            1: {"score": 35, "reason": "medium signal"},
            2: {"score": 10, "reason": "irrelevant"},
            3: {"score": 60, "reason": "strong signal"},
            # id=4 故意不打分（模拟 LLM 漏掉一条）
        }

    monkeypatch.setattr(ls, "batch_score", fake_batch_score)

    conn = store.connect(_settings(tmp_path).db_path)
    sid = store.add_sub(conn, "notion 替代品")
    settings = _settings(tmp_path)

    logs = []
    stats = vp.run("notion 替代品", settings, conn, sub_id=sid, log=logs.append)

    # 逐级计数
    assert stats["posts"] == 5, "候选数"
    assert stats["fresh"] == 5, "去重后新鲜数"
    assert stats["scored"] == 4, "实际打分数（有 1 条未打分）"
    assert stats["kept"] == 3, "过阈数：90/35/60 通过，10 被 MIN_SCORE 过滤"
    assert stats["inserted"] == 3, "入库数"

    # 数据真的写进了 tmp_path 的库
    rows = store.leads_of(conn, sub_id=sid, min_score=0)
    assert len(rows) == 3
    got = {(r["score"], r["intent"]) for r in rows}
    assert got == {
        (90, "strong"),
        (35, "medium"),
        (60, "strong"),
    }

    # 所有新鲜帖都应记账（含被淘汰的 10 分那条），避免下轮重复打分
    assert len(store.seen_hashes(conn)) == 5
    conn.close()


def test_second_run_dedups_seen_posts(tmp_path, stub_engine, monkeypatch):
    """第二轮同样的候选：全部已 seen → 不再打分、不再入库。"""
    posts = [_post(i) for i in range(3)]
    monkeypatch.setattr(vp._collect, "collect", _wrap_collect(posts))
    monkeypatch.setattr(
        ls, "batch_score",
        lambda items, product, cfg, timeout=60, supply_demand=None: {
            it["id"]: {"score": 80, "reason": "r"} for it in items
        },
    )

    settings = _settings(tmp_path)
    conn = store.connect(settings.db_path)
    sid = store.add_sub(conn, "notion 替代品")

    first = vp.run("notion 替代品", settings, conn, sub_id=sid, log=lambda *_: None)
    assert first["inserted"] == 3

    second = vp.run("notion 替代品", settings, conn, sub_id=sid, log=lambda *_: None)
    assert second["posts"] == 3
    assert second["fresh"] == 0, "第二轮应识别为全看过"
    assert second["scored"] == 0
    assert second["inserted"] == 0

    # 库里仍是 3 条，没有重复
    assert len(store.leads_of(conn, sub_id=sid, min_score=0)) == 3
    conn.close()


def test_all_below_min_inserts_nothing_but_marks_seen(tmp_path, stub_engine, monkeypatch):
    posts = [_post(i) for i in range(3)]
    monkeypatch.setattr(vp._collect, "collect", _wrap_collect(posts))
    monkeypatch.setattr(
        ls, "batch_score",
        lambda items, product, cfg, timeout=60, supply_demand=None: {
            it["id"]: {"score": MIN_SCORE - 1, "reason": "weak"} for it in items
        },
    )

    settings = _settings(tmp_path)
    conn = store.connect(settings.db_path)
    sid = store.add_sub(conn, "notion 替代品")

    stats = vp.run("notion 替代品", settings, conn, sub_id=sid, log=lambda *_: None)
    assert stats["scored"] == 3
    assert stats["kept"] == 0
    assert stats["inserted"] == 0
    # 即使没入池，也要记账，否则每轮重复烧 token
    assert len(store.seen_hashes(conn)) == 3
    conn.close()


def test_no_keywords_short_circuits_before_collect(tmp_path, stub_engine, monkeypatch):
    """扩词为空 → 直接 skipped，不进入检索（验证裁剪后的短路分支没坏）。"""
    monkeypatch.setattr(
        hg, "generate_search_keywords_with_angles",
        lambda product, cfg=None, supply_demand=None: [],
    )

    def _boom(*a, **k):
        raise AssertionError("扩词为空时不应进入 collect")

    monkeypatch.setattr(vp._collect, "collect", _boom)

    settings = _settings(tmp_path)
    conn = store.connect(settings.db_path)
    sid = store.add_sub(conn, "notion 替代品")
    stats = vp.run("notion 替代品", settings, conn, sub_id=sid, log=lambda *_: None)
    assert stats["skipped"] == "no keywords"
    assert stats["inserted"] == 0
    conn.close()
