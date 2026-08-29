#!/usr/bin/env python3
"""MaterialCollector — 素材采集器 (只走公网 MCP — 架构红线 §〇)。

vibedollar 营销数据底座素材层核心 (设计文档 §2.3):
  - 只通过公网 MCP 端点 https://mcp.vibedollar.net/mcp (SKILL 契约)
  - 禁止直连 DB / import mcp_server (红线)
  - 订阅 → 领取 → LLM 评分 → 素材库落盘 → 数据够退订 (滚动替换)
  - 评分必须执行 (vibe_submit_score) — 回灌优化 + 消解 sent 过期

用法:
  from case_sources.material.collector import MaterialCollector, MCP_URL
  mc = MaterialCollector(api_keys=["vibedollar_mkt_01_..."])
  mc.list_subscriptions()          # vibe_list_subs
  mc.claim_leads(sub_id=277, limit=10)   # vibe_leads (body/heat/kw)
  mc.submit_score(scores=[...])    # vibe_submit_score
"""
import json
import time
import urllib.request

MCP_URL = "https://mcp.vibedollar.net/mcp"
HTTP_TIMEOUT = 60
MAX_SCORE_BATCH = 50  # 单批评分上限 (对齐 tier max_results)
PROTOCOL_VERSION = "2025-03-26"  # MCP Streamable HTTP 协议版本


class MaterialCollector:
    """素材采集器 — MCP 客户端 (营销账号 key 池, round-robin)。

    FastMCP Streamable HTTP: 先 initialize 拿 session id,
    后续 tools/call 带 Mcp-Session-Id 头。
    """

    def __init__(self, api_keys: list[str]):
        if not api_keys:
            raise ValueError("api_keys 不能为空 — 至少一个营销账号 key")
        self.api_keys = list(api_keys)
        self._rr = 0  # round-robin 游标
        self._sessions: dict[str, str] = {}  # key → session id

    # ── 低层 MCP 调用 ──────────────────────────────
    def _initialize(self, key: str) -> str:
        """initialize 握手 — 返回 session id (FastMCP Streamable HTTP)。"""
        body = json.dumps({
            "jsonrpc": "2.0", "id": int(time.time() * 1000) % 100000,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "vibedollar-material-collector",
                               "version": "0.1.0"},
            },
        }).encode()
        req = urllib.request.Request(
            MCP_URL, data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {key}",
                # 浏览器类 UA — Cloudflare 拦 Python-urllib (403)
                "User-Agent": ("Mozilla/5.0 (compatible; vibedollar-material/0.1; "
                               "+https://vibedollar.net)"),
            })
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            resp.read()  # 消费 body
        return sid or ""

    def _call(self, name: str, arguments: dict | None = None, key: str | None = None):
        """FastMCP HTTP transport — tools/call。返回工具返回值的 JSON dict。"""
        key = key or self._next_key()
        if key not in self._sessions:
            self._sessions[key] = self._initialize(key)
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {key}",
            # 浏览器类 UA — Cloudflare 拦 Python-urllib (403)
            "User-Agent": ("Mozilla/5.0 (compatible; vibedollar-material/0.1; "
                           "+https://vibedollar.net)"),
        }
        if self._sessions[key]:
            headers["Mcp-Session-Id"] = self._sessions[key]
        body = json.dumps({
            "jsonrpc": "2.0", "id": int(time.time() * 1000) % 100000,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }).encode()
        req = urllib.request.Request(MCP_URL, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        # FastMCP 可能返回 SSE/JSON — 取最后一个 JSON 对象
        data = _parse_mcp_response(raw)
        # 错误传播 (工具层 error 字段)
        err = data.get("error") or data.get("result", {}).get("error")
        if err:
            raise RuntimeError(f"MCP {name} 失败: {err}")
        # 工具返回值在 result.content[0].text (JSON 字符串)
        content = data.get("result", {}).get("content", [])
        text = ""
        for c in content:
            if c.get("type") == "text":
                text += c.get("text", "")
        if not text.strip():
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}

    def _next_key(self) -> str:
        k = self.api_keys[self._rr % len(self.api_keys)]
        self._rr += 1
        return k

    # ── 工具接口 (对齐 SKILL) ───────────────────────
    def list_subscriptions(self, key: str | None = None) -> list:
        """vibe_list_subs — 订阅列表/候选状态。"""
        r = self._call("vibe_list_subs", {}, key)
        data = r.get("data", r) if isinstance(r, dict) else r
        if isinstance(data, dict):
            return data.get("subscriptions", [])
        return data if isinstance(data, list) else []

    def claim_leads(self, sub_id: int, limit: int = 20,
                    key: str | None = None,
                    include_pending: bool = False) -> list | dict:
        """vibe_leads — 领取候选 (含 body/heat/kw/kw_type)。免费 (不扣配额)。

        include_pending=True: 返回 {"posts": [...], "pending": [...]} —
        pending = 已领取未评分的候选 (sent — 需先 submit_score 解锁闸门)。
        """
        limit = min(limit, MAX_SCORE_BATCH)
        r = self._call("vibe_leads",
                       {"subscription_id": sub_id, "limit": limit}, key)
        data = r.get("data", r)
        posts = data.get("posts", []) if isinstance(data, dict) else []
        if include_pending and isinstance(data, dict):
            return {"posts": posts, "pending": data.get("pending", [])}
        return posts

    def submit_score(self, scores: list[dict],
                     key: str | None = None) -> dict:
        """vibe_submit_score — 评分回传 (必须执行 — 用户红线 §2.3b)。

        scores: [{"id": lead_id, "verdict": "relevant|irrelevant",
                  "score": 0-100, "reason": "..."}]
        """
        if not scores:
            return {"ok": True, "passed": 0, "rejected": 0}
        # 分批 (对齐 tier max_results)
        out = {"ok": True, "passed": 0, "rejected": 0, "errors": []}
        for i in range(0, len(scores), MAX_SCORE_BATCH):
            r = self._call("vibe_submit_score",
                           {"scores": scores[i:i + MAX_SCORE_BATCH]}, key)
            out["passed"] += r.get("passed", 0)
            out["rejected"] += r.get("rejected", 0)
            out["errors"] += r.get("errors", [])
            if r.get("ok") is False:
                out["ok"] = False
                break
        return out

    def subscribe(self, product_desc: str, key: str | None = None,
                  track_type: str = "outreach") -> int:
        """vibe_subscribe — 建立订阅。product = 完整描述 ≤4000 字符 (§2.2b)。

        track_type: outreach(冷门敲门砖) / seo(热门博客) / hot_content(自订阅) — #14。
        """
        if len(product_desc) > 4000:
            raise ValueError("product 描述超 4000 字符")
        r = self._call("vibe_subscribe",
                       {"product": product_desc, "track_type": track_type},
                       key)
        data = r.get("data", r) if isinstance(r, dict) else r
        return data.get("subscription_id") or data.get("id") or 0

    def unsubscribe(self, sub_id: int, key: str | None = None) -> dict:
        """vibe_unsubscribe — 退订 (滚动替换: 数据足够后腾位换下个产品)。

        设计 §2.3b: 收集足够 → 退订 → 换下个。退订后素材库保留快照
        (不依赖订阅活跃 — 已设计)。
        """
        r = self._call("vibe_unsubscribe",
                       {"subscription_id": sub_id}, key)
        return r if isinstance(r, dict) else {"ok": False, "raw": str(r)[:120]}


def _parse_mcp_response(raw: str) -> dict:
    """解析 FastMCP 响应 (JSON 或 SSE 流 — 取最后一个 JSON)。"""
    raw = raw.strip()
    if not raw:
        return {}
    # SSE 流: event: message\ndata: {...}\n\n — 收集所有 data: 行取最后一段
    if raw.startswith("event:") or "\ndata:" in raw:
        chunks = [ln[5:].strip() for ln in raw.splitlines()
                  if ln.startswith("data:") and ln[5:].strip()]
        if chunks:
            try:
                return json.loads(chunks[-1])
            except json.JSONDecodeError:
                pass
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}
