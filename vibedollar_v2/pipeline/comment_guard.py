#!/usr/bin/env python3
"""评论候选质量闸 (P2, 2026-09-18 owner 已拍板) —— bot/样板**不入池** + 仅按完全相同正文去重。

背景 (证据: docs/e2e-product-flow-report-20260918.md P2):
  一次领取 10 条里 **5 条正文完全相同** —— r/smallbusiness 的 AutoModerator 置顶样板
  ("**Please do not conduct market research on our community.**"), 而命中的关键词正是
  'market research'。有界抽样 3000 条评论候选: **AutoModerator=241 (8.0%)**, 第二名仅 18。
  影响: 约 8% 的评论线索是机器人样板 (这条恰好是社区在警告不要做市场调研), 客户白花评分精力。

owner 口径 (三条, 全部在**采集入库前**生效):
  ① author == AutoModerator                  -> 丢;
  ② 正文命中 **bot 签名指纹**(下表, 常量表)     -> 丢;
  ③ **完全相同正文**去重 (归一化**仅去首尾空白**) -> 只保留最早一条。

为什么指纹是**常量表**而不是"启发式"(比如作者名带 bot): 实测候选作者里有
  'Codrobotai' / 'InvisibleBlueRobot' 这类**真人**用户名, 按模式匹配会误杀。
  表是唯一扩展点: 要加就加在 BOT_BODY_SIGNATURES / BOT_AUTHORS, 别在调用处写正则。

被丢掉的候选**不入池** -> 自然不产生领取与计费 (计费点 = lead_pool.first_claimed_at,
  见 pipeline/billing.py 头注释)。存量已入池的走 nondeliverable_reason 标记
  (**不删行 / 不改 delivered_log / 不改计费历史**), 由 vibe_leads / 健康计数侧排除。
"""
from __future__ import annotations

import hashlib

# ── ① 作者黑名单 ────────────────────────────────────────────────────────────
# 只放**确定是机器人**的账号名 (小写比较)。扩展点唯一, 见模块 docstring。
BOT_AUTHORS = frozenset({
    "automoderator",
})

# ── ② 正文签名指纹 (小写子串匹配) ───────────────────────────────────────────
# 命中任意一条 = 机器人样板。前两条是 Reddit 全站 bot 的标准落款
# (实测 r/smallbusiness 那条 1386 字的 AutoModerator 样板尾部就是第 1、2 条),
# 第三条是 AutoModerator 的"已记录你的帖子"通知开头。
BOT_BODY_SIGNATURES = (
    "i am a bot, and this action was performed automatically",
    "contact the moderators of this subreddit",
    "automoderator has recorded your post",
)

# ── 三类的"不可交付"标记值 (写 lead_pool.nondeliverable_reason) ─────────────
NONDELIVERABLE_BOT_AUTHOR = "nondeliverable_bot_author"
NONDELIVERABLE_BOT_SIGNATURE = "nondeliverable_bot_signature"
NONDELIVERABLE_DUP_BODY = "nondeliverable_dup_body"
# 巡检/统计用: 三类的固定枚举 (顺序 = 判定优先级)
NONDELIVERABLE_REASONS = (NONDELIVERABLE_BOT_AUTHOR,
                          NONDELIVERABLE_BOT_SIGNATURE,
                          NONDELIVERABLE_DUP_BODY)
# 库里该列的合法值 (含空串 = 可交付)。DDL 不加 CHECK (存量迁移要能放宽), 值域由本表守。
NONDELIVERABLE_LABELS_ZH = {
    NONDELIVERABLE_BOT_AUTHOR: "机器人作者 (AutoModerator)",
    NONDELIVERABLE_BOT_SIGNATURE: "正文命中 bot 签名指纹",
    NONDELIVERABLE_DUP_BODY: "完全相同正文 (非最早一条)",
}


def norm_body(body) -> str:
    """正文归一 —— **仅去首尾空白** (owner 口径: 不做小写/标点/空白折叠)。

    刻意只做 strip: "完全相同正文"就是这个意思; 折叠空白会把
    "...done." 与 "...done. " 判成同一条, 也会让真实内容不同的两条相撞。
    """
    return str(body if body is not None else "").strip()


def body_hash(body) -> str:
    """正文指纹 = md5(归一化正文) 的 32 位 hex (与 PG 侧 md5(btrim(body)) 逐字节一致)。

    存 lead_pool.body_hash —— 去重键。**32 位**而不是 url_hash 那样的 16 位:
    该列只用于评论去重查询, 不参与唯一索引, 半截 hex 徒增碰撞面。
    """
    return hashlib.md5(norm_body(body).encode("utf-8")).hexdigest()


def is_bot_author(author) -> bool:
    """作者是否在 bot 黑名单里 (大小写不敏感)。"""
    return str(author or "").strip().lower() in BOT_AUTHORS


def matched_bot_signature(body) -> str:
    """正文命中的**第一条**签名指纹原文; 没命中 -> "" (可判伪, 便于日志/测试断言)。"""
    low = norm_body(body).lower()
    if not low:
        return ""
    for sig in BOT_BODY_SIGNATURES:
        if sig in low:
            return sig
    return ""


def drop_reason(author, body) -> str:
    """入库前判定: 该评论该不该**丢弃** -> 命中返回 NONDELIVERABLE_*, 否则 ""。

    优先级 作者 > 签名 (与 NONDELIVERABLE_REASONS 同序): 同一条评论两种都命中时,
    标记取更确定的那个 (AutoModerator 是铁证; 签名可能出现在用户引用的文本里)。
    """
    if is_bot_author(author):
        return NONDELIVERABLE_BOT_AUTHOR
    if matched_bot_signature(body):
        return NONDELIVERABLE_BOT_SIGNATURE
    return ""


def is_nondeliverable(reason) -> bool:
    """该标记值是否 = 不可交付 (空/None = 可交付)。"""
    return str(reason or "").strip() != ""


def label_zh(reason) -> str:
    """标记值 -> 中文说明 (响应/文档用; 未知值原样返回)。"""
    r = str(reason or "").strip()
    return NONDELIVERABLE_LABELS_ZH.get(r, r)


# 供 SQL 侧引用的标记值域
SQL_REASON_IN = "(" + ", ".join("'" + r + "'" for r in NONDELIVERABLE_REASONS) + ")"
