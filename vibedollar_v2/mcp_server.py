#!/usr/bin/env python3
"""vibedollar v2 MCP 服务器 (v2.2 订阅模式, 2026-08-17; V3 后台管线 2026-08-19;
2026-09-05 P3: 服务端零 LLM 纯数据服务 — 工具 51 个)。

工具面 (63 个 — 按职责分组，2026-10-19 精简中):
  账户/计费 8:  vibe_register / vibe_verify / vibe_recover_key / vibe_recover_verify /
                  vibe_balance / vibe_set_notify / (cancel 走支付平台) [vibe_mark_leads 已并入 vibe_leads(mark=)]
  订阅-线索:    vibe_subscribe / vibe_unsubscribe [旧名，已并入 subscribe(action=cancel)] / vibe_leads(领取+回收+导出+标记 四合一) /
                  vibe_score (评分回传 + 分歧查看/回应) / vibe_delivered (列表 + 单条详情) [旧名 vibe_submit_score / vibe_score_discuss / vibe_get_delivered 已合并]
  误杀回收:     vibe_rejected / vibe_rejected_body [旧名，均已并入 vibe_leads(status="rejected")] /
                  vibe_recover_lead        (2026-09-05 回收闭环; 09-06 A 首拉提速)
  数据导出:     vibe_export_leads [旧名，已并入 vibe_leads(format="export")]
  词表管理:     vibe_keywords (读: 词表 + history=True 看变更史) / vibe_keyword_edit (写: add/remove/exclude_pair/log_opt) [旧名 vibe_keyword_add / vibe_keyword_add_batch / vibe_keyword_remove / vibe_kw_history / vibe_opt_log 已合并]
                  ↑ 2026-09-12 (owner 定调): 三个工具内部**自动**落 kw_change_log
                    (按词变更流水: 谁/何时/哪个词/做了什么/哪一批) — 不再依赖
                    调用方自觉调 vibe_opt_log (此前 app UI 与营销 cron 完全无记录)。
  供需口径 1:   vibe_sd_update (四段判定 — 注入评分引擎)
  健康/优化 3:  vibe_sub_health (承诺缺口纯查询) / vibe_opt_log [旧名，已并入 vibe_keyword_edit(action=log_opt)] /
                  vibe_kw_history [旧名，已并入 vibe_keywords(history=True)]
  来源统计 1:   vibe_subs (subreddit 命中 — 与 vibe_list_subs 区分)
  供给接口 2:   vibe_supply_status [旧名→vibe_doctor(what=supply)] (语料供给状态快照 — agent 判据③输入)
                  ~~vibe_search_probe~~ **2026-09-11 下线** (见下方 RETIRED 说明:
                  统一拉取面 + PG 内部搜索, 不再保留同步拉取入口)
  sub 清单 2:   vibe_sub_list_update (维护订阅 sub 清单 — v2.2 sub 锚点 2026-09-09) /
                  vibe_catalog (候选/目录二合一: sort 空=推荐 A有货面+B/C 词法候选; sort 非空=全量目录检索+分页 — 体量以回执 total 为准) [旧名 vibe_sub_catalog / vibe_sub_search 已合并，调用返回迁移提示]
  账户设置 2:   vibe_set_lang (默认语言 — 防语言漂移) /
                vibe_set_currency (结算币种 usd|cny — 决定超量从哪个钱包扣)
  内容探索 2:   **vibe_sub_posts** (帖子读面: order=score|comments 服务端排序(offset 翻页) /
                order=new|old 零语义时间翻页(cursor 翻页); **默认返回完整帖含正文** — 2026-10-19) /
                **vibe_community** (kind=commenters|profile|safety —— 看社区里的人和规则, 不是帖子)
  [以下为旧名，均已合并] 社区画像 4:   **vibe_commenter_profile** [旧名→vibe_community(kind=profile)] (某人在哪些社区活跃: 我们库 + 档案两面 + 常驻/路过判定) /
                 **vibe_top_commenters** [旧名→vibe_community(kind=commenters)] (社区头部评论者 = 该 sub 被赞最多的作者 + 代表作;
                 Reddit 的「前 1% 评论者」徽章拿不到 —— 那是 achievement, 不在评论字段里) /
                 **vibe_sub_top_posts** [旧名→vibe_sub_posts(order=score)] (某 sub 的热帖榜: 按库里记录的 Reddit 赞数/评论数/时间排;
                 赞数由后台**有限次刷新** (14 天/4 次); **取多少由调用方决定** —— limit 直接生效 +
                 offset 翻页, 可选 include_body 带正文 — 2026-10-18 客户实测缺口) /
                 **vibe_post_body** [已移除 2026-10-19: 正文已默认返回] (原: 单条帖正文按 post_id 精确取 —— 榜上选中的帖回头补读;
                 `vibe_sub_corpus` 的 cursor 是开区间, 撞不到指定帖 — 2026-10-18)
  账号养号 6:   vibe_account_ramp (养号体检 + 路线建议 — "karma 不够怎么办"的可执行答案) /
                  **vibe_warmup_subs** (养号社区清单: 梗图/猫狗/问答等无门槛高互动社区,
                  带我们实测的评论/发帖移除率; **与需求线索池独立**, 2026-09-23 owner) /
                  **vibe_warmup_prompt** (养号评论任务书: 扫描→草稿→复制粘贴 那一环; 写死禁止
                  链接/产品名/推销语气 — 养号不是推广) /
                  **vibe_warmup_threads** (养号帖列表 + 已存草稿, 一次给 app 渲染整屏) /
                  **vibe_warmup_log** (养号台账 + **进监控**: 收评论链接/comment_id, 当场查存活) /
                  **vibe_warmup_logged** (已发清单 = 监控名单: 存活/赞数/有人回 + 复查次数) /
**vibe_warmup_status** (养号订阅的暂停/恢复: 归一化成订阅后要能"开-关-回来")
  交付详情:     vibe_get_delivered [旧名已并入 vibe_delivered(传 id 即详情); 仅详情级调用记回访]
  库存清理 1:   vibe_pool_purge [旧名→vibe_doctor(what=purge)] (清理未领取库存 status='new' — 供给侧"清库存", 先 dry_run)
  供给动作 1:   vibe_pair_exclude (声明「这个词, 但不要在那个 sub」—— (词 x sub) 排除格;
                服务端只执行不决策; 证据见 todo.supply.stats.pairs 的 hint)
  语料面 1:     vibe_sub_corpus [旧名→vibe_sub_posts(order=new)] (逐贴全量扫描某 sub 的**本地语料** — "高精度人群 sub → 全量扫贴
                → agent 自己提炼 kw" 的入口; 服务端零语义: 只确定性翻页, 不筛选/不排序/不抽词;
                2026-09-21 owner: 「机械抽词不应该存在, 要不就是 agent 去做」)
  触达 1:       **vibe_outreach** (what=advice|profile|log; log 的 action=sent|declare|confirm
                —— 可信度递进: declare 声明 / sent 自我确认 / confirm 服务端查证)
  内部诊断 1:   **vibe_doctor** (what=perf|supply|purge —— 我们自己的运维口径, 用户通常用不到;
                业务上的"为什么产出不够"用 vibe_sub_health)
                 [旧名 vibe_perf / vibe_supply_status / vibe_pool_purge 已合并]
  [以下为旧名] 触达助手 6:   vibe_sub_safety [旧名→vibe_community(kind=safety)] (sub 安全抽样 — **评论移除率为主参考** + 发帖删帖率参考 +
                  AutoMod 单列标"不确定"; 抽样率是参考权重, **不是安全保证**) /
                  vibe_outreach_advice [旧名→vibe_outreach(what=advice)] (这条线索能不能回 + ≤18 词价值优先草稿; 四层判定) /
                  **vibe_outreach_declare** (声明已发: 复制草稿即调它 → 进"待确认", 零网络;
                  2026-09-23 owner: 声明 ≠ 已发出, 只有监控腿确认到评论才算) /
                  **vibe_outreach_confirm_link** (贴回复链接 → 按 comment_id 查证后登记触达;
                  回复被 Reddit 删掉后作者会变 [deleted], 只有这条路能确认) /
                  vibe_outreach_sent (「我已发送」登记 → 立刻确认 + 起 T+24h/72h/7d 存活复查) /
                  vibe_outreach_profile (L4 账号: Reddit 用户名 + karma + 年龄; 监控的前提)
                (2026-09-14 触达助手 P1+P2+P2b; 口径见 docs/outreach-assistant-project-20260913.md §3.5/§10/§12)
  (2026-09-11 计数核对: 32 个 @mcp.tool; 2026-09-12 +vibe_kw_history → 33;
   2026-09-14 +vibe_sub_safety → 34, +vibe_outreach_advice → 35,
   +vibe_outreach_sent / +vibe_outreach_profile → 37;
   2026-09-21 +vibe_sub_corpus → 38, +vibe_pair_exclude → 42 (另加 vibe_set_currency 等 3 个此前未计数);
   2026-09-23 +vibe_outreach_declare → 43 (声明/证据分列 §3.14);
   2026-09-23 +vibe_outreach_confirm_link → 44 (被删回复只能靠贴链接确认);
   2026-09-23 +vibe_warmup_subs → 45 (养号社区清单独立出来);
   2026-09-23 +vibe_warmup_prompt / +vibe_warmup_log → 47 (养号动作闭环: 任务书 + 台账);
   2026-09-23 +vibe_warmup_threads → 48 (养号帖列表+草稿, 与触达同构: 复制草稿而非任务书);
2026-09-23 +vibe_warmup_logged → 49 (已发清单=监控名单: 存活/赞数/有人回; owner 实测"粘了链接没生效");
2026-09-23 +vibe_top_commenters → 50 (社区头部评论者: 按真实赞数算的"前 1%"等价物; 徽章本身不在档案字段里);
2026-09-23 +vibe_commenter_profile → 51 (作者画像: 在哪些 sub 活跃 + 常驻/路过判定);
   2026-09-24 +vibe_warmup_status → 52; +vibe_perf (服务性能打点/准入隔离, §3.43) → 53; +vibe_app_bootstrap (首屏聚合读, §3.44) → 54; +vibe_bundle (只读批量读, §3.44) → 55; +vibe_delivery (交付物 JSON/CSV 唯一真源, §3.45) → 56 (养号订阅的暂停/恢复: 归一化成订阅后要能"开-关-回来");
   2026-10-18 +vibe_sub_top_posts → 57 (某 sub 热帖榜: 赞数本来就在 post_store.score, 缺的是
                    "按 sub 排榜"的读面; 同日方案 B: 热度刷新腿回写 score — 14 天/4 次);
   2026-10-18 +vibe_post_body → 58 (单条正文按 id 精确取; corpus 的 cursor 是开区间撞不到指定帖);
                    同日 vibe_sub_top_posts 加 include_body / offset, limit 上限 100 → 1000
                    (owner: **服务端只排序, 取多少由用户决定**);
   ⚠️ 2026-09-21 **复核**: 实际 @mcp.tool() = **41** —— 上面这份流水从 09-14 的 37 起就没再对过,
   中间又加了 3 个没人计数。**手写计数必然漂**: 守卫 test_doc_contract_guards 1i 现在直接数
   decorator 与本行对比, 不一致就红。)

架构 (2026-09-05 P3 定稿): 服务端 = 纯数据/状态层 — 采集(sub_pull/post_store) +
  FTS 匹配 raw 入池(score=0) + SQL 状态迁移; 零 LLM。供需/词表/扩词/评分全部由
  消费方 (前端编排器 / skill agent / 营销无头 agent — 各自 LLM key) 经本 API 驱动。

订阅模式 (v2.2): 用户订阅 product → 后台持续分析 Reddit → 线索积累 → vibe_leads 秒回。
  - 纯订阅模式 (2026-08-19: vibe_reddit 实时检索已删除, 无推广无老客户兼容)
  - 用户只给 product; 词表/供需由消费方编排器补 (空词订阅跳过本轮 — 等编排)

计费逻辑 (v1 移植): 两步注册 + 验证码防爆破 + credit/leads 配额。
"""
import os
import sys as _sys
import os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
from vibedollar_v2.pipeline.db import db_conn, url_hash as _url_hash
from vibedollar_v2.subname import norm_sub  # 2026-09-10: sub 名归一化 (修 lstrip("r/") BUG)
import re
import secrets
import sqlite3
import sys
import threading
import time
import json  # 2026-09-06: vibe_sd_update 序列化供需
from contextvars import ContextVar  # 2026-09-2x: 成功响应带本桶用量 (见 _RATE_SINK)
from pathlib import Path
from typing import Any, Mapping

from fastmcp import FastMCP
from fastmcp.server import Context
from fastmcp.server.dependencies import CurrentHeaders
from fastmcp.tools.tool import ToolResult
from mcp.types import TextContent


class RateLimited(Exception):
    """限流拒绝 (2026-09-19 G1①): **结构化**错误体 —— 不再只是一句人话。

    为什么: 免费档 write 桶只有 5 req/60s (2026-09-2x owner 定调 **×3 → 15**),
    而"新建订阅"这条主路径上的 next_steps 曾推 6 次单独的写调用 → 客户 agent
    必然撞限流, 却只拿到一句 `rate limit exceeded (15 req/60s for free tier,
    write bucket)` —— 里面**没有**"还要等几秒"(客户端无法退避) 和"是哪个桶"
    (无法判断换成 batch / 只读桶能不能继续)。现在随异常带 body, 由
    _VibedollarMCP.call_tool 转成一个**纯 JSON** 响应体 (isError 按调用方决定,
    见 _limit_result —— app/web 不置错, agent 置错):
        {"ok":false, "code":"rate_limited", "bucket":"write", "tier":"free",
         "limit":15, "window_s":60, "used":15, "retry_after_s":43, ...}
    (旧版 = FastMCP 默认的 "Error calling tool 'x': <人话>" 文本, 不可解析。)
    """

    def __init__(self, body: dict):
        self.body = dict(body or {})
        super().__init__(self.body.get("error") or "rate limited")


def _rate_limited_of(exc) -> "RateLimited | None":
    """在异常链里找 RateLimited —— FastMCP 会把工具函数抛的异常包一层
    ToolError(`Error calling tool 'x': ...`) from e, 原异常在 __cause__ 上。"""
    seen = 0
    e = exc
    while e is not None and seen < 12:
        if isinstance(e, RateLimited):
            return e
        e = getattr(e, "__cause__", None) or getattr(e, "__context__", None)
        seen += 1
    return None


def _limit_result(body: dict, *, is_web: bool) -> Any:
    """超限响应**按调用方分语义** (2026-09-2x owner 定调)。

    - `source='web'` (app 工作台): **`is_error=False`** —— ok:true 的"交还清单"
      (unjudged_limit) 必须留在**非错误**通道: `site/js/app.js:993` 是
      `if (!r || !r.ok) return {error}`, 一旦置成 error, app 端就直接看不到
      清单 (救回通道失效)。app 走的 `site/js/mcp-client.js:151` 在
      result.isError 时会 **throw**, 所以 web 路径必须不置 isError。
    - 其余 (agent / 脚本 / MCP 通用调用): **`is_error=True`** —— 让 agent 把
      这次调用当**失败**处理 (否则会把"被限流 / 没拿到货"当成功继续跑)。

    body **两种路径都原样保留** (code/bucket/retry_after_s/hint 与 pending
    清单都在里面), 所以调用方解析到的数据完全一致, 差别只在 MCP 结果层的
    isError 信号。

    注意两条实现事实:
      1. `call_tool` 的返回类型**必须是 ToolResult** (FastMCP 要调
         `.to_mcp_result()`), 所以 web 路径也包成 ToolResult —— 只是
         `is_error=False`, JSON 仍在同一份 content 里。
      2. 工具**内部**的 web 分支 (vibe_leads 的 `_gate_body`) 仍然直接
         `return body` (dict) —— 保留 FastMCP 原生的 structuredContent,
         app 侧行为与改动前**逐字节一致**。
    2026-09-2x 实测踩坑 (务必留着这段): `is_error=False` 时 FastMCP 会按工具的
    outputSchema **校验**, 只给 content 不给 structured_content 会被拒 ——
    线上原始返回就是 `Output validation error: outputSchema defined but no
    structured output returned`。所以 **web 路径必须带 structured_content**
    (本服务 37 个工具的 schema 都是 `{"type":"object","additionalProperties":true}`,
    body 必过); `is_error=True` 的结果**跳过**校验, 因此 agent 路径维持纯 JSON 文本
    (与既有 rate_limited 行为一致, 线上已验证)。
    """
    content = [TextContent(type="text",
                           text=json.dumps(body, ensure_ascii=False))]
    if is_web:
        return ToolResult(content=content, structured_content=body, is_error=False)
    return ToolResult(content=content, is_error=True)


class CallerFailure(Exception):
    """"这次调用该被 agent 当失败, 但 body 必须原样交回" 的信号。

    用于 unjudged_limit 这类**带着真实数据**的超限 (body 里有待评分清单):
    工具在 web 调用方下正常 `return body` (ok:true), 在非 web 下 `raise`
    本异常, 由 _VibedollarMCP.call_tool 统一转成 isError=true 的 ToolResult ——
    转换点仍然唯一 (与 RateLimited 同一个 except 块)。
    """

    def __init__(self, body: dict):
        self.body = dict(body or {})
        super().__init__(self.body.get("error") or self.body.get("message")
                         or "caller-scoped failure")


def _caller_failure_of(exc) -> "CallerFailure | None":
    """在异常链里找 CallerFailure —— FastMCP 同样会包一层 ToolError。"""
    seen = 0
    e = exc
    while e is not None and seen < 12:
        if isinstance(e, CallerFailure):
            return e
        e = getattr(e, "__cause__", None) or getattr(e, "__context__", None)
        seen += 1
    return None


def _rate_limited_result(rl: RateLimited, *, is_web: bool = False) -> Any:
    """限流 → 纯 JSON content; isError 按调用方决定 (见 _limit_result)。"""
    return _limit_result(rl.body, is_web=is_web)


# 只有把 source 参数当**调用方身份**用的工具才认 (vibe_leads); 别处的 source
# (如 vibe_keyword_add / vibe_keyword_add_batch 的 manual|auto) 与调用方无关,
# 不能因为参数里出现 'web' 就误判成 app —— 否则 agent 能靠传 source 绕过 isError。
_WEB_CALLER_TOOLS = frozenset({"vibe_leads"})


# ── 2026-09-21 (owner: 「agent 端的桶不被 app 端占用, 保证 agent 流畅运行」) ──
# 限流桶按 (api_key, kind, **channel**) 分离: app 工作台 与 agent 各用各的计数 ——
#   app 无论怎么刷都不再吃掉 agent 的余量。
# 为什么需要: app 是**浏览器跨源**调 mcp.vibedollar.net (页面在 vibedollar.net),
#   必然带 Origin/Referer; 而 MCP 客户端(agent/SDK)不带。此前只有 vibe_leads 认
#   参数 source='web', 其余 23 个工具全被算成 agent —— 实测 app 打开一次相关线索
#   面板 = 100 次 read, 直接把 starter 读桶 240/分钟吃掉 42%。
# 边界(说清楚): Origin **可以伪造** —— 这不是安全边界, 只是"谁在用"的尽力判定。
#   伪造的收益 = 给自己的**同一个 key** 多拿一份独立的 web 桶 (纯读更宽), 不改变
#   计费/写入语义 (web 的 pipeline/write 与 agent 同值)。
_WEB_ORIGIN_HOSTS = frozenset({"vibedollar.net", "www.vibedollar.net"})


def _hdrs_lower(headers) -> dict:
    """请求头 → 全小写键的普通 dict (HTTP 头大小写不敏感, 别依赖原样大小写)。"""
    try:
        return {str(k).lower(): str(v) for k, v in dict(headers or {}).items()}
    except Exception:  # noqa: BLE001
        return {}


def _origin_host(headers) -> str:
    """Origin 优先, 回落 Referer → 主机名 (小写, 无端口)。取不到返回空串。"""
    h = _hdrs_lower(headers)
    raw = h.get("origin") or h.get("referer") or h.get("referrer") or ""
    if not raw or raw == "null":
        return ""
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://([^/:]+)", raw)
    return (m.group(1).lower() if m else "")


def _caller_channel(name: str = "", arguments=None, headers=None) -> str:
    """'web' (app 工作台) | 'agent' (MCP 客户端)。两种信号取或:
      ① 参数 source='web' (历史, 仅 vibe_leads —— 见 _caller_is_web 的注释);
      ② Origin/Referer 主机是本站 (覆盖 app 的全部工具调用)。
    """
    if _caller_is_web(name, arguments):
        return "web"
    return "web" if _origin_host(headers) in _WEB_ORIGIN_HOSTS else "agent"


def _caller_is_web(name: str, arguments) -> bool:
    """这次 MCP 调用是不是 app 工作台发的 (source='web')。"""
    if name not in _WEB_CALLER_TOOLS:
        return False
    try:
        return str((arguments or {}).get("source") or "").strip().lower() == "web"
    except Exception:  # noqa: BLE001 — 参数形态异常一律按 agent (保守置错)
        return False


def _attach_rate_usage(res, usage):
    """成功响应带上**本桶**窗口用量 (owner 2026-09-2x 拍板)。

    形状 (与 rate_limited 错误体的同名字段**同义**, 顶层单独一个对象, 不混进 data):
        "rate": {"bucket":"pipeline", "tier":"free", "limit":30,
                 "used":2, "remaining":28, "window_s":60}
    为什么要有: 调用方此前**只有撞限流时**才知道自己用了多少 —— agent 无法在
    "再评一批"之前判断还剩几个名额, 只能撞了再退避。used 是本次调用**计入后**的
    窗口内调用数 (used=1 表示这是窗口内第 1 次)。

    为什么放在 MCP 结果层而不是每个工具里: 37 个工具、37 个返回点, 逐个改必然漏;
    `_VibedollarMCP.call_tool` 是**唯一**出口 (与 RateLimited 的转换点同一个)。

    content 文本与 structured_content **必须同步**: app 侧 (site/js/mcp-client.js)
    与 agent 侧可能各读一种。所以只在"能安全重写"时挂: structured_content 是 dict,
    且 content 恰好一个 text 块 (FastMCP 对 dict 返回就是这一种形态)。形态不符
    (纯字符串/多块) 一律**原样返回** —— 宁可少挂, 不可两份数据打架。
    """
    try:
        if not usage:
            return res
        sc = getattr(res, "structured_content", None)
        content = getattr(res, "content", None) or []
        if not isinstance(sc, dict) or len(content) != 1:
            return res
        blk = content[0]
        if getattr(blk, "type", None) != "text":
            return res
        merged = dict(sc)
        merged["rate"] = dict(usage)
        # separators 必须与 FastMCP 一致 (紧凑无空格) + ensure_ascii=False ——
        # 实测 FastMCP 输出形如 {"ok":true,"note":"中文"}；用 json.dumps 的默认
        # 分隔符会把**所有 37 个工具**的响应从紧凑改成带空格 (纯无谓的线上格式漂移)。
        text = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
        blk.text = text            # 先写文本 (pydantic 不可变会在这里抛 → 整体放弃)
        sc["rate"] = dict(usage)   # 文本成功后才动 structured_content (两份数据一致)
        return res
    except Exception:  # noqa: BLE001 — 挂不上就算了, 绝不让它影响业务响应
        return res

class _VibedollarMCP(FastMCP):
    """2026-08-25: MCP 吞吐计数 (gunicorn 触发点监控 — mcp_usage 表)。

    每 tools/call +1 (ts_hour 粒度) — 巡检读最近 24h 峰值 req/h,
    超触发点 (4.2 req/s 持续 = 15120 req/h) 🟠 告警提示多 worker。
    失败静默 (不阻塞主流程)。

    2026-09-19 (G1①): 同时是**限流结构化错误体**的唯一转换点 —— 原先是同步
    def 包一个 await 点, 现在改成 async def 以便捕获异常 (调用方一律 await,
    语义不变)。
    """

    async def call_tool(self, name, arguments=None, **kw):
        # §3.43: 每次调用都打点 (tool/ms/ok/key尾号) + 重工具准入 (见模块头 _HEAVY_TOOLS 注释)
        _t0 = _tm2.time()
        _kt = ""
        _ch = ""
        try:
            # §3.43 收尾 (2026-09-25): **从 SDK 请求上下文取真实请求头**。
            #   原来读 (kw or {}).get("headers") —— FastMCP 把 headers 作为**工具参数依赖**
            #   (CurrentHeaders()) 注入, 不走 **kw, 于是这里**恒为空**: 落库的 api_key_tail
            #   全是空串, 按 key 的重工具准入 HEAVY_PER_KEY 也从没生效过 (所有调用挤一个桶)。
            _h = None
            try:
                from fastmcp.server.dependencies import get_http_headers as _ghh
                _h = _ghh(include_all=True)   # Origin/Referer 不是标准头, 必须 include_all
            except TypeError:
                _h = _ghh()
            if hasattr(_h, "__await__"):
                _h = await _h
            _hdr = dict(_h or {})
            _kt = str(_extract_key(_hdr) or "")[-6:]
            _ch = _caller_channel(name, arguments, _hdr)
        except Exception:  # noqa: BLE001
            _kt, _ch = "", ""
        _took = False
        _ok = False
        _err = ""
        try:
            _busy = await _admission(name, _kt)
            if _busy:
                _err = "busy"
                _web = _caller_is_web(name, arguments)
                return _limit_result({"ok": False, "code": "busy", "error": _busy,
                                      "retry_after_s": 5,
                                      "hint": "服务在忙 (重工具名额已满) —— 稍后重试, "
                                              "或改用只读工具 (读不受此限)"},
                                     is_web=_web)
            _took = True
            try:
                _count_usage(name)
            except Exception:
                pass
            # 2026-09-2x: 成功响应带本桶用量 —— 在**调用之前**把 sink 塞进 context,
            # 工具里的 _rate_limit() 原地 update 它 (详见 _RATE_SINK / _attach_rate_usage)。
            _sink: dict = {}
            _tok = _RATE_SINK.set(_sink)
            try:
                try:
                    res = await super().call_tool(name, arguments, **kw)
                except Exception as _e:  # noqa: BLE001 — 只接管限流/调用方失败, 其余原样抛
                    # 2026-09-2x: 超限语义按**调用方**分流 —— source='web'(app 工作台)
                    # 保持非错误 (app.js:993 / mcp-client.js:151 依赖它), 其余置 isError。
                    _web = _caller_is_web(name, arguments)
                    _rl = _rate_limited_of(_e)
                    if _rl is not None:
                        _err = "rate_limited"
                        return _rate_limited_result(_rl, is_web=_web)
                    _cf = _caller_failure_of(_e)
                    if _cf is not None:
                        _err = "caller_failure"
                        return _limit_result(_cf.body, is_web=_web)
                    _err = type(_e).__name__
                    raise
            finally:
                _RATE_SINK.reset(_tok)
            # 只挂成功 (is_error=False); 错误体自带限流字段, 不重复挂。
            if _sink and not getattr(res, "is_error", False):
                _attach_rate_usage(res, _sink)
            _ok = not getattr(res, "is_error", False)
            return res
        finally:
            if _took:
                _admission_release(name, _kt)
            _perf_record(name, (_tm2.time() - _t0) * 1000.0, _ok, _kt, _err, _ch)


mcp = _VibedollarMCP("vibedollar-v2")

ROOT = Path(__file__).parent
# 2026-08-19 bug 修复: 双插入 — import vibedollar_v2.xxx 需要上级目录在 sys.path
# (之前只在函数内 insert(ROOT), 上级缺失 → vibe_delivered 报 No module named 'vibedollar_v2';
#  vibe_subscribe 的 V3 立即触发也被吞; 对比 sub_backend.start_backend 双插入)
import sys as _sys
_sys.path.insert(0, str(ROOT))
_sys.path.insert(0, str(ROOT.parent))
DATA_DIR = ROOT / "data"
# DB 路径: 生产用 VIBEDOLLAR_DB 环境变量覆盖 (与 v1 共用 /opt/vibedollar/data/mcp_store.db,
# 老用户 key/配额不丢); 本地默认 vibedollar_v2/data/mcp_store.db (隔离测试库)。
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# ── 权限/配额 (2026-09-10 计费定稿 — docs/billing-spec-20260910.md) ──
# TIER_LIMITS 唯一定义在 pipeline/billing.py (供 sub_pull 公平使用闸共用, 防循环导入)
from vibedollar_v2.pipeline.billing import TIER_LIMITS, over_price  # noqa: E402,F401
# 未判定 (status='sent') 的**释放出口 + 闸门单一真源** (2026-09-19 §b) ——
# 常量/纯函数/SQL 全在 pipeline/lead_release.py (纯模块, 守卫测试不依赖 fastmcp)。
# 原 PENDING_LOCK=50 / WEB_PENDING_CAP=100 早已是**硬编码**, 现收成可配置:
#   VIBE_PENDING_LOCK (默认 50) / VIBE_WEB_PENDING_CAP (默认 100) /
#   VIBE_UNJUDGED_RELEASE_HOURS (默认 24, 0=关闭) / VIBE_UNJUDGED_WARN_RATIO (0.8)
# 2026-09-11 (§13): 闸门**只统计 agent 领的未评条目** —— web 领了没评的会被
# agent 领回, 不锁下一批 (否则人在 app 里领一批不判就能把 agent 卡死)。
from vibedollar_v2.pipeline import lead_release as _lr  # noqa: E402
# 2026-09-2x (§11.8-5 owner 选 (b)): vibe_submit_score 的**批量语义单一真源** ——
# 单次上限 / 逐条归一 / 结构化错误 / 桶回执。纯模块 (无 fastmcp/DB), 守卫测试直接跑。
from vibedollar_v2.pipeline import score_batch as _sb  # noqa: E402
# 兼容别名 (既有注释/脚本按名引用): 运行期一律用 _lr.pending_lock() 取值。
PENDING_LOCK = _lr.PENDING_LOCK_DEFAULT
WEB_PENDING_CAP = _lr.WEB_PENDING_CAP_DEFAULT
# ── P2 (2026-09-18 owner 已拍板): 不可交付候选的**读侧排除谓词** ──────────────
# 存量 bot/样板/重复评论**不删行**, 只打标记 (lead_pool.nondeliverable_reason,
# 值域见 pipeline/comment_guard) —— 于是所有"这算不算一条能领的货"的地方都必须
# 带上这个谓词, 否则标记了却照旧被领走 (= 标记无效), 或者库存数字虚高。
# 写侧 (vibe_submit_score 等) **不带**这个谓词: 已领走的条目仍要能评分/交付,
# 否则用户手上那条会变成"评分报 lead not found"。
NONDELIVERABLE_FILTER = "COALESCE(nondeliverable_reason,'')=''"
# 2026-08-20 用户定稿: 配额用完 → 钱包兜底扣费 (按效果付费延伸)
# 2026-09-10 计费定稿后**已弃用** (保留常量仅为兼容旧引用; 新计费见 TIER_LIMITS.
# over_price_per_1k + pipeline/billing.py)。原语义: 交付超额 $0.05/条。
OVER_QUOTA_PRICE = 0.05    # [deprecated] 交付超额单价 $/条
FREE_MONTHLY_CAP = 30      # free 档月交付上限 (demo 试用量, 防无限白嫖)
PIPELINE_DEADLINE = 50.0  # 全流程上限 (M3 30s + 搜索 15s + 打分余量)
SEARCH_DEADLINE = 40.0    # 搜索阶段独立上限 (v2: M3/M-sub 不占搜索预算)

# ── 订阅模式 (v2.2: product 监控订阅) ──────────────────
# 2026-08-18 20:11 收紧 (用户定调: 开发者聚焦 1-2 产品, 线索密度决定销售可行性):
#   starter 5→2, pro 20→10 — 3000÷10=300 条/产品/月 有销售意义 (vs ÷20=150 太少)
SUB_LIMITS = {"free": 2, "starter": 2, "pro": 10}  # 每档最大订阅数 (2026-08-30: free 1→2 — Welcome Credit 取消后 free 档是唯一体验入口 — 让用户测 2 个产品再决定升级)


def _migrate_add_column(conn: sqlite3.Connection, table: str, col: str,
                        ddl: str) -> None:
    """幂等加列 (老库补新列不报错)。"""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def _parse_ts(ts: str) -> float:
    """'%Y-%m-%d %H:%M:%S' → epoch (批次闸门 grace 判定)。空 → 0。"""
    if not ts:
        return 0.0
    try:
        return time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return 0.0


def _count_usage(tool: str):
    """2026-08-25: 吞吐计数 — mcp_usage (ts_hour, tool) 每调用 +1。
    单条 UPSERT (ON CONFLICT DO UPDATE) — 兼容桥原样透传 PG 语法。
    """
    conn = None
    try:
        conn = db_conn()
        conn.execute("""CREATE TABLE IF NOT EXISTS mcp_usage (
            ts_hour TEXT NOT NULL, tool TEXT NOT NULL, req_count INTEGER DEFAULT 0,
            PRIMARY KEY (ts_hour, tool))""")
        hour = time.strftime("%Y-%m-%d %H:00")
        conn.execute(
            "INSERT INTO mcp_usage (ts_hour, tool, req_count) VALUES (?,?,1) "
            "ON CONFLICT(ts_hour, tool) DO UPDATE SET req_count = mcp_usage.req_count + 1",
            (hour, tool))
        conn.commit()
    except Exception:
        pass
    finally:
        # R24 (2026-08-26): 异常路径连接归还 — 原 try 内 close 异常时
        # 跳过 → 每工具调用泄漏 (DB 故障时池耗尽级联卡死)
        if conn is not None:
            conn.close()


# B2 (2026-08-25): _init_db 模块级缓存 — 首次跑全套建表/迁移, 后续跳过
# (每请求 20+ PG 元数据查询 → 万人级 200 万次/天浪费; 表结构已存在)
_INIT_DONE = False
_INIT_LOCK = None


def _init_db():
    global _INIT_DONE, _INIT_LOCK
    # 2026-08-24 P1: 双后端 (VIBEDOLLAR_DB_MODE) — 兼容桥转换 SQLite SQL
    if _INIT_DONE:
        return db_conn()
    import threading
    if _INIT_LOCK is None:
        _INIT_LOCK = threading.Lock()
    with _INIT_LOCK:
        if _INIT_DONE:
            return db_conn()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = db_conn()
    conn.execute("""CREATE TABLE IF NOT EXISTS api_keys (
        api_key TEXT PRIMARY KEY, email TEXT UNIQUE, credit_usd REAL DEFAULT 0,
        credit_cny REAL DEFAULT 0, billing_currency TEXT DEFAULT '',
        created_at TEXT, status TEXT DEFAULT 'active', tier TEXT DEFAULT 'free',
        account_kind TEXT DEFAULT 'customer')""")
    # R19 复评 (2026-08-26): email UNIQUE — 防并发 verify 双 key
    # (UNIQUE 允许多个 NULL — 空 email 不冲突; INSERT OR IGNORE 对
    # email 冲突自动忽略 → 并发闭环)
    # M2 (2026-08-18 方案 v4.1.1): last_active_at — 活跃过滤 (承诺检查防"不领取"污染)
    _migrate_add_column(conn, "api_keys", "last_active_at", "TEXT DEFAULT ''")
    # 2026-08-20: 邮件通知开关 (opt-out)
    _migrate_add_column(conn, "api_keys", "notify_leads", "INTEGER DEFAULT 1")
    # 2026-08-24 管线 v3: is_marketing — 北极星隔离 (营销评分不进 delivered_log)
    _migrate_add_column(conn, "api_keys", "is_marketing", "INTEGER DEFAULT 0")
    # 2026-09-04: account_kind — 显式账号类型 (customer 真实客户 / test 内部
    # 测试 / internal 营销舰队). is_marketing 只挡营销; vibe_verify 注册的
    # 测试 key (vibedollar_+hex, tier 测试赋值) 无法靠前缀区分 → 显式标记.
    # 新注册默认 customer; 存量由 backfill_account_kind.py 分类回填.
    _migrate_add_column(conn, "api_keys", "account_kind", "TEXT DEFAULT 'customer'")
    # 2026-09-10 晚 (钱包分币种): 人民币钱包余额 (微信充值, ¥1=¥1, 不折汇率)。
    # credit_usd 仍是美元钱包 (Creem); 两个钱包独立, 超量按结算币种扣。
    _migrate_add_column(conn, "api_keys", "credit_cny", "REAL DEFAULT 0")
    # 结算币种 (usd|cny): 用户显式选择后写这里; 空 = 自动
    # (自动规则见 _settlement_currency: 单边有钱 → 该币种; 否则看订阅渠道; 兜底 usd)
    _migrate_add_column(conn, "api_keys", "billing_currency", "TEXT DEFAULT ''")
    # 2026-09-2x (owner: "agent 端应该配置默认语言, 以防语言漂移"): 账号级语言默认值。
    #   '' = 未配置 (= 按产品描述自动判, 见 product_match.resolve_lang)。
    _migrate_add_column(conn, "api_keys", "lang", "TEXT DEFAULT ''")
    conn.execute("""CREATE TABLE IF NOT EXISTS verification_codes (
        email TEXT PRIMARY KEY, code TEXT, created_at TEXT, verified INTEGER DEFAULT 0,
        attempts INTEGER DEFAULT 0, locked_until TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS delivered_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, api_key TEXT, url TEXT, ts TEXT,
        title TEXT DEFAULT '', subreddit TEXT DEFAULT '',
        outcome TEXT DEFAULT '', marked_at TEXT DEFAULT '',
        revisit_count INT DEFAULT 0, last_revisit TEXT DEFAULT '')""")
    # 2026-08-21 Review D5 修复: UNIQUE(api_key,url) — 防并发竞态双计
    # (INSERT OR IGNORE 依赖 UNIQUE 约束; 先清存量重复再建索引)
    # 复评修正: DELETE 仅在索引不存在时执行 (幂等 — 否则每次请求全表
    # 扫描+GROUP BY, 并发锁竞争; 索引已建 → 跳过)
    try:
        idx_exists = any(
            r[1] == "uq_delivered_log"
            for r in conn.execute("PRAGMA index_list('delivered_log')"))
        if not idx_exists:
            conn.execute(
                "DELETE FROM delivered_log WHERE id NOT IN "
                "(SELECT MIN(id) FROM delivered_log GROUP BY api_key, url)")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_delivered_log "
                "ON delivered_log(api_key, url)")
    except Exception:  # 2026-08-25: PG 抛 psycopg2 异常非 sqlite3 — 宽捕获防 aborted 逃逸
        pass
    # ── 订阅模式 (v2.2: product 监控订阅) ──
    # 2026-08-20 Review P0: products 实体表 (subscribe 关联 product_id 用)
    conn.execute("""CREATE TABLE IF NOT EXISTS products (
        product_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE,
        created_at TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS product_subs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT NOT NULL,
        product TEXT NOT NULL,
        status TEXT DEFAULT 'active',
        created_at TEXT,
        last_run_at TEXT DEFAULT '',
        last_run_n INTEGER DEFAULT 0,
        total_leads INTEGER DEFAULT 0,
        -- R19 复评 (2026-08-26): 防并发重复订阅 (热修同步到模板 —
        -- 重建库不再复发)
        UNIQUE(api_key, product))""")
    # 2026-08-20 Review P0: product_id/product_en 幂等迁移 (老库补列)
    _migrate_add_column(conn, "product_subs", "sd_json", "TEXT DEFAULT ''")
    # 2026-09-2x: 订阅级语言 (优先于账号级; '' = 跟随账号/自动判)。
    # 2026-09-2x (owner: 结果回填要驱动得起来): 记下"这条**按判定就不该回**"
    #   (verdict=dont_reply, 如 karma 门槛不够) —— 否则 drafts_missing 永远 >0,
    #   流程永远停在"写草稿", 走不到"标结果"那一步。
    #   drafts_missing 口径**不动** (owner 定), 另给 drafts_open / vetoed_n。
    _migrate_add_column(conn, "delivered_log", "draft_skip", "TEXT DEFAULT ''")
    # 2026-09-25 (owner: "Draft 全是 no reply — no draft needed 没说理由?"): 只记"不回"不记**为什么**
    #   → 界面给不出建议。这里存 <level>:<code,code> (如 throttle:karma_block / content:thread_removed),
    #   散文仍不进库不进返回体 (R14: 服务端只回 code)。
    _migrate_add_column(conn, "delivered_log", "draft_skip_reason", "TEXT DEFAULT ''")
    _migrate_add_column(conn, "product_subs", "lang", "TEXT DEFAULT ''")
    _migrate_add_column(conn, "product_subs", "product_id", "INTEGER DEFAULT 0")
    _migrate_add_column(conn, "product_subs", "product_en", "TEXT DEFAULT ''")
    # 2026-08-22 用户定调: 竞品词开关 (默认开启; 关闭后领取/匹配跳过竞品对比帖)
    _migrate_add_column(conn, "product_subs", "enable_competitor_kw", "INTEGER DEFAULT 1")
    # 2026-08-23 Review 修复: kw_type 列迁移入代码 (此前仅手动 ALTER — 部署不可复现)
    _migrate_add_column(conn, "product_keywords", "kw_type", "TEXT DEFAULT 'tail'")
    # 2026-09-06 (词表可管理): source 列 — auto=优化器生成 / manual=用户手动添加
    # (manual 词受保护 — word_optimizer._weak_kws 排除, 永不自动替换)
    _migrate_add_column(conn, "product_keywords", "source", "TEXT DEFAULT 'auto'")
    _migrate_add_column(conn, "lead_pool", "kw_type", "TEXT DEFAULT 'tail'")
    # 2026-08-23 用户定调: 订阅双轨 — seo(热门→SEO 内容) / outreach(冷门→获客邮件)
    _migrate_add_column(conn, "product_subs", "track_type", "TEXT DEFAULT 'outreach'")
    # 2026-08-29 (email-sub-linkage-fix): 订阅关联官网域名 — 邮箱 JOIN 键 (冷门轨门槛)
    _migrate_add_column(conn, "product_subs", "domain", "TEXT DEFAULT ''")
    # 2026-08-28 (sub138 综合修复 5.2): lead_pool 加 body — 用户评分可看正文
    _migrate_add_column(conn, "lead_pool", "body", "TEXT DEFAULT ''")
    # 2026-09-11 (§13 pending 跨端模型 — owner 定调「agent 优先 + 人工为准」):
    #   claimed_by       — 该条目由哪一端领取: agent / web ('' = 改造前的存量)
    #   first_claimed_at — **首领时刻 = 计费依据** (首次领取计费; 另一端再领免费)
    # 闸门只统计 agent 的未评条目; web 领了没评的仍可被 agent 领回; 人工判定可覆盖。
    _migrate_add_column(conn, "lead_pool", "claimed_by", "TEXT DEFAULT ''")
    _migrate_add_column(conn, "lead_pool", "first_claimed_at", "TEXT DEFAULT ''")
    # ── P2 (2026-09-18 owner 已拍板): 评论候选质量闸 ─────────────────────────
    #   body_hash              — 正文指纹 = md5(strip(body)) (**只对评论候选写**),
    #                            用于"完全相同正文只保留最早一条"的去重查询;
    #   nondeliverable_reason  — 存量标记 (nondeliverable_bot_author /
    #                            _bot_signature / _dup_body, 值域见 pipeline/comment_guard)。
    #                            语义 = **不可交付**: 不删行 / 不改 delivered_log /
    #                            不改计费历史, 只从 vibe_leads 的候选选择与健康计数里排除。
    # 为什么用独立列而不是新 status: 'delivered'/'rejected' 是交付史, 已有 1 条
    #   存量 bot 评论**已交付**(状态必须保持原样才能与 delivered_log 对账),
    #   而"不可交付"是**质量标记** —— 两者必须能同时成立。
    _migrate_add_column(conn, "lead_pool", "body_hash", "TEXT DEFAULT ''")
    _migrate_add_column(conn, "lead_pool", "nondeliverable_reason", "TEXT DEFAULT ''")
    # 存量回填 (防改造后重复计费): 非 new 的行视为已首领 — 用 sent_at/delivered_at
    # 兜底 created_at; 存量 sent 行标 agent (改造前只有 agent/营销会领)。
    # C5 交互修复 (2026-09-11): `closed` 行**排除**在外 —— C5 跳过（池里取不到正文）
    # 的候选会写 status='closed' 且清空 first_claimed_at（不计费），但本回填原谓词
    # 是 `status <> 'new'`，每次启动都会用 delivered_at 又把它填回来 → 破坏
    # "first_claimed_at ⇒ 已计费" 不变式（生产实测 105 个 closed 行全部被填上）。
    try:
        conn.execute(
            "UPDATE lead_pool SET first_claimed_at = "
            "COALESCE(NULLIF(sent_at,''), NULLIF(delivered_at,''), created_at) "
            "WHERE COALESCE(first_claimed_at,'') = '' "
            "AND status NOT IN ('new', 'closed')")
        conn.execute(
            "UPDATE lead_pool SET claimed_by = 'agent' "
            "WHERE COALESCE(claimed_by,'') = '' AND status = 'sent'")
    except Exception:  # noqa: BLE001 — 回填失败不阻塞建表 (幂等重跑)
        pass
    # C5 (2026-09-11 §2.4.2): **url 唯一索引瘦身** —— 原 UNIQUE(sub_id, url) 的 url
    # 全文索引 68 MB + 一份冗余副本 idx_lead_sub_url 67 MB (实测), 改存 32 位 md5
    # 后唯一键 = (sub_id, url_hash): 同语义、索引小一个量级。
    # `url` 原文保留 (展示/去重/正文附着仍用), 唯一性判定走 hash。
    # 安全性: 空 hash 行用**部分索引**(老写入端未重启时不会静默丢候选),
    # 待空 hash 行清零 (所有写入端都升级) 再收紧为全量唯一索引。
    _migrate_add_column(conn, "lead_pool", "url_hash", "TEXT DEFAULT ''")
    # C5 回归修复 (2026-09-11): `delivered_log` 也存 url_hash —— 三处
    # `lead_pool ↔ delivered_log` 关联 (vibe_delivered 列表 / vibe_keywords 词级
    # 统计 / metrics 详情) 原先按 url 关联, url 索引换成 hash 后全部退化成
    # lead_pool 全表扫描。delivered_log 只有 ~900 行, 加冗余列最省事。
    _migrate_add_column(conn, "delivered_log", "url_hash", "TEXT DEFAULT ''")
    # 2026-09-12 (owner 定调 A→B→C, B): 交付物正文快照 + 帖子 id —— 交付那一刻的
    # 唯一可靠副本。lead_pool.body 是临时副本 (随候选清理/重建消失), post_store 是
    # 按 sub 分档过期的语料 (deep 90 天 / 其他 7 天+最新 3000 条) → 交付历史正文
    # 曾经"住在一张会过期的表里"是结构性问题 (docs/delivered-detail-id-mismatch-
    # 20260912.md §3)。post_id 供 post_store 回退与清理豁免使用。
    _migrate_add_column(conn, "delivered_log", "body", "TEXT DEFAULT ''")
    _migrate_add_column(conn, "delivered_log", "post_id", "TEXT DEFAULT ''")
    # 2026-09-19 (P4/P6 守卫测试暴露): `delivered_log.sub_id` **只在生产库里有** ——
    #   建表 DDL 与任何迁移都没写它 (生产是当年手工加的), 于是**新建库**上
    #   vibe_sub_health (delivered_log 月/累计交付) 与 vibe_export_leads
    #   (dl.sub_id=lp.sub_id 关联) 直接 UndefinedColumn 崩。schema 必须可复现:
    #   补上迁移 (幂等; 生产已有该列 → 纯 no-op)。
    _migrate_add_column(conn, "delivered_log", "sub_id", "INTEGER DEFAULT 0")
    # 2026-09-24 (§3.39, owner: "这个号没被禁吧"): 触达归属来源 —— 档案把作者抹成 [deleted] 时,
    #   我们存**查询的用户名**并在这里记下 'query'（熔断/节流按 outreach_author 计数, 否则漏判）。
    _migrate_add_column(conn, "delivered_log", "outreach_author_src", "TEXT")
    # §3.45: 草稿**写入时间** —— 没有它就没法回答 "草稿被重写了" (交付物增量同步要用)
    _migrate_add_column(conn, "delivered_log", "draft_updated_at", "TIMESTAMPTZ")
    # 2026-09-24 (§3.43): 每次调用的耗时/错误打点 (此前只有 mcp_usage 的小时计数, 服务端是盲的)
    conn.execute("""CREATE TABLE IF NOT EXISTS mcp_call_log (
        ts TEXT, tool TEXT, api_key_tail TEXT, ms INTEGER, ok INTEGER, err TEXT,
        channel TEXT)""")
    # §3.43 收尾 (2026-09-25): 分渠道记账 —— 'web'(app 工作台) / 'agent'(MCP 客户端)。
    #   老行没有 → 一律视为未分类 (不猜; 猜错就等于把 app 的慢算到客户 agent 头上)。
    _migrate_add_column(conn, "mcp_call_log", "channel", "TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mcp_call_ts ON mcp_call_log (ts)")
    # 2026-09-2x (owner: "karma 的提升——也就是养号, 这的确是个问题"): 养号要靠**复测**,
    #   所以每次客户更新 profile 时记一次 karma 快照, 供 vibe_account_ramp 出趋势。
    conn.execute("""CREATE TABLE IF NOT EXISTS account_karma_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT, karma INTEGER, account_age_days INTEGER, ts TEXT,
        source TEXT DEFAULT 'self')""")
    # 2026-09-24 (owner 批 1+2): source 区分两条曲线 —— 'self' 用户自报总分 / 'observed' 我们观测到的赞。
    #   老行没有 source → 一律视为 'self' (它们本来就都是自报快照)。
    _migrate_add_column(conn, "account_karma_log", "source", "TEXT DEFAULT 'self'")
    # 2026-09-2x (owner: 订阅级隔离是设计 → 交付行也必须**按订阅**唯一):
    #   原 uq_delivered_log(api_key, url) 是**账号级** —— 同一账号第二个订阅判 relevant 时
    #   INSERT OR IGNORE 被**静默吞掉**, 随后回查又按 (api_key,url) 拿到**别的订阅**的行 →
    #   delivered_id 串订阅 (标结果/写草稿/详情都落到别的订阅), 而客户为第二次领取已付费。
    #   实测: 8 个账号共 630 条缺失 (627 属营销账号 —— 它们按设计不写 delivered_log; 1 条属
    #   真实账号)。现把唯一键改成 (api_key, sub_id, url_hash), 并删掉旧的账号级唯一索引。
    try:
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_delivered_log_sub "
                     "ON delivered_log(api_key, sub_id, url_hash)")
    except Exception:  # noqa: BLE001 — 建不出新键不该拖垮启动
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
    for _drop in ("DROP INDEX IF EXISTS uq_delivered_log",
                  "ALTER TABLE delivered_log DROP CONSTRAINT IF EXISTS uq_delivered_log"):
        try:
            conn.execute(_drop)
            break
        except Exception:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
    # 2026-09-17 (P0-1, owner 已定/已批): 正文快照来自**评论**时记下 comment_id ——
    #   供 P0-2 的评论交付保护用 (帖有 delivered_log 反连接, 评论此前没有)。
    _migrate_add_column(conn, "delivered_log", "comment_id", "TEXT DEFAULT ''")
    try:
        conn.execute("UPDATE lead_pool SET url_hash = md5(url) "
                     "WHERE COALESCE(url_hash,'') = ''")
        conn.execute("UPDATE delivered_log SET url_hash = md5(url) "
                     "WHERE COALESCE(url_hash,'') = ''")
        # P2: body_hash 回填 (幂等; 只填空值 —— 与 url_hash 同款)。评论候选的正文
        #   在库里只有两处: comment_store.body (权威) 与 lead_pool.body (C5 设计下
        #   new 行为空)。所以按 comment_id 回填, **不回填帖行** (帖不去重)。
        #   行数有界 (实测 7,947 条评论候选), 首次启动后条件恒不成立 → 零成本。
        conn.execute(
            "UPDATE lead_pool SET body_hash = md5(btrim(c.body)) "
            "FROM comment_store c "
            "WHERE c.comment_id = lead_pool.comment_id "
            "AND lead_pool.kw_type = 'comment' "
            "AND COALESCE(lead_pool.body_hash,'') = ''")
        # 去重查询的支撑索引 (部分索引: 只覆盖评论候选 —— 帖行 10 万+ 不占位)。
        # 非唯一: "最早一条"由**入池顺序**决定 (先入者已在库里 → 后来者被跳过),
        # 唯一索引会在存量重复未标记前建不起来 (实测 657 条重复), 且会把
        # "同一正文在不同 sub" 也锁死 —— 去重口径由 comment_guard 单点定义。
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_lead_pool_comment_bodyhash "
                "ON lead_pool(body_hash) WHERE kw_type = 'comment' AND body_hash <> ''")
        except Exception:  # noqa: BLE001 — 索引失败不阻塞建表 (查询退化为顺序扫)
            pass
        _row = None
        try:
            _row = conn.execute(
                "SELECT indexdef FROM pg_indexes "
                "WHERE indexname='uq_lead_pool_sub_urlhash'").fetchone()
        except Exception:  # noqa: BLE001 — 非 PG 环境下退回部分索引分支
            _row = None
        _blank = int(conn.execute(
            "SELECT COUNT(1) FROM lead_pool WHERE COALESCE(url_hash,'')=''"
        ).fetchone()[0] or 0)
        if _row is None:
            if _blank:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_lead_pool_sub_urlhash "
                    "ON lead_pool(sub_id, url_hash) WHERE url_hash <> ''")
            else:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_lead_pool_sub_urlhash "
                    "ON lead_pool(sub_id, url_hash)")
        elif "WHERE" in (_row[0] or "") and not _blank:
            conn.execute("DROP INDEX IF EXISTS uq_lead_pool_sub_urlhash")
            conn.execute("CREATE UNIQUE INDEX uq_lead_pool_sub_urlhash "
                         "ON lead_pool(sub_id, url_hash)")
        # 旧 url 索引: 两种形态都要清 —— UNIQUE(...) 建表时是**约束** (DROP INDEX
        # 会报 "cannot drop index because constraint requires it" → 事务中止),
        # 手工建的是索引。先删约束再删索引, 两种库都能收敛。
        conn.execute("ALTER TABLE lead_pool "
                     "DROP CONSTRAINT IF EXISTS uq_lead_pool_sub_url")
        conn.execute("DROP INDEX IF EXISTS uq_lead_pool_sub_url")
        conn.execute("DROP INDEX IF EXISTS idx_lead_sub_url")
    except Exception:  # noqa: BLE001 — 索引改造失败不阻塞建表 (下次启动重试)
        # 失败必须回滚: PG 里语句报错会把事务置为 aborted, 后续迁移语句全部
        # 失败 (InFailedSqlTransaction) → 整个 _init_db 抛错 → 每个请求都失败
        # (2026-09-11 测试库实证: 旧唯一键是约束形态, DROP INDEX 报错触发)
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
    # 2026-09-03 (两步召回 two-stage-recruit-design): 订阅需求信号门槛 —
    # 0=不过滤 / 20=含求建议 / 25=默认强信号 / 35=最强两类
    _migrate_add_column(conn, "product_subs", "signal_min_weight",
                        "INTEGER DEFAULT 25")
    # 2026-09-09 (v2.2 sub 锚点设计 — docs/sub-anchor-search-redesign-20260909.md):
    # product_sub_list — 订阅级 sub 清单 (agent 显式定义该订阅的搜索面)。
    # 彻底 sub 锚点后 product_match 只在该订阅清单 sub 的语料内匹配 (Q1)。
    # 拉取池 (sub_monitor/sub_pull_state) 仍全局共享; 清单只决定"该订阅搜哪些
    # sub"。source: agent(显式工具) / backfill(存量回填迁移)。
    conn.execute("""CREATE TABLE IF NOT EXISTS product_sub_list (
        sub_id INTEGER NOT NULL,
        sub TEXT NOT NULL,
        added_at TEXT DEFAULT '',
        source TEXT DEFAULT 'agent',
        PRIMARY KEY (sub_id, sub))""")
    # 2026-09-12 (owner 定调): 词级变更日志 —— 让"谁、何时、对哪个词、做了什么、
    # 哪一批"**结构上必然**留痕, 不再依赖调用方自觉调 vibe_opt_log。
    # 见 docs/kw-change-log-and-opt-domain-cleanup-20260912.md §2。
    # 动因 (对账实测): 三条写词路径里两条此前完全无日志 —— app UI 手动加/停词
    # (site/js/app.js:1328/1350 直调本文件工具) 与营销 cron 补词
    # (sub_operator.py → mkt_keyword_seed → vibe_keyword_add_batch); 近 14 天
    # 词表新增 5,101 vs optimize_events Σn_new_kw 2,206 (覆盖 43%), 09-10 后断流。
    conn.execute("""CREATE TABLE IF NOT EXISTS kw_change_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, kw TEXT NOT NULL,
        action TEXT,                 -- add | revive | update | remove
        via TEXT DEFAULT '',         -- 哪个工具写的 (add/add_batch/remove)
        source TEXT DEFAULT '',      -- manual | auto
        kw_type TEXT DEFAULT '',     -- entity/tail/competitor/comment
        api_key TEXT DEFAULT '',     -- actor (账号)
        sub_id INTEGER DEFAULT 0,
        product_id INTEGER DEFAULT 0,
        batch_id TEXT DEFAULT '',    -- 同一次调用共享 (批内可归组)
        prev_status TEXT DEFAULT '', -- 变更前状态 ('' = 新词)
        note TEXT DEFAULT '')""")
    # 2026-09-2x (owner: "交付率、sub管理历史这些要给 agent 看, agent 来决定"):
    #   sub 清单此前**只有当前状态** (product_sub_list 直接 DELETE/INSERT) ——
    #   "谁在什么时候把哪个 sub 加进来/移出去、为什么"完全无痕 (词侧 09-12 就有
    #   kw_change_log 了)。这里补同款流水, 让 agent 能自己复盘搜索面决策。
    conn.execute("""CREATE TABLE IF NOT EXISTS sub_change_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, sub_id INTEGER DEFAULT 0, sub TEXT NOT NULL,
        action TEXT,                 -- add | remove | replace
        via TEXT DEFAULT '',         -- 哪个工具/哪条路径写的
        source TEXT DEFAULT '',      -- agent | backfill | ...
        api_key TEXT DEFAULT '',     -- actor (账号)
        prev_state TEXT DEFAULT '',  -- '' | in_list
        note TEXT DEFAULT '')""")
    # 2026-09-21: (词 x sub) 排除格 —— **调用方声明的过滤器** (与词表/清单同族)。
    #   由来: 实测同一个词能在一个 sub 95%、在另一个 sub 0% (closed testing 95% /
    #   b2bmarketing 13%), 而搜索面是 (词表 x 清单) 的笛卡尔积, 表达不了
    #   「这个词, 但不要在那个 sub」。服务端只执行、不自己按阈值停捞 (见 core/01 模型层分工)。
    #   软删 (removed_at) 而不是 DELETE —— 撤销也要留痕。
    conn.execute("""CREATE TABLE IF NOT EXISTS pair_kw_exclude (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id INTEGER NOT NULL, kw TEXT NOT NULL, sub TEXT NOT NULL,
        api_key TEXT DEFAULT '', created_at TEXT DEFAULT '',
        removed_at TEXT DEFAULT '', note TEXT DEFAULT '')""")
    for _ix, _col in (("idx_kwcl_kw", "kw"), ("idx_kwcl_ts", "ts"),
                      ("idx_kwcl_sub", "sub_id, ts"), ("idx_kwcl_batch", "batch_id")):
        try:
            # 2026-09-13: 先查存在性再建 — PG 的 `CREATE INDEX IF NOT EXISTS`
            # **先拿表锁再判存在** (对象已存在也照样排队等锁): 表上有长事务时
            # 会把进程启动卡住 (与当日 post_store 4.5h 停产同族, 见
            # docs/post-store-lock-incident-and-ddl-guard-20260913.md)。
            _has = conn.execute(
                "SELECT 1 FROM pg_indexes WHERE indexname=?", (_ix,)).fetchone()
            if not _has:
                conn.execute(f"CREATE INDEX {_ix} ON kw_change_log({_col})")
        except Exception:  # 2026-08-25: PG 抛 psycopg2 异常非 sqlite3 — 宽捕获防逃逸
            pass
    # 2026-09-12: optimize_events 的现役写入方是本文件 vibe_opt_log —— 自持建表
    # (幂等双保险; word_optimizer._ensure_opt_tables 也建, 但那条链只经现役
    # consume_feedback 走到, 不该让 agent 的日志依赖调度存活)。
    conn.execute("""CREATE TABLE IF NOT EXISTS optimize_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, date TEXT, api_key TEXT DEFAULT '', tier TEXT DEFAULT '',
        product TEXT DEFAULT '', product_id INTEGER DEFAULT 0,
        outcome TEXT DEFAULT 'optimized',
        reason TEXT DEFAULT '',
        n_new_kw INTEGER DEFAULT 0, n_new_sub INTEGER DEFAULT 0,
        n_replaced INTEGER DEFAULT 0)""")
    conn.commit()
    conn.execute("""CREATE TABLE IF NOT EXISTS scoring_feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT NOT NULL,
        sub_id INTEGER DEFAULT 0,
        lead_id INTEGER DEFAULT 0,
        url TEXT DEFAULT '',
        user_verdict TEXT DEFAULT '',
        user_score INTEGER DEFAULT 0,
        user_reason TEXT DEFAULT '',
        kw TEXT DEFAULT '',
        sys_verdict TEXT DEFAULT '',
        sys_score INTEGER DEFAULT 0,
        scored_at TEXT DEFAULT '')""")
    # 回灌消费 (2026-08-20): consumed 列幂等迁移
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(scoring_feedback)")]
        if "consumed" not in cols:
            conn.execute("ALTER TABLE scoring_feedback ADD COLUMN consumed INTEGER DEFAULT 0")
        if "reply" not in cols:
            conn.execute("ALTER TABLE scoring_feedback ADD COLUMN reply TEXT DEFAULT ''")
        if "replied_at" not in cols:
            conn.execute("ALTER TABLE scoring_feedback ADD COLUMN replied_at TEXT DEFAULT ''")
        # 2026-09-21 (原则「模型层分工」第 4 条): 判定置信 —— 由调用方回传, 服务端**只存**。
        if "user_confidence" not in cols:
            conn.execute("ALTER TABLE scoring_feedback ADD COLUMN user_confidence REAL")
    except Exception:  # 2026-08-25: PG 抛 psycopg2 异常非 sqlite3 — 宽捕获防 aborted 逃逸
        pass
    # 2026-08-20: 超额钱包扣费流水 (对齐 internal_api 的 v1 表结构)
    conn.execute("""CREATE TABLE IF NOT EXISTS credit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_key TEXT NOT NULL,
        amount_usd REAL NOT NULL,
        amount_cny REAL DEFAULT 0,
        currency TEXT DEFAULT 'usd',
        provider TEXT NOT NULL,
        provider_sub_id TEXT NOT NULL,
        credit_type TEXT DEFAULT '',
        ts TEXT NOT NULL,
        -- R12 (2026-08-25): 补 UNIQUE — 原"对齐 internal_api v1 表结构"
        -- 漏了对齐 UNIQUE(provider,provider_sub_id) → add_credit 的
        -- ON CONFLICT 在 PG 无约束可命中直接抛错 (充值不可用)
        UNIQUE(provider, provider_sub_id))""")
    # 2026-09-10 晚 (钱包分币种): credit_logs 增加币种维度 + 人民币金额列
    #   currency='usd' → 金额在 amount_usd; currency='cny' → 金额在 amount_cny
    #   (跨币种分别汇总, 对账/退款不再被汇率绑架)
    _migrate_add_column(conn, "credit_logs", "currency", "TEXT DEFAULT 'usd'")
    _migrate_add_column(conn, "credit_logs", "amount_cny", "REAL DEFAULT 0")
    conn.execute("""CREATE TABLE IF NOT EXISTS lead_pool (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sub_id INTEGER NOT NULL,
        api_key TEXT NOT NULL,
        url TEXT NOT NULL,
        title TEXT DEFAULT '',
        subreddit TEXT DEFAULT '',
        score INTEGER DEFAULT 0,
        reason TEXT DEFAULT '',
        intent TEXT DEFAULT '',
        status TEXT DEFAULT 'new',
        created_at TEXT,
        delivered_at TEXT DEFAULT '',
        -- C5 (§2.4.2): 唯一键走 url_hash (url 原文索引 68 MB → hash 小一个量级);
        -- 老库由下面的迁移补列 + 换索引, 新建库直接用它
        url_hash TEXT DEFAULT '',
        -- 2026-09-24 (新鲜层): 帖子 created_utc —— 交付排序的"新鲜优先"依据 (0=未知/老行)
        post_utc BIGINT DEFAULT 0,
        -- 2026-09-24 (养号归一化深度 2): 该候选属于哪条腿 —— 'outreach'(需求线索) / 'warmup'(养号帖)
        track_type TEXT DEFAULT 'outreach',
        UNIQUE(sub_id, url_hash))""")
    # v3.1 P0 (2026-08-20): sent 状态 + sent_at (批次闸门); kw 列迁移 (老库补)
    # 2026-08-21 评论级线索: comment_id 列 (定位字段, 不参与查重 — url 唯一已覆盖)
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(lead_pool)")]
        if "sent_at" not in cols:
            conn.execute("ALTER TABLE lead_pool ADD COLUMN sent_at TEXT DEFAULT ''")
        if "kw" not in cols:
            conn.execute("ALTER TABLE lead_pool ADD COLUMN kw TEXT DEFAULT ''")
        if "comment_id" not in cols:
            conn.execute("ALTER TABLE lead_pool ADD COLUMN comment_id TEXT DEFAULT ''")
        if "post_utc" not in cols:
            conn.execute("ALTER TABLE lead_pool ADD COLUMN post_utc BIGINT DEFAULT 0")
        if "track_type" not in cols:
            conn.execute("ALTER TABLE lead_pool ADD COLUMN track_type TEXT DEFAULT 'outreach'")
    except Exception:  # 2026-08-25: PG 抛 psycopg2 异常非 sqlite3 — 宽捕获防 aborted 逃逸
        pass
    # 2026-09-09 (f34470b 同款引号污染修复): 生产 lead_pool.comment_id 列默认
    # 被写成 ''''::text (非空字面 → 帖行 comment_id 非空 → vibe_leads
    # is_comment 误判)。PG 侧把默认修正为真空串 (帖 INSERT 也已显式置 '' —
    # product_match)。SQLite 无改默认语法 — 开发库不受影响。
    try:
        from vibedollar_v2.pipeline.db import is_pg
        if is_pg():
            # 2026-09-13: 先查现值再决定改不改 — `ALTER TABLE ... SET DEFAULT`
            # 拿 **ACCESS EXCLUSIVE** 锁, 原实现每次进程启动无条件执行 → 只要
            # lead_pool 上有长事务, 进程启动就卡住 (与当日 post_store 4.5h 停产
            # 同族)。只在检测到"引号污染"形态 (''''::text) 时才修。
            # 2026-09-14 (§13.12 第 3 步: 根治, 不再逐列打补丁):
            # **全库自愈** —— 历史上某条 DDL 执行路径把 SQL 引号统一加倍, 使
            # `DEFAULT ''` 变成 `''''`(2 字节)、`DEFAULT 'active'` 变成 `'active'`,
            # 波及 20 张表 74 列 (实测 §13.11)。这里启动时扫一遍 information_schema,
            # 用"去掉 ::text → 去外层引号 → 反转义 → 若仍被引号包住就剥一层"
            # 还原**应然值**并修正 —— 覆盖全部历史列与将来新增的列。
            # 只在检测到污染时才发 ALTER (它拿 ACCESS EXCLUSIVE 锁; 无条件执行会在
            # 有长事务时卡住启动 —— 与 4.5h 停产事故同族)。
            _bad = conn.execute(
                "SELECT table_name, column_name, column_default "
                "FROM information_schema.columns "
                "WHERE table_schema='public' AND column_default LIKE '%''''%'"
            ).fetchall()
            _fixed = 0
            for _r in _bad:
                _t, _c, _cd = str(_r[0]), str(_r[1]), str(_r[2] or "")
                _lit = _cd[:-6] if _cd.endswith("::text") else _cd
                _inner = (_lit[1:-1].replace("''", "'")
                          if _lit.startswith("'") and _lit.endswith("'") and len(_lit) >= 2
                          else _lit)
                if not (_inner.startswith("'") and _inner.endswith("'") and len(_inner) >= 2):
                    continue                      # 正常默认值 (含空串) → 不动
                _want = _inner[1:-1]              # 剥掉被误加的那一层引号
                try:
                    conn.execute('ALTER TABLE "%s" ALTER COLUMN "%s" SET DEFAULT %s'
                                 % (_t, _c, "'" + _want.replace("'", "''") + "'"))
                    _fixed += 1
                except Exception:  # noqa: BLE001 — 单列失败不影响其它列
                    pass
            if _fixed:
                print(f"[init_db] 列默认值污染自愈: 修正 {_fixed} 列 "
                      f"(§13.11 同源 bug)", flush=True)
    except Exception:  # noqa: BLE001
        pass
    # 2026-09-14 (触达助手 P1): sub_safety / user_sub_ban 两张表 + 21 个新列
    # (§13 定稿清单)。全部走"先查 catalog 再限时 ALTER"的守卫路径 — 见 sub_safety.ensure_schema。
    try:
        from vibedollar_v2.pipeline import sub_safety as _ss
        _ss.ensure_schema(conn)
    except Exception as e:  # noqa: BLE001
        print(f"[init_db] sub_safety schema 跳过: {e!r}", flush=True)
    conn.commit()
    _INIT_DONE = True  # B2: 全套建表/迁移完成 — 后续请求跳过
    return conn


def _ensure_schema() -> None:
    """确保建表/迁移已跑 —— **借用完立刻归还池连接**。

    2026-09-2x 线上事故 (P0): 三处工具 (vibe_outreach_sent / vibe_outreach_advice /
    vibe_sub_safety) **裸调 `_init_db()` 且从不 close** —— 而 `_init_db()` 返回的是
    **池连接** (db.py: ThreadedConnectionPool(1, 40))。每次调用永久占一个,
    第 41 次起**整个服务**所有工具报 `psycopg2.pool.PoolError: connection pool
    exhausted` (app 侧表现为"余额/订阅全是 –/–", 实测 01:40 全站 500)。
    只借不还 = 泄漏; 这个 helper 是唯一正确写法 (池连接的 close() = 归还, 不是真关)。
    """
    conn = _init_db()
    conn.close()


def _extract_key(headers: Mapping[str, str] | None) -> str:
    auth = (headers or {}).get("Authorization", "") or (headers or {}).get("authorization", "")
    return auth.replace("Bearer ", "").strip() if auth else ""


# C-4 (2026-08-30): 拒绝返回统一封装 — 机器可读 hint 字段
# 用户原则: 任何拒绝/限制都应自带解决方案 (message 给人类读, hint 给 agent 读)
# ── 已下线工具的统一回执（2026-10-19 养号整组下线）──────────────────────────
# 为什么保留 stub 而不是直接不注册：调用方拿到的是**带替代路径的结构化报错**，
# 而不是 MCP 协议层的 "unknown tool"（那个不带我们的说明，agent 只能瞎猜）。
# 参数签名必须原样保留 —— 否则旧调用方传参会在进入函数前就 TypeError，
# 看不到这条 message。
def _retired(tool: str, hint: str) -> dict:
    return {"ok": False, "error": "tool_removed", "tool": tool,
            "message": "%s 已于 2026-10-19 下线（养号功能整组移除）。%s" % (tool, hint),
            "sunset": "2026-10-19"}


def _removed(tool: str, reason: str, hint: str = "") -> dict:
    """工具被**删除**（不是合并到别处）。与 _moved 分开：这里没有 replacement。"""
    return {"ok": False, "error": "tool_removed", "tool": tool,
            "message": "%s 已于 2026-10-19 移除。%s%s"
                       % (tool, reason, ("。" + hint) if hint else ""),
            "sunset": "2026-10-19"}


def _moved(tool: str, new_tool: str, new_args: dict, hint: str = "") -> dict:
    """工具已并入另一个工具（2026-10-19 工具面精简）。

    `replacement` 是**可直接照抄的完整调用**（工具名 + 参数），调用方拿到就能重试，
    不需要再问一次。参数签名原样保留在 stub 上 —— 否则旧调用方传参会在进入函数前
    就 TypeError，根本看不到这条 message。
    """
    _call = "%s(%s)" % (new_tool, ", ".join(
        "%s=%r" % (k, v) for k, v in (new_args or {}).items()))
    return {"ok": False, "error": "tool_moved", "tool": tool,
            "message": "%s 已并入 %s（2026-10-19）。改用：%s%s"
                       % (tool, new_tool, _call, ("。" + hint) if hint else ""),
            "replacement": {"tool": new_tool, "args": new_args or {}},
            "sunset": "2026-10-19"}


def _err(msg: str, hint: str = "") -> dict:
    d = {"ok": False, "error": msg}
    if hint:
        d["hint"] = hint
    return d


# R4 (2026-08-25 N2 定稿): 每账号 QPS 限流 — 滑动窗口 (单进程内存;
# 多 worker 后需共享存储 — 架构 N2 已规划 Redis)
#
# 2026-09-11 (owner 定调「按推荐」): **按成本拆成三个独立桶** —— 原来一个
# 5/10/20 的额度同时管住了纯 SQL 读、计费管道的领取/回传、以及写操作,
# 结果是"打开订阅的 5-7 次读"就把 agent 的感知轮挤没了 (实测: 客户端要
# 自我限流 60s, 页面看起来卡死)。三类成本天差地别:
#   read     — 纯 SQL (FTS/聚合), 毫秒级, 不触外部 → 宽松
#   pipeline — 计费 + 行锁 (leads/submit_score/recover_lead) → 中等
#   write    — 其余写 (subscribe/keyword/sd_update/mark_leads/sub_list_update
#              等; sub_list_update 非 list 会入取货队列) → 保守
# 三个桶各自独立计数 ([(key, kind)] 分桶), 互不挤占。
_DESC_FETCH_SEM = threading.Semaphore(3)  # 2026-09-02 #601 P1-③: desc-fetch
                                             # 并发 ≤3 (防占池)

# 2026-09-2x (owner 拍板): **write 与 pipeline 两个桶额度一律 ×3**。
#   write:    free 5→**15**  / starter 10→**30** / pro 20→**60**
#   pipeline: free 10→**30** / starter 20→**60** / pro 40→**120**
# 起因: ① "一次加 6 个词第 6 次必撞" 这条**正常操作** (batch 只是绕过, 不是消除);
#       ② pipeline 是**计费管道** (leads/submit_score/recover_lead), free 档 10/min
#          时评分吞吐 ~9 条/分钟是结构性瓶颈 ("领 20 + 评 20" 要 2 次调用)。
# read 桶**不动** (120/240/480): 毫秒级纯 SQL, 从来不是瓶颈 (见 docs §11.2)。
_RATE_LIMIT = {"free": 15, "starter": 30, "pro": 60}            # write 桶 (默认)
_RATE_LIMIT_PIPELINE = {"free": 30, "starter": 60, "pro": 120}  # 计费管道
_RATE_LIMIT_READ = {"free": 120, "starter": 240, "pro": 480}    # 纯读
_RATE_WINDOW = 60  # 秒
_RATE_HIST = {}  # {(api_key, kind, channel): deque[ts]}  # channel: agent|web (2026-09-21)
# 2026-09-2x: **成功响应也带本桶用量** (owner 拍板) —— 用"共享可变对象"把
# _rate_limit() 里算出的 used/limit 交给 _VibedollarMCP.call_tool, 后者挂在响应
# 的 rate 键上。为什么是 set-before-call + 原地 update 而不是"回来再读 ContextVar":
# FastMCP 可能把同步工具丢进线程池、异步工具丢进 Task, 两者的 context 都是**拷贝**
# —— 子 context 里 set 的新值回不到父 context; 但**拷贝的引用指向同一个 dict**,
# 原地 update 一定可见 (唯一跨这两种执行方式都成立的传法)。
_RATE_SINK: ContextVar = ContextVar("vibe_rate_sink", default=None)

# ── 性能打点 + 准入隔离 (§3.43, 2026-09-24 夜 owner: "一个客户就把服务压垮那还搞个屁") ──────
# 背景 (实测): mcp_usage 只有小时级计数, 没有耗时/错误率 —— 服务端是**盲的**; 而 52 个工具全是
#   同步函数、单进程、线程池 40、DB 池 40 全机共享、机器 2 核。一个客户侧的 loop 一小时打 1,654 次
#   (vibe_delivered 3,368/天 + vibe_outreach_advice 2,344/天), 交互式 app 的轻读取就排在后面。
# 两层保护:
#   ① **打点**: 每次调用记 (tool, ms, ok, key 尾号) —— 内存聚合 p50/p95, 批量落 mcp_call_log;
#   ② **准入**: 重工具全局并发上限 + 单 key 上限; 轻读**不设限** ⇒ 线程池里永远给交互式读取
#      留出通道 (重工具最多吃掉 HEAVY_MAX_CONCURRENT 个线程, 其余 36 个留给读)。
#   超限不是静默等待: 等到 ADMISSION_WAIT_S 还进不去就回结构化 busy (带 retry_after_s), 让调用方
#   知道"服务在忙", 而不是把连接挂死。
import threading as _th
import time as _tm2
from collections import deque as _deque

HEAVY_MAX_CONCURRENT = 4      # 重工具全局并发上限 (线程池 40, 留 36 给交互式读)
HEAVY_PER_KEY = 2            # 单 key 重工具并发上限 (一个客户不能吃掉全部重工具名额)
ADMISSION_WAIT_S = 20.0      # 等不到名额就回 busy (不挂死连接)

# 哪些算"重": 走 style_corpus / 多次大表查询 / 组合读的那些。判定用**工具名白名单**,
#   不做启发式 (错判会把交互式读取也限住, 那比不限更糟)。
_HEAVY_TOOLS = frozenset((
    "vibe_outreach_advice", "vibe_warmup_prompt", "vibe_top_commenters",
    "vibe_commenter_profile", "vibe_style_corpus", "vibe_sub_health",
))
_HEAVY_SEM = _th.BoundedSemaphore(HEAVY_MAX_CONCURRENT)
_KEY_SEMS: dict = {}
_KEY_SEM_LOCK = _th.Lock()
_PERF = _deque(maxlen=5000)          # (ts, tool, ms, ok, key_tail, err, channel)
_PERF_LOCK = _th.Lock()
_PERF_FLUSH_AT = 100                 # 攒够这么多条批量落库 (一次调用摊 ~0)
_PERF_DDL = ("CREATE TABLE IF NOT EXISTS mcp_call_log ("
             "  ts TEXT, tool TEXT, api_key_tail TEXT, ms INTEGER, ok INTEGER, err TEXT,"
             "  channel TEXT)")


def _perf_record(tool: str, ms: float, ok: bool, key_tail: str = "", err: str = "",
                 channel: str = "") -> None:
    """记一次调用 (内存 + 批量落库)。打点失败绝不影响主流程。

    channel (2026-09-25): 'web' | 'agent' —— owner 问"app 慢是不是 app 自己在压服务",
      没有这一列就只能看总量, 分不出**工作台**与 **agent 轮询**的账 (见 §3.43 收尾)。
    """
    try:
        now = _tm2.time()
        with _PERF_LOCK:
            _PERF.append((now, tool, int(ms), 1 if ok else 0, key_tail, err[:120], channel))
            n = len(_PERF)
        if n >= _PERF_FLUSH_AT:
            _perf_flush()
    except Exception:  # noqa: BLE001
        pass


def _perf_flush() -> int:
    """把内存里的打点批量写进 mcp_call_log (失败就算了, 打点不该拖垮服务)。"""
    try:
        with _PERF_LOCK:
            rows = list(_PERF)
            _PERF.clear()
        if not rows:
            return 0
        from vibedollar_v2.pipeline.metrics import _conn as _mc
        c = _mc()
        try:
            c.execute(_PERF_DDL)
            for r in rows:
                c.execute("INSERT INTO mcp_call_log (ts, tool, api_key_tail, ms, ok, err,"
                          " channel) VALUES (?,?,?,?,?,?,?)",
                          (_tm2.strftime("%Y-%m-%d %H:%M:%S", _tm2.localtime(r[0])),
                           r[1], r[4], r[2], r[3], r[5], r[6]))
            c.commit()
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        return len(rows)
    except Exception:  # noqa: BLE001
        return 0


def perf_stats(minutes: int = 60, tool: str = "") -> dict:
    """近 N 分钟的 p50/p95/错误率 (内存打点; 每个工具一行)。给验收基准与 vibe_perf 用。"""
    cut = _tm2.time() - max(1, int(minutes)) * 60
    with _PERF_LOCK:
        rows = [r for r in _PERF if r[0] >= cut and (not tool or r[1] == tool)]
    by: dict = {}
    for _ts, t, ms, ok, _k, _e, _c in rows:
        by.setdefault(t, []).append((ms, ok))
    return _agg(by)


def _agg(by: dict) -> dict:
    """{分组: [(ms, ok)]} → {分组: {n, p50_ms, p95_ms, max_ms, err}}。"""
    out = {}
    for t, arr in by.items():
        arr.sort()
        n = len(arr)
        p = lambda q: arr[min(n - 1, int(n * q))][0]  # noqa: E731
        out[t] = {"n": n, "p50_ms": p(0.5), "p95_ms": p(0.95), "max_ms": arr[-1][0],
                  "err": sum(1 for _m, o in arr if not o)}
    return out


def perf_stats_channel(minutes: int = 60) -> dict:
    """近 N 分钟**按渠道**的 p50/p95 (web = app 工作台 / agent = MCP 客户端)。

    owner 2026-09-25 的问题 ("app 端所有页面都很慢, 是不是 app 也走 MCP 导致的") 只有
    分渠道才答得了 —— 混在一起算总量时, 一个 agent 的批量轮询就能把 app 的体感埋掉。
    """
    cut = _tm2.time() - max(1, int(minutes)) * 60
    with _PERF_LOCK:
        rows = [r for r in _PERF if r[0] >= cut]
    by: dict = {}
    for _ts, _t, ms, ok, _k, _e, c in rows:
        by.setdefault(c or "unknown", []).append((ms, ok))
    return _agg(by)


def _key_sem(key_tail: str):
    """单 key 重工具名额 (懒建, 上限 HEAVY_PER_KEY)。"""
    with _KEY_SEM_LOCK:
        s = _KEY_SEMS.get(key_tail)
        if s is None:
            s = _th.BoundedSemaphore(HEAVY_PER_KEY)
            _KEY_SEMS[key_tail] = s
        return s


async def _admission(name: str, key_tail: str = "") -> str:
    """重工具准入: 拿到名额回 ""; 等超时回 busy 原因 (调用方据此回结构化错误)。

    轻工具 (不在 _HEAVY_TOOLS) 直接放行 —— 这是"给交互式读留通道"的实现方式。
    """
    if name not in _HEAVY_TOOLS:
        return ""
    import asyncio as _a
    t0 = _tm2.time()
    ks = _key_sem(key_tail or "-")
    got_key = False
    got_heavy = False
    try:
        while True:
            if not got_key and ks.acquire(blocking=False):
                got_key = True
            if got_key and _HEAVY_SEM.acquire(blocking=False):
                got_heavy = True
                return ""
            if _tm2.time() - t0 > ADMISSION_WAIT_S:
                return ("重工具并发已满 (全局 %d / 单key %d) —— 服务在忙, 稍后重试"
                        % (HEAVY_MAX_CONCURRENT, HEAVY_PER_KEY))
            await _a.sleep(0.05)
    finally:
        # 拿到但没拿到全局名额 → 立刻还掉单 key 名额, 避免占着不放
        if got_key and not got_heavy:
            try:
                ks.release()
            except Exception:  # noqa: BLE001
                pass


def _admission_release(name: str, key_tail: str = "") -> None:
    if name not in _HEAVY_TOOLS:
        return
    try:
        _HEAVY_SEM.release()
    except Exception:  # noqa: BLE001
        pass
    try:
        _key_sem(key_tail or "-").release()
    except Exception:  # noqa: BLE001
        pass
_RATE_TIER_CACHE = {}  # {api_key: (tier, cache_ts)} — 60s 缓存

_RATE_BUCKETS = {
    "read": _RATE_LIMIT_READ,
    "pipeline": _RATE_LIMIT_PIPELINE,
    "write": _RATE_LIMIT,
}
# 2026-09-21 (owner: agent 的桶不被 app 占用): app 工作台**独立的三个桶** ——
#   纯读给它更宽 (一次面板就可能 100 次读, 见 _caller_channel 注释);
#   pipeline/write **与 agent 同值** (计费与写入语义不变, 只是独立计数)。
_RATE_LIMIT_WEB_READ = {"free": 480, "starter": 960, "pro": 1920}
_RATE_BUCKETS_WEB = {
    "read": _RATE_LIMIT_WEB_READ,
    "pipeline": dict(_RATE_LIMIT_PIPELINE),
    "write": dict(_RATE_LIMIT),
}


# B1 (2026-08-25): 无鉴权接口限流 (注册/验证码/找回) — 独立于账号 QPS
_REG_LIMIT = {"email": 1, "ip": 5, "verify": 5}   # email 1注册/min, IP 5/min, 验证 5/min
_REG_HIST = {}  # {f"e:{email}"/f"ip:{ip}"/f"v:{email}": deque[ts]}


def _reg_limit(key: str, limit: int) -> None:
    """无鉴权接口限流 (email/IP 维度) — 防注册轰炸。"""
    try:
        import time as _t
        from collections import deque
        now = _t.time()
        h = _REG_HIST.get(key)
        if h is None:
            h = deque()
            _REG_HIST[key] = h
        while h and now - h[0] > 60:
            h.popleft()
        if len(h) >= limit:
            raise ValueError(f"too many requests ({limit}/min) — try later")
        h.append(now)
    except ValueError:
        raise
    except Exception:
        pass


# D1 (2026-08-25): 限流 dict 定期清理 — 防 key 无界增长
_RATE_LAST_CLEAN = [0.0]


def _clean_rate_dicts():
    """顺带清理 (每 10min 一次): 空 deque >10min / tier 缓存 >600s 删。"""
    import time as _t
    now = _t.time()
    if now - _RATE_LAST_CLEAN[0] < 600:
        return
    _RATE_LAST_CLEAN[0] = now
    for k in [x for x, h in _RATE_HIST.items() if not h or now - h[-1] > 600]:
        _RATE_HIST.pop(k, None)
    for k in [x for x, (_, ts) in _RATE_TIER_CACHE.items() if now - ts > 600]:
        _RATE_TIER_CACHE.pop(k, None)
    for k in [x for x, h in _REG_HIST.items() if not h or now - h[-1] > 600]:
        _REG_HIST.pop(k, None)


def _tier_of(key: str) -> str:
    """账号档位 (60s 缓存 → 升级后 1min 生效)。查不到按 free。"""
    import time as _t
    now = _t.time()
    tier, cts = _RATE_TIER_CACHE.get(key, ("", 0))
    if now - cts > 60:
        conn = None
        try:
            conn = db_conn()
            try:
                row = conn.execute("SELECT tier FROM api_keys WHERE api_key=?",
                                   (key,)).fetchone()
            finally:
                # R24 (2026-08-26): 查询异常路径连接归还 (原异常跳过 close →
                # 每 60s/key 泄漏 — DB 故障池耗尽级联)
                conn.close()
                conn = None
            tier = (row[0] if row else "free") or "free"
        except Exception:
            tier = "free"
        _RATE_TIER_CACHE[key] = (tier, now)
    return tier


def _rate_limit(key: str, kind: str = "write", channel: str = "agent") -> None:
    """滑动窗口限流 (分桶): 超限 raise **RateLimited** (限流故障静默不阻塞)。

    kind: read (纯 SQL) / pipeline (计费管道) / write (默认) — 各自独立计数。
    channel: 'agent' (MCP 客户端) / 'web' (app 工作台) —— **各自独立计数** (2026-09-21),
      所以 app 怎么刷都不会占掉 agent 的余量; web 读桶更宽, pipeline/write 同值。

    2026-09-19 (G1①): 超限从 `ValueError(人话)` 改成 `RateLimited(结构化 body)`。
    body 至少含 retry_after_s (还要等几秒 —— 客户端可直接 sleep 后重试) 与
    bucket/tier/limit/window_s/used (判断"换 batch 工具 / 换只读桶能否继续")。
    """
    _clean_rate_dicts()  # D1: 顺带清理
    try:
        import time as _t
        from collections import deque
        now = _t.time()
        chan = "web" if str(channel) == "web" else "agent"
        bkey = (key, kind, chan)
        h = _RATE_HIST.get(bkey)
        if h is None:
            h = deque()
            _RATE_HIST[bkey] = h
        while h and now - h[0] > _RATE_WINDOW:
            h.popleft()
        tier = _tier_of(key)
        bucket = (_RATE_BUCKETS_WEB if chan == "web" else _RATE_BUCKETS).get(kind)
        bucket = bucket or _RATE_LIMIT
        limit = bucket.get(tier, bucket.get("free", 5))
        if len(h) >= limit:
            # 窗口内最早那次调用过期时, 就腾出一个名额 —— 这就是 retry_after 的来源。
            # 向上取整 + 至少 1s (客户端拿到 0 会立刻重试再撞一次)。
            _ra = int(h[0] + _RATE_WINDOW - now) + 1 if h else _RATE_WINDOW
            _ra = max(1, min(_RATE_WINDOW, _ra))
            raise RateLimited({
                "ok": False,
                "code": "rate_limited",
                "error": (f"rate limit exceeded ({limit} req/{_RATE_WINDOW}s "
                          f"for {tier} tier, {kind} bucket)"),
                "bucket": kind,
                "channel": chan,
                "tier": tier,
                "limit": limit,
                "window_s": _RATE_WINDOW,
                "used": len(h),
                "retry_after_s": _ra,
                "hint": (f"retry after {_ra}s; 批量化可少占窗 "
                         "(vibe_keyword_add_batch 一次一批); "
                         "read/pipeline 是**独立**桶, 可继续调用"),
            })
        h.append(now)
        # 2026-09-2x: 记下本桶窗口用量 (含本次) → call_tool 挂到成功响应的 rate 键。
        # 原地 update 那个 set-before-call 的共享 dict (见 _RATE_SINK 的长注释)。
        _sink = _RATE_SINK.get()
        if _sink is not None:
            _sink.update({"bucket": kind, "channel": chan, "tier": tier,
                          "limit": limit, "used": len(h),
                          "remaining": max(0, limit - len(h)),
                          "window_s": _RATE_WINDOW})
    except RateLimited:
        raise
    except Exception:
        pass  # 限流故障不阻塞主流程


def _require_auth(headers: Mapping[str, str]) -> str:
    """默认入口 = **write 桶** (保守; 所有既有调用点行为不变)。"""
    key = _extract_key(headers)
    if not key:
        raise ValueError("missing API key (Authorization: Bearer <key>)")
    _rate_limit(key, "write", _caller_channel(headers=headers))
    return key


def _require_auth_read(headers: Mapping[str, str]) -> str:
    """纯读工具入口 (2026-09-11): 宽松桶 —— FTS/聚合是毫秒级 SQL, 不该和
    计费管道抢同一份额度 (否则 agent 的感知轮被自己的读操作挤死)。"""
    key = _extract_key(headers)
    if not key:
        raise ValueError("missing API key (Authorization: Bearer <key>)")
    _rate_limit(key, "read", _caller_channel(headers=headers))
    return key


def _require_auth_pipeline(headers: Mapping[str, str]) -> str:
    """计费管道入口 (2026-09-11): leads / submit_score / recover_lead ——
    计费 + 行锁, 额度翻倍但仍在独立桶里, 不被读/写挤占。"""
    key = _extract_key(headers)
    if not key:
        raise ValueError("missing API key (Authorization: Bearer <key>)")
    _rate_limit(key, "pipeline", _caller_channel(headers=headers))
    return key


# ── 计费 (v1 移植) ──────────────────────────────────
@mcp.tool()
def vibe_register(email: str,
                  mode: str = "send",
                  code: str = "",
                  headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """注册（2026-10-19 合并两步为一个入口）。

    mode="send"（默认）: 发 6 位验证码到邮箱 → 返回 {status:"pending"}
    mode="verify":       带 code 验证并发放 API key → 返回 {api_key, tier:"free"}

    两步注册防滥用没变：发码走 email 1/min + IP 5/min，验证走 email 5/min。
    ⚠️ 旧名 vibe_verify(email, code) 已并入本工具，调用会返回迁移提示。
    """
    _m = (mode or "send").strip().lower()
    if _m == "verify":
        return _register_verify(email, code)
    if _m != "send":
        return _err("mode 只能是 'send' 或 'verify'，收到 %r" % mode,
                    "pass mode='send' (default, sends code) or mode='verify' (with code)")
    return _register_send(email, headers)


def _register_send(email: str,
                   headers: Mapping[str, str]) -> dict:
    """注册第 1 步: 发送 6 位邮箱验证码 (无鉴权)。

    2026-10-19: 原 vibe_register 的函数体，抽成内部函数供 vibe_register(mode="send") 调用。
    """
    # F1/F2 (2026-08-25 复评): register 是注册轰炸核心入口 — email 1/min
    # + IP 5/min (CF-Connecting-IP — Cloudflare 必带; X-Forwarded-For 兜底)
    _reg_limit(f"e:{email.strip().lower()}", _REG_LIMIT["email"])
    _ip = ((headers or {}).get("CF-Connecting-IP", "") or
           (headers or {}).get("X-Forwarded-For", "").split(",")[0].strip())
    if _ip:
        _reg_limit(f"ip:{_ip}", _REG_LIMIT["ip"])
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        return _err("Invalid email", "check the email format and retry")
    conn = _init_db()
    try:
        code = f"{secrets.randbelow(1000000):06d}"
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO verification_codes (email, code, created_at) VALUES (?,?,?) "
            "ON CONFLICT(email) DO UPDATE SET code=?, created_at=?, attempts=0, "
            "locked_until=''", (email, code, now, code, now))
        conn.commit()
        # 2026-08-21 修复: 验证码邮件发送缺失 (原只 print 日志, 用户收不到码)
        sent = False
        try:
            # 2026-09-2x (owner: 邮件应该是英文的): 原来这里**另写一份**中文模板,
            #   与 mailer.send_verification_code 重复 —— 改 mailer 也修不到这里。
            #   现统一走 mailer 单源 (英文; purpose=register)。
            from mailer import send_verification_code
            sent = bool(send_verification_code(email, code))
        except Exception as e:  # noqa: BLE001
            print(f"[register] 邮件发送失败 {email}: {e}")
            sent = False
        print(f"[register] {email} code={code} sent={sent}")
        if not sent:
            return {**_err("验证码邮件发送失败, 请稍后重试", "retry after a short wait"), "email": email}
        return {"ok": True, "status": "pending", "email": email,
                "message": "verification code sent"}
    finally:
        conn.close()


def _register_verify(email: str, code: str) -> dict:
    """注册第 2 步: 用验证码发放 API key（Free 档）。

    2026-10-19: 原 vibe_verify 的函数体，抽成内部函数供 vibe_register(mode="verify") 调用。
    """
    # B1: 验证码尝试限流 (防暴力破解) — email 5/min
    _reg_limit(f"v:{email.strip().lower()}", _REG_LIMIT["verify"])
    email = email.strip().lower()
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT code, created_at, verified, attempts, locked_until "
            "FROM verification_codes WHERE email=?", (email,)).fetchone()
        if not row:
            return _err("invalid or expired code, 请重新调用 vibe_register / vibe_recover_key 发送新验证码", "re-send a code via vibe_register or vibe_recover_key")
        stored, created, verified, attempts, locked = row
        if verified:
            return _err("already registered", "this email already has an account, use vibe_recover_key or verify")
        if locked and locked > time.strftime("%Y-%m-%d %H:%M:%S"):
            return _err("too many attempts, try again later", "wait for the rate-limit window then retry")
        if code != stored or (time.time() - time.mktime(
                time.strptime(created, "%Y-%m-%d %H:%M:%S")) > 600):
            new_attempts = attempts + 1
            locked_until = ""
            if new_attempts >= 5:
                locked_until = time.strftime("%Y-%m-%d %H:%M:%S",
                                             time.localtime(time.time() + 900))
            conn.execute(
                "UPDATE verification_codes SET attempts=?, locked_until=? WHERE email=?",
                (new_attempts, locked_until, email))
            conn.commit()
            return _err("invalid or expired code, 请重新调用 vibe_register / vibe_recover_key 发送新验证码", "re-send a code via vibe_register or vibe_recover_key")
        # 通过 → 发 key
        api_key = "vibedollar_" + secrets.token_hex(24)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT OR IGNORE INTO api_keys (api_key, email, created_at, status, tier, "
            "last_active_at) "
            "VALUES (?,?,?,?,?,'')", (api_key, email, now, "active", "free"))
        conn.execute("UPDATE verification_codes SET verified=1 WHERE email=?", (email,))
        conn.commit()
        # 2026-08-21 修复: api_key 邮件发送缺失 (文档声明"key 同时邮件发送"但代码没发)
        try:
            # 2026-09-2x: 同上 —— 统一走 mailer 单源 (英文)
            from mailer import send_api_key_email
            send_api_key_email(email, api_key)
        except Exception as e:  # noqa: BLE001 — key 已在响应返回, 邮件失败不影响注册
            print(f"[verify] key 邮件发送失败 {email}: {e}")
        return {"ok": True, "api_key": api_key, "credit_usd": 0.0, "tier": "free",
                "email": email}
    finally:
        conn.close()


@mcp.tool()
def vibe_account(action: str = "recover_send",
                 email: str = "",
                 code: str = "") -> dict:
    """账号找回（2026-10-19 合并 vibe_recover_key / vibe_recover_verify）。

    action="recover_send"（默认）: 给已注册邮箱发 6 位验证码 → {status:"pending"}
    action="recover_verify":       带 code 验证，把 API key 邮件发到该邮箱

    两步的理由没变：发码走 email 1/min（防邮件轰炸），验证走 email 5/min（防暴力枚举）。
    ⚠️ 旧名 vibe_recover_key / vibe_recover_verify 已并入本工具。
    """
    _a = (action or "recover_send").strip().lower()
    if _a == "recover_verify":
        return _recover_verify(email, code)
    if _a != "recover_send":
        return _err("action 只能是 'recover_send' 或 'recover_verify'，收到 %r" % action,
                    "pass action='recover_send' (default) or 'recover_verify' (with code)")
    return _recover_send(email)


def _recover_send(email: str) -> dict:
    """找回第 1 步: 给已注册邮箱发验证码 (无鉴权)。

    2026-10-19: 原 vibe_recover_key 的函数体，抽成内部函数供 vibe_account 调用。
    """
    # B1: 找回发送限流 (email 1/min — 防邮件轰炸)
    _reg_limit(f"e:{email.strip().lower()}", _REG_LIMIT["email"])
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        return _err("Invalid email", "check the email format and retry")
    conn = _init_db()
    try:
        has = conn.execute("SELECT 1 FROM api_keys WHERE email=? AND status='active'",
                           (email,)).fetchone()
        if not has:
            return _err("该邮箱未注册, 请先用 vibe_register 注册", "call vibe_register first")
        code = f"{secrets.randbelow(1000000):06d}"
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO verification_codes (email, code, created_at) VALUES (?,?,?) "
            "ON CONFLICT(email) DO UPDATE SET code=?, created_at=?, attempts=0, "
            "locked_until=''", (email, code, now, code, now))
        conn.commit()
        sent = False
        try:
            # 2026-09-2x: 统一走 mailer 单源 (英文; purpose=recover)
            from mailer import send_verification_code
            sent = bool(send_verification_code(email, code, "recover"))
        except Exception as e:  # noqa: BLE001
            print(f"[recover] 邮件发送失败 {email}: {e}")
        if not sent:
            return _err("验证码邮件发送失败, 请稍后重试", "retry after a short wait")
        return {"ok": True, "status": "pending", "email": email,
                "message": "verification code sent"}
    finally:
        conn.close()


def _recover_verify(email: str, code: str) -> dict:
    """找回第 2 步: 验证码通过后把 key 邮件发到邮箱 (无鉴权)。

    2026-10-19: 原 vibe_recover_verify 的函数体，抽成内部函数供 vibe_account 调用。
    """
    # B1: 验证码尝试限流 (防暴力枚举) — email 5/min
    _reg_limit(f"v:{email.strip().lower()}", _REG_LIMIT["verify"])
    email = email.strip().lower()
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT code, created_at, attempts, locked_until FROM verification_codes "
            "WHERE email=?", (email,)).fetchone()
        if not row or not row[0]:
            return _err("请先调用 vibe_recover_key 获取验证码", "call vibe_recover_key to get a verification code")
        if row[3] and row[3] > time.strftime("%Y-%m-%d %H:%M:%S"):
            return _err("too many attempts, try again later", "wait for the rate-limit window then retry")
        if row[0] != code or (time.time() - time.mktime(
                time.strptime(row[1], "%Y-%m-%d %H:%M:%S")) > 600):
            conn.execute(
                "UPDATE verification_codes SET attempts=attempts+1 WHERE email=?",
                (email,))
            conn.commit()
            return _err("invalid or expired code, 请重新调用 vibe_register / vibe_recover_key 发送新验证码", "re-send a code via vibe_register or vibe_recover_key")
        key_row = conn.execute(
            "SELECT api_key FROM api_keys WHERE email=? AND status='active'",
            (email,)).fetchone()
        if not key_row:
            return _err("该邮箱未注册", "call vibe_register first")
        conn.execute(
            "UPDATE verification_codes SET attempts=0 WHERE email=?", (email,))
        conn.commit()
        # 把 key 邮件发送到邮箱
        sent = False
        try:
            # 2026-09-2x: 统一走 mailer 单源 (英文)
            from mailer import send_api_key_email
            sent = bool(send_api_key_email(email, key_row[0]))
        except Exception as e:  # noqa: BLE001
            print(f"[recover] key 邮件发送失败 {email}: {e}")
        if not sent:
            return _err("API Key 邮件发送失败, 请稍后重试", "retry after a short wait")
        return {"ok": True, "message": "API Key 已发送到你的邮箱", "email": email}
    finally:
        conn.close()


def _settlement_currency(conn, key: str, row=None) -> dict:
    """结算币种解析 (2026-09-10 晚: 钱包分币种)。

    优先级:
      1. 用户显式选择 (`api_keys.billing_currency` = 'usd'|'cny') —— 一经选择不再自动改
      2. 自动: 只有一个钱包有钱 → 该币种 (单边余额的用户无需改设置)
      3. 自动: 看最近一次订阅的渠道 (subscriptions.provider: wechat→cny / creem→usd)
      4. 兜底 'usd'

    返回 {"currency", "source"} —— source ∈ {"user","wallet","provider","default"}。
    """
    try:
        r = row or conn.execute(
            "SELECT credit_usd, credit_cny, billing_currency FROM api_keys WHERE api_key=?",
            (key,)).fetchone()
        if r is None:
            return {"currency": "usd", "source": "default"}
        chosen = str((r[2] if len(r) > 2 else "") or "").strip().lower()
        if chosen in ("usd", "cny"):
            return {"currency": chosen, "source": "user"}
        usd = float(r[0] or 0.0)
        cny = float(r[1] or 0.0)
        if cny > 0 and usd <= 0:
            return {"currency": "cny", "source": "wallet"}
        if usd > 0 and cny <= 0:
            return {"currency": "usd", "source": "wallet"}
        try:
            prow = conn.execute(
                "SELECT provider FROM subscriptions WHERE api_key=? "
                "ORDER BY id DESC LIMIT 1", (key,)).fetchone()
            prov = str((prow[0] if prow else "") or "").strip().lower()
            if prov == "wechat":
                return {"currency": "cny", "source": "provider"}
            if prov == "creem":
                return {"currency": "usd", "source": "provider"}
        except Exception:  # noqa: BLE001 — 订阅表缺失/异常不影响兜底
            pass
        return {"currency": "usd", "source": "default"}
    except Exception:  # noqa: BLE001 — 解析失败兜底 usd (不阻塞查询)
        return {"currency": "usd", "source": "default"}


def _wallet_of(row, currency: str) -> float:
    """从 api_keys 行取指定币种钱包余额 (row = (credit_usd, credit_cny, ...))。"""
    if (currency or "usd").lower() == "cny":
        return round(float((row[1] if len(row) > 1 else 0.0) or 0.0), 6)
    return round(float((row[0] if len(row) > 0 else 0.0) or 0.0), 6)


@mcp.tool()
def vibe_balance(set_currency: "str | None" = None,
                 lang: "str | None" = None,
                 subscription_id: int = 0,
                 headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """查余额/配额 (鉴权)。返回 settlement_currency + 两个钱包的余额与超量单价。

    set_currency（可选，2026-10-19 合并自 vibe_set_currency）:
      'usd' | 'cny' | ''（空 = 恢复自动派发）。传了才改，不传是纯读。
      ⚠️ 限流桶也跟着变：不传走 read 桶（宽松），传了走 write 桶（保守）——
         合并不能把原来的纯读调用收紧成写桶。
    """
    # 2026-10-19 合并：vibe_set_currency 并进本工具。两个工具原来分别是
    #   _require_auth_read（纯读）和 _require_auth（写）—— 这里按是否真要写动态选，
    #   保持各自原来的限流口径，不要因为合并把查询余额的调用打成写桶。
    _will_write = (set_currency is not None) or (lang is not None)
    key = _require_auth(headers) if _will_write else _require_auth_read(headers)
    conn = _init_db()
    try:
        # 2026-10-19: 合并进来的配置变更回执（两个都没传时为空 → 响应里出现 null）
        _cfg = {}
        if set_currency is not None:
            # 原 vibe_set_currency 的校验：只接受 usd / cny / ''（空 = 恢复自动）
            _cur = (set_currency or "").strip().lower()
            if _cur not in ("usd", "cny", ""):
                return _err("currency must be 'usd' or 'cny' (空字符串=恢复自动)",
                            "use 'usd' or 'cny'")
            conn.execute("UPDATE api_keys SET billing_currency=? WHERE api_key=?",
                         (_cur, key))
            conn.commit()
            _cfg["currency"] = _cur or "auto"
        if lang is not None:
            # 原 vibe_set_lang 的逻辑：'' = 清空（按产品描述自动判）
            from vibedollar_v2.pipeline import product_match as _pm
            _l = str(lang or "").strip().lower()
            if _l not in _pm.LANG_CHOICES:
                return _err("lang 只能是 'en' / 'zh' / '' (空 = 自动判)",
                            "pass lang='en', 'zh' or '' (auto)")
            _sid = int(subscription_id or 0)
            if _sid > 0:
                _r = conn.execute("SELECT id FROM product_subs WHERE id=? AND api_key=?",
                                  (_sid, key)).fetchone()
                if not _r:
                    return _err("订阅不存在或不属于你", "check the subscription_id")
                conn.execute("UPDATE product_subs SET lang=? WHERE id=?", (_l, _sid))
                conn.commit()
                _eff = _pm.resolve_lang(conn, _sid)
                _cfg["lang"] = {"scope": "subscription:%d" % _sid, "lang_set": _l,
                                "lang": _eff["lang"], "lang_source": _eff["lang_source"],
                                "lang_note": _eff["lang_note"]}
            else:
                conn.execute("UPDATE api_keys SET lang=? WHERE api_key=?", (_l, key))
                conn.commit()
                _ar = conn.execute("SELECT product_en, product FROM product_subs WHERE api_key=? "
                                   "ORDER BY id DESC LIMIT 1", (key,)).fetchone() or ("", "")
                _auto = _pm.detect_lang(_ar[0], _ar[1])
                _cfg["lang"] = {"scope": "account", "lang_set": _l,
                                "lang": _l or _auto,
                                "lang_source": ("account" if _l else "auto"),
                                "lang_note": "目标语言 %s —— 供需四段/判定草稿都用它"
                                             % _pm.LANG_LABELS.get(_l or _auto, _l or _auto)}
        row = conn.execute(
            "SELECT credit_usd, credit_cny, billing_currency, tier, "
            "COALESCE(notify_leads, 1) FROM api_keys "
            "WHERE api_key=? AND status='active'",
            (key,)).fetchone()
        if not row:
            return _err("invalid API key: 请检查 Authorization header 是否正确，或调用 vibe_recover_key 找回（验证码发送到注册邮箱）", "check the Authorization header or use vibe_recover_key to get a new key")
        delivered = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=?", (key,)).fetchone()[0]
        # 当月已消耗 (quota_used — 复测报告 3.3: 客户端自助查看当月用量)
        month_prefix = time.strftime("%Y-%m")
        quota_used = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND ts LIKE ?",
            (key, month_prefix + "%")).fetchone()[0]
        tier = row[3]
        limits = TIER_LIMITS.get(tier, TIER_LIMITS["free"])
        scope = limits["delivered_scope"]
        # v4.2 (2026-08-18 选项A): quota 升级结构化对象 {scope, used, limit}
        # R17 (2026-08-26): free 档 scope="demo" → FREE_MONTHLY_CAP
        q_limit = FREE_MONTHLY_CAP if scope == "demo" else (
            int(scope.split("/")[0]) if scope.endswith("/mo") else quota_used)
        # 2026-09-10 计费定稿: 用量视图 = "首次领取条目" 口径 (docs/billing-spec-20260910.md)
        today_prefix = time.strftime("%Y-%m-%d")
        claimed_month = int(conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
            "WHERE api_key=? AND tool='vibe_leads' AND ts LIKE ?",
            (key, month_prefix + "%")).fetchone()[0] or 0)
        claimed_today = int(conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
            "WHERE api_key=? AND tool='vibe_leads' AND ts LIKE ?",
            (key, today_prefix + "%")).fetchone()[0] or 0)
        # 2026-09-10 晚: 双钱包 + 结算币种 (超量按结算币种单价扣该币种钱包)
        settle = _settlement_currency(conn, key, row)
        cur = settle["currency"]
        wallet_usd = round(float(row[0] or 0.0), 6)
        wallet_cny = round(float(row[1] or 0.0), 6)
        from vibedollar_v2.pipeline.billing import over_price as _over_price
        return {"ok": True, "config_applied": (_cfg or None),
                "credit_usd": wallet_usd, "credit_cny": wallet_cny,
                "tier": tier,
                # 2026-09-12: 邮件提醒开关状态 (app 侧栏开关要用; 原只能靠
                # vibe_set_notify 写、读不到 → 用户看不到自己的状态)
                "notify_leads": int(row[4] or 0),
                "delivered_count": delivered, "delivered_month": quota_used,
                "max_results": limits["max_results"],
                "quota": {"scope": scope, "used": quota_used, "limit": q_limit},
                "quota_used": quota_used,
                # G8f (2026-09-19): 同一响应里**两套本月用量**口径不同, 原先只靠
                #   字段名区分 (quota.used 76 vs claim_quota.month_used 20 —— 实测报告
                #   原文), 读的人以为其中一个错了。加一句显式解释。
                "quota_note": (
                    "本响应有**两套**额度口径, 别混用: "
                    "quota{scope,used,limit} = 旧口径「本月已**交付**条数」"
                    "(delivered_log 行数; 保留作历史对照, **已不是计费口径**); "
                    "claim_quota{month_used,month_limit,...} = **现行计费口径**"
                    "「本月**首次领取**条目数」(usage_log.leads_used 之和, 超出按 "
                    "over_price_per_1k 从 settlement_currency 对应钱包扣)。"
                    "两个数字不同是正常的 —— 交付 ≠ 领取。"),
                "billing_model": "claimed_items_v2_wallets",
                "settlement_currency": cur,
                "settlement_currency_source": settle["source"],
                "wallets": {
                    "usd": {"balance": wallet_usd,
                            "over_price_per_1k": _over_price(tier, "usd")},
                    "cny": {"balance": wallet_cny,
                            "over_price_per_1k": _over_price(tier, "cny")},
                },
                "claim_quota": {
                    "month_used": claimed_month,
                    "month_limit": limits["claimed_quota"],
                    "currency": cur,
                    "over_price_per_1k": _over_price(tier, cur),
                    "overage_items": max(0, claimed_month - limits["claimed_quota"]),
                    "daily_used": claimed_today,
                    "daily_cap": limits["daily_delivery_cap"],
                    "wallet": _wallet_of(row, cur),
                    "wallet_usd": wallet_usd,   # 兼容旧字段 (美元钱包)
                    "policy": ("按首次领取条目计费; 重复查看/评分/导出不计费; "
                               "每日上限超出顺延次日 (不丢货); "
                               "超量从 settlement_currency 对应的钱包扣 "
                               "(可在账户页或用 vibe_set_currency 切换)"),
                },
                "fair_use": {
                    "ingest_cap_per_day": limits["daily_ingest_cap"],
                    "note": ("入库公平使用上限 (不计费): 我方为你的面拉取/匹配的日工作量上限, "
                             "超出顺延次日, 正常面远不会触及"),
                }}
    finally:
        conn.close()


@mcp.tool()
def vibe_set_currency(currency: str,
                      headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """【已合并 2026-10-19】改用 vibe_balance(set_currency=...)。

    结算币种现在是 vibe_balance 的一个可选参数 —— 传它就能改，不传就是纯查余额。
    两个钱包的余额与超量单价本来就在 balance 的返回里，所以合并后信息没有缺失。
    """
    return _moved("vibe_set_currency", "vibe_balance", {"set_currency": currency},
                  "传 '' 表示恢复自动派发")


@mcp.tool()
def vibe_set_notify(
    enabled: bool,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """邮件通知开关 (2026-08-20): 候选积压时是否发邮件提醒你领取。

    默认开启 (有候选会收到 "有 N 个新客户正在等你" 邮件)。
    enabled=false 停止此类邮件 (不影响其他邮件)。
    """
    key = _require_auth(headers)
    conn = _init_db()
    try:
        conn.execute("UPDATE api_keys SET notify_leads=? WHERE api_key=?",
                     (1 if enabled else 0, key))
        conn.commit()
        return {"ok": True, "notify_leads": enabled,
                "message": "候选积压邮件提醒已开启" if enabled else "候选积压邮件提醒已关闭"}
    finally:
        conn.close()


@mcp.tool()
def vibe_set_lang(lang: str,
                  subscription_id: int = 0,
                  headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """【已合并 2026-10-19】改用 vibe_balance(lang=..., subscription_id=...)。

    语言三级回落没变（product_subs.lang → api_keys.lang → 按产品描述自动判），
    subscription_id>0 只覆盖该订阅，0 是账号默认。
    """
    return _moved("vibe_set_lang", "vibe_balance",
                  {"lang": lang, "subscription_id": subscription_id},
                  "lang 取 'en' | 'zh' | ''（空=按产品描述自动判）")


@mcp.tool()
def vibe_mark_leads(
    lead_ids: list[int],
    outcome: str,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_leads(mark=[...])。

    outcome: valid / invalid / contacted。传 mark=[{"lead_id": 1, "outcome": "valid"}]。
    回执仍带触达阶段进度（已发/存活/被删/有人回/回复率 + 还剩多少没标）。
    """
    return _moved("vibe_mark_leads", "vibe_leads",
                  {"mark": [{"lead_id": i, "outcome": outcome} for i in (lead_ids or [])]})



def _mark_leads_impl(
    lead_ids: list[int],
    outcome: str,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """标记线索结果 (北极星"有效线索率"数据源)。

    outcome: valid (有效/行动) | invalid (无效) | contacted (已触达)

    2026-09-2x (owner: 结果回填要驱动得起来): 回执里附**触达阶段进度** ——
    objective 证据 (已发/存活/被删/有人回/回复率) + 还剩多少条没标 (todo.to_mark
    含 id 清单)。这样"标记结果"这一步也是被回执推着走的, 而不是等 agent 想起来。
    """
    key = _require_auth(headers)
    from vibedollar_v2.pipeline.metrics import mark_leads, resolve_delivered_id
    # 2026-09-2x: 参数叫 lead_ids, 但 SQL 是 WHERE delivered_log.id IN (...) —— 喂候选 id
    #   会**静默 updated=0** (看起来成功)。现在逐条解析 (两种 id 都认), 解析不到的显式报错。
    _raw = [int(x) for x in (lead_ids or []) if x]
    _resolved, _unresolved = [], []
    for _x in _raw:
        _did = resolve_delivered_id(key, _x)
        (_resolved if _did else _unresolved).append(_did or _x)
    if not _resolved:
        return _err("这些 id 都找不到交付行 (候选 id 与交付行 id 都试过了): %s"
                    % ",".join(str(x) for x in _unresolved[:5]),
                    "use delivered_id from vibe_delivered / progress.todo.to_mark")
    res = mark_leads(key, _resolved, outcome)
    if isinstance(res, dict) and _unresolved:
        res["unresolved_ids"] = _unresolved
        res["unresolved_note"] = ("这些 id 没解析到交付行, 已跳过; 解析成功的已处理 "
                                  "(%d 条)" % len(_resolved))
    if isinstance(res, dict):
        try:
            _conn = _init_db()
            try:
                # 按本次标记的条目所在订阅统计 (与 advice 同口径)
                _subs = []
                try:
                    _ids = [int(x) for x in (lead_ids or []) if x]
                    if _ids:
                        _subs = [int(r[0]) for r in _conn.execute(
                            "SELECT DISTINCT sub_id FROM delivered_log WHERE api_key=? "
                            "AND id IN (%s)" % ",".join("?" * len(_ids)),
                            tuple([key] + _ids)).fetchall() if r[0]]
                except Exception:  # noqa: BLE001
                    _subs = []
                res.update(_outreach_progress_fields(_conn, key, sub_ids=(_subs or None)))
            finally:
                _conn.close()
        except Exception:  # noqa: BLE001 — 进度块失败不影响标记本身
            pass
    return res


@mcp.tool()
def vibe_get_delivered(
    lead_id: int = 0,
    delivered_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_delivered(delivered_id=...) 或 vibe_delivered(lead_id=...)。

    传 id 就是单条详情（那两个 id 都认，delivered_id 优先）；不传 id 就是列表。
    回访率埋点没变：只有详情级调用记回访，翻页不记。
    """
    return _moved("vibe_get_delivered", "vibe_delivered",
                  {"lead_id": lead_id, "delivered_id": delivered_id})



def _delivered_detail(
    lead_id: int,
    delivered_id: int,
    headers: Mapping[str, str],
) -> dict:
    """单条已交付线索详情 (回访率埋点: 仅详情级调用记回访, 防翻页虚高)。

    2026-09-2x (干净 agent 实测 B4): 参数名历史遗留叫 lead_id, 内部却按**交付行 id**
      匹配 —— 把回执里的候选 id (7 位) 喂进来会报 lead not found, 而同一份回执里
      交付行 id (4 位) 与候选 id 混着出现, 极易喂错。现在两种 id 都认:
      · delivered_id (推荐 = delivered_log.id; 各回执里的 delivered_id);
      · lead_id (候选 id = lead_pool.id) —— 自动映射到它的交付行。
      回执补 has_draft / draft_len / draft_skip / outreach_state, 详情页也能核验草稿。
    """
    key = _require_auth_read(headers)
    from vibedollar_v2.pipeline.metrics import get_delivered_detail, resolve_delivered_id
    _any = int(delivered_id or lead_id or 0)
    if not _any:
        return _err("需要 id: 传 delivered_id (交付行 id, 推荐) 或 lead_id (候选 id)",
                    "pass delivered_id (preferred) or lead_id")
    did = resolve_delivered_id(key, _any)
    if not did:
        return _err("找不到这个 id 的交付行 (交付行 id 与候选 id 都试过了)",
                    "check the id belongs to this account; delivered_id comes from vibe_delivered")
    d = get_delivered_detail(key, did)
    if not d:
        return _err("lead not found or not yours", "check the delivered_id")
    d["delivered_id"] = did
    return {"ok": True, "data": d}


@mcp.tool()
def vibe_delivered(
    lead_id: int = 0,
    delivered_id: int = 0,
    limit: int = 50,
    offset: int = 0,
    subscription_id: int = 0,
    order: str = "new",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """已交付线索列表 (回访入口, 列表级不记回访防虚高)。

    subscription_id (可选): 只返回该订阅的已交付线索 (工作台按订阅展示 —
    2026-09-03 用户: 已交付区混入无关订阅记录); 0/缺省返回全部。

    ⚠️ 列表记录数组的键 (2026-09-2x — 同族工具键名不一致的**统一入口**):
      · `data.posts`     = **统一别名**, 与 `vibe_leads` 的记录数组**同名同义**
        (都是"线索/帖子记录数组") —— 新客户端只读这一个键就能同时覆盖两工具;
      · `data.delivered` = **历史键, 保留兼容**: 线上 `site/js/app.js:2768`
        读的就是它 (`(r.data && r.data.delivered) || []`), 改名 = 直接打断在跑的 app。
      两者是**同一个数组** (同一份数据, 不是两套), 逐条相同; 老代码用历史键不会坏,
      **新代码请统一用 `data.posts`**。
      同族另两个工具的历史键: `vibe_rejected` → `data.rejected`、
      `vibe_export_leads` → `data.leads` —— 它们带 `include_body` 时单条可达
      40k 字, **不**再复制一份键 (否则响应体直接翻倍); 键名写在各工具 docstring 里。
    """

    # 2026-10-19: 单条详情（原 vibe_get_delivered）并入 —— 传 id 就查单条，不传就是列表。
    #   两个 id 都认：delivered_id（交付行 id，推荐）优先，lead_id（候选 id）自动映射。
    if int(delivered_id or lead_id or 0):
        return _delivered_detail(lead_id, delivered_id, headers)

    key = _require_auth_read(headers)
    from vibedollar_v2.pipeline.metrics import list_delivered
    # order (2026-09-22): new = 新→旧 (默认, 与历史行为一致) / old = 旧→新。
    #   配合 limit/offset 才能把"100 条以外"的线索真正翻出来 (owner: Related tab
    #   永远只有那 100 条, 其他线索够不到)。非法值一律回落 new (不报错)。
    _d = list_delivered(
        key, limit, offset, sub_id=subscription_id if subscription_id > 0 else None,
        order=order)
    # 2026-09-2x: 统一列表键 posts (= vibe_leads 同款), 与历史键 delivered
    # 指向**同一个数组**; 上游 list_delivered 保持"历史键为真源"不动。
    _d["posts"] = _d.get("delivered") or []
    return {"ok": True, "data": _d}


# ── 订阅模式 (v2.2: product 监控订阅) ──────────────────
@mcp.tool()
def vibe_subscribe(
    product: str = "",
    action: str = "create",
    subscription_id: int = 0,
    enable_competitor_kw: bool = True,
    track_type: str = "outreach",
    update_sd: "dict | None" = None,
    update_sublist: "list | None" = None,
    sublist_mode: str = "replace",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """订阅一个产品监控 — 后台持续分析 Reddit, 线索自动积累, 随时 vibe_leads 秒回。

    用户只给 product (如 "lawn care scheduling app"), 系统自动完成分析。
    创建后立即开始, 之后每天持续运行。

    ⚠️ 2026-09-18 (P1): 订阅创建时**必定**缺"关键词词表 + sub 搜索面清单"
    (服务端零 LLM — 不代生成)。补齐之前管线每轮都在闸门处直接跳过, 该订阅
    **永远不会**产出候选。所以本工具返回里带 setup{kw_count, sub_list_count,
    config_missing, missing, missing_labels, next_steps} 与**下一步工具名**:
      ① vibe_keyword_add        补关键词词表
      ② vibe_sub_list_update    定 sub 搜索面清单
    缺任一步 = 永不出候选 (详见返回的 message 与 docs/core/03-product-billing.md)。

    enable_competitor_kw (可选, 默认 True):
      开启时包含竞品对比信号 (如 "X alternative" 类帖, 供参考);
      关闭时只给直接需求帖 (长尾痛点/求方案), 过滤竞品对比帖。

    消耗现有配额: vibe_leads 领取线索时计入月配额。
    """

    # 2026-10-19: 订阅域写操作合并（原 vibe_unsubscribe / vibe_sd_update /
    #   vibe_sub_list_update 三个工具）。**每个分支自己鉴权**，分发层不鉴权 ——
    #   否则内层再鉴一次就是双倍限流。
    _a = (action or "create").strip().lower()
    if _a == "cancel":
        return _unsubscribe_impl(subscription_id, headers=headers)
    if update_sd is not None:
        _sd = {k: v for k, v in (update_sd or {}).items()
               if k in ("supply_side", "demand_side", "core_friction", "demand_pain")}
        return _sd_update_impl(subscription_id, headers=headers, **_sd)
    if update_sublist is not None:
        return _sublist_update_impl(subscription_id, subs=list(update_sublist or []),
                                    mode=sublist_mode, note=note, headers=headers)
    if _a != "create":
        return _err("action 只能是 'create' 或 'cancel'，收到 %r" % action,
                    "pass action='create' (default) or 'cancel' (with subscription_id)")
    if not (product or "").strip():
        return _err("创建订阅需要 product",
                    "pass product='your product description'")

    key = _require_auth(headers)
    product = product.strip()
    # 2026-08-30 固化: 订阅描述强制完整 (词表聚焦前提 — 短描述=词表泛化
    # =素材质量崩 — 6 个订阅事故根因)。双标准 (中英): 中文 ≥20 字 或
    # 英文 ≥20 词 — "能清晰描述产品的长度"。所有入口统一拦截。
    if not product:
        return _err("product 描述为空", "provide a product description")
    import re as _re
    _cn = len(_re.findall(r"[\u4e00-\u9fff]", product))     # 中文字符数
    _words = len([w for w in product.split()
                  if any(c.isalnum() for c in w)])             # 有效英文词数
    if _cn < 20 and _words < 20:
        return _err(
            f"product 描述太短: 需要能清晰描述产品的完整描述 (中文 ≥20 字 "
            f"或英文 ≥20 词 — 当前 中文{_cn}字/英文{_words}词), 内容: 产品名 + "
            "一句话定位 + 目标用户, 可附官网 URL — 短描述会导致关键词泛化, "
            "候选相关性差",
            "provide a full product description: name + one-line positioning "
            "+ target users (Chinese ≥20 chars or English ≥20 words, "
            "optionally with website URL)")

    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'", (key,)).fetchone()
        if not row:
            return _err("invalid API key: 请检查 Authorization header 是否正确，或调用 vibe_recover_key 找回（验证码发送到注册邮箱）", "check the Authorization header or use vibe_recover_key to get a new key")
        tier = row[0]

        # 订阅数上限校验
        sub_limit = SUB_LIMITS.get(tier, 0)
        active_count = conn.execute(
            "SELECT COUNT(*) FROM product_subs WHERE api_key=? AND status='active'",
            (key,)).fetchone()[0]
        if active_count >= sub_limit:
            return _err(f"订阅数已达上限 ({active_count}/{sub_limit}), 请升级套餐", "upgrade your plan for more subscriptions")

        # 重复订阅检查 (同一 product 不允许重复)
        # 2026-08-28 (#138 事故): 只查 active 漏 cancelled 旧行 → 重复创建 →
        # R19 去重误删新 active 行。改为非 cancelled 均视为占用 (含 pending 等)。
        dup = conn.execute(
            "SELECT id FROM product_subs WHERE api_key=? AND product=? AND status != 'cancelled'",
            (key, product)).fetchone()
        if dup:
            return {**_err(f"已订阅此产品 (id={dup[0]})", "use the returned subscription_id to continue"), "subscription_id": dup[0]}

        # 创建订阅
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        # P0-1 (2026-08-25 Review 10): lastrowid → RETURNING id — _PgCursor
        # lastrowid 硬编码 0 (PG 下 sub_id 恒 0 → 订阅全链路废); SQLite 3.35+/PG 双兼容
        # #14 (2026-08-29): track_type 轨道绑定 (outreach/seo/hot_content)
        cur = conn.execute(
            "INSERT INTO product_subs (api_key, product, status, created_at, "
            "enable_competitor_kw, track_type, product_en, sd_json) "
            "VALUES (?,?,?,?,?,?,?,?) RETURNING id",
            (key, product, "active", now, 1 if enable_competitor_kw else 0,
             track_type if track_type in ("outreach", "seo", "hot_content")
             else "outreach",
             "", ""))  # product_en/sd_json 显式空 — 不依赖列默认值
            # (PG 迁移事故 f34470b: 默认值 = 字面 "''" — scorer-context-fix)
        row = cur.fetchone()
        sub_id = row[0] if row else cur.lastrowid
        # 2026-08-20 Review P0 修复: products 实体关联 (product_id=0 → 词表挂不上 → 0 候选)
        conn.execute(
            "INSERT OR IGNORE INTO products (name, created_at) VALUES (?,?)",
            (product, now))
        prow = conn.execute(
            "SELECT product_id FROM products WHERE name=?", (product,)).fetchone()
        if prow:
            conn.execute("UPDATE product_subs SET product_id=? WHERE id=?",
                         (prow[0], sub_id))
        # M2: 订阅即活跃
        conn.execute("UPDATE api_keys SET last_active_at=? WHERE api_key=?",
                     (now, key))
        conn.commit()
    finally:
        conn.close()

    # 立即触发后台搜索 (非阻塞) — V2→V3 切换 (2026-08-19): 走 V3 产品管线
    import threading
    from vibedollar_v2.pipeline import product_match

    def _v3_immediate(sid):
        try:
            from pipeline.config import Config
            from pathlib import Path
            env = {}
            _envp = Path(__file__).parent.parent / ".env"
            if _envp.exists():
                for line in _envp.read_text(encoding="utf-8").splitlines():
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        env[k.strip()] = v.strip()
            cfg = Config(deepseek_key=env.get("DEEPSEEK_API_KEY", ""),
                         prompt_dir=Path(__file__).parent.parent / "prompts")
            r = product_match.run_product_pipeline(sid, cfg)
            print(f"[v3-immediate] sub={sid} pooled={r.get('pooled')}")
            # 2026-09-10 (owner 批准并批): 订阅触发的立即运行原先只 print 不写 run_log
            # → 首拉大波在轮次日志里显示 pooled=0 (如 #371 的 8,695 条被误读为"没匹配到")。
            # 现按轮次同格式补写 pipeline_sub, 便于 ops_check/compare 观测。
            try:
                from vibedollar_v2.pipeline import run_log as _rl
                _rl.log("pipeline_sub", bool(r.get("ok", True)), product=f"sub{sid}",
                        detail=(f"kws={r.get('kws', 0)} matched={r.get('matched', 0)} "
                                f"scored={r.get('scored', 0)} pooled={r.get('pooled', 0)} "
                                f"trigger=subscribe"
                                # 2026-09-18 (P1): 冷启动闸门命中 → 带上真因,
                                # 否则"没词表"和"没 sub 清单"在日志里同形。
                                + (f" blocked={r['block_reason']}"
                                   if r.get("block_reason") else "")),
                        err=str(r.get("err", ""))[:200])
            except Exception:  # noqa: BLE001 — 日志失败不影响订阅返回
                pass
        except Exception as e:  # noqa: BLE001
            print(f"[v3-immediate] sub={sid} err={e}")
            try:
                from vibedollar_v2.pipeline import run_log as _rl
                _rl.log("pipeline_sub", False, product=f"sub{sid}",
                        detail="trigger=subscribe", err=str(e)[:200])
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_v3_immediate, args=(sub_id,), daemon=True).start()

    # 异步抓官网简介填 product_en (2026-08-27, product-description-fix-plan B1)
    # 不阻塞订阅返回; 失败降级留空 (C 存量回填/人工兜底)
    def _fetch_desc(sid: int, prod: str):
        try:
            # 2026-09-02 #601 P1-③: 并发信号量 ≤3 — 防多订阅叠加占池
            # (泄漏期 20 池 3 并发已危险 — 修复期更稳)
            if not _DESC_FETCH_SEM.acquire(timeout=1):
                print(f"[desc-fetch] sub={sid} 并发满 (≥3) 跳过 — 下次订阅再补")
                return
            try:
                from vibedollar_v2.pipeline.desc_fetch import fetch_and_save_desc
                ok = fetch_and_save_desc(sid, prod)
                print(f"[desc-fetch] sub={sid} {prod[:20]}: {'ok' if ok else 'skip/no-tagline'}")
            finally:
                _DESC_FETCH_SEM.release()
        except Exception as e:  # noqa: BLE001
            print(f"[desc-fetch] sub={sid} err={e}")

    threading.Thread(target=_fetch_desc, args=(sub_id, product), daemon=True).start()

    # ── 2026-09-18 (P1 冷启动静默空转 + 文案误导) ──────────────────────
    # 旧文案"订阅创建成功, 后台持续搜索 Reddit。首条候选通常 30 分钟~数小时
    # 内积累"是**误导**: 服务端零 LLM, 不会自己生成词表/sub 清单; 缺这两样
    # 时管线每轮在闸门处直接返回 — 新客户等的是一个**永远不会到来**的结果
    # (e2e-product-flow-report-20260918 §4 实测 >10 分钟 0 候选, 代码上永久 0)。
    # 现: 新订阅返回显式的 setup 状态 + 下一步工具名 (只提示, 不代生成)。
    from vibedollar_v2.pipeline import product_match as _pm
    _st = _pm.setup_state(sub_id)
    _msg = ("订阅创建成功 (id=%d)。" % sub_id)
    if _st.get("config_missing"):
        _msg += ("⚠️ 现在还不会产出候选 —— " + _pm.config_missing_message(_st))
    else:
        _msg += ("后台持续搜索 Reddit, 首条候选通常 30 分钟~数小时内积累"
                 "(冷门领域可能更久) —— 就绪后用 vibe_leads 领取。")
    return {
        "ok": True,
        "subscription_id": sub_id,
        "product": product,
        "setup": _st,
        "next_steps": _st.get("next_steps") or [],
        # G7 (2026-09-19): 三套状态词表的唯一映射表 (单源 = product_match.STATE_LEGEND)。
        # 订阅是冷启动的入口, 客户最先在这里遇到 setup/source_status/gap_reason ——
        # 放在这里最省一次困惑。
        "state_legend": _pm.STATE_LEGEND,
        "message": _msg,
    }


def _mk_pending_item(r) -> dict:
    """待评分条目 → 响应字典。

    2026-09-12 抽出 (原先内联在 vibe_leads 的闸门找回通道里): peek 只读清单
    要用同一份字段, 抽出来防两处漂移。前 12 列 = 既有两处 SELECT 的固定顺序;
    peek 分支多带 claimed_by / sent_at (第 13/14 列)。
    """
    (lid, url, title, body, subreddit, score, reason, intent,
     created, kw, comment_id, kw_type) = r[:12]
    _pid = ""
    try:
        if url and "/comments/" in url:
            _pid = url.split("/comments/")[1].split("/")[0]
    except Exception:  # noqa: BLE001
        _pid = ""
    _sc = pre_score(score)
    out = {
        "id": lid, "title": title or "", "url": url or "",
        "post_id": _pid, "body": (body or "")[:40000],
        "subreddit": subreddit or "",
        # G5 (2026-09-19): 库里 score=0 是**"还没预评分"的哨兵值**, 不是"评了 0 分"
        #   —— 直接回 0 会让调用方(和它的人类)以为系统给过分。统一归一成 null,
        #   再用 prescored 布尔字段显式回答"这条到底有没有预评分"。
        "score": _sc, "prescored": _sc is not None,
        "reason": reason, "intent": {"level": intent},
        "found_at": created, "kw": kw,
        # 2026-09-09: is_comment 以 kw_type='comment' 为准 — 帖行
        # comment_id 曾因列默认污染成非空字面 (''''::text) 误判
        "is_comment": (kw_type == "comment"),
        "comment_id": (comment_id or "") if kw_type == "comment" else "",
        "kw_type": kw_type or "tail",
    }
    if len(r) > 12:
        out["claimed_by"] = r[12] or "agent"
        out["sent_at"] = r[13] or ""
    return out


def pre_score(v):
    """预评分归一 (G5, 2026-09-19): 0 / NULL / 空串 = **未预评分** → None; >0 → int。

    lead_pool.score 的 0 是"服务端没有预评分"的哨兵 (FTS 只做匹配不做打分,
    扣分只在关键词降权里发生)。响应里回 0 会让 `score_note` 声称的"含系统预评分"
    看起来成立 —— 实测 5197 条 new 候选 score 全 0 / intent 全 unknown。
    """
    try:
        n = int(v)
    except Exception:  # noqa: BLE001
        return None
    return n if n > 0 else None


def clean_ts(v):
    """时间戳列净化 (G8b, 2026-09-19): PG 迁移期的 **两个单引号字面量** → None。

    product_keywords.last_observed 的**列默认值**被写成 (chr(39) || chr(39))
    (= 2 字符的 \'\'), 实测 12492 行里 **4641 行**存的正是这个字面量, 而
    `r[8] or ""` 对它为真 → 响应里原样回 "\'\'" (客户端读到一个"坏掉的时间戳",
    既非空也非 null)。同类污染此前在 lead_pool.body / comment_id 上出现过
    (\'\'\'\'::text)。这里在**读面**统一归一, 数据面由
    scripts/repair_pg_quote_literals.py 走合并腿修 (不手工 UPDATE)。
    """
    s = "" if v is None else str(v).strip()
    if not s or s.strip("'") == "" or s in ("null", "NULL", "None"):
        return None
    return s


def pending_counts(conn, sub_id: int, key: str) -> dict:
    """本订阅"已领取未判定"的全量计数 (G8d, 2026-09-19)。

    原先 pending_count 只在 peek / locked 两个分支出现, 其余分支**没有这个字段**
    —— 客户端读到的 undefined/null 与 0 混用 (实测报告 G8d: "有时 null 有时 int")。
    现在所有分支都带, 恒为 int (空 = 0); 顺带拆出 agent/web 两端供闸门排障
    (闸门只数 agent (上限由 lead_release.pending_lock() 给) —— 见 vibe_leads 的 §13 注释)。
    一次 GROUP BY 同时供 pending_n / web_pending 使用 (不额外加查询)。
    """
    try:
        rows = conn.execute(
            # 2026-09-24 (养号归一化深度 2): 养号帖**不进**"已领取未判定"闸门 —— 它没有判定这回事
            #   (没有 verdict/评分), 计进闸门只会把养号领取自己卡死。
            "SELECT COALESCE(claimed_by,'agent'), COUNT(*) FROM lead_pool "
            "WHERE sub_id=? AND api_key=? AND status='sent' "
            "AND COALESCE(track_type,'outreach') <> 'warmup' "
            "AND " + NONDELIVERABLE_FILTER + " GROUP BY 1",
            (sub_id, key)).fetchall()
    except Exception:  # noqa: BLE001 — 计数失败降级为 0, 不阻塞领取
        return {"pending_count": 0, "pending_count_agent": 0, "pending_count_web": 0}
    n_agent = n_web = 0
    for who, n in rows:
        if str(who or "agent") == "web":
            n_web += int(n or 0)
        else:
            n_agent += int(n or 0)
    return {"pending_count": n_agent + n_web,
            "pending_count_agent": n_agent, "pending_count_web": n_web}


def _lang_fields(conn, sub_id: int) -> dict:
    """目标语言 (订阅级 -> 账号级 -> 自动判) —— 挂在 agent 会读的响应里。

    2026-09-2x (owner: "agent 端应该配置默认语言, 以防语言漂移"): 之前 agent 写供需四段/
    判定草稿时**没有权威语言**, 只能凭感觉 -> 同账号里 400 中文、375 英文 (实测)。
    现在服务端每次都回带 lang + lang_source, agent 照着写即可; vibe_set_lang 可改。
    """
    try:
        from vibedollar_v2.pipeline import product_match as _pm
        return _pm.resolve_lang(conn, sub_id)
    except Exception:  # noqa: BLE001 — 判语言失败不该影响主流程
        return {}


def _sd_gap_fields(conn, sub_id: int) -> dict:
    """供需四段 (判定口径) 缺失时给 agent 的提示字段 —— 与 setup_state **同一真源**。

    2026-09-2x (owner: 理顺 agent<->app 协作): 2026-09-05 后端去 LLM 后 sd_json
    **不再自动生成**, 只有 vibe_sd_update (app 手填 / agent 生成后回传) 能补; 而它是
    **判定口径** (product_match/batch_score 的评分上下文) —— 空着 = 评分缺产品定位。
    之前两端都没提示: app 只显示四个空框, agent 侧 setup 也不查这一项。
    只在**缺失**时返回 (补齐后键就消失, 不制造长期噪音); 提示失败绝不影响领取。
    """
    try:
        from vibedollar_v2.pipeline import product_match as _pm
        st = _pm.setup_state(sub_id, conn)
        if st.get("sd_missing"):
            return {"sd_missing": True,
                    "recommended_steps": st.get("recommended_steps") or [_pm.SD_STEP],
                    "sd_note": _pm.sd_missing_message()}
    except Exception:  # noqa: BLE001 — 提示失败绝不影响领取
        pass
    return {}


def _claim_limits(conn, key: str, sub_ids=None) -> dict:
    """可领四要素 + 额度/闸门回显 —— 与 vibe_leads / billing.plan_claim 同源。

    2026-09-2x (owner: "回执里驱动下一步的字段, 要包含现阶段的完成程度"):
      "还能领多少"从来不是单一原因, 而是四项取最小 —— 池里可立即领的 (new) /
      今日上限剩余 / 月额度剩余(+钱包买得起的超额) / 未判定闸门剩余。
      只回一个数, agent 会把"闸门满"误读成"没货" (C-3 文案误导的先例)。
    """
    out: dict = {"pool_available": 0, "daily_left": 0, "quota_left": 0,
                 "gate_left": 0, "gate_limit": 0, "affordable_over": 0,
                 "currency": "usd", "wallet": 0.0, "tier": "free",
                 "to_score": 0, "to_score_web": 0}
    try:
        row = conn.execute(
            "SELECT credit_usd, credit_cny, billing_currency, tier FROM api_keys "
            "WHERE api_key=?", (key,)).fetchone()
        if not row:
            return out
        tier = str(row[3] or "free")
        lim = TIER_LIMITS.get(tier, TIER_LIMITS["free"])
        settle = _settlement_currency(conn, key, row)
        cur = settle["currency"]
        wallet = _wallet_of(row, cur)
        today_p = time.strftime("%Y-%m-%d")
        month_p = time.strftime("%Y-%m")
        month_claimed = int(conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
            "WHERE api_key=? AND tool='vibe_leads' AND ts LIKE ?",
            (key, month_p + "%")).fetchone()[0] or 0)
        today_claimed = int(conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
            "WHERE api_key=? AND tool='vibe_leads' AND ts LIKE ?",
            (key, today_p + "%")).fetchone()[0] or 0)
        # 池: 只算 vibe_leads 真能立刻领的 new (不可交付行已被 sub_pool_stats 剔除)
        _pool = sub_pool_stats(conn, key)
        ids = [int(s) for s in (sub_ids if sub_ids is not None else list(_pool.keys()))]
        pool_new = sum(int((_pool.get(i) or {}).get("new", 0) or 0) for i in ids)
        # 未判定 (闸门口径) = status='sent' 且按 claimed_by 分端 (与 pending_counts 同源)
        _rows = conn.execute(
            "SELECT sub_id, COALESCE(claimed_by,'agent'), COUNT(*) FROM lead_pool "
            "WHERE api_key=? AND status='sent' AND " + NONDELIVERABLE_FILTER +
            " GROUP BY 1,2", (key,)).fetchall()
        n_agent = sum(int(n or 0) for _s, who, n in _rows
                      if str(who or "agent") != "web")
        n_web = sum(int(n or 0) for _s, who, n in _rows if str(who or "agent") == "web")
        # 逐订阅摊开 (to_score 是账号口径, 清单却是逐订阅的 —— 见 stage_progress 注释)
        by_sub: dict = {}
        for _s, who, n in _rows:
            if str(who or "agent") != "web":
                by_sub[int(_s or 0)] = by_sub.get(int(_s or 0), 0) + int(n or 0)
        gate = _lr.unjudged_gate(n_agent)
        price_mills = float(over_price(tier, cur) or 0.0)
        affordable = (int(round(wallet * 1000.0) // price_mills)
                      if price_mills > 0 else 0)
        out.update({
            "pool_available": pool_new,
            "daily_left": max(0, int(lim["daily_delivery_cap"]) - today_claimed),
            "quota_left": max(0, int(lim["claimed_quota"]) - month_claimed),
            "gate_left": int(gate["remaining"]),
            "gate_limit": int(gate["limit"]),
            "affordable_over": affordable,
            "currency": cur, "wallet": wallet, "tier": tier,
            "to_score": n_agent, "to_score_web": n_web,
            "to_score_by_sub": by_sub,
            "month_claimed": month_claimed, "today_claimed": today_claimed,
        })
    except Exception:  # noqa: BLE001 — 进度块失败绝不影响主流程
        pass
    return out


def _supply_noise(conn, key: str, sub_ids=None, *, batch_n: int = 0,
                  batch_irrelevant_rate=None) -> dict:
    """词 / sub 的噪声账 (判过多少条 / 多少无关) —— 供给侧回灌门的证据。

    2026-09-2x (owner: "评分结果没有回灌到词表/sub优化吗?"): 判定**已经**回灌
    (scoring_feedback + lead_pool.status + 词级计数), 但回灌 ≠ 自动动作 ——
    服务端零决策, 停词/移 sub 要 agent 动手。这里只把证据摊出来, 由
    stage_progress.supply_check 决定是否让 next 先去修供给侧。
    """
    try:
        from vibedollar_v2.pipeline import stage_progress as _sp
        scope, args = "", [key]
        ids = [int(s) for s in (sub_ids or []) if s]
        if ids:
            scope = " AND sub_id IN (%s)" % ",".join("?" * len(ids))
            args = args + ids
        base = ("SELECT %s AS k, COUNT(*) AS pooled, "
                "SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END) AS delivered, "
                "SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) AS rejected, "
                "SUM(CASE WHEN status='new' THEN 1 ELSE 0 END) AS unclaimed "
                "FROM lead_pool WHERE api_key=?" + scope + " AND " + NONDELIVERABLE_FILTER +
                " GROUP BY 1")
        def _rows(col, field):
            out = []
            for r in conn.execute(base % col, tuple(args)).fetchall():
                out.append({field: r[0], "pooled": r[1], "delivered": r[2],
                            "rejected": r[3], "unclaimed": r[4]})
            return out
        kws = _rows("kw", "kw")
        subs = _rows("subreddit", "sub")
        # 2026-09-2x (实测): 只报**现在还能动手**的项 —— 已经停掉的词、已移出清单的
        #   sub 不再提示 (否则回执一直让你去停一个早就停了的词: "history 不是待办")。
        _scope_subs = ids or [r[0] for r in conn.execute(
            "SELECT id FROM product_subs WHERE api_key=?", (key,)).fetchall() if r[0]]
        _ph = ",".join("?" * len(_scope_subs)) or "NULL"
        _active_kw = {str(r[0] or "").lower() for r in conn.execute(
            "SELECT kw FROM product_keywords WHERE status<>'removed' AND product_id IN "
            "(SELECT product_id FROM product_subs WHERE id IN (%s))" % _ph,
            tuple(_scope_subs)).fetchall() if r[0]}
        _in_scope = {str(r[0] or "").lower() for r in conn.execute(
            "SELECT sub FROM product_sub_list WHERE sub_id IN (%s)" % _ph,
            tuple(_scope_subs)).fetchall() if r[0]}
        kws = [x for x in kws if str(x.get("kw") or "").lower() in _active_kw]
        subs = [x for x in subs if str(x.get("sub") or "").lower() in _in_scope]
        unclaimed_noise = sum(int(x.get("unclaimed") or 0) for x in
                              _sp._noise_rows(kws, "kw") + _sp._noise_rows(subs, "sub"))
        sc = _sp.supply_check(noise_kw=kws, noise_subs=subs, batch_n=batch_n,
                              batch_irrelevant_rate=batch_irrelevant_rate,
                              unclaimed_noise=unclaimed_noise)
        # 2026-09-2x (干净 agent C3): 不是评分调用时 batch={n:0,rate:null} 会被当成
        #   "本批没回灌" —— 只在真有一次评分时回这个字段。
        if not batch_n:
            sc.pop("batch", None)
        sc["stats"] = _supply_stats(conn, key, sub_ids)
        return sc
    except Exception:  # noqa: BLE001 — 供给账失败绝不影响主流程
        return {}


def _supply_stats(conn, key: str, sub_ids=None, *, limit: int = 10) -> dict:
    """每个 sub / 每个词的**交付率** + sub 清单管理历史 —— 给 agent 看, agent 决定。

    2026-09-2x (owner): "交付率、sub管理历史这些要给 agent 看, agent 来决定"。
      · 不再由服务端按阈值替 agent 决定取舍 —— 摊开入池/交付/拒绝/交付率、是否仍在
        清单、何时加入、最近一次清单变更 (sub_change_log 流水);
      · low_yield 只是**同一份数据的另一种排法** (判过 >=5 且交付率 <20%), 不是门。
    """
    from vibedollar_v2.pipeline import stage_progress as _sp  # 2026-09-21: 本函数用 pair_stats,
    #   _sp 原来只在别的函数里局部 import —— 漏了这里会 NameError, 而下面的 except 会**静默**
    #   把整个 stats 块吞成空 dict: 实测 peek 回执 stats keys=[] 而没有任何报错。
    try:
        ids = [int(s) for s in (sub_ids or []) if s]
        if not ids:
            ids = [r[0] for r in conn.execute(
                "SELECT id FROM product_subs WHERE api_key=?", (key,)).fetchall() if r[0]]
        if not ids:
            return {"note": "本账号还没有订阅 —— 不是「没有数据」"}
        ph = ",".join("?" * len(ids))
        _sel = ("SELECT %s AS k, COUNT(*), "
                "SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN status='new' THEN 1 ELSE 0 END) "
                "FROM lead_pool WHERE api_key=? AND sub_id IN (" + ph + ") "
                "AND " + NONDELIVERABLE_FILTER + " GROUP BY 1")

        def _rate(d, rj):
            j = d + rj
            return (round(d / j, 3) if j else None)

        def _collect(col):
            out = []
            for r in conn.execute(_sel % col, tuple([key] + ids)).fetchall():
                d, rj = int(r[2] or 0), int(r[3] or 0)
                out.append({"name": r[0], "pooled": int(r[1] or 0), "delivered": d,
                            "rejected": rj, "judged": d + rj,
                            "delivered_rate": _rate(d, rj),
                            "unclaimed": int(r[4] or 0)})
            out.sort(key=lambda x: (-x["pooled"], str(x["name"])))
            return out
        subs = _collect("subreddit")
        kws = _collect("kw")
        # 2026-09-21: (词 x sub) 网格 —— 词表和清单各自都是"平"的, 谁也表达不了
        #   "W 在 A 里是好词、在 B 里是垃圾"。实测同一个词能在一个 sub 95%、另一个 0%
        #   (closed testing 95% / b2bmarketing 13%), 低精度因此被误读成"sub 不行"。
        #   这里只做**确定性聚合 + 摆证据** (见 _sp.pair_stats), 服务端不设门、不自动排除。
        _pair_rows = conn.execute(
            "SELECT kw, subreddit, COUNT(*), "
            "SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN status='new' THEN 1 ELSE 0 END) "
            "FROM lead_pool WHERE api_key=? AND sub_id IN (" + ph + ") "
            "AND " + NONDELIVERABLE_FILTER + " GROUP BY 1, 2",
            tuple([key] + ids)).fetchall()
        _in_list = {str(r[0] or "").lower(): (r[1], r[2]) for r in conn.execute(
            "SELECT sub, added_at, source FROM product_sub_list WHERE sub_id IN (" + ph + ")",
            tuple(ids)).fetchall()}
        _kwmeta = {str(r[0] or "").lower(): (r[1], r[2]) for r in conn.execute(
            "SELECT kw, status, source FROM product_keywords WHERE product_id IN "
            "(SELECT product_id FROM product_subs WHERE id IN (" + ph + "))",
            tuple(ids)).fetchall()}
        for x in subs:
            m = _in_list.get(str(x["name"] or "").lower())
            x["in_list"] = bool(m)
            x["list_added_at"] = (m[0] if m else "")
            x["list_source"] = (m[1] if m else "")
        for x in kws:
            m = _kwmeta.get(str(x["name"] or "").lower())
            x["status"] = (m[0] if m else "not_in_list")
            x["source"] = (m[1] if m else "")
        hist = [{"ts": r[0], "sub": r[1], "action": r[2], "via": r[3], "note": r[4]}
                for r in conn.execute(
                    "SELECT ts, sub, action, via, note FROM sub_change_log "
                    "WHERE sub_id IN (" + ph + ") ORDER BY id DESC LIMIT 10",
                    tuple(ids)).fetchall()]
        low_subs = [x["name"] for x in subs
                    if x["judged"] >= 5 and (x["delivered_rate"] or 0) < 0.2]
        low_kw = [x["name"] for x in kws
                  if x["judged"] >= 5 and (x["delivered_rate"] or 0) < 0.2]
        pairs = _sp.pair_stats(_pair_rows, kws, subs, limit=limit)
        # 2026-09-21: 标记该格所在的 sub 是否**还在清单里** —— 不在清单的格子只是历史账
        #   (sub 已移出, 不会被再捞), 别让它混在可行动的格子里误导判断。
        for _p in pairs:
            _p["in_list"] = str(_p.get("sub") or "").lower() in _in_list
        low_pairs = ["%s × %s" % (p["kw"], p["sub"]) for p in pairs
                     if (p["delivered_rate"] or 0) < 0.2]
        return {"subs": subs[:limit], "kw": kws[:limit], "pairs": pairs, "sub_history": hist,
                "low_yield": {"subs": low_subs[:limit], "kw": low_kw[:limit],
                              "pairs": low_pairs[:limit],
                              "rule": "判过 >=5 且交付率 <20% —— 同一份数据的另一种排法, "
                                      "收不收由你决定 (服务端不设门)"},
                "note": ("交付率 = delivered / (delivered+rejected) —— 只统计你判过的; "
                         "sub_history 是 add/remove/replace 流水 (谁/何时/为什么); "
                         "**pairs = (词 x sub) 网格**: 同一个词能在一个 sub 95%、在另一个 sub 0%, "
                         "所以低精度要先看是哪一层的问题 —— 每格带 kw_rate_elsewhere / "
                         "sub_rate_other_kw (扣掉本格后的「别处」交付率) 与 hint "
                         "(配对问题 = 词与 sub 各自在别处都不错, 只有这个组合差; 词面问题; sub 问题)。"
                         "hint 是**确定性分类, 只是提示**: 服务端不据此停词/移 sub/排除任何格 —— "
                         "要排除某个 (词, sub) 组合由你声明; 也可以先试**更窄的词形**"
                         "(如 closed testing → closed testing testers)")}
    except Exception as _se:  # noqa: BLE001 — 统计失败不影响主流程, 但**必须可见**
        # 2026-09-21 事故: 这里原来是「静默返回空 dict」—— 一个 NameError 让整个 stats 块消失,
        #   回执看不出任何异常 (agent 会以为「没有数据」)。静默降级 = 教人忽略红灯。
        return {"_error": str(_se)[:160],
                "note": "统计失败 (这是错误, 不是「没有数据」) —— 见服务端日志"}


def _outreach_counts(conn, key: str, sub_ids=None) -> dict:
    """触达阶段的欠账 + **客观结果证据** (2026-09-2x owner: 结果回填要能驱动)。

    2026-09-2x 修复 (355 实测): 原来这一段是**账号口径** —— 在 sub 355 上做触达, 回执却说
      "还差草稿 122"(其中只有 46 是本订阅) 并把**别的订阅的 delivered_id** 塞进 next.args。
      同一类错误此前在 intake 的 to_score 上出现过 (已用 to_score_by_sub 修)。
      现在: sub_ids 给了就**按订阅**统计; 没给 (账号口径) 时额外回 `by_sub` 把欠账摊到订阅,
      并回 `scope` 标明口径 —— 让 agent 一眼看出"这是哪个订阅的账"。

    欠账: 交付总数 / 有草稿 / 待写草稿(含被否决) / 待标结果 (+ id 清单)。
      · drafts_missing = 空草稿条数 (口径不动);
      · drafts_open    = 空草稿且**未被判定否决** (draft_skip 为空) —— 这才是"该写"的;
      · vetoed_n       = draft_skip 非空 (verdict=dont_reply, 如 karma 不够) —— 它们
        永远不会有草稿, 不能用来卡住流程。
    证据: 已发出 / 存活 / 被删 / 自删 / **有人回** + 回复率 + 最近复查时间。
      (数据来自 pipeline/outreach_monitor.py 的监控腿; 有人回 = 强有效信号, 但
       有效/成交仍由 agent/人来判 —— 服务端只给证据。)
    """
    empty = {"delivered_total": 0, "drafts_written": 0, "drafts_missing": 0,
             "drafts_open": 0, "vetoed_n": 0, "unmarked_n": 0, "next_delivered_id": 0,
             "to_mark_ids": [], "to_mark_lead_ids": [], "sent_n": 0, "declared_n": 0,
             "alive_n": 0, "removed_n": 0,
             "self_deleted_n": 0, "replied_n": 0, "replied_ids": [],
             "reply_rate": None, "last_checked_at": None,
             "scope": ("subscription " + ",".join(str(i) for i in sub_ids))
             if sub_ids else "account", "by_sub": []}
    ids = [int(s) for s in (sub_ids or []) if s]
    _scope_sql, _scope_args = "", [key]
    if ids:
        _scope_sql = " AND sub_id IN (%s)" % ",".join("?" * len(ids))
        _scope_args = [key] + ids
    _sc = ("subscription " + ",".join(str(i) for i in ids)) if ids else "account"
    try:
        row = conn.execute(
            "SELECT COUNT(*), "
            "SUM(CASE WHEN COALESCE(outreach_draft,'') <> '' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outcome IS NULL OR outcome='' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN COALESCE(outreach_comment_id,'') <> '' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outreach_state='alive' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outreach_state='removed' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outreach_state='self_deleted' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN COALESCE(outreach_replies_n,0) > 0 THEN 1 ELSE 0 END), "
            "MAX(outreach_checked_at), "
            "SUM(CASE WHEN COALESCE(outreach_draft,'')='' "
            "AND COALESCE(draft_skip,'')<>'' THEN 1 ELSE 0 END), "
            # 2026-09-23 (§3.14): 已声明未确认 (复制草稿 = 声明) —— 供 agent 知道
            #   哪些在"待确认", 但**不算** sent_n (sent_n 只认评论证据)。
            "SUM(CASE WHEN outreach_declared_at IS NOT NULL "
            "  AND COALESCE(outreach_comment_id,'')='' THEN 1 ELSE 0 END) "
            "FROM delivered_log WHERE api_key=?" + _scope_sql, tuple(_scope_args)).fetchone()
        total, written, unmarked = int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)
        sent, alive = int(row[3] or 0), int(row[4] or 0)
        removed, selfdel = int(row[5] or 0), int(row[6] or 0)
        replied, vetoed = int(row[7] or 0), int(row[9] or 0)
        declared_n = int(row[10] or 0)
        drafts_missing = max(0, total - written)
        nxt = conn.execute(
            "SELECT MIN(id) FROM delivered_log WHERE api_key=? "
            "AND COALESCE(outreach_draft,'') = '' AND COALESCE(draft_skip,'') = ''"
            + _scope_sql, tuple(_scope_args)).fetchone()[0]
        to_mark = [int(r[0]) for r in conn.execute(
            "SELECT id FROM delivered_log WHERE api_key=? "
            "AND (outcome IS NULL OR outcome='')" + _scope_sql
            + " ORDER BY id LIMIT 20", tuple(_scope_args)).fetchall() if r[0]]
        replied_ids = [int(r[0]) for r in conn.execute(
            "SELECT id FROM delivered_log WHERE api_key=? "
            "AND COALESCE(outreach_replies_n,0) > 0" + _scope_sql
            + " ORDER BY outreach_replies_n DESC, id LIMIT 10",
            tuple(_scope_args)).fetchall() if r[0]]
        # 2026-09-2x (干净 agent 实测 C1): vibe_outreach_sent 要的是**候选 id**
        #   (lead_pool.id, 7 位), 而这里原来把交付行 id (4 位) 当参数给了它 —— 照 note
        #   执行必错。现在把未标记的交付行映射回候选 id (走 url_hash)。
        to_mark_lead: list = []
        try:
            _pairs = conn.execute(
                "SELECT id, COALESCE(url_hash, '') FROM delivered_log WHERE api_key=? "
                "AND (outcome IS NULL OR outcome='')" + _scope_sql
                + " ORDER BY id LIMIT 20", tuple(_scope_args)).fetchall()
            _hashes = [str(r[1]) for r in _pairs if r[1]]
            _map = {}
            if _hashes:
                _ph = ",".join("?" * len(_hashes))
                for _lp in conn.execute(
                        "SELECT id, url_hash FROM lead_pool WHERE api_key=? "
                        "AND url_hash IN (%s)" % _ph,
                        tuple([key] + _hashes)).fetchall():
                    _map.setdefault(str(_lp[1]), int(_lp[0]))
            to_mark_lead = [_map.get(str(r[1])) for r in _pairs if r[1] in _map]
        except Exception:  # noqa: BLE001 — 映射失败不影响主流程 (退回只给交付行 id)
            to_mark_lead = []
        # 账号口径时把欠账摊到订阅 (哪个订阅欠多少草稿/多少没标) —— 与 to_score_by_sub 同款
        by_sub = []
        if not ids:
            for r in conn.execute(
                    "SELECT sub_id, COUNT(*), "
                    "SUM(CASE WHEN COALESCE(outreach_draft,'')='' THEN 1 ELSE 0 END), "
                    "SUM(CASE WHEN outcome IS NULL OR outcome='' THEN 1 ELSE 0 END) "
                    "FROM delivered_log WHERE api_key=? GROUP BY 1 ORDER BY 4 DESC, 1",
                    (key,)).fetchall():
                by_sub.append({"sub_id": int(r[0] or 0), "delivered": int(r[1] or 0),
                               "drafts_missing": int(r[2] or 0), "unmarked": int(r[3] or 0)})
        return {"delivered_total": total, "drafts_written": written,
                "drafts_missing": drafts_missing,
                "drafts_open": max(0, drafts_missing - vetoed), "vetoed_n": vetoed,
                "unmarked_n": unmarked, "next_delivered_id": int(nxt or 0),
                "to_mark_ids": to_mark, "to_mark_lead_ids": to_mark_lead,
                "sent_n": sent, "declared_n": declared_n, "alive_n": alive,
                "removed_n": removed, "self_deleted_n": selfdel, "replied_n": replied,
                "replied_ids": replied_ids,
                "reply_rate": (round(replied / sent, 3) if sent else None),
                "last_checked_at": (str(row[8]) if row[8] else None),
                "scope": _sc, "by_sub": by_sub[:10]}
    except Exception:  # noqa: BLE001
        return dict(empty)


def _filter_kwargs(fn, kw: dict) -> tuple:
    """只把 builder 认识的键传进去; 多余的**显式报出来** (不静默丢)。

    2026-09-2x 实测踩坑: _outreach_counts 新增 self_deleted_n, 而 builder 没这个
    参数 -> TypeError 被 except 吞掉 -> 回执里 progress **整块消失**(没人发现)。
    所以既过滤又暴露: 多余键进 progress_ignored, 异常进 progress_error。
    """
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except Exception:  # noqa: BLE001
        return dict(kw), []
    ok = {k: v for k, v in kw.items() if k in params}
    return ok, sorted(set(kw) - set(ok))


def _term_variants(t: str) -> list:
    """粗糙英文词干 (够用即可, 不引依赖): building->build, customers->customer。

    2026-09-21 实测: sub 名常把词**连写/截短** (r/buildinpublic = buildin + public),
    精确子串匹配会让它连搜索面都进不来 —— 用领域词永远搜不到这个 sub 本身。
    """
    out = [t]
    for suf in ("ings", "ing", "ers", "er", "ies", "es", "s"):
        if t.endswith(suf) and len(t) - len(suf) >= 3:
            base = t[: -len(suf)]
            out.append(base)
            if suf == "ies":
                out.append(base[:-1] + "y")
            break
    return out


def _rules_of(rules_json) -> tuple:
    """`rules_json.raw` -> (rules[{short_name,description,priority}], available, missing)。

    2026-09-21 (owner: 我说的 rules 是**原文**字段, 不是结构化的 rules_json —— 例如
    r/buildinpublic 的 Stay on Topic: "All posts should be related to building in
    public ... Off-topic content will be removed" —— sub 的定位其实清楚地写在 rules 里):
      原文在 `rules_json.raw[]` (版主写的那句), `structured` 只是衍生 (gates/bans/by);
      实测 structured 的分析源是 public_description (119,367) 而**从没用过 raw** ——
      所以定位判据必须给原文。
    missing=True = 问过 rules API 但 Reddit 侧没有公开规则 (`raw: []`) —— 必须与
      "这个 sub 没限制" 区分开, 否则 agent 会当成绿灯。
    """
    try:
        j = rules_json
        if not isinstance(j, dict):
            j = json.loads(rules_json or "{}")
        if not isinstance(j, dict):
            return [], False, True
    except Exception:  # noqa: BLE001
        return [], False, True
    raw, missing = j.get("raw"), bool(j.get("missing"))
    out: list = []
    for it in (raw if isinstance(raw, list) else []):
        if not isinstance(it, dict):
            continue
        desc = str(it.get("description") or "").strip()
        name = str(it.get("short_name") or "").strip()
        if not (desc or name):
            continue
        try:
            pri = int(it.get("priority") or 0)
        except Exception:  # noqa: BLE001
            pri = 0
        out.append({"short_name": name, "description": desc[:600], "priority": pri})
    out.sort(key=lambda x: x["priority"])
    return out, bool(out), (bool(missing) and not out)


def _face_anchor_hint(conn, sub_ids) -> dict:
    """空搜索面 -> 把**定位原料**原样交给 agent (服务端零 LLM, 不抽词、不判断)。

    owner 2026-09-21: 「它就不应该存在 —— 要不就是 agent 去做, 要不就是纯手动选择 sub。」
    所以这里**不做任何抽词**: 只把 sd_json 的两段原文与各自来源搬运过去 ——
      · demand_side (目标人群画像) = **sub 锚点词**的来源 (行业/人群/兴趣/话题)
      · demand_pain (第一人称痛点) = **帖子/评论搜索词**的来源 (作者会说什么话)
    提什么词、提哪几个, 是 agent 的活 (或客户自己挑 sub)。服务端只当搬运工。

    历史: 曾用 sub_discovery._extract_terms 机械抽前 3 个词当 hint_query —— 那是错的:
    ① 它是 2026-09-03 B3 遗留的粗分词器, 自动腿已在 2026-09-09 退役 (v2.2 S2:
       「agent 负责定 sub 清单」), 等于把退役机制捞回来;
    ② 机械抽词本身就多了一个"既不是 agent 也不是人"的第三方决策者, 且质量差
       (按原文顺序取前 N: teachers want save / E-commerce 被切成 commerce)。
    """
    ids = [int(s) for s in (sub_ids or [])]
    if not ids:
        return {}
    try:
        ph = ",".join(["?"] * len(ids))
        row = conn.execute(
            "SELECT sd_json FROM product_subs WHERE id IN (%s) ORDER BY id LIMIT 1" % ph,
            tuple(ids)).fetchone()
        if not row:
            return {}
        sd = {}
        try:
            sd = json.loads(row[0] or "{}")
            if not isinstance(sd, dict):
                sd = {}
        except Exception:  # noqa: BLE001
            sd = {}
        audience = str(sd.get("demand_side") or "").strip()
        pain = str(sd.get("demand_pain") or "").strip()
        return {
            "audience_profile": (audience[:400] or None),
            "anchor_words_from": ("sd_json.demand_side (目标人群画像 —— sub 锚点词的**唯一**"
                                   "来源: 行业/人群/兴趣/话题)"),
            "demand_pain": (pain[:300] or None),
            "keyword_words_from": ("sd_json.demand_pain (第一人称痛点 —— 帖子/评论搜索词"
                                   "的来源; 与锚点词**不同源**)"),
            "sd_missing_side": (not audience),
        }
    except Exception:  # noqa: BLE001 — 搬运失败绝不影响主流程
        return {}


def _face_missing(conn, key: str, sub_ids=None) -> tuple:
    """搜索面为空 (product_sub_list 无行) 的 active 订阅 -> (ids, 定位原料 dict)。

    2026-09-21 (owner: 先让 agent 从清单里搜索, 再按命中调整): 语料只经 sub 清单进来,
    清单为空的订阅**永远不会产出候选** —— 但此前 intake 回执照报 stage_done=true +
    next=vibe_sub_health。这里把它算成配置缺口, 让 next 走到 vibe_sub_list_update。
    """
    try:
        where = ["s.api_key=?", "s.status='active'",
                 "NOT EXISTS (SELECT 1 FROM product_sub_list p WHERE p.sub_id=s.id)"]
        args: list = [key]
        ids = [int(s) for s in (sub_ids or [])]
        if ids:
            where.append("s.id IN (%s)" % ",".join(["?"] * len(ids)))
            args.extend(ids)
        rows = conn.execute(
            "SELECT s.id FROM product_subs s WHERE " + " AND ".join(where)
            + " ORDER BY s.id", tuple(args)).fetchall()
        out = [int(r[0]) for r in rows]
        return out, (_face_anchor_hint(conn, out[:1]) if out else {})
    except Exception:  # noqa: BLE001 — 判定失败按「不缺」降级, 不误报
        return [], {}


def _intake_progress_fields(conn, key: str, *, sub_ids=None, claimed_now: int = 0,
                            scored_now: int = 0, delivered_now: int = 0,
                            batch_n: int = 0, batch_irrelevant_rate=None) -> dict:
    """intake 阶段 (领取→判定→交回) 进度块 —— 挂在 agent 会读的回执里。

    owner 要的是"完成程度": 本轮领了多少 / 还要判多少 / 交回后还能领多少 ——
    以及**下一步调谁** (next.do)。字段契约见 pipeline/stage_progress.py。
    """
    try:
        from vibedollar_v2.pipeline import stage_progress as _sp
        lim = _claim_limits(conn, key, sub_ids)
        claim = _sp.claimable_now(pool_available=lim["pool_available"],
                                 daily_left=lim["daily_left"],
                                 quota_left=lim["quota_left"],
                                 gate_left=lim["gate_left"],
                                 affordable_over=lim["affordable_over"])
        _face_ids, _face_anchor = _face_missing(conn, key, sub_ids)
        _kw = dict(claimed_now=claimed_now, scored_now=scored_now,
                   delivered_now=delivered_now, to_score=lim["to_score"],
                   face_missing=_face_ids,
                   face_anchor=_face_anchor,
                   to_score_web=lim["to_score_web"],
                   to_score_by_sub=lim.get("to_score_by_sub"),
                   claimable_now=claim, limits=lim,
                   supply=_supply_noise(conn, key, sub_ids, batch_n=batch_n,
                                        batch_irrelevant_rate=batch_irrelevant_rate),
                   **_outreach_counts(conn, key, sub_ids))
        _ok, _extra = _filter_kwargs(_sp.intake_progress, _kw)
        _out = {"progress": _sp.intake_progress(**_ok)}
        if _extra:
            _out["progress_ignored"] = _extra
        return _out
    except Exception as e:  # noqa: BLE001 — 进度块失败绝不影响主流程, 但**要看得见**
        return {"progress_error": "%s: %s" % (type(e).__name__, str(e)[:120])}


def _outreach_progress_fields(conn, key: str, *, sub_ids=None,
                             draft_saved_now: bool = False) -> dict:
    """outreach 阶段 (写草稿→发出→标记结果) 进度块 —— **按订阅**统计 (355 实测修复)。"""
    try:
        from vibedollar_v2.pipeline import stage_progress as _sp
        lim = _claim_limits(conn, key, sub_ids)
        claim = _sp.claimable_now(pool_available=lim["pool_available"],
                                 daily_left=lim["daily_left"],
                                 quota_left=lim["quota_left"],
                                 gate_left=lim["gate_left"],
                                 affordable_over=lim["affordable_over"])
        _kw = dict(draft_saved_now=draft_saved_now, claimable_now=claim,
                   to_score=lim["to_score"], limits=lim,
                   **_outreach_counts(conn, key, sub_ids))
        _ok, _extra = _filter_kwargs(_sp.outreach_progress, _kw)
        _out = {"progress": _sp.outreach_progress(**_ok)}
        if _extra:
            _out["progress_ignored"] = _extra
        return _out
    except Exception as e:  # noqa: BLE001
        return {"progress_error": "%s: %s" % (type(e).__name__, str(e)[:120])}


def _loop_log(event: str, ok: bool, product: str, detail: str) -> None:
    """循环状态转移落日志 (2026-09-22, owner: "todo/progress 不要做成卡片, 人工不要参与,
    做成日志就行了")。

    为什么是日志而不是卡片/todo UI: 循环的状态 (待评分 / 可领 / 阻塞) **已经有机器读者**
    (progress/todo 在每次回执里), 人不需要按提示操作; 需要的是**可回溯的账** ——
    哪一轮领了多少、判了多少、还剩多少。所以这里只往 run_log 追加一行,
    读回走 vibe_supply_status.log[]。

    事件命名 (product 列 = 'sub<id>', 与 pipeline_sub 同款):
      · intake_claim — 真的领了一批 (peek 不记, 不产生状态转移)
      · intake_score — 真的交回了一批 (含 to_score 交回后剩余)
      · pipeline_sub / pipeline_blocked — 匹配轮 (既有写入方: v3_scheduler / subscribe)
    保留: 这两个事件**不进** run_log.DETAIL_EVENTS → 走 30 天那一档 (客户日志比运维明细值钱)。

    失败静默: 日志写失败绝不影响工具返回 (与 run_log.log 自身同纪律)。
    """
    try:
        from vibedollar_v2.pipeline import run_log as _rl
        _rl.log(event, ok, product=product, detail=detail)
    except Exception:  # noqa: BLE001
        pass


@mcp.tool()
def vibe_leads(
    subscription_id: int = 0,
    status: str = "new",
    limit: int = 20,
    offset: int = 0,
    source: str = "agent",
    peek: bool = False,
    include_body: bool = True,
    format: str = "",
    mark: "list[dict] | None" = None,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """领取订阅线索 — 秒回已积累的潜在客户线索。

    领取后计入月配额 (**首领即计费**: 同一条目首次被领取时计费, 另一端再领免费)。
    系统持续跟踪, 线索自动积累, 随时领取。

    source (§13 跨端协同, 2026-09-11): `agent`(默认) 或 `web`(app 端人工领取)。
      - 未评分闸门只统计 **agent** 领的条目 → web 领了没评不会锁住 agent;
      - web 领了没评的条目**, agent 可以领回** (领回时改判归属, 不再计费);
      - web 未评条目不过期 (agent 可接手, 人也可回头判);
      - source='web' 时: 若本端还有未判条目, **原样回吐给你** (不放新货) —
        跨设备/清缓存也能找回, 判完再点领取才发下一批 (回吐上限 = lead_release.web_pending_cap())。

    source_status (2026-09-18 P1 起): `ok`(有货) / `pending`(peek 只读清单) /
      `locked`(未评分闸门) / `waiting`(**配置齐全**, 这一轮还没料) /
      `exhausted`(池已清空) / `config_missing`(**缺词表或 sub 清单 →
      永远不会出候选**; 响应带 setup 说明缺什么与下一步该调哪个工具)。
      ⚠️ 后两者含义相反, 别再混为一谈: config_missing 不是"正在搜索"。

    peek (2026-09-12, app「待评分」找回): `peek=true` 时**纯只读** —— 返回该订阅
    当前已领取未判定 (status='sent') 的清单 (**含 agent 领的**, 字段带 claimed_by),
    **不领取新货、不计费、不改归属、不更新活跃时间**; 没有则返回空清单。
    用途: app 打开订阅 / 点「刷新库存」时把服务端的共享待评分队列拉回来 ——
    否则 app 只能看到"本标签页领的"(草稿在 sessionStorage), 换标签/换设备就丢,
    而 agent 领的条目人永远看不到 (2026-09-12 实测: 徽标显示"待评分 1"、列表却是空)。

    ⚠️ 列表记录数组的键 = `data.posts` —— 这是**同族列表工具的统一别名**:
    `vibe_delivered` 同时给 `data.posts` 与历史键 `data.delivered` (见其 docstring);
    `vibe_rejected` → `data.rejected`、`vibe_export_leads` → `data.leads` (历史命名)。

    heat 字段 (2026-10-18, 客户实测: "看不到帖子的 upvote 数"): 每条还带
    `heat_score` / `heat_comments` —— 这条帖在 Reddit 的赞数/评论数。数值取自 Reddit 档案的
    **首次抓取快照**; 服务端会用有限的后台预算刷新一部分, 而且**按榜上名次挑**(每个活跃
    社区的前 100 名先刷), 所以整体不是实时值 —— 它是历史热度, 不是实时榜; 榜头的数比
    这里的散点更可信。它**不是**系统相关度 —— 本响应里的 `score` 才是系统 0-100 参考分
    (`null` = 未预评分)。要看某个 sub 按赞数排的整榜 → `vibe_sub_top_posts`
    (要现在准的数就传 `refresh=true`)。
    """

    # ── 2026-10-19: 线索域合并（原 vibe_rejected / vibe_export_leads /
    #   vibe_rejected_body / vibe_mark_leads 四个工具）。分发放在 peek 之前、**计费路径之前**
    #   —— 顺序很重要：写操作和"看回收/导出"优先，最后才落到 peek 和真实领取（计费）。
    if mark:
        return _mark_leads_impl(mark, headers=headers)
    _fmt = (format or "").strip().lower()
    if _fmt:
        if _fmt != "export":
            return _err("format 只支持 'export'（留空 = 正常领取）",
                        "pass format='export' or omit it")
        return _export_leads_impl(subscription_id, status=status, limit=limit,
                                  offset=offset, include_body=include_body, headers=headers)
    _st = (status or "new").strip().lower()
    if _st == "rejected":
        return _rejected_impl(subscription_id, limit=limit, offset=offset,
                              include_body=include_body, headers=headers)
    if _st != "new":
        return _err("status 只支持 'new' 或 'rejected'，收到 %r" % status,
                    "pass status='new' (default) or 'rejected'")

    key = _require_auth_pipeline(headers)
    src = "web" if str(source or "").strip().lower() == "web" else "agent"
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'", (key,)).fetchone()
        if not row:
            return _err("invalid API key: 请检查 Authorization header 是否正确，或调用 vibe_recover_key 找回（验证码发送到注册邮箱）", "check the Authorization header or use vibe_recover_key to get a new key")
        tier = row[0]
        # M2: 领取即活跃 (活跃过滤: 最近 7 天有领取才触发优化)
        conn.execute("UPDATE api_keys SET last_active_at=? WHERE api_key=?",
                     (time.strftime("%Y-%m-%d %H:%M:%S"), key))

        # 验证订阅归属
        sub = conn.execute(
            "SELECT id, product, status, enable_competitor_kw FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not sub:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        if sub[2] != "active":
            # 4.4 修复 (2026-08-19 用户定稿): 取消订阅的保留线索仍可领取
            # (vibe_unsubscribe 承诺"线索保留" → 兑现语义: 保留即可导出)
            if sub[2] != "cancelled":
                # C-3 (2026-08-30): 拒绝自带方案 — 订阅状态异常给处理指引
                return _err(
                    f"订阅状态为 {sub[2]}, 无法领取: 请用 vibe_list_subs 查看订阅状态, "
                    "如需继续采集请用 vibe_subscribe 重新订阅（原订阅的已保留线索可继续领取）",
                    "use vibe_list_subs to check status, re-subscribe with vibe_subscribe if not active")

        # ── peek (2026-09-12): 只读回吐「共享待评分队列」 ────────────────────
        # 为什么需要: app 的待评分清单原先只来自本标签页草稿 (sessionStorage) +
        # 只在点「领取一批」(计费动作) 时才可能从后端拿到 pending —— 而那条路只
        # 回吐 claimed_by='web' 的行, 线上 129 条 sent 全是 agent 领的 → 人永远
        # 看不到 (实测徽标"待评分 1"、列表空)。这里给一条**不计费**的只读通道。
        # 严格只读: 不领取 / 不计费 / 不改归属 / **不动 last_active_at**
        # (活跃语义是"最近 7 天有领取才触发优化", 看一眼不算领取)。
        if peek:
            _cap = max(1, min(int(limit or 20), _lr.web_pending_cap()))
            _pcr = pending_counts(conn, subscription_id, key)
            # peek 保持**严格只读** (不释放/不改归属/不动 last_active_at —— 见 docstring),
            # 所以这里只做**同一口径的计数展示**: 与闸门同一个 unjudged_gate()。
            # 未到期释放的行仍会出现在清单里, 但它们不影响名额 (闸门在领取路径
            # 会先释放再计数) —— 窗口 ≤ 调度兜底的 10min。
            _pk_gf = _lr.gate_fields(
                _lr.unjudged_gate(_pcr["pending_count_agent"]),
                agent=_pcr["pending_count_agent"], web=_pcr["pending_count_web"])
            _pool = sub_pool_stats(conn, key).get(int(subscription_id),
                                    {"new": 0, "sent": 0, "delivered": 0, "rejected": 0})
            _rows = conn.execute(
                "SELECT id, url, title, body, subreddit, score, reason, intent, "
                "created_at, kw, comment_id, kw_type, claimed_by, sent_at FROM lead_pool "
                "WHERE sub_id=? AND api_key=? AND status='sent' "
                "AND " + NONDELIVERABLE_FILTER + " "
                "ORDER BY sent_at ASC, id ASC LIMIT ?",
                (subscription_id, key, _cap)).fetchall()
            _pend = [_mk_pending_item(_r) for _r in _rows]
            _by = {}
            for _p in _pend:
                _by[_p["claimed_by"]] = _by.get(_p["claimed_by"], 0) + 1
            # G6 (2026-09-19): 这个字段原先叫 `stats`, 装的是**池库存** (new=可领数),
            #   却与同一响应里"当前没有待判定的候选"的文案**字面矛盾** —— 实测:
            #   stats.new=3 与"没有待判定"同时出现, 读的人以为系统自相矛盾。
            #   现改名 pool_stats (明确是"池"不是"待判定"), 并把两个数都写进 message。
            #   (app.js 的 peek 消费方只读 pending/pending_count, 不读 stats —— 已核对)
            from vibedollar_v2.pipeline import product_match as _pm_pk
            return {"ok": True, "data": {
                    "posts": [], "count": 0,
                    "source_status": "pending",
                    # 2026-10-15 (owner): peek 是**不计费的只读通道** —— 让它也带产出体检,
                    #   这样"看该改哪些词"不用先领一批(领贴计费)。严格只读: 全是 SELECT。
                    "yield_health": _leads_yield_health(conn, subscription_id, key),
                    "pool_stats": _pool,
                    "pool_stats_note": ("池库存口径: new=可领取(未领取, 不计费) / "
                                        "sent=已领取未判定 / delivered,rejected=历史"),
                    "pending": _pend,
                    "pending_returned": len(_pend),
                    # G8d: 恒为 int (空 = 0); 全量口径 (不受 limit 截断)
                    "pending_count": _pcr["pending_count"],
                    "pending_count_agent": _pcr["pending_count_agent"],
                    "pending_count_web": _pcr["pending_count_web"],
                    "pending_by": _by,
                    # 缺口 (2026-09-19 §b2): peek 也带未判定字段 (同一真源) ——
                    # 客户端不必为"看清单"和"看额度"走两条不同的解析路径。
                    **_pk_gf,
                    "state_legend": _pm_pk.STATE_LEGEND,
                    **_lang_fields(conn, subscription_id),
                    # 2026-09-2x: 阶段进度 (owner: 回执要带"完成程度" + 下一步调谁)
                    **_intake_progress_fields(conn, key, sub_ids=[subscription_id]),
                    "message": ("只读清单 (未计费): 可领取 %d 条 (pool_stats.new) / "
                                "已领取未判定 %d 条 (本次返回 %d 条)"
                                % (_pool.get("new", 0), _pcr["pending_count"],
                                   len(_pend))),
                    "cost_usd": 0.0}}

        # 2026-09-10 计费定稿 (docs/billing-spec-20260910.md):
        # 计费单位 = 账号当月"首次领取"的候选条目数; 领取即计费 (月含额度内 → 免费;
        # 超出 → 按 $/千条 扣钱包); 每日交付硬上限 → 超出顺延次日 (不丢货)。
        from vibedollar_v2.pipeline.billing import plan_claim, split_charge
        lim = TIER_LIMITS.get(tier, TIER_LIMITS["free"])
        cap = lim["max_results"]
        fetch_n = min(limit, cap)
        today_p = time.strftime("%Y-%m-%d")
        month_p = time.strftime("%Y-%m")
        today_claimed = int(conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
            "WHERE api_key=? AND tool='vibe_leads' AND ts LIKE ?",
            (key, today_p + "%")).fetchone()[0] or 0)
        month_claimed = int(conn.execute(
            "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
            "WHERE api_key=? AND tool='vibe_leads' AND ts LIKE ?",
            (key, month_p + "%")).fetchone()[0] or 0)
        # 2026-09-10 晚: 双钱包 + 结算币种 —— 超量单价与扣费钱包都随币种走
        _wrow = conn.execute(
            "SELECT credit_usd, credit_cny, billing_currency FROM api_keys WHERE api_key=?",
            (key,)).fetchone()
        _settle = _settlement_currency(conn, key, _wrow)
        cur_code = _settle["currency"]
        wallet_usd = round(float((_wrow[0] if _wrow else 0.0) or 0.0), 6)
        wallet_cny = round(float((_wrow[1] if _wrow else 0.0) or 0.0), 6)
        wallet_amt = wallet_cny if cur_code == "cny" else wallet_usd
        over_price_cur = over_price(tier, cur_code)

        # v3.1 P0 批次闸门 (2026-08-20 用户评审): 白嫖防线 — 闸门在批次间
        # 存在未处理的 sent (已发给用户未评分) → 锁下一批 (立即锁, 防 24h 内连拿空池)
        # 2026-08-20 修复 (用户发现: id 丢失 → 订阅死锁):
        #   locked 时返回 pending 待处理候选 (含 id) — 找回通道, 直接评分解锁
        # 2026-09-04 (app.html 空正文修复): pending 原只回 {id,title,url,
        # subreddit,score} — 漏 body/reason/kw → 工作台已领取未评分候选
        # 显示"（无正文）"(数据在库, 响应缺字段)。对齐新领取分支全字段。
        # 待评分闸门 (2026-09-10 owner: 上限 10 → 50; 2026-09-19 §b2 收成可配置): 未判定 ≥ 上限
        # 才锁下一批; 未满则允许继续领取 (本批上限 = 剩余闸门预算)。
        # 2026-09-11 (§13): **只数 agent 领的** —— web 领了没评不清空 agent 预算,
        # 也不锁下一批 (它在下面会被 agent 领回); web 侧另有 web_pending_cap() 兜底。
        # G8d (2026-09-19): 一次 GROUP BY 同时给出 agent / web / 合计三口径 ——
        #   所有分支的 pending_count 都从这里取, 保证"有时 null 有时 int" 不再发生。
        # ── 缺口 (2026-09-19 §b1): **未判定超时自动释放** (领取路径懒执行) ──
        # 为什么放在计数之前: 闸门 / 计数 / 本批预算**全部**从下面的 _pc 取 ——
        # 先释放再计数, 就从结构上杜绝"计数说 0 却仍被卡"(释放后 pending 立刻
        # 反映真实名额)。作用域 = 本条订阅 + 本 key, 与闸门口径逐字一致。
        # web 人工待判永不释放 (lead_release 内部谓词保证, §13 语义)。
        # 另有 v3_scheduler 每 10min 的全库兜底 (进程没被调到也能自愈)。
        try:
            _rel = _lr.release_stale(
                conn, sub_id=subscription_id, api_key=key,
                now=time.strftime("%Y-%m-%d %H:%M:%S"),
                reason="lazy@vibe_leads")
            if _rel["released"]:
                conn.commit()
        except Exception:  # noqa: BLE001 — 释放失败不阻塞领取 (下轮/调度再试)
            pass
        _pc = pending_counts(conn, subscription_id, key)
        pending_n = _pc["pending_count_agent"]
        web_pending = _pc["pending_count_web"]
        # 未判定闸门 = 纯函数 (计数与名额判定同一真源; owner §b2/§b3-③)
        _gate = _lr.unjudged_gate(pending_n)
        _gf = _lr.gate_fields(_gate, agent=pending_n, web=web_pending)
        sent_rows = []
        if src == "web":
            # §13 web 端: **手里有未判的就不再发新货** —— 直接把本端未判条目还给你
            # (跨设备/清缓存后也能找回: 判完再点领取才发下一批)。因此 web 待判
            # 自然被限制在一批之内; web_pending_cap() 是防御性回吐上限 (一次最多
            # 回吐 100 条列表), 不作为"锁住不给看"的错误。
            if web_pending > 0:
                sent_rows = conn.execute(
                    "SELECT id, url, title, body, subreddit, score, reason, intent, "
                    "created_at, kw, comment_id, kw_type FROM lead_pool "
                    "WHERE sub_id=? AND api_key=? AND status='sent' "
                    "AND claimed_by='web' AND " + NONDELIVERABLE_FILTER + " "
                    "ORDER BY sent_at ASC LIMIT ?",
                    (subscription_id, key, _lr.web_pending_cap())).fetchall()
        elif _gate["blocked"]:
            sent_rows = conn.execute(
                "SELECT id, url, title, body, subreddit, score, reason, intent, "
                "created_at, kw, comment_id, kw_type FROM lead_pool "
                "WHERE sub_id=? AND api_key=? AND status='sent' "
                "AND claimed_by='agent' AND " + NONDELIVERABLE_FILTER + " "
                "ORDER BY id LIMIT ?",
                (subscription_id, key, _gate["limit"])).fetchall()
        if sent_rows:
            # 2026-09-12: 字段构造抽到 _mk_pending_item (与 peek 清单共用, 防漂移)
            pending = [_mk_pending_item(_r) for _r in sent_rows]
            from vibedollar_v2.pipeline import product_match as _pm_lk
            _pool_lk = sub_pool_stats(conn, key).get(int(subscription_id),
                        {"new": 0, "sent": 0, "delivered": 0, "rejected": 0})
            _gate_body = {"ok": True, "data": {"posts": [], "count": 0,
                    "source_status": "locked",
                    # G6: pool_stats 是权威名; stats 保留为**同一对象**的兼容别名
                    #   (app.js 的领取路径读 d.stats 取库存 —— 已核对, 不能删)。
                    "pool_stats": _pool_lk,
                    "stats": _pool_lk,   # [deprecated] 兼容别名, 新代码用 pool_stats
                    "pending": pending,
                    "pending_returned": len(pending),
                    # G8d: 恒为 int (空 = 0), 全量口径 (不受本批返回条数截断)
                    "pending_count": _pc["pending_count"],
                    "pending_count_agent": _pc["pending_count_agent"],
                    "pending_count_web": _pc["pending_count_web"],
                    "state_legend": _pm_lk.STATE_LEGEND,
                    # ── 缺口 (2026-09-19 §b2): 超限 = **显式报错 + 交还清单 + 出路** ──
                    # 刻意保留 ok=True: 这个响应**带着真实数据** (就是你要判的那批),
                    # 而不是传输层错误。app.js:993 是 `if (!r || !r.ok) return {error}`
                    # → 改成 ok=False 会让"交还清单"这条救回通道在 app 端直接失效
                    # (人看不到清单, 也判不了解锁)。所以错误信号走**字段**表达:
                    # code/error/hint/limit/used/remaining + 逐条怎么办 (how_to_unlock)。
                    # 2026-09-2x (owner 定调): ok=True 只给 **web**; agent/脚本 的
                    # **MCP 结果层**置 isError=true (见下面 raise CallerFailure) ——
                    # 让 agent 当失败处理, 但 body 一字不改 (清单照样能解析)。
                    **_gf,
                    # 2026-09-2x: 锁住时最需要的正是进度 —— 待评分 N 条,
                    # 交回 0 条; next.do 会直接说 vibe_submit_score
                    **_intake_progress_fields(conn, key, sub_ids=[subscription_id]),
                    "code": _gate["code"] or "unjudged_limit",
                    "error": _gate["error"] or _gate["message"],
                    "hint": ("先 vibe_submit_score 判完这批 (每条都要回传) 即可解锁; "
                             + _gate["release_note"]),
                    "unjudged_cap": _gate["limit"],
                    "message": (_gate["message"] + f" 本次交还 {len(pending)} 条 "
                                "(含 id 与正文, 便于就地判定)。")},
                    "cost_usd": 0.0}
            if src != "web":
                # 按调用方分语义 (2026-09-2x): agent/脚本 必须能把"未判定超限、
                # 只交还清单"当**失败**处理 —— 否则会以为领取成功而继续空跑。
                # web 保留 ok:true (app.js:993 依赖, 见上)。
                raise CallerFailure(_gate_body)
            return _gate_body

        # 取候选 (status='new', 未评分状态, 不扣费)
        # 2026-08-22: 竞品词开关 — enable=0 时领取过滤竞品对比帖
        # O1 (2026-08-26 观察项处理): 原子抢占 — 原 SELECT new + 逐条
        # UPDATE sent 两步 → 并发请求可重复领取同批 (竞态) →
        # UPDATE ... RETURNING 一体 (SELECT 子查询 + 标记 + 返回 —
        # PG/SQLite 3.35+ 双兼容, 单语句原子)
        # 计费 + 每日上限 + 闸门预算 共同决定本批条数 (2026-09-10 计费定稿)
        # C-3 收尾 (2026-09-12): **闸门预算只约束 agent** —— 与"web pending 不计入闸门"
        # 对称。原实现两端同扣, 于是 agent 有 50 条未判时人在 app 里也领不到货, 且只
        # 看到"暂无可领取的候选"(真实原因是 agent 闸门, 文案误导)。web 侧本就有三重约束:
        # 「有未判就回吐」+ 客户端"有未提交判定禁止再领" + 配额/钱包。
        if src == "agent":
            fetch_n = min(fetch_n, _gate["remaining"])
        plan = plan_claim(claimed_quota=lim["claimed_quota"],
                          over_price_per_1k=over_price_cur,
                          month_claimed=month_claimed,
                          today_claimed=today_claimed,
                          daily_cap=lim["daily_delivery_cap"],
                          want=fetch_n, wallet=wallet_amt, currency=cur_code)
        # §13 (2026-09-11): 额度/钱包不足时不再直接返回 —— **web 端领了没评的条目
        # 是免费领回** (首领已计费), 让 agent 仍能接手清干净。
        only_web = plan["deliver"] <= 0
        if only_web:
            _web_left = int(conn.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? "
                "AND status='sent' AND claimed_by='web' AND " + NONDELIVERABLE_FILTER,
                (subscription_id, key)).fetchone()[0] or 0)
            fetch_n = min(int(limit or 20), _web_left) if _web_left > 0 else 0
        else:
            fetch_n = plan["deliver"]
        if fetch_n <= 0:
            _pool_left = conn.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new' "
                "AND " + NONDELIVERABLE_FILTER,
                (subscription_id,)).fetchone()[0]
            # C-3 收尾 (2026-09-12) 勘误: 原想在此补"闸门满 → 说清原因"的文案, 实测
            # 发现**根本走不到这里** —— agent 的未判定数达到闸门上限时, 在上面的
            # 「找回通道」分支 (`elif _gate['blocked']`) 就已 return,
            # 且那条分支本就返回 source_status='locked' + "你有 N 条候选待评分…(含 id)"
            # 的完整解释。所以 C-3 真正要改的只有上面那行**闸门预算只扣 agent**
            # (web 端领不到货的根因); 文案无需改 (写过的死分支已删, 避免读代码的人
            # 以为这里是闸门的返回点)。
            _msg = plan["message"] or "暂无可领取的候选"
            from vibedollar_v2.pipeline import product_match as _pm_ng
            _pool_ng = sub_pool_stats(conn, key).get(int(subscription_id),
                        {"new": 0, "sent": 0, "delivered": 0, "rejected": 0})
            return {"ok": True, "data": {
                    "posts": [], "count": 0,
                    "source_status": plan["status"],
                    "pool_stats": _pool_ng,
                    "stats": _pool_ng,   # [deprecated] 兼容别名 (app.js 读它取库存)
                    "pending_count": _pc["pending_count"],
                    "pending_count_agent": _pc["pending_count_agent"],
                    "pending_count_web": _pc["pending_count_web"],
                    **_gf,
                    **_intake_progress_fields(conn, key, sub_ids=[subscription_id]),
                    "state_legend": _pm_ng.STATE_LEGEND,
                    "billing": {
                        "claimed_this_month": month_claimed,
                        "claimed_quota": lim["claimed_quota"],
                        "currency": cur_code,
                        "over_price_per_1k": over_price_cur,
                        "daily_used": today_claimed,
                        "daily_cap": lim["daily_delivery_cap"],
                        "wallet": round(wallet_amt, 6),
                        "wallet_usd": round(wallet_usd, 6)},
                    "pool_remaining": _pool_left,
                    "message": _msg,
                    "cost_usd": 0.0}}

        comp_filter = "" if (sub[3] if len(sub) > 3 else 1) else " AND kw_type != 'competitor'"
        now_ts = time.strftime("%Y-%m-%d %H:%M:%S")
        # §13 领取 = 一条原子语句, 同时完成三件事:
        #  ① 可领谓词放宽: status='new' **或** (sent 且 claimed_by='web' → agent 领回);
        #     额度不足时只领回后者 (免费)。
        #  ② 归属与首领标记: claimed_by=src; first_claimed_at 为空才写 (首领即计费)。
        #  ③ 计费判定: CTE 先读旧值 fca0 (RETURNING 只能看新值), 外层 WHERE 再校验
        #     可领状态 — PG READ COMMITTED 下 EPQ 用最新行版本, 并发第二个请求跳过
        #     已 sent 行 (R19 原注释的原子性保证保留)。
        _claimable = ("(status='sent' AND claimed_by='web')" if only_web
                      else "(status='new' OR (status='sent' AND claimed_by='web'))")
        _claimable_p = ("(lead_pool.status='sent' AND lead_pool.claimed_by='web')" if only_web
                        else "(lead_pool.status='new' OR (lead_pool.status='sent' AND lead_pool.claimed_by='web'))")
        # 缺口#1 (2026-09-19): 领取排序口径的单一真源 (确定性 + 跨 sub 公平)。
        from vibedollar_v2.pipeline import lead_order as _lo
        # P2: 候选选择里排除"不可交付"标记行 —— 领不到 = 不计费 (首领即计费)。
        # 缺口#1 (2026-09-19): 领取语句 = lead_order.claim_sql (单一真源)。
        # 排序基集是"在飞池" (new+sent): 领取把 new→sent 后行仍占轮转名额 →
        # 名次跨批稳定, 轮转才真正跨 sub 轮着给 (否则靠前的 sub 批批霸占)。
        _pool_scope = ("sub_id=? AND api_key=? AND " + _lo.RANK_BASIS_SQL
                       + comp_filter + " AND " + NONDELIVERABLE_FILTER)
        # 2026-09-24 (owner: "互动最关键的是帖子发出后 10 分钟内"): 领取顺序里加**新鲜层** ——
        #   每个 sub 内"发帖 ≤2 小时"的候选先占轮转号 (跨 sub 公平不变; 详见 lead_order 注释)。
        leads = conn.execute(
            _lo.claim_sql(_pool_scope, _claimable, _claimable_p,
                          fresh_cutoff=_lo.fresh_cutoff()),
            (subscription_id, key, fetch_n, now_ts, src, now_ts)).fetchall()

        # 缺口#1 (2026-09-19): PG 的 UPDATE ... RETURNING 不保证与 CTE 的 ORDER BY
        # 同序 —— 响应数组按同一口径复排 (pipeline/lead_order.py order_rows)。
        leads = _lo.order_rows(leads)

        if not leads:
            pool_count = conn.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new' "
                "AND " + NONDELIVERABLE_FILTER,
                (subscription_id,)).fetchone()[0]
            # ── 2026-09-18 (P1 冷启动静默空转 + 文案误导) ──────────────────
            # 空池有两种截然不同的成因, 旧代码都渲染成"后台正在搜索中":
            #   ① 配置不全 (缺词表 / 缺 sub 清单) → 管线每轮直接跳过 → **永远**
            #      不会出候选 (客户等一个不来的结果; e2e 2026-09-18 §4 实证);
            #   ② 配置齐全、只是还没料 → "正在搜索"是诚实的。
            # 现按 setup_state() 分开: ① 给显式的 config_missing 状态 + 缺什么
            # + 下一步工具名 (只提示, 不代生成); ② 保持原文案。
            from vibedollar_v2.pipeline import product_match as _pm
            _setup = _pm.setup_state(subscription_id, conn)
            _pool_w = sub_pool_stats(conn, key).get(int(subscription_id),
                        {"new": 0, "sent": 0, "delivered": 0, "rejected": 0})
            # 缺口 (2026-09-19 §b2): 未判定字段**所有分支**都带 (含空池/缺配置) ——
            # 否则客户端在"没货"的分支读不到 unjudged_count, 又会回到 null/int 混用。
            _pend_keys = {"pending_count": _pc["pending_count"],
                          "pending_count_agent": _pc["pending_count_agent"],
                          "pending_count_web": _pc["pending_count_web"],
                          **_gf,
                          # config_missing/waiting 两个分支共用 —— "没货"也要
                          # 说清可领数为什么是 0 (闸门/额度/池)
                          **_intake_progress_fields(conn, key, sub_ids=[subscription_id])}
            # 2026-10-15 (owner): 没货时必须当场回答**为什么没货** ——
            #   是词一条没命中(改词), 还是 sub 库里真没料(换 sub)。领贴的 agent 据此行动。
            _yh = _leads_yield_health(conn, subscription_id, key)
            if pool_count == 0 and _setup.get("config_missing"):
                return {"ok": True, "data": {
                        "posts": [], "count": 0,
                        "source_status": "config_missing",
                        "yield_health": _yh,
                        "setup": _setup,
                        "next_steps": _setup.get("next_steps") or [],
                        "pool_stats": _pool_w,
                        "stats": _pool_w,   # [deprecated] 兼容别名
                        "state_legend": _pm.STATE_LEGEND,
                        **_pend_keys,
                        "message": _pm.config_missing_message(
                            _setup, "暂无候选线索 — ")},
                        "cost_usd": 0.0}
            return {"ok": True, "data": {"posts": [], "count": 0,
                    "source_status": "waiting" if pool_count == 0 else "exhausted",
                    "yield_health": _yh,
                    "setup": _setup,
                    "pool_stats": _pool_w,
                    "stats": _pool_w,   # [deprecated] 兼容别名
                    "state_legend": _pm.STATE_LEGEND,
                    **_pend_keys,
                    "message": ("暂无候选线索 (配置齐全, 这一轮池里还没料 —— "
                                "只是还没轮到, 不是缺配置), 后台持续搜索中, 请稍后查看"
                                if pool_count == 0
                                else "候选池已清空, 等待后台下次搜索")},
                    "cost_usd": 0.0}

        # R31b (2026-08-26 复评修复): 热度字段 — lead_pool 无 post_id 列
        # (R31 原 JOIN lp.post_id 报错被吞 → heat 恒 0 静默失效) →
        # 从 url 提取 post_id 查 post_store (评论候选无帖 → 默认 0)
        _heat = {}
        try:
            _pids = []
            for _l in leads:
                _u = _l[1] or ""
                if "/comments/" in _u:
                    _pids.append(_u.split("/comments/")[1].split("/")[0])
            _pids = list(set(p for p in _pids if p))
            if _pids:
                _ph = ",".join("?" * len(_pids))
                for _r in conn.execute(
                        f"SELECT post_id, score, comments_count FROM post_store "
                        f"WHERE post_id IN ({_ph})", _pids).fetchall():
                    _heat[_r[0]] = (int(_r[1] or 0), int(_r[2] or 0))
        except Exception:  # noqa: BLE001 — 热度获取失败不影响候选
            pass
        # ── C5 (2026-09-11 §2.4.1): 正文**领取时附着** ──
        # 未领候选 (new) 不再存正文 (占 94% 行数 / 302 MB, 且可从池重建);
        # 领取时按 post_id/comment_id 从 post_store / comment_store 取一次并写回本行:
        #   sent → 判定需要; delivered → 之后永久保留 (交付物唯一副本, `delivered_log`
        #   没有 body 列, `metrics.get_delivered_detail` JOIN 的就是 lead_pool.body)。
        # 池已按 tier 清理 (90d/7d) 导致**取不到正文**的候选 → 不交付, 并**删行**
        # 清出池 (否则"无正文候选"会被反复领走却无法判定; 留 closed 会让该 URL
        # 因唯一键永久作废 —— 见下方删除分支的说明)。
        _attach = {}
        _store_body = {}
        _skip_nobody = []          # [(lead_id, fca0)]
        _need_body = [_r for _r in leads if not (_r[3] or "").strip()]
        if _need_body:
            _q_pids, _q_cids = set(), set()
            for _r in _need_body:
                _u = _r[1] or ""
                if "/comments/" in _u:
                    _q_pids.add(_u.split("/comments/")[1].split("/")[0])
                if (_r[11] or "") == "comment" and (_r[10] or ""):
                    _q_cids.add(str(_r[10]))
            _q_pids = {p for p in _q_pids if p}
            try:
                if _q_cids:
                    _ph = ",".join("?" * len(_q_cids))
                    for _cid, _bd in conn.execute(
                            "SELECT comment_id, body FROM comment_store "
                            f"WHERE comment_id IN ({_ph})", tuple(_q_cids)).fetchall():
                        if _bd:
                            _store_body["c:" + str(_cid)] = _bd
            except Exception:  # noqa: BLE001 — 评论池缺失/异常不阻塞领取
                pass
            try:
                if _q_pids:
                    _ph = ",".join("?" * len(_q_pids))
                    for _pid, _bd in conn.execute(
                            "SELECT post_id, body FROM post_store "
                            f"WHERE post_id IN ({_ph})", tuple(_q_pids)).fetchall():
                        if _bd:
                            _store_body["p:" + str(_pid)] = _bd
            except Exception:  # noqa: BLE001 — 帖池异常不阻塞领取
                pass
            for _r in _need_body:
                _u = _r[1] or ""
                _pid = (_u.split("/comments/")[1].split("/")[0]
                        if "/comments/" in _u else "")
                _cid = str(_r[10] or "") if (_r[11] or "") == "comment" else ""
                _bd = ((_store_body.get("c:" + _cid) if _cid else "")
                       or (_store_body.get("p:" + _pid) if _pid else "") or "")
                if _bd:
                    _attach[int(_r[0])] = _bd
                else:
                    _skip_nobody.append((int(_r[0]), _r[12]))
            if _attach:
                conn.executemany("UPDATE lead_pool SET body=? WHERE id=?",
                                 [(b[:40000], lid) for lid, b in _attach.items()])
            if _skip_nobody:
                # C5 边缘复核 (2026-09-11 owner 定调): 取不到正文的候选**删行**,
                # 不再留 `closed` —— `closed` 会让该 URL 因唯一键 (sub_id, url_hash)
                # **永久作废**; 而"没有正文"只说明内容已滚出语料池, 删掉后只有当这篇帖
                # 重新进池 (= 真的有正文) 才可能被重新匹配 → 天然自愈, 且不会 churn
                # (匹配只发生在 post_store 的 FTS 上, 没进池就不会被重插)。
                # 只删**从未计费**的行 (fca0 为空, 即本次首领); 若该行此前已被另一端
                # 首领计费过 (理论不可达 —— sent 行都带正文), 保留 closed 以免抹掉
                # 计费痕迹 (此时 first_claimed_at 保持原值)。
                _never_billed = [_lid for _lid, _fca0 in _skip_nobody if not _fca0]
                _billed_skip = [(now_ts, _lid) for _lid, _fca0 in _skip_nobody if _fca0]
                if _never_billed:
                    _ph = ",".join("?" * len(_never_billed))
                    conn.execute(f"DELETE FROM lead_pool WHERE id IN ({_ph})",
                                 tuple(_never_billed))
                if _billed_skip:
                    conn.executemany(
                        "UPDATE lead_pool SET status='closed', delivered_at=? "
                        "WHERE id=?", _billed_skip)
            _skip_ids = {_lid for _lid, _ in _skip_nobody}
        else:
            _skip_ids = set()

        # 候选返回 (v3.1): 免费 — 原子 UPDATE 已标记 sent (闸门锁定依据)
        posts_out = []
        # 缺口#1: 第 14 列 = rr (轮转号, 只给响应复排用, 此处不消费); 第 15 列 = track_type
        #   ⚠️ 元数必须与 lead_order.RETURNING_COLUMNS 一致 (2026-09-24 曾因多一列导致领取全失败;
        #   守卫 tests/test_lead_order_fairness.py::t_returning_contract 会静态比对)。
        for (lid, url, title, body, subreddit, score, reason, intent, created,
             kw, comment_id, kw_type, _fca0, _rr, _track) in leads:
            if lid in _skip_ids:
                continue  # C5: 池里取不到正文 → 不交付 (已 closed)
            # 2026-08-21: 加 post_id — 下游 MCP/API 免解析 URL 直接定位回帖
            # (从标准 URL /comments/{post_id}/{slug}/ 提取, 兼容 praw submission(id=))
            post_id = ""
            try:
                if url:
                    m = url.split("/comments/")
                    if len(m) > 1:
                        post_id = m[1].split("/")[0]
            except Exception:  # noqa: BLE001
                post_id = ""
            # C5: 正文以**本次附着**为准 (new 行入库时未存; 老行可能已带正文)
            body = _attach.get(lid) or body
            posts_out.append({
                "id": lid, "title": title, "url": url, "post_id": post_id,
                # 2026-08-28 (综合修复 5.2): body 交付 — 用户评分可看正文
                "body": (body or "")[:40000],
                "subreddit": subreddit,
                # G5 (2026-09-19): 0 = 未预评分哨兵 → null (诚实); prescored 显式回答。
                "score": pre_score(score), "prescored": pre_score(score) is not None,
                "reason": reason, "intent": {"level": intent},
                "found_at": created, "kw": kw,
                # 2026-09-09: is_comment 以 kw_type='comment' 为准 (帖行
                # comment_id 曾因列默认污染误判; 评论候选才返回 comment_id)
                "is_comment": (kw_type == "comment"),
                "comment_id": (comment_id or "") if kw_type == "comment" else "",
                # 2026-08-22 用户定调: 候选来源透明 — tail(长尾痛点词)/
                # competitor(竞品对比词)/comment(评论线索)
                "kw_type": kw_type or "tail",
                # R31b: Reddit 社区热度 (赞数/评论数 — post_id 键 —
                # 评论候选无帖默认 0)
                "heat_score": _heat.get(post_id, (0, 0))[0],
                "heat_comments": _heat.get(post_id, (0, 0))[1],
                # 2026-09-24 (养号归一化深度 2): 这条候选属于哪条腿 —— 养号帖**不参与评分/判定**,
                #   也没有 verdict/draft_prompt; 下一步是 vibe_warmup_prompt (写一句像普通用户的话)。
                "track_type": str(_track or "outreach"),
                "warmup": (str(_track or "") == "warmup"),
            })
        # 记账 (2026-09-10 计费定稿; 2026-09-11 §13 首领即计费):
        # 只在 first_claimed_at 为空 (= 本次首领) 时计费; **领回 web 未评条目免费**。
        # n_bill ≤ len(posts_out), 所以不会越过 plan 的额度/钱包上限。
        # C5: 只对**真正交付**的条目计费 (取不到正文被 closed 的不算 — 已撤回首领标记)
        _kept = [_r for _r in leads if _r[0] not in _skip_ids]
        # 2026-09-24 (owner: 养号"占用 leads 配额"): 但**单位是"发出的养号评论"**(见
        #   pipeline/warmup_sub.py) —— 领取养号帖本身**不计费**, 免得和 vibe_warmup_log 双重计费。
        n_bill = sum(1 for _r in _kept
                     if not _r[12] and str(_r[14] if len(_r) > 14 else "") != "warmup")
        n_takeover = len(posts_out) - n_bill
        n_skip_nobody = len(_skip_nobody)
        # 缺口 (2026-09-19 §b2): 本批领取**之后**的未判定计数 —— 原响应用的是
        # 领取**前**的 _pc, 于是"刚领了 5 条"的响应里 unjudged_count 仍是 0
        # (实测), 与"你有 N 条未判定"的语义打架。这里重算一次 (= 下一次调用
        # 闸门真正会用的那个数), 让计数与名额判定**逐字一致**。
        _pc = pending_counts(conn, subscription_id, key)
        _gate = _lr.unjudged_gate(_pc["pending_count_agent"])
        _gf = _lr.gate_fields(_gate, agent=_pc["pending_count_agent"],
                             web=_pc["pending_count_web"])
        _split = split_charge(n=n_bill, claimed_quota=lim["claimed_quota"],
                              over_price_per_1k=over_price_cur,
                              month_claimed=month_claimed, currency=cur_code)
        _charge = float(_split["charge"])
        conn.execute(
            "INSERT INTO usage_log (api_key, tool, cost_usd, ts, leads_used) "
            "VALUES (?,?,?,?,?)",
            (key, "vibe_leads", _charge, now_ts, int(n_bill)))
        if _charge > 0:
            if cur_code == "cny":
                conn.execute(
                    "UPDATE api_keys SET credit_cny = credit_cny - ? WHERE api_key=?",
                    (_charge, key))
                conn.execute(
                    "INSERT INTO credit_logs (api_key, amount_usd, amount_cny, "
                    "currency, provider, provider_sub_id, credit_type, ts) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (key, 0.0, -_charge, "cny", "wallet-claim",
                     str(subscription_id), "claim-over", now_ts))
            else:
                conn.execute(
                    "UPDATE api_keys SET credit_usd = credit_usd - ? WHERE api_key=?",
                    (_charge, key))
                conn.execute(
                    "INSERT INTO credit_logs (api_key, amount_usd, currency, "
                    "provider, provider_sub_id, credit_type, ts) VALUES (?,?,?,?,?,?,?)",
                    (key, -_charge, "usd", "wallet-claim",
                     str(subscription_id), "claim-over", now_ts))
        conn.commit()
        # 2026-08-22 用户定调: 交付注明 — 候选来源分布 (竞品词/长尾词/评论)
        n_comp = sum(1 for p in posts_out if p.get("kw_type") == "competitor")
        n_tail = sum(1 for p in posts_out if p.get("kw_type") == "tail")
        n_comm = sum(1 for p in posts_out if p.get("kw_type") == "comment")
        src_note = (f"交付分布: 长尾需求 {n_tail} / 竞品对比 {n_comp} / 评论 {n_comm}。"
                    "kw_type=competitor 的候选来自竞品对比帖(参考信号, 意图弱于长尾需求帖); "
                    "tail 为直接痛点/需求帖(优先处理); 每条候选均带 kw_type 字段可过滤")

        _n_prescored = sum(1 for p in posts_out if p.get("prescored"))
        # 缺口#1: 本批覆盖的社区数 (order_note 用 — 证明轮转层确实跨了多个 sub)
        _n_subs_batch = len({_lo.sub_key(p.get("subreddit")) for p in posts_out})
        _pool_ok = sub_pool_stats(conn, key).get(int(subscription_id),
                    {"new": 0, "sent": 0, "delivered": 0, "rejected": 0})
        from vibedollar_v2.pipeline import product_match as _pm_ok
        # 2026-09-22: 循环状态转移落日志 (真的领了一批才记; peek/空批不记)
        _loop_log("intake_claim", True, "sub%s" % subscription_id,
                  "claimed=%d billed=%d pending_agent=%d"
                  % (len(posts_out), n_bill, _pc["pending_count_agent"]))
        return {"ok": True, "data": {"posts": posts_out, "count": len(posts_out),
                "source_status": "ok",
                # 2026-10-15 (owner): 领贴时带**产出体检** —— 词命中 + sub 产出,
                #   agent 据此优化关键词。与 keyword_health 判级同源, 但走廉价历史口径
                #   (不跑实时 FTS —— 领贴要秒回, 且此时 hit_count 已是真相)。
                "yield_health": _leads_yield_health(conn, subscription_id, key),
                "pool_stats": _pool_ok,
                "stats": _pool_ok,   # [deprecated] 兼容别名 (app.js 读它取库存)
                "pending_count": _pc["pending_count"],
                "pending_count_agent": _pc["pending_count_agent"],
                "pending_count_web": _pc["pending_count_web"],
                **_gf,
                "state_legend": _pm_ok.STATE_LEGEND,
                "source_detail": f"候选 {len(posts_out)} 条 (首领即计费: 本次计费 {n_bill} 条"
                                 + (f", 免费条目 {n_takeover} 条不计费 "
                                    "(他端未评领回 / 已计费回池重领)" if n_takeover else "")
                                 + (f", {n_skip_nobody} 条因池中已无正文被清理" if n_skip_nobody else "")
                                 + f"); 评分/重复查看/导出不计费",
                "subscription_id": subscription_id, "product": sub[1],
                # G5 (2026-09-19): 原文案**无条件**说"候选含系统预评分", 而实测
                #   sub371 的 5197 条 new 候选 score 全 0 / intent 全 unknown ——
                #   文案与数据直接打架 (同一响应里 reason 自己写着"候选（未预评分）")。
                #   现在按**本批真实情况**二选一: 有分才说含预评分, 没分就直说没有。
                "score_note": (
                    "本批候选**无系统预评分** (score=null, prescored=false) —— "
                    "服务端只做关键词匹配入池、不打分; 请用你自己的 LLM 判定后回传 "
                    "vibe_submit_score"
                    if _n_prescored == 0 else
                    f"本批 {_n_prescored}/{len(posts_out)} 条候选含系统预评分(参考); "
                    "其余 score=null 表示未预评分。请统一用 vibe_submit_score 回传你的评分"),
                "prescored_items": _n_prescored,
                # 2026-10-18 (客户实测): 用户读遍文档也不知道帖子赞数在哪 —— `score` 被系统
                #   相关度占用了名字, 真正红迪赞数在 heat_score/heat_comments, 且从没写进文档。
                #   这里显式说清两者不同义 + 快照口径, 免得再把 heat_score 当成"又是系统分"。
                "heat_note": ("heat_score / heat_comments = 这条帖在 Reddit 的赞数/评论数 "
                              "(取自 Reddit 档案的**首次抓取快照**; 服务端会用有限的后台预算"
                              "按**榜上名次**刷新其中一部分, 所以榜头的数比榜尾准)。"
                              "它是**历史热度**、不是实时榜, 也**不是**系统相关度 —— "
                              "score 才是系统 0-100 参考分 (null = 未预评分)。"
                              "要看某个 sub 按赞数排的整榜, 用 vibe_sub_top_posts"
                              "(要现在准的数就传 refresh=true)"),
                "skipped_no_body": n_skip_nobody,
                # 2026-09-2x (严格盲测): limit 超档位会被夹到 max_results, 原来只体现在
                #   count 上 —— 现在显式回显, 免得 agent 以为"库里没货"。
                "requested_limit": int(limit or 0),
                "limit_applied": fetch_n,
                "limit_clamped": bool(int(limit or 0) > cap),
                # 2026-09-2x: 判定口径缺失提示 (只在缺失时出现; 见 _sd_gap_fields)
                **_sd_gap_fields(conn, subscription_id),
                # 目标语言 (防漂移): agent 写供需/草稿都照它
                **_lang_fields(conn, subscription_id),
                # 阶段进度: 本轮领了 N 条 → 待评分 M 条 → 交回后还能领 K 条
                **_intake_progress_fields(conn, key, sub_ids=[subscription_id],
                                          claimed_now=len(posts_out)),
                "billing": {
                    "claimed_batch": len(posts_out),
                    # 2026-09-2x (干净 agent 实测): billable_items 与 free_items 同时=13
                    #   被读成自相矛盾 —— 因为 billable_items 的语义是"**首次领取**条目数
                    #   (计费基数)", 不是"要收钱的条数"。这里补 charged_items (真收钱),
                    #   并用 billing_note 一句话讲清三个口径。
                    "billable_items": n_bill,
                    "charged_items": max(0, n_bill - int(_split["free_items"] or 0)),
                    "takeover_items": n_takeover,
                    "free_items": _split["free_items"],
                    "currency": cur_code,
                    "charge": _charge,
                    "charge_usd": (_charge if cur_code == "usd" else 0.0),  # 兼容旧字段
                    "claimed_this_month": month_claimed + n_bill,
                    "claimed_quota": lim["claimed_quota"],
                    "over_price_per_1k": over_price_cur,
                    "daily_used": today_claimed + n_bill,
                    "daily_cap": lim["daily_delivery_cap"],
                    "wallet": round(wallet_amt - _charge, 6),
                    "wallet_usd": round(wallet_usd - (_charge if cur_code == "usd" else 0.0), 6),
                    "billing_note": ("billable_items = 本次**首次领取**条目数 (计费基数, "
                                     "含额度内免费的那些); free_items = 其中额度内免费的条数; "
                                     "charged_items = 真正从钱包扣钱的条数 (= 前者-后者); "
                                     "takeover_items = 他端已计费、本次免费领回的条数"),
                    "policy": ("按首次领取条目计费; 超出含额度按 "
                               f"{'¥' if cur_code == 'cny' else '$'}/千条从该币种钱包扣 "
                               "(usd=Creem钱包 / cny=微信钱包); 每日上限超出顺延次日 (不丢货)")},
                "order_by": _lo.ORDER_BY,
                "order_by_keys": _lo.ORDER_KEYS,
                "order_note": _lo.order_note(len(posts_out), _n_subs_batch),
                "source_note": src_note},
                "cost_usd": _charge}
    finally:
        conn.close()


def pool_count_after(conn, sub_id):
    """辅助: 获取池中剩余 new 数"""
    return conn.execute(
        "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='new'",
        (sub_id,)).fetchone()[0]


def sub_pool_stats(conn, api_key: str) -> dict:
    """订阅线索库存统计 (2026-09-03 — 工作台状态模型: 前端分待领/待评分/
    相关/不相关四区, 数字必须来自后端真实库存, 非本地会话猜测).

    返回 {sub_id: {"new": n, "sent": m, "delivered": x, "rejected": y}}
    一次 GROUP BY 覆盖全部订阅 — list_subs/leads 复用.
    """
    out: dict[int, dict[str, int]] = {}
    # P2: 不可交付标记行从**待领库存** (status='new') 里剔除 —— 否则工作台会显示
    #   "待领 N 条"却永远领不出来。**历史桶 (sent/delivered/rejected) 不动**:
    #   它们是"发生过什么"(其中 1 条 bot 评论存量已交付并计费), 抹掉就是篡改交付史。
    rows = conn.execute(
        "SELECT sub_id, status, COUNT(*) FROM lead_pool "
        "WHERE api_key=? AND (status <> 'new' OR " + NONDELIVERABLE_FILTER + ") "
        "GROUP BY sub_id, status", (api_key,)).fetchall()
    for sub_id, status, n in rows:
        d = out.setdefault(int(sub_id or 0), {"new": 0, "sent": 0, "delivered": 0, "rejected": 0})
        st = str(status or "")
        if st in d:
            d[st] = int(n)
        else:
            d["other"] = d.get("other", 0) + int(n)
    return out


def _kw_playbook() -> dict:
    """好词范例库 (2026-10-15 owner 定调) —— 取 vibe-dollar 自订阅的沉淀词做法。

    实测依据: 匹配是 `websearch_to_tsquery` 的**隐式 AND**, 词越长/越像产品说明书,
    命中越接近 0 (product 461: 4,125 篇语料, 24 词仅 21 条命中, 21 词零命中)。
    范例来自 product 139 (vibedollar 自订阅, monitor 沉淀态, 累计入池 4,813)。
    取不到就返回空 dict (绝不抛)。
    """
    try:
        from vibedollar_v2.pipeline import product_match as _pm
        return _pm.KW_PLAYBOOK
    except Exception:  # noqa: BLE001
        return {}


def _keyword_health_for(sub_id: int, conn) -> dict:
    """2026-10-15 (owner 定调): 词表体检的统一出口 —— **零命中词上报 + 好词范例**。

    挂在三个 agent 必经的出口上 (`vibe_keywords` / `vibe_sub_health` /
    `vibe_keyword_add_batch` 的返回), 让 agent 每次看词表都能立刻知道:
    "哪些词在当前语料里一条都没命中, 以及好词长什么样"。

    成本: 实时 FTS 逐词 (实测 ~32ms/词, 封顶 60 词)。任何异常都降级成 {}, 绝不
    影响主工具返回。
    """
    try:
        from vibedollar_v2.pipeline import product_match as _pm
        return _pm.keyword_health(conn, sub_id)
    except Exception as e:  # noqa: BLE001 — 体检是辅助信息, 不能拖垮主流程
        try:
            from vibedollar_v2.pipeline import product_match as _pm
            return {"err": str(e)[:120], "playbook": _pm.KW_PLAYBOOK}
        except Exception:  # noqa: BLE001
            return {"err": str(e)[:120]}


def _sub_yield_health(conn, sub_id: int, api_key: str,
                      max_stock_probe: int = 12) -> dict:
    """本订阅各 sub 的**实际产出**统计 (2026-10-15, owner:「看词和 sub 的命中率」)。

    把"零产出的 sub"分成两类 —— 这是本函数存在的全部意义, 因为它直接指向**不同动作**:
      · **库里有料** (如 duolingo 804 篇) → 词没覆盖这个社区的用语 → **改词**
      · **库里没料** (0)                  → 该 sub 根本没被取货     → **换 sub**

    两个出口 (同一份实现, 不重复计算):
      · `vibe_leads.yield_health.subs`  —— 领贴时 (含 peek 免费通道)
      · `vibe_sub_health.sub_yield`     —— 体检时

    成本: 2 条聚合 + 对零产出 sub 的**封顶**库存探测 (逐个走 idx_post_sub_lower, ~18ms/个
    —— 用 `LIMIT 2001` 包一层, 只为回答"有没有/多不多", 不需要精确总量)。
    """
    yld = {str(s or "").lower(): int(n or 0) for s, n in conn.execute(
        "SELECT COALESCE(subreddit,''), COUNT(*) FROM lead_pool "
        "WHERE sub_id=? AND api_key=? GROUP BY 1", (sub_id, api_key)).fetchall()}
    subs = [str(s) for (s,) in conn.execute(
        "SELECT sub FROM product_sub_list WHERE sub_id=? ORDER BY sub", (sub_id,)).fetchall()]
    zero_subs = [s for s in subs if yld.get(s.lower(), 0) == 0]
    stock: dict = {}
    for s in zero_subs[:max_stock_probe]:
        try:
            stock[s] = int(conn.execute(
                "SELECT count(*) FROM (SELECT 1 FROM post_store "
                "WHERE lower(sub)=? LIMIT 2001) t", (s.lower(),)).fetchone()[0] or 0)
        except Exception:  # noqa: BLE001
            stock[s] = -1
    return {
        "total": len(subs),
        "yielded": len(subs) - len(zero_subs),
        "zero_yield_n": len(zero_subs),
        "zero_yield": zero_subs[:8],
        "zero_yield_stock": stock,      # {sub: 封顶库存(2001)}; -1 = 查询失败
        "stock_probed": len(stock),
        "best": [{"sub": s, "leads": yld.get(s.lower(), 0)}
                 for s in sorted(subs, key=lambda x: -yld.get(x.lower(), 0))[:5]],
    }


def _leads_yield_health(conn, sub_id: int, api_key: str,
                        max_stock_probe: int = 12) -> dict:
    """2026-10-15 (owner 定调): **领贴时的产出体检** —— 词命中 + sub 产出。

    owner 原话:「agent 领贴的时候会看到词和 sub 的命中率, 然后去优化关键词」——
    领完贴(或发现没货)时, agent 必须能当场看到「哪些词一条没命中 / 哪些 sub 一条
    没产出」, 才能回头改词表或换 sub 面。这是 `keyword_health` 的**领贴侧对应物**。

    为什么不直接复用 keyword_health 的实时 FTS 版:
      · `vibe_leads` 是**秒回**工具, 实时 FTS 实测 ~32ms/词 × 60 词 ≈ 2s, 太重;
      · 而**领贴时词表已跑过若干轮** —— `product_keywords.hit_count` 就是"实际跑出来
        的真相"。实测 461: `hit_count=0` 的 18 个词, 与实时 FTS 判定 **完全一致**
        (18/24), 所以用历史列即可, 零额外 FTS 成本。
      · 刚写完词要"立刻反馈"仍走 `vibe_keyword_add_batch` 的实时 FTS 版, **两者判级同源**。

    成本: 3 条廉价聚合 + 对零产出 sub 的封顶库存探测 (≤ max_stock_probe 个, 实测 ~18ms/个)。
    任何异常降级成 {}, **绝不影响领贴主流程**。
    """
    out: dict = {"keywords": {}, "subs": {}, "advice": ""}
    try:
        # ── ① 词维度: 已跑过的**真实**命中数 (不跑实时 FTS) ────────────────
        rows = conn.execute(
            "SELECT kw, COALESCE(hit_count,0), COALESCE(query_count,0) "
            "FROM product_keywords "
            "WHERE product_id=(SELECT product_id FROM product_subs WHERE id=?) "
            "AND status IN ('active','monitor') "
            "ORDER BY COALESCE(hit_count,0) ASC, kw", (sub_id,)).fetchall()
        ran = [(str(k), int(h)) for k, h, q in rows if int(q) > 0]
        # zero 按**词长降序**: 越长的词越该被砍成 2~3 个短词 —— 直接给出改动优先级。
        zero = sorted([k for k, h in ran if h == 0], key=lambda s: -len(s))
        # top 只列**真有命中**的 (否则短词表时会把 0 命中词也排进来, 变噪音)
        top = sorted([x for x in ran if x[1] > 0], key=lambda x: -x[1])[:5]
        out["keywords"] = {
            "total": len(rows),
            "ran": len(ran),                      # 至少跑过一轮
            "never_ran": len(rows) - len(ran),    # 刚加/还没轮到 → 下轮见分晓
            "zero_hit_n": len(zero),
            "zero_hit_pct": round(100.0 * len(zero) / len(ran), 1) if ran else 0.0,
            "zero_hit": zero[:8],                 # 该改的就是这些
            "top": [{"kw": k, "hit": h} for k, h in top],
        }

        # ── ② sub 维度: 每个 sub **实际贡献**了多少候选 (实现见 _sub_yield_health) ──
        out["subs"] = _sub_yield_health(conn, sub_id, api_key, max_stock_probe)

        # ── ③ 合成**可执行**建议 (与 keyword_health 判级口径同源) ──────────
        kh, sh = out["keywords"], out["subs"]
        if not rows:
            out["advice"] = ("还没有关键词 → 用 vibe_keyword_add_batch 写 3~5 个"
                             "**用户口语问句** (如 'how to get first customers')。")
        elif kh["ran"] >= 3 and kh["zero_hit_pct"] >= 60:
            out["advice"] = (
                "%d/%d 个词**零命中** → 词写成了产品功能描述。改成用户口语问句最有效"
                "(见 KW_PLAYBOOK.good_examples, 如 'how to learn vocabulary' / "
                "'vocabulary while reading'); 长词拆成 2~3 个短词。"
                % (kh["zero_hit_n"], kh["ran"]))
        elif sh["total"] and sh["zero_yield_n"] > sh["total"] * 0.5:
            with_stock = [s for s, v in (sh.get("zero_yield_stock") or {}).items()
                          if isinstance(v, int) and v > 0]
            out["advice"] = (
                "%d/%d 个 sub **至今 0 产出**%s → 先按 zero_yield_stock 区分: "
                "**库里有料的改词**(词的问题)、**库里没料的换 sub** "
                "(vibe_sub_catalog 挑 in_pool=true)。"
                % (sh["zero_yield_n"], sh["total"],
                   "（其中 %d 个库里有料 —— 问题在词不在 sub）" % len(with_stock)
                   if with_stock else "（多为库内没料）"))
        else:
            out["advice"] = ("词与 sub 产出正常 (零命中词 %d/%d, 零产出 sub %d/%d)。"
                             % (kh["zero_hit_n"], kh["ran"],
                                sh["zero_yield_n"], sh["total"]))
    except Exception as e:  # noqa: BLE001 — 体检是辅助信息, 不能拖垮领贴
        return {"err": str(e)[:120]}
    return out


def _lead_quality(conn, sub_id: int) -> dict:
    """P2 (2026-09-18): 本订阅的**评论候选质量概览** (不可交付标记分布)。

    为什么放在 vibe_sub_health: 交付健康不只看"有多少条", 还要看"这些条能不能交付"。
    bot/样板/完全重复正文的存量行被标记为不可交付 (nondeliverable_reason, 见
    pipeline/comment_guard) —— 标记后它们不再计入库存、也领不出来, 但**没有删行**,
    所以必须有一个只读出口让客户/运维看见"被挡住了多少、为什么"。
    成本: 一条 sub_id 的 GROUP BY (与同函数其它 COUNT 同量级, 不 join comment_store)。
    """
    from vibedollar_v2.pipeline.comment_guard import label_zh
    out = {"comment_candidates": 0, "flagged": 0, "by_reason": {},
           "labels_zh": {}, "note": ""}
    try:
        rows = conn.execute(
            "SELECT COALESCE(nondeliverable_reason,''), COALESCE(kw_type,''), COUNT(*) "
            "FROM lead_pool WHERE sub_id=? GROUP BY 1, 2", (sub_id,)).fetchall()
    except Exception:  # noqa: BLE001 — 老库无列 → 返回空概览, 不影响健康查询
        out["note"] = "列不可用 (老库尚未迁移 nondeliverable_reason)"
        return out
    for reason, ktype, n in rows:
        n = int(n or 0)
        if ktype == "comment":
            out["comment_candidates"] += n
        if str(reason or ""):
            out["flagged"] += n
            out["by_reason"][str(reason)] = out["by_reason"].get(str(reason), 0) + n
    for r in out["by_reason"]:
        out["labels_zh"][r] = label_zh(r)
    out["note"] = ("flagged = 不可交付标记行 (bot 作者 / bot 样板正文 / 完全相同正文的"
                   "重复条目); 它们 0 计费、不进库存、领不出来 —— 存量用标记, **不删行**。"
                   "入池侧已按同一口径拦截, 新增不应再出现。")
    return out


@mcp.tool()
def vibe_score(
    scores: "list[dict] | None" = None,
    override: bool = False,
    discuss: bool = False,
    limit: int = 10,
    respond_id: int = 0,
    response: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """v3.1 评分回传 (用户定稿): 对候选评分, relevant 才计费进交付。

    [批量] (2026-09-2x, §11.8-5 owner 选 (b)): **一次调用回传 N 条** —— 推荐路径。
      · 诚实口径: 本工具**从 v3.1 起签名就是 scores: list[dict]** —— 一次传 N 条
        一直支持, app 端也一直是一次调用回传整批。"1 条 1 次调用"发生在 **agent
        客户端**(逐条调), 是**用法**问题, 不是服务端缺能力 (旧文档没把批量写成
        推荐路径, 于是 LLM 客户端很自然地逐条调)。
      · pipeline 桶 (free 10 / starter 20 / pro 40 每分钟) 按**调用**计数:
        **一次调用 = 1 个 token, 与内含多少条无关** → 领 20 条 + 一次评 20 条
        = **2 次 pipeline 调用** (不是 21 次)。
      · **单次上限** max_batch = 100 条 (env VIBE_MAX_SCORES_PER_CALL 可覆盖;
        100 与"待评分"清单上限对齐, 且 >= 任何档位单次领取上限 free20/starter30/pro50)。
        超限**整单拒绝 —— 一条都不写**, 返回结构化错误:
          {"ok": false, "code": "batch_too_large", "max_batch": 100, "got": 137,
           "suggested_calls": 2, "partial": false, "bucket": "pipeline",
           "bucket_note": "...本次调用仍占 1 个 pipeline token...", "hint": "..."}
      · **逐条结果互不影响**: 某条非法 (verdict 写错 / id 不存在 / 未领取 / 已评分)
        只让**那一条**进 errors, 其余照常落库 (返回 passed/rejected/errors/items)。
        errors[i] 带 index (在入参数组里的 0 基位置) + code + err ——
        **不要**因为 errors 非空就以为整批失败: 按 index/id 挑出坏条目单独重发即可。
        code 值域: bad_item / bad_id / bad_verdict / not_yours / not_claimed /
        already_scored / expired / closed / internal。

    推荐用法 (复制即用 —— 领 N 条 + 一次回传 = **2 次** pipeline 调用):
      # (1) 一次领 N 条
      leads = vibe_leads(subscription_id=SID, limit=20)
      # (2) 一次回传 N 条 (scores 是数组, 一次塞满)
      scores = [{"id": l["id"],
                 "verdict": "relevant" if is_buyer(l) else "irrelevant",
                 "score": 90,                # 0-100, 可选
                 "reason": "为什么这样判"}    # <=800 字, 可选但强烈建议
                for l in leads["leads"]]
      r = vibe_submit_score(scores=scores)
      # r = {"ok": true, "passed": 12, "rejected": 8, "overridden": 0, "marked": 0,
      #      "errors": [], "quota_used": 41, "quota_limit": 0,
      #      "items": [{"id": 881, "verdict": "relevant", "delivered_id": 3477}, ...],
      #      "batch": {"submitted": 20, "max_batch": 100, "calls": 1,
      #                "bucket": "pipeline", "bucket_tokens": 1}}

    scores 格式 (用户 agent 用自己的 LLM 评分后按此回传, **一次可传 N 条**):
      [{"id": 候选id, "verdict": "relevant|irrelevant",
        "score": 0-100, "reason": "简短理由",
        "confidence": 0.0-1.0  # 可选: **你自己算的判定置信** (见下),
        "outcome": "valid|invalid|contacted"  # 可选, 见下,
        "lead_id": 兼容别名 == id  # 可选 (vibe_export_leads/文档里同一条线索叫 lead_id)},
       {...第二条...}, ...]

    confidence (2026-09-21, 原则「模型层分工」第 4 条): 判定置信由**调用方**自己算好回传
      (例: 用 Jev/TypeSafe 的 Noul 概率, 传 |p-0.5|*2; 或用 Score 的 confidence)。
      服务端**只存不用** —— 不据它改 verdict/score, 不做任何自动决定, 不参与计费;
      缺省不传 = 与改动前完全一致 (向后兼容)。它只是让「机器判的有多确定」可见、可审计。

    outcome (**可选**, 2026-09-15 新增): 结果标记并入本次调用。
      此前结果标记要另打一次 vibe_mark_leads, 而评分是强制的(不解锁下一批)、
      标记不是 → 实测真实客户 618 行交付只标记过 5 条, outcome 常年为空,
      导致词级 valid/invalid/contacted 面板全零、词降权闭环不触发。
      现在: verdict=relevant 的条目若同时给 outcome, 服务端**顺手**把该交付行
      标记掉 (等价于对 delivered_id 调用一次 vibe_mark_leads)。
      **不传 outcome → 行为与改动前完全一致**(纯增量, 老客户端不受影响)。
      响应 marked = 本次标记成功条数; unmarked_delivered = 你仍有待标记的
      交付行数 (>0 表示下次请对相应 delivered_id 补传 outcome)。
    - relevant: 计月配额 1 条 → 进 delivered_log (交付列表)
    - irrelevant: 记反馈 → 每日聚合为该候选关联词的 avg_score 降权分信号
      (vibe_keywords 可读 — avg_score 越低 = 该词被标不相关的候选越多);
      词是否退役由 agent 决定 (vibe_keyword_remove)。服务端不做自动降权执行。
    - 候选本身免费 (vibe_leads 不扣费)。评分请先读 vibe_leads 返回的
      body 正文 (不是只看 title) — 判断依据越完整, 你的词表越准。

    override (2026-09-11 §13 跨端模型, owner 定调「两端重复以 app 为准」):
      默认 False = 只受理 status='sent' (老行为, 已判过的报错不重复评分)。
      置 True 时受理已判过的 delivered/rejected 并**以本次判定为准**:
        - irrelevant→relevant: 改判 delivered + 补写 delivered_log
        - relevant→irrelevant: 改判 rejected + **删除 delivered_log 该行**
          (交付账/月额度统计是数 delivered_log 的, 删了自动回正)
      用于人工在 app 端对 agent 已判过的候选做最终裁定 (人工优先)。
      响应 overridden = 本次被覆盖的条数 (0 = 无覆盖)。

    items (2026-09-12): 逐条结果 [{id: lead_pool.id, verdict, delivered_id}]。
      delivered_id = 该条在 delivered_log 的行 id (irrelevant/营销账号 → None)。
      app 端判完后本地插入"相关线索"行必须用 delivered_id —— 详情取正文与结果
      标记都按 delivered_log.id 定位; 误用 lead_pool.id 会导致正文取不到且标记无效。
      与上面的 outcome 字段配合: 传了 outcome 就用这里的 delivered_id 落标记,
      客户端**不需要**再单独调一次 vibe_mark_leads。
    batch (2026-09-2x): 本次调用的**桶回执** ——
      {"submitted": 入参条数, "max_batch": 100, "calls": 1,
       "bucket": "pipeline", "bucket_tokens": 1, "note": "..."}。
      bucket_tokens=1 是**契约** (不是估算): 一次调用吃 1 个 pipeline token,
      不论 submitted 是 1 还是 100。
    errors (逐条, **不吞**): [{"index": 0基位置, "id": 候选id, "code": "...",
      "err": "为什么失败"}] —— 与 items/passed/rejected 是**同一批**语义:
      errors 里的条目**没有**落库, 其余条目**已**落库。部分成功是**逐条**粒度;
      唯一"整单失败"是超上限 (code=batch_too_large, partial=false)。
    """

    # 2026-10-19: 双向评分交互（原 vibe_score_discuss）并入。
    #   传 discuss=True / respond_id / response 任一 -> 走分歧查看/回应（免费）；
    #   否则走评分回传（relevant 才计费，逻辑原样没动）。
    if discuss or int(respond_id or 0) or (response or "").strip():
        return _score_discuss_impl(limit, respond_id, response, headers)
    if not scores:
        return _err("提交评分需要 scores",
                    "pass scores=[{id, relevant, ...}], or discuss=True to view disputes")

    key = _require_auth_pipeline(headers)
    # 2026-09-2x (§11.8-5 owner 选 (b)): **批量上限** —— 在开库/写库**之前**整单
    # 拒绝, 所以不存在"部分落库"这种中间态。注意限流已在上面计过 1 个 pipeline
    # token (一次调用 = 1 个 token, 与条数无关): 超限被拒也仍是那 1 个 token。
    _max_batch = _sb.max_scores_per_call()
    _n_submitted = len(scores or [])
    if _n_submitted > _max_batch:
        return _sb.batch_too_large_error(_n_submitted, _max_batch)
    # 逐条归一提前做 (纯函数, 不碰 DB; 见 pipeline/score_batch.py): 非法条目
    # (bad_item/bad_id/bad_verdict) 在这里就进 errors 并带 index —— 一条写坏
    # **不拖垮整批**, 也不吞错 ("哪条失败要说清哪条")。
    _ok_items, _parse_errors = _sb.parse_scores(scores)
    conn = _init_db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    # R19 (2026-08-26): 配额行锁 — used 先读后写 (PG 同 key 并发双请求
    # 都读到 used=9/配额10 → 超计免费). 事务内先 UPDATE api_keys 获行锁
    # → 同 key 并发评分串行 (锁持到 commit) → used 计数准确 (SQLite
    # 写锁天然串行 — 行为不变)
    conn.execute("UPDATE api_keys SET last_active_at=? WHERE api_key=?", (now, key))
    passed, rejected, overridden, marked = 0, 0, 0, 0
    # 解析期错误 (bad_id/bad_item/bad_verdict) 先入列 —— 它们没有 index 之外的
    # 副作用, 也不占 passed/rejected。
    errors: list[dict] = list(_parse_errors)
    # 2026-09-12: 逐条回传交付行 id (见下方 items 注释) — app 端要用它
    items: list[dict] = []
    _prog: dict = {}   # 2026-09-2x: 阶段进度 (owner: 回执要带完成程度 + 下一步)
    try:
        # 月配额 (relevant 才消耗)
        tier_row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'",
            (key,)).fetchone()
        if not tier_row:
            return _err("invalid API key: 请检查 Authorization header 是否正确，或调用 vibe_recover_key 找回（验证码发送到注册邮箱）", "check the Authorization header or use vibe_recover_key to get a new key")
        tier = tier_row[0]
        quota_str = TIER_LIMITS.get(tier, TIER_LIMITS["free"])["delivered_scope"]
        qty = 0
        if quota_str.endswith("/mo"):
            qty = int(quota_str.split("/")[0])
        elif quota_str == "demo":
            # 2026-08-20 用户定稿: free demo = 月交付上限 30 条 (非单次 max_results)
            qty = FREE_MONTHLY_CAP
        else:
            qty = 0
        month_prefix = time.strftime("%Y-%m")

        # 归一/校验已在 _sb.parse_scores 里做完 (纯函数, 见函数开头): 这里只跑
        # **合法**条目, 且每条独立 try —— 单条异常只影响那一条。
        for s in _ok_items:
            try:
                lid, verdict = s["id"], s["verdict"]
                uscore, reason = s["score"], s["reason"]
                # 校验候选归属 (2026-08-20 6.4 修复: 只受理已领取 sent;
                # new=未领取池中候选 — id 探测不可清空候选池)
                # 2026-09-11 (§13 owner 定调「两端重复以 app 为准」): override=True
                # 时也受理已判过的 delivered/rejected, **人工判定覆盖且回滚交付账**。
                lead = conn.execute(
                    "SELECT sub_id, url, title, subreddit, kw, status, COALESCE(body,''), "
                    "COALESCE(comment_id,''), COALESCE(kw_type,'') "
                    "FROM lead_pool "
                    "WHERE id=? AND api_key=? AND "
                    + ("status IN ('sent','delivered','rejected')" if override
                       else "status='sent'"),
                    (lid, key)).fetchone()
                if not lead:
                    # 2026-08-20 Review P1-2: 区分状态提示 (已评分 vs 未领取 vs 过期)
                    owned = conn.execute(
                        "SELECT status FROM lead_pool WHERE id=? AND api_key=?",
                        (lid, key)).fetchone()
                    if owned:
                        st = owned[0]
                        if st in ("delivered", "rejected"):
                            code = "already_scored"
                            err = "该候选已评分处理过 (不可重复评分; 人工覆盖请带 override)"
                        elif st == "expired":
                            code = "expired"
                            err = "该候选已过期 (超 7 天未评分, 不再处理)"
                        elif st == "closed":
                            # C5: 领取时语料池里已无正文 → 未交付即清理 (未计费)
                            code = "closed"
                            err = ("该候选已清理 (领取时语料池中已无正文, 未交付未计费) — "
                                   "无法评分")
                        else:
                            code = "not_claimed"
                            err = "尚未领取该候选 — 请先通过 vibe_leads 领取后再评分"
                    else:
                        code = "not_yours"
                        err = "not found / not yours"
                    # 2026-09-2x: 逐条归因 —— index(位置) + id + code + err。
                    # 客户端按 index/id 挑出坏条目单独处理, **其余条目照常落库**。
                    errors.append({"index": s["index"], "id": lid,
                                   "code": code, "err": err})
                    continue
                _prev_status = (lead[5] or "sent")
                # 覆盖 = 带 override 且**判定真的翻转** (delivered↔rejected);
                # 重复同一判定不算覆盖 (接受但无副作用, 便于幂等重放)
                _prev_verdict = ("relevant" if _prev_status == "delivered"
                                 else "irrelevant" if _prev_status == "rejected"
                                 else "")
                _is_override = bool(override and _prev_verdict
                                    and _prev_verdict != verdict)
                # 评分反馈记录 (回灌用) — override 也照记 (agent 的与人的各一条, 可审计)
                conn.execute(
                    "INSERT INTO scoring_feedback (api_key, sub_id, lead_id, url, "
                    "user_verdict, user_score, user_reason, kw, scored_at, "
                    "sys_verdict, replied_at, reply, user_confidence) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (key, lead[0], lid, lead[1], verdict, uscore, reason,
                     lead[4] or "", now,
                     # 2026-09-14 (§13.12 第 3 步): 显式置空 —— 原先省略这两类列,
                     # 吃到被多重转义污染的默认值 (实测 2 字节的 '') → 一致性审计
                     # 把它们误判成"系统已评分且与用户不一致" (22,776 行假分歧)。
                     "", "", "",
                     # 置信: 原样存 (None 也存 None) —— 服务端不解释、不使用
                     s.get("confidence")))
                _mkt = conn.execute(
                    "SELECT is_marketing FROM api_keys WHERE api_key=?",
                    (key,)).fetchone()
                _is_mkt = bool(_mkt and _mkt[0])
                if verdict == "relevant":
                    # 2026-09-10 计费定稿: 计费点已移至 vibe_leads (按**首次领取**条目);
                    # 评分回传不再计费 — 纯反馈信号 (docs/billing-spec-20260910.md)
                    conn.execute(
                        "UPDATE lead_pool SET status='delivered', delivered_at=?, "
                        "score=?, reason=? WHERE id=?",
                        (now, uscore, reason, lid))
                    # 2026-08-24 管线 v3: 北极星隔离 — 营销账号评分不写 delivered_log
                    _dl_id = None
                    if not _is_mkt:
                        from vibedollar_v2.pipeline.metrics import (
                            post_id_from_url, delivered_body)
                        _pid = post_id_from_url(lead[1])
                        # 2026-09-15: 交付快照**不再只信 lead_pool.body**。
                        #   `lead_pool` 里 status='new' 的候选按 C5 设计**不存正文**
                        #   (领取时才附着), 所以 lead[6] 为空时快照会永久留空。
                        #   实测 2026-09 有 5 行如此 —— 而 post_store 里其实有正文:
                        #   属"没去别的表取", 不是数据不存在 (与 09-12「弹窗正文都是空」同因)。
                        #   这里复用详情侧同一条多源回退: lead_pool → post_store → comment_store。
                        _snap = lead[6] or ""
                        # 2026-09-18 (P0-4 修复, 生产实测 A4 FAIL 的证据): comment_id 必须
                        #   **无条件**记下。旧代码只在"正文为空"时才调 delivered_body(..., want_id=True),
                        #   而 C5 在**领取时**已把评论正文写进 lead_pool.body → 该分支永不进入
                        #   → _cid 恒空 → 清理侧 NOT EXISTS(d.comment_id=cm.comment_id) 失效,
                        #   真实交付过的评论照样被 cleanup 删掉 (实测 D3)。
                        _is_comment = (lead[8] or "") == "comment"
                        _cid = (lead[7] or "") if _is_comment else ""
                        if not _snap.strip():
                            try:
                                _snap, _src, _cid2 = delivered_body(
                                    conn, key, lead[0], lead[1], _url_hash(lead[1]),
                                    want_id=True)
                                if not _cid:
                                    _cid = _cid2 or ""
                            except Exception:  # noqa: BLE001 — 取正文失败不该阻断交付
                                _snap = ""
                        conn.execute(
                            "INSERT OR IGNORE INTO delivered_log "
                            "(api_key, url, url_hash, title, subreddit, ts, sub_id, "
                            " body, post_id, comment_id, outcome, marked_at, last_revisit) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (key, lead[1], _url_hash(lead[1]), lead[2] or "",
                             lead[3] or "", now, lead[0], _snap, _pid, _cid,
                             # 2026-09-14 (§13.12 第 3 步): 这三列原先省略 → 吃到
                             # 被多重转义污染的默认值 (实测 369 行 outcome/marked_at、
                             # 368 行 last_revisit 写成 2 字节的 ''), 而"未标记"应是空串。
                             "", "", ""))
                        # 老行 (同 url 已存在) 快照为空 → 补上 (交付正文的唯一可靠副本)
                        if _snap:
                            conn.execute(
                                "UPDATE delivered_log SET body=?, post_id=?, comment_id=? "
                                "WHERE api_key=? AND sub_id=? AND url=? "
                                "AND COALESCE(body,'')=''",
                                (_snap, _pid, _cid, key, lead[0], lead[1]))
                        # 2026-09-2x: 按**订阅**回查 (原来只按账号+url —— 同账号第二个订阅
                        #   会拿到别的订阅那一行, delivered_id 串号)
                        _r = conn.execute(
                            "SELECT id FROM delivered_log WHERE api_key=? AND sub_id=? "
                            "AND url_hash=?",
                            (key, lead[0], _url_hash(lead[1]))).fetchone()
                        _dl_id = _r[0] if _r else None
                        # 2026-09-15: 结果标记**并入**评分调用。
                        #   背景: 评分是强制的(不解锁下一批), 而结果标记要另打一次
                        #   vibe_mark_leads, 属可选 → 实测真实客户 618 行交付里
                        #   只有 5 条被标记过 (0.8%), outcome 常年为空:
                        #   词级 valid/invalid/contacted 面板全零, F1 降权闭环不触发。
                        #   这里让客户端在**已经要打的这一次调用**里顺手标记,
                        #   摩擦从 2 次调用降到 1 次。
                        #   入参 outcome 是**可选**的: 不传 → 行为与改动前完全一致。
                        _oc = s.get("outcome") or ""  # 已在 parse_score_item 归一
                        if _dl_id and _oc in ("valid", "invalid", "contacted"):
                            try:
                                conn.execute(
                                    "UPDATE delivered_log SET outcome=?, marked_at=? "
                                    "WHERE api_key=? AND id=?",
                                    (_oc, now, key, _dl_id))
                                marked += 1
                            except Exception:  # noqa: BLE001
                                # 标记失败**绝不影响**评分落库 (评分是主链路)
                                pass
                    # 2026-09-12 交付行 id 回传: app 判完后会本地插入一行"相关线索",
                    # 那一行必须带 **delivered_log.id** —— 详情取正文
                    # (vibe_get_delivered) 与结果标记 (vibe_mark_leads) 都按
                    # delivered_log.id 定位; 用 lead_pool.id (前端原来的做法) 在
                    # 交付表里查不到 → 弹窗正文永远"（无正文）"、标记静默
                    # updated=0。两个 id 空间完全不相交 (lead_pool 百万级 /
                    # delivered_log 几千级), 所以是必现而非偶发。
                    items.append({"id": lid, "verdict": "relevant",
                                  "delivered_id": _dl_id})
                    passed += 1
                else:
                    # irrelevant: 标记 rejected + 回灌 (词降权由后台消费)
                    # 2026-09-08: 引擎分/理由同步写回 lead_pool (评分语义统一)
                    conn.execute(
                        "UPDATE lead_pool SET status='rejected', delivered_at=?, "
                        "score=?, reason=? WHERE id=?",
                        (now, uscore, reason, lid))
                    # §13 覆盖: relevant→irrelevant 必须**撤回交付账** ——
                    # delivered_log 行删除 (否则交付数/月额度统计虚高; quota_used
                    # 是数 delivered_log 的, 删了自动回正)
                    if _is_override and not _is_mkt:
                        # 2026-09-2x: 只撤回**本订阅**的交付行 (原先按账号+url 删 ——
                        #   同账号另一个订阅的交付会被误删)
                        conn.execute(
                            "DELETE FROM delivered_log WHERE api_key=? AND sub_id=? AND url=?",
                            (key, lead[0], lead[1]))
                    items.append({"id": lid, "verdict": "irrelevant",
                                  "delivered_id": None})
                    rejected += 1
                if _is_override:
                    overridden += 1
            except Exception as e:  # noqa: BLE001
                # 单条内部异常: 只标记这一条 (带 index), 不影响其余条目落库。
                errors.append({"index": s.get("index"), "id": s.get("id"),
                               "code": "internal", "err": str(e)[:80]})
        conn.commit()
        used_after = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? AND ts LIKE ?",
            (key, (time.strftime("%Y-%m") + "%"))).fetchone()[0]
        # 2026-09-15: 该账号**还没标记结果**的交付行数 —— 让客户端(agent)每次评分
        #   都看见"还有多少条没标记", 而不是等它自己想起来。也是北极星采集健康度的
        #   客户端侧留痕 (服务端侧由 ops_check 盯)。
        unmarked_after = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE api_key=? "
            "AND (outcome IS NULL OR outcome='')",
            (key,)).fetchone()[0]
        # 2026-09-2x (owner: "评分交回后还有多少可以领"): 交回这一批**之后**的
        #   阶段进度 —— 本轮交回 scored_now 条, 手上还剩 to_score 条待评分,
        #   清零后还能领 claimable_now 条; next.do 直接给出下一步工具名
        #   (还有待评分 → vibe_submit_score; 清零且可领 → vibe_leads;
        #    都为零 → 进入触达阶段 vibe_outreach_advice)。
        _judged_n = passed + rejected
        try:
            _bids = [x.get("id") for x in items if x.get("id")]
            _bsubs = []
            if _bids:
                _bsubs = [int(r[0]) for r in conn.execute(
                    "SELECT DISTINCT sub_id FROM lead_pool WHERE id IN (%s)"
                    % ",".join("?" * len(_bids)), tuple(_bids)).fetchall() if r[0]]
        except Exception:  # noqa: BLE001
            _bsubs = []
        _prog = _intake_progress_fields(
            conn, key, sub_ids=(_bsubs or None), scored_now=_judged_n,
            delivered_now=passed, batch_n=_judged_n,
            batch_irrelevant_rate=((rejected / _judged_n) if _judged_n else None))
        # 2026-09-22: 循环状态转移落日志 —— 一批可能跨多个订阅, 按 sub 各记一行
        # (读回见 vibe_supply_status.log[]); to_score 取交回**之后**的剩余。
        # _intake_progress_fields 返回 {"progress": {...}} —— to_score 在 progress.todo 里
        _to_score = ((((_prog or {}).get("progress") or {}).get("todo")
                      or (_prog or {}).get("todo")) or {}).get("to_score")
        try:
            _per = {}
            if _bids:
                for _sid2, _n2, _rel2 in conn.execute(
                        "SELECT sub_id, COUNT(*), SUM(CASE WHEN status='delivered' "
                        "THEN 1 ELSE 0 END) FROM lead_pool WHERE id IN (%s) "
                        "GROUP BY sub_id" % ",".join("?" * len(_bids)),
                        tuple(_bids)).fetchall():
                    if _sid2:
                        _per[int(_sid2)] = (int(_n2 or 0), int(_rel2 or 0))
        except Exception:  # noqa: BLE001
            _per = {}
        if not _per:
            _per = {0: (_judged_n, passed)}
        for _sid2, (_n2, _rel2) in _per.items():
            _loop_log("intake_score", True, ("sub%s" % _sid2) if _sid2 else "sub-",
                      "scored=%d relevant=%d rejected=%d to_score=%s"
                      % (_n2, _rel2, max(0, _n2 - _rel2),
                         _to_score if _to_score is not None else "-"))
    finally:
        conn.close()
    _out = {"ok": True, "passed": passed, "rejected": rejected,
            "overridden": overridden,
            # 2026-09-15: 本次通过 outcome 字段顺手标记成功的条数
            "marked": marked,
            "errors": errors, "quota_used": used_after,
            "quota_limit": qty if qty else 0,
            # 2026-09-15: 该账号仍**未标记结果**的交付行数 (>0 时请在 items 里
            #   对相应 delivered_id 补传 outcome: valid/invalid/contacted)
            "unmarked_delivered": unmarked_after,
            "unmarked_delivered_scope": "account",
            "unmarked_delivered_note": ("这个数是**账号口径** (全部订阅合计); 本次涉及的订阅在 "
                                        "progress.todo.to_mark (含 scope 与 id 清单)"),
            # 2026-09-2x: 桶回执 —— 让客户端**看得见**"这次只花了 1 个 pipeline
            # token"(一次调用 = 1 token, 与条数无关)。见 pipeline/score_batch.py。
            "batch": _sb.batch_receipt(_n_submitted, _max_batch),
            # 2026-09-12: 逐条结果 (id=lead_pool.id; delivered_id=交付行 id 或 None)
            # — app 端据 delivered_id 建本地行, 保证详情/标记命中同一行。
            "items": items,
            # e2e 2026-09-09 (问题⑧ 口径澄清): quota_used = 该账号**当月累计**
            # delivered_log 数 (跨订阅, 含本次) — 非本次 passed; 单订阅进度
            # 看 vibe_sub_health 的 delivered_month (订阅级)。
            "note": "一次调用 = 1 个 pipeline token (不论条数, 见 batch); "
                    "errors 是**逐条**粒度 (其余条目已落库), 只有超上限才是整单拒绝; "
                    "quota_used=账号当月累计交付(跨订阅含本次); passed=本次新增; "
                    "overridden=本次人工覆盖条数(override=true 时). "
                    "relevant 计费已入交付列表; irrelevant 已回灌优化"}
    # 2026-09-2x: 阶段进度块 (完成程度 + 下一步) —— 与 outreach_next_step 并存:
    #   后者是上一版只覆盖"该写草稿"的窄口径, 保留为兼容别名 (deprecated)
    _out.update(_prog)
    # 2026-09-2x (owner: "agent 打分以后为什么没有接着给出回复草稿?"):
    #   实测该账号 9 条 agent 交付里只有 1 条有草稿 —— 根因不是能力缺失, 而是
    #   **没人告诉 agent 还有下一步**: 打分只写判定 (lead_pool/delivered_log),
    #   草稿是**另一条腿** (vibe_outreach_advice 的任务书 → 客户侧 LLM 写 → draft= 回传),
    #   而本响应此前对触达一个字都没提。现在把 next step 连同**具体 delivered_id**
    #   一起给出 (agent 不必再查一遍列表), 判完 relevant 就能直接接着写草稿。
    _dids = [x["delivered_id"] for x in items if x.get("delivered_id")]
    if _dids:
        _out["outreach_next_step"] = {
            "why": ("这些线索已判为 relevant 并进入交付列表 —— 但**回复草稿要由你 (agent) 写**"
                    " (服务端零 LLM, 且不再发通用模板: 通用句与线索无关)"),
            "do": ("逐个调 vibe_outreach_advice(delivered_id=<delivered_ids>, include_body=true) "
                   "拿写作任务书 draft_prompt → 用你的 LLM 写成 ≤18 词回复 → 再用同一工具 "
                   "draft=<成稿> 回传; 服务端按同一套规则复核 (≤18 词/无链接/不推销/不承诺代做)"
                   " 并落库, app 的线索卡片会优先显示它"),
            "delivered_ids": _dids,
            "note": "只判分不写草稿 → 该线索在 app 里就是\"暂无草稿\"",
            # 2026-09-2x: 统一收敛到 progress (含阶段/完成程度/下一步);
            #   本字段只保留 delivered_ids 这个独有信息, 新客户端读 progress
            "deprecated": True, "use": "progress",
        }
    return _out


@mcp.tool()
def vibe_submit_score(
    scores: list[dict],
    override: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_score(scores=[...], override=...)。

    计费口径没变：relevant 才计费进交付；override=True 可覆盖已提交的评分。
    """
    return _moved("vibe_submit_score", "vibe_score",
                  {"scores": scores, "override": override})


@mcp.tool()
def vibe_score_discuss(
    limit: int = 10,
    respond_id: int = 0,
    response: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_score(discuss=True) 或 vibe_score(respond_id=...)。

    无 respond_id: 看开放分歧列表；传 respond_id + response: 回应某条分歧。
    """
    return _moved("vibe_score_discuss", "vibe_score",
                  {"discuss": True, "limit": limit,
                   "respond_id": respond_id, "response": response})



def _score_discuss_impl(
    limit: int,
    respond_id: int,
    response: str,
    headers: Mapping[str, str],
) -> dict:
    """v3.1 双向评分交互: 查看/回应你与系统的评分分歧 (标准对齐, 免费)。

    无 respond_id: 返回该用户的开放分歧列表 (你评的 vs 系统参考评的不一致)。
    respond_id + response: 提交你对某条分歧的说明 (标记已回应, 我们据此校准标准)。

    分歧 = 你的评分与系统参考评分不一致 — 我们想理解你的标准,
    这样推送会更符合你的判断 (类似客户回访)。回复免费。

    ⚠️ 2026-09-09 (职责边界): 服务端已零 LLM — 系统参考分 (sys_verdict/
    sys_score) 不再产生 (audit_sample 停用) → 本工具只剩历史旧分歧可查,
    新反馈不再产生新分歧。保留兼容旧调用; 如需"评分质量反馈", 用
    vibe_keywords 的 avg_score/命中统计 (词级聚合) 替代。
    """
    key = _require_auth(headers)
    conn = _init_db()
    try:
        if respond_id and response:
            # 提交校准回复 → resolved (该条分歧不再展示)
            cur = conn.execute(
                "UPDATE scoring_feedback SET reply=?, replied_at=? "
                "WHERE id=? AND api_key=? AND sys_verdict != '' "
                "AND sys_verdict != user_verdict",
                (str(response)[:500], time.strftime("%Y-%m-%d %H:%M:%S"),
                 respond_id, key))
            conn.commit()
            return {"ok": True, "resolved": cur.rowcount > 0,
                    "message": "已记录你的说明，我们会据此校准评价标准" if cur.rowcount else
                    "未找到该分歧 (可能已回应或不存在)"}
        # 开放分歧列表 (未回应的, 抽检后有 sys 评分的)
        rows = conn.execute(
            "SELECT f.id, f.lead_id, f.url, f.user_verdict, f.user_score, "
            "f.user_reason, f.sys_verdict, f.sys_score, "
            "COALESCE(f.reply,'') AS reply "
            "FROM scoring_feedback f "
            "WHERE f.api_key=? AND f.sys_verdict != '' "
            "AND f.sys_verdict != f.user_verdict "
            "ORDER BY f.id DESC LIMIT ?", (key, limit)).fetchall()
        disputes = [{
            "id": r[0], "lead_id": r[1], "url": r[2],
            "user_verdict": r[3], "user_score": r[4], "user_reason": r[5] or "",
            "sys_verdict": r[6], "sys_score": r[7],
            "status": "resolved" if r[8] else "open", "reply": r[8],
        } for r in rows]
        return {"ok": True, "disputes": disputes, "count": len(disputes),
                "note": "分歧=你的评分与系统参考不一致; respond_id+response 可提交你的说明"}
    finally:
        conn.close()


@mcp.tool()
def vibe_list_subs(headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """【已合并 2026-10-19】改用 vibe_subs()。

    订阅列表、每条订阅的线索统计（new/sent/delivered/rejected）、以及逐 sub 命中统计，
    现在都在 vibe_subs 的同一个返回里 —— 不需要再单独调一次。
    """
    return _moved("vibe_list_subs", "vibe_subs", {},
                  "列表 + 线索统计 + 逐 sub 命中统计都在同一个返回里")


@mcp.tool()
def vibe_subs(
    subscription_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """列出我的所有产品订阅及线索积累状态。"""
    key = _require_auth_read(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT tier FROM api_keys WHERE api_key=? AND status='active'", (key,)).fetchone()
        if not row:
            return _err("invalid API key: 请检查 Authorization header 是否正确，或调用 vibe_recover_key 找回（验证码发送到注册邮箱）", "check the Authorization header or use vibe_recover_key to get a new key")

        # 2026-10-19: 养号功能整组下线（docs/mcp-tool-consolidation-plan-20261019.md §4.6）。
        #   ⚠️ 原来这里调 warmup_sub.ensure(key, conn) —— 它**每次调用本接口都会幂等
        #   创建/激活一条 track_type='warmup' 的订阅**。养号下线后必须删掉，
        #   否则会把已置为 cancelled 的养号订阅重新拉起来。
        #   同时不再计算养号摘要（_wsum）；track_type 字段保留给前端判断面板，
        #   但 warmup 摘要恒为 None。
        subs = conn.execute(
            "SELECT id, product, status, created_at, last_run_at, last_run_n, total_leads, "
            "sd_json, COALESCE(track_type,'') FROM product_subs WHERE api_key=? ORDER BY id DESC",
            (key,)).fetchall()
        # 真实库存统计 (2026-09-03 — 工作台四区数字; 原逐订阅查 new 一次)
        stats = sub_pool_stats(conn, key)
        result = []
        for sid, product, status, created, last_run, last_n, total, sd_json, track_type in subs:
            st = stats.get(int(sid), {"new": 0, "sent": 0, "delivered": 0, "rejected": 0})
            result.append({
                "id": sid, "product": product, "status": status,
                # 2026-10-19: 原 vibe_subs 的逐 sub 命中统计并进列表（用户不再需要单跑一次）
                "subs": _sub_hit_stats(conn, int(sid)),
                # 2026-09-24: 工作台按 track_type 决定显示哪些面板 (养号订阅只显示养号面板)
                "track_type": str(track_type or ""),
                "created_at": created, "last_run_at": last_run,
                "last_run_new": last_n, "total_leads": total,
                "new_leads": st.get("new", 0),
                # 2026-09-06 (供需评分上下文): sd_json 供需结构随订阅下发 —
                # 用户评分引擎注入判定上下文 (对齐系统侧 llm_scorer)
                "sd_json": sd_json or "",
                "stats": {"new": st.get("new", 0), "sent": st.get("sent", 0),
                          "delivered": st.get("delivered", 0),
                          "rejected": st.get("rejected", 0)},
                # 2026-10-19: 养号下线，摘要恒为空（字段保留，前端兼容）
                "warmup": None,
            })
        return {"ok": True, "data": {"subscriptions": result, "count": len(result)}}
    finally:
        conn.close()


@mcp.tool()
def vibe_unsubscribe(
    subscription_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_subscribe(action="cancel", subscription_id=...)。

    取消后已积累的线索保留，系统停止持续跟踪 —— 行为与原来完全一致。
    """
    return _moved("vibe_unsubscribe", "vibe_subscribe",
                  {"action": "cancel", "subscription_id": subscription_id})


def _unsubscribe_impl(
    subscription_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """取消产品订阅 (已积累的线索保留, 系统停止持续跟踪)。"""
    key = _require_auth(headers)
    conn = _init_db()
    try:
        sub = conn.execute(
            "SELECT id FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not sub:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        conn.execute(
            "UPDATE product_subs SET status='cancelled' WHERE id=?", (subscription_id,))
        conn.commit()
        return {"ok": True, "message": f"订阅 {subscription_id} 已取消, 已有线索保留"}
    finally:
        conn.close()


@mcp.tool()
def vibe_rejected(
    subscription_id: int = 0,
    limit: int = 100,
    offset: int = 0,
    include_body: bool = True,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_leads(status="rejected", ...)。

    回收列表（被引擎判不相关），带引擎评分理由/分数；include_body 控制是否带正文。
    ⚠️ 返回键名变了：原来是 `data.rejected`，合并后统一在 `items[]` 里（与 vibe_leads 一致）。
    """
    return _moved("vibe_rejected", "vibe_leads",
                  {"status": "rejected", "subscription_id": subscription_id,
                   "limit": limit, "offset": offset, "include_body": include_body})



def _rejected_impl(
    subscription_id: int = 0,
    limit: int = 100,
    offset: int = 0,
    include_body: bool = True,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """回收列表 (2026-09-06 管道持久化): 列出被引擎判不相关 (rejected)
    的候选 — 含引擎评分理由/分数, 供人工复核后 vibe_recover_lead 恢复。

    subscription_id (可选): 只列该订阅; 0/缺省返回全部。
    引擎 reason/score 取该候选最近一次 vibe_submit_score 回传
    (scoring_feedback.user_reason/user_score)。

    include_body (2026-09-06 A): 列表默认含完整正文 (历史兼容)。前端回收
    列表传 false — 只回 220 字预览, 详情正文用 vibe_rejected_body 按需取
    (500 条 × ≤40k 全文 = 单次十几 MB 传输 → 首拉 20s 卡顿根因)。

    ⚠️ 列表记录数组的键 = `data.rejected` (**历史命名, 未改名**; 消费者
    `site/js/app.js:2724` 读它)。同族统一别名是 `data.posts` (vibe_leads /
    vibe_delivered 都用它) —— 本工具因 `include_body=true` 时单条可达 40k 字,
    **不**再复制一份键 (否则响应体翻倍), 故只在此写明差异。
    """
    key = _require_auth_read(headers)
    conn = _init_db()
    try:
        cond = "lp.api_key=? AND lp.status='rejected'"
        params: list = [key]
        if subscription_id and subscription_id > 0:
            cond += " AND lp.sub_id=?"
            params.append(int(subscription_id))
        cap = min(int(limit) or 100, 500)
        off = int(offset) or 0
        # 2026-09-06 A: 列表不含正文时用 substr 预览 (SQLite/PG 双兼容)
        body_col = "lp.body" if include_body else "substr(lp.body,1,220)"
        rows = conn.execute(
            "SELECT lp.id, lp.url, lp.title, " + body_col + ", lp.subreddit, "
            "lp.kw_type, lp.delivered_at, lp.kw, "
            "(SELECT sf.user_reason FROM scoring_feedback sf "
            "  WHERE sf.lead_id=lp.id AND sf.api_key=lp.api_key "
            "  ORDER BY sf.scored_at DESC, sf.id DESC LIMIT 1) AS reason, "
            "(SELECT sf.user_score FROM scoring_feedback sf "
            "  WHERE sf.lead_id=lp.id AND sf.api_key=lp.api_key "
            "  ORDER BY sf.scored_at DESC, sf.id DESC LIMIT 1) AS score "
            "FROM lead_pool lp WHERE " + cond + " "
            "ORDER BY lp.id DESC LIMIT ? OFFSET ?",
            params + [cap, off]).fetchall()
        out = []
        for r in rows:
            _pid = ""
            try:
                if r[1] and "/comments/" in r[1]:
                    _pid = r[1].split("/comments/")[1].split("/")[0]
            except Exception:  # noqa: BLE001
                pass
            item = {
                "id": r[0], "url": r[1] or "", "title": r[2] or "",
                "body": "", "subreddit": r[4] or "",
                "kw_type": r[5] or "tail", "post_id": _pid,
                "rejected_at": r[6], "kw": r[7] or "",
                "reason": r[8] or "", "score": r[9] if r[9] is not None else 0,
            }
            if include_body:
                item["body"] = (r[3] or "")[:40000]
            else:
                item["body_preview"] = (r[3] or "")[:220]
            out.append(item)
        return {"ok": True, "data": {"rejected": out,
                "count": len(out)}, "message": "回收列表 (rejected)"}
    finally:
        conn.close()


@mcp.tool()
def vibe_rejected_body(
    lead_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_leads(status="rejected", include_body=True)。

    回收列表默认就带正文，不需要再按 id 单独取一条。
    """
    return _moved("vibe_rejected_body", "vibe_leads",
                  {"status": "rejected", "include_body": True, "limit": 100},
                  "需要单条时在返回的 items 里按 id 找")



def _rejected_body_impl(
    lead_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """回收候选详情正文 (2026-09-06 A): 列表去正文后按需取单条全文。

    lead_id: 回收列表条目 id (vibe_rejected 返回)。仅限归属自己的
    rejected 候选; 非 rejected/非归属 → 拒绝。
    """
    key = _require_auth_read(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT body, url, title, subreddit FROM lead_pool "
            "WHERE id=? AND api_key=? AND status='rejected'",
            (int(lead_id), key)).fetchone()
        if not row:
            return _err("回收候选不存在或不属于你", "check lead_id from vibe_rejected")
        return {"ok": True, "lead_id": int(lead_id),
                "body": (row[0] or "")[:40000], "url": row[1] or "",
                "title": row[2] or "", "subreddit": row[3] or ""}
    finally:
        conn.close()


@mcp.tool()
def vibe_export_leads(
    subscription_id: int = 0,
    status: str = "delivered",
    limit: int = 200,
    offset: int = 0,
    include_body: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_leads(format="export", ...)。

    导出客户数据（纯查询零 LLM，服务端只统计返回）。
    ⚠️ 返回键名变了：原来是 `data.leads`，合并后统一在 `items[]` 里（与 vibe_leads 一致）。
    """
    return _moved("vibe_export_leads", "vibe_leads",
                  {"format": "export", "subscription_id": subscription_id,
                   "status": status, "limit": limit, "offset": offset,
                   "include_body": include_body})



def _export_leads_impl(
    subscription_id: int = 0,
    status: str = "delivered",
    limit: int = 200,
    offset: int = 0,
    include_body: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """导出客户数据 (2026-09-08 v2.1 — 纯查询零 LLM, 服务端只统计返回)。

    提交评分后的客户数据权威源在 PG (delivered_log / lead_pool /
    scoring_feedback) — 本工具把带完整归因的列表经 MCP 给宿主 agent
    (agent 不直连 PG, 走工具拿数据; 决策/使用归 agent)。

    status: delivered (默认 — 已交付客户) | rejected (回收) | new (候选)
    subscription_id: 只导该订阅; 0/缺省 = 该账号全部。
    返回每条含: **lead_id / delivered_id**(P4 — 两套 id 同时给, 见下) +
    url/title/subreddit/delivered_at + 归因 kw/kw_type +
    **comment_id**(P3 — 评论线索必有, 帖线索恒空串) + is_comment +
    最近评分 score/reason (delivered/rejected 有) + outcome/marked_at
    (delivered 跟进状态) + 可选 body + body_hash(P2 正文指纹)。

    ⚠️ **两套 id 空间 (P4)** —— 本工具曾经只回一个叫 id 的字段, 而它是
    lead_pool.id; 客户把它传给 vibe_outreach_advice 只会得到
    "lead not found for this account"。现在两个都显式给:
      · **lead_id**      = lead_pool.id   → vibe_submit_score / vibe_recover_lead
      · **delivered_id** = delivered_log.id → vibe_outreach_advice / vibe_mark_leads
                                            / vibe_delivered / 导出详情
    delivered_id 对**未交付**的行 (status='new'/'rejected') 与营销账号为 null。
    另: status='new' 时**排除不可交付标记行** (P2: bot 作者 / bot 样板正文 /
    完全相同正文的重复条目 —— 它们领不出来, 见 vibe_sub_health.lead_quality)。

    ⚠️ 列表记录数组的键 = `data.leads` (**历史命名, 未改名**; 同族统一别名是
    `data.posts`)。同响应里还带 `total` / `status` / `id_note` (id↔lead_id 口径)。
    """
    key = _require_auth_read(headers)
    conn = _init_db()
    try:
        if status not in ("delivered", "rejected", "new"):
            return _err("status 需为 delivered|rejected|new",
                        "status must be delivered|rejected|new")
        cap = min(int(limit) or 200, 500)
        off = int(offset) or 0
        body_col = "lp.body" if include_body else "''"
        # 归因: scoring_feedback 最近一条 (verdict/score/reason) —
        # delivered 用 outcome/marked_at (lead_pool.delivered_at 时间戳)
        # P4 (2026-09-18): 两套 id 空间同名 —— 本工具原先只回 lp.id (候选 id),
        #   而 vibe_outreach_advice / vibe_mark_leads 要的是 delivered_log.id。
        #   现在**两个都显式回传**: lead_id (= lead_pool.id) 与 delivered_id
        #   (= delivered_log.id; 未交付 / 营销账号为 null)。'id' 保留为 lead_id
        #   的兼容别名 (老调用方不破), 语义写在 id_note 里。
        rows = conn.execute(
            "SELECT lp.id, lp.url, lp.title, " + body_col + ", lp.subreddit, "
            "COALESCE(lp.kw,''), COALESCE(lp.kw_type,'tail'), "
            "lp.delivered_at, "
            "(SELECT sf.user_verdict FROM scoring_feedback sf "
            "  WHERE sf.lead_id=lp.id AND sf.api_key=lp.api_key "
            "  ORDER BY sf.scored_at DESC, sf.id DESC LIMIT 1) AS verdict, "
            "(SELECT sf.user_score FROM scoring_feedback sf "
            "  WHERE sf.lead_id=lp.id AND sf.api_key=lp.api_key "
            "  ORDER BY sf.scored_at DESC, sf.id DESC LIMIT 1) AS score, "
            "(SELECT sf.user_reason FROM scoring_feedback sf "
            "  WHERE sf.lead_id=lp.id AND sf.api_key=lp.api_key "
            "  ORDER BY sf.scored_at DESC, sf.id DESC LIMIT 1) AS reason, "
            "dl.id, dl.outcome, dl.marked_at, "
            "COALESCE(lp.comment_id,''), COALESCE(lp.body_hash,'') "
            "FROM lead_pool lp "
            # C5 (§2.4.2 回归修复): 关联走 (sub_id, url_hash) —— url 索引已换成
            # hash, 按 url 关联会全表扫描 (delivered_log 现带 url_hash 冗余列)
            "LEFT JOIN delivered_log dl ON dl.url_hash=lp.url_hash AND "
            "  dl.api_key=lp.api_key AND dl.sub_id=lp.sub_id "
            "WHERE lp.api_key=? AND lp.status=? "
            # P2: status='new' = "还没领的候选" —— 不可交付标记行不该出现在这里
            #   (它们领不出来); delivered/rejected 是**历史**, 原样导出以便对账。
            + (("AND " + NONDELIVERABLE_FILTER + " ") if status == "new" else "")
            + ("AND lp.sub_id=?" if subscription_id and subscription_id > 0 else "") +
            " ORDER BY lp.id DESC LIMIT ? OFFSET ?",
            [key, status] +
            ([int(subscription_id)] if subscription_id and subscription_id > 0 else []) +
            [cap, off]).fetchall()
        out = []
        for r in rows:
            _is_cm = (r[6] or "") == "comment"
            out.append({
                # P4: 两套 id 同时暴露, 语义显式 (见 id_note)
                "lead_id": r[0], "delivered_id": r[11],
                "id": r[0],          # [deprecated] lead_id 的兼容别名
                "url": r[1] or "", "title": r[2] or "",
                "subreddit": r[4] or "", "kw": r[5], "kw_type": r[6],
                "delivered_at": r[7] or "",
                "verdict": r[8], "score": r[9], "reason": r[10] or "",
                "outcome": r[12] or None, "marked_at": r[13] or None,
                "body": r[3] or "",
                # P3 第二半: 评论线索**必须有** comment_id
                #   (帖线索恒空串 —— 帖没有评论 id, 与 vibe_leads 同口径)
                "comment_id": (r[14] or "") if _is_cm else "",
                "is_comment": _is_cm,
                # P2: 正文指纹 (评论候选才有; 帖行空串) —— 客户侧可自查重复
                "body_hash": (r[15] or "") if _is_cm else "",
            })
        total = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE api_key=? AND status=? "
            + (("AND " + NONDELIVERABLE_FILTER + " ") if status == "new" else "")
            + ("AND sub_id=?" if subscription_id and subscription_id > 0 else ""),
            [key, status] +
            ([int(subscription_id)] if subscription_id and subscription_id > 0 else [])
        ).fetchone()[0]
        return {"ok": True, "data": {
            "leads": out, "total": total, "status": status,
            "id_note": ("lead_id = lead_pool.id (候选本体; vibe_submit_score / "
                        "vibe_recover_lead 用它); delivered_id = delivered_log.id "
                        "(交付行; vibe_outreach_advice / vibe_mark_leads / "
                        "vibe_delivered 同款 id 空间)。两者不同源 —— 传错会互相找不到。"
                        "字段 id 是 lead_id 的兼容别名, 新代码请用 lead_id。"),
            "suppressed_nondeliverable": status == "new",
            "suppressed_note": (("status='new' 已排除不可交付标记行 "
                                 "(bot 作者 / bot 样板正文 / 完全相同正文的重复条目); "
                                 "delivered|rejected 是历史, 一律原样导出")
                                if status == "new" else "")}}
    finally:
        conn.close()


@mcp.tool()
def vibe_recover_lead(
    lead_ids: list[int],
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """恢复被误滤的候选 (2026-09-05 评分引擎误杀保护):
    rejected 状态的候选重新回到待评分 (sent) — 可用
    vibe_submit_score 再评一次。仅限归属自己且状态为
    rejected 的候选; recovered 后重新计入闸门 (sent 未处理
    时锁下一批 — 与正常领取一致)。
    """
    key = _require_auth_pipeline(headers)
    if not lead_ids:
        return _err("请提供待恢复的 lead_ids", "provide at least one lead_id")
    conn = _init_db()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        recovered, skipped = [], []
        for lid in lead_ids:
            try:
                lid = int(lid)
            except Exception:
                skipped.append({"id": lid, "err": "bad id"})
                continue
            row = conn.execute(
                "SELECT id, url, sub_id FROM lead_pool WHERE id=? AND api_key=?",
                (lid, key)).fetchone()
            if not row:
                skipped.append({"id": lid, "err": "not found / not yours"})
                continue
            st = conn.execute(
                "SELECT status FROM lead_pool WHERE id=?", (lid,)).fetchone()
            if not st or st[0] != "rejected":
                skipped.append({"id": lid,
                                "err": "status is not rejected (only rejected leads can be recovered)"})
                continue
            # §13 (2026-09-11): 恢复也要补归属 —— 空 claimed_by 的老行 (改造前
            # 被拒的存量) 恢复后若仍为空, 会**逃过 agent 未评闸门** (闸门只数
            # claimed_by='agent')。恢复是 agent 侧动作 → 空则补 'agent';
            # web 归属的恢复保持 'web' (人工待判语义不变, 不过期)。
            conn.execute(
                "UPDATE lead_pool SET status='sent', sent_at=?, "
                "claimed_by = CASE WHEN COALESCE(claimed_by,'')='' "
                "THEN 'agent' ELSE claimed_by END WHERE id=?", (now, lid))
            recovered.append({"id": lid, "url": row[1]})
        conn.commit()
        if not recovered:
            return {"ok": True, "recovered": [], "skipped": skipped,
                    "message": "没有可恢复的 rejected 候选"}
        return {"ok": True, "recovered": recovered, "skipped": skipped,
                "message": f"恢复 {len(recovered)} 条候选到待评分 (sent)",
                "note": "恢复后请用 vibe_submit_score 重新评分——"
                        "relevant 才计费进交付"}
    finally:
        conn.close()


# ── 词表管理 (2026-09-06 用户: 词表可管理 + 命中统计 + 手动词受保护) ──
@mcp.tool()
def vibe_keywords(
    subscription_id: int = 0,
    status: str = "all",
    history: bool = False,
    limit: int = 30,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """订阅词表 (product_keywords): 当前用词 + 命中统计 + 来源标记。

    status: all(默认) / active / monitor / removed / retire
    命中统计: query_count(检索次数) / hit_count(匹配帖数) / n_pooled(入池数) /
              avg_score(降权分) / last_observed。
    source: auto=系统生成 / manual=你手动添加 (受保护, 不会被自动优化替换)。
    F1.5 (2026-09-06 误判反馈闭环 ③): 每词附加 n_delivered/n_valid/n_invalid/
    n_contacted/n_rejected + invalid_sample(最近一条典型无效评语) — 溯源
    delivered_log↔lead_pool (kw) — 扩词上下文可学习坏词形状。
    """

    # 2026-10-19: 变更历史（原 vibe_kw_history）并入 —— history=True 才查，不传是纯词表读取。
    if history:
        return _kw_history_impl(subscription_id, limit=limit, headers=headers)

    key = _require_auth_read(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT product_id FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        pid = row[0]
        if not pid:
            return _err("订阅尚无产品实体 (词表未生成) — 等待后台首次运行",
                        "run the pipeline first; product_id is 0")
        cond = "product_id=?"
        params: list = [pid]
        if status in ("active", "monitor", "removed", "retire"):
            cond += " AND status=?"
            params.append(status)
        kws = conn.execute(
            "SELECT kw, kw_type, status, source, query_count, hit_count, "
            "n_pooled, avg_score, last_observed, created_at, removed_at "
            "FROM product_keywords WHERE " + cond + " "
            "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'monitor' THEN 1 "
            "WHEN 'retire' THEN 2 ELSE 3 END, hit_count DESC, kw",
            params).fetchall()
        # F1.5: 词级表现 (该产品活跃订阅范围内; delivered_log 无 kw 列 →
        # JOIN lead_pool 按 url+api_key+sub_id 溯源)
        kw_stats: dict = {}
        sub_rows = conn.execute(
            "SELECT id FROM product_subs WHERE product_id=? AND status='active'",
            (pid,)).fetchall()
        sub_ids = [r[0] for r in sub_rows]
        if sub_ids:
            ph = ",".join("?" * len(sub_ids))
            try:
                for r in conn.execute(
                    "SELECT lp.kw, "
                    "COUNT(DISTINCT dl.id), "
                    "COUNT(DISTINCT CASE WHEN dl.outcome='valid' THEN dl.id END), "
                    "COUNT(DISTINCT CASE WHEN dl.outcome='invalid' THEN dl.id END), "
                    "COUNT(DISTINCT CASE WHEN dl.outcome='contacted' THEN dl.id END) "
                    "FROM delivered_log dl JOIN lead_pool lp "
                    # C5 (§2.4.2 回归修复): 走 (sub_id, url_hash) 索引, 不再按 url
                    "ON lp.url_hash=dl.url_hash AND lp.api_key=dl.api_key "
                    "AND lp.sub_id=dl.sub_id "
                    "WHERE dl.api_key=? AND dl.sub_id IN (%s) "
                    "AND lp.kw IS NOT NULL AND lp.kw != '' "
                    "GROUP BY lp.kw" % ph, [key] + sub_ids).fetchall():
                    s = kw_stats.setdefault(r[0], {"delivered": 0, "valid": 0,
                                                   "invalid": 0, "contacted": 0,
                                                   "rejected": 0, "sample": ""})
                    s["delivered"] += r[1]
                    s["valid"] += r[2]
                    s["invalid"] += r[3]
                    s["contacted"] += r[4]
                for r in conn.execute(
                    "SELECT lp.kw, COUNT(*) FROM lead_pool lp "
                    "WHERE lp.api_key=? AND lp.sub_id IN (%s) "
                    "AND lp.status='rejected' AND lp.kw IS NOT NULL AND lp.kw != '' "
                    "GROUP BY lp.kw" % ph, [key] + sub_ids).fetchall():
                    kw_stats.setdefault(r[0], {"delivered": 0, "valid": 0,
                                               "invalid": 0, "contacted": 0,
                                               "rejected": 0, "sample": ""})["rejected"] = r[1]
                # 典型无效评语: 最近一条评分理由 (排除 F1 机器占位, 无文本)
                for r in conn.execute(
                    "SELECT kw, user_reason FROM scoring_feedback "
                    "WHERE api_key=? AND sub_id IN (%s) "
                    "AND user_verdict='irrelevant' AND user_reason != '' "
                    "AND user_reason != 'delivered-invalid' "
                    "AND kw IS NOT NULL AND kw != '' "
                    "ORDER BY id DESC" % ph, [key] + sub_ids).fetchall():
                    s = kw_stats.setdefault(r[0], {"delivered": 0, "valid": 0,
                                                   "invalid": 0, "contacted": 0,
                                                   "rejected": 0, "sample": ""})
                    if not s.get("sample"):
                        s["sample"] = (r[1] or "")[:140]
            except Exception:  # noqa: BLE001 — 词级统计失败不影响词表主体
                pass
        return {"ok": True, "data": {"keywords": [
            {"kw": r[0], "kw_type": r[1] or "tail", "status": r[2],
             "source": r[3] or "auto", "query_count": r[4] or 0,
             "hit_count": r[5] or 0, "n_pooled": r[6] or 0,
             "avg_score": r[7] or 0,
             # G8b: 引号字面量/空 → None (不再是 "\'\'")
             "last_observed": clean_ts(r[8]),
             "created_at": clean_ts(r[9]) or "", "removed_at": clean_ts(r[10]) or "",
             # F1.5 (2026-09-06): 词级交付/无效/回收 + 典型无效评语
             "n_delivered": kw_stats.get(r[0], {}).get("delivered", 0),
             "n_valid": kw_stats.get(r[0], {}).get("valid", 0),
             "n_invalid": kw_stats.get(r[0], {}).get("invalid", 0),
             "n_contacted": kw_stats.get(r[0], {}).get("contacted", 0),
             "n_rejected": kw_stats.get(r[0], {}).get("rejected", 0),
             "invalid_sample": kw_stats.get(r[0], {}).get("sample", "")}
            for r in kws], "count": len(kws),
            # ── 2026-10-15 (owner 定调): 词表体检 —— **零命中词上报** ──
            # 累积列 hit_count 要跑几轮才有数, 而 agent 最需要的恰是"现在哪些词是死的"。
            # 这里用当前语料**实时** FTS 实测 (实测 ~32ms/词), 并附好词范例 playbook。
            "keyword_health": _keyword_health_for(subscription_id, conn)}}
    finally:
        conn.close()


def _new_batch_id() -> str:
    """一次调用的批次 id —— 同批词共享, 供归组审计 (kw_change_log.batch_id)。"""
    return time.strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(3)


def _log_sub_change(conn, *, sub: str, action: str, via: str, api_key: str = "",
                    sub_id: int = 0, source: str = "", prev_state: str = "",
                    note: str = "") -> None:
    """sub 清单变更流水 (2026-09-2x) —— 与 kw_change_log 同款: **结构必然**留痕。

    只记真实变更 (add 真新增 / remove 真删掉 / replace 的差集); 重复操作不记。
    不 commit (与写清单同事务); 失败不抛 —— 审计日志不阻塞主流程。
    """
    try:
        conn.execute(
            "INSERT INTO sub_change_log (ts, sub_id, sub, action, via, source, "
            "api_key, prev_state, note) VALUES (?,?,?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S"), int(sub_id or 0), str(sub)[:80],
             str(action)[:16], str(via)[:40], str(source)[:16], str(api_key)[:80],
             str(prev_state)[:16], str(note)[:400]))
    except Exception:  # noqa: BLE001 — 日志失败不影响写清单
        pass


def _log_kw_change(conn, *, kw: str, action: str, via: str, source: str = "",
                   kw_type: str = "", api_key: str = "", sub_id: int = 0,
                   product_id: int = 0, batch_id: str = "",
                   prev_status: str = "", note: str = "") -> None:
    """词级变更日志 (2026-09-12 owner 定调) —— **结构必然**留痕, 不依赖调用方自觉。

    动因: `vibe_keyword_add` / `_add_batch` / `_remove` 此前只改 product_keywords,
    不写任何日志 —— 是否留痕取决于调用方是否记得再调 `vibe_opt_log`。
    实测后果: app UI 手动加/停词 (site/js/app.js:1328/1350) 与营销 cron 补词
    (sub_operator.py → mkt_keyword_seed → 本文件 add_batch) **完全无记录**;
    近 14 天词表新增 5,101 vs optimize_events Σn_new_kw 2,206 (覆盖 43%)。
    见 docs/kw-change-log-and-opt-domain-cleanup-20260912.md §1/§2。

    只记**真实变更** (add/revive/update/remove) —— 非法词 / 批内重复 / 重复
    remove 不记: 日志语义 = "实际发生了什么", 不是"被请求了什么"。
    与 `optimize_events` 分工: 本表**按词**(事实流水), 那张**按次**(决策事件 +
    reason 800 字, `vibe_sub_health.last_opt` 读它)。二者不合并 (粒度不同)。
    不 commit (与写词同事务); 失败不抛 — 审计日志不得阻塞写词主流程。
    """
    try:
        conn.execute(
            "INSERT INTO kw_change_log (ts, kw, action, via, source, kw_type, "
            "api_key, sub_id, product_id, batch_id, prev_status, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S"), str(kw)[:120], str(action)[:16],
             str(via)[:40], str(source)[:16], str(kw_type)[:16],
             str(api_key)[:80], int(sub_id or 0), int(product_id or 0),
             str(batch_id)[:40], str(prev_status)[:16], str(note)[:400]))
    except Exception:  # noqa: BLE001 — 日志失败不影响写词
        pass


@mcp.tool()
def vibe_keyword_edit(
    subscription_id: int,
    action: str,
    items: "list[dict] | None" = None,
    source: str = "manual",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """词表**写**操作的唯一入口（2026-10-19 合并 5 个工具）。

    action="add"          items=[{"kw": "词", "kw_type": "tail"}]
                          （items 长度 1 走单条，>1 走批量 —— 批量天然支持单条，只是保留原路径）
    action="remove"       items=[{"kw": "词", "force": false, "purge_pool": true}]
    action="exclude_pair" items=[{"kw": "词", "sub": "社区", "mode": "add"|"remove"|"list"}]
    action="log_opt"      items=[{"outcome": "optimized", "reason": "", "n_new_kw": 0, "n_replaced": 0}]

    source: "manual"（默认，用户/agent 手动 —— 受保护，自动优化永不覆盖）| "auto"（编排器生成）。
      ⚠️ **溯源字段，不能丢**：落了 kw_change_log 之后，优化器据此判断"这条词要不要动"。
    """
    _a = (action or "").strip().lower()
    _items = list(items or [])
    if not _a:
        return _err("action 必填：add / remove / exclude_pair / log_opt",
                    'pass action="add" with items=[{"kw": "..."}]')
    if _a == "add":
        if not _items:
            return _err("add 需要 items", 'items=[{"kw": "your word", "kw_type": "tail"}]')
        if len(_items) == 1:
            _it = _items[0] or {}
            return _kw_add_impl(subscription_id, _it.get("kw", ""),
                                kw_type=_it.get("kw_type", "tail"),
                                source=source, note=note, headers=headers)
        _kws = [_i.get("kw", "") for _i in _items if (_i or {}).get("kw")]
        return _kw_add_batch_impl(subscription_id, _kws,
                                  source=source, note=note, headers=headers)
    if _a == "remove":
        if not _items:
            return _err("remove 需要 items", 'items=[{"kw": "word to remove"}]')
        _it = _items[0] or {}
        return _kw_remove_impl(subscription_id, _it.get("kw", ""),
                               force=bool(_it.get("force")),
                               note=note,
                               purge_pool=bool(_it.get("purge_pool", True)),
                               headers=headers)
    if _a == "exclude_pair":
        _it = (_items[0] if _items else {}) or {}
        return _kw_pair_exclude_impl(subscription_id, kw=_it.get("kw", ""),
                                     sub=_it.get("sub", ""),
                                     mode=_it.get("mode", "list"), note=note,
                                     headers=headers)
    if _a == "log_opt":
        _it = (_items[0] if _items else {}) or {}
        return _kw_opt_log_impl(subscription_id,
                                outcome=_it.get("outcome", "optimized"),
                                reason=_it.get("reason", ""),
                                n_new_kw=int(_it.get("n_new_kw") or 0),
                                n_replaced=int(_it.get("n_replaced") or 0),
                                headers=headers)
    return _err("action 只支持 add / remove / exclude_pair / log_opt，收到 %r" % action,
                'pass one of: add, remove, exclude_pair, log_opt')



@mcp.tool()
def vibe_keyword_add(
    subscription_id: int,
    kw: str,
    kw_type: str = "tail",
    source: str = "manual",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_keyword_edit(action="add", items=[{"kw": ...}])。

    source 仍是 manual/auto（溯源字段，优化器据此判断能不能动这条词）。
    """
    return _moved("vibe_keyword_add", "vibe_keyword_edit",
                  {"subscription_id": subscription_id, "action": "add",
                   "items": [{"kw": kw, "kw_type": kw_type}],
                   "source": source, "note": note})



def _kw_add_impl(
    subscription_id: int,
    kw: str,
    kw_type: str = "tail",
    source: str = "manual",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """添加词表条目 (2026-09-08 +source: 区分用户手动 vs 编排器自动生成)。

    source (2026-09-08): manual(默认, 用户手动添加 — 受保护, 自动优化永不
    替换) / auto (前端编排器/扩词生成 — 与后端 word_initializer 生成词同级,
    未来表现差可被自动优化停用)。词已存在时复活: manual 请求强制接管为
    manual; auto 请求保留原 source (不得把用户词改回 auto — 对齐 word_pool)。

    kw_type: tail(长尾需求) / competitor(竞品对比) / comment(评论信号) /
             entity(实体核心名词)。添加后下次产品管线匹配即生效。

    2026-09-12 (owner 定调): 每次**真实变更**自动落一行 `kw_change_log`
    (action=add/revive/update + actor=api_key + sub_id/product_id) —— 不再
    依赖调用方记得调 `vibe_opt_log`。note (可选, ≤400 字) 记这次变更的理由。
    """
    key = _require_auth(headers)
    kw = (kw or "").strip().lower()
    if not kw or len(kw) > 120:
        return _err("词条不能为空且 ≤120 字符", "provide kw (≤120 chars)")
    if kw_type not in ("tail", "competitor", "comment", "entity"):
        kw_type = "tail"
    source = source if source in ("manual", "auto") else "manual"
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT product_id FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        pid = row[0]
        if not pid:
            return _err("订阅尚无产品实体 — 等待后台首次运行后再添加",
                        "run the pipeline first; product_id is 0")
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        existing = conn.execute(
            "SELECT status, source FROM product_keywords WHERE product_id=? AND kw=?",
            (pid, kw)).fetchone()
        if existing:
            # 已存在 (含曾 removed): 复活为 active。
            # source 覆盖: manual 请求 = 用户接管 (强制 manual); auto 请求保留原值
            # (自动优化不得把用户词改回 auto — 对齐 word_pool.add_kw)
            if source == "manual":
                conn.execute(
                    "UPDATE product_keywords SET status='active', source='manual', "
                    "removed_at='', kw_type=?, created_at=COALESCE(NULLIF(created_at,''), ?) "
                    "WHERE product_id=? AND kw=?",
                    (kw_type, now, pid, kw))
                msg = "词已存在 — 已恢复为 active 并标记 manual (受保护)"
            else:
                conn.execute(
                    "UPDATE product_keywords SET status='active', "
                    "removed_at='', kw_type=?, created_at=COALESCE(NULLIF(created_at,''), ?) "
                    "WHERE product_id=? AND kw=?",
                    (kw_type, now, pid, kw))
                msg = "词已存在 — 已恢复为 active (保留原 source)"
            _kw_action = "revive" if existing[0] == "removed" else "update"
            _kw_prev = existing[0] or ""
        else:
            conn.execute(
                "INSERT INTO product_keywords (product_id, kw, status, kw_type, "
                "source, created_at, removed_at) VALUES (?,?,?,?,?,?,'')",
                (pid, kw, "active", kw_type, source, now))
            msg = "已添加" + (" (manual)" if source == "manual" else " (auto)")
            _kw_action, _kw_prev = "add", ""
        # 2026-09-12 (owner 定调): 词级变更日志 —— 与写词同事务, 结构必然留痕
        _log_kw_change(conn, kw=kw, action=_kw_action, via="vibe_keyword_add",
                       source=source, kw_type=kw_type, api_key=key,
                       sub_id=subscription_id, product_id=pid,
                       prev_status=_kw_prev, note=note)
        # 2026-09-12 (owner 定调「都清理」): 去掉 word_queue 引用联动 —— 该表是
        # V2 词搜排期队列的残留 (排期腿 2026-09-09 退役, 表无人读), 已 DROP。
        # "一个词被几个订阅用" 现在直接用 product_keywords 聚合查询即可
        # (真源; 见 docs/pg-schema-producers-consumers-20260912.md §4.7)。
        conn.commit()
        return {"ok": True, "kw": kw, "kw_type": kw_type, "source": source,
                "status": "active", "message": msg}
    finally:
        conn.close()


@mcp.tool()
def vibe_keyword_add_batch(
    subscription_id: int,
    keywords: list,
    source: str = "auto",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_keyword_edit(action="add", items=[...])。

    items 直接给多条即可（单条就是长度为 1 的数组）。
    """
    return _moved("vibe_keyword_add_batch", "vibe_keyword_edit",
                  {"subscription_id": subscription_id, "action": "add",
                   "items": [{"kw": k} for k in (keywords or [])],
                   "source": source, "note": note})



def _kw_add_batch_impl(
    subscription_id: int,
    keywords: list,
    source: str = "auto",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """批量添加词表条目 (2026-09-06 A: 编排器初始词/扩词 + 营销 seed 逐条→1 次调用)。

    逐条语义与 vibe_keyword_add 完全一致 (不重复计费/免费工具):
      kw 空或 >120 跳过; kw_type 白名单外 → tail; 已存在 (含曾 removed) 复活为
      active (auto 请求保留原 source — 不把用户词改回 auto; manual 请求强制接管)。
      单词失败不影响整批; 批内重复词只处理首个。
    1 次 MCP 调用 = N 词 — 不逐个占用账号限流窗 (free 15/starter 30/pro 60 per 60s,
    2026-09-2x write 桶 ×3)。
    keywords: [{"kw": "...", "kw_type": "entity|tail|competitor|comment"}, ...]
    返回 {ok, added, total, results:[{kw, ok, status?, message?, error?}]}。

    2026-09-12 (owner 定调): 每个**真实变更**的词自动落一行 `kw_change_log`,
    同批共享一个 `batch_id`(本次调用的返回值里带) —— 此前营销 cron 补词
    (sub_operator → mkt_keyword_seed → 本工具) 完全无日志。note (可选) 记
    本批理由。非法词/批内重复不记 (只记实际变更)。

    ── 2026-10-15 (owner 定调) ⭐ 写词前必读: 匹配是隐式 AND, 词越像说明书越搜不到 ──
    匹配走 `websearch_to_tsquery('english', kw)` = **每个实词都必须在同一篇帖子里
    出现**。实测 (product 461, 清单内 4,125 篇语料):
        "any app that adds words you tap to a review queue" (11 词) → 0 命中
        "app that adds words to a queue"                    (7 词) → 0 命中
        "add words to anki"                                 (4 词) → 5 命中
        "how to learn vocabulary"                           (4 词) → 90 命中
        "vocabulary while reading"                          (3 词) → 32 命中
    规则: ①写**用户自己会说的话**(口语/提问式), 不写产品功能描述;
         ②砍掉无实义连接词 (app / that / to a / queue / with built in);
         ③竞品词用**大众工具名+自然动作**("add words to anki"), 不用
           "小众名+alternative"("lingq alternative" 实测 0);
         ④**领域黑话可以用**("sentence mining" / "comprehensible input" 都有命中)。
    可套句式: `how to <做某事>` / `how do you <做某事>` / `best way to <做某事>` /
             `<某事> while <另一件事>` / `where to find <某类人>` / `<动作> <具体对象>`。
    好词范例 (vibedollar 自订阅 product 139 的沉淀词, 累计入池 4,813 条):
        "how to get first customers" / "find customers on reddit" /
        "where to find b2b clients" / "where do my customers hang out" /
        "how to find b2b leads on reddit" / "reddit prospecting tool"
    返回值里带 `keyword_health` (实时实测**零命中词**+改写建议) 与 `playbook`
    (完整规则/句式/正反例) —— **写完词请立刻看这两项并按建议迭代**。
    """
    key = _require_auth(headers)
    if not keywords or not isinstance(keywords, list):
        return _err("keywords 不能为空", "provide a non-empty list of {kw, kw_type}")
    if len(keywords) > 100:
        return _err(f"单批最多 100 词 (收到 {len(keywords)})",
                    "split into batches of at most 100")
    source = source if source in ("manual", "auto") else "auto"
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT product_id FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你",
                        "check the subscription_id or use vibe_list_subs")
        pid = row[0]
        if not pid:
            return _err("订阅尚无产品实体 — 等待后台首次运行后再添加",
                        "run the pipeline first; product_id is 0")
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        _batch_id = _new_batch_id()
        results: list = []
        added = 0
        seen: set = set()
        for it in keywords:
            kw = str((it.get("kw") if isinstance(it, dict) else it) or "").strip().lower()
            if not kw or len(kw) > 120:
                results.append({"kw": str(kw)[:40], "ok": False,
                                "error": "词条不能为空且 ≤120 字符"})
                continue
            if kw in seen:
                results.append({"kw": kw, "ok": True, "status": "active",
                                "message": "批内重复 — 已跳过"})
                continue
            seen.add(kw)
            kt = (it.get("kw_type") if isinstance(it, dict) else "tail") or "tail"
            if kt not in ("tail", "competitor", "comment", "entity"):
                kt = "tail"
            existing = conn.execute(
                "SELECT status, source FROM product_keywords WHERE product_id=? AND kw=?",
                (pid, kw)).fetchone()
            if existing:
                # 已存在 (含曾 removed): 复活为 active。source 覆盖逻辑同单条:
                # manual 请求 = 用户接管 (强制 manual); auto 请求保留原值
                if source == "manual":
                    conn.execute(
                        "UPDATE product_keywords SET status='active', source='manual', "
                        "removed_at='', kw_type=?, "
                        "created_at=COALESCE(NULLIF(created_at,''), ?) "
                        "WHERE product_id=? AND kw=?",
                        (kt, now, pid, kw))
                    msg = "词已存在 — 已恢复为 active 并标记 manual (受保护)"
                else:
                    conn.execute(
                        "UPDATE product_keywords SET status='active', "
                        "removed_at='', kw_type=?, "
                        "created_at=COALESCE(NULLIF(created_at,''), ?) "
                        "WHERE product_id=? AND kw=?",
                        (kt, now, pid, kw))
                    msg = "词已存在 — 已恢复为 active (保留原 source)"
                _kw_action = "revive" if existing[0] == "removed" else "update"
                _kw_prev = existing[0] or ""
            else:
                conn.execute(
                    "INSERT INTO product_keywords (product_id, kw, status, kw_type, "
                    "source, created_at, removed_at) VALUES (?,?,?,?,?,?,'')",
                    (pid, kw, "active", kt, source, now))
                msg = "已添加" + (" (manual)" if source == "manual" else " (auto)")
                _kw_action, _kw_prev = "add", ""
            # 2026-09-12 (owner 定调): 词级变更日志 (同批共享 batch_id)
            _log_kw_change(conn, kw=kw, action=_kw_action, via="vibe_keyword_add_batch",
                           source=source, kw_type=kt, api_key=key,
                           sub_id=subscription_id, product_id=pid,
                           batch_id=_batch_id, prev_status=_kw_prev, note=note)
            # 2026-09-12: word_queue 引用联动已去掉 (表已 DROP; 同单条工具说明)
            results.append({"kw": kw, "ok": True, "status": "active",
                            "kw_type": kt, "message": msg})
            added += 1
        conn.commit()
        return {"ok": True, "added": added, "total": len(keywords),
                "batch_id": _batch_id, "results": results,
                # ── 2026-10-15 (owner 定调): **写完词立刻体检** ──
                # agent 最需要反馈的时刻就是"刚写完词"。这里用当前语料实时实测,
                # 把零命中词当场点名 + 给出好词范例, 而不是等跑几轮看 hit_count。
                "keyword_health": _keyword_health_for(subscription_id, conn),
                "playbook": _kw_playbook()}
    finally:
        conn.close()


@mcp.tool()
def vibe_keyword_remove(
    subscription_id: int,
    kw: str,
    force: bool = False,
    note: str = "",
    purge_pool: bool = True,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_keyword_edit(action="remove", items=[{"kw": ...}])。

    force / purge_pool 原样保留在 items 里（force 可删受保护的 manual 词）。
    """
    return _moved("vibe_keyword_remove", "vibe_keyword_edit",
                  {"subscription_id": subscription_id, "action": "remove",
                   "items": [{"kw": kw, "force": force, "purge_pool": purge_pool}],
                   "note": note})



def _kw_remove_impl(
    subscription_id: int,
    kw: str,
    force: bool = False,
    note: str = "",
    purge_pool: bool = True,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """手动移除词表条目 (status→removed, 不再参与匹配)。

    只对手动添加的词生效 — auto 词由自动优化器管理 (移除 auto 词会被
    优化器当作普通弱词处理, 语义混乱; 如需停用请先确认其 source=manual)。
    force=True (2026-09-08 前端编排器内部): 允许停用 auto 词 —
    新架构下自动优化器调度已停, 编排器接管弱词停用职责; UI 手动删除
    按钮不传 force, 保护语义不变。

    purge_pool (默认 True, 2026-09-2x): 停词**顺手清掉该词未领取的池内库存**
      (status='new' 且属于本订阅) —— 停词只影响**今后匹配**, 已匹配好的旧货照样会被
      领出来 (实测: revenue 词 09-19 14:57 停用, 但 14:50 入池的 36 条一直躺在池里,
      于是"停词之后还在领噪声")。new = 从未计费, 删除无账目影响; sent/delivered/
      rejected 是已发生的历史, 一律不动。响应里 pool_purged = 清掉的条数。

    2026-09-12 (owner 定调): 每次实际停用自动落一行 `kw_change_log`
    (action=remove + prev_status + actor=api_key)。**强烈建议传 note** ——
    这是"为什么停这个词"唯一按词留痕的地方 (此前完全不可追溯: app UI 与
    编排器停词均无记录)。已是 removed 的重复请求不记 (无实际变更)。
    """
    key = _require_auth(headers)
    kw = (kw or "").strip().lower()
    if not kw:
        return _err("请提供要移除的词条", "provide kw")
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT product_id FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        pid = row[0]
        if not pid:
            return _err("订阅尚无产品实体", "run the pipeline first")
        existing = conn.execute(
            "SELECT status, source FROM product_keywords WHERE product_id=? AND kw=?",
            (pid, kw)).fetchone()
        if not existing:
            return _err("词条不存在", "check the kw list via vibe_keywords")
        if existing[1] != "manual" and not force:
            return _err(
                f"「{kw}」是系统生成词 (source=auto) — 手动移除会与自动优化冲突; "
                "如确需停用请改用 vibe_keyword_add 同词覆盖为 manual 后移除, 或联系支持",
                "only manual (user-added) keywords can be removed")
        # 2026-09-2x: 清理旧库存 (放在"已是 removed"早退**之前** —— 重复调用也能
        #   把上次停词时剩下的旧货清干净)
        purged = 0
        try:
            purged = int(conn.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? AND kw=? "
                "AND status='new' AND " + NONDELIVERABLE_FILTER,
                (subscription_id, key, kw)).fetchone()[0] or 0)
            if purged and purge_pool:
                conn.execute(
                    "DELETE FROM lead_pool WHERE sub_id=? AND api_key=? AND kw=? "
                    "AND status='new'", (subscription_id, key, kw))
        except Exception:  # noqa: BLE001 — 清理失败不影响停词本身
            purged = 0
        if existing[0] == "removed":
            conn.commit()
            return {"ok": True, "kw": kw, "status": "removed",
                    "pool_purged": purged,
                    "message": "词已是 removed 状态" + (("；顺手清掉池内未领取库存 %d 条" % purged)
                                                        if purged else "")}
        conn.execute(
            "UPDATE product_keywords SET status='removed', removed_at=? "
            "WHERE product_id=? AND kw=?",
            (time.strftime("%Y-%m-%d %H:%M:%S"), pid, kw))
        # 2026-09-12 (owner 定调): 词级变更日志 (force 自动标注在 note 前缀)
        _log_kw_change(conn, kw=kw, action="remove", via="vibe_keyword_remove",
                       source=existing[1] or "", api_key=key,
                       sub_id=subscription_id, product_id=pid,
                       prev_status=existing[0] or "",
                       note=(("[force] " if force else "") + (note or "")))
        # 2026-09-12: word_queue 引用/退队联动已去掉 (表已 DROP; "还有谁在用" 用
        # product_keywords 聚合查即可)
        conn.commit()
        return {"ok": True, "kw": kw, "status": "removed", "pool_purged": purged,
                "message": "已移除" + ("" if existing[1] == "manual" else " (auto 词, 编排器停用)")
                           + (("；顺手清掉池内未领取库存 %d 条 (停词后不会再被领出)"
                               % purged) if purged else "")}
    finally:
        conn.close()


def _sub_hit_stats(conn, sub_id: int) -> list:
    """某订阅的 sub 命中统计（逐 sub 的 pooled/new/sent/delivered/rejected）。

    2026-10-19: 原 vibe_subs 的函数体，抽成内部函数供 vibe_subs 列表复用 ——
    在列表里逐订阅调用它**不会**重复鉴权/限流（这是抽函数而不是内部调工具的用意）。
    ⚠️ 只列**有候选产出**的 sub —— 锚定但 0 产出的 sub 不在此列。
    """
    try:
        rows = conn.execute(
            "SELECT subreddit, status, COUNT(*) FROM lead_pool "
            "WHERE sub_id=? AND subreddit != '' "
            "GROUP BY subreddit, status ORDER BY subreddit",
            (sub_id,)).fetchall()
    except Exception:  # noqa: BLE001 — 单订阅统计失败不该拖垮整个列表
        return []
    by_sub: dict = {}
    for _s, _st, _n in rows:
        d = by_sub.setdefault(_s, {"sub": _s, "pooled": 0, "new": 0,
                                   "sent": 0, "delivered": 0, "rejected": 0})
        d[_st if _st in ("new", "sent", "delivered", "rejected") else "new"] += _n
        d["pooled"] += _n
    return sorted(by_sub.values(), key=lambda x: (-x["pooled"], x["sub"]))


@mcp.tool()
def vibe_sub_health(
    subscription_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """订阅健康 (2026-09-08 前端编排器 / skill agent — 纯查询零 LLM)。

    交付承诺驱动: 承诺日线 = 2×(配额/30) (用户定稿: 交付非线性, 2× 余量);
    缺口 = 今日入池 < 日线 或 候选存量(new+sent) < 20 → agent 决定扩词补召回。
    返回 quota/line/pooled_today/stock/gap/last_opt/collecting_ok +
    v2.1 delivered_month/delivered_total (交付目标检查 — 主判据 0 输入):
      delivered_month = 本月 delivered 累计 (vs quota 判达成度)
      delivered_total  = 历史累计
      collecting_ok   = 今日 post_store 采集到帖 (区分"词面窄需扩词"
      vs "后端采集不足" — 采集不足时扩词无用, agent 不重复触发)。

    2026-09-18 (P1 冷启动静默空转): 增 setup{kw_count, sub_list_count,
    config_missing, missing, missing_labels, next_steps} —— 配置完备度。
    `gap_reason` 取值: `config_empty`(缺词表/sub 清单 → **永远不会**产出候选,
    gap_missing 给出缺哪几项) / `stock_low` / `under_line` / `ok`。
    优先级 config_empty > stock_low > under_line —— "等下去就有"与"等多久都没有"
    必须在同一字段里就分得开。
    """
    key = _require_auth_read(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT s.product, s.product_id, s.status, a.tier "
            "FROM product_subs s JOIN api_keys a ON a.api_key=s.api_key "
            "WHERE s.id=? AND s.api_key=?", (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        product, pid, status, tier = row
        quota = {"starter": 800, "pro": 3000}.get(tier or "", 0)
        today = time.strftime("%Y-%m-%d")
        now_ts = time.strftime("%Y-%m-%d %H:%M:%S")
        line = 2 * max(1, quota // 30) if quota else 0   # 2× 日平均 — 余量线
        pooled_today = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND api_key=? "
            "AND created_at LIKE ?", (subscription_id, key, today + "%")).fetchone()[0]
        # P2: 库存只数**可交付**的候选 (不可交付标记行不算库存 —— 否则
        #   "stock 够" 与 "领不出来" 会同时成立, 与 P6 要修的那类自相矛盾同源)。
        stock = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? "
            "AND status IN ('new','sent') AND " + NONDELIVERABLE_FILTER,
            (subscription_id,)).fetchone()[0]
        # 采集健康: 今日 post_store 是否有新帖 (该 sub 相关难以直接关联 —
        # 用全库今日采集做代理, 仅供前端区分"采集停机"大状态)
        # fetched_at = "YYYY-MM-DD HH:MM:SS" (text, 兼容桥/SQLite/PG 均 LIKE 可查)
        try:
            collecting = conn.execute(
                "SELECT COUNT(*) FROM post_store WHERE fetched_at LIKE ?",
                (today + "%",)).fetchone()[0]
        except Exception:  # noqa: BLE001 — 老库列名差异兜底
            try:
                collecting = conn.execute(
                    "SELECT COUNT(*) FROM post_store WHERE created_utc_ts LIKE ?",
                    (today + "%",)).fetchone()[0]
            except Exception:  # noqa: BLE001
                collecting = -1
        collecting_ok = collecting > 0 or collecting == -1
        # 最近一次优化事件
        last_opt = None
        try:
            oe = conn.execute(
                "SELECT ts, outcome, reason, n_new_kw, n_replaced FROM optimize_events "
                "WHERE product_id=? ORDER BY id DESC LIMIT 1", (pid or 0,)).fetchone()
            if oe:
                last_opt = {"ts": oe[0], "outcome": oe[1], "reason": oe[2],
                            "n_new": oe[3] or 0, "n_replaced": oe[4] or 0}
        except Exception:  # noqa: BLE001
            pass
        # ── 2026-09-18 (P1): 配置完备度 (与 vibe_leads / 管线同源判定) ──────
        # 缺配置 (词表空 / sub 清单空) 时管线每轮直接跳过 → **永远**不出候选。
        # 旧响应只报 gap_reason="stock_low" / assessment.gap_reason="no_data",
        # 客户与编排器都读不出"这是配置问题, 等多久都没用" → 现单列 config_empty
        # 并带上缺什么 (setup.missing / gap_detail 给引导文案)。
        from vibedollar_v2.pipeline import product_match as _pm
        setup = _pm.setup_state(subscription_id, conn)
        gap = bool(quota and (pooled_today < line or stock < 20))
        if setup.get("config_missing"):
            gap = True
            gap_reason = "config_empty"
            gap_detail = _pm.config_missing_message(setup)
        elif quota and stock < 20:
            gap_reason = "stock_low"
            gap_detail = ""
        elif gap:
            gap_reason = "under_line"
            gap_detail = ""
        else:
            gap_reason = "ok"
            gap_detail = ""
        # v2.1 (2026-09-08 交付目标驱动): 补 delivered 累计 — agent 目标检查
        # (主判据 0) 需"本月 delivered vs 承诺"。delivered_log.ts 为 text
        # "YYYY-MM-DD HH:MM:SS" (LIKE 月份前缀可查); lead_pool 作交叉核对
        # (营销账号隔离: is_marketing 不写 delivered_log — 用 lead_pool 兜底)。
        month_prefix = time.strftime("%Y-%m")
        dl_month = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE sub_id=? AND ts LIKE ?",
            (subscription_id, month_prefix + "%")).fetchone()[0]
        try:
            _mkt = conn.execute(
                "SELECT is_marketing FROM api_keys WHERE api_key=?",
                (key,)).fetchone()
        except Exception:  # noqa: BLE001 — 老库无列兜底
            _mkt = None
        dl_total = conn.execute(
            "SELECT COUNT(*) FROM delivered_log WHERE sub_id=?",
            (subscription_id,)).fetchone()[0]
        # lead_pool 口径 (含营销账号 — 营销不写 delivered_log)
        lp_delivered = conn.execute(
            "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='delivered'",
            (subscription_id,)).fetchone()[0]
        # 权威口径: 营销账号 → lead_pool; 普通 → delivered_log (北极星隔离,
        # 与 vibe_submit_score 一致)
        if _mkt and _mkt[0]:
            delivered_month = conn.execute(
                "SELECT COUNT(*) FROM lead_pool WHERE sub_id=? AND status='delivered' "
                "AND delivered_at LIKE ?",
                (subscription_id, month_prefix + "%")).fetchone()[0]
            delivered_total = lp_delivered
        else:
            delivered_month = dl_month
            delivered_total = dl_total
        # v2.2 交付评估 (2026-09-10 owner 定稿 — docs/delivery-assessment-design):
        # 承诺口径 vs 现实投影**始终并存**; 只读计算, 零 LLM, 不写表。
        # 失败时降级为 unavailable, 绝不影响健康查询主体。
        assessment = None
        try:
            from vibedollar_v2.pipeline.assessment import gather_and_assess
            # 口径 (2026-09-10 计费定稿): 对照 = 档位月含**领取**额度 − 本月已领取
            _lim = TIER_LIMITS.get(tier or "", TIER_LIMITS["free"])
            _mp = time.strftime("%Y-%m")
            _claimed = int(conn.execute(
                "SELECT COALESCE(SUM(leads_used),0) FROM usage_log "
                "WHERE api_key=? AND tool='vibe_leads' AND ts LIKE ?",
                (key, _mp + "%")).fetchone()[0] or 0)
            assessment = gather_and_assess(conn, subscription_id,
                                           _lim["claimed_quota"], _claimed,
                                           collecting_ok,
                                           daily_cap=_lim["daily_delivery_cap"])
        except Exception as _e:  # noqa: BLE001
            assessment = {"status": "unavailable", "error": str(_e)[:120]}
        # ── P6 (2026-09-18 owner 已拍板): 两个作用域**显式命名**, 不再互相打脸 ──
        # 旧响应顶层给 gap=false/gap_reason="ok", 同一响应里 assessment 又给
        # status="shortfall"/gap=-15840 —— 两个结论**语义不同却同名**, 前端读哪个都对、
        # 合起来就是自相矛盾 (e2e 实测 §2.6 / P6)。owner 给了两条路: 要么口径合一,
        # 要么显式命名两个作用域并写清区别。这里走**第二条** —— 因为二者确实回答
        # 不同问题, 强行合一反而会丢掉一个真实信号:
        #   · pool_gap            = "**当前候选池够不够支撑今天的交付**" (库存/日线口径,
        #                           与 vibe_leads 出不出货同源; 小时级会变);
        #   · commitment_assessment = "**按当前供给速率, 本月还能不能交满承诺**"
        #                           (月承诺 vs 投影; 天级会变)。
        # 两者**可以合法地不一致** (例: 池里今天够领 = pool_gap false, 但按速率本月
        # 交不满 30000 = commitment shortfall) —— 前提是名字与 scope_notes 说清楚。
        _scope_notes = (
            "pool_gap: 候选池是否够支撑今天的交付 (库存/日线口径, 与 vibe_leads "
            "能不能出货同源) —— 它**不**回答本月承诺能否交满; "
            "commitment_assessment: 对**本月承诺交付量**的评估 (承诺剩余 vs 按当前"
            "供给速率的投影) —— 它**不**回答今天有没有货可领。两者可以同时"
            "一个 true 一个 false, 这是两个不同问题, 不是矛盾。"
            "字段 gap / gap_reason / gap_missing / gap_detail 是 pool_gap* 的"
            "兼容别名, assessment 是 commitment_assessment 的兼容别名。")
        _ca = dict(assessment or {})
        _ca["scope"] = "commitment"
        _ca["scope_label_zh"] = ("对本月承诺交付量的评估 (承诺剩余 vs 供给投影; "
                                 "与 pool_gap 不是同一个问题)")
        return {"ok": True, "data": {
            "subscription_id": subscription_id, "product": product,
            "status": status, "tier": tier, "quota": quota,
            "line": line, "pooled_today": pooled_today, "stock": stock,
            # ── 作用域①: 候选池够不够 (权威字段名 pool_gap*) ──
            "pool_gap": gap, "pool_gap_reason": gap_reason,
            "pool_gap_missing": setup.get("missing") or [],
            "pool_gap_detail": gap_detail,
            "gap_scope": "pool",
            # [deprecated] 兼容别名 —— 老消费方 (app.js / mkt_keyword_seed) 读这三个。
            # ⚠️ 新代码请用 pool_gap*, 别再把它当成"承诺够不够"。
            "gap": gap, "gap_reason": gap_reason,
            "gap_missing": setup.get("missing") or [],
            "gap_detail": gap_detail,
            "setup": setup,
            # ── 2026-10-15 (owner 定调): 词表体检 —— 零命中词上报 + 好词范例 ──
            # "搜不出来"的头号原因是**词面太窄**(词写成了产品功能描述, 而匹配是
            # websearch_to_tsquery 隐式 AND — 每个实词都必须出现)。实测 product 461:
            # 4,125 篇语料 / 24 个词只有 21 条命中(21 个词零命中)。
            # 这里实时实测并给出改写建议 + 范例 (product 139 沉淀词)。
            "keyword_health": _keyword_health_for(subscription_id, conn),
            # ── 2026-10-15 (owner): sub 产出 —— 哪些 sub 至今 **0 产出**, 以及它们是
            #   "库里有料"(→ 问题在词, 改词) 还是 "库里没料"(→ 换 sub)。
            #   `keyword_health` 管"词"、`sub_yield` 管"sub" —— 这正是
            #   「该扩词还是该换 sub」这个分岔口的**数据依据**。
            "sub_yield": _sub_yield_health(conn, subscription_id, key),
            # G7 (2026-09-19): 三套状态词表的唯一映射表 (单源 product_match.STATE_LEGEND)
            "state_legend": _pm.STATE_LEGEND,
            "delivered_month": delivered_month, "delivered_total": delivered_total,
            "collecting_ok": collecting_ok, "last_opt": last_opt,
            # ── 作用域②: 承诺交付评估 (权威字段名 commitment_assessment) ──
            "commitment_assessment": _ca,
            "assessment": _ca,     # [deprecated] 兼容别名 (同一对象)
            "scope_notes": _scope_notes,
            # ── P2 附带: 本订阅的评论候选质量 (不可交付标记的分布) ──
            "lead_quality": _lead_quality(conn, subscription_id),
            "checked_at": now_ts}}
    finally:
        conn.close()


@mcp.tool()
def vibe_kw_history(
    subscription_id: int,
    limit: int = 30,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_keywords(history=True, limit=...)。

    词的变更史（谁改的、改前改后、来源 manual/auto）。
    """
    return _moved("vibe_kw_history", "vibe_keywords",
                  {"subscription_id": subscription_id, "history": True, "limit": limit})



def _kw_history_impl(
    subscription_id: int,
    limit: int = 30,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """词与优化的变更历史（2026-09-12 — 客户端 app / skill agent / 营销自建 agent **共用读面**）。

    owner 定调「营销端要与客户端对齐，营销端相当于自建 agent」→ 可见性也必须同源。
    本工具把两个来源合并成一条时间线（按 ts 倒序）：

      - `kind="opt"`  **按次**决策叙事 —— `optimize_events`：
        outcome / reason / n_new_kw / n_replaced（`vibe_opt_log` 写；
        营销端补词现在也写这里，见 mkt_keyword_seed._log_opt）
      - `kind="kw"`   **按词**变更流水 —— `kw_change_log`：
        kw / action(add|revive|update|remove) / via / source / kw_type /
        prev_status / note / batch_id（`vibe_keyword_*` 内部自动写）

    两者按 `product_id` 关联（同一 id 空间）。limit 默认 30、上限 200。
    返回 {ok, data:{items:[…], count, product_id}}。

    > app「词表」tab 的"优化历史"块读本工具；agent 也可用它回顾"上一轮我对这个
    > 订阅做了什么"（按词 + 按次都在）。旧接口 `vibe_sub_health.last_opt` 只给最近一条。
    """
    key = _require_auth_read(headers)
    try:
        limit = max(1, min(int(limit or 30), 200))
    except Exception:  # noqa: BLE001 — 非法 limit 回默认
        limit = 30
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT product_id FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        pid = row[0] or 0
        items: list = []
        # 按次决策事件 (可能有旧库无此表 — 兜底不报错)
        try:
            for r in conn.execute(
                    "SELECT ts, outcome, reason, n_new_kw, n_replaced "
                    "FROM optimize_events WHERE product_id=? ORDER BY id DESC LIMIT ?",
                    (pid, limit)):
                items.append({"ts": r[0], "kind": "opt", "outcome": r[1] or "",
                              "reason": r[2] or "", "n_new_kw": r[3] or 0,
                              "n_replaced": r[4] or 0})
        except Exception:  # noqa: BLE001
            pass
        # 按词变更流水 (2026-09-12 新表)
        try:
            for r in conn.execute(
                    "SELECT ts, kw, action, via, source, kw_type, prev_status, "
                    "note, batch_id FROM kw_change_log "
                    "WHERE product_id=? ORDER BY id DESC LIMIT ?", (pid, limit)):
                items.append({"ts": r[0], "kind": "kw", "kw": r[1] or "",
                              "action": r[2] or "", "via": r[3] or "",
                              "source": r[4] or "", "kw_type": r[5] or "",
                              "prev_status": r[6] or "", "note": r[7] or "",
                              "batch_id": r[8] or ""})
        except Exception:  # noqa: BLE001
            pass
        items.sort(key=lambda x: str(x.get("ts") or ""), reverse=True)
        items = items[:limit]
        return {"ok": True, "data": {"items": items, "count": len(items),
                                     "product_id": pid},
                "note": "kind=kw 按词变更 (vibe_keyword_* 自动记); "
                        "kind=opt 按次决策 (vibe_opt_log 记, 营销补词同源)"}
    finally:
        conn.close()


@mcp.tool()
def vibe_opt_log(
    subscription_id: int,
    outcome: str = "optimized",
    reason: str = "",
    n_new_kw: int = 0,
    n_replaced: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_keyword_edit(action="log_opt", items=[{...}])。

    ⚠️ 能力保留：skill 包的 kw_mine / kw_opt 工作流靠它记优化事件，不能只报弃用不给替代。
    """
    return _moved("vibe_opt_log", "vibe_keyword_edit",
                  {"subscription_id": subscription_id, "action": "log_opt",
                   "items": [{"outcome": outcome, "reason": reason,
                              "n_new_kw": n_new_kw, "n_replaced": n_replaced}]})



def _kw_opt_log_impl(
    subscription_id: int,
    outcome: str = "optimized",
    reason: str = "",
    n_new_kw: int = 0,
    n_replaced: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """记录前端扩词/优化事件到 optimize_events (2026-09-08 — 优化历史落点)。

    前端编排器自动扩词应用后调用: 记 date/api_key/tier/product/product_id,
    供订阅健康仪表展示"上次优化 · 增 N 停 M"。
    reason 上限 800 字 (v2.1 2026-09-08: 120→800 — 退役/扩词理由需可审计,
    长原因 (0 relevant, N irrelevant + 词列表) 不该被切)。
    """
    key = _require_auth(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT s.product, s.product_id, a.tier "
            "FROM product_subs s JOIN api_keys a ON a.api_key=s.api_key "
            "WHERE s.id=? AND s.api_key=?", (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        product, pid, tier = row
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO optimize_events (ts, date, api_key, tier, product, "
            "product_id, outcome, reason, n_new_kw, n_new_sub, n_replaced) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (now, time.strftime("%Y-%m-%d"), key, tier, product, pid or 0,
             str(outcome)[:80], str(reason)[:800],
             int(n_new_kw or 0), 0, int(n_replaced or 0)))
        conn.commit()
        return {"ok": True, "message": "优化事件已记录"}
    finally:
        conn.close()


@mcp.tool()
def vibe_sd_update(
    subscription_id: int,
    supply_side: str = "",
    demand_side: str = "",
    core_friction: str = "",
    demand_pain: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_subscribe(update_sd={...})。

    供需四段是"用户可编辑的判定口径"，四段一起传：
      vibe_subscribe(subscription_id=N, update_sd={"supply_side": ..., "demand_side": ...,
                                                   "core_friction": ..., "demand_pain": ...})
    """
    return _moved("vibe_sd_update", "vibe_subscribe",
                  {"subscription_id": subscription_id,
                   "update_sd": {"supply_side": supply_side, "demand_side": demand_side,
                                 "core_friction": core_friction, "demand_pain": demand_pain}})


def _sd_update_impl(
    subscription_id: int,
    supply_side: str = "",
    demand_side: str = "",
    core_friction: str = "",
    demand_pain: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """手动编辑订阅的供需分析 (sd_json 四段) — 2026-09-06 用户定稿:
    评分判定口径 = 用户可编辑的供需 (评分标准/输出格式仍固定)。

    四段语义 (注入用户评分引擎 [SUPPLY/DEMAND STRUCTURE]):
      supply_side    供给侧 — 产品提供什么
      demand_side    需求侧 — 目标人群画像 (判定相关性主依据)
      core_friction  核心摩擦 — 供需间低效
      demand_pain    需求方痛点 (第一人称, 判定依据)
    空字段保留原值 (部分更新); desc_fetch 只在 sd_json 为空时生成,
    手动编辑后不会被后台覆盖。
    字段上限 800 字 (v2.1 2026-09-08: 600→800); 超限截断但响应带 truncated
    {field: true} 提示 — 不静默 (agent 可据此重生成合规段)。
    """
    key = _require_auth(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT sd_json FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        old = {}
        try:
            old = json.loads(row[0]) if row[0] else {}
        except Exception:  # noqa: BLE001
            old = {}
        # 字段限长 + 部分更新 (空串保留原值)
        # v2.1 (2026-09-08): 上限 600→800 (sd_gen 长场景段易超 600 被静默截 →
        # 本地文档与后端漂移; 800 对判定上下文仍安全); 超限截断但响应带
        # truncated 提示 (见下方返回 — agent 可感知重生成)。
        def _upd(k: str, v: str) -> tuple[str, bool]:
            v = (v or "").strip()
            if not v:
                return (str(old.get(k, "")), False)
            return (v[:800], len(v) > 800)
        upd = {k: _upd(k, locals()[k]) for k in
               ("supply_side", "demand_side", "core_friction", "demand_pain")}
        nxt = {k: upd[k][0] for k in upd}
        truncated = {k: True for k, (_, was) in upd.items() if was}
        if not any(nxt.values()):
            return _err("供需四段均未提供有效内容",
                        "provide at least one of supply_side/demand_side/core_friction/demand_pain")
        conn.execute(
            "UPDATE product_subs SET sd_json=? WHERE id=? AND api_key=?",
            (json.dumps(nxt, ensure_ascii=False), subscription_id, key))
        conn.commit()
        resp = {"ok": True, "sd_json": nxt,
                "message": "供需分析已更新 — 下次评分即用新口径 (词表优化同步受益)"}
        if truncated:
            resp["truncated"] = truncated
            resp["message"] += f" (字段超 800 字上限被截: {', '.join(truncated)})"
        # 2026-09-2x (owner: "agent 端应该配置默认语言, 以防语言漂移"): 提交的四段语言必须与
        #   本订阅的目标语言一致 —— 不一致就**明说**(不静默接受), 否则同一个账号里会中文英文混着。
        from vibedollar_v2.pipeline import product_match as _pm_lang
        _lg = _pm_lang.resolve_lang(conn, subscription_id)
        _got = _pm_lang.detect_lang(nxt.get("supply_side"), nxt.get("demand_side"),
                                    nxt.get("core_friction"), nxt.get("demand_pain"))
        resp["lang"] = _lg["lang"]
        resp["lang_source"] = _lg["lang_source"]
        if _got != _lg["lang"]:
            resp["lang_mismatch"] = True
            resp["lang_note"] = ("⚠️ 提交的四段是 %s, 而本订阅的目标语言是 %s (%s) —— "
                                 "请用目标语言重写 (vibe_set_lang 可改默认)"
                                 % (_pm_lang.LANG_LABELS.get(_got, _got),
                                    _pm_lang.LANG_LABELS.get(_lg["lang"], _lg["lang"]),
                                    _lg["lang_source"]))
        else:
            resp["lang_note"] = _lg["lang_note"]
        # 2026-09-22 (owner: 日志既方便客户看懂 agent 干了什么, 也方便我们排查):
        #   口径变更也进**同一本循环账** (读回见 vibe_supply_status.log[]) ——
        #   否则"为什么这一轮变了"只能靠人回想 agent 什么时候改了 sd。
        _loop_log("face_sd", True, "sub%s" % subscription_id,
                  "fields=%s truncated=%s lang=%s%s"
                  % (",".join(k for k, v in nxt.items() if v) or "-",
                     ",".join(sorted(truncated)) or "-", _lg["lang"],
                     " lang_mismatch" if _got != _lg["lang"] else ""))
        return resp
    finally:
        conn.close()


# ── 2026-09-07 (A1 供给接口 — 领域层 agent 地基, v2 §7.2/§7.4) ──────────
# vibe_supply_status: 语料/池/词搜/限流态快照 — agent 判据③输入。
#
# ⛔ RETIRED (2026-09-11, owner 定调): ~~vibe_search_probe~~ **已从工具面下线**。
#   理由 — 架构是「**统一拉取面 + PG 内部搜索**」:
#     · 拉取面唯一 = sub 清单 (product_sub_list) → 服务端 sub_pull_request 队列
#       批量取货 → post_store/comment_store; 由 reserve_sync/tier/自适应频率统一调度;
#     · 搜索唯一 = PG 原生 FTS (to_tsvector 生成列 + websearch_to_tsquery/phraseto_tsquery),
#       纯 SQL、零外部依赖、毫秒级。
#   而原 probe 是一条**绕过统一面的同步拉取**: 一次调用对 ≤5 个 sub 各拉 7 天
#   帖+评 (≤10 次 ArcticShift 请求, 单次可挂 10–20s), 不受 tier/队列公平性约束,
#   与 vibe_sub_list_update(mode=add) → 服务端排队取货完全重复; 且生产上无任何
#   代码/技能脚本调用它 (仅注释引用)。
#
#   替代路径 (agent 要验证"某表达在这些 sub 有没有货"):
#     ① vibe_sub_catalog / vibe_sub_search 找候选 sub (含简介与在池状态)
#     ② vibe_sub_list_update 加入清单 → 服务端批量取货 (队列进度可查)
#     ③ 下一轮读 vibe_keywords 的 query_count/hit_count/avg_score (内部统计) 判断
#   代码保留仅为可追溯 (未注册为工具 → 无法经 MCP 调用); 需要恢复见 git 历史。
_PROBE_SEM = threading.Semaphore(2)  # (RETIRED) 原 probe 并发上限
PROBE_FETCH_N = 200  # (RETIRED) 原 probe 每 sub 小窗拉取量


# ⛔ RETIRED 2026-09-11 — 不再注册为 MCP 工具 (见上方说明)。保留函数体供追溯。
def _retired_vibe_search_probe(
    subscription_id: int,
    query: str,
    subreddits: list[str],
    limit: int = 5,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """池外定向探测 (2026-09-07 → v2.2 语义对齐 2026-09-09 — 纯数据零 LLM)。

    agent 扩词/扩清单前验证: 该 query 在这些 sub **最近有没有货** (帖或评论)。
    实现 = **纯 fetch 小窗 + 本地词匹配** (弃 Arctic title 搜 — title 搜限流重
    且只匹配标题): 对每个 sub 整 sub 滚动拉近 PROBE_FETCH_N 帖 + 评论 (纯
    fetch 稳定, ~2-4s/sub) → 幂等入库 (丰富共享语料) → 本地 FTS 匹配 query →
    返回命中样例与 found 数。命中帖/评不入 lead_pool (入池由 product_match
    词驱动); agent 后续把该 sub 加入清单 → 服务器完整批量取货。

    Args:
        query: 词/短语 (agent 想验证的需求侧表达)
        subreddits: 目标 sub 列表 (≤5, 不带 r/ 前缀)
        limit: 每 sub 返回命中样例上限 (≤10)
    """
    key = _require_auth(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT product_id, api_key FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
    finally:
        conn.close()
    if not query or not query.strip():
        return _err("query 不能为空", "provide the keyword/phrase to probe")
    subs = [norm_sub(s) for s in (subreddits or []) if s and s.strip()][:5]
    if not subs:
        return _err("subreddits 不能为空", "provide 1-5 target subreddits")
    if not _PROBE_SEM.acquire(timeout=1):
        return _err("probe 并发满 (≥2 在途) — 稍后重试",
                    "another probe is running; retry shortly")
    try:
        from vibedollar_v2.pipeline.providers.arctic_shift_provider import (
            ArcticShiftProvider)
        from vibedollar_v2.pipeline import post_store
        prov = ArcticShiftProvider()
        out = []
        n_into_store = 0
        for sub in subs:
            res: dict = {"sub": sub}
            try:
                # ① 纯 fetch 小窗: 近 PROBE_FETCH_N 帖 + 评 (双通道, 稳定)
                pr = prov.fetch_subreddit_posts_roll(sub, days=7,
                                                     cap=PROBE_FETCH_N)
                cr = prov.fetch_subreddit_comments_roll(sub, days=7,
                                                        cap=PROBE_FETCH_N)
                np_ = post_store.upsert_posts(pr["posts"])
                nc_ = post_store.upsert_comments(cr["comments"])
                n_into_store += np_ + nc_
                res.update({"fetched_posts": len(pr["posts"]),
                            "fetched_comments": len(cr["comments"]),
                            "new_into_store": np_ + nc_})
            except Exception as _pe:  # noqa: BLE001 — 单 sub 拉取失败记 err
                out.append({**res, "err": str(_pe)[:80]})
                continue
            # ② 本地匹配 (词命中帖+评 — 与 product_match 同 FTS)
            try:
                hits_p = post_store.fts_match(query, subs=[sub])
                hits_c = post_store.fts_match_comments(query, subs=[sub])
            except Exception:  # noqa: BLE001
                hits_p, hits_c = [], []
            samples = ([{"kind": "post", "title": (h.get("title") or "")[:120],
                         "url": h.get("url") or ""}
                        for h in hits_p[:max(1, limit // 2)]]
                       + [{"kind": "comment",
                           "body": (h.get("body") or "")[:120],
                           "url": h.get("url") or ""}
                          for h in hits_c[:limit]])
            out.append({**res, "found": len(hits_p) + len(hits_c),
                        "found_posts": len(hits_p), "found_comments": len(hits_c),
                        "samples": samples[:limit]})
        return {"ok": True, "query": query, "subreddits": subs,
                "mode": "fetch+local-match (v2.2, 弃 title 搜)",
                "data": {"per_sub": out,
                         "total_found": sum(x.get("found", 0) for x in out),
                         "new_into_store": n_into_store}}
    except Exception as e:  # noqa: BLE001
        return _err(f"probe 失败: {str(e)[:120]}",
                    "check ArcticShift reachability / rate limit")
    finally:
        _PROBE_SEM.release()


@mcp.tool()
def vibe_supply_status(
    subscription_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_doctor(...)。语料供给快照。'''
    return _moved("vibe_supply_status", "vibe_doctor", {"what": "supply", "subscription_id": subscription_id})



def _doctor_supply_impl(
    subscription_id: int,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """语料供给状态快照 (2026-09-07 领域层 agent — 纯查询零 LLM)。

    agent 判据③输入: 区分"词窄 (需扩词) / 语料边界窄 (池内 sub 增量到自然速率,
    需 widen_pool) / 名录旧 (catalog 需月度刷新) / 采集停 (collecting_ok=false) /
    ArcticShift 限流中 (arctic.limited)"。

    返回: sub_pool (active 数 + reserve 分层),
          近 7 天逐日 post_store 新帖 (语料增量趋势), catalog (total/last_updated),
          arctic (limited/retry_after — 读 DB 熔断 source_circuit, 跨进程共享),
          pipeline_recent (该订阅最近 5 轮 pipeline 的 matched/pooled — v2.1:
          连续 matched=0 → 词在语料捞不到 (词耗尽/词错, agent 换词);
          corpus_today 暴跌 → 语料 intake 停 (等采集, 非词问题)。
          2026-09-09 (C-2): 词搜腿退役 — 不再返回 word_search 字段。
          2026-09-11: 池外定向改为「加清单 → 服务端排队取货」(vibe_sub_list_update);
          原 vibe_search_probe 已下线, 词在语料捞不捞得到看 pipeline_recent。
    """
    key = _require_auth_read(headers)
    conn = _init_db()
    try:
        row = conn.execute(
            "SELECT s.product_id, s.api_key FROM product_subs s "
            "JOIN api_keys a ON a.api_key=s.api_key "
            "WHERE s.id=? AND s.api_key=?",
            (subscription_id, key)).fetchone()
        if not row:
            return _err("订阅不存在或不属于你", "check the subscription_id or use vibe_list_subs")
        today = time.strftime("%Y-%m-%d")
        now_ts = time.strftime("%Y-%m-%d %H:%M:%S")
        # ① sub 池 + 储备分层 (全局 — 语料边界, 非订阅专属)
        n_active = conn.execute(
            "SELECT COUNT(*) FROM sub_monitor WHERE status='active'").fetchone()[0]
        reserve = dict(conn.execute(
            "SELECT tier, COUNT(*) FROM sub_reserve GROUP BY tier").fetchall() or [])
        # ② 词搜节奏 — 2026-09-09 (C-2) 退役: 原查 run_log words / word_queue
        #    pending, 词搜腿停用后冻结失真, 移除 (2026-09-11: 池外定向走
        #    加清单 → 服务端排队取货, 不再有 probe 入口)
        # ③ 近 7 天逐日 post_store 新帖 (语料增量趋势)
        trend = []
        for i in range(7, 0, -1):
            day = time.strftime("%Y-%m-%d",
                                time.localtime(time.time() - i * 86400))
            n = conn.execute(
                "SELECT COUNT(*) FROM post_store WHERE fetched_at LIKE ?",
                (day + "%",)).fetchone()[0]
            trend.append({"date": day, "new_posts": n})
        n_today = conn.execute(
            "SELECT COUNT(*) FROM post_store WHERE fetched_at LIKE ?",
            (today + "%",)).fetchone()[0]
        # ④ catalog 名录新鲜度
        cat_total = conn.execute("SELECT COUNT(*) FROM sub_catalog").fetchone()[0]
        cat_updated = conn.execute(
            "SELECT MAX(updated_at) FROM sub_catalog").fetchone()[0]
        # ⑤ ArcticShift 限流态 (DB 熔断 — v3-backend/mcp 跨进程共享)
        arctic = {"limited": False, "retry_after": None}
        try:
            from vibedollar_v2.pipeline.monitoring import circuit_state
            cs = circuit_state("arctic_shift")
            arctic = {"limited": cs.get("state") == "open",
                      "skip": cs.get("skip", False),
                      "probe": cs.get("probe", False)}
            if arctic["limited"]:
                row2 = conn.execute(
                    "SELECT next_probe_at FROM source_circuit "
                    "WHERE source='arctic_shift'").fetchone()
                arctic["retry_after"] = (row2[0] if row2 else None)
        except Exception:  # noqa: BLE001 — 熔断读取失败降级 closed
            pass
        # ⑥ 该订阅最近 pipeline 轮产出 (v2.1 缺口3 — 区分"语料没新帖"
        # vs "词在语料捞不到"): run_log pipeline_sub 每轮打点 kws/matched/pooled;
        # 连续多轮 matched=0 → 词耗尽 (agent 换词/probe); 语料 intake 跌 →
        # corpus 边界 (等采集恢复)。product 列存 'sub<id>'。
        recent_rounds = []
        try:
            rr = conn.execute(
                "SELECT ts, detail FROM run_log WHERE event='pipeline_sub' "
                "AND product=? ORDER BY id DESC LIMIT 5",
                (f"sub{subscription_id}",)).fetchall()
            for ts, detail in reversed(rr):
                # detail 形如 "kws=15 matched=0 scored=0 pooled=0"
                kv = {}
                for seg in str(detail or "").split():
                    if "=" in seg:
                        k, v = seg.split("=", 1)
                        kv[k] = v
                # 2026-09-18 (P1): blocked=<gate> 只在闸门命中时出现 —
                # 运维/调用方一眼区分"缺配置(永远不会跑)"与"跑了但没料"。
                recent_rounds.append({"ts": ts,
                                      "matched": kv.get("matched"),
                                      "pooled": kv.get("pooled"),
                                      "blocked": kv.get("blocked") or ""})
        except Exception:  # noqa: BLE001 — 最近轮读取失败不影响主返回
            pass
        # 2026-09-22 (owner: "todo/progress ... 做成日志就行了, 人工不要参与"):
        #   把该订阅的循环日志原样摊开 —— 匹配轮 + 阻塞 + 领取 + 交回,
        #   只读不改 (人/agent 看账, 不需要按提示操作)。
        # 2026-09-22 (隔离实测 "库存 ≠ 可交付"): `stock` 数的是状态可交付的行, 但 **new 不存正文**
        #   (C5: 领取时才从 post_store 附着) —— 正文随 post_store 滚动清理后, 这些行在领取时
        #   只会被"无正文→不交付"清掉 (vibe_leads 里的 skipped_no_body)。实测 366: 715 条 new
        #   只有 ~230 条取得到正文 → "宣示可领取 725" 与"实际领得到"是两回事。
        #   这里把两个数一起摊开 (只算 new; sent 已附着正文)。
        _stock_no_body = -1
        try:
            _stock_no_body = conn.execute(
                "SELECT COUNT(*) FROM lead_pool lp WHERE lp.sub_id=? AND lp.status='new' "
                "AND NOT EXISTS (SELECT 1 FROM post_store p WHERE p.url = lp.url)",
                (subscription_id,)).fetchone()[0]
        except Exception:  # noqa: BLE001 — 诊断项失败不影响主返回
            pass
        _loop_log_rows = []
        try:
            _ll = conn.execute(
                "SELECT ts, event, ok, detail FROM run_log WHERE product=? "
                "AND event IN ('pipeline_sub','pipeline_blocked',"
                "'intake_claim','intake_score','face_sd','stale_judge') "
                "ORDER BY id DESC LIMIT 30",
                (f"sub{subscription_id}",)).fetchall()
            for ts, ev, okf, detail in reversed(_ll):
                _loop_log_rows.append({"ts": ts, "event": ev,
                                       "ok": int(okf or 0),
                                       "detail": str(detail or "")})
            # 面变更 (词/清单) 各有自己的流水表 —— 合进这本账, 一张时间线才解释得了
            # "为什么这一轮变了" (词按 batch 归组, 免得一次加 100 词刷满 30 条)
            try:
                for ts, action, n, via in conn.execute(
                        "SELECT MIN(ts), action, COUNT(*), MIN(via) FROM kw_change_log "
                        "WHERE sub_id=? GROUP BY batch_id, action ORDER BY MIN(id) DESC "
                        "LIMIT 20", (subscription_id,)).fetchall():
                    _loop_log_rows.append({
                        "ts": ts, "event": "face_kw", "ok": 1,
                        "detail": "action=%s n=%d via=%s" % (action, int(n or 0), via or "-")})
            except Exception:  # noqa: BLE001
                pass
            try:
                for ts, action, sub2, via in conn.execute(
                        "SELECT ts, action, sub, via FROM sub_change_log "
                        "WHERE sub_id=? ORDER BY id DESC LIMIT 20",
                        (subscription_id,)).fetchall():
                    _loop_log_rows.append({
                        "ts": ts, "event": "face_sub", "ok": 1,
                        "detail": "action=%s sub=%s via=%s" % (action, sub2 or "-", via or "-")})
            except Exception:  # noqa: BLE001
                pass
            _loop_log_rows.sort(key=lambda x: str(x.get("ts") or ""))
            _loop_log_rows = _loop_log_rows[-30:]
        except Exception:  # noqa: BLE001 — 日志读取失败不影响主返回
            pass
        return {"ok": True, "data": {
            "sub_pool": {"active": n_active,
                         "reserve": {"deep": reserve.get("deep", 0),
                                     "shallow": reserve.get("shallow", 0)}},
            "corpus_trend_7d": trend, "corpus_today": n_today,
            "catalog": {"total": cat_total,
                        "last_updated_at": cat_updated or ""},
            "arctic": arctic,
            "pipeline_recent": recent_rounds,   # v2.1: 该 sub 最近 5 轮 matched/pooled
            # 2026-09-22: 循环日志 (匹配轮/阻塞/领取/交回 最近 30 条, 时间正序)
            "log": _loop_log_rows,
            # 2026-09-22: 库存的"可用"口径 —— new 里**取不到正文**的行数 (领取时会被 C5 清掉,
            # 不交付不计费)。可用库存 ≈ new - new_no_body; sent 已附着正文, 不在此列。
            "stock_no_body": _stock_no_body,
            "checked_at": now_ts}}
    finally:
        conn.close()


# ── v2.2 sub 锚点: sub 清单数据面 (2026-09-09 — docs/sub-anchor-search- ──
#    redesign-20260909.md §4/§5-①). agent 显式定义订阅搜索面 = 清单 sub;
#    彻底锚点后 product_match 只在该订阅清单 sub 语料内匹配。
_SUB_LIST_MAX = 100  # 单订阅清单上限 (防超大清单)


@mcp.tool()
def vibe_outreach(
    what: str = "advice",
    action: str = "sent",
    delivered_id: int = 0,
    lead_id: int = 0,
    permalink: str = "",
    draft: str = "",
    include_body: bool = True,
    include_prompt: bool = True,
    reddit_username: str = "",
    reddit_karma: int = -1,
    reddit_account_age_days: int = -1,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """触达助手（2026-10-19 合并 vibe_outreach_advice / _sent / _declare / _confirm_link / _profile）。

    what="advice"（默认）: 这条线索能不能回 + 草稿（delivered_id 或 lead_id 二选一）
    what="profile":        填/更新你的 Reddit 账号信息（用户名 + karma + 账号年龄）
    what="log":            记录发送状态，action 区分三种：
        action="sent"（默认）: 「我已发送」即时确认
        action="declare":      声明已发（零网络请求，进"待确认"，**不算已发出**）
        action="confirm":      贴回复链接确认触达（服务端按 comment_id 查证后登记为已发出）

    三种 log 的区别是**可信度递进**：declare 只是声明、sent 是自我确认、confirm 是服务端查证。
    """
    _w = (what or "advice").strip().lower()
    if _w == "advice":
        return _outreach_advice_impl(delivered_id=delivered_id, draft=draft,
                                     include_body=include_body,
                                     include_prompt=include_prompt,
                                     lead_id=lead_id, headers=headers)
    if _w == "profile":
        return _outreach_profile_impl(reddit_username=reddit_username,
                                      reddit_karma=reddit_karma,
                                      reddit_account_age_days=reddit_account_age_days,
                                      headers=headers)
    if _w == "log":
        _a = (action or "sent").strip().lower()
        if _a == "sent":
            return _outreach_sent_impl(delivered_id=delivered_id, lead_id=lead_id, headers=headers)
        if _a == "declare":
            return _outreach_declare_impl(delivered_id=delivered_id, lead_id=lead_id, headers=headers)
        if _a == "confirm":
            return _outreach_confirm_impl(delivered_id=delivered_id, permalink=permalink, headers=headers)
        return _err("what='log' 时 action 只支持 sent / declare / confirm，收到 %r" % action,
                    'pass action="sent" (self), "declare" (pending) or "confirm" (with permalink)')
    return _err("what 只支持 advice / profile / log，收到 %r" % what,
                'pass what="advice" (default), "profile" or "log"')



@mcp.tool()
def vibe_outreach_sent(
    delivered_id: int = 0,
    lead_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_outreach(...)。「我已发送」自我确认。'''
    return _moved("vibe_outreach_sent", "vibe_outreach", {"what": "log", "action": "sent", "delivered_id": delivered_id, "lead_id": lead_id})



def _outreach_sent_impl(
    delivered_id: int = 0,
    lead_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """「我已发送」即时确认 (P2b — 2026-09-14)。

    ⚠️ **app 界面已不再有「我已发送」按钮** (owner 2026-09-14: "评分后就自动监控") ——
    线索一判为相关就进入监控集合, 发现任务按用户名自动跑 (每 6 小时), 命中即登记并起
    T+24h/72h/7d 存活时钟。本工具留给 **agent** 用: 想立刻确认某一条时调它。

    id 参数: **delivered_id 是推荐值** (交付行 id, 见 progress.todo.to_mark.delivered_ids /
      vibe_delivered 的行 id); 传候选 id (lead_id) 也认 (内部自动映射)。

    服务端会**立刻**去那条帖里找你账号的评论 (1 个请求, 不吃缓存):
      · 找到了 → 登记 (comment_id/发布时间/存活状态/赞数/回复数) + **自动把结果标成
        `contacted`**(仅在你还没标过时), 之后自动复查存活;
      · 暂时没找到 → 记 `unknown`(不标结果 — 没找到评论就没有"已触达"这回事) 并交给
        按用户名的增量发现继续盯 (刚发可能还没进档案)。

    前置: 用户需在 **app 侧栏「Reddit account」** 填过用户名 (工具 `vibe_outreach_profile`)。
    """
    key = _require_auth(headers)
    _ensure_schema()   # 2026-09-2x P0: 原裸调 _init_db() 每次泄漏一个池连接
    from vibedollar_v2.pipeline import outreach_monitor as _om
    from vibedollar_v2.pipeline.metrics import resolve_delivered_id
    # 2026-09-2x (第三轮干净 agent 实测): 本工具内部按**交付行 id** 查 (delivered_log.id),
    #   但参数名是 lead_id —— 喂候选 id 会报 "lead not found for this account";
    #   而 progress.args 里 delivered_ids(4 位) 与 lead_ids(7 位候选) 同时出现, agent 极易传错。
    #   现在两种都认 (先按交付行 id, 找不到再把候选 id 映射过来)。
    _any = int(delivered_id or lead_id or 0)
    if not _any:
        return _err("需要 id: 传 delivered_id (交付行 id, 推荐) 或 lead_id (候选 id)",
                    "pass delivered_id (preferred) or lead_id")
    did = resolve_delivered_id(key, _any)
    if not did:
        return _err("找不到这个 id 的交付行 (交付行 id 与候选 id 都试过了)",
                    "delivered_id comes from vibe_delivered / progress.todo.to_mark")
    try:
        return _om.mark_sent(key, did)
    except Exception as e:  # noqa: BLE001
        return _err(f"登记失败: {type(e).__name__}", "retry later")


@mcp.tool()
def vibe_outreach_declare(
    delivered_id: int = 0,
    lead_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_outreach(...)。声明已发（进待确认，不算已发出）。'''
    return _moved("vibe_outreach_declare", "vibe_outreach", {"what": "log", "action": "declare", "delivered_id": delivered_id, "lead_id": lead_id})



def _outreach_declare_impl(
    delivered_id: int = 0,
    lead_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """**声明已发** (零网络请求, 立即返回) —— 进了"待确认", 但**不算已发出**。

    owner 2026-09-23: "点击复制草稿就默认用户声明已发, 然后进入确认流程"。
    复制草稿后调用它, 线索就离开"待处理"(不再堆积), 由服务端确认流程接手:
      · 确认**只能**由服务端在帖里真找到你的评论时发生 (评论 id 是唯一证据) ——
        那时才写 outreach_posted_at 并计入 sent / 回复率;
      · 没确认到就一直停在"待确认" (不计入 sent, 也不会退回待处理)。
    前提: 先在 app 侧栏「Reddit account」填用户名 (vibe_outreach_profile), 否则永远
    无法确认。想立刻核对某一条时用 vibe_outreach_mark_sent (1 个请求)。

    id 参数: 与 mark_sent 同款 —— delivered_id (推荐) 或候选 lead_id 都认。
    """
    key = _require_auth(headers)
    _ensure_schema()
    from vibedollar_v2.pipeline import outreach_monitor as _om
    from vibedollar_v2.pipeline.metrics import resolve_delivered_id
    _any = int(delivered_id or lead_id or 0)
    if not _any:
        return _err("需要 id: 传 delivered_id (交付行 id, 推荐) 或 lead_id (候选 id)",
                    "pass delivered_id (preferred) or lead_id")
    did = resolve_delivered_id(key, _any)
    if not did:
        return _err("找不到这个 id 的交付行 (交付行 id 与候选 id 都试过了)",
                    "delivered_id comes from vibe_delivered / progress.todo.to_mark")
    try:
        return _om.declare_sent(key, did)
    except Exception as e:  # noqa: BLE001
        return _err(f"声明登记失败: {type(e).__name__}", "retry later")


@mcp.tool()
def vibe_outreach_confirm_link(
    delivered_id: int = 0,
    permalink: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_outreach(...)。贴链接，服务端查证后登记为已发出。'''
    return _moved("vibe_outreach_confirm_link", "vibe_outreach", {"what": "log", "action": "confirm", "delivered_id": delivered_id, "permalink": permalink})



def _outreach_confirm_impl(
    delivered_id: int = 0,
    permalink: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """**贴回复链接确认触达** (2026-09-23 owner): 服务端按 comment_id 查证后登记为「已发出」。

    为什么必须要有这个入口: 如果 Reddit 把你的回复删了 (AutoMod 秒删 / 作者自删), 公开档案里
    这条评论的作者会变成 `[deleted]`、正文 `[removed]` → **按用户名发现永远认不出** (2026-09-23
    owner 实测: 交付线索 4201 的回复正是这种)。这时只有你贴出那条回复的链接, 我们才能按
    comment_id 查证它确实存在、确实挂在这条线索的帖下。

    - 链接形如 `https://www.reddit.com/r/<sub>/comments/<post>/<slug>/<comment_id>/`;
    - 成立即登记 (comment_id / 发布时间 / 存活状态 / 赞数 / 回复数) → 计入 sent; 即使档案显示
      `[deleted]`/`[removed]` 也算"已发出 (已被删)", 后续按 T+24h/72h/7d 照常复查;
    - 档案里查不到 → 留在「待确认」并如实告诉你 (不会硬记成已发出)。
    """
    key = _require_auth(headers)
    _ensure_schema()
    from vibedollar_v2.pipeline import outreach_monitor as _om
    from vibedollar_v2.pipeline.metrics import resolve_delivered_id
    if not str(permalink or "").strip():
        return _err("需要 permalink: 你那条回复的链接", "pass the comment permalink")
    did = resolve_delivered_id(key, int(delivered_id or 0)) if delivered_id else 0
    if not did:
        return _err("需要 delivered_id (交付行 id, 见 vibe_delivered 的行 id)",
                    "delivered_id comes from vibe_delivered")
    try:
        return _om.confirm_by_link(key, did, permalink)
    except Exception as e:  # noqa: BLE001
        return _err(f"确认失败: {type(e).__name__}", "retry later")


@mcp.tool()
def vibe_outreach_profile(
    reddit_username: str = "",
    reddit_karma: int = -1,
    reddit_account_age_days: int = -1,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_outreach(...)。你的 Reddit 账号信息。'''
    return _moved("vibe_outreach_profile", "vibe_outreach", {"what": "profile", "reddit_username": reddit_username, "reddit_karma": reddit_karma, "reddit_account_age_days": reddit_account_age_days})



def _outreach_profile_impl(
    reddit_username: str = "",
    reddit_karma: int = -1,
    reddit_account_age_days: int = -1,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """填写/更新 L4 账号信息 (触达助手): **Reddit 用户名** + karma + 账号年龄(天)。

    - `reddit_username` 是**监控的唯一前提**: 我们只按它去公开档案里找**你自己**发的评论,
      用来确认"他到底发了没有 / 现在还在不在"; 不填则无法确认 (也不会去猜)。
    - karma / 账号年龄只作**门槛提示** (AutoMod 常拦低 karma 新号); 传 -1 表示不改。
    - 隐私: 只查你给的这个用户名, 且只与**你自己领过的线索**匹配; 不追踪第三方、不建画像。
    """
    key = _require_auth(headers)
    # 2026-09-2x P0: 原实现 conn = _init_db() 之后**两条分支都不 close** —— 池连接
    # 每次调用泄漏一个 (app 打开工作台就调它回显侧栏) → 40 池打满后全服务 PoolError。
    # 现在整段包在 try/finally 里, 任何 return/异常路径都归还。
    conn = _init_db()
    try:
        uname = str(reddit_username or "").strip().lstrip("/")
        if uname.lower().startswith("u/"):
            uname = uname[2:]
        sets, args = [], []
        if uname:
            sets.append("reddit_username=?")
            args.append(uname)
        if int(reddit_karma) >= 0:
            sets.append("reddit_karma=?")
            args.append(int(reddit_karma))
        if int(reddit_account_age_days) >= 0:
            sets.append("reddit_account_age_days=?")
            args.append(int(reddit_account_age_days))
        if not sets:
            # 只读模式: 不传任何字段 = 读当前档案 (app 侧栏"个人信息"用它回显)
            from vibedollar_v2.pipeline import outreach_advice as _oa2
            p0 = _oa2.account_profile(key)
            # 2026-09-24 (owner: "能监控账号的 karma 值变化吗" → 批 1+2): 只读分支把**两条曲线**一起回 ——
            #   ① self 用户自报总分 (他每次保存记一笔); ② observed 我们观测到的赞 (每日机器快照)。
            #   两者口径不同, 界面必须分开显示 (见 pipeline/karma_obs.py 的模块注释)。
            _karma = {}
            try:
                from vibedollar_v2.pipeline import karma_obs as _ko
                _karma = _ko.series(key, days=90)
                _karma["now"] = _ko.observed(key)
            except Exception as e:  # noqa: BLE001 — 趋势读失败不影响档案回显
                _karma = {"error": str(e)[:80]}
            return {"ok": True, "profile": {"reddit_username": p0.get("reddit_username"),
                                            "reddit_karma": p0.get("reddit_karma"),
                                            "reddit_account_age_days":
                                                p0.get("reddit_account_age_days")},
                    "karma": _karma}
        # 2026-09-23 (§3.19, owner 换号实测): **换用户名 = 换人** —— 发现游标必须一起清空。
        #   否则旧账号留下的游标会把新账号的历史评论整段跳过 (静默丢数据; 与 §3.15 同族)。
        #   只在用户名**真的变了**时清, 免得每次保存 profile 都触发一次全量回看。
        if uname:
            try:
                _prev = conn.execute(
                    "SELECT COALESCE(reddit_username, '') FROM api_keys WHERE api_key=?",
                    (key,)).fetchone()
                if str(dict(_prev).get("coalesce") or "") != uname:
                    sets.append("outreach_discover_at=NULL")
            except Exception:  # noqa: BLE001 — 读旧值失败就不清 (保守)
                pass
        args.append(key)
        try:
            conn.execute("UPDATE api_keys SET " + ", ".join(sets) + " WHERE api_key=?", tuple(args))
            conn.commit()
            # 2026-09-2x (owner: "karma 的提升——也就是养号, 这的确是个问题"): 每次真实更新
            #   profile 就记一次 karma 快照 —— vibe_account_ramp 的养号趋势靠它。
            try:
                if int(reddit_karma) >= 0:
                    _pn = conn.execute(
                        "SELECT reddit_karma, reddit_account_age_days FROM api_keys "
                        "WHERE api_key=?", (key,)).fetchone()
                    conn.execute(
                        "INSERT INTO account_karma_log (api_key, karma, account_age_days, ts, source) "
                        "VALUES (?,?,?,?, 'self')",
                        (key, int((_pn or [0])[0] or 0), int((_pn or [0, 0])[1] or 0),
                         time.strftime("%Y-%m-%d %H:%M:%S")))
                    conn.commit()
            except Exception:  # noqa: BLE001 — 快照失败不影响档案写入
                pass
        except Exception as e:  # noqa: BLE001
            return _err(f"保存失败: {type(e).__name__}", "retry later")
        from vibedollar_v2.pipeline import outreach_advice as _oa
        p = _oa.account_profile(key)
        return {"ok": True, "profile": {"reddit_username": p.get("reddit_username"),
                                        "reddit_karma": p.get("reddit_karma"),
                                        "reddit_account_age_days": p.get("reddit_account_age_days")},
                "note": "已保存。之后我们每 6 小时按这个用户名增量发现你的触达, "
                        "并在 T+24h/72h/7d 复查存活。"}
    finally:
        conn.close()


@mcp.tool()
def vibe_outreach_advice(
    delivered_id: int = 0,
    draft: str = "",
    include_body: bool = True,
    include_prompt: bool = True,
    lead_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_outreach(...)。能不能回 + 草稿。'''
    return _moved("vibe_outreach_advice", "vibe_outreach", {"what": "advice", "delivered_id": delivered_id, "draft": draft, "include_body": include_body, "include_prompt": include_prompt, "lead_id": lead_id})



def _outreach_advice_impl(
    delivered_id: int = 0,
    draft: str = "",
    include_body: bool = True,
    include_prompt: bool = True,
    lead_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """触达建议 (P2 — 2026-09-14): 这条线索**能不能回** + **草稿**。

    ⚠️ **P4 (2026-09-18) 这条工具要的是 `delivered_id`, 不是 `lead_id`。**
      两套 id 空间同名, 混用必踩 (e2e 实测: 把 `vibe_export_leads` 的 id 传进来
      只会得到 "lead not found for this account"):
        · **delivered_id** (本工具) = `delivered_log.id` —— 见 `vibe_delivered` 的
          `delivered_id`、`vibe_export_leads` 的 `delivered_id` 字段、
          `vibe_submit_score` 回执里的 `delivered_id`;
        · `lead_id` (候选本体) = `lead_pool.id` —— 给 `vibe_submit_score` /
          `vibe_recover_lead` 用, **不要**传进来。
      参数 `lead_id` 仅为兼容旧调用方保留 (**deprecated**): 它同样必须是
      delivered_id; 若传的是候选 id, 返回里会明确指出并**给出该传的那个 id**。

    **草稿由 agent 写** (owner 2026-09-14 定调): 服务端零 LLM, 只提供三样 ——
      · `draft_prompt` → **给 agent 的写作任务书**: 线索上下文 (sub/标题/**正文摘录
        (≤4000 字, 同一响应里还有全文 body)**/关键词/结论/理由/社区门槛/**该社区规则要点
        (命中项 + 原文片段 ≤300 字 + 规则页链接, 标注「归档快照」)**) + **8 条硬约束**
        + **12 句通过自检的范例** (few-shot, 按形态分组)。
        用你这侧的 LLM 据此写一版**贴题**的英文回复 —— 没有正文就只能靠标题泛泛而谈,
        所以本轮补上了取正文 (2026-09-14: 原 `record_lead_state` 根本没 SELECT body)。
      · `drafts[]`    → 那 12 句模板本身 (app 直接可用的兜底; 也是上面那份 few-shot 的来源)。
      · `draft_check` / `draft_saved` → 把成稿放进 **`draft` 参数**传回来 = **交稿**:
        服务端按**同一套规则**复核 (≤18 词 / 无链接 / 无推销 / 无诱饵 / 非全大写 / emoji≤1 /
        先帮到人 / **不承诺代为审阅/制作/赠送**) 并**落库** —— app 的线索卡片会**优先显示这一版**
        (模板退为备选)。第 8 条是 2026-09-15 owner 决策 #3: 「我帮你审一下」是**服务要约**,
        另一个被删主因 (该 sub 的 no_service_offers 针对的就是这个)。
      · `outreach_draft` / `draft_source` → 当前卡片上那一版来自 agent 还是模板。

    返回**一个结论** + 四层明细:

      title / url / sub      → 线索定位
      body / body_source     → **线索正文** (≤40000, 与 `vibe_leads` 同口径; 多源回退:
                               交付快照 → lead_pool → post_store → comment_store)。
                               `body_source` 说明取自哪一层 (`snapshot`/`lead_pool`/
                               `post_store`/`comment_store`), 哪层都没有 = `empty` ——
                               此时**只能靠标题写草稿**, 别硬编具体处境 (unknown 不许编)。
                               **`include_body=False`**: 不查不回传 (body 空, `body_source`
                               = `omitted`, 任务书也不带摘录) —— **app 端就该这么调**
                               (它只渲染判定与草稿, 正文另有来源; 首屏 3 条各带 ≤40KB 是浪费)。
                               写草稿的 agent 保持默认 True (这正是 A 参数存在的理由)。
      verdict / verdict_zh   → can_reply 可以回 | careful 谨慎回 | dont_reply 别回
      blockers[]             → 一票否决项: thread_removed / thread_locked / thread_archived /
                               dup_delivered / restrict_commenting /
                               acct_age_block{need,have} / karma_block{need,have}
      reasons[]              → 不否决但要知道: c_rate_hard{rate} / c_rate_care{rate} /
                               flair_required / karma_low{karma} / over18 / mod_post /
                               l3_failed{failed} / rule_no_selfpromo /
                               rule_selfpromo_conditional (**中性: 不参与降级**)
      unknowns[]             → **数据缺口**: l1_missing / l1_rate_missing / l1_low_sample /
                               l2_stale{at} / l4_missing / gate_unverifiable{gates}
      rules                  → **该社区归档规则**的机器视图 (2026-09-15 owner 7 条决策):
                               available(归档里有规则原文?) / source(rules_api|submit_text|none) /
                               missing / url / fetched_at / bans[] / selfpromo_policy /
                               gates{gate_account_age,gate_karma} / gates_stated[] /
                               gate_evidence{} / enforcement_notes[] / scope
                               (话题范围; 2026-09-18 起 det=scope 的版规标题**也落这里**
                                = {"text": ...}, 写库截 200 字 —— 只作提示、**不产判定**,
                                进任务书时是单独一行「- 话题范围: …」)
                               ⚠️ 三条纪律: ① available=false = **未知**, 界面必须显示
                               「未知 + 规则页链接」, **绝不能显示「无限制」**; ② 规则是**快照**
                               (r/SaaS 归档 7 条 vs 当前 11 条) → 一律带 fetched_at + 链接;
                               ③ **没命中 ≠ 没限制**。
                               第一批只接 4 个 code (no_selfpromo 三态 / gate_account_age /
                               gate_karma / no_service_offers), 其余 18 个 code 不出判定、不写卡片。
                               规则类里**只有**「归档门槛 × 你已填的账号值确实不达标」才产 blocker
                               (acct_age_block/karma_block) —— 拿快照一票否决会误杀。
      ↑ 三者都是 **稳定 code + 参数** (如 `{"code":"c_rate_care","rate":19}`), **不含散文** ——
        面向界面的调用方按语言渲染 (仓库 R14: 服务端文案按语言取), agent 直接读 code 即可;
        完整清单见 `outreach_advice.CODES`
      drafts[]               → ≤18 词价值优先英文草稿 (Reddit 上回帖就是英文), 每个带 why;
                               draft_start 是建议默认展示的那一条 (按线索轮转)
      draft_form             → post (帖下评论) | comment (评论下回复)
      layers                 → L1 sub 背景 / L2 这一条 / L3 草稿自检 / L4 账号
      evidence_level         → 证据分层 (检索到 ≠ 有互动 ≠ 有结果, 分开记)

    ⚠️ 诚实边界 (务必转述给用户):
      1. **不代发**: 我们只给结论 + 草稿, 发送由用户自己的账号完成; 逐条人工确认 (§6 红线)。
      2. **无数据 ≠ 安全**: 该 sub 没抽样、L2 缓存过期、账号没填 —— 这些一律降到"谨慎回"
         并写进 unknowns, 绝不因为"不知道"就说"可以回"。
      3. 抽样率是**参考权重, 不是安全保证**; 发前请再看一眼原帖 (L2 缓存 TTL 1 天)。
      4. 本工具**零外部请求** (只读缓存), 返回"数据未就绪"也不会去现拉。
    """
    key = _require_auth_read(headers)
    _ensure_schema()   # 2026-09-2x P0: 原裸调 _init_db() 每次泄漏一个池连接
    from vibedollar_v2.pipeline import outreach_advice as _oa
    # ── P4: 两个参数名都收, 但语义**只有一种** = delivered_id ────────────────
    #   · 都传了且不同 -> 直接报错 (不猜): 猜错等于把 A 的建议安到 B 头上。
    #   · 只传 lead_id (旧调用方) -> 当 delivered_id 用; 传的是候选 id 时由
    #     _oa.id_space_error 分辨并告诉调用方该传哪个 (不再"lead not found")。
    _did = int(delivered_id or 0)
    _lid = int(lead_id or 0)
    if _did and _lid and _did != _lid:
        return {"ok": False, "id_kind_expected": "delivered_id",
                "error": ("delivered_id=%s 与 lead_id=%s 同时传入且不同值 —— 本工具"
                          "只按 delivered_id 定位, 请只传 delivered_id。"
                          % (_did, _lid)),
                "hint": "pass only delivered_id (vibe_export_leads.delivered_id)"}
    _id = _did or _lid
    if _id <= 0:
        return {"ok": False, "id_kind_expected": "delivered_id",
                "error": ("缺少 delivered_id —— 本工具要的是**交付 id** "
                          "(delivered_log.id), 见 vibe_export_leads 的 delivered_id "
                          "字段或 vibe_delivered 的 id。传 lead_pool.id 会找不到。"),
                "hint": "pass delivered_id (a delivered_log id)"}
    try:
        out = _oa.advise(key, _id, str(draft or ""), bool(include_body), bool(include_prompt))
    except Exception as e:  # noqa: BLE001
        return _err(f"建议生成失败: {type(e).__name__}", "retry later")
    # 2026-09-2x (owner: "回执里驱动下一步的字段, 要包含现阶段的完成程度"):
    #   触达阶段的进度 = 已交付 N 条 / 有草稿 M 条 / 还差 K 条 / 已发未标结果 J 条,
    #   next.do 给出下一条该处理的 delivered_id (或该去 vibe_mark_leads)。
    #   连库失败绝不影响建议本身 —— 进度块是附加信息。
    # 2026-09-2x (owner 两次澄清: 1) "Don't reply 不生成草稿吗?" 2) "我的意思是要写, 但是没有")
    #   → **账号门槛型**的 dont_reply (karma/账号年龄不够) 仍然要**写草稿**:
    #     内容能回, 只是这个号现在发不出去/会被 AutoMod 拦; 门槛是可补齐的,
    #     草稿先备好 (owner: 要写, 但是没有)。
    #   只有**内容级否决** (帖子已删/locked/社区禁回 等, 非 archive_gate 门槛) 才
    #     不下发任务书 + 记 draft_skip —— 那种写了也没用。
    _ACCT_GATE_CODES = ("karma_block", "acct_age_block")
    _content_veto = False   # 供下方 draft_skip 写入使用 (非 dict 响应时保持 False)
    if isinstance(out, dict):
        _verdict = str(out.get("verdict") or "")
        _pv = out.get("publish_verdict") or {}
        _blocks = out.get("blockers") or []
        _acct_only = bool(_blocks) and all(
            str((b or {}).get("code") or "") in _ACCT_GATE_CODES for b in _blocks)
        _acct_gate = (str(_pv.get("basis") or "") == "archive_gate" and _acct_only)
        _content_veto = (_verdict == "dont_reply" and not _acct_gate)
        if _verdict == "dont_reply":
            out["draft_hold"] = {
                "level": ("content" if _content_veto else "account"),
                "blocks": _blocks,
                "basis": _pv.get("basis") or "",
                "note": ("内容级否决 (帖子已删/社区禁回等) —— 不写草稿" if _content_veto else
                         "账号门槛不够 (karma/账号年龄) —— **草稿照写**, 门槛补齐后再发出; "
                         "服务端只提示, 发不发由你判")}
        # 2026-09-23 (§3.20): **账号安全熔断** —— 7 天内被移除 ≥2 条 → 这个号先停发。
        #   不写草稿不是惩罚, 是为了不让"反复被删"把账号送进封禁 (owner 的号就是这么没的)。
        _thr = out.get("throttle") or {}
        if _thr.get("limited"):
            out["draft_hold"] = {
                "level": "throttle",
                "blocks": _blocks,
                "note": ("冷号节流: " + "; ".join(_thr.get("reasons") or []) +
                         " —— 新号一天连发多条触达是最典型的 spam 指纹：降低频率，先把这个账号用一段时间再发")}
            out["draft_prompt"] = ""
            out["drafts"] = []
            out["draft_allowed"] = False
            _content_veto = True
        _pause = out.get("pause") or {}
        if _pause.get("paused"):
            out["draft_hold"] = {
                "level": "account_pause",
                "blocks": _blocks,
                "note": ("账号触达暂停中: 7 天内 %s 条评论被移除 (最近一次 %s) —— 至 %s 前先别发, "
                         "去别的帖子做正常互动养号; 反复被删会触发账号级封禁"
                         % (_pause.get("removed_7d"), _pause.get("last_removed") or "-",
                            _pause.get("until") or "-"))}
            out["draft_prompt"] = ""
            out["drafts"] = []
            out["draft_allowed"] = False
            _content_veto = True
        else:
            out["draft_allowed"] = not _content_veto
        if _content_veto:
            out["draft_prompt"] = ""
            out["drafts"] = []
        if str(draft or "").strip() and _verdict == "dont_reply":
            out["draft_warn"] = ("该条 verdict=dont_reply (" +
                                 ("内容级否决" if _content_veto else "账号门槛未达") +
                                 "), 草稿已存 —— 确认门槛/判定后再发")
    if isinstance(out, dict):
        try:
            _ensure_schema()   # draft_skip 列 (幂等)
            _conn = _init_db()
            try:
                # 2026-09-2x: 判定"不该回"的条目标记 draft_skip —— 否则它永远空草稿,
                #   drafts_missing 永远 >0, 流程永远停在"写草稿"走不到"标结果"。
                #   口径不变 (drafts_missing 仍含它), 只是不再卡流程。
                # 2026-09-25: 连同**理由**一起落库 —— draft_hold 里本来就有 level + blocks(codes),
                #   以前只写 "dont_reply", 界面只能说"不回", 给不出"先养号 / 换一条"的建议。
                _hold = out.get("draft_hold") or {}
                _lv = str(_hold.get("level") or "")
                _codes = ",".join(sorted({str((b or {}).get("code") or "")
                                          for b in (_hold.get("blocks") or [])
                                          if (b or {}).get("code")}))[:120]
                _skip_reason = ((_lv + ":" + _codes) if _lv else "")[:160]
                if (_content_veto and not str(draft or "").strip()):
                    _conn.execute(
                        "UPDATE delivered_log SET draft_skip=?, draft_skip_reason=? "
                        "WHERE api_key=? AND id=?",
                        ("dont_reply", _skip_reason, key, int(_id or 0)))
                elif str(draft or "").strip():
                    _conn.execute(
                        "UPDATE delivered_log SET draft_skip='', draft_skip_reason='' "
                        "WHERE api_key=? AND id=?",
                        (key, int(_id or 0)))
                _conn.commit()
                # 2026-09-2x: 按**这条所在的订阅**统计触达欠账 (原来账号口径 ->
                #   在 355 上会显示别的订阅的 122 条欠稿并把别人的 id 塞进 next)
                _sub_of = None
                try:
                    _r = _conn.execute(
                        "SELECT sub_id FROM delivered_log WHERE api_key=? AND id=?",
                        (key, int(_id or 0))).fetchone()
                    if _r and _r[0]:
                        _sub_of = [int(_r[0])]
                except Exception:  # noqa: BLE001
                    _sub_of = None
                out.update(_outreach_progress_fields(_conn, key, sub_ids=_sub_of,
                                                     draft_saved_now=bool(draft)))
            finally:
                _conn.close()
        except Exception:  # noqa: BLE001
            pass
    return out


@mcp.tool()
def vibe_sub_safety(
    sub: str,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_community(kind="safety", sub=...)。

    社区安全参考数据（触达前看规则边界），参数只有 sub。
    """
    return _moved("vibe_sub_safety", "vibe_community",
                  {"kind": "safety", "sub": sub})



def _community_safety_impl(
    sub: str,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """查某个 subreddit 的**安全参考数据** (触达助手 P1 — 2026-09-14)。

    用途: 客户要在某条帖下发评论/回评论前, 判断"这个社区对回帖有多严"。
    数据来自**公开档案抽样**(零 Reddit 凭据, 服务端后台每 30 轮抽 1 个 sub)。

    返回字段 (有数据时):
      comment_removal_rate / comment_sample_n / comment_removed_n  ← **主参考**
        (回帖主要受"自我推广/无价值回复"规则 + mod 人工移除约束)
      post_removal_rate / post_sample_n / post_removed_n          ← 参考
        (发帖门槛是 karma/账号年龄/flair, 与回帖不是一回事)
      automod_rate / automod_n  ← AutoMod 过滤占比, 语义是**不确定**(常被事后放行)
      flair_rate / top_hours_utc ← 白拿: 该 sub 是否强制 flair / 最活跃时段(UTC)
      confidence / strictness_label / as_of / stale / source

    ⚠️ 诚实边界 (务必转述给用户, 不要包装成保证):
      1. **评论移除率 3% 的 sub 也可能删你的回复** —— 抽样率只是参考权重, **不是安全保证**;
         真正的判据是内容自检(像不像广告) + 账号资格(karma/年龄/是否被 ban) + 该 sub 规则。
      2. 实测同一 sub 两个率能差 30 倍(帖 99% / 评论 3%) → **只看删帖率会让人不敢回帖**,
         所以本工具以评论移除率为主口径。
      3. 无数据时返回 known=False + queued=True(**已排队, 稍后再查**) —— 此时
         **不要**把它当成"安全", 也不要当成"危险"。
    """
    _require_auth_read(headers)
    from vibedollar_v2.pipeline import sub_safety as _ss
    s = norm_sub(sub)
    if not s:
        return _err("sub 不能为空", "pass a subreddit name like 'SaaS' (no r/ prefix)")
    _ensure_schema()  # 幂等: 保证 sub_safety 表与相关列就绪 (2026-09-2x P0: 原裸调会泄漏池连接)
    try:
        return _ss.safety_view(s)
    except Exception as e:  # noqa: BLE001
        return _err(f"查询失败: {type(e).__name__}", "retry later")


@mcp.tool()
def vibe_account_ramp(
    subscription_id: int = 0,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已下线 2026-10-19】养号体检随养号功能一起下线。判断某社区是否适合你的账号用 vibe_community(kind="safety", sub=)；找候选社区用 vibe_sub_catalog(query=)。"""
    return _retired("vibe_account_ramp", "养号体检随养号功能一起下线。判断某社区是否适合你的账号用 vibe_community(kind='safety', sub=)；找候选社区用 vibe_sub_catalog(query=)")
@mcp.tool()
def vibe_commenter_profile(
    author: str,
    focus_sub: str = "",
    limit: int = 100,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_community(kind="profile", author=...)。

    看某人在哪些社区活跃 + 库内战况；focus_sub 可限定对标社区。
    """
    return _moved("vibe_commenter_profile", "vibe_community",
                  {"kind": "profile", "author": author, "focus_sub": focus_sub,
                   "limit": limit})



def _community_profile_impl(
    author: str,
    focus_sub: str = "",
    limit: int = 100,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """**某个人在哪些社区活跃** + 他在我们库里的战绩 (owner: "这 4 人在哪些 sub 活跃")。

    两条线各说一半:
      · `our_corpus` (零请求): 他只在我们**采集过的**社区里可见 —— 视野窄, 但赞数与评论原文是我们
        自己的快照;
      · `archive` (1 个请求): 他**真实的活跃面** (最近 `limit` 条公开评论, 按社区聚合)。
    实测差别很大: r/Accounting 那位 `Helpful_Dev`, 我们库里只有 3 个 sub, 档案里最近 100 条却是
    Warhammer/3D 打印为主 (r/Accounting 只占 11%) —— 属**路过型高手**。

    传 `focus_sub` 会额外算"目标社区占他最近活跃的比例"并给**确定性判定**:
    `resident` (>=30%, 值得当这个社区的语气样板) / `mixed` (10-30%) / `passer_by` (<10%, 不建议)。
    """
    key = _require_auth_read(headers)
    _ensure_schema()
    from vibedollar_v2.pipeline import outreach_advice as _oa
    d = _oa.commenter_profile(author, focus_sub=focus_sub, limit=limit)
    if d.get("error"):
        return _err(d["error"], "pass a Reddit username (without u/)")
    return {"ok": True, "data": d}


@mcp.tool()
def vibe_community(
    kind: str = "commenters",
    sub: str = "",
    author: str = "",
    focus_sub: str = "",
    limit: int = 20,
    min_n: int = 3,
    min_avg: float = 0.0,
    sort: str = "total",
    include_bots: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """社区与人的读面（2026-10-19 合并 vibe_top_commenters + vibe_commenter_profile + vibe_sub_safety）。

    kind="commenters"（默认）: 社区头部评论者（需 sub）。
      min_n / min_avg / sort / include_bots 控制筛选与排序。
    kind="profile":            某人在哪些社区活跃 + 库内战绩（需 author）；
      focus_sub 可限定对标社区。
    kind="safety":             社区安全参考数据（需 sub）——触达前看规则边界。

    三者的共同点：都是"看社区里的人/规则"，不是"看帖子"（帖子用 vibe_sub_posts）。
    """
    _k = (kind or "commenters").strip().lower()
    if _k == "commenters":
        return _community_commenters_impl(sub, limit=limit, min_n=min_n, sort=sort,
                                          min_avg=min_avg, include_bots=include_bots,
                                          headers=headers)
    if _k == "profile":
        return _community_profile_impl(author, focus_sub=focus_sub, limit=limit, headers=headers)
    if _k == "safety":
        return _community_safety_impl(sub, headers=headers)
    return _err("kind 只支持 commenters / profile / safety，收到 %r" % kind,
                'pass kind="commenters" (sub), "profile" (author) or "safety" (sub)')



@mcp.tool()
def vibe_top_commenters(
    sub: str,
    limit: int = 20,
    min_n: int = 3,
    sort: str = "total",
    min_avg: float = 0.0,
    include_bots: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_community(kind="commenters", sub=...)。

    筛选参数（min_n / min_avg / sort / include_bots）原样保留。
    """
    return _moved("vibe_top_commenters", "vibe_community",
                  {"kind": "commenters", "sub": sub, "limit": limit, "min_n": min_n,
                   "sort": sort, "min_avg": min_avg, "include_bots": include_bots})



def _community_commenters_impl(
    sub: str,
    limit: int = 20,
    min_n: int = 3,
    sort: str = "total",
    min_avg: float = 0.0,
    include_bots: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """**社区头部评论者** (按我们手里的**真实赞数**) —— "学这个社区里最会说话的人"。

    owner 2026-09-23: "有一些用户有'前 1% 最受欢迎的评论者'的标签, 这些用户能找到吗?"

    **那个徽章本身拿不到**: 它是 Reddit 侧的 achievement, **不在**评论对象的字段里 —— 实测 3 个 sub
    × 100 条原始档案行, 全文扫 "achievement / percent / badge / commenter" **零命中**; 档案的
    `author_flair_text` 只带**社区用户 flair** (例如 AITA 的 "Partassipant [1]"), 不是成就。

    但**同一种人**可以用行为找出来 (而且更贴你的场景): 统计 `comment_store` 里**该社区的全部存量评论**
    (1000 万条, 带真实 score), 取条数 >= `min_n` 的作者, 按**总赞数**排, 每个作者给一条**代表作**
    (他在这社区里最高赞的那条, 含原文片段)。机器人/版主默认剔除 (`include_bots=true` 可看)。

    **两种口径** (`sort`, 实测差别很大): `total` (默认) = **总赞数** → "谁在这个社区最有影响力"
    (会带上"88 条 × 1.3 赞"的高频贡献者); `avg` = **均赞** → "谁的**单条**最被认可" (学语气用它,
    配 `min_n>=5` 更稳); `min_avg` 可再压一道 (例如 `min_avg=2`)。

    **学法（owner 定调）**: 不是"给每个人找一条代表作"，而是 **`style_corpus`** 这一块 —— 只挑
    **几个**写得最好的 (默认 4 位, 按均赞), 把他们的**多条**真实评论集中起来 (默认每人 8 条、共 24 条),
    再给一份确定性**风格统计** (平均句数/字数、含数字比例、第一人称比例、结尾问句比例、高频开头词)。
    这份富集语料**已经进任务书** (`draft_prompt` / 养号任务书) 当模仿学习的范例。

    用途: ①当**写作参考**(语气/结构, 见 skill 的"学语气、不抄内容"); ②看**哪条帖值得回**(这些人出现在
    哪条帖下 = 那条帖有流量)。

    **边界**: 只给公开事实 (作者名/条数/赞数/评论原文)。**不提供 DM 名单、不代发、不判断该不该联系** ——
    拿去做批量私信是 spam, Reddit 会封号, 后果自负。
    """
    key = _require_auth_read(headers)
    _ensure_schema()
    from vibedollar_v2.pipeline import outreach_advice as _oa
    d = _oa.top_commenters(norm_sub(sub), limit=limit, min_n=min_n, include_bots=bool(include_bots),
                           sort=str(sort or "total"), min_avg=float(min_avg or 0))
    if d.get("error"):
        return _err(d["error"], "pass the subreddit name without r/")
    # 2026-09-23 (owner: "方法不是给每个人找一个代表案例, 而是要**集中学习几个特别好的, 案例富集,
    #   进行模仿学习**"): 排名视图之上再给一份**学**的视图 —— 只挑几个最好的写手, 把他们的
    #   **多条**评论集中起来 (这才是喂给写稿 LLM 的东西; 同一个块也已进任务书)。
    try:
        _sub = norm_sub(sub)
        # 同类 sub 按**域**取: 养号社区 → 养号清单里同类目的社区 (NOTE: 养号与订阅清单无关,
        #   拿订阅的 sub 当同类是错的域); 其它社区 → 该订阅清单里的其它社区。都不降标准。
        from vibedollar_v2.pipeline import warmup as _wu2
        _fb = (_wu2.same_kind_subs(_sub) if _wu2.is_warmup_sub(_sub)
               else _oa.same_domain_subs(key, _sub))
        d["style_corpus"] = _oa.style_corpus(_sub, fallback_subs=_fb)
    except Exception as e:  # noqa: BLE001
        d["style_corpus"] = {"error": str(e)[:120]}
    return {"ok": True, "data": d}


@mcp.tool()
def vibe_sub_posts(
    sub: str,
    order: str = "score",
    window_days: int = 90,
    limit: int = 20,
    offset: int = 0,
    cursor: str = "",
    body_max_chars: int = 4000,
    refresh: bool = False,
    refresh_max: int = 50,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """某社区帖子的**统一读面**（2026-10-19 合并 vibe_sub_top_posts + vibe_sub_corpus）。

    order:
      · "score"（默认）/ "comments" — 服务端排序（榜）。翻页用 `offset`。
      · "new" / "old"              — **服务端零语义时间翻页**（排序归你，自己排）。
                                    翻页用 `cursor`（原样传回上一页的 next_cursor）。
    window_days: 时间窗（默认 90；0 = 不限时间，扫全库）。
    limit:       返回条数。**控制体积用 limit，不用砍字段** ——
                 本工具**默认返回完整帖（含正文）**，不再有 include_body 开关。

    为什么合并：两者只差"按什么排序"和"时间窗"，本质是同一件事；
    原 vibe_sub_corpus 的零语义翻页、原 top_posts 的服务端排序都原样保留。

    计费：拿到完整帖 = 领取一条线索（与 vibe_leads 同一口径，按条去重）。
    """
    _o = (order or "score").strip().lower()
    if _o in ("score", "comments"):
        return _posts_ranked_impl(sub, window_days=window_days, limit=limit, sort=_o,
                                  offset=offset, include_body=True,
                                  body_max_chars=body_max_chars,
                                  refresh=refresh, refresh_max=refresh_max,
                                  headers=headers)
    if _o in ("new", "old"):
        return _posts_cursor_impl(sub, cursor=cursor, limit=limit, include_body=True,
                                  order=_o, max_body_chars=body_max_chars, headers=headers)
    return _err("order 只支持 score / comments / new / old，收到 %r" % order,
                'pass order="score" (ranked) or "new"/"old" (time cursor)')



@mcp.tool()
def vibe_sub_top_posts(
    sub: str,
    window_days: int = 90,
    limit: int = 20,
    sort: str = "score",
    offset: int = 0,
    include_body: bool = False,
    body_max_chars: int = 4000,
    refresh: bool = False,
    refresh_max: int = 50,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_sub_posts(order="score"|"comments")。

    现在默认返回完整帖（含正文），不再需要 include_body；翻页用 offset。
    """
    return _moved("vibe_sub_top_posts", "vibe_sub_posts",
                  {"sub": sub, "order": sort, "window_days": window_days,
                   "limit": limit, "offset": offset},
                  "现在默认返回完整帖（含正文）")



def _posts_ranked_impl(
    sub: str,
    window_days: int = 90,
    limit: int = 20,
    sort: str = "score",
    offset: int = 0,
    include_body: bool = False,
    body_max_chars: int = 4000,
    refresh: bool = False,
    refresh_max: int = 50,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """**某社区的「热帖榜」** —— 按我们库里的 Reddit 赞数（或评论数/时间）排它的帖子。

    存在由来 (2026-10-18, 客户实测): "vibedollar 拉不到某个 sub 的热帖榜"。赞数其实一直在库里
    (`post_store.score` ← ArcticShift)，缺的是"按 sub 排榜"的读面 —— 之前只有养号用的
    `vibe_warmup_threads`（按**评论数**排、且**被养号订阅门控**，订阅 cancelled 就返回空）。

    **职责边界 (2026-10-18 owner 定调)**: 服务端**只排序、只返回**；**读多少条由你决定** ——
    `limit` 给多少返回多少（上限 1000 只是防一次拉爆内存的安全阀），要更深用 `offset` 翻页，
    `total_in_window` / `has_more` 告诉你窗口里到底有多少。服务端不替你截取"前 N 条"。

    参数:
      sub            社区名（不带 r/）
      window_days    只看最近 N 天（默认 90；**0 = 不限时间**，看老库全量）
      limit          返回条数（默认 20；上限 1000，超了回显 limit_applied / limit_clamped）
      sort           `score`（赞数，默认）/ `comments`（评论数）/ `new`（时间倒序）
      offset         跳过前 M 条（深翻页用；与 limit 组合读全榜）
      include_body   是否带正文（默认 false；**免费**，与 `vibe_sub_corpus` 一致）
      body_max_chars 单条正文截断上限（默认 4000，上限 20000）
      refresh        是否**先按需刷新**这次榜的前若干条（默认 false；见下）
      refresh_max    按需刷新最多刷几条（默认 50，硬上限 50 = 1 个请求）

    `refresh=true` 是给"我就要现在这个数"的调用方（2026-10-18 晚，方案 C）。
    后台每 30 分钟会按**榜上名次**轮转刷 100 条，但那是长跑 —— 一个社区的头名帖
    可能要等几轮。传 `refresh=true` 时，服务端会先把**这次要返回的前 N 条**（N ≤ 50，
    1 个上游请求）当场重读，回写后再重新排序返回。代价：这次调用多 5~15 秒。
    回执多一个 `refresh` 块：`requested` / `refreshed_n`（真的读到几条）/
    `missing`（档案里查不到）/ `skipped`（撞 429 让路时说明）/ `elapsed_s`。

    返回: `items[]`（post_id / title / author / url / score / comments /
    created_utc / age_h / seen_at / heat_age_h / heat_attempts；`include_body=true` 时再加
    `body`(null=无正文) / `body_len` / `body_truncated` / `body_status`
    ∈ ok|removed|deleted|link_only|missing）+ `total_in_window`（窗口内总量）/
    `corpus_posts`（该 sub 全库帖数）/ `has_more` / `offset`。

    ⚠️ **口径（务必转述给用户）**: `score` / `comments` 是 Reddit 档案的**首次抓取快照**
    （`upsert_posts` 只插不改）。服务端会用有限的后台预算刷新一部分，而且**按榜上名次挑**
    —— 每个活跃社区的前 100 名先刷，所以**榜头的数比榜尾准**。
    每行 `heat_age_h` = 赞数**多久前真的读到过**（`null` = 一次都没读到 = 首次快照）；
    `heat_attempts > 0` 而 `heat_age_h = null` = 试过但档案里查不到这条帖。
    它是 **"历史热度"**，不是实时热榜；也**不是**系统相关度分（那个在 `vibe_leads` 的
    `score`；`heat_score` 才是这里的赞数）。要"现在准"，传 `refresh=true`。
    ⚠️ `window_days < 90` 时新帖赞数还没涨起来（首次抓取即冻结）→ 榜首会偏低；
    想看社区天花板用 90 / 0。

    用途: ①判断某个社区值不值得投入 ②按热度选题（`include_body=true` 一次拿到正文）
    ③学这个社区什么话题被认可（配合 `vibe_top_commenters`）。
    边界: 只给公开事实，不判断该不该联系、不代发。
    """
    _require_auth_read(headers)
    _ensure_schema()
    from vibedollar_v2.pipeline import post_store as _ps
    _ref = None
    if refresh:
        _ref = _refresh_board_heat(norm_sub(sub), window_days=window_days, limit=limit,
                                   sort=sort, offset=offset, refresh_max=refresh_max)
    d = _ps.top_posts(norm_sub(sub), window_days=window_days, limit=limit, sort=sort,
                      offset=offset, include_body=bool(include_body),
                      body_max_chars=body_max_chars)
    if d.get("error"):
        return _err(d["error"], "pass the subreddit name without r/, "
                               "sort=score|comments|new, window_days=0 for all time")
    if _ref is not None:
        d["refresh"] = _ref
    if not d.get("items"):
        d["hint"] = ("这个 sub 在库里没有该时间窗内的帖 —— 先用 vibe_sub_list_update "
                     "把它加进清单让服务端取货, 或把 window_days 调大 / 设 0")
    return {"ok": True, "data": d}


@mcp.tool()
def vibe_post_body(
    post_id: str,
    sub: str = "",
    max_chars: int = 8000,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已移除 2026-10-19】正文不再需要单独取 —— vibe_sub_posts 默认就带正文。

    原来的场景是"拉榜默认不带正文，补读要按 id 直取"。现在拉取时就带全字段，
    这个补读工具没有场景了：要某条帖的正文，直接在你拉列表的结果里找它。
    '''
    return _removed("vibe_post_body",
                    "vibe_sub_posts 现在默认返回完整帖（含正文），不需要按 id 补读",
                    "在你的 vibe_sub_posts 结果里按 post_id 找那条")
    _require_auth_read(headers)
    _ensure_schema()
    from vibedollar_v2.pipeline import post_store as _ps
    pid = str(post_id or "").strip()
    if pid.startswith("t3_"):
        pid = pid[3:]
    if "/comments/" in pid:
        pid = pid.split("/comments/")[1].split("/")[0]
    d = _ps.post_body(pid, sub=norm_sub(sub) if sub else "", max_chars=max_chars)
    if d.get("error"):
        return _err(d["error"], "pass a reddit post_id (e.g. 1urv4mu), "
                               "or call vibe_sub_top_posts to get post_id first")
    return {"ok": True, "data": d}


@mcp.tool()
def vibe_warmup_subs(
    recheck: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已下线 2026-10-19】找适合你的社区用 vibe_sub_catalog(query=) 自己筛；判断安全边界用 vibe_community(kind="safety", sub=)。"""
    return _retired("vibe_warmup_subs", "找适合你的社区用 vibe_sub_catalog(query=) 自己筛；判断安全边界用 vibe_community(kind='safety', sub=)")


@mcp.tool()
def vibe_warmup_prompt(
    sub: str,
    post_id: str = "",
    title: str = "",
    body: str = "",
    draft: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已下线 2026-10-19】我们不再替用户生成养号内容。"""
    return _retired("vibe_warmup_prompt", "我们不再替用户生成养号内容，看社区里什么内容被认可用 vibe_sub_posts(order='score') / vibe_community(kind='commenters')")


@mcp.tool()
def vibe_warmup_log(
    sub: str,
    post_id: str = "",
    draft: str = "",
    comment_id: str = "",
    permalink: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已下线 2026-10-19】养号台账随养号功能一起下线。"""
    return _retired("vibe_warmup_log", "养号台账随养号功能一起下线，历史数据保留在库里但不再接受新记录")


@mcp.tool()
def vibe_warmup_status(
    enabled: bool,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已下线 2026-10-19】养号取货入口已关闭。如需取消该订阅用 vibe_subscribe(action="cancel", subscription_id=)。"""
    return _retired("vibe_warmup_status", "养号取货入口已关闭。如需取消该订阅用 vibe_subscribe(action='cancel', subscription_id=)")


@mcp.tool()
def vibe_warmup_logged(
    sub: str = "",
    days: int = 30,
    limit: int = 50,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已下线 2026-10-19】养号监控随养号功能一起下线。"""
    return _retired("vibe_warmup_logged", "养号监控随养号功能一起下线，历史记录保留在库里")


@mcp.tool()
def vibe_warmup_threads(
    sub: str,
    limit: int = 20,
    order: str = "new",
    refresh: bool = True,
    force: bool = False,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已下线 2026-10-19】养号帖列表随养号功能一起下线。"""
    return _retired("vibe_warmup_threads", "养号帖列表随养号功能一起下线，要看某社区的热帖或语料用 vibe_sub_posts(order='score'|'new')")


@mcp.tool()
def vibe_pool_purge(
    subscription_id: int,
    kw: str = "",
    sub: str = "",
    out_of_scope: bool = False,
    dry_run: bool = True,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_doctor(...)。清库存（默认 dry_run）。'''
    return _moved("vibe_pool_purge", "vibe_doctor", {"what": "purge", "subscription_id": subscription_id, "kw": kw, "sub": sub, "out_of_scope": out_of_scope, "dry_run": dry_run})



def _doctor_purge_impl(
    subscription_id: int,
    kw: str = "",
    sub: str = "",
    out_of_scope: bool = False,
    dry_run: bool = True,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """清理**未领取**库存 (status='new') —— 供给侧收噪声的「清库存」动作。

    为什么有这个工具 (2026-09-2x, owner: "为什么 agent 没做这些动作, 这些不该是 agent
    该做的吗?"): 停词会自动清库存 (`vibe_keyword_remove` 的 purge_pool), 但
      · **想留的词**其旧库存仍会垄断领取轮转 (355 实测: first customers 3460 行 =
        池子的 69%, 交付率 13% —— 词不该杀, 但旧库存该清);
      · **已移出清单的 sub** 的存量行仍能被领出来 (355 实测 1117 行)。
    这两类以前没有入口, 于是 agent 只能"看着噪声继续领"。这就是那个入口。

    参数 (可组合, AND):
      kw            只清这个词的库存
      sub           只清这个 sub 的库存 (大小写不敏感)
      out_of_scope  清所有「subreddit 已不在本订阅清单」的库存
      dry_run       默认 True: 只报会删多少 + 抽 3 条样例, **不删**

    安全边界: 只删 status='new' (从未领取 = 从未计费, 删除**零账目影响**);
      sent/delivered/rejected 是已发生的历史, 一律不动。
    建议: 先 dry_run 看数, 再 dry_run=false; 做完用 vibe_opt_log 记一笔决策叙事。
    """
    key = _require_auth(headers)
    kw = (kw or "").strip()
    sub_n = norm_sub(sub) if sub else ""
    if not (kw or sub_n or out_of_scope):
        return _err("至少给一个条件: kw / sub / out_of_scope=true",
                    "pass kw=..., sub=... or out_of_scope=true")
    conn = _init_db()
    try:
        own = conn.execute("SELECT 1 FROM product_subs WHERE id=? AND api_key=?",
                           (subscription_id, key)).fetchone()
        if not own:
            return _err("订阅不存在或不属于你", "check the subscription_id")
        where = ["api_key=?", "sub_id=?", "status='new'", NONDELIVERABLE_FILTER]
        args: list = [key, subscription_id]
        if kw:
            where.append("LOWER(kw)=LOWER(?)")
            args.append(kw)
        if sub_n:
            where.append("LOWER(subreddit)=LOWER(?)")
            args.append(sub_n)
        if out_of_scope:
            where.append("LOWER(subreddit) NOT IN (SELECT LOWER(sub) FROM product_sub_list "
                         "WHERE sub_id=?)")
            args.append(subscription_id)
        _w = " AND ".join(where)
        n = int(conn.execute("SELECT COUNT(*) FROM lead_pool WHERE " + _w, tuple(args)).fetchone()[0] or 0)
        sample = [{"id": int(r[0]), "sub": str(r[1] or ""), "kw": str(r[2] or ""),
                   "title": str(r[3] or "")[:60]}
                  for r in conn.execute(
                      "SELECT id, subreddit, kw, title FROM lead_pool WHERE " + _w
                      + " ORDER BY id LIMIT 3", tuple(args)).fetchall()]
        if dry_run or n == 0:
            return {"ok": True, "dry_run": True, "would_purge": n, "sample": sample,
                    "note": ("只删未领取 (status='new', 从未计费); 确认后带 "
                             "dry_run=false 再调一次")}
        conn.execute("DELETE FROM lead_pool WHERE " + _w, tuple(args))
        conn.commit()
        return {"ok": True, "dry_run": False, "purged": n, "sample": sample,
                "note": ("已清 %d 条未领取库存 (零账目影响); 建议 vibe_opt_log 记一笔"
                         % n)}
    finally:
        conn.close()


@mcp.tool()
def vibe_sub_list_update(
    subscription_id: int,
    subs: list[str] = None,
    mode: str = "replace",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_subscribe(update_sublist=[...], sublist_mode=...)。

    mode="replace"（默认）/ "add" / "remove" / "list"（只看拉取状态，不动清单）。
    """
    return _moved("vibe_sub_list_update", "vibe_subscribe",
                  {"subscription_id": subscription_id, "update_sublist": subs or [],
                   "sublist_mode": mode, "note": note})


def _sublist_update_impl(
    subscription_id: int,
    subs: list[str] = None,
    mode: str = "replace",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """维护订阅的 sub 清单 (v2.2 sub 锚点 — 2026-09-09)。

    清单 = 该订阅的显式搜索面: product_match 只在此清单内 sub 的语料
    (post_store 帖 + comment_store 评论) 匹配词表 (Q1 彻底锚点)。拉取池
    (sub_monitor) 全局共享 — 清单只决定"该订阅搜哪些 sub"。

    mode:
      replace (默认): 全量替换清单 (删旧 + 写新)
      add   : 增量追加 (已有跳过)
      remove: 从清单移除 (不影响拉取池)
      list  : 只读当前清单 (不改; subs 可空)
    返回: 每 sub 的拉取状态 — in_pool (已在全局拉取池, 库内可立即搜) /
          needs_pull (不在池 — 后续服务器批量取货, 见 sub_pull 队列)。
    """
    # 2026-09-19: mode='list' 是**纯读** (只 SELECT 清单 + 池状态) —— 原来走 write 桶,
    # free 档 5 req/60s, app「词表 / Sub」tab 每次渲染都要吃掉一个, 与用户加/停词抢同
    # 一份额度 (实测: app 端 Sub 表因 429 只剩 "Loading…")。读就该走 read 桶。
    mode = (mode or "").strip().lower()
    if mode not in ("replace", "add", "remove", "list"):
        return _err(f"mode 必须是 replace/add/remove/list, 收到 {mode}",
                    "use replace to set the full list, list to read current")
    key = _require_auth_read(headers) if mode == "list" else _require_auth(headers)
    subs = [norm_sub(s) for s in (subs or []) if s and str(s).strip()]
    # 去重 (大小写不敏感 — sub 名大小写语义相同)
    seen: set[str] = set()
    uniq: list[str] = []
    for s in subs:
        k = s.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    if not uniq and mode != "list":
        return _err("subs 不能为空", "provide 1+ subreddit names (no r/ prefix) "
                    "or use mode='list' to read the current list")
    if len(uniq) > _SUB_LIST_MAX:
        return _err(f"subs 超过上限 {_SUB_LIST_MAX}", "reduce list size or use replace")
    conn = _init_db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        own = conn.execute(
            "SELECT 1 FROM product_subs WHERE id=? AND api_key=?",
            (subscription_id, key)).fetchone()
        if not own:
            return _err("订阅不存在或不属于你", "check subscription_id")
        # 2026-09-2x: 变更前快照 —— 收尾按**差集**写 sub_change_log (只记真实变更)
        _old_subs = [r[0] for r in conn.execute(
            "SELECT sub FROM product_sub_list WHERE sub_id=?",
            (subscription_id,)).fetchall() if r[0]]
        # mode 白名单 + 桶选择已提前到鉴权处 (2026-09-19, 见函数开头)
        if mode == "replace":
            conn.execute("DELETE FROM product_sub_list WHERE sub_id=?", (subscription_id,))
        for s in uniq:
            if mode == "remove":
                conn.execute(
                    "DELETE FROM product_sub_list WHERE sub_id=? AND LOWER(sub)=LOWER(?)",
                    (subscription_id, s))
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO product_sub_list (sub_id, sub, added_at, source) "
                "VALUES (?,?,?,?)", (subscription_id, s, now, "agent"))
            # 2026-09-13 (owner 定调 ①): 写穿登记 — agent 加进搜索面的 sub
            # 立即补进 sub_catalog (原注册表只由枚举扫描写 → niche sub 不在目录
            # → P2 只遍历 sub_catalog, 永远补不了它的货; 见 post_store.catalog_ensure)
            try:
                from vibedollar_v2.pipeline import post_store as _psx
                _psx.catalog_ensure(s, conn=conn)
            except Exception:  # noqa: BLE001 — 登记失败不影响清单写入
                pass
            # add 模式撞已存在 (大小写变体) → 归一
            if cur.rowcount == 0 and mode == "add":
                conn.execute(
                    "UPDATE product_sub_list SET sub=?, added_at=? "
                    "WHERE sub_id=? AND LOWER(sub)=LOWER(?)",
                    (s, now, subscription_id, s))
        # 2026-09-2x (owner: "sub管理历史要给 agent 看"): 差集落流水 ——
        #   add/remove/replace 三条路径统一在这里记账, 只记真变了的 sub。
        _new_subs = [r[0] for r in conn.execute(
            "SELECT sub FROM product_sub_list WHERE sub_id=?",
            (subscription_id,)).fetchall() if r[0]]
        _old_m = {str(s).lower(): s for s in _old_subs}
        _new_m = {str(s).lower(): s for s in _new_subs}
        _via = "sub_list_" + mode
        for _k, _s in _new_m.items():
            if _k not in _old_m:
                _log_sub_change(conn, sub=_s, action="add", via=_via, api_key=key,
                                sub_id=subscription_id, source="agent", note=note)
        for _k, _s in _old_m.items():
            if _k not in _new_m:
                _log_sub_change(conn, sub=_s, action="remove", via=_via, api_key=key,
                                sub_id=subscription_id, source="agent",
                                prev_state="in_list", note=note)
        conn.commit()
        # 当前清单 + 每 sub 拉取状态 (in_pool = sub_monitor active;
        # needs_pull 附取货队列进度 — e2e 问题④: 大 sub 取货可达 ~9min,
        # agent 需知道在排/在拉/已完成待匹配, 而不是干等轮询)
        rows = conn.execute(
            "SELECT sub FROM product_sub_list WHERE sub_id=? ORDER BY added_at, sub",
            (subscription_id,)).fetchall()
        pool = {r[0] for r in conn.execute(
            "SELECT sub FROM sub_monitor WHERE status='active'").fetchall()}
        pool_low = {s.lower() for s in pool}
        pull_map = {}
        for pr in conn.execute(
                "SELECT sub, status, created_at, started_at, finished_at, "
                "n_posts, n_comments, err FROM sub_pull_request").fetchall():
            pull_map[pr[0].lower()] = pr
        listed = []
        for r in rows:
            s = r[0]
            if s.lower() in pool_low:
                listed.append({"sub": s, "status": "in_pool"})
                continue
            item = {"sub": s, "status": "needs_pull"}
            pr = pull_map.get(s.lower())
            if pr:
                pst, created, started, finished, np_, nc_, err = \
                    pr[1], pr[2], pr[3], pr[4], pr[5], pr[6], pr[7]
                # 取货进度: pending=排队中 / running=正在拉 (帖+评) /
                # done=已入库待下轮匹配 (e2e 问题⑤) / failed=失败原因
                if pst == "running":
                    item["pull_state"] = "fetching"
                    item["pull_since"] = (started or created)
                elif pst == "done":
                    item["pull_state"] = "fetched"
                    item["pull_done_at"] = (finished or "")
                    item["pull_posts"] = int(np_ or 0)
                    item["pull_comments"] = int(nc_ or 0)
                    item["note"] = ("已入库 — 匹配在 30min 管线轮/语料就位触发; "
                                    "若本轮 matched=0 属正常待匹配")
                elif pst == "failed":
                    item["pull_state"] = "failed"
                    item["pull_err"] = (err or "")[:120]
                else:
                    item["pull_state"] = "queued"
                    item["pull_queued_at"] = (created or "")
            else:
                item["pull_state"] = "queued"
            listed.append(item)
        # v2.2 ②: needs_pull sub 入取货队列 (服务器批量取货 — 帖+评双通道)
        if mode != "remove":
            from vibedollar_v2.pipeline.sub_pull import enqueue_bulk_pull
            queued = []
            for it in listed:
                if it["status"] == "needs_pull":
                    q = enqueue_bulk_pull(it["sub"], req_sub_id=subscription_id)
                    if q.get("queued"):
                        queued.append(it["sub"])
            if queued:
                pass  # worker 异步处理 (sub_health 可查队列进度)
        return {"ok": True, "subscription_id": subscription_id, "mode": mode,
                "subs": listed, "count": len(listed),
                "queued_for_pull": queued if mode != "remove" else [],
                "note": "needs_pull sub 已入批量取货队列 (服务器帖+评滚动拉后入池); "
                        "in_pool sub 库内立即可搜 (帖+评论)"}
    finally:
        conn.close()


@mcp.tool()
def vibe_sub_catalog(
    query: str = "",
    limit: int = 25,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_catalog(query=...)。

    sort 留空（默认）= 原 catalog 的推荐模式（A 面已验证 + B/C 词法候选，服务端排好序）。
    """
    return _moved("vibe_sub_catalog", "vibe_catalog",
                  {"query": query, "limit": limit},
                  "sort 留空即推荐模式")


@mcp.tool()
def vibe_sub_search(
    query: str = "",
    offset: int = 0,
    limit: int = 25,
    sort: str = "subscribers",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_catalog(sort="subscribers")。

    sort **非空** = 原 search 的完整目录检索模式（带 total/offset 分页）；
    默认 "subscribers" 按订阅数倒序。
    """
    return _moved("vibe_sub_search", "vibe_catalog",
                  {"query": query, "offset": offset, "limit": limit, "sort": sort},
                  "sort 非空即检索模式")


@mcp.tool()
def vibe_catalog(
    query: str = "",
    offset: int = 0,
    limit: int = 25,
    sort: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """候选 sub 查询 (v2.2 sub 锚点 — 2026-09-09, agent 决策面, 纯读)。

    agent 选 sub 前先看候选 (冷启动基础存量 §3.1.3):
    - 无 query: 返回 A 历史验证面 (被评分 relevant 交付过的 sub, delivered 数
      降序) — 这些已在库有货, 加入清单即可库内搜;
    - 有 query (产品描述词/领域词): 叠加 B 垂直/C 名录词法候选
      (catalog 名+简介 LOWER LIKE) — 可能无货, 需批量取货。
    ⚠️ 冷启动引导 (e2e 2026-09-09): A 面 = 历史交付过的 sub — 若你的产品是
    全新垂直 (如消费品 vs 平台历史全是 SaaS), A 面无相关锚点属正常 → 用
    **短领域词 query** (如 "shaving" 而非整句描述) 走 B/C 候选 + 批量取货。
    每条标注:
      stock: in_pool (已在全局拉取池, 库内可立即搜) / needs_pull (需取货)
      tier: deep(90d) / high / low / none
      delivered: 该 sub 累计 relevant 交付数 (价值信号 — v2.2 语义以评分为准)
      name_hits: query token 命中 sub 名数 (排序优先 — 体量噪声已压制)
      subs/num_posts: 体量 (catalog)
    """

    # 2026-10-19: 目录检索（原 vibe_sub_search）并入本工具。
    #   sort 非空 = 检索模式（按 subscribers/name… 排序，带 total/offset 分页）；
    #   sort 为空（默认）= 推荐模式（A 面已验证 + B/C 词法候选，服务端已排好序）。
    #   两者返回结构不同，各自带上 `mode` 字段（recommend / search），调用方据此判断。
    if (sort or "").strip():
        return _sub_search_impl(query, offset=offset, limit=limit, sort=sort,
                                headers=headers)

    key = _require_auth_read(headers)  # noqa: F841 — 鉴权
    conn = _init_db()
    from vibedollar_v2.pipeline import post_store
    try:
        # ① A 有货面: delivered>0 的 sub (评分验证 — v2.2 价值口径)
        rel_rows = conn.execute(
            "SELECT subreddit AS sub, COUNT(*) n_del FROM lead_pool "
            "WHERE status='delivered' AND subreddit != '' "
            "GROUP BY subreddit ORDER BY n_del DESC LIMIT ?",
            (max(limit, 50),)).fetchall()
        # ② 候选 sub 的拉取状态/tier (全量小表映射)
        tier_map = dict(conn.execute(
            "SELECT sub, tier FROM sub_reserve").fetchall() or [])
        pool = {r[0].lower() for r in conn.execute(
            "SELECT sub FROM sub_monitor WHERE status='active'").fetchall()}
        merged: dict[str, dict] = {}
        for r in rel_rows:
            s = str(r[0])
            merged[s] = {"sub": s, "delivered": int(r[1] or 0),
                         "stock": ("in_pool" if s.lower() in pool else "needs_pull"),
                         "tier": tier_map.get(s, "none"), "source": "A"}
        # 2026-09-11 (C1): A 面来自 lead_pool 的 subreddit, 没有简介/订阅数 —
        # 从 catalog 回填一次 (A 面 ≤50 条, 一次 IN 查询)
        if merged:
            try:
                names = [n.lower() for n in merged.keys()]
                ph = ",".join(["?"] * len(names))
                by_lower = {k.lower(): k for k in merged.keys()}
                for r in conn.execute(
                        "SELECT display_name, subscribers, public_description "
                        f"FROM sub_catalog WHERE LOWER(display_name) IN ({ph})", tuple(names)):
                    k = by_lower.get(str(r[0]).lower())
                    if not k:
                        continue
                    e0 = merged[k]
                    e0["subs"] = e0.get("subs") or int(r[1] or 0)
                    e0["description"] = post_store.desc_short(r[2])
            except Exception:  # noqa: BLE001 — catalog 不可用不影响 A 面
                pass
        # ③ query → catalog 词法候选 (B/C) — 有 query 时优先展示词法相关
        #    (agent 找该产品的可能 sub), A 面仅当 sub 名命中 query token 才保留
        has_query = bool(query and query.strip())
        if has_query:
            terms = [t for t in re.split(r"[^a-z0-9_]+",
                                         query.lower()) if len(t) >= 3]
            if terms:
                try:
                    cat = post_store.catalog_search(terms[:8], limit=limit * 4)
                except Exception:  # noqa: BLE001 — catalog 不可用降级
                    cat = []
                # A 面收敛: 仅保留 sub 名含 query token 的 (真与该产品词相关)
                merged = {k: v for k, v in merged.items()
                          if any(t in k.lower() for t in terms)}
                for c in cat:
                    s = norm_sub(c["sub"])
                    e = merged.setdefault(s, {"sub": s, "delivered": 0})
                    e.setdefault("stock",
                                 "in_pool" if s.lower() in pool else "needs_pull")
                    e.setdefault("tier", tier_map.get(s, "none"))
                    e["source"] = "B/C"
                    e.setdefault("subs", c.get("subscribers") or 0)
                    e.setdefault("num_posts", c.get("num_posts") or 0)
                    # 2026-09-11 (C1): 带上简介 — 让 agent/app 能按介绍判断相关性
                    if c.get("description"):
                        e.setdefault("description", c["description"])
                    # 2026-09-09 (e2e 报告问题③): 名命中数 — sub 名含 query
                    # token 的优先 (压制体量噪声: teslamotors/carporn 等泛
                    # 大 sub 简介 LIKE 命中被挤上来; r/shaving 反被挤出)
                    e["name_hits"] = sum(1 for t in terms if t in s.lower())
                    e.setdefault("matched", int(c.get("matched") or 0))
        out = list(merged.values())
        # 排序: 无 query → A 面 delivered 降序; 有 query → 名命中优先 >
        # 词法命中数 > 体量 (tiebreak); A 面排 B/C 后
        if has_query:
            out.sort(key=lambda x: (x.get("source") == "A",
                                    -(x.get("name_hits") or 0),
                                    -(x.get("matched") or 0),
                                    -(x.get("subs") or 0)))
        else:
            out.sort(key=lambda x: -(x.get("delivered") or 0))
        # 2026-09-21 (owner: sub 的定位清楚地写在 rules 原文里): 一次性 IN 查询给最终
        #   <=limit 条挂上**规则原文** + submit_text —— A 面 / B/C 面都能看到定位判据;
        #   rule_flags 是衍生物 (实测分析源是 public_description, 从没用过 raw), 标注清楚。
        try:
            _names = [str(x.get("sub") or "").lower() for x in out if x.get("sub")]
            if _names:
                _ph2 = ",".join(["?"] * len(_names))
                _by = {str(x.get("sub")).lower(): x for x in out}
                for _r in conn.execute(
                        "SELECT display_name, rules_json, submit_text, rule_flags "
                        "FROM sub_catalog WHERE LOWER(display_name) IN (%s)" % _ph2,
                        tuple(_names)):
                    _e0 = _by.get(str(_r[0]).lower())
                    if _e0 is None:
                        continue
                    _rl, _rav, _rms = _rules_of(_r[1])
                    _e0["rules"] = _rl
                    _e0["rules_available"] = _rav
                    _e0["rules_missing"] = _rms
                    if _r[2]:
                        _e0["submit_text"] = post_store.desc_short(_r[2])
                    if _r[3]:
                        _e0["rule_flags"] = str(_r[3])[:300]
                        _e0["rule_flags_derived_from"] = "public_description (非版主规则原文)"
        except Exception:  # noqa: BLE001 — 挂规则失败不影响候选列表
            pass
        out = out[:limit]
        return {"ok": True, "mode": "recommend", "query": query, "count": len(out),
                "data": out,
                "note": "stock=in_pool 加入清单即库内可搜 (帖+评论); "
                        "needs_pull 加入清单后服务器批量取货; "
                        "delivered = 该 sub 累计 relevant 交付数 (价值口径); "
                        "description = sub 简介 (2026-09-11 C1 起返回)"}
    finally:
        conn.close()


@mcp.tool()
def vibe_pair_exclude(
    subscription_id: int,
    kw: str = "",
    sub: str = "",
    mode: str = "list",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_keyword_edit(action="exclude_pair", items=[{...}])。

    (词 × sub) 排除格：mode = add / remove / list。
    """
    return _moved("vibe_pair_exclude", "vibe_keyword_edit",
                  {"subscription_id": subscription_id, "action": "exclude_pair",
                   "items": [{"kw": kw, "sub": sub, "mode": mode}], "note": note})



def _kw_pair_exclude_impl(
    subscription_id: int,
    kw: str = "",
    sub: str = "",
    mode: str = "list",
    note: str = "",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """声明「这个词, 但不要在那个 sub」—— (词 × sub) 排除格 (2026-09-21)。

    为什么需要: 搜索面 = (词表 × sub 清单) 的**笛卡尔积**, 而质量信号是 per「(词, sub)」。
    实测**同一个词能在一个 sub 95%、在另一个 sub 0%** (`closed testing` 全局 95% / 在
    `b2bmarketing` 13%)。没有这一层时, 低精度只能被误读成「这个 sub 不行」(实测差点因此
    删掉 4 个**人群没问题**的 sub), 或者只能事后清库存 —— 而清掉的会被重新捞回来。

    **服务端只执行, 不决策**: 排除格由**调用方声明**。服务端只把每个 (词, sub) 的交付率算好
    摆在 `todo.supply.stats.pairs` 里 (带 `kw_rate_elsewhere` / `sub_rate_other_kw` / `hint`),
    绝不自己按阈值停捞 —— 那是隐藏的语义机制 (见 docs/core/01 §模型层分工原则)。

    先看 `stats.pairs` 的 hint 再决定:
      · hint=**配对问题** → 本工具正好治它 (词与 sub 各自在别处都不错, 只有这个组合差);
      · hint=**词面问题** → 该改词 (`vibe_keyword_remove`) 或换**更窄的词形**;
      · hint=**sub 问题** → 该考虑移 sub (`vibe_sub_list_update(mode="remove")`)。

    mode:
      list   读当前排除格 (**纯读**, 走 read 桶)
      add    声明排除 kw × sub (两者都必填)
      remove 撤销 (软删, 历史保留)
    参数: kw / sub 大小写不敏感; note 记理由 (≤300 字, 审计用)。
    生效点: `product_match._pool_raw` 入池前跳过该格, 且在写 scored_posts **之前** ——
    撤销后这些帖还能被重新考虑; 每轮回执带 `excluded_pairs_skipped` 可对账。
    """
    mode = (mode or "list").strip().lower()
    if mode not in ("list", "add", "remove"):
        return _err("mode 必须是 list / add / remove, 收到 %s" % mode,
                    "list 看当前排除格, add 声明排除, remove 撤销")
    key = _require_auth_read(headers) if mode == "list" else _require_auth(headers)
    k = (kw or "").strip()
    s = norm_sub(sub) if sub else ""
    if mode != "list" and not (k and s):
        return _err("add/remove 需要同时给 kw 和 sub",
                    "例如 vibe_pair_exclude(subscription_id=355, kw=\"closed testing\", "
                    "sub=\"b2bmarketing\", mode=\"add\", note=\"实测 2/15\")")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    conn = _init_db()
    try:
        own = conn.execute("SELECT 1 FROM product_subs WHERE id=? AND api_key=?",
                           (subscription_id, key)).fetchone()
        if not own:
            return _err("订阅不存在或不属于你", "check the subscription_id")
        if mode == "add":
            old = conn.execute("SELECT id FROM pair_kw_exclude WHERE sub_id=? AND lower(kw)=lower(?) "
                               "AND lower(sub)=lower(?)", (subscription_id, k, s)).fetchone()
            if old:
                conn.execute("UPDATE pair_kw_exclude SET removed_at='', created_at=?, api_key=?, "
                             "note=? WHERE id=?", (now, key, note[:300], old[0]))
            else:
                conn.execute("INSERT INTO pair_kw_exclude (sub_id, kw, sub, api_key, created_at, "
                             "removed_at, note) VALUES (?,?,?,?,?,?,?)",
                             (subscription_id, k, s, key, now, "", note[:300]))
            conn.commit()
        elif mode == "remove":
            conn.execute("UPDATE pair_kw_exclude SET removed_at=? WHERE sub_id=? AND lower(kw)=lower(?) "
                         "AND lower(sub)=lower(?) AND removed_at=''",
                         (now, subscription_id, k, s))
            conn.commit()
        # ⚠️ 2026-09-21 实测坑: 插入时 removed_at 写的是空字符串, 而原来这里判「removed_at IS NULL」
        #   —— 空串 IS NULL 为假, 于是 add 成功但 list 永远读到 0 条。判空要写成
        #   (removed_at IS NULL OR removed_at='') 才同时兼容两种写法。
        rows = conn.execute("SELECT kw, sub, created_at, note FROM pair_kw_exclude "
                            "WHERE sub_id=? AND (removed_at IS NULL OR removed_at='') ORDER BY id",
                            (subscription_id,)).fetchall()
        out = [{"kw": r[0], "sub": r[1], "created_at": r[2], "note": r[3]} for r in rows]
        return {"ok": True, "data": {"subscription_id": subscription_id, "mode": mode,
                                     "excluded": out, "count": len(out)},
                "note": ("排除格在 product_match 入池前生效 (写 scored_posts 之前, 所以撤销后还能"
                         "重新考虑)。服务端只执行你的声明, 不自己按阈值停捞; 证据见 "
                         "todo.supply.stats.pairs 的 hint (配对问题 / 词面问题 / sub 问题)。"
                         "人那侧的界面是一个平铺清单, 不是矩阵。")}
    finally:
        conn.close()


@mcp.tool()
def vibe_sub_corpus(
    sub: str,
    cursor: str = "",
    limit: int = 200,
    include_body: bool = False,
    order: str = "new",
    max_body_chars: int = 1200,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """【已合并 2026-10-19】改用 vibe_sub_posts(order="new"|"old", cursor=...)。

    零语义时间翻页没变（排序归 agent），现在默认带正文，cursor 原样传回即可。
    """
    return _moved("vibe_sub_corpus", "vibe_sub_posts",
                  {"sub": sub, "order": order, "cursor": cursor,
                   "limit": limit, "body_max_chars": max_body_chars},
                  "现在默认返回完整帖（含正文）")



def _posts_cursor_impl(
    sub: str,
    cursor: str = "",
    limit: int = 200,
    include_body: bool = False,
    order: str = "new",
    max_body_chars: int = 1200,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """逐贴全量扫描某个 sub 的**本地语料** (纯读, 2026-09-21) — 从人群画像 sub 提炼关键词的入口。

    分工 (与 `vibe_sub_catalog` / `vibe_sub_search` 的区别):
      - 那两个是**挑 sub** (决策面 / 目录面);
      - 本工具是**读那个 sub 的语料本身** (`post_store` 里我们已采集的全部帖) ——
        逐贴翻页, 由 agent 读原文、自己提炼关键词。

    **服务端零语义**: 不筛选、不排序语义、不抽词、不打分 —— 只按 `order` 确定性翻页并返回原文。
    提词是 agent 的活 (owner 2026-09-21: 「机械抽词就不应该存在, 要不就是 agent 去做」),
    所以「高精度人群 sub → 全量扫贴 → 提炼 kw」这条路径不引入任何隐藏语义机制。

    典型用法 (先扫标题, 再按需取正文 —— 标题才是人们陈述需求的地方):
      1. `vibe_sub_corpus(sub="alphaandbetausers", limit=200)` → 只回 title (便宜);
      2. 拿 `next_cursor` 一路翻到 `has_more=false` = **该 sub 语料全量扫完**;
      3. 想看某一段的正文 → 用那一段的 cursor 起头, `include_body=true` 重取。
         (实测 alphaandbetausers 3417 帖全文约 250 万字, 标题扫完只要几十万字符。)

    sub            : sub 名 (无 r/ 前缀)
    cursor         : 上一页的 `next_cursor` (格式 `created_utc:post_id`); 空 = 从最新开始
    limit          : 每页条数 (1-500, 默认 200)
    include_body   : 是否带正文 (默认 False)
    order          : new(默认: 新→旧) | old(旧→新) —— **没有 top**: 排序语义归 agent
    max_body_chars : 单条正文截断上限 (80-4000, 默认 1200)

    每条: post_id / title / author / score / comments_count / created_utc / url / flair [, body]
    回执: total(该 sub 语料总量) / with_body / returned / cursor_used / next_cursor / has_more
    """
    _require_auth_read(headers)  # 鉴权 (纯读桶)
    s = norm_sub(sub or "")
    if not s:
        return _err("sub 不能为空",
                    "传入 sub 名 (无 r/ 前缀), 例如 vibe_sub_corpus(sub=\"alphaandbetausers\")")
    o = (order or "new").strip().lower()
    if o not in ("new", "old"):
        return _err("order 只能是 new / old, 收到 %r" % o,
                    "排序语义归 agent: 服务端只按时间确定性翻页 (要按 score 排请在本地排)")
    lim = min(max(1, int(limit or 200)), 500)
    mb = min(max(80, int(max_body_chars or 1200)), 4000)
    cur_utc, cur_pid = None, None
    cur = (cursor or "").strip()
    if cur:
        a, _sep, b = cur.partition(":")
        try:
            cur_utc, cur_pid = int(a), b
        except Exception:  # noqa: BLE001
            return _err("cursor 无效: %r" % cur[:40],
                        "原样传回上一页的 next_cursor (格式 created_utc:post_id)")
        if not cur_pid:
            return _err("cursor 无效: 缺少 post_id", "原样传回上一页的 next_cursor")
    conn = _init_db()
    try:
        total = int(conn.execute("SELECT COUNT(*) FROM post_store WHERE lower(sub)=lower(?)",
                                 (s,)).fetchone()[0] or 0)
        if not total:
            return {"ok": True,
                    "data": {"sub": s, "order": o, "total": 0, "with_body": 0, "returned": 0,
                             "cursor_used": cur, "next_cursor": "", "has_more": False,
                             "posts": []},
                    "note": "本地语料里没有这个 sub 的帖 —— 先用 vibe_sub_list_update(mode=\"add\") "
                            "把它加进清单让服务端取货, 或用 vibe_supply_status 看已采集了哪些 sub"}
        withb = int(conn.execute("SELECT COUNT(*) FROM post_store WHERE lower(sub)=lower(?) "
                                 "AND length(COALESCE(body,''))>0", (s,)).fetchone()[0] or 0)
        desc = (o != "old")
        op = "<" if desc else ">"
        direction = "DESC" if desc else "ASC"
        where = "lower(sub)=lower(?)"
        args: list = [s]
        if cur_utc is not None:
            where += " AND (created_utc %s ? OR (created_utc = ? AND post_id %s ?))" % (op, op)
            args += [cur_utc, cur_utc, cur_pid]
        cols = "post_id, title, author, score, comments_count, created_utc, url, flair"
        if include_body:
            cols += ", substr(COALESCE(body, ''), 1, %d)" % mb
        rows = conn.execute(
            "SELECT %s FROM post_store WHERE %s ORDER BY created_utc %s, post_id %s LIMIT ?"
            % (cols, where, direction, direction), tuple(args) + (lim + 1,)).fetchall()
        has_more = len(rows) > lim
        rows = rows[:lim]
        posts = []
        last = None
        for r in rows:
            d = {"post_id": r[0], "title": r[1] or "", "author": r[2] or "", "score": r[3],
                 "comments_count": r[4], "created_utc": r[5], "url": r[6] or "", "flair": r[7] or ""}
            if include_body:
                d["body"] = r[8] or ""
            posts.append(d)
            last = (r[5], r[0])
        nxt = ("%d:%s" % last) if (last and has_more) else ""
        return {"ok": True,
                "data": {"sub": s, "order": o, "include_body": bool(include_body),
                         "total": total, "with_body": withb, "returned": len(posts),
                         "cursor_used": cur, "next_cursor": nxt, "has_more": has_more,
                         "posts": posts},
                "note": ("服务端零语义: 只按 created_utc %s 确定性翻页, 不筛选 / 不打分 / 不抽词 —— "
                         "提词是 agent 的活。has_more=true 时把 next_cursor 原样传回取下一页; "
                         "翻到 has_more=false = 该 sub 语料全量扫完 (total=%d)。要按 score 排请在本地排。"
                         % ("新→旧" if desc else "旧→新", total))}
    finally:
        conn.close()


def _sub_search_impl(
    query: str = "",
    offset: int = 0,
    limit: int = 25,
    sort: str = "subscribers",
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """完整 sub 目录检索 (纯读, 2026-09-11 C1) — 精准定位搜索面。

    与 `vibe_sub_catalog` 的分工:
      - `vibe_sub_catalog` = **决策面** (A 面已交付验证 + B/C 词法候选, 服务端已排好序);
      - 本工具 = **目录面** (全量目录, 可按**名称或简介**关键词检索 + 分页浏览;
      体量以回执 `total` 为准 —— 2026-09-21 实测 16.0 万行 / 本工具过滤后 12.2 万,
      硬写数字会随采集增长而过期),
        给 app / agent 让用户自己挑 sub, 也可用来核查某个 sub 的体量与在池状态。

    query: 名称或简介关键词 (多词 OR 并集, LOWER LIKE); 空 = 浏览全量
    query: 名称或简介关键词。**多词 OR** 匹配, 但排序**相关度优先** —— 先 sub 名命中数、
      再简介命中数, 最后才按 sort。⚠️ 想找"这个领域住在哪个 sub"就用**短领域词**
      (building in public 而不是整句产品描述); 排序里看 `name_hits` (名字就叫这个的才是锚点)。
    sort : subscribers(默认) | posts(近 90 天帖量) | name | volume(同 posts)
           ⚠️ 传 active 会被当成 posts 并在 sort_note 里说明 (active_users 全表未回填)
    每条返回: sub / **rules(版主规则原文)** / **submit_text** / description /
      subscribers / active_users / num_posts /
      posts_90d + volume_measured / stock(in_pool|needs_pull) / tier /
      delivered / listed(是否已被任一订阅清单引用)
    """
    key = _require_auth_read(headers)  # noqa: F841 — 鉴权
    from vibedollar_v2.pipeline import post_store as _ps
    off = max(0, int(offset or 0))
    lim = min(max(1, int(limit or 25)), 100)
    conn = _init_db()
    try:
        # 2026-09-21 实测 (owner: 该从目录里搜出符合定位的 sub): 原来是
        #   `num_posts >= 50` —— 而 num_posts 有**未知哨兵值 -1** (未回填)。
        #   实测 r/buildinpublic: num_posts=-1, subscribers=0, 但 posts_90d=13485
        #   (r/SaaSSales 同样 num_posts=-1 / posts_90d=578) —— 两个**很活跃**的 sub
        #   就这样被'体量不足'挡在目录外, 用领域词永远搜不到。
        #   改成: 只在 num_posts **已知且确实过小** (0..49) 时才排除。
        where = ["over18 = 0",
                 "(num_posts IS NULL OR num_posts < 0 OR num_posts >= 50)"]
        params: list = []
        terms = [t for t in re.split(r"[^a-z0-9_]+", str(query or "").lower())
                 if len(t) >= 3]
        # 2026-09-21 (owner: sub 定位清楚地写在 rules 原文里 / buildinpublic 这种连写名):
        #   每个词出**词干变体** (building -> build) 再匹配 —— 否则 r/buildinpublic
        #   (名字里只有 "buildin") 连搜索面都进不来。规则原文不放进 WHERE:
        #   实测 `rules_json::text ILIKE` 做全表扫会把这次调用从 ~1s 拖到 13.9s,
        #   它只在 ORDER BY (仅对已命中的行求值) 里当相关性信号。
        _tv = [(t, _term_variants(t)) for t in terms]
        _allv = [v for _t, vs in _tv for v in vs]
        if terms:
            conds = []
            for _t, vs in _tv:
                _sub = ["(LOWER(display_name) LIKE ? OR LOWER(public_description) LIKE ?)"
                        for _v in vs]
                conds.append("(" + " OR ".join(_sub) + ")")
                for v in vs:
                    params.extend([f"%{v}%", f"%{v}%"])
            where.append("(" + " OR ".join(conds) + ")")
        wsql = " AND ".join(where)
        total = int(conn.execute(
            f"SELECT count(*) FROM sub_catalog WHERE {wsql}",
            tuple(params)).fetchone()[0] or 0)
        # 2026-09-21 实测: active_users 全表未回填 (159,823 行全 NULL/-1) ->
        #   sort=active 一直是**静默乱序**。保留键名兼容 (app 只传 subscribers),
        #   改按近 90 天帖量排, 并在回执 sort_note 里说明改了。
        _sort = str(sort or "")
        _sort_note = ""
        if _sort == "active":
            _sort = "posts"
            _sort_note = ("active_users 未回填 (全表为空) -> sort=active 已按近 90 天"
                          "帖量 posts_90d 排序")
        order = {
            "subscribers": "subscribers DESC NULLS LAST",
            "posts": "COALESCE(posts_90d, 0) DESC, subscribers DESC",
            "name": "LOWER(display_name) ASC",
            "volume": "COALESCE(posts_90d, 0) DESC, subscribers DESC",
        }.get(_sort, "subscribers DESC NULLS LAST")
        # 2026-09-21 实测暴露的相关性缺陷: 词是 **OR** 匹配 + 按体量排序 ->
        #   query="build in public" 的前 5 名是 pcmasterrace / roblox / magicTCG /
        #   CPTSD / conservatives (只因简介里出现过 "public"), 而 r/buildinpublic
        #   本身不在前 5 —— 拿它"定位锚点"等于在噪声里挑。修法: 有 query 时
        #   **相关度优先** (sub 名命中数 > 简介命中数), 再按调用方给的 sort 做次序。
        _rel, _rel_args = "", []
        if _allv:
            _n = " + ".join(["CASE WHEN LOWER(display_name) LIKE ? THEN 1 ELSE 0 END"]
                            * len(_allv))
            _r = " + ".join(["CASE WHEN COALESCE(rules_json::text, '') ILIKE ? THEN 1 ELSE 0 END"]
                            * len(_allv))
            _d = " + ".join(["CASE WHEN LOWER(public_description) LIKE ? THEN 1 ELSE 0 END"]
                            * len(_allv))
            # 次序 = 名字就叫这个 > 版主规则原文写着这个 > 简介偶然提到 (同分再按 sort)
            _rel = "(%s) DESC, (%s) DESC, (%s) DESC, " % (_n, _r, _d)
            _rel_args = ["%%%s%%" % v for v in _allv] * 3
        rows = conn.execute(
            "SELECT display_name, subscribers, active_users, num_posts, "
            "public_description, posts_90d, rules_json, submit_text FROM sub_catalog "
            f"WHERE {wsql} ORDER BY {_rel}{order} OFFSET ? LIMIT ?",
            tuple(params) + tuple(_rel_args) + (off, lim)).fetchall()
        # 状态标注 (三张小表, 一次取回内存映射)
        pool = {r[0].lower() for r in conn.execute(
            "SELECT sub FROM sub_monitor WHERE status='active'").fetchall()}
        tier_map = dict(conn.execute(
            "SELECT sub, tier FROM sub_reserve").fetchall() or [])
        deliv = dict(conn.execute(
            "SELECT subreddit, COUNT(*) FROM lead_pool "
            "WHERE status='delivered' AND subreddit != '' "
            "GROUP BY subreddit").fetchall() or [])
        listed = {r[0].lower() for r in conn.execute(
            "SELECT DISTINCT sub FROM product_sub_list").fetchall()}
        items = []
        for r in rows:
            s = str(r[0])
            ps = int(r[5]) if r[5] is not None else -1
            _rl, _rav, _rms = _rules_of(r[6])
            _rnote = ("rules = **版主规则原文** (该 sub 的定位最清楚的出处; 判「相关性」/"
                      "定位优先看它, 不是看简介)" if _rl else
                      ("Reddit 侧无公开规则 (missing) —— 这是「问过但没有」, **不等于**"
                       "这个 sub 没限制" if _rms else
                       "未抓到规则原文 —— 只能用 description / submit_text 判"))
            items.append({
                "rules": _rl,
                "rules_available": _rav,
                "rules_missing": _rms,
                "rules_note": _rnote,
                "submit_text": (_ps.desc_short(r[7]) if r[7] else ""),
                "sub": s,
                "description": _ps.desc_short(r[4]),
                "subscribers": int(r[1] or 0),
                "active_users": int(r[2] if r[2] is not None else -1),
                "num_posts": int(r[3] or 0),
                "posts_90d": ps if ps >= 0 else None,
                "volume_measured": ps >= 0,
                "stock": "in_pool" if s.lower() in pool else "needs_pull",
                "tier": tier_map.get(s, "none"),
                "delivered": int(deliv.get(s, 0)),
                "listed": s.lower() in listed,
                # 相关性可见 (2026-09-21): 让 agent 一眼看出这条是「名字就叫这个」
                #   还是「简介里偶然出现了这个词」—— 前者才是它该锚的 sub。
                "name_hits": sum(1 for _t, vs in _tv
                                   if any(v in s.lower() for v in vs)),
                "desc_hits": sum(1 for _t, vs in _tv
                                   if any(v in str(r[4] or "").lower() for v in vs)),
                "rules_hits": sum(1 for _t, vs in _tv
                                   if any(v in str(r[6] or "").lower() for v in vs)),
            })
        return {"ok": True, "mode": "search", "query": query, "sort": _sort, "offset": off,
                "sort_note": (_sort_note or None),
                "query_terms": terms,
                "rank_note": ("有 query 时**相关度优先**: 先按 sub 名命中数, 再按简介命中数,"
                              " 最后才按 sort —— 名字就叫这个领域的 sub 排在最前" if terms else None),
                "limit": lim, "total": total, "count": len(items),
                "items": items,
                "note": "rules = **版主规则原文** (2026-09-21 起返回; 该 sub 的定位"
                         "最清楚的出处 —— 如 r/buildinpublic 的 Stay on Topic: All posts "
                         "should be related to building in public。判定位看它, 不是看简介); "
                         "rules_missing=true = 问过 rules API 但 Reddit 侧无公开规则, "
                         "**不等于**该 sub 没限制; description = sub 简介 "
                         "(搜索即按 名称+简介 匹配); "
                         "volume_measured=false 表示 posts_90d 尚未回填 (体量未知, "
                        "勿用 num_posts 当 90 天体量); stock=in_pool 库内可立即搜, "
                        "needs_pull 加入清单后批量取货; listed=已被某个订阅清单引用"}
    finally:
        conn.close()


# ── §3.44 续: 批量读 (一次往返跑 N 个只读工具) ─────────────────────────────────────────
# 为什么: 实测用户侧**每次往返 ~1.5s** (服务端只 90ms, 全在跨境链路), 而 tab 切换要 3-8 次**串行**调用
#   ⇒ 一个 tab 就是 5-12s。把 N 个只读调用合成 1 次往返, 收益与 N 成正比。
# 安全边界 (硬): **只读白名单** —— 领取/计费/写库类工具一律不许进 bundle (vibe_leads 会领取计费,
#   所以它**不在**白名单里); 单次最多 BUNDLE_MAX 个; 子调用照常走各自的限流与鉴权 (不绕过)。
BUNDLE_MAX = 6
_BUNDLE_READONLY = frozenset((
    "vibe_balance", "vibe_list_subs", "vibe_delivered", "vibe_rejected", "vibe_rejected_body",
    "vibe_get_delivered", "vibe_keywords", "vibe_kw_history", "vibe_sub_health", "vibe_subs",
    "vibe_sub_search", "vibe_outreach_profile",
    "vibe_pending_counts", "vibe_perf",
    "vibe_top_commenters", "vibe_commenter_profile", "vibe_outreach_sent",
    # advice 也放进来 (relevant tab 一次拿 6 条建议) —— 但它**能写** (传 draft = 存稿),
    #   所以配一条 deny-arg 规则: 在 bundle 里**丢掉 draft 参数** (只允许读用法)。
    "vibe_outreach_advice",
))
# 白名单里"能写但要按只读用"的工具: bundle 里必须丢掉的参数 (丢了会如实回在 stripped 里)
_BUNDLE_DENY_ARGS = {"vibe_outreach_advice": ("draft",)}
_BUNDLE_STRIP = {}   # 本次 bundle 实际丢掉了什么 (回执照实说)


@mcp.tool()
def vibe_bundle(calls: list, headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """**批量只读读** (§3.44): 一次往返跑 N 个只读工具, 回 {name: 该工具原样结果}。

    为什么: 用户侧每次往返 ~1.5s (服务端 90ms, 差在跨境链路), tab 切换 3-8 次串行调用 = 5-12s。
    用法: calls=[{"name":"vibe_delivered","args":{"sub_id":355}}, {"name":"vibe_keywords",...}]。

    边界 (硬约束): 只允许**只读白名单**里的工具 —— 领取/计费/写库类 (vibe_leads / vibe_submit_score /
    vibe_warmup_log / vibe_outreach_advice 的投稿路径等) **一律拒绝**, 免得 bundle 变成"一次做 N 件
    有副作用的事"。子调用照常走各自的鉴权与限流 (不绕过), 单个失败不影响其它 (errors 里如实回)。
    """
    if not isinstance(calls, list) or not calls:
        return _err("calls 必填: [{name, args}]", "calls required")
    if len(calls) > BUNDLE_MAX:
        return _err("一次最多 %d 个调用" % BUNDLE_MAX, "too many calls (max %d)" % BUNDLE_MAX)
    out: dict = {}
    errors: dict = {}
    refused: list = []
    _plan: list = []          # 先校验/裁剪, 再**并行**执行 (只读子调用彼此独立)
    for c in calls:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "")
        args = c.get("args") or {}
        _deny = _BUNDLE_DENY_ARGS.get(name) or ()
        if _deny and isinstance(args, dict):
            _dropped = [k for k in args if k in _deny]
            if _dropped:
                args = {k: v for k, v in args.items() if k not in _deny}
                _BUNDLE_STRIP[name] = _dropped
        else:
            _BUNDLE_STRIP.pop(name, None)
        # 同一个工具可能要批量调多次 (例: relevant tab 一次拿 6 条 advice) —— 允许调用方给 key,
        #   结果按 key 归位 (不给就按工具名, 保持旧行为)。
        _k = str(c.get("key") or name)
        if name not in _BUNDLE_READONLY:
            refused.append(name)
            continue
        f = globals().get(name)
        fn = getattr(f, "fn", f)
        if not callable(fn):
            errors[_k] = "unknown tool"
            continue
        _plan.append((_k, fn, args if isinstance(args, dict) else {}))
    # ── 并行执行 (§3.44 续) ──────────────────────────────────────────────────────
    # 原先串行跑: 实测 6 条子调用一次 bundle = **1.39s** (服务端), 而用户侧只付一次跨境往返 ——
    #   这里省下的每一毫秒都直接是用户等的时间。只读子调用彼此独立, 用**有界**线程池并行;
    #   子调用各自的限流仍在函数体内生效 (_rate_limit); 但**重工具准入门槛在 call_tool 里,
    #   bundle 这条路径不经过它** ⇒ 池子刻意开小 (最多 3), 免得一次 bundle 把重工具并发顶穿。
    if _plan:
        from concurrent.futures import ThreadPoolExecutor as _TPE
        with _TPE(max_workers=max(1, min(3, len(_plan)))) as _ex:
            _futs = [_ex.submit(lambda k=_k, f=_fn, a=_a: f(headers=headers, **a))
                     for _k, _fn, _a in _plan]
            for _fu, (_k, _fn, _a) in zip(_futs, _plan):
                try:
                    out[_k] = _fu.result()
                except Exception as e:  # noqa: BLE001
                    errors[_k] = str(e)[:120]
    res = {"ok": True, "data": out, "n": len(out), "slim": True,
           "bundle_note": "只读白名单批量读 (一次往返)"}
    if errors:
        res["partial_errors"] = errors
    if _BUNDLE_STRIP:
        res["stripped"] = _BUNDLE_STRIP
        res["stripped_note"] = "bundle 只允许只读用法: 这些写参数被丢掉 (draft 等)"
    if refused:
        res["ok"] = False if not out else True
        res["refused"] = refused
        res["refused_note"] = "这些工具不在只读白名单里 (有副作用), 未执行"
    return res


@mcp.tool()
def vibe_app_bootstrap(headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """**首屏聚合读** (§3.44, 2026-09-24 owner 批): 一次往返拿齐首屏要的东西。

    为什么 (实测): app 是 MCP 客户端, 每次 UI 读都是一次完整 HTTP 往返; 而从用户侧看,
    **单次往返 ≈ 1.5s** (服务端只要 90ms, 全在跨境链路上 —— 业务机本机测回环 0.10s / 公网 0.19s)。
    首屏原先要 2 次 (vibe_balance + vibe_list_subs), 每个 tab 切换还要 3-8 次; 10-20 次 × 1.5s
    就是"所有页面都慢"的全部来源。所以把首屏合成 1 次。

    口径: **不新造数据** —— 直接复用 vibe_balance / vibe_list_subs 两个在役工具的函数体
    (同一真源, 不会分叉), 只把结果**瘦身**: 列表只留首屏渲染要用的字段 (效果块/分社区/best[]
    这些留给详情页按需取), 因此返回体积也显著变小。

    返回: {ok, data: {balance, subs:[{id, product, status, track_type, new_leads, total_leads,
          stats:{new,sent,delivered,rejected}, warmup:{status, today_used, today_cap}}],
          subs_n, slim:true}}
    """
    def _fn(name):
        f = globals().get(name)
        return getattr(f, "fn", f)

    out: dict = {"ok": True, "data": {"slim": True}}
    errors: list = []
    try:
        bal = _fn("vibe_balance")(headers=headers)
        if isinstance(bal, dict) and bal.get("ok") is not None:
            out["data"]["balance"] = bal
        else:
            out["data"]["balance"] = bal
    except Exception as e:  # noqa: BLE001
        errors.append("balance: " + str(e)[:80])
    try:
        ls = _fn("vibe_list_subs")(headers=headers)
        subs = []
        if isinstance(ls, dict):
            for s in (((ls.get("data") or {}).get("subscriptions")) or []):
                # ⚠️ 2026-09-24 hotfix (owner 报 "Supply/Demand 空了"): 这里**不能再按我猜的字段
                #   白名单**裁剪 —— 我第一版只留了首屏看得见的字段, 结果把 SD 面板要用的
                #   sd_json 等一起砍掉, 那个 tab 直接空白 (原来是有内容的)。
                #   现在**整条记录原样透传**, 只摘掉最占体积的 warmup.effect (大块统计), 并如实标注。
                _s = dict(s)
                _w = _s.get("warmup")
                if isinstance(_w, dict) and "effect" in _w:
                    _w2 = dict(_w)
                    _w2.pop("effect", None)
                    _w2["effect_omitted"] = True   # 列表不带效果块; 详情/面板需要时另取
                    _s["warmup"] = _w2
                subs.append(_s)
            if ls.get("ok") is False:
                errors.append("list_subs: " + str(ls.get("error"))[:80])
        out["data"]["subs"] = subs
        out["data"]["subs_n"] = len(subs)
        # 限流口径沿用 list_subs 的 (同一桶), 便于 app 顶部显示余量
        if isinstance(ls, dict) and ls.get("rate"):
            out["rate"] = ls.get("rate")
    except Exception as e:  # noqa: BLE001
        errors.append("list_subs: " + str(e)[:80])
    if errors:
        out["partial_errors"] = errors
        if not out["data"].get("subs") and not out["data"].get("balance"):
            return _err("bootstrap 失败: " + "; ".join(errors), "bootstrap failed")
    return out


@mcp.tool()
def vibe_doctor(
    what: str = "perf",
    minutes: int = 60,
    subscription_id: int = 0,
    kw: str = "",
    sub: str = "",
    out_of_scope: bool = False,
    dry_run: bool = True,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    """内部诊断（2026-10-19 合并 vibe_perf / vibe_supply_status / vibe_pool_purge）。

    what="perf"（默认）: 服务性能打点 —— 近 N 分钟各工具/各渠道的 p50/p95/错误数
    what="supply":       语料供给状态快照（需 subscription_id）
    what="purge":        清理未领取库存（status='new'）—— **默认 dry_run=True 只看不动**

    ⚠️ 这是**我们自己的运维口径**，用户通常用不到；
    要判断"我的订阅为什么产出不够"用 `vibe_sub_health`（业务诊断，不是这个）。
    """
    _w = (what or "perf").strip().lower()
    if _w == "perf":
        return _doctor_perf_impl(minutes=minutes, headers=headers)
    if _w == "supply":
        return _doctor_supply_impl(subscription_id, headers=headers)
    if _w == "purge":
        return _doctor_purge_impl(subscription_id, kw=kw, sub=sub,
                                  out_of_scope=out_of_scope, dry_run=dry_run,
                                  headers=headers)
    return _err("what 只支持 perf / supply / purge，收到 %r" % what,
                'pass what="perf" (default), "supply" or "purge"')



@mcp.tool()
def vibe_perf(
    minutes: int = 60,
    headers: Mapping[str, str] = CurrentHeaders(),
) -> dict:
    '''【已合并 2026-10-19】改用 vibe_doctor(...)。服务性能打点。'''
    return _moved("vibe_perf", "vibe_doctor", {"what": "perf", "minutes": minutes})



def _doctor_perf_impl(minutes: int = 60) -> dict:
    """**服务性能打点** (§3.43): 近 N 分钟各工具/各**渠道**的 p50/p95/错误数 + 准入隔离配置。

    渠道 (channel) 是 2026-09-25 加的: 'web' = app 工作台, 'agent' = MCP 客户端。两者混算时
    一个 agent 的批量轮询会把工作台体感埋掉 (owner: "app 慢是不是 app 也走 MCP 导致的" —
    没有这一列只能猜)。老行 channel 为空 → 归 'unknown', 不猜。

    为什么有这个工具: 在这之前服务端**只有小时级调用计数** (mcp_usage), 没有耗时、没有错误率 ——
    任何"app 慢"的讨论都只能靠猜。现在每次调用都记 (tool, ms, ok, key 尾号), 进程内聚合 + 批量落
    mcp_call_log; 本工具同时给**进程内**与**落库**两个口径 (前者含刚发生的, 后者跨重启)。

    验收用法 (owner 2026-09-24 定的标准: 一个客户不能把交互式 app 压垮):
      一边按客户代表负载打循环, 一边看这里的 p95 —— 读接口 (vibe_list_subs/vibe_delivered)
      的 p95 就是 app 的体感。
    """
    out: dict = {"ok": True, "window_minutes": int(minutes),
                 "admission": {"heavy_tools": sorted(_HEAVY_TOOLS),
                               "heavy_max_concurrent": HEAVY_MAX_CONCURRENT,
                               "heavy_per_key": HEAVY_PER_KEY,
                               "wait_s": ADMISSION_WAIT_S,
                               "note": "重工具有全局+单key名额, 轻读不设限 (给交互式读留通道)"},
                 "memory": perf_stats(minutes),
                "memory_by_channel": perf_stats_channel(minutes)}
    # vibe_perf 先落库 (2026-09-25): 内存打点满 100 条才批量落库, 只读查询若不等它, db 口径
    #   会比 memory 口径旧一个批次 —— 同一个工具两套数字自相矛盾 ("到底哪个对")。
    _perf_flush()
    try:
        from vibedollar_v2.pipeline.metrics import _conn as _mc
        c = _mc()
        try:
            rows = c.execute(
                "SELECT tool, COUNT(*) AS n, ROUND(AVG(ms)) AS avg_ms, "
                "  percentile_cont(0.5) WITHIN GROUP (ORDER BY ms) AS p50_ms, "
                "  percentile_cont(0.95) WITHIN GROUP (ORDER BY ms) AS p95_ms, "
                "  MAX(ms) AS max_ms, SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS err "
                "FROM mcp_call_log WHERE ts >= to_char(now() - (? || ' minutes')::interval, "
                "  'YYYY-MM-DD HH24:MI:SS') GROUP BY tool ORDER BY p95_ms DESC LIMIT 30",
                (str(int(minutes)),)).fetchall()
            out["db"] = [dict(r) for r in rows]
            rows_c = c.execute(
                "SELECT COALESCE(NULLIF(channel,''),'unknown') AS channel, COUNT(*) AS n, "
                "  ROUND(AVG(ms)) AS avg_ms, "
                "  percentile_cont(0.5) WITHIN GROUP (ORDER BY ms) AS p50_ms, "
                "  percentile_cont(0.95) WITHIN GROUP (ORDER BY ms) AS p95_ms, "
                "  SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS err "
                "FROM mcp_call_log WHERE ts >= to_char(now() - (? || ' minutes')::interval, "
                "  'YYYY-MM-DD HH24:MI:SS') GROUP BY 1 ORDER BY n DESC",
                (str(int(minutes)),)).fetchall()
            out["db_by_channel"] = [dict(r) for r in rows_c]
        finally:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        out["db_error"] = str(e)[:120]
    return out


@mcp.tool()
def vibe_delivery(subscription_id: int = 0, format: str = "json", limit: int = 200,
                  include_body: bool = True,
                  fields: str = "",
                  since: str = "", before_id: int = 0, csv_header: bool = True,
                  headers: Mapping[str, str] = CurrentHeaders()) -> dict:
    """**交付物** (§3.45, owner 定调 2026-09-24): 一份 JSON 就是唯一真源, CSV 与 app 表都是它的渲染。

    口径 (owner 拍板):
      · 交付物 = 一个**稳定的 JSON 结构** (带 schema 版本), CSV 是它的**扁平投影**,
        app 的交付表**渲染的是同一份 JSON** —— 三处字段名只在**这一个函数**里定义, 不许各写一套;
      · JSON 是本体, 所以**不裁字段**: 判定/意图/草稿/监控证据都带上 (客户验的是"值不值");
      · lead.body = **交付那一刻的帖子正文快照** (delivered_log.body 优先, 后备 post_store.body);
        include_body=False 时截 220 字并标 body_truncated (表格视图够用, 体积小一个量级);
      · judgement.relevant 是**三态** (2026-09-25 owner: "Judged 列全是 not relevant?"):
        true = 有判定且相关 / false = 有判定且不相关 / **null = 没有判定记录** (界面显示 "—")。
        归因键 = lead_pool.url_hash (+api_key+sub_id); judgement.basis 说明依据
        (judged=有判定明细 / delivered=池里标着 delivered / delivered_log=只剩交付记录 /
        unknown=有归因行但没判过)。
        **不许把"没判过"渲染成"不相关"** —— 空 ≠ 不相关。
      · **翻页** (2026-09-25 owner: "固定显示 200, 不能翻页, 如何看全部内容"): 一次最多回 `limit` 条
        (封顶 500), 信封里带 `total` (符合条件的总数) / `has_more` / `next_before`;
        下一页传 `before_id=<上次的 next_before>` —— **keyset 翻页** (按 id 倒序, 不受期间新增/修改影响,
        也不会像 offset 那样漏行/重复); CSV 逐页导出时从第二页起传 `csv_header=false` (只留一次表头)。
      · summary 是**缺口回执**: total / drafts_written / drafts_skipped (判定"不回", 本来就不该有草稿) /
        drafts_missing (**该写但没写** —— 口径与 skill 的 drafts_missing 一致); 空草稿必须能区分
        这两种, 否则表格上看起来就是"草稿全都没有"。
      · 增量: since=<上次的 updated_through> 只回**更新时间**晚于它的条目; fields="ids" 只回 id
      · CSV 列 = delivered_id, sub, post_url, title, status, draft_text, draft_pass,
        comment_url, state, score, replies_n, checked_at (其余留在 JSON)。

    用法:
      vibe_delivery(subscription_id=355)                  → JSON (agent 落盘 / app 渲染)
      vibe_delivery(subscription_id=355, format="csv")     → CSV 文本 + columns
    """
    key = _require_auth_read(headers)
    fmt = str(format or "json").strip().lower()
    n = max(1, min(int(limit or 200), 500))
    conn = _init_db()
    try:
        _args: list = [key]
        _where = "dl.api_key=?"
        if int(subscription_id or 0):
            _where += " AND dl.sub_id=?"
            _args.append(int(subscription_id))
        if since:
            # §3.45: since = **更新时间**游标 (原来按 dl.ts 交付时间 → 草稿重写/重评分/监控更新全漏)
            _where += (" AND GREATEST(dl.ts, COALESCE(dl.marked_at::text,''), "
                       "COALESCE(dl.draft_updated_at::text,''), "
                       "COALESCE(dl.outreach_declared_at::text,''), "
                       "COALESCE(dl.outreach_posted_at::text,''), "
                       "COALESCE(dl.outreach_checked_at::text,'')) >= ?")
            _args.append(str(since)[:19])
        if str(fields or "").strip().lower() in ("ids", "id"):
            # §3.45 (owner 批): 只回 id —— 客户端拿它做差集 (上次有这次没有 = 已移除),
            #   比拉全量便宜两个量级; 增量同步本身看不出来"被删了"。
            _ids = [int(dict(_r).get("id") or 0) for _r in conn.execute(
                "SELECT dl.id FROM delivered_log dl WHERE " + _where + " ORDER BY dl.id DESC LIMIT ?",
                tuple(_args + [n])).fetchall()]
            return {"ok": True, "schema": "vibedollar.delivery/v1", "fields": "ids",
                    "count": len(_ids), "ids": _ids,
                    "note": "只有 id: 用于差集 (上次有这次没有 = 已移除)"}
        # ── 翻页 (2026-09-25): 取 limit+1 条判 has_more (经典 n+1 技巧); total 单独 COUNT 一次
        #    (命中 dl.api_key 的索引, 全表也才 1.7k 行, 可忽略)。
        _page_where = _where
        _page_args = list(_args)
        if int(before_id or 0) > 0:
            _page_where += " AND dl.id < ?"
            _page_args.append(int(before_id))
        _total = int(conn.execute(
            "SELECT COUNT(*) AS n FROM delivered_log dl WHERE " + _where,
            tuple(_args)).fetchall()[0][0])
        rows = [dict(r) for r in conn.execute(
            "SELECT dl.id AS delivered_id, dl.sub_id, COALESCE(dl.subreddit,'') AS sub, "
            "  COALESCE(dl.post_id,'') AS post_id, COALESCE(dl.url_hash,'') AS url_hash, "
            "  COALESCE(dl.url,'') AS url, "
            "  COALESCE(dl.title, ps.title, '') AS title, COALESCE(ps.author,'') AS author, "
            "  COALESCE(NULLIF(dl.body,''), ps.body, '') AS body, "
            "  COALESCE(ps.created_utc,0) AS created_utc, COALESCE(ps.score,0) AS post_score, "
            "  COALESCE(ps.comments_count,0) AS comments_count, "
            "  COALESCE(sb.track_type,'outreach') AS track_type, "
            "  COALESCE(dl.ts,'') AS delivered_ts, "
            "  COALESCE(dl.draft_updated_at::text,'') AS draft_updated_at, "
            "  COALESCE(dl.outreach_draft,'') AS draft, COALESCE(dl.draft_skip,'') AS draft_skip, "
            "  COALESCE(dl.draft_skip_reason,'') AS draft_skip_reason, "
            "  COALESCE(dl.outcome,'') AS outcome, COALESCE(dl.marked_at::text,'') AS marked_at, "
            "  COALESCE(dl.outreach_declared_at::text,'') AS declared_at, "
            "  COALESCE(dl.outreach_posted_at::text,'') AS posted_at, "
            "  COALESCE(dl.outreach_comment_id,'') AS comment_id, "
            "  COALESCE(dl.outreach_state,'') AS state, COALESCE(dl.outreach_score,0) AS oscore, "
            "  COALESCE(dl.outreach_replies_n,0) AS replies_n, "
            "  COALESCE(dl.outreach_checked_at::text,'') AS checked_at "
            "FROM delivered_log dl LEFT JOIN post_store ps ON ps.post_id = dl.post_id LEFT JOIN product_subs sb ON sb.id = dl.sub_id "
            "WHERE " + _page_where + " ORDER BY dl.id DESC LIMIT ?",
            tuple(_page_args + [n + 1])).fetchall()]
        _has_more = len(rows) > n
        if _has_more:
            rows = rows[:n]
        _next_before = min([int(r.get("delivered_id") or 0) for r in rows] or [0])
        # 2026-09-24 (owner 定调 §3.45): intent / reason / status 在 **lead_pool** 上, delivered_log 没有这些列。
        # 2026-09-25 (owner: "Judged 列全是 not relevant?"): 上一版按 `post_id` 关联 —— **lead_pool 根本没有
        #   post_id 列**, SQL 报 UndefinedColumn, 又被 try/except **吞掉** ⇒ _lp 恒为空 ⇒ 每一行都算出
        #   relevant=false (整列假"不相关")。归因键改用**两表都有的 url_hash** (+ api_key + sub_id; 实测 1:1,
        #   1772 条交付里 1295 条能归因)。
        # 这里**故意不 try/except**: 列名/语义再错就让它 500, 不要静默回一份看起来正常的错数据 (教训: 空 ≠ 不相关)。
        _lp: dict = {}
        _hashes = sorted({str(r.get("url_hash") or "") for r in rows if r.get("url_hash")})
        if _hashes:
            _ph2 = ",".join(["?"] * len(_hashes))
            for _r in conn.execute(
                    "SELECT url_hash, COALESCE(sub_id,0) AS sub_id, COALESCE(status,'') AS status, "
                    "  COALESCE(intent,'') AS intent, COALESCE(reason,'') AS reason, "
                    "  COALESCE(score,0) AS score, COALESCE(first_claimed_at::text,'') AS claimed_at "
                    "FROM lead_pool WHERE api_key=? AND url_hash IN (" + _ph2 + ")",
                    tuple([key] + _hashes)).fetchall():
                _d2 = dict(_r)
                _lp[(int(_d2.get("sub_id") or 0), str(_d2.get("url_hash") or ""))] = _d2
        # 养号行走同一张表, 但监控事实在 warmup_log (按 comment_id) —— 批量取一次映射进来
        _wu: dict = {}
        _cids = [str(r.get("comment_id") or "") for r in rows
                 if str(r.get("track_type")) == "warmup" and r.get("comment_id")]
        if _cids:
            _ph = ",".join(["?"] * len(_cids))
            try:
                for _r in conn.execute("SELECT comment_id, state, score, replies_n, checked_at "
                                       "FROM warmup_log WHERE comment_id IN (" + _ph + ")",
                                       tuple(_cids)).fetchall():
                    _d = dict(_r)
                    _wu[str(_d.get("comment_id"))] = _d
            except Exception:  # noqa: BLE001
                _wu = {}
        from vibedollar_v2.pipeline import outreach_advice as _oa
        items = []
        for r in rows:
            _skip_raw = str(r.get("draft_skip_reason") or "")
            _skip_lv, _, _skip_codes = _skip_raw.partition(":")
            _lr = _lp.get((int(r.get("sub_id") or 0), str(r.get("url_hash") or ""))) or {}
            # 判定三态 (2026-09-25): true/false/**None** —— None = 没有判定记录, 界面显示 "—"。
            #   ① intent strong/medium/weak = 判过且相关; ② status=delivered = 有交付记录 (交付本身即相关凭证);
            #   ③ status=rejected = 判过且不相关; ④ 其余 (无归因行 / new / expired) = 未判定 → None。
            _st = str(_lr.get("status") or "").lower()
            _it = str(_lr.get("intent") or "").lower()
            if _it in ("strong", "medium", "weak"):
                _rel, _basis = True, "judged"
            elif _st == "delivered":
                _rel, _basis = True, "delivered"
            elif _st == "rejected":
                _rel, _basis = False, "judged"
            elif _lr:
                _rel, _basis = None, "unknown"        # 有归因行但没判过 (new/expired) → 未判定
            else:
                # 没有归因行 (lead_pool 归档/清池后查不到): **交付记录本身就是"判为相关"的凭证**,
                #   只是缺判定明细 —— basis 如实标注来源, 界面照样显示"相关"。
                _rel, _basis = True, "delivered_log"
            _syncat = {"delivered": str(r.get("delivered_ts") or "")[:19],
                       "judged": str(r.get("marked_at") or "")[:19],
                       "draft": str(r.get("draft_updated_at") or "")[:19],
                       "declared": str(r.get("declared_at") or "")[:19],
                       "sent": str(r.get("posted_at") or "")[:19],
                       "monitor": str(r.get("checked_at") or "")[:19]}
            _upd = max([_v for _v in _syncat.values() if _v] or [""]) or ""
            _draft = str(r.get("draft") or "")
            _check = None
            if _draft:
                try:
                    _l3 = _oa.l3_check(_draft)
                    _check = {"pass": bool(_l3.get("pass")), "failed": _l3.get("failed") or [],
                              "detail": _l3.get("failed_detail") or []}
                except Exception:  # noqa: BLE001
                    _check = None
            _mon = {"comment_id": r.get("comment_id") or "", "permalink": "",
                    "state": r.get("state") or "", "score": int(r.get("oscore") or 0),
                    "replies_n": int(r.get("replies_n") or 0), "checked_at": r.get("checked_at") or "",
                    # 2026-09-25 (owner: "现在的效果怎么监控?") —— **有没有登记评论** 是"能不能监控"
                    #   的唯一开关: 没登记 (= 没人贴链接、账号发现也没匹配上) 时效果永远是空的。
                    "registered": bool(r.get("comment_id"))}
            if str(r.get("track_type")) == "warmup":
                _w = _wu.get(str(r.get("comment_id") or "")) or {}
                if _w:
                    _mon["state"] = _w.get("state") or _mon["state"]
                    _mon["score"] = int(_w.get("score") or 0)
                    _mon["replies_n"] = int(_w.get("replies_n") or 0)
                    _mon["checked_at"] = str(_w.get("checked_at") or "")[:19]
            if r.get("comment_id") and r.get("post_id"):
                _mon["permalink"] = "https://www.reddit.com/comments/%s/_/%s/" % (
                    r.get("post_id"), r.get("comment_id"))
            _stage = "pending"
            if r.get("posted_at"):
                _stage = "sent"
            elif r.get("declared_at"):
                _stage = "declared"
            items.append({
                "delivered_id": int(r.get("delivered_id") or 0),
                "lead": {"sub": r.get("sub") or "", "post_id": r.get("post_id") or "",
                         "url": r.get("url") or "", "title": r.get("title") or "",
                         "author": r.get("author") or "",
                         "body": (str(r.get("body") or "") if include_body
                                  else str(r.get("body") or "")[:220]),
                         "body_truncated": (not include_body),
                         "created_utc": int(r.get("created_utc") or 0),
                         "score": int(r.get("post_score") or 0),
                         "comments_count": int(r.get("comments_count") or 0)},
                "intent": {"lead": str(_lr.get("intent") or ""), "poster": "", "wants": ""},
                "judgement": {"relevant": _rel, "basis": _basis,
                              "status": _st, "intent": _it,
                              "score": (int(_lr.get("score") or 0) if _lr else None),
                              "note": (str(_lr.get("reason") or "")[:200] if _basis == "judged" else ""),
                              "at": str(_lr.get("claimed_at") or "")[:19]},
                "draft": {"text": _draft, "source": ("agent" if _draft else "none"),
                          # 2026-09-25 (owner: "Draft 全都没有?"): 空有两种 —— ① 判定"不回"
                          #   (draft_skip=dont_reply, 本来就不该有草稿) ② **该写但没人写**。
                          #   不区分这两种, 表格上看起来就是"全都没有"。
                          "skipped": (str(r.get("draft_skip") or "") == "dont_reply"),
                          # 不回的理由 (code, 无散文): level=content|account|throttle|account_pause,
                          # codes 来自 draft_hold.blocks; 老行没留痕 → 空 (界面如实说"原因未记录")
                          "skip_level": _skip_lv,
                          "skip_codes": [c for c in _skip_codes.split(",") if c],
                          "check": _check},
                "status": {"stage": _stage, "declared_at": str(r.get("declared_at") or "")[:19],
                           "sent_at": str(r.get("posted_at") or "")[:19],
                           "outcome": r.get("outcome") or ""},
                "sync": {"updated_at": _upd, "at": _syncat},
                "monitor": _mon,
                "track_type": r.get("track_type") or "outreach",
            })
        _upto = max([it["sync"]["updated_at"] for it in items if it["sync"]["updated_at"]] or [""]) or ""
        # 交付物自带的**缺口回执** (2026-09-25): 客户/agent 一眼看到"该写但没写"有多少条 ——
        #   口径与 skill 的 drafts_missing 一致 (没草稿 且 没有 dont_reply 标记)。
        # 账号级安全状态 (2026-09-25): 为什么整批都没草稿, 往往不是"忘了写", 而是号在节流/熔断。
        #   与 advise 同源 (outreach_monitor), 只回数字与布尔 + code。
        _safety: dict = {}
        try:
            from vibedollar_v2.pipeline import outreach_monitor as _om2
            _pa = _om2.outreach_pause(key) or {}
            _th = _om2.outreach_throttle(key, "") or {}
            _safety = {"removed_7d": int(_pa.get("removed_7d") or 0),
                       "paused": bool(_pa.get("paused")),
                       "pause_until": str(_pa.get("until") or "")[:19],
                       "throttled": bool(_th.get("limited")),
                       "throttle_reasons": [str(x)[:80] for x in (_th.get("reasons") or [])]}
        except Exception:  # noqa: BLE001
            _safety = {}
        # 监控覆盖 (2026-09-25 owner: "现在的效果怎么监控, 没地方贴链接了, 仅凭用户账号能否监控"):
        #   把"有多少条真的能监控"摊开 —— registered = 有评论 id (声明过或被账号发现匹配上);
        #   另外告知**账号发现的前提**: profile 里有没有 Reddit 用户名。
        # ⚠ 覆盖数按**整个作用域**算 (不是当前这一页) —— owner 问的是"852 条里有多少能监控",
        #   分页之后按页算会给出误导性的小数字。两个 COUNT 命中 api_key 索引, 可忽略。
        _reg_n = int(conn.execute(
            "SELECT COUNT(*) AS n FROM delivered_log dl WHERE " + _where +
            " AND COALESCE(dl.outreach_comment_id,'')<>''", tuple(_args)).fetchall()[0][0])
        _cov = {"registered": _reg_n, "unregistered": max(0, _total - _reg_n),
                "scope_total": _total,
                "username": "", "username_set": False, "last_check": ""}
        try:
            from vibedollar_v2.pipeline import outreach_monitor as _om3
            _cov["username"] = str((_oa.account_profile(key) or {}).get("reddit_username") or "")
            _cov["username_set"] = bool(_cov["username"])
            _cov["last_check"] = str(_om3._last_check(key) or "")[:19]
        except Exception:  # noqa: BLE001
            pass
        _sum = {"total": len(items),
                "drafts_written": sum(1 for it in items if it["draft"]["text"]),
                "drafts_skipped": sum(1 for it in items if it["draft"]["skipped"]),
                "drafts_missing": sum(1 for it in items if not it["draft"]["text"]
                                      and not it["draft"]["skipped"])}
        out = {"ok": True, "schema": "vibedollar.delivery/v1", "summary": _sum,
               "account_safety": _safety, "monitor_coverage": _cov,
               "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "updated_through": _upto, "since": str(since or "")[:19],
               "subscription": {"id": int(subscription_id or 0)},
               # 翻页信封: total=符合条件的总数, has_more=还有下一页, next_before=下一页的游标
               "count": len(items), "total": _total, "has_more": bool(_has_more),
               "next_before": int(_next_before), "items": items}
        if fmt == "csv":
            cols = ["delivered_id", "sub", "post_url", "title", "status", "draft_text",
                    "draft_pass", "comment_url", "state", "score", "replies_n", "checked_at",
                    "updated_at"]
            def _cell(v) -> str:
                s = "" if v is None else str(v)
                return '"' + s.replace('"', '""') + '"' if any(c in s for c in ',"\n') else s
            lines = [",".join(cols)] if csv_header else []
            for it in items:
                lines.append(",".join(_cell(v) for v in (
                    it["delivered_id"], it["lead"]["sub"], it["lead"]["url"], it["lead"]["title"],
                    it["status"]["stage"], it["draft"]["text"],
                    ("" if not it["draft"]["check"] else ("1" if it["draft"]["check"]["pass"] else "0")),
                    it["monitor"]["permalink"], it["monitor"]["state"], it["monitor"]["score"],
                    it["monitor"]["replies_n"], it["monitor"]["checked_at"],
                    it["sync"]["updated_at"])))
            return {"ok": True, "schema": "vibedollar.delivery/v1", "format": "csv",
                    "columns": cols, "count": len(items), "total": _total,
                    "has_more": bool(_has_more), "next_before": int(_next_before),
                    "csv_header": bool(csv_header), "csv": "\n".join(lines)}
        return out
    except Exception as e:  # noqa: BLE001
        return _err("交付物生成失败: " + type(e).__name__, str(e)[:160])
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def main():

    import sys as _sys
    # 兼容旧调用: python mcp_server.py http  (本地测试, 0.0.0.0:8770)
    # 2026-09-05 (P3): sub_backend (V2 引擎) 已删除 — 不再启动
    if "http" in _sys.argv[1:] and not any(a.startswith("--") for a in _sys.argv[1:]):
        _init_db()
        mcp.run(transport="http", host="0.0.0.0", port=8770)
        return

    # 生产参数 (与 v1 同风格, systemd unit 复用):
    #   python mcp_server.py --transport http --host 127.0.0.1 --port 8769
    #                          [--cors-origins https://vibedollar.net]
    import argparse
    parser = argparse.ArgumentParser(description="vibedollar v2 MCP Server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio",
                        help="MCP 传输模式: stdio | http (生产: cloudflared 隧道转发)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="HTTP 模式监听地址(默认 127.0.0.1, 勿暴露公网)")
    parser.add_argument("--port", type=int, default=8769, help="HTTP 模式监听端口")
    parser.add_argument("--cors-origins", default="",
                        help="允许的浏览器来源(逗号分隔, 如 --cors-origins https://vibedollar.net)。"
                             "不传=不启用 CORS (agent 链路零回归)。")
    parser.add_argument("--reuse-port", action="store_true",
                        help="HTTP 模式: 用 SO_REUSEPORT 绑端口 —— 允许**同一端口并存两个实例**。"
                             "这是「不停机部署」的地基 (详见 docs/deploy-2026-10-15-mcp-restart-outage.md)。")
    args = parser.parse_args()

    if args.transport == "http":
        _init_db()  # 确保表存在 (后台线程启动前)
        # V2→V3 切换 (2026-08-19): V2 job_queue 后台停用, 由独立 v3-backend 服务接管
        # 2026-09-05 (P3): sub_backend (V2 引擎) 已删除 — 无回滚路径
        if args.cors_origins.strip():
            # 网页自助链路: CORS middleware 应答浏览器 preflight
            from starlette.middleware import Middleware
            from starlette.middleware.cors import CORSMiddleware
            import uvicorn
            cors_origins = [o.strip() for o in args.cors_origins.split(",") if o.strip()]

            # 2026-08-20 诊断 6.1: 请求耗时埋点 — 定位间歇超时在服务端还是网络
            class TimeLogMiddleware:
                """记录每次请求耗时 (access log 无耗时字段 → 无法区分慢端)。"""
                def __init__(self, app_): self.app = app_
                async def __call__(self, scope, receive, send):
                    if scope["type"] != "http":
                        await self.app(scope, receive, send)
                        return
                    t0 = time.perf_counter()
                    async def _send(message):
                        if message["type"] == "http.response.start":
                            ms_ = int((time.perf_counter() - t0) * 1000)
                            if ms_ >= 300:  # 只打慢请求 (≥300ms), 避免日志噪音
                                print(f"[slow-req] {scope.get('path','')} {ms_}ms")
                        await send(message)
                    await self.app(scope, receive, _send)

            app = mcp.http_app(
                middleware=[
                    Middleware(TimeLogMiddleware),
                    Middleware(
                        CORSMiddleware,
                        allow_origins=cors_origins,
                        allow_methods=["GET", "POST", "OPTIONS"],
                        allow_headers=["*"],
                        expose_headers=["mcp-session-id"],
                        allow_credentials=False,
                    ),
                ]
            )
            if getattr(args, "reuse_port", False):
                # ── 2026-10-15 (方案 C 不停机部署): SO_REUSEPORT 双实例同端口 ──────
                # 目标: 部署时**先起新实例、再停旧实例**, 中间不留空窗 (今天实测重启一次
                #   MCP 对外不可用 95s / 8s / 3s, 载荷不稳)。
                # 为什么不用 `uvicorn --fd`: 其实现写死 `socket.fromfd(fd, AF_UNIX, SOCK_STREAM)`,
                #   **只支持 unix socket**, 拿它传 TCP fd 会错。正路是 `Server.run(sockets=[sock])`
                #   —— uvicorn 分支 `if sockets is not None:` 会**直接用传入的 socket**
                #   (`loop.create_server(..., sock=sock)`), 自己不 bind。
                # ⚠️ SO_REUSEPORT 要求**同端口所有 socket 都设了它**, 否则新 bind 直接 EADDRINUSE
                #   —— 所以老进程必须已经带 --reuse-port (迁移时需一次普通重启)。
                # ⚠️ 与 host/port 同值: 内核按 4 元组哈希分流, 新连接会分到两个实例。
                #   旧实例收到 SIGTERM 后 uvicorn 先关监听 socket ⇒ 新连接不再进它, 老连接继续
                #   排空 —— 于是"排空慢(最长 TimeoutStopSec)"不再是停机, 只是后台收尾。
                import socket as _sock
                if not hasattr(_sock, "SO_REUSEPORT"):
                    # Windows 无 SO_REUSEPORT (只有语义不同的 SO_REUSEADDR) —— 本地开发会走到这。
                    print("[reuse-port] 本平台无 SO_REUSEPORT → 回退普通绑定 (生产 Linux 不会走到这)",
                          flush=True)
                    uvicorn.run(app, host=args.host, port=args.port)
                    return
                _s = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
                _s.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
                _s.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEPORT, 1)
                _s.bind((args.host, args.port))
                _s.listen(2048)
                _s.set_inheritable(True)
                print("[reuse-port] 绑定 %s:%d (SO_REUSEPORT) — 允许与另一实例并存"
                      % (args.host, args.port), flush=True)
                uvicorn.Server(uvicorn.Config(app, host=args.host,
                                              port=args.port)).run(sockets=[_s])
            else:
                uvicorn.run(app, host=args.host, port=args.port)
        else:
            mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
