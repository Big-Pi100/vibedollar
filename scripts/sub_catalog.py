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
# (body 实测 = {"error":"Timeout. Maybe slow down a bit"})。
# 2026-09-18 (P4-2) ★业务机探针 (零写入, 每请求 1~3s) **推翻了"降页"方向**:
#   同一时间窗下 limit=25 → OK,  limit=10 → 失败,  limit=5 → **反而** 422 ——
#   页越小, 上游要向前凑满一页就得跨更长的稀疏区 → 搜索距离更长 → 更容易 Timeout。
#   下方这个阶梯因此**不再被任何代码调用** (只留作历史常量与文档):
#   有效机制是**时间窗上界 before** (见 scan() 的 2026-09-18 P4-2 段)。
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
            # 2026-09-20 (修 C6 "2/8 带停滞" 实测根因): 这个 422 的 body 是
            #   {"data":null,"error":"Timeout. Maybe slow down a bit"} ——
            #   它是**查询区间太宽**导致的超时, 不是限流。实测同一 URL: 180d 窗 → 422(3.8s),
            #   7d 窗 → **200 + 25 行 (1.7s)**。所以正确的杠杆是**收窄时间窗**(见 scan 的
            #   _WIN0/折半), 而不是退避 —— 原 15s 睡一次 + 重试 = 每次失败 ~23s, 60s 片里
            #   只塞得下 2 次 → 那 2 个带**每遍零页**、连续 2 遍被判停滞 (实测 50-100 / 500-5k)。
            time.sleep(1)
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
    根因**不是**"接口有深翻页上限"（旧结论），而是**深游标 → 上游查询超时**，
    却以 HTTP 422 返回（body: "Timeout. Maybe slow down a bit"）；旧代码退避重试耗尽后
    直接 break，于是**看起来**像"翻到底了"。

    2026-09-18 (P4-2 — **时间窗自适应**, 替换"降页阶梯"): 业务机探针 (零写入, 每请求 1~3s)
    对两条卡死带 10k-50k@1512381950 (2017-12-04) / 100-500@1513020408 (2017-12-12) 实测:

      | 假设                    | 实测                                                   | 结论     |
      |-------------------------|--------------------------------------------------------|----------|
      | 去掉 max_subscribers    | 两条带照样 422                                         | 无效     |
      | sort=desc               | 一律 422 (连"无 after"也 422)                          | 无效     |
      | 降页 25→10→5            | 同一时间窗下 **limit=5 反而 422, limit=25 却 OK**      | **负向** |
      | 加 before 上界 (时间窗) | after=2017-12-04&before=2018-06-01 → **OK 1.4~2.1s**, 25 行 (14 行在带内) | **有效** |
      | 无 after + asc (基线)   | OK                                                     | 端点正常 |

    补充: 100-500 带在 2017-12→2018-06 窗**仍失败**, 而 2019-01→2019-07 窗 OK →
    可过的窗宽/位置**随带而异** → 必须**二分自适应**, 不能写死。
    机理: 上游 Timeout 的成因是**向前搜索距离太长** (要跨稀疏区凑满一页), 不是页大小、
    不是真限流 → **降页有害** (页越小搜索距离越长), **时间窗有效** (把搜索距离封住)。

    2026-09-19 (P4-3 — **修 "10k-50k 永远零页"**): 时间窗下界有**地板** _WIN_FLOOR
    (CATALOG_CURSOR_FLOOR, 默认 1104537600 = 2005-01-01, Reddit 建站前)。
    旧逻辑对游标 =0 的带算窗 = 0 + _WIN0 (当时默认 15552000 = 180 天) → 生效日 1970-01-01 → 上游
    **HTTP 400 "'before' must be a valid date"** (实测 log 原文:
    `before=15552000 ... HTTP Error 400 ... body={"data":null,"error":"'before' must
    be a valid date (epoch, ISO, or relative)"}`) → 二分到 0.7 天 → 退避耗尽 → 每遍
    **零页**且游标永停 0 (10k-50k 从 2026-09-18 11:11 起一直如此)。
    现在: 游标 <= 地板 (含 0/负数) ⟹ **从头扫描、无上界** —— 不发 before 也不发 after
    (实测该请求 5 次里 3 次 200 + 25 行, 另 2 次上游 422 Timeout 由既有退避兜);
    恒有 before >= _WIN_FLOOR + _WIN0, 绝不再出现 1970 窗。

    做法 (本函数): 失败 → ① 无窗**且游标 >= 地板**: 加 _WIN0 天窗
    (CATALOG_WINDOW_SECONDS, **默认 7 天** —— 2026-09-2x C6 实测: 宽窗 (180 天) 上游
    稳定 422 Timeout, 7 天窗 200 + 25 行; 原默认 180 天已按实测收窄);
    ② 有窗且跨度 > _WIN_MIN(1h): 窗跨度**折半收窄** (win_end = after + max(_WIN_MIN, span//2));
    ③ 已到 1h 仍失败: 打印"时间窗已收到最小 仍失败 — 停"并 break (退避只做最终兜底)。
    每次重试前 sleep 2s 并重发; 连续失败 > 8 次也 break (兜底, 防病态空转)。
    每页成功推进 → 清 _fails; 游标 after 已跨过窗前上界 → 复位 win_end=0 (无界快路径)。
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
    # 2026-09-18 (P4-2): 时间窗自适应状态。
    #   win_end == 0 → **无上界快路径** (上游不卡时完全不发 before — 与旧行为逐字节一致);
    #   _WIN0 = 首次加窗的宽度 (默认 7 天 = 604800, 可 CATALOG_WINDOW_SECONDS 覆盖;
    #   _WIN_MIN = 窗的最小跨度 (1h — 再窄就不是"搜索距离"问题了, 该停);
    #   _fails = 连续失败计数 (任一页成功推进即清零)。
    win_end = 0
    try:
        _WIN0 = int(os.environ.get("CATALOG_WINDOW_SECONDS", 604800))
    except Exception:  # noqa: BLE001 — 脏值退回 7 天
        _WIN0 = 604800
    _WIN_MIN = 3600
    _fails = 0
    # 2026-09-19 (修 "10k-50k 永远零页"): **时间窗下界地板**。
    #   上游对 after/before 都要求**合法日期** (生产机实测, 真实 UA):
    #     after=0                                   → HTTP 400 "'after' must be a valid date"
    #     before=15552000                           → HTTP 400 "'before' must be a valid date"
    #   旧逻辑游标 =0 时 win_end = 0 + _WIN0 = 15552000 (当时默认 180 天, 1970-01-01 附近) → 400 →
    #   退避耗尽 → **每遍零页** (log: "续跑游标 0" / zero_pages_rc0), 该带永不动。
    #   Reddit 建站 2005-06-23 (epoch 1119484800) 之前**不存在任何 sub** → 游标
    #   <= 地板 (含 0/负数) 等价于"从头开始": 这种情形**不发 before、也不发 after**
    #   (下界=0 → 从头扫描、无上界)。实测 (min=10000&max=50000&sort=created_utc&
    #   sort=asc, 无 after 无 before): 5 次里 3 次 **HTTP 200 + 25 行**, 另 2 次上游
    #   422 Timeout → 由既有退避重试兜 (跨请求/跨轮次都会再试)。
    #   ★不变量: 发出去的 before 恒 >= _WIN_FLOOR + _WIN0 (≈2005-07), 绝不可能是 1970。
    _WIN_FLOOR = 1104537600   # 2005-01-01 —— Reddit 建站前, 保守地板
    try:
        _WIN_FLOOR = int(os.environ.get("CATALOG_CURSOR_FLOOR", _WIN_FLOOR))
    except Exception:  # noqa: BLE001 — 脏值保留默认地板
        pass
    try:
        def _url(limit: int) -> str:
            u = (f"{ENDPOINT}/subreddits/search?min_subscribers={min_subs}"
                 f"&limit={limit}&sort_type=created_utc&sort=asc")
            if after > 0:
                u += f"&after={after}"
            # 2026-09-18 (P4-2): 时间窗**上界** —— 实测这是唯一有效机制 (见 docstring 表)。
            #   位置: after 之后、max_subscribers 之前 (与探针验证过的参数顺序一致)。
            if win_end and win_end > after:
                # 2026-09-19: 地板防线 —— before **绝不允许**落在 Reddit 建站前
                #   (1970 附近的 before 会被上游 400 拒; 见 scan() 里 _WIN_FLOOR 注释)。
                if win_end >= _WIN_FLOOR:
                    u += f"&before={win_end}"
            if max_subs and max_subs < 10 ** 9:
                u += f"&max_subscribers={max_subs}"
            return u

        while page < max_pages:
            url = _url(page_limit)
            d = _get(url)
            # 2026-09-18: **把"上游正常应答但没有行"与"请求失败"分开**。
            #   旧写法 `if not d or not d.get("data")` 把两者混为一谈: 带已枚举到末端时上游
            #   返回 data=[] → 被判成"失败" → 重试/退避后 break(done=False) → catalog_band_complete
            #   永不写 → 该带**永远 stale、每轮白跑**。实测证据: 50k-100k / 100k-1M / 1M+ 三个带
            #   page=0、last_pass_done_at=NULL、每遍各耗 35s; 判据 old=5 vs new(last_pass_done)=5
            #   → 说明"走到末端"这个状态**从来没被写下来过**。
            #   asc + after 语义下, "应答无行"就是带末端 → 记 done (会走 catalog_band_complete)。
            #   代价: 上游偶发空 data 会被当成"该带走完", 最多 6h 后才重扫 —— 可接受且自愈。
            if d and not d.get("data") and not d.get("error"):
                if win_end and win_end > after:
                    # ★ 2026-09-20 (owner 报 "C6 2/8 带停滞" 的实测根因之一):
                    #   **收窄后的空窗 ≠ 带末端**。实测 /subreddits/search @2018-01:
                    #     窗 180d → 422 Timeout / 7d → 200+25 行 / 1d → 200+10~23 行
                    #     / 6h|1h|10m → 200 但**合法地 0 行**。
                    #   所以"窄窗返回 data=[]"只说明**这段窗口里没有 sub**, 不代表带扫完了。
                    #   旧代码在这里 done=True → 会给**没扫完的带**写 last_pass_done_at
                    #   (该带从此不再被补)。正确做法: 跳过这个空窗 —— 游标推进到 win_end
                    #   (asc 语义下不丢任何行, 下一个 sub 必 > win_end), 并记一页推进。
                    after = win_end
                    win_end = 0
                    _fails = 0
                    page += 1
                    if cursor_file:
                        try:
                            with open(cursor_file, "w", encoding="utf-8") as f:
                                f.write(str(after))
                        except Exception:  # noqa: BLE001
                            pass
                    if band and not dry:
                        try:
                            post_store.catalog_band_progress(band, after, 0)
                        except Exception as e:  # noqa: BLE001
                            print(f"  ⚠️ 分带状态写入失败 ({band}): {e!r}")
                    print(f"  页 {page}: 本页 0 入库 (窄窗无行 → 跳过空窗, "
                          f"游标推进到 {after})")
                    continue
                print(f"  页 {page+1}: 上游应答无行 (data 空) → 视为该带末端")
                done = True
                break
            if not d or not d.get("data"):
                # 2026-09-18 (P4-2): **时间窗自适应** —— 取代 2026-09-15 的"降页阶梯"
                #   (实测降页**负向**: 页越小, 上游向前凑满一页要跨的稀疏区越长 → 更易
                #   Timeout。证据见本函数 docstring 的表)。这里只动**时间窗上界 before**。
                _fails += 1
                _ok = False
                _span = (win_end - after) if win_end else 0
                if win_end and _span > _WIN_MIN:
                    # ② 已有窗且还能再收 → 跨度**折半**, 但绝不低于 _WIN_MIN。
                    _new_end = after + max(_WIN_MIN, _span // 2)
                    print(f"  页 {page+1}: 无数据/超时 → 时间窗收窄到 "
                          f"{round((_new_end - after) / 86400.0, 2)} 天"
                          f" ({time.strftime('%Y-%m-%d', time.localtime(after))} → "
                          f"{time.strftime('%Y-%m-%d', time.localtime(_new_end))})")
                    win_end = _new_end
                elif not win_end and after >= _WIN_FLOOR:
                    # ① 首次失败 → 加上 _WIN0 天上界 (实测有效: 422 → OK 1.4~2.1s)。
                    #    ★2026-09-19: 只有**游标在地板之上**才敢算窗 —— 否则
                    #    win_end = after + _WIN0 会落在 1970 附近 (after=0 → 15552000)
                    #    → 上游 400 "'before' must be a valid date" → 每遍零页。
                    win_end = after + _WIN0
                    print(f"  页 {page+1}: 无数据/超时 → 加时间窗 {_WIN0 // 86400} 天"
                          f" ({time.strftime('%Y-%m-%d', time.localtime(after))} → "
                          f"{time.strftime('%Y-%m-%d', time.localtime(win_end))})")
                else:
                    # ③ 窗已收到最小 (1h) 仍失败 → 退避**只作最终兜底**一次。
                    #    2026-09-19: 游标 <= 地板 (含 0 —— 该带已扫完一遍、游标被
                    #    catalog_band_complete 复位) 也走这里 —— **没有上界可加**,
                    #    只退避重试, 绝不伪造 1970 窗。
                    #   2026-09-18 (owner 拍板 ②): 页级退避**默认封顶 10s**
                    #   (可 CATALOG_RETRY_SLEEPS 覆盖)。实测(C6 分带轮转, 清窗): 8 带里
                    #   3 带 **0 次 422** 却卡在 "页 1: 无数据/超时 — sleep 40s 重试" →
                    #   一片 60s 只够 1 页 → 每循环都喂不到; 而**跨轮次**本来就会重试
                    #   (游标持久化) → 封顶 10s 更划算。
                    try:
                        _sleeps = [int(x) for x in os.environ.get(
                            "CATALOG_RETRY_SLEEPS", "10 10 10").split()]
                    except Exception:  # noqa: BLE001 — 脏值退回默认
                        _sleeps = [10, 10, 10]
                    _why = ("窗已最小" if win_end else
                            "游标<=地板: 从头扫描、无上界 (不发 before)" if after < _WIN_FLOOR
                            else "无窗")
                    for _attempt in _sleeps:
                        print(f"  页 {page+1}: {_why} 仍失败 — sleep {_attempt}s 兜底重试...")
                        time.sleep(_attempt)
                        d = _get(_url(page_limit))
                        if d and d.get("data"):
                            _ok = True
                            break
                    if not _ok:
                        if after >= _WIN_FLOOR:
                            print(f"  页 {page+1}: 时间窗已收到最小 {_WIN_MIN // 3600}h 仍失败 — 停"
                                  f" (已 {page} 页) — 续跑加 --after {after} 或 --after-latest")
                        else:
                            # 游标 <= 地板: 没有可加的上界 → 从头扫描、无上界仍未通
                            #   (上游 422 是间歇的 —— 实测同一请求 200/422 交替),
                            #   这一遍就此收手, 下个接力循环按**同一游标(0)** 再来。
                            print(f"  页 {page+1}: 游标 {after} <= 地板 {_WIN_FLOOR} → "
                                  f"从头扫描、不设上界 (不发 before) 仍失败 — 停"
                                  f" (已 {page} 页) — 下个接力循环按同游标重试")
                        break
                if _ok:
                    _fails = 0          # 兜底退避成功 → 本页直接可用, 不再重发
                else:
                    if _fails > 8:
                        print(f"  页 {page+1}: 时间窗自适应连续失败 {_fails} 次 — 停"
                              f" (已 {page} 页) — 续跑加 --after {after} 或 --after-latest")
                        break
                    time.sleep(2)
                    continue
            rows = d["data"]
            if not rows:
                done = True
                break  # 拉完
            after = int(rows[-1].get("created_utc") or 0)
            page += 1
            # 2026-09-18 (P4-2): 一页成功推进 → 上游已恢复, 清连续失败计数;
            #   且游标已跨过窗前上界 → 复位 win_end=0 回到**无界快路径** (否则每页都
            #   白缩一次搜索窗, 白白丢掉带内的行)。
            _fails = 0
            if win_end and after >= win_end:
                print(f"  页 {page}: 游标已跨过时间窗上界 → 复位为无界 (游标 {after})")
                win_end = 0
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
