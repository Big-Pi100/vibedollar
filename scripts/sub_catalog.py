#!/usr/bin/env python3
"""sub_catalog — 全量 sub 注册表枚举工具 (2026-09-02 rereview B → 2026-09-03
定稿迁移主库)。

背景: Arctic Shift /api/subreddits/search 游标翻页枚举全量 sub 目录 (真实
数据 — 非盲猜) → 全量入库 (去 NSFW/黑名单即可 — 关键词不预设不过滤 —
post-store-expansion §5.6.1)。

2026-09-03 (B1 迁主库 — 用户定稿): 注册表 = 主产品数据资产 (服务所有客户
— 消费者 reserve_sync 热度排名 / B3 订阅匹配 均在主侧) — 落主库
sub_catalog (post_store.init_tables 建表) — topic_kw 降级标注 (不挡入库)。
原 marketing.db 落点作废 (工具历史) — 本工具经 vibedollar_v2.pipeline.
post_store helpers 写主库 (与 expand_post_store 同模式 — 生产强制 PG)。

用法 (VPS — 生产 PG):
  python scripts/sub_catalog.py --min 50 --scan             # 游标枚举入库
                                                            # (2026-09-13 owner: 门槛 5000 → 50)
  python scripts/sub_catalog.py --register-used             # 在用 sub 补登记 (幂等)
  python scripts/sub_catalog.py --after <utc> --pages N      # 断点续跑
  python scripts/sub_catalog.py --verify                     # 试拉验证帖量
  python scripts/sub_catalog.py --top N [--kw saas]          # 浏览目录
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request

# 2026-09-03: 强制生产 PG (注册表主库 — 默认 sqlite 会把目录写进本地 SQLite —
# 生产不生效 — 与 expand_post_store 同模式)
os.environ.setdefault("VIBEDOLLAR_DB_MODE", "postgres")

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)
for _base in (ROOT, "/opt/vibedollar"):
    if _base not in sys.path:
        sys.path.insert(0, _base)

# 模块级防遮蔽 (2026-09-02): scripts/inspect.py 遮蔽标准库 — verify import
# providers → dataclasses → inspect 崩 — 运行期移除脚本目录 (只用 ROOT 依赖)
if _here in sys.path:
    sys.path.remove(_here)

ENDPOINT = "https://arctic-shift.photon-reddit.com/api"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "Chrome/146.0.0.0 Safari/537.36"),
    "referer": "https://arctic-shift.photon-reddit.com/download-tool",
}

# 营销相关话题关键词 (sub 名命中 — 标注用 — 2026-09-03 定稿: 不挡入库 —
# 仅 topic_kw/topic_score 标注列供人工浏览参考)
TOPIC_KWS = (
    "saas", "smallbusiness", "small_business", "startup", "startups", "entrepreneur",
    "marketing", "digitalmarketing", "b2b", "growth", "sales", "seo", "ppc",
    "leadgen", "lead_generation", "indiehacker", "sideproject", "side_hustle",
    "sidehustle", "freelanc", "webdev", "nocode", "no_code", "product", "crm",
    "emailmarket", "automation", "chatbot", "ecommerce", "shopify",
    "saasmarketing", "contentmarket", "socialmedia", "affiliate", "onlinemarketing",
    "email", "coldemail", "outreach", "landingpage", "conversion",
    "buildinpublic", "build_in_public", "facebookads", "marketresearch",
    "juststart", "just_start", "advertising", "digitalagency", "funnel",
    "copywriting", "coworking", "bootstrap", "growthhacking", "branding",
    "ux", "userexperience", "customersuccess", "salesforce", "hubspot",
    "marketingautomation", "contentcreation", "influencermarketing", "paidads",
    "googleads", "sem", "cpc", "roi", "analytics", "dataanalysis", "dropshipping",
    "smallbiz", "momandpop", "soloentrepreneur", "indiemaker", "microsaas",
    "mvp", "producthunt", "bettermarketing", "onlinebusiness", "ecom",
)

# sub 名黑名单 (垃圾/NSFW/泛主题 — 宁缺勿猜 — 入库排除)
# 2026-09-15 (P4-1): 深游标 + 大页 → 上游**查询超时**, 却以 HTTP 422 返回
# (body 实测 = {"error":"Timeout. Maybe slow down a bit"})。该游标下实测
# limit<=30 通、>=50 一律 422 → 触发时先"降页重试", 而不是直接停批。
DEGRADE_LADDER = (10, 5)
BLOCK_SUB = {"announcements", "funny", "gaming", "askreddit", "pics", "aww",
             "worldnews", "todayilearned", "videos", "politics", "nsfw", "gonewild",
             "memes", "dankmemes", "cryptocurrency", "wallstreetbets",
             "relationship_advice", "amitheasshole", "tifu"}


def _get(url: str, timeout: int = 25) -> dict | None:
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        # 2026-09-15 (P4-1): ① 打**上游报文** ② URL 不再截到 90 字符。
        # 旧写法只打 "HTTP Error 422: Unprocessable Entity"（无 body）+ 把 URL 截在
        # "&limit=100" 正好看起来像"少了 sort 参数" → 把"上游超时"误读成"翻页硬上限"。
        detail = ""
        _rd = getattr(e, "read", None)
        if callable(_rd):
            try:
                detail = _rd().decode("utf-8", "replace")[:120]
            except Exception:  # noqa: BLE001
                detail = ""
        print(f"  ⚠️ 请求失败 {url[:200]}: {str(e)[:60]}"
              + (f" | body={detail}" if detail else ""))
        if "422" in str(e):
            time.sleep(15)  # 2026-09-02: 422 限流退避 — 重试一次 (大区间
                            # 扫描常被 422 打断 — 不加退避必中断)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "vibedollar-subcat/1.0"})
                r = urllib.request.urlopen(req, timeout=20)
                return json.loads(r.read())
            except Exception as e2:  # noqa: BLE001
                print(f"  ⚠️ 422 重试失败: {str(e2)[:80]}")
        return None


def _norm_ident(s: str) -> str:
    """标识符 → 可匹配文本: CamelCase/下划线/连字符拆成空格分隔再小写。

    2026-09-12 (精度修复的一部分): 子版块名大量是 CamelCase 复合名
    (`ReferralAffiliateCode`)。若不拆, 关键词 `affiliate` 夹在词中间会被
    "至少一侧词边界"规则挡掉 (实测误伤), 而纯子串匹配又会把
    `musicproduction` 判成命中 `product`。先拆再匹配, 两类就分得开:
      ReferralAffiliateCode → "referral affiliate code" → 命中 affiliate ✓
      saasmarketing         → "saasmarketing"           → 命中 saas (前缀) ✓
      musicproduction       → "musicproduction"         → 不命中 product ✓
    """
    t = str(s or "")
    t = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", t)
    t = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", t)
    return re.sub(r"[_\-]+", " ", t).lower()


def _topic_hit(name: str, desc: str = "") -> tuple[str, int]:
    """sub 名 + 简介 → (命中关键词, 权重分) — 标注用。

    2026-09-02 初版: 只看**名字** (短词 ≤3 字符需词边界, 4+ 走子串)。
    2026-09-12 (C6 长尾可挑性): 扩到**简介** —— 长尾小 sub 的名字五花八门
    (实测 500–5k 区间前几页全是 r/fr、r/zh、r/pt 这类语言区), 只看名字召回极低;
    相关性信号主要在 `public_description` (枚举时就已入库, 零额外请求)。
    权重: **名字命中 2 分 / 仅简介命中 1 分** (score 仅供排序与浏览, 无阈值耦合 —
    已核 `topic_score` 只在 catalog_list/--top 排序用)。
    边界: 见 `_KW_RE` 注释 (≤3 两侧边界 / ≥4 至少一侧), 先 `_norm_ident` 拆 CamelCase。
    """
    n = _norm_ident(name)
    d = _norm_ident(desc)
    # 原名 + 拆名**取并集** (2026-09-12): 词表里既有连写复合词 (`socialmedia`,
    # `saasmarketing`) 也有单词 (`affiliate`), 两类需要不同的文本形态 ——
    #   SocialMediaLounge → 拆名 "social media lounge" 命中不了 socialmedia,
    #                       但原名 "socialmedialounge" 前缀命中 ✓
    #   ReferralAffiliateCode → 原名里 affiliate 夹在词中间会被边界挡住,
    #                       拆名 "referral affiliate code" 命中 ✓
    # 并集后两类都在, 而 musicproduction→product 这类词中间假阳性仍被边界挡住。
    raw_n, raw_d = str(name or "").lower(), str(desc or "").lower()
    hits_name = {m.group(0).lower() for m in _KW_RE.finditer(n)}
    hits_name |= {m.group(0).lower() for m in _KW_RE.finditer(raw_n)}
    hits_desc = ({m.group(0).lower() for m in _KW_RE.finditer(d)}
                 | {m.group(0).lower() for m in _KW_RE.finditer(raw_d)}) - hits_name
    if not hits_name and not hits_desc:
        return "", 0
    score = 2 * len(hits_name) + len(hits_desc)
    label = max(hits_name or hits_desc, key=len)
    return label, score
    rep = max(hits, key=len)
    return rep, len(hits)


# 关键词交替正则 (长的优先 — 避免 "saas" 先吃掉 "microsaas" 的子串)
# 边界规则 (2026-09-12 修精度): ≤3 字符 → **两侧**都要词边界 (防 "sem" 命中 "system");
# ≥4 字符 → **至少一侧**词边界。理由是实测撞到的两类:
#   · "musicproduction" 命中 `product` (production 里含 product) → 假阳性, 要挡住
#   · "saasmarketing" 命中 `saas` (复合名, 前端就是关键词) → 真阳性, 要保留
# 两侧边界会把后者也挡掉, 纯子串又会放前者进来 → 单侧边界正好分开这两类。
_KW_RE = re.compile("|".join(
    (rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])" if len(k) <= 3
     else rf"(?<![a-z0-9]){re.escape(k)}|{re.escape(k)}(?![a-z0-9])")
    for k in sorted(TOPIC_KWS, key=len, reverse=True)), re.I)


def reannotate(dry: bool = False, limit: int = 0) -> dict:
    """本地重跑标注 (零 API 请求): 用 名 + 简介 重算 `topic_kw/topic_score`。

    2026-09-12 (C6): 老行是按**名字**标的, 长尾小 sub 召回极低 → C6 枚举完/平时
    都可跑一次本函数把存量刷新 (幂等; 只 UPDATE 这两列, 不碰其它列)。
    `dry=True` 只报会改多少行 + 样例, 不写库。
    """
    from vibedollar_v2.pipeline import post_store
    c = post_store._conn()
    stat = {"scanned": 0, "changed": 0, "gained": 0, "top": []}
    kw_count: dict[str, int] = {}
    samples: list[str] = []
    try:
        sql = ("SELECT display_name, COALESCE(public_description,''), "
               "COALESCE(topic_kw,''), COALESCE(topic_score,0) FROM sub_catalog")
        if limit:
            sql += f" LIMIT {int(limit)}"
        rows = c.execute(sql).fetchall()
        pending = []
        for name, desc, old_kw, old_score in rows:
            stat["scanned"] += 1
            kw, score = _topic_hit(str(name), str(desc))
            if kw == (old_kw or "") and int(score) == int(old_score or 0):
                continue
            stat["changed"] += 1
            if int(score) > int(old_score or 0):
                stat["gained"] += 1
            if kw:
                kw_count[kw] = kw_count.get(kw, 0) + 1
            if len(samples) < 8:
                samples.append(f"{name}: ({old_kw or '-'},{old_score}) → ({kw or '-'},{score})")
            pending.append((kw, int(score), str(name)))
        if not dry:
            for i, (kw, score, name) in enumerate(pending, 1):
                c.execute("UPDATE sub_catalog SET topic_kw=?, topic_score=? "
                          "WHERE display_name=?", (kw, score, name))
                if i % 500 == 0:
                    c.commit()
            c.commit()
            # 顺带清理: 老行里"有标注但名字+简介已不命中"的已被上面覆盖为 ('',0)
        stat["top"] = sorted(kw_count.items(), key=lambda x: -x[1])[:10]
        stat["samples"] = samples
        return stat
    finally:
        c.close()


def scan(min_subs: int, max_subs: int, dry: bool = False,
         page_limit: int = 25, max_pages: int = 2000,
         interval: float = 4.0, after_start: int = 0,
         cursor_file: str = "", band: str = "") -> int:
    """游标翻页枚举 sub 目录 → 全量入库 (2026-09-02 实测: sort_type=
    created_utc&sort=asc + after 游标 → 零 422 — 不传 max_subscribers
    (大区间触发 422) — min_subscribers=下限过滤)。

    2026-09-09 (C 组 — 月度纯数据刷新): 限流重试加强 (422/空 → 3 次退避
    20s 递增, 仍失败才停 — 月度大扫不再一次 422 就中断); 停时打印
    "--after <游标>" 供断点续跑 (或配 --after-latest 自动续)。

    2026-09-12 (C6 小 sub 区间补全): 新增 `cursor_file` —— 独立游标文件,
    每拉完一页即落盘。**不能对 500–5k 区间用 `--after-latest`**: 那个游标取自
    整表 MAX(created_utc) (≥5k 区间已扫到 2026-07), 会让本次枚举直接跳到最新、
    跳过整个区间。走到末尾时打印 "✅ 枚举到末尾" 供看守进程判完成。

    2026-09-15 (P4-1 — 修 C6 卡死 2 天的真因): `page_limit` 默认 100 → **25**。
    根因**不是**"接口有深翻页上限"（旧结论），而是**深游标 + 大页 → 上游查询超时**，
    却以 HTTP 422 返回（body: "Timeout. Maybe slow down a bit"）；旧代码退避重试耗尽后
    直接 break，于是**看起来**像"翻到底了"。该游标实测：limit<=30 → 200，>=50 → 422。
    配套：失败时**先降页（阶梯 25→10→5，见 DEGRADE_LADDER）、再退避**，并把上游报文打进日志。
    为何"降页优先于退避"：实测这是"页太大"而非真限流 —— 退避 120s 治不了它（白等），
    缩小页则立刻能过（首轮重测即从"卡在页 1"变成"页 1 降页成功后连续推进"）。
    注：`--pages` 需按比例放大，否则单轮覆盖变少（supervisor 已 400 → 1600）。
    """
    from vibedollar_v2.pipeline import post_store
    added = skipped = 0
    after = after_start
    page = 0
    done = False
    if cursor_file and not after:
        try:
            with open(cursor_file, "r", encoding="utf-8") as f:
                after = int((f.read() or "0").strip() or 0)
            if after:
                print(f"  --cursor-file 续跑: 游标 {after}"
                      f" ({time.strftime('%Y-%m-%d', time.localtime(after))})")
        except Exception:  # noqa: BLE001 — 无文件/坏内容 → 从头
            after = 0
    try:
        def _url(limit: int) -> str:
            u = (f"{ENDPOINT}/subreddits/search?min_subscribers={min_subs}"
                 f"&limit={limit}&sort_type=created_utc&sort=asc")
            if after > 0:
                u += f"&after={after}"
            if max_subs and max_subs < 10 ** 9:
                u += f"&max_subscribers={max_subs}"
            return u

        while page < max_pages:
            url = _url(page_limit)
            d = _get(url)
            # 2026-09-18: **把"上游正常应答但没有行"与"请求失败"分开**。
            #   旧写法 `if not d or not d.get("data")` 把两者混为一谈: 带已枚举到末端时上游
            #   返回 data=[] → 被判成"失败" → 降页+退避后 break(done=False) → catalog_band_complete
            #   永不写 → 该带**永远 stale、每轮白跑**。实测证据: 50k-100k / 100k-1M / 1M+ 三个带
            #   page=0、last_pass_done_at=NULL、每遍各耗 35s; 判据 old=5 vs new(last_pass_done)=5
            #   → 说明"走到末端"这个状态**从来没被写下来过**。
            #   asc + after 语义下, "应答无行"就是带末端 → 记 done (会走 catalog_band_complete)。
            #   代价: 上游偶发空 data 会被当成"该带走完", 最多 6h 后才重扫 —— 可接受且自愈。
            if d and not d.get("data") and not d.get("error"):
                print(f"  页 {page+1}: 上游应答无行 (data 空) → 视为该带末端")
                done = True
                break
            if not d or not d.get("data"):
                got = False
                # 2026-09-15 (P4-1): **先降页，再退避**。
                # 失败主因是"深游标 + 大页"→ 上游查询超时(伪装 422)：对这种情况
                # 退避 120s 完全无用（实测白等），而缩小页立刻能过。
                # 阶梯 25 → 10 → 5，第一档能过就锁定，本轮后续都沿用（不再每页重撞）。
                for _lim in [x for x in DEGRADE_LADDER if x < page_limit]:
                    print(f"  页 {page+1}: 无数据/超时 → 降页重试 (limit {page_limit} → {_lim})")
                    d = _get(_url(_lim))
                    if d and d.get("data"):
                        got = True
                        page_limit = _lim
                        print(f"  页 {page+1}: 降页成功 → 本轮后续沿用 limit={page_limit}")
                        break
                # 阶梯走完仍失败 → 才按"真限流"退避重试 (20/40/60s)
                if not got:
                    # 2026-09-18 (owner 拍板 ②): 页级退避**默认封顶 10s** (可 CATALOG_RETRY_SLEEPS 覆盖)。
                    #   实测(C6 分带轮转, 清窗): 8 带里 3 带 **0 次 422** 却卡在
                    #   "页 1: 无数据/超时 — sleep 40s 重试" → 一片 60s 只够 1 页 → 每循环都喂不到。
                    #   降页(25→10→5, 治"页太大")已先行; 剩下的退避是治"真限流", 单片内 40/60s 太贵,
                    #   而**跨轮次**本来就会重试(游标持久化) → 封顶 10s 更划算。
                    try:
                        _sleeps = [int(x) for x in os.environ.get(
                            "CATALOG_RETRY_SLEEPS", "10 10 10").split()]
                    except Exception:  # noqa: BLE001 — 脏值退回默认
                        _sleeps = [10, 10, 10]
                    for _attempt in _sleeps:
                        print(f"  页 {page+1}: 无数据/超时 — sleep {_attempt}s 重试...")
                        time.sleep(_attempt)
                        d = _get(_url(page_limit))
                        if d and d.get("data"):
                            got = True
                            break
                if not got:
                    print(f"  页 {page+1}: 降页+退避均失败 — 停 (已 {page} 页)"
                          f" — 续跑加 --after {after} 或 --after-latest")
                    break
            rows = d["data"]
            if not rows:
                done = True
                break  # 拉完
            after = int(rows[-1].get("created_utc") or 0)
            page += 1
            page_rows: list[dict] = []
            for r in rows:
                name = str(r.get("display_name") or "").strip()
                subs = int(r.get("subscribers") or 0)
                if not name or name.lower() in BLOCK_SUB or r.get("over18"):
                    skipped += 1
                    continue
                meta = r.get("_meta") or {}
                num_posts = int(meta.get("num_posts") or -1)
                pub_desc = str(r.get("public_description") or "")[:2000]
                # 标注用 名 + 简介 (pub_desc 必须先算出来 — 2026-09-12)
                kw, score = _topic_hit(name, pub_desc)
                act = r.get("active_user_count")
                act = int(act) if isinstance(act, int) else -1
                page_rows.append({
                    "display_name": name, "subscribers": subs,
                    "active_users": act, "num_posts": num_posts,
                    "public_description": pub_desc,
                    "created_utc": int(r.get("created_utc") or 0),
                    "over18": 1 if r.get("over18") else 0,
                    "topic_kw": kw, "topic_score": score,
                    # ── 规则载体 (2026-09-14 owner: 先全量修 rules, 再结构化分析) ──
                    # 同一响应白拿: submit_text(版主自写发帖须知) / description(侧栏全文)
                    # + 两个门槛布尔。实测非空率: submit_text 69/100、description 98/100。
                    # 出处显式记在 rules_source (简介**不是**规则, 消费方必须能分辨)。
                    "submit_text": str(r.get("submit_text") or "")[:4000],
                    "description": str(r.get("description") or "")[:4000],
                    "rules_source": ("submit_text"
                                     if str(r.get("submit_text") or "").strip()
                                     else ("public_description" if pub_desc.strip() else "")),
                    "restrict_commenting": r.get("restrict_commenting"),
                    "link_flair_enabled": r.get("link_flair_enabled"),
                    "rules_fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
            if not dry:
                post_store.catalog_upsert(page_rows)
            added += len(page_rows)
            if cursor_file:
                # 每页落盘 (页级幂等 upsert — 崩了最多重做一页)
                try:
                    with open(cursor_file, "w", encoding="utf-8") as f:
                        f.write(str(after))
                except Exception:  # noqa: BLE001
                    pass
            if band and not dry:
                # 分带轮转 (2026-09-15): **每页推进**都刷新 last_progress_at ——
                # 巡检据此判"这一带是不是停滞了"。状态写失败**不得中断扫描**
                # (状态是观测设施, 扫描才是正事)。
                try:
                    post_store.catalog_band_progress(band, after, len(page_rows))
                except Exception as e:  # noqa: BLE001
                    print(f"  ⚠️ 分带状态写入失败 ({band}): {e!r}")
            if page % 25 == 0 or page == 1:
                print(f"  页 {page}: 本页 {len(page_rows)} 入库 — 累计 {added}"
                      f" (游标 {after} — {time.strftime('%H:%M:%S')})")
            time.sleep(interval)
    finally:
        pass
    if band and done and not dry:
        # 只有**真的走到带末端**才写 last_pass_done_at（供人看，不作告警判据）；
        # 撞 422 停批**不算完成** —— cursor 已持久化，该带下轮续跑。
        try:
            post_store.catalog_band_complete(band, added)
        except Exception as e:  # noqa: BLE001
            print(f"  ⚠️ 分带完成标记写入失败 ({band}): {e!r}")
    print(f"\n目录扫描: 新增/更新 {added} | 跳过 {skipped}"
          + (" (dry-run)" if dry else "")
          + f" (游标 {page} 页 — subs {min_subs}-{max_subs}"
          + (f", 带 {band}" if band else "") + ")"
          + ("  ✅ 枚举到末尾" if done else f"  ⏸ 未到末尾, 续跑游标 {after}"))
    return added


def verify(limit: int = 200) -> int:
    """试拉目录内未验证 sub 的 90 天帖量 (fetch_subreddit_posts 复用 —
    帖量密度实证 — 防目录里有名无实)。"""
    from vibedollar_v2.pipeline import post_store
    from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
        ArcticShiftProvider)
    prov = ArcticShiftProvider()
    # 主库直读 (未验证 sub — 标注分降序)
    c = post_store._conn()
    try:
        rows = c.execute(
            "SELECT display_name FROM sub_catalog WHERE fetched=0 "
            "ORDER BY topic_score DESC, subscribers DESC LIMIT ?",
            (limit,)).fetchall()
    finally:
        c.close()
    if not rows:
        print("无待验证 sub (全 fetched)")
        return 0
    n = 0
    for (name,) in rows:
        try:
            posts = prov.fetch_subreddit_posts(name, limit=100, days=90)
            # 2026-09-17 (P0-3): 与 C2 **同一套口径** —— 走 estimate_dimensions 一次出
            # 四个量纲 (原先这里写 len(posts) 原始条数, 与 C2 的 90 天外推不一致 →
            # 两条量体路径给出不同 posts_90d, 会让 P1/P2 目标在两条路径间跳变)。
            from scripts.backfill_sub_catalog import estimate_dimensions
            _dims = estimate_dimensions(posts or [], 90, int(time.time()))
            post_store.catalog_mark_fetched(
                name, _dims["posts_90d"], posts_7d=_dims["posts_7d"],
                comments_7d=_dims["comments_7d"], comments_90d=_dims["comments_90d"])
            print(f"  ✅ r/{name}: 90d 抽样 {len(posts or [])} 帖 → "
                  f"量纲 {_dims['posts_90d']}帖/{_dims['comments_90d']}评")
            n += 1
        except Exception as e:  # noqa: BLE001
            post_store.catalog_mark_fetched(name, -2)
            print(f"  ⚠️ r/{name} 拉取失败: {str(e)[:50]}")
        time.sleep(1.5)
    print(f"\n验证 {n} 个 sub")
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="sub_catalog — 全量注册表枚举")
    ap.add_argument("--scan", action="store_true", help="枚举入库 (游标翻页)")
    ap.add_argument("--min", type=int, default=50, help="最小订阅数 (2026-09-13 owner 定调: 5000 → 50)")
    ap.add_argument("--max", type=int, default=0,
                    help="最大订阅数 (可选收窄 — 默认 0=不限制)")
    ap.add_argument("--after", type=int, default=0,
                    help="created_utc 游标起点 (断点续跑 — 默认 0 从头)")
    ap.add_argument("--after-latest", action="store_true",
                    help="2026-09-09: 自动从 sub_catalog MAX(created_utc) 续扫"
                         " (月度增量刷新 — 补新 sub + upsert 刷新已有行体量;"
                         " 幂等, 断点续跑天然支持)")
    ap.add_argument("--pages", type=int, default=2000, help="页数上限")
    ap.add_argument("--interval", type=float, default=4.0,
                    help="翻页间隔秒 (实测 4s 稳 — VPS 严可加大)")
    ap.add_argument("--cursor-file", default="",
                    help="C6 (2026-09-12): 独立游标文件 — 每页落盘, 断点续跑"
                         " (500–5k 区间**不要**用 --after-latest: 整表 MAX 会让它跳过整个区间)")
    ap.add_argument("--dry-run", action="store_true", help="只看不写")
    ap.add_argument("--verify", action="store_true", help="试拉验证帖量")
    ap.add_argument("--reannotate", action="store_true",
                    help="本地重跑标注 (名+简介 → topic_kw/topic_score; 零 API 请求, 幂等)")
    ap.add_argument("--limit", type=int, default=0, help="--reannotate 只处理前 N 行")
    ap.add_argument("--top", type=int, default=0, help="看 top N 候选 (score)")
    ap.add_argument("--register-used", action="store_true",
                    help="2026-09-13 (owner 定调 ②): 把\"我们在用的 sub\""
                         "(订阅清单 ∪ 拉取池 ∪ 评论语料 ∪ 出过线索) 一次性补登记进"
                         " sub_catalog (fetched=0 → C2 补体量); 幂等")
    ap.add_argument("--band", default="",
                    help="分带轮转(计划文档 §5.2 第 2/3 条): 带名(如 500-5k)或 auto —— "
                         "从 sub_catalog_band_state 取 min/max/游标, 并把推进/完成写回该表")
    ap.add_argument("--band-list", action="store_true", help="打印各带轮转状态")
    ap.add_argument("--list", action="store_true", help="列目录")
    ap.add_argument("--kw", default="", help="按标注关键词过滤 (单个)")
    args = ap.parse_args()

    if args.register_used:
        # 2026-09-13 (owner 定调 ②): 存量补登记 — 我们在用的 sub 一次性进目录
        from vibedollar_v2.pipeline import post_store
        r = post_store.catalog_register_used()
        print(f"\n补登记: 在用 sub 并集 {r['sources']} 个 → **新登记 {r['inserted']} 行**"
              f" (fetched=0, C2 下轮补体量)")
        return
    if args.reannotate:
        st = reannotate(dry=args.dry_run, limit=args.limit)
        print(f"\n标注重跑{' (dry-run)' if args.dry_run else ''}: "
              f"扫描 {st['scanned']} 行 | 变更 {st['changed']} 行 "
              f"(其中命中分上升 {st['gained']})")
        print(f"  命中词 top10: {st['top']}")
        for s in st.get("samples", []):
            print(f"    {s}")
        return
    if args.band_list:
        from vibedollar_v2.pipeline import post_store
        # 英文表头 + 宽字段: 中文表头在等宽终端里宽度对不齐(CJK 双宽)
        print(f"{'band':<9}{'subs':<20}{'cursor(date)':<26}{'processed':<11}"
              f"{'last_progress':<21}{'last_pass_done':<21}passes")
        for b in post_store.catalog_band_rows():
            _cu = b["cursor"]
            _cd = (time.strftime("%Y-%m-%d", time.localtime(_cu)) if _cu else "from-start")
            _hi = "inf" if b["max_subs"] >= 10 ** 9 else str(b["max_subs"])
            print(f"{b['band']:<9}{str(b['min_subs']) + '-' + _hi:<20}"
                  f"{str(_cu) + ' (' + _cd + ')':<26}{b['processed_total']:<11}"
                  f"{(b['last_progress_at'] or '-')[:19]:<21}"
                  f"{(b['last_pass_done_at'] or '-')[:19]:<21}{b['passes']}")
        return
    if args.scan:
        after_start = args.after
        if args.after_latest:
            # 2026-09-09: 自动读水位续扫 (月度增量) — 从当前 MAX 起, 扫到最新
            from vibedollar_v2.pipeline import post_store
            _c = post_store._conn()
            try:
                _r = _c.execute("SELECT MAX(created_utc) FROM sub_catalog").fetchone()
                after_start = int(_r[0] or 0) if _r else 0
            finally:
                _c.close()
            print(f"  --after-latest: 游标起点 = {after_start}"
                  f" ({time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(after_start))})")
        _band, _min, _max, _cursor_file = "", args.min, args.max, args.cursor_file
        if args.band:
            from vibedollar_v2.pipeline import post_store
            _b = (post_store.catalog_band_next() if args.band == "auto"
                  else post_store.catalog_band_get(args.band))
            if not _b:
                print(f"❌ 分带状态表取不到 [{args.band}] —— 先让 init_tables 建表/写种子，"
                      f"或用 --band-list 看现有带名")
                return
            _band, _min, _max = _b["band"], _b["min_subs"], _b["max_subs"]
            after_start = _b["cursor"]          # 带模式: 游标以状态表为准
            _cursor_file = ""                    # 不混用游标文件
            print(f"  分带轮转: 认领 [{_band}] (subs {_min}-{_max}), "
                  + (f"续跑游标 {after_start} "
                     f"({time.strftime('%Y-%m-%d', time.localtime(after_start))})"
                     if after_start else "从头开始"))
        scan(_min, _max, dry=args.dry_run,
             max_pages=args.pages, interval=args.interval,
             after_start=after_start, cursor_file=_cursor_file, band=_band)
        return
    if args.verify:
        verify()
        return
    from vibedollar_v2.pipeline import post_store
    if args.list or args.top:
        for r in post_store.catalog_list(kw=args.kw, top=args.top):
            print(f"  r/{r['display_name']:<28} subs={r['subscribers']:<9} "
                  f"kw={r['topic_kw'] or '-':<15} score={r['topic_score']} "
                  f"posts={r['num_posts']} "
                  f"90d={r['posts_90d'] if r['fetched'] else '未验'}")


if __name__ == "__main__":
    main()
