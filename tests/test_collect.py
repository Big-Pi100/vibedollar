"""检索层 collect.py 的去重与计数测试（离线，_sweep / provider 全部打桩）。

关注点：
  · 跨版块重复帖去重 —— 同一 (author, title[:80]) 只保留一条
  · 同一 url 只保留一条
  · 空 url 丢弃
  · meta 计数（sweeps / empty / stopped）
"""
import pytest

from vibelocal import collect as _collect


class _FakeProvider:
    def __init__(self):
        self.errors = 0

    def search_by_query(self, subreddit, query, limit=5, days=30, timeout=None):
        return []

    def _post_to_dict(self, p, keyword=""):
        return dict(p)


def _post(url, author="u/a", title="t", subreddit="r/home", score=1, comments=0):
    return {
        "url": url,
        "author": author,
        "title": title,
        "subreddit": subreddit,
        "score": score,
        "comments_count": comments,
        "body": "",
    }


@pytest.fixture(autouse=True)
def _stub_provider_and_polite(monkeypatch):
    # 不走真实网络、不做真实节流 sleep
    monkeypatch.setattr(_collect, "_polite", lambda: None)
    monkeypatch.setattr(_collect._arctic, "ArcticShiftProvider", lambda: _FakeProvider())
    monkeypatch.setattr(_collect._arctic, "_RATE_LIMITED", 0.0)


def test_no_subreddits_returns_empty(monkeypatch):
    posts, meta = _collect.collect([])
    assert posts == []
    assert meta["stopped"] == "no subreddits"


def test_cross_board_duplicate_by_author_title_dedup(monkeypatch):
    """同一作者 + 同一标题在两个版块出现 → 只保留一条。"""
    def fake_sweep(provider, sub, limit, days):
        if sub == "SaaS":
            return [_post("https://reddit.com/1", author="u/dup", title="Need a CRM")]
        if sub == "startups":
            # 同一人同一标题，跨版转发 → 不同 url
            return [_post("https://reddit.com/2", author="u/dup", title="Need a CRM")]
        return []

    monkeypatch.setattr(_collect, "_sweep", fake_sweep)
    posts, meta = _collect.collect(["SaaS", "startups"])
    assert len(posts) == 1, "跨版块 (author,title) 重复帖应只留一条"
    assert meta["sweeps"] == 2


def test_title_signature_normalized_case_and_whitespace(monkeypatch):
    """标题仅大小写/首尾空白不同，也算同一帖。"""
    def fake_sweep(provider, sub, limit, days):
        if sub == "SaaS":
            return [_post("https://reddit.com/1", author="u/x", title="  Need a CRM  ")]
        return [_post("https://reddit.com/2", author="u/x", title="need a crm")]

    monkeypatch.setattr(_collect, "_sweep", fake_sweep)
    posts, _ = _collect.collect(["SaaS", "startups"])
    assert len(posts) == 1


def test_same_url_dedup(monkeypatch):
    """同一 url（不同作者/标题）只保留一条。"""
    def fake_sweep(provider, sub, limit, days):
        if sub == "SaaS":
            return [_post("https://reddit.com/same", author="u/a", title="A")]
        return [_post("https://reddit.com/same", author="u/b", title="B")]

    monkeypatch.setattr(_collect, "_sweep", fake_sweep)
    posts, _ = _collect.collect(["SaaS", "startups"])
    assert len(posts) == 1


def test_distinct_posts_all_kept(monkeypatch):
    def fake_sweep(provider, sub, limit, days):
        if sub == "SaaS":
            return [_post("https://reddit.com/1", author="u/a", title="A"),
                    _post("https://reddit.com/2", author="u/b", title="B")]
        return [_post("https://reddit.com/3", author="u/c", title="C"),
                _post("https://reddit.com/4", author="u/d", title="D")]

    monkeypatch.setattr(_collect, "_sweep", fake_sweep)
    posts, meta = _collect.collect(["SaaS", "startups"])
    assert len(posts) == 4
    assert meta["sweeps"] == 2
    assert meta["empty"] == 0


def test_empty_url_dropped(monkeypatch):
    def fake_sweep(provider, sub, limit, days):
        return [_post("", author="u/a", title="A"),
                _post("https://reddit.com/ok", author="u/b", title="B")]

    monkeypatch.setattr(_collect, "_sweep", fake_sweep)
    posts, _ = _collect.collect(["SaaS"])
    assert [p["url"] for p in posts] == ["https://reddit.com/ok"]


def test_empty_board_counted(monkeypatch):
    def fake_sweep(provider, sub, limit, days):
        return [] if sub == "emptyboard" else [_post("https://reddit.com/1")]

    monkeypatch.setattr(_collect, "_sweep", fake_sweep)
    posts, meta = _collect.collect(["good", "emptyboard"])
    assert meta["empty"] == 1
    assert "emptyboard" in meta["failed_subs"]


def test_max_subs_limit(monkeypatch):
    calls = []

    def fake_sweep(provider, sub, limit, days):
        calls.append(sub)
        return []

    monkeypatch.setattr(_collect, "_sweep", fake_sweep)
    _collect.collect(["a", "b", "c", "d", "e"], max_subs=2)
    assert calls == ["a", "b"], "max_subs 应截断版块数量"
