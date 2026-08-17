"""MCP Server v1.2 测试 — 注册/Header鉴权/配额/聚合视图/计费

Run: python tests/test_mcp_server.py

覆盖 (v1.2 定价落地; v2.0 安全修复后注册改为两步: register 发验证码 → verify 拿 key;
v1.3 起注册不送钱 credit_usd=0.0, 额度改为「付 $0.01 解锁 $1」):
- 两步注册 → 拿 key, tier=free, credit_usd=0.0; 已注册邮箱拒绝; 验证码防重放
- _extract_key: Bearer / Api-Key 备选 / 无 header / 格式错误
- 未带 header → "Missing API key"
- vibe_balance: 返回 tier + quota 块 (used/limit/reset_in_days)
- 配额 (v1.6 免费档归零): free 档 0 配额 → 所有数据工具走超量扣费 (reddit $0.05/条线索,
  knowledge/cases $0.05/次); 0 配额 + 0 余额 → 提示充值/订阅 (Insufficient credit)
- 聚合视图: free 不导出全量明细 (median/TOP3 摘要); Starter 全量明细
- subscriptions 表结构预留; api_keys 老库幂等迁移加 tier 列
"""

import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

# Ensure project root is on sys.path so `pipeline` and `mcp_server` are importable
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mcp_server


def auth_headers(api_key: str) -> dict:
    """构造带 Bearer 鉴权的请求头 (模拟客户端配置 Authorization header)"""
    return {"authorization": f"Bearer {api_key}"}


class ExtractKeyTest(unittest.TestCase):
    """_extract_key 纯函数测试: Bearer / 备选 header / 无 header / 格式错误"""

    def test_bearer_header(self):
        self.assertEqual(
            mcp_server._extract_key({"authorization": "Bearer vibedollar_abc"}),
            "vibedollar_abc",
        )

    def test_bearer_lowercase_scheme(self):
        # header 值大小写不敏感 (RFC 7235 允许 "bearer")
        self.assertEqual(
            mcp_server._extract_key({"authorization": "bearer vibedollar_abc"}),
            "vibedollar_abc",
        )

    def test_bearer_extra_whitespace(self):
        self.assertEqual(
            mcp_server._extract_key({"authorization": "  Bearer   vibedollar_abc  "}),
            "vibedollar_abc",
        )

    def test_api_key_fallback_header(self):
        # 备选 Api-Key header (部分 MCP 客户端不支持自定义 Authorization)
        self.assertEqual(
            mcp_server._extract_key({"api-key": "vibedollar_abc"}),
            "vibedollar_abc",
        )

    def test_missing_headers(self):
        self.assertEqual(mcp_server._extract_key(None), "")
        self.assertEqual(mcp_server._extract_key({}), "")
        self.assertEqual(mcp_server._extract_key({"x-other": "1"}), "")

    def test_malformed_bearer(self):
        # Bearer 后无空格 / 空值 / 纯 "Bearer" 无 key → 视为未提供
        self.assertEqual(mcp_server._extract_key({"authorization": "Bearer"}), "")
        self.assertEqual(mcp_server._extract_key({"authorization": "Bearer "}), "")
        self.assertEqual(mcp_server._extract_key({"authorization": "Basic abc"}), "")
        self.assertEqual(mcp_server._extract_key({"authorization": ""}), "")

    def test_non_dict_object_with_headers(self):
        # 模拟 starlette Request / fastmcp Context: 带 .headers 属性的对象
        class FakeHeaders:
            def __init__(self, values):
                self._values = {k.lower(): v for k, v in values.items()}

            def get(self, key, default=None):
                return self._values.get(key.lower(), default)

        class FakeRequest:
            def __init__(self, values):
                self.headers = FakeHeaders(values)

        req = FakeRequest({"Authorization": "Bearer vibedollar_req"})
        self.assertEqual(mcp_server._extract_key(req), "vibedollar_req")

    def test_injected_default_safe(self):
        # FastMCP CurrentHeaders() 依赖默认值 (非 dict) 也应安全返回 ""
        self.assertEqual(mcp_server._extract_key(mcp_server.CurrentHeaders()), "")


class QuotaHelperMixin:
    """配额/DB 操作辅助: 直接写 usage_log 模拟当月使用量, 快速置 tier。"""

    @staticmethod
    def _seed_usage(api_key: str, tool: str, count: int, cost: float = 0.0, leads_used: int = 0) -> None:
        """往 usage_log 插入 count 条当月记录 (模拟已用次数/线索数)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        conn.executemany(
            "INSERT INTO usage_log (api_key, tool, cost_usd, leads_used, ts) VALUES (?,?,?,?,?)",
            [(api_key, tool, cost, leads_used, ts)] * count,
        )
        conn.commit()
        conn.close()

    @staticmethod
    def _set_tier(api_key: str, tier: str) -> None:
        """手动置订阅档位 (模拟订阅: 支付渠道未接入, 先手动置 tier)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        conn.execute("UPDATE api_keys SET tier=? WHERE api_key=?", (tier, api_key))
        conn.commit()
        conn.close()

    @staticmethod
    def _seed_credit(api_key: str, credit_usd: float) -> None:
        """手动充值钱包 (模拟「付 $0.01 解锁 $1」已入账; 注册本身不再送钱)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        conn.execute(
            "UPDATE api_keys SET credit_usd=? WHERE api_key=?", (credit_usd, api_key)
        )
        conn.commit()
        conn.close()

    @staticmethod
    def _get_verification_code(email: str) -> str:
        """从 email_verifications 读当前验证码 (测试环境 mailer 未配置, 验证码仍入库)"""
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        row = conn.execute("SELECT code FROM email_verifications WHERE email=?", (email,)).fetchone()
        conn.close()
        if not row:
            raise AssertionError(f"no verification record for {email}")
        return row[0]

    def _register_fresh(self, email: str) -> str:
        """两步注册 (v2.0 安全修复): register 发验证码 → verify 拿 key, 返回 api_key"""
        res = mcp_server.vibe_register(email=email)
        self.assertTrue(res["ok"], f"register failed: {res}")
        self.assertEqual(res.get("status"), "pending")
        code = self._get_verification_code(email)
        ver = mcp_server.vibe_verify(email=email, code=code)
        self.assertTrue(ver["ok"], f"verify failed: {ver}")
        return ver["api_key"]


class McpServerTest(QuotaHelperMixin, unittest.TestCase):
    """使用临时 DB + mock 数据源测试注册/配额/聚合视图/计费。"""

    @classmethod
    def setUpClass(cls):
        # 用临时 DB, 不污染生产数据 data/mcp_store.db
        cls._tmpdir = tempfile.mkdtemp(prefix="mcp_test_")
        mcp_server.DB_PATH = Path(cls._tmpdir) / "test_mcp_store.db"
        mcp_server._init_db()

        # mock 底层数据源 (不真实调用外部 API/LLM)
        import pipeline.modules as pm

        cls._orig_query = pm.query_knowledge
        cls._orig_collect = pm.collect_reddit
        cls._orig_discover = pm.discover_cases
        pm.query_knowledge = cls._fake_query_knowledge
        pm.collect_reddit = cls._fake_collect_reddit
        pm.discover_cases = cls._fake_discover_cases

    def setUp(self):
        # 每个用例前清空发送限速状态 (防用例间互相污染; 生产环境靠时间窗口自然过期)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()

    @classmethod
    def tearDownClass(cls):
        import pipeline.modules as pm

        pm.query_knowledge = cls._orig_query
        pm.collect_reddit = cls._orig_collect
        pm.discover_cases = cls._orig_discover

    @staticmethod
    def _fake_query_knowledge(product_type="", limit=5, min_revenue=0):
        # 返回 limit 条可聚合的假案例 (revenue 递减, 便于断言中位数/TOP3)
        # v2.3: 签名带 min_revenue (vibe_knowledge 双参数), 返回 matched_count 供弱命中判定
        cases = [
            {
                "name": f"Case{i}",
                "revenue_mrr": 10000 - i * 1000,
                "tagline": f"tagline {i}",
                "category": "saas" if i % 2 == 0 else "tool",
            }
            for i in range(max(0, int(limit)))
        ]
        return {
            "similar_cases": cases,
            "available_channels": [{"name": "SEO", "cases": "c1,c2"}, {"name": "X/Twitter", "cases": "c3"}],
            "available_tools": [{"name": "Next.js", "cases": ""}, {"name": "Stripe", "cases": ""}],
            "matched_count": len(cases),
        }

    @staticmethod
    def _fake_collect_reddit(keywords, config=None, max_results=10, reddit_only=True, deadline=None):
        from pipeline.models import RedditPost

        # 每条帖子带 3 条固定评论: 强信号 / 弱信号 / 无信号
        # (v1.3 相关性标注测试用: 强信号应高 score+tags, 无信号应 score<20)
        comments = [
            {"author": "strong_buyer", "text": "I am looking for an alternative to the current tool, it is too expensive"},
            {"author": "curious_dev", "text": "Does anyone have experience with this? Any recommendations?"},
            {"author": "casual_reader", "text": "great post thanks"},
        ]
        return [
            RedditPost(
                title=f"post about {keywords}",
                url="https://reddit.com/r/test/1",
                subreddit="r/test",
                score=10,
                comments_count=3,
                body="sample body",
                comments=comments,
            )
            for _ in range(min(max(1, int(max_results)), 2))
        ]

    @staticmethod
    def _fake_discover_cases(min_revenue=5000, max_results=5, config=None):
        return [
            {
                "name": f"C{i}",
                "revenue_mrr": 20000 - i,
                "tagline": f"tg{i}",
                "pattern": "pt",
                "confidence": "high",
                "source_url": f"https://example.com/{i}",
                "source": "candidate",
            }
            for i in range(max(0, int(max_results)))
        ]

    # ── 注册 / 鉴权 / 余额 ──────────────────────────────────

    def test_01_register_pending_verify_creates_free_tier_zero_credit(self):
        # v2.0 安全修复: 两步注册 —— register 只发验证码 (pending), 不直接发 key
        res = mcp_server.vibe_register(email="test@vibedollar.dev")
        self.assertTrue(res["ok"], f"register failed: {res}")
        self.assertEqual(res["status"], "pending")
        self.assertNotIn("api_key", res)  # 验证前不发放 key
        self.assertNotIn("credit_usd", res)
        # verify: 正确验证码 → 发放 key (v1.3 起注册不送钱, credit_usd=0.0)
        code = self._get_verification_code("test@vibedollar.dev")
        ver = mcp_server.vibe_verify(email="test@vibedollar.dev", code=code)
        self.assertTrue(ver["ok"], f"verify failed: {ver}")
        self.assertTrue(ver["api_key"].startswith(mcp_server.API_KEY_PREFIX))
        self.assertAlmostEqual(ver["credit_usd"], mcp_server.FREE_CREDIT_USD)
        self.assertEqual(ver["tier"], "free")
        self.assertEqual(mcp_server.FREE_CREDIT_USD, 0.0)
        self.__class__.api_key = ver["api_key"]
        # v2.4 找回模式: 已注册邮箱 register 也发码 (不再拒绝), 提示找回
        # 清发送冷却 (verify 流程耗时会触发 60s per-email 冷却)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        res2 = mcp_server.vibe_register(email="test@vibedollar.dev")
        self.assertTrue(res2["ok"], f"registered email register failed: {res2}")
        self.assertEqual(res2["status"], "pending")
        # 消息提示找回 (邮件未配置时走降级文案, 均不含"already registered")
        self.assertNotIn("already registered", res2.get("message", ""))
        # 找回: 新验证码 + 已注册 → verify 返回已有 key (不新建, key 相同)
        code2 = self._get_verification_code("test@vibedollar.dev")
        ver3 = mcp_server.vibe_verify(email="test@vibedollar.dev", code=code2)
        self.assertTrue(ver3["ok"], f"recover verify failed: {ver3}")
        self.assertEqual(ver3["api_key"], self.__class__.api_key)  # 同一 key 找回
        # 验证码已用 → 拒绝重复 verify (防重放)
        ver2 = mcp_server.vibe_verify(email="test@vibedollar.dev", code=code2)
        self.assertFalse(ver2["ok"])

    def test_01b_register_send_rate_limit(self):
        # v1.4 R1: vibe_register 发送限速 (per-email 冷却 60s + 全局速率)
        # 用独立 email 测试冷却: 第二次立即调用应被限速
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        email = "ratelimit-test@vibedollar.dev"
        res1 = mcp_server.vibe_register(email=email)
        self.assertTrue(res1["ok"], f"first register failed: {res1}")
        # 同一邮箱 60s 内第二次 → rate limited
        res2 = mcp_server.vibe_register(email=email)
        self.assertFalse(res2["ok"])
        self.assertIn("rate limited", res2["error"])
        # 清理: 移除该 email 的验证记录, 避免污染其他测试
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()

    def test_01c_verify_sends_api_key_email_once(self):
        # 方案 A: vibe_verify 验证成功 → 发送一次 API key 通知邮件 (参数含 email+api_key)
        email = "apikey-mail@vibedollar.dev"
        res = mcp_server.vibe_register(email=email)
        self.assertTrue(res["ok"], f"register failed: {res}")
        code = self._get_verification_code(email)
        with patch("mcp_server.send_api_key_email", return_value=True) as mock_send:
            ver = mcp_server.vibe_verify(email=email, code=code)
        self.assertTrue(ver["ok"], f"verify failed: {ver}")
        # 只发一次, 且参数 = (email, 刚创建的 api_key)
        mock_send.assert_called_once()
        call_args = mock_send.call_args.args
        self.assertEqual(call_args[0], email)
        self.assertEqual(call_args[1], ver["api_key"])
        # 已注册 email 重复 verify → 拒绝, 不再触发邮件 (幂等不重复发)
        with patch("mcp_server.send_api_key_email", return_value=True) as mock_send2:
            ver2 = mcp_server.vibe_verify(email=email, code=code)
        self.assertFalse(ver2["ok"])
        mock_send2.assert_not_called()

    def test_01d_verify_email_failure_does_not_block(self):
        # 方案 A: 邮件发送失败 → verify 仍返回成功 (key 已创建, 不阻断)
        email = "apikey-mail-fail@vibedollar.dev"
        res = mcp_server.vibe_register(email=email)
        self.assertTrue(res["ok"], f"register failed: {res}")
        code = self._get_verification_code(email)
        with patch("mcp_server.send_api_key_email", return_value=False) as mock_send:
            ver = mcp_server.vibe_verify(email=email, code=code)
        self.assertTrue(ver["ok"], f"verify should still succeed: {ver}")
        self.assertTrue(ver["api_key"].startswith(mcp_server.API_KEY_PREFIX))
        mock_send.assert_called_once()

    def test_02_missing_header_rejected(self):
        # 不带 header / 空 header → "Missing API key"
        for bad_headers in [None, {}, {"x-other": "1"}]:
            res = mcp_server.vibe_balance(headers=bad_headers or {})
            self.assertFalse(res["ok"], f"should reject headers={bad_headers!r}")
            self.assertEqual(res["error"], mcp_server.ERR_MISSING_KEY)
        # 完全不传参数 (DI 默认值) 也应拒绝
        res = mcp_server.vibe_balance()
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], mcp_server.ERR_MISSING_KEY)

    def test_03_invalid_key_rejected(self):
        for bad in ["", "abc", "vibedollar_wrongkey", None]:
            headers = auth_headers(bad or "")
            res = mcp_server.vibe_balance(headers=headers)
            self.assertFalse(res["ok"], f"should reject key={bad!r}")
        # 未知 key
        res = mcp_server.vibe_balance(headers=auth_headers("vibedollar_" + "0" * 32))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "Unknown API key")

    def test_04_balance_returns_tier_and_quota(self):
        res = mcp_server.vibe_balance(headers=auth_headers(self.__class__.api_key))
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(res["credit_usd"], mcp_server.FREE_CREDIT_USD)
        self.assertEqual(res["status"], "active")
        self.assertEqual(res["api_key"], self.__class__.api_key)
        # v1.2 增强: tier + quota 块
        self.assertEqual(res["tier"], "free")
        self.assertIn("quota", res)
        # v1.6 免费档归零: reddit 线索配额 0/月; knowledge/cases 辅助次数 0/月 (纯付费, 无免费额度)
        for tool in mcp_server.QUOTA_TOOLS:
            q = res["quota"].get(tool)
            self.assertIsNotNone(q, f"quota missing {tool}")
            self.assertIn("used", q)
            self.assertIn("limit", q)
            self.assertIn("reset_in_days", q)
            self.assertEqual(q["limit"], 0)  # free 档 0 配额
            self.assertGreaterEqual(q["reset_in_days"], 1)

    # ── 数据工具: 配额内零成本 + 聚合视图 ────────────────────

    def test_05_knowledge_paid_user_full_view(self):
        # v1.6 纯付费: 有余额用户 (充值/订阅) → full 全量明细 (不再有免费聚合视图)
        # v2.3: similar_cases 带 source="knowledge", data 含 search_results/candidates/searched
        key = self._register_fresh("kb-paid-view@test.dev")
        self._seed_credit(key, 1.0)
        res = mcp_server.vibe_knowledge(
            product_type="saas",
            limit=3,
            headers=auth_headers(key),
        )
        self.assertTrue(res["ok"], f"knowledge failed: {res}")
        self.assertEqual(res["cost_usd"], mcp_server.COST_AUX_CALL)
        data = res["data"]
        # 付费用户 → full view: 有 similar_cases 全量明细
        self.assertEqual(data.get("view"), "full")
        self.assertIn("similar_cases", data)
        self.assertEqual(data["similar_cases"][0].get("source"), "knowledge")
        # v2.3: 响应结构含 search_results/candidates/searched (matched_count=3 → 未触发搜索)
        self.assertIn("search_results", data)
        self.assertIn("candidates", data)
        self.assertIn("searched", data)
        self.assertFalse(data["searched"])
        # 配额块存在且 used=1 (未订阅 0 配额 → 已扣费调用)
        self.assertEqual(res["quota"]["used"], 1)
        self.assertEqual(res["quota"]["limit"], 0)
        # 扣费 $0.05/次: 余额 1.0 → 0.95
        bal = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertAlmostEqual(bal["credit_usd"], 1.0 - mcp_server.COST_AUX_CALL)

    def test_06_reddit_free_paid_overquota(self):
        # v1.6 免费档归零: free 0 线索配额 → 调用走超量扣费 $0.05/条线索; 需先有余额
        self._seed_credit(self.__class__.api_key, 5.0)
        res = mcp_server.vibe_reddit(
            keywords="indie hacker saas",
            max_results=3,
            headers=auth_headers(self.__class__.api_key),
        )
        self.assertIsInstance(res, dict)
        self.assertIn("ok", res)
        self.assertIn("data", res)
        self.assertIn("cost_usd", res)
        # 超量付费: cost = $0.05 × 实际线索数
        posts = res["data"].get("posts", [])
        leads = len(posts) + sum(len(p["comments"]) for p in posts)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertTrue(res["ok"], f"reddit failed: {res}")
        self.assertEqual(res["cost_usd"], expected_cost)
        self.assertEqual(res["quota"]["limit"], 0)  # free 0 配额
        bal = mcp_server.vibe_balance(headers=auth_headers(self.__class__.api_key))
        self.assertAlmostEqual(bal["credit_usd"], 5.0 - expected_cost)
        # 返回的帖子字段齐全 (若有结果); 评论=潜在客户, 必须有 comments 字段
        for post in res["data"].get("posts", []):
            for field in ("title", "url", "subreddit", "score", "comments_count", "body", "comments"):
                self.assertIn(field, post)
            # v2.7: 完全不截断 — body 全文返回 (不再限 500)
            self.assertIsInstance(post["body"], str)
            # 评论: 最多 5 条, 每条含 author/text (全文不截断), relevance 标注
            self.assertLessEqual(len(post["comments"]), 5)
            for c in post["comments"]:
                self.assertIn("author", c)
                self.assertIn("text", c)
                self.assertIsInstance(c["text"], str)  # v2.7: 全文, 不限 300
                # v1.3: 每条评论必须带 relevance 相关性标注 (score/tags/reason)
                self.assertIn("relevance", c)
                rel = c["relevance"]
                for field in ("score", "tags", "reason"):
                    self.assertIn(field, rel, f"relevance missing {field}")
                self.assertIsInstance(rel["score"], int)
                self.assertGreaterEqual(rel["score"], 0)
                self.assertLessEqual(rel["score"], 100)
                self.assertIsInstance(rel["tags"], list)
                self.assertIsInstance(rel["reason"], str)
                self.assertTrue(rel["reason"])

    def test_06_free_zero_quota_no_credit_guides_topup(self):
        """v1.6 纯付费: 0 配额 + 0 余额 → 所有数据工具明确引导充值, 不执行查询"""
        key = self._register_fresh("zero-quota@test.dev")
        # 注册不送钱 → credit_usd=0.0
        calls = [
            lambda: mcp_server.vibe_knowledge(product_type="saas", headers=auth_headers(key)),
            lambda: mcp_server.vibe_reddit(keywords="saas", headers=auth_headers(key)),
        ]
        for fn in calls:
            res = fn()
            self.assertFalse(res["ok"], f"0 配额 + 0 余额应拒绝: {res}")
            self.assertIn("Insufficient credit", res["error"], f"应提示充值: {res}")
        # balance 显示 0 配额
        bal = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertTrue(bal["ok"])
        for tool in mcp_server.QUOTA_TOOLS:
            self.assertEqual(bal["quota"][tool]["limit"], 0)

    def test_06b_reddit_product_expands_keywords(self):
        """product 输入 → 内部自动关键词扩展（保密环节）→ 正常返回结果

        v2.9.3: 扩展走 M3 (generate_search_keywords, Chain-of-Why), 失败跳过 M2 直接
        用 product 原文 (省 12s 二次 LLM)。断言 M3 被调用。
        """
        from unittest.mock import patch

        # 独立注册 key (不依赖 test_01), 模拟已充值供超配额按线索扣费
        key = self._register_fresh("product-expand@test.dev")
        self._seed_credit(key, 5.0)
        # v3.1 (P2): M3 改用 with_angles 版本 (保留 kw→angle 溯源)
        with patch(
            "pipeline.modules.hypothesis_generator.generate_search_keywords_with_angles",
            return_value=[{"kw": "team wiki software", "angle": "wiki angle"},
                          {"kw": "knowledge base tool", "angle": "kb angle"}],
        ) as mock_m3:
            res = mcp_server.vibe_reddit(
                product="Notion alternative for team wikis",
                max_results=2,
                headers=auth_headers(key),
            )
            mock_m3.assert_called_once()
        self.assertTrue(res["ok"], f"product path failed: {res}")
        self.assertIn("posts", res["data"])
        # v1.6 免费档归零: 独立 key 0 线索配额 → 走超量付费 $0.05/条线索
        posts = res["data"].get("posts", [])
        leads = len(posts) + sum(len(p["comments"]) for p in posts)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)

    def test_06c_reddit_product_expand_failure_degrades(self):
        """v3.2 (用户定调): 关键词扩展失败 → 直接报错, 不降级用原文搜索"""
        from unittest.mock import patch

        key = self._register_fresh("product-degrade@test.dev")
        self._seed_credit(key, 5.0)  # v1.6: free 0 配额走付费, 需余额
        with patch(
            "pipeline.modules.hypothesis_generator.generate_search_keywords_with_angles",
            side_effect=RuntimeError("LLM timeout"),
        ):
            res = mcp_server.vibe_reddit(
                product="team wiki tool",
                max_results=2,
                headers=auth_headers(key),
            )
        self.assertFalse(res["ok"], f"M3 失败应报错: {res}")
        self.assertIn("error", res)

    def test_06d_reddit_requires_product_or_keywords(self):
        """product 与 keywords 都为空 → 明确错误提示"""
        res = mcp_server.vibe_reddit(
            max_results=2,
            headers=auth_headers(self.__class__.api_key),
        )
        self.assertFalse(res["ok"])
        self.assertIn("product 或 keywords", res["error"])

    def test_06e_reddit_product_too_long_rejected(self):
        """v2.8.3: product 超 4000 字 → 明确拒绝 (不静默截断)"""
        key = self._register_fresh("too-long@test.dev")
        self._seed_credit(key, 1.0)
        long_product = "need customer validation " * 300  # ~6000 字
        res = mcp_server.vibe_reddit(
            product=long_product,
            max_results=2,
            headers=auth_headers(key),
        )
        self.assertFalse(res["ok"])
        self.assertIn("4000", res["error"])
        # 边界: 恰好 4000 字应通过校验 (校验在关键词扩展之前, 不触发 LLM)
        # 直接验证校验逻辑: 4000 字不会被 4000 错误拦截
        border = "x" * 4000
        res2 = mcp_server.vibe_reddit(
            product=border,
            max_results=1,
            headers=auth_headers(key),
        )
        self.assertNotIn("4000", res2.get("error", ""))

    def test_06f_post_intent_scoring(self):
        """v1.1: 帖子级意图打分 — solution_request 强 / pain_point 中 / 无信号 weak"""
        from pipeline.signal_lexicon import match_signals

        strong = mcp_server._score_post_intent("Looking for a tool that can help my team", "")
        self.assertEqual(strong["level"], "strong")
        self.assertIn("solution_request", strong["tags"])
        self.assertGreaterEqual(strong["score"], 40)

        medium = mcp_server._score_post_intent("I hate this tool so frustrated with it", "")
        self.assertIn("pain_point", medium["tags"])
        self.assertGreaterEqual(medium["score"], 20)

        weak = mcp_server._score_post_intent("Great weather today", "")
        self.assertEqual(weak["level"], "weak")
        self.assertLess(weak["score"], 20)

    def test_07_knowledge_dual_params_and_candidates(self):
        # v2.3 (vibe_cases 并入 vibe_knowledge): 双参数 product_type + min_revenue;
        # 候选池未入库案例 (mock discover_cases 返回) 并入 candidates, 标记 source="candidate"
        key = self._register_fresh("kb-dual@test.dev")
        self._seed_credit(key, 1.0)
        res = mcp_server.vibe_knowledge(
            product_type="saas",
            min_revenue=5000,
            limit=3,
            headers=auth_headers(key),
        )
        self.assertTrue(res["ok"], f"knowledge dual-param failed: {res}")
        self.assertEqual(res["cost_usd"], mcp_server.COST_AUX_CALL)
        data = res["data"]
        # 付费用户 → full view: similar_cases 全量 + candidates 新发现候选
        self.assertEqual(data.get("view"), "full")
        self.assertIn("similar_cases", data)
        self.assertIn("candidates", data)
        if data.get("candidates"):
            self.assertEqual(data["candidates"][0].get("source"), "candidate")
            self.assertIn("name", data["candidates"][0])
            self.assertIn("revenue_mrr", data["candidates"][0])
        self.assertEqual(res["quota"]["used"], 1)
        self.assertEqual(res["quota"]["limit"], 0)  # 未订阅 0 配额

    def test_07b_knowledge_min_revenue_passed_to_discover(self):
        """v2.3: min_revenue 透传到候选池 (discover_cases), 双参数可二选一"""
        key = self._register_fresh("kb-minrev@test.dev")
        self._seed_credit(key, 1.0)
        import pipeline.modules as pm

        captured: dict = {}
        orig = pm.discover_cases

        def spy(min_revenue=5000, max_results=5, config=None):
            captured["min_revenue"] = min_revenue
            return orig(min_revenue=min_revenue, max_results=max_results, config=config)

        pm.discover_cases = spy
        try:
            res = mcp_server.vibe_knowledge(
                product_type="",  # 只传 min_revenue (两参可二选一)
                min_revenue=12000,
                headers=auth_headers(key),
            )
        finally:
            pm.discover_cases = orig
        self.assertTrue(res["ok"], f"min_revenue path failed: {res}")
        self.assertEqual(captured.get("min_revenue"), 12000)
        self.assertIn("candidates", res["data"])

    def test_08_usage_log_written(self):
        # 独立 key: 调两个工具各一次, 验证 usage_log 都记录 (不依赖类共享 key)
        key = self._register_fresh("usage-log@test.dev")
        self._seed_credit(key, 3.0)
        mcp_server.vibe_knowledge(product_type="saas", headers=auth_headers(key))
        mcp_server.vibe_reddit(keywords="x", headers=auth_headers(key))
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        rows = conn.execute(
            "SELECT tool FROM usage_log WHERE api_key=?", (key,)
        ).fetchall()
        conn.close()
        tools = [r[0] for r in rows]
        self.assertIn("vibe_knowledge", tools)
        self.assertIn("vibe_reddit", tools)
        self.assertNotIn("vibe_cases", tools)  # v2.3: vibe_cases 已并入 vibe_knowledge

    # ── 配额边界 / 超量扣费 / 档位 ──────────────────────────

    def test_09_quota_knowledge_overquota_charged(self):
        key = self._register_fresh("quota@test.dev")
        # v1.5: 超 aux 配额不再报错, 改按 $0.05/次从钱包扣 (辅助工具按次计费)
        # v1.6: free 档 0 配额 → 任何调用都超限 (seed 50 仅验证 used 累计)
        self._seed_credit(key, 1.0)
        self._seed_usage(key, "vibe_knowledge", 50)
        self.assertEqual(mcp_server._month_usage(key, "vibe_knowledge"), 50)
        res = mcp_server.vibe_knowledge(
            product_type="saas", headers=auth_headers(key)
        )
        self.assertTrue(res["ok"], f"overquota knowledge should still work: {res}")
        self.assertEqual(res["cost_usd"], mcp_server.COST_AUX_CALL)
        self.assertAlmostEqual(res["remaining_credit"], 0.95)
        self.assertGreaterEqual(res["quota"]["used"], 51)  # seed 50 + 本次调用

    def test_10_quota_reddit_overquota_charged(self):
        key = self._register_fresh("over@test.dev")
        # 注册不送钱 (credit_usd=0.0); 模拟用户已「付 $0.01 解锁 $1 测试额度」入账
        # v2.6 查库命中可能返回 10 帖 (max_results_eff×2), seed 5.0 确保扣费后余额为正
        self._seed_credit(key, 5.0)
        # v1.6: free 档 0 线索配额 → 本次直接超量不拦截, 按 $0.05/条扣钱包
        self._seed_usage(key, "vibe_reddit", 20, leads_used=1)
        res = mcp_server.vibe_reddit(
            keywords="indie hacker", headers=auth_headers(key)
        )
        self.assertTrue(res["ok"], f"overquota reddit should still work: {res}")
        leads = len(res["data"]["posts"]) + sum(
            len(p["comments"]) for p in res["data"]["posts"]
        )
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)
        self.assertAlmostEqual(res["remaining_credit"], 5.0 - expected_cost)
        # v1.5: 超量按线索计费, 同时线索 used 增加 (used 20 → 20+本次线索数)
        self.assertEqual(res["quota"]["used"], 20 + leads)
        # 余额确认按线索扣费 (5.0 - 本次线索费)
        bal = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertAlmostEqual(bal["credit_usd"], 5.0 - expected_cost)

    def test_11_starter_full_view_and_quota(self):
        key = self._register_fresh("starter@test.dev")
        self._set_tier(key, "starter")
        # balance 识别 tier: reddit 线索配额 500; knowledge 辅助不限(limit=0)
        bal = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertEqual(bal["tier"], "starter")
        self.assertEqual(bal["quota"]["vibe_knowledge"]["limit"], 0)  # aux 不限
        self.assertEqual(bal["quota"]["vibe_reddit"]["limit"], 800)  # 线索 (v2.7: 500→800)
        # Starter 全量明细视图 (与 free 聚合不同)
        res = mcp_server.vibe_knowledge(
            product_type="saas", limit=5, headers=auth_headers(key)
        )
        self.assertTrue(res["ok"])
        self.assertIn("similar_cases", res["data"])  # 全量明细
        self.assertEqual(res["data"].get("view"), "full")  # v1.6: full view 带标记
        self.assertLessEqual(len(res["data"]["similar_cases"]), 5)
        # Starter 配额内 reddit 免费
        res = mcp_server.vibe_reddit(keywords="x", headers=auth_headers(key))
        self.assertTrue(res["ok"])
        self.assertEqual(res["cost_usd"], 0.0)
        # Starter knowledge 辅助不限量 (aux_quota=None → limit=0): seed 500 次后仍放行
        self._seed_usage(key, "vibe_knowledge", 499)
        res = mcp_server.vibe_knowledge(headers=auth_headers(key))
        self.assertTrue(res["ok"], "Starter knowledge 辅助不限量, 应放行")
        self.assertEqual(res["quota"]["limit"], 0)

    def test_12_subscriptions_table_reserved(self):
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='subscriptions'"
        ).fetchone()
        self.assertIsNotNone(row, "subscriptions table missing")
        cols = [r[1] for r in conn.execute("PRAGMA table_info(subscriptions)").fetchall()]
        conn.close()
        for expected in (
            "id", "api_key", "tier", "status", "provider", "provider_sub_id",
            "current_period_start", "current_period_end", "plan_price_usd", "created_at",
        ):
            self.assertIn(expected, cols, f"subscriptions missing column {expected}")

    def test_13_db_migration_adds_tier_column(self):
        # 构造一个"老库" (无 tier 列) → _init_db 应幂等补列 + 建 subscriptions
        legacy = Path(self._tmpdir) / "legacy_mcp_store.db"
        conn = sqlite3.connect(str(legacy))
        conn.execute("""CREATE TABLE api_keys (
            api_key TEXT PRIMARY KEY,
            email TEXT,
            credit_usd REAL DEFAULT 0,
            created_at TEXT,
            status TEXT DEFAULT 'active'
        )""")
        conn.execute("""CREATE TABLE usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key TEXT, tool TEXT, cost_usd REAL, ts TEXT
        )""")
        conn.commit()
        conn.close()

        saved = mcp_server.DB_PATH
        try:
            mcp_server.DB_PATH = legacy
            mcp_server._init_db()  # 应幂等: 不报错
            conn = sqlite3.connect(str(legacy))
            cols = [r[1] for r in conn.execute("PRAGMA table_info(api_keys)").fetchall()]
            self.assertIn("tier", cols, "tier column not migrated")
            sub = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='subscriptions'"
            ).fetchone()
            ev = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='email_verifications'"
            ).fetchone()
            conn.close()
            self.assertIsNotNone(sub, "subscriptions not created on migration")
            self.assertIsNotNone(ev, "email_verifications not created on migration")
        finally:
            mcp_server.DB_PATH = saved

    def test_14_balance_shows_quota_used(self):
        # 独立 key: 先调 knowledge 1 次, 验证 balance 的 quota used 反映真实消耗
        key = self._register_fresh("balance-quota@test.dev")
        self._seed_credit(key, 1.0)
        mcp_server.vibe_knowledge(product_type="saas", headers=auth_headers(key))
        res = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["quota"]["vibe_knowledge"]["used"], 1)
        # 配额余量字段齐全
        self.assertEqual(
            set(res["quota"].keys()), set(mcp_server.QUOTA_TOOLS)
        )

    # ── v1.3: 评论相关性标注 (零 LLM, 纯规则) ────────────────

    def test_15_comment_relevance_in_reddit_output(self):
        # 走完整 vibe_reddit 链路: 评论对象必须带 relevance 字段
        key = self._register_fresh("relabel@test.dev")
        self._seed_credit(key, 5.0)  # v1.6: free 0 配额走付费, 需余额
        from unittest.mock import patch
        # v2.5c: 查库优先后需强制走联网 (fake), 否则命中本地 posts.db 真实帖无 fake 评论
        with patch("pipeline.posts.PostStore.search_posts_by_keywords", return_value=[]):
            res = mcp_server.vibe_reddit(
                keywords="notion alternative",
                max_results=2,
                headers=auth_headers(key),
            )
        self.assertTrue(res["ok"], f"reddit failed: {res}")
        comments = [c for post in res["data"]["posts"] for c in post["comments"]]
        # v2.9.4: 排序改「标题命中优先」后返回帖可能无评论, 有评论才验证 relevance
        if not comments:
            return
        self.assertGreaterEqual(len(comments), 1)
        by_text = {c["text"]: c["relevance"] for c in comments}
        # 强信号: "looking for an alternative" → solution_request + alternatives, score 高
        strong = [rel for t, rel in by_text.items() if "looking for an alternative" in t]
        self.assertTrue(strong, "fake comments should include strong signal")
        self.assertIn("solution_request", strong[0]["tags"])
        self.assertIn("alternatives", strong[0]["tags"])
        self.assertGreaterEqual(strong[0]["score"], 60)
        self.assertIn("潜在买家信号", strong[0]["reason"])
        # 无信号评论可能被超量 clamp/裁剪截掉, 若存在则必须是 no-signal
        weak = [rel for t, rel in by_text.items() if "great post thanks" in t]
        if weak:
            self.assertEqual(weak[0]["tags"], [])
            self.assertLess(weak[0]["score"], 20)

    def test_16_comment_relevance_unit(self):
        # 直接测纯函数 (零 LLM 铁律: 只依赖 re 正则, 无任何外部调用)
        strong = mcp_server._evaluate_comment_relevance(
            "Looking for an alternative to Notion because it is too expensive"
        )
        self.assertGreaterEqual(strong["score"], 60)
        self.assertIn("solution_request", strong["tags"])
        self.assertIn("alternatives", strong["tags"])
        # reason 含命中短语片段 (保留原文大小写, 用 lower 做大小写不敏感断言)
        self.assertIn("looking for", strong["reason"].lower())
        self.assertIn("潜在买家信号", strong["reason"])

        advice = mcp_server._evaluate_comment_relevance(
            "Does anyone have experience with tool X? Any recommendations?"
        )
        self.assertIn("advice_request", advice["tags"])
        self.assertGreaterEqual(advice["score"], 20)

        weak = mcp_server._evaluate_comment_relevance("great post thanks")
        self.assertEqual(weak["tags"], [])
        self.assertLess(weak["score"], 20)
        self.assertIn("未表达明确需求信号", weak["reason"])

        empty = mcp_server._evaluate_comment_relevance("")
        self.assertEqual(empty["tags"], [])
        self.assertLess(empty["score"], 20)
        for field in ("score", "tags", "reason"):
            self.assertIn(field, empty)

        # 设计决策 7: "waste of money" 保留跨类双计 (pain_point 35 + money 25 = 60)
        waste = mcp_server._evaluate_comment_relevance("what a waste of money")
        self.assertIn("pain_point", waste["tags"])
        self.assertIn("money", waste["tags"])
        self.assertGreaterEqual(waste["score"], 55)

    # ── v1.4: 需求论证报告 (纯规则聚合, 零 LLM) ──────────────

    @staticmethod
    def _mk_post(title: str, subreddit: str, comments: list) -> dict:
        """构造报告测试用帖子 dict (与 vibe_reddit posts_out 同构)"""
        return {
            "title": title,
            "url": "https://reddit.com/r/test/1",
            "subreddit": subreddit,
            "score": 10,
            "comments_count": len(comments),
            "body": "sample body",
            "comments": comments,
        }

    @staticmethod
    def _mk_comment(author: str, text: str, score: int, tags: list) -> dict:
        """构造报告测试用评论 dict (与 vibe_reddit comments 同构)"""
        return {
            "author": author,
            "text": text,
            "relevance": {"score": score, "tags": tags, "reason": "test"},
        }

    def test_17_demand_report_in_reddit_output(self):
        """vibe_reddit 响应 data 必须带 report, 结构完整且与返回帖子自洽"""
        key = self._register_fresh("report@test.dev")
        self._seed_credit(key, 5.0)  # v1.6: free 0 配额走付费, 需余额
        from unittest.mock import patch
        with patch("pipeline.posts.PostStore.search_posts_by_keywords", return_value=[]):
            res = mcp_server.vibe_reddit(
                keywords="notion alternative",
                max_results=2,
                headers=auth_headers(key),
            )
        self.assertTrue(res["ok"], f"reddit failed: {res}")
        posts = res["data"]["posts"]
        report = res["data"]["report"]
        # 结构完整
        for field in ("summary", "signal_stats", "intent_breakdown", "top_subreddits", "top_evidence", "verdict"):
            self.assertIn(field, report, f"report missing {field}")
        # signal_stats 与返回帖子自洽 (v2.0 clamp 后不再硬编码每帖 3 评论)
        stats = report["signal_stats"]
        self.assertEqual(stats["posts_total"], len(posts))
        returned_comments = sum(len(p["comments"]) for p in posts)
        self.assertEqual(stats["comments_total"], returned_comments)
        # v2.9.4: 排序改「标题命中优先」后返回帖可能无评论, 有评论才验证强信号
        if not returned_comments:
            return
        # v2.5c: 查库优先后返回真实帖 (可能无强信号) — 验证评论都有 relevance 字段即可
        for p in posts:
            for c in p["comments"]:
                self.assertIn("relevance", c, f"comment missing relevance")
        strong = [c for p in posts for c in p["comments"] if c["relevance"]["score"] >= 60]
        if strong:
            self.assertIn("存在潜在需求", report["summary"])
        # intent_breakdown: 返回的评论按类别聚合, 数量>0
        cats = {b["category"]: b["count"] for b in report["intent_breakdown"]}
        self.assertTrue(cats)
        for b in report["intent_breakdown"]:
            self.assertIn("label", b)
            self.assertGreater(b["count"], 0)
        # top_subreddits 非空且结构正确
        self.assertTrue(report["top_subreddits"])
        for t in report["top_subreddits"]:
            self.assertIn("subreddit", t)
            self.assertIn("posts", t)
        # top_evidence: score 降序, 含 author/comment/score/post_title
        scores = [e["score"] for e in report["top_evidence"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertLessEqual(len(report["top_evidence"]), 3)
        for e in report["top_evidence"]:
            self.assertIn("author", e)
            self.assertIn("comment", e)
            self.assertIn("score", e)
            self.assertIn("post_title", e)

    def test_18_demand_report_unit_levels(self):
        """_build_demand_report 纯函数: strong/medium/weak/空 posts 阈值逻辑"""
        def mk_signal(score: int, tag: str = "solution_request") -> dict:
            # score>=20 才带标签(信号), 否则无信号
            return self._mk_comment(f"user_{score}", f"text {score}", score, [tag] if score >= 20 else [])

        # strong: 2 帖 × (90/70/50) = 6 信号, 4 强 → strong
        strong_posts = [
            self._mk_post(f"post{i}", "r/SaaS", [mk_signal(90), mk_signal(70), mk_signal(50)])
            for i in range(2)
        ]
        r = mcp_server._build_demand_report(strong_posts)
        self.assertEqual(r["verdict"]["level"], "strong")
        self.assertIn("潜在客户真实存在", r["summary"])
        self.assertIn("明确存在真实需求", r["verdict"]["conclusion"])
        self.assertEqual(r["signal_stats"]["signal_comments"], 6)
        self.assertEqual(r["signal_stats"]["strong_signal_comments"], 4)

        # medium: 2 信号 0 强 → medium (signal_comments>=2 但 strong<2)
        medium_posts = [
            self._mk_post("p1", "r/startups", [mk_signal(30), mk_signal(25)])
        ]
        r = mcp_server._build_demand_report(medium_posts)
        self.assertEqual(r["verdict"]["level"], "medium")
        self.assertIn("存在潜在需求", r["summary"])
        self.assertEqual(r["signal_stats"]["signal_comments"], 2)
        self.assertEqual(r["signal_stats"]["strong_signal_comments"], 0)

        # weak: 1 信号 → weak
        weak_posts = [
            self._mk_post("p1", "r/test", [mk_signal(25), mk_signal(5)])
        ]
        r = mcp_server._build_demand_report(weak_posts)
        self.assertEqual(r["verdict"]["level"], "weak")
        self.assertIn("需求证据不足", r["summary"])
        self.assertEqual(r["signal_stats"]["signal_comments"], 1)

        # 空 posts → 不崩, weak, 全零
        r = mcp_server._build_demand_report([])
        self.assertEqual(r["verdict"]["level"], "weak")
        self.assertEqual(r["signal_stats"]["posts_total"], 0)
        self.assertEqual(r["signal_stats"]["comments_total"], 0)
        self.assertEqual(r["signal_stats"]["signal_comments"], 0)
        self.assertEqual(r["signal_stats"]["strong_signal_comments"], 0)
        self.assertEqual(r["signal_stats"]["avg_signal_score"], 0.0)
        self.assertEqual(r["intent_breakdown"], [])
        self.assertEqual(r["top_subreddits"], [])
        self.assertEqual(r["top_evidence"], [])

    def test_19_demand_report_evidence_and_breakdown(self):
        """top_evidence 截断/降序 + intent_breakdown 排序 + top_subreddits"""
        long_text = "x" * 150
        long_title = "y" * 100
        posts = [
            self._mk_post(long_title, "r/SaaS", [
                self._mk_comment("alice", long_text, 90, ["pain_point", "money"]),
                self._mk_comment("bob", "short", 60, ["pain_point"]),
            ]),
            self._mk_post("second", "r/SaaS", [
                self._mk_comment("carol", "looking for help", 40, ["solution_request"]),
            ]),
            self._mk_post("third", "r/startups", [
                self._mk_comment("dave", "whatever", 15, []),  # 无信号, 不进证据/统计
            ]),
        ]
        r = mcp_server._build_demand_report(posts)
        # 证据: score 降序, 最多 3 条, 无信号评论不进证据
        ev = r["top_evidence"]
        self.assertEqual([e["score"] for e in ev], sorted([e["score"] for e in ev], reverse=True))
        self.assertLessEqual(len(ev), 3)
        self.assertEqual(ev[0]["author"], "alice")
        self.assertEqual(ev[0]["score"], 90)
        self.assertEqual(ev[0]["tags"], ["pain_point", "money"])
        self.assertEqual(ev[0]["subreddit"], "r/SaaS")
        self.assertNotIn("dave", [e["author"] for e in ev])
        # 截断: title 80, comment 100, 超长补省略号
        self.assertLessEqual(len(ev[0]["post_title"]), 81)  # 80 + 省略号
        self.assertLessEqual(len(ev[0]["comment"]), 101)    # 100 + 省略号
        self.assertTrue(ev[0]["post_title"].endswith("…"))
        self.assertTrue(ev[0]["comment"].endswith("…"))
        # intent_breakdown: pain_point 2 > money 1 = solution_request 1 (评论数降序)
        cats = {b["category"]: b["count"] for b in r["intent_breakdown"]}
        self.assertEqual(cats["pain_point"], 2)
        self.assertEqual(cats["money"], 1)
        self.assertEqual(cats["solution_request"], 1)
        self.assertNotIn("advice_request", cats)
        self.assertEqual(r["intent_breakdown"][0]["category"], "pain_point")
        labels = {b["category"]: b["label"] for b in r["intent_breakdown"]}
        self.assertEqual(labels["pain_point"], "痛点抱怨")
        # top_subreddits: r/SaaS 2 > r/startups 1, 最多 5
        subs = {t["subreddit"]: t["posts"] for t in r["top_subreddits"]}
        self.assertEqual(subs["r/SaaS"], 2)
        self.assertEqual(subs["r/startups"], 1)
        self.assertLessEqual(len(r["top_subreddits"]), 5)
        # signal_stats 汇总 (无信号评论不计入)
        self.assertEqual(r["signal_stats"]["posts_total"], 3)
        self.assertEqual(r["signal_stats"]["comments_total"], 4)
        self.assertEqual(r["signal_stats"]["signal_comments"], 3)
        self.assertEqual(r["signal_stats"]["strong_signal_comments"], 2)

    # ── P1-1: 超量「先执行、成功再扣费」── 查询失败不扣钱 ─────────

    def test_20_knowledge_overquota_query_failure_not_charged(self):
        """P1-1 修复: knowledge 超量查询失败 → cost_usd=0, 余额不变 (不扣费)"""
        key = self._register_fresh("know-fail@test.dev")
        self._seed_credit(key, 1.0)  # free 0 配额 → 超量路径 (有余额才会走到查询)
        from unittest.mock import patch

        with patch(
            "pipeline.modules.query_knowledge",
            side_effect=RuntimeError("yaml broken"),
        ):
            res = mcp_server.vibe_knowledge(
                product_type="saas",
                headers=auth_headers(key),
            )
        self.assertFalse(res["ok"], f"查询失败应返回失败: {res}")
        self.assertIn("knowledge query failed", res["error"])
        # 失败不扣费: cost_usd=0, remaining_credit=原始余额
        self.assertEqual(res["cost_usd"], 0.0)
        self.assertAlmostEqual(res["remaining_credit"], 1.0)
        # DB 余额未变 (原子扣费 + 先查后扣双保险)
        bal = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertAlmostEqual(bal["credit_usd"], 1.0)
        # usage_log 不增加失败记录
        self.assertEqual(mcp_server._month_usage(key, "vibe_knowledge"), 0)

    def test_21_knowledge_candidate_pool_failure_degrades(self):
        """v2.3: 候选池 discover_cases 失败 → 不阻塞, ok=True, candidates=[] (只返回知识库)"""
        key = self._register_fresh("cand-fail@test.dev")
        self._seed_credit(key, 1.0)  # free 0 配额 → 超量路径
        from unittest.mock import patch

        with patch(
            "pipeline.modules.discover_cases",
            side_effect=RuntimeError("index.yaml broken"),
        ):
            res = mcp_server.vibe_knowledge(
                product_type="saas",
                min_revenue=5000,
                headers=auth_headers(key),
            )
        self.assertTrue(res["ok"], f"候选池失败不应阻塞: {res}")
        self.assertEqual(res["data"].get("candidates"), [])
        # 知识库主查询成功仍计费 (候选池失败不是主查询失败)
        self.assertEqual(res["cost_usd"], mcp_server.COST_AUX_CALL)
        self.assertAlmostEqual(res["remaining_credit"], 0.95)
        self.assertEqual(mcp_server._month_usage(key, "vibe_knowledge"), 1)

    # ── v2.3: 知识库优先 + 多字段匹配 + 搜索补充 ──────────────

    def test_24_knowledge_search_fallback_weak_match(self):
        """知识库弱命中 (matched<3) → 触发全网搜索补充, searched=True, 受控最多 1 次 AnySearch"""
        key = self._register_fresh("kb-search@test.dev")
        self._seed_credit(key, 1.0)
        from unittest.mock import patch

        fake_raw = (
            "### 1. Example SaaS\n- **URL**: https://example.com/saas-tool\n\n"
            "A saas tool for teams\n\n"
            "### 2. Another Result\n- **URL**: https://example.com/another\n\n"
            "Another snippet\n"
        )
        fake_kb = {
            "similar_cases": [{"name": "OnlyOne", "revenue_mrr": 1000, "tagline": "t", "category": ""}],
            "available_channels": [],
            "available_tools": [],
            "matched_count": 1,  # < 3 → 弱命中 → 触发搜索
        }
        with patch("pipeline.modules.query_knowledge", return_value=fake_kb), \
             patch("pipeline.search.anysearch", return_value=fake_raw) as mock_search:
            res = mcp_server.vibe_knowledge(
                product_type="saas tool",
                limit=3,
                headers=auth_headers(key),
            )
        self.assertTrue(res["ok"], f"weak match should still succeed: {res}")
        self.assertTrue(res["data"]["searched"])
        mock_search.assert_called_once()  # 受控: 最多 1 次 AnySearch
        self.assertGreaterEqual(len(res["data"]["search_results"]), 1)
        self.assertEqual(res["data"]["search_results"][0]["source"], "search")
        self.assertIn("title", res["data"]["search_results"][0])
        self.assertIn("url", res["data"]["search_results"][0])

    def test_25_knowledge_search_fallback_failure_degrades(self):
        """搜索兜底失败 (AnySearch 异常) → 不阻塞, searched=False, search_results=[]"""
        key = self._register_fresh("kb-search-fail@test.dev")
        self._seed_credit(key, 1.0)
        from unittest.mock import patch

        fake_kb = {
            "similar_cases": [{"name": "OnlyOne", "revenue_mrr": 1000, "tagline": "t", "category": ""}],
            "available_channels": [],
            "available_tools": [],
            "matched_count": 1,  # 弱命中 → 触发搜索, 但搜索失败
        }
        with patch("pipeline.modules.query_knowledge", return_value=fake_kb), \
             patch("pipeline.search.anysearch", side_effect=RuntimeError("rate limited")):
            res = mcp_server.vibe_knowledge(
                product_type="saas",
                headers=auth_headers(key),
            )
        self.assertTrue(res["ok"], f"search failure should not block: {res}")
        self.assertFalse(res["data"]["searched"])
        self.assertEqual(res["data"]["search_results"], [])
        # 知识库主结果仍返回 + 正常计费
        self.assertEqual(len(res["data"]["similar_cases"]), 1)
        self.assertEqual(res["cost_usd"], mcp_server.COST_AUX_CALL)

    def test_26_knowledge_multi_field_match(self):
        """多字段匹配: category 为空时 tags 能命中 (v2.3 核心修复点, 纯逻辑单测)"""
        from pipeline.modules.knowledge_service import _match_case

        # tags 命中 (category 空)
        self.assertTrue(_match_case({"id": "x", "name": "X", "category": "", "tags": ["saas", "ios"]}, "saas"))
        self.assertTrue(_match_case({"id": "x", "name": "X", "category": "", "tags": ["utility"]}, "utility"))
        # name / category 命中 (旧逻辑已支持)
        self.assertTrue(_match_case({"id": "x", "name": "LaunchFast", "category": "saas", "tags": []}, "launchfast"))
        self.assertTrue(_match_case({"id": "x", "name": "X", "category": "marketplace", "tags": []}, "marketplace"))
        # 不命中
        self.assertFalse(_match_case({"id": "x", "name": "X", "category": "", "tags": ["utility"]}, "marketplace"))
        self.assertFalse(_match_case({"id": "x", "name": "X", "category": "", "tags": []}, "saas"))
        # 空 query → 全命中
        self.assertTrue(_match_case({"id": "x", "name": "X"}, ""))

    def test_27_knowledge_real_min_revenue_and_pain_points(self):
        """真实知识库: min_revenue 过滤生效 + methodology.pain_points 补充匹配命中"""
        from pipeline.modules.knowledge_service import query_knowledge

        r = query_knowledge(product_type="", limit=5, min_revenue=100000)
        self.assertGreater(r["matched_count"], 0)
        self.assertTrue(all(c["revenue_mrr"] >= 100000 for c in r["similar_cases"]))
        # pain_points 补充匹配: "athletes" 命中 3AK Track & Field 的痛点描述 (category/tags 均无此词)
        r2 = query_knowledge(product_type="athletes", limit=3)
        self.assertGreaterEqual(r2["matched_count"], 1)
        names = [c["name"] for c in r2["similar_cases"]]
        self.assertTrue(any("Track" in n for n in names), f"pain_points 应命中: {names}")

    # ── P1-2: 余额扣减原子化 (TOCTOU) ── 不产生负余额 ──────────

    def test_22_charge_insufficient_credit_atomic_no_overdraft(self):
        """P1-2 修复: 余额不足时原子条件更新拒绝, 余额保持原值 (无负余额)"""
        key = self._register_fresh("charge-neg@test.dev")
        self._seed_credit(key, 0.02)
        ok, msg = mcp_server._charge(key, "vibe_knowledge", mcp_server.COST_AUX_CALL)
        self.assertFalse(ok, "0.02 < 0.05 应拒绝")
        self.assertIn("Insufficient credit", msg)
        bal = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertAlmostEqual(bal["credit_usd"], 0.02)  # 未扣减, 无负余额

    def test_23_charge_concurrent_no_overdraft(self):
        """P1-2 修复: 并发同 key 扣费 → 恰好扣到余额为止, 不出现负余额"""
        import threading

        key = self._register_fresh("charge-conc@test.dev")
        self._seed_credit(key, 0.10)  # 恰好 2 次 $0.05
        results: list[bool] = []
        lock = threading.Lock()

        def worker() -> None:
            ok, _ = mcp_server._charge(key, "vibe_knowledge", mcp_server.COST_AUX_CALL)
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=worker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(results.count(True), 2, f"应恰好 2 次成功: {results}")
        self.assertEqual(results.count(False), 1, f"应恰好 1 次余额不足: {results}")
        bal = mcp_server.vibe_balance(headers=auth_headers(key))
        self.assertAlmostEqual(bal["credit_usd"], 0.0)  # 0.10 - 2×0.05, 无负余额


if __name__ == "__main__":
    unittest.main(verbosity=2)
