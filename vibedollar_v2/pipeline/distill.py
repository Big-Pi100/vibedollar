#!/usr/bin/env python3
"""【废弃 · P3 2026-08-21】eval_pool/signal_lexicon 链路 — V3 纯 LLM 评分,
规则库无消费方。仅保留历史, 不接生产调度 (原 v2 阶段 3: eval_pool → 规则追赶)。

从 LLM 判定的训练数据 (eval_pool) 中提取高频 signal 模式,
生成候选规则 (distilled_rules), 供人工审阅后更新 signal_lexicon。

设计:
  - 只蒸馏 LLM 判定 relevant=1 的文本 (正例)
  - 提取 n-gram (1-3 词) 高频短语 → 去停用词 → 按频率排序
  - 候选规则入 distilled_rules 表 (待审状态 pending)
  - 已蒸馏的 eval_pool 标记 trained=1 (防重复)
  - 人工审阅: python tools/distill.py --review → 显示候选
    规则更新 lexicon 是人工决策 (正则核心资产不自动改)
"""
import os
from vibedollar_v2.pipeline.db import db_conn
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path

DB_PATH = Path(os.getenv("VIBEDOLLAR_DB", str(Path(__file__).parent.parent.parent / "data" / "mcp_store.db")))

# 蒸馏参数
MIN_FREQ = 3            # 短语最少出现次数 (过滤低频噪声)
MIN_LEN = 2             # 短语最少词数
MAX_LEN = 3             # 短语最多词数
MAX_CANDIDATES = 50     # 单轮最多候选
BATCH_SIZE = 500        # 单轮蒸馏样本上限 (防一次处理过多)

# 停用词 (需求信号无关的通用词)
STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "for", "with", "without",
    "that", "this", "these", "those", "from", "into", "about", "after",
    "before", "between", "over", "under", "again", "then", "once",
    "here", "there", "when", "where", "why", "how", "all", "any",
    "both", "each", "few", "more", "most", "other", "some", "such",
    "only", "own", "same", "so", "than", "too", "very", "just",
    "would", "could", "should", "will", "can", "get", "got", "one",
    "use", "using", "used", "want", "need", "try", "like", "really",
    "good", "great", "know", "think", "new", "now", "still", "even",
    "also", "back", "well", "make", "made", "say", "said", "help",
    "looking", "look", "anyone", "someone", "something", "anything",
    "maybe", "perhaps", "probably", "problem", "issue", "question",
    "i've", "i'm", "i'd", "it's", "don't", "doesn't", "can't", "won't",
    "im", "ive", "id", "dont", "doesnt", "cant", "wont", "wouldnt",
}


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = db_conn()
    conn.execute("""CREATE TABLE IF NOT EXISTS distilled_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        phrase TEXT, freq INTEGER,
        category TEXT DEFAULT '',
        status TEXT DEFAULT 'pending',   -- pending | accepted | rejected
        ts TEXT)""")
    return conn


def _tokenize(text: str) -> list[str]:
    """清洗文本 → 小写词列表 (去标点/数字)。"""
    t = re.sub(r"[^a-zA-Z\s]", " ", (text or "").lower())
    return [w for w in t.split() if w and len(w) >= 3 and w not in STOPWORDS]


def _ngrams(words: list[str], n: int) -> list[str]:
    """n-gram 短语提取。"""
    return [" ".join(words[i:i + n]) for i in range(len(words) - n + 1)]


def distill(batch: int = BATCH_SIZE) -> dict:
    """从 eval_pool 蒸馏一轮: relevant=1 且未训练 → 高频短语候选。

    Returns:
        {"candidates": n, "trained": n, "top": [{"phrase", "freq"}]}
    """
    conn = _conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        rows = conn.execute(
            "SELECT id, text_full FROM eval_pool "
            "WHERE llm_relevant=1 AND trained=0 LIMIT ?", (batch,)).fetchall()
        if not rows:
            return {"candidates": 0, "trained": 0, "top": []}

        # 收集 n-gram 频率
        counter: Counter = Counter()
        for pid, text in rows:
            words = _tokenize(text)
            if len(words) < MIN_LEN:
                continue
            for n in range(MIN_LEN, MAX_LEN + 1):
                for g in _ngrams(words, n):
                    counter[g] += 1

        # 过滤低频 → 排序 → 取 top
        candidates = [(p, f) for p, f in counter.items() if f >= MIN_FREQ]
        candidates.sort(key=lambda x: -x[1])
        top = candidates[:MAX_CANDIDATES]

        # 入库 + 标记已训练
        n_new = 0
        for phrase, freq in top:
            cur = conn.execute("SELECT 1 FROM distilled_rules WHERE phrase=?", (phrase,)).fetchone()
            if not cur:
                conn.execute(
                    "INSERT INTO distilled_rules (phrase, freq, status, ts) VALUES (?,?,?,?)",
                    (phrase, freq, "pending", now))
                n_new += 1
        conn.execute(
            "UPDATE eval_pool SET trained=1 WHERE id IN (%s)" % ",".join("?" * len(rows)),
            [r[0] for r in rows])
        conn.commit()

        return {"candidates": n_new, "trained": len(rows),
                "top": [{"phrase": p, "freq": f} for p, f in top[:10]]}
    finally:
        conn.close()


def pending_rules() -> list[dict]:
    """待审候选规则列表。"""
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT id, phrase, freq, ts FROM distilled_rules WHERE status='pending' "
            "ORDER BY freq DESC").fetchall()
        return [{"id": r[0], "phrase": r[1], "freq": r[2], "ts": r[3]} for r in rows]
    finally:
        conn.close()


def review(accept_ids: list[int] | None = None, reject_ids: list[int] | None = None) -> dict:
    """人工审阅: 接受/拒绝候选规则。接受后供更新 lexicon 使用。

    Args:
        accept_ids: 接受的规则 id (更新为 accepted)
        reject_ids: 拒绝的规则 id (更新为 rejected)
    """
    conn = _conn()
    try:
        accepted = rejected = 0
        if accept_ids:
            conn.executemany(
                "UPDATE distilled_rules SET status='accepted' WHERE id=?",
                [(i,) for i in accept_ids])
            accepted = len(accept_ids)
        if reject_ids:
            conn.executemany(
                "UPDATE distilled_rules SET status='rejected' WHERE id=?",
                [(i,) for i in reject_ids])
            rejected = len(reject_ids)
        conn.commit()
        return {"accepted": accepted, "rejected": rejected}
    finally:
        conn.close()


def summary() -> dict:
    """蒸馏进展 (北极星: 规则追赶度)。"""
    conn = _conn()
    try:
        pending = conn.execute(
            "SELECT COUNT(*) FROM distilled_rules WHERE status='pending'").fetchone()[0]
        accepted = conn.execute(
            "SELECT COUNT(*) FROM distilled_rules WHERE status='accepted'").fetchone()[0]
        return {"pending": pending, "accepted": accepted}
    finally:
        conn.close()
