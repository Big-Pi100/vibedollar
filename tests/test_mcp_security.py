"""vibedollar MCP Server 安全修复测试 — 邮箱验证注册 + 线索配额 clamp 防击穿

Run: python tests/test_mcp_security.py   或   pytest tests/test_mcp_security.py

覆盖 (v2.0 安全修复):
1. mailer.send_verification_code: SMTP 未配置 / 连接失败 → 返回 False 不抛异常
2. vibe_register: 非法 email / 已注册 email / 正常发送(mock mailer) → pending, 不发 key
3. vibe_verify: 正确 code → 激活 (v1.3 起注册不送钱, credit_usd=0.0); 错误 code / 过期 / 已用 → 拒绝
4. reddit clamp: free 档(3 线索) 单次 1 帖+5 评论场景 → 总线索(帖子+评论) ≤ 3
"""

import os
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# Ensure project root is on sys.path so `pipeline`, `mcp_server`, `mailer` are importable
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mailer
import mcp_server


_MISSING = object()


@contextmanager
def _env_patch(**kwargs):
    """定向设置/恢复环境变量。

    不用 patch.dict(os.environ): 后者清理时会整体 clear+update 整个环境,
    在 Windows 上若宿主环境存在 >32767 字符的变量会抛 ValueError。这里只
    触碰本测试涉及的 SMTP_* 键, 不影响其他变量。
    """
    saved = {k: os.environ.get(k, _MISSING) for k in kwargs}
    for k, v in kwargs.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = str(v)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is _MISSING:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def auth_headers(api_key: str) -> dict:
    """构造带 Bearer 鉴权的请求头 (模拟客户端配置 Authorization header)"""
    return {"authorization": f"Bearer {api_key}"}


def _make_post(title: str, n_comments: int = 5) -> SimpleNamespace:
    """构造 collect_reddit 返回的帖子对象 (模拟底层数据源)。"""
    comments = [
        {"author": f"user{i}", "text": "I am looking for an alternative to the current tool, it is too expensive"}
        for i in range(n_comments)
    ]
    return SimpleNamespace(
        title=title,
        url=f"https://reddit.com/r/test/{title}",
        subreddit="r/test",
        score=10,
        comments_count=n_comments,
        body="sample body",
        comments=comments,
    )


class MailerTest(unittest.TestCase):
    """mailer: SMTP 未配置 / 连接失败 → send_verification_code 返回 False 不抛异常。"""

    def test_unconfigured_returns_false_no_raise(self):
        # 未配置 SMTP_HOST/USER/PASS → 直接返回 False, 不抛异常
        with _env_patch(SMTP_HOST="", SMTP_USER="", SMTP_PASS=""):
            result = mailer.send_verification_code("a@example.com", "123456")
        self.assertFalse(result)

    def test_smtp_connection_failure_returns_false_no_raise(self):
        # SMTP 已配置但连接失败 → 捕获异常返回 False, 不向上抛
        env = {
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": "465",
            "SMTP_USER": "user@example.com",
            "SMTP_PASS": "secret",
            "MAIL_FROM": "user@example.com",
        }
        with _env_patch(**env):
            with patch("mailer.smtplib.SMTP_SSL", side_effect=OSError("connection refused")):
                result = mailer.send_verification_code("a@example.com", "123456")
        self.assertFalse(result)

    def test_starttls_port_uses_smtp_not_ssl(self):
        # 端口 587 → 走 SMTP + STARTTLS (不调 SMTP_SSL)
        env = {
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": "587",
            "SMTP_USER": "user@example.com",
            "SMTP_PASS": "secret",
            "MAIL_FROM": "user@example.com",
        }
        with _env_patch(**env):
            with patch("mailer.smtplib.SMTP_SSL", side_effect=AssertionError("should not use SSL on 587")) as ssl_mock:
                with patch("mailer.smtplib.SMTP") as smtp_mock:
                    smtp_mock.return_value.__enter__.return_value.sendmail.return_value = None
                    result = mailer.send_verification_code("a@example.com", "123456")
        self.assertTrue(result)
        ssl_mock.assert_not_called()


class RegisterVerifyTest(unittest.TestCase):
    """vibe_register / vibe_verify 两步注册流程。"""

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="mcp_sec_test_")
        self._db = Path(tmp) / "test_mcp_security.db"
        self._old_db = mcp_server.DB_PATH
        mcp_server.DB_PATH = self._db
        mcp_server._init_db()
        # v1.4: 清空发送限速状态 (防用例间污染)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()

    def tearDown(self):
        mcp_server.DB_PATH = self._old_db

    def _code_for(self, email: str) -> str:
        conn = sqlite3.connect(str(self._db))
        row = conn.execute("SELECT code FROM email_verifications WHERE email=?", (email,)).fetchone()
        conn.close()
        self.assertIsNotNone(row, f"no verification record for {email}")
        return row[0]

    # ── vibe_register ──────────────────────────────────────

    def test_register_invalid_email_rejected(self):
        for bad in ["", "not-an-email", "a@", "@x.com", "a b@c.com", "a@b"]:
            res = mcp_server.vibe_register(email=bad)
            self.assertFalse(res["ok"], f"should reject email={bad!r}: {res}")
            self.assertEqual(res["error"], "Invalid email")

    def test_register_registered_email_rejected(self):
        # v2.4 找回模式: 已注册邮箱 register 不再拒绝, 走找回 (发码, 不新建 key)
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "INSERT INTO api_keys (api_key, email, credit_usd, created_at, status, tier) VALUES (?,?,?,?,?,?)",
            ("vibedollar_" + "a" * 32, "taken@example.com", 1.0, time.strftime("%Y-%m-%dT%H:%M:%S"), "active", "free"),
        )
        conn.commit()
        conn.close()
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        res = mcp_server.vibe_register(email="taken@example.com")
        self.assertTrue(res["ok"], f"找回模式应发码: {res}")
        self.assertEqual(res["status"], "pending")
        # 防重复领 $1: verify 正确码返回已有 key, 不新建 (不重复送钱)
        conn = sqlite3.connect(str(self._db))
        code = conn.execute(
            "SELECT code FROM email_verifications WHERE email=?", ("taken@example.com",)
        ).fetchone()[0]
        conn.close()
        ver = mcp_server.vibe_verify(email="taken@example.com", code=code)
        self.assertTrue(ver["ok"], f"找回 verify failed: {ver}")
        self.assertEqual(ver["api_key"], "vibedollar_" + "a" * 32)
        # key 数不变 (不新建)
        conn = sqlite3.connect(str(self._db))
        n = conn.execute("SELECT COUNT(*) FROM api_keys WHERE email=?", ("taken@example.com",)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)

    def test_register_pending_sends_code_no_key(self):
        with patch("mcp_server.send_verification_code", return_value=True) as mock_send:
            res = mcp_server.vibe_register(email="New@Example.com")
        mock_send.assert_called_once()
        self.assertTrue(res["ok"], f"register failed: {res}")
        self.assertEqual(res["status"], "pending")
        self.assertEqual(res["email"], "new@example.com")  # 小写化
        self.assertNotIn("api_key", res)  # 验证前不发 key
        self.assertNotIn("credit_usd", res)  # 验证前不送钱
        # 验证码入库, 6 位数字, verified=0
        code = self._code_for("new@example.com")
        self.assertRegex(code, r"^\d{6}$")
        conn = sqlite3.connect(str(self._db))
        row = conn.execute("SELECT verified FROM email_verifications WHERE email=?", ("new@example.com",)).fetchone()
        conn.close()
        self.assertEqual(row[0], 0)

    def test_register_repeat_pending_regenerates_code(self):
        # 未验证前重复注册 → 幂等: 重新生成验证码重发, 仍 pending
        # v1.4 起有 per-email 60s 冷却: 模拟冷却过后重发 (真实用户等待后再请求)
        with patch("mcp_server.send_verification_code", return_value=True):
            mcp_server.vibe_register(email="again@example.com")
        first = self._code_for("again@example.com")
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        with patch("mcp_server.send_verification_code", return_value=True) as mock_send:
            res2 = mcp_server.vibe_register(email="again@example.com")
        mock_send.assert_called_once()
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["status"], "pending")
        second = self._code_for("again@example.com")
        # 验证码被覆盖重发 (极大概率不同)
        self.assertNotEqual(first, second)

    # ── vibe_verify ─────────────────────────────────────────

    def test_verify_correct_code_activates_zero_credit(self):
        with patch("mcp_server.send_verification_code", return_value=True):
            mcp_server.vibe_register(email="verify@example.com")
        code = self._code_for("verify@example.com")
        ver = mcp_server.vibe_verify(email="verify@example.com", code=code)
        self.assertTrue(ver["ok"], f"verify failed: {ver}")
        self.assertTrue(ver["api_key"].startswith(mcp_server.API_KEY_PREFIX))
        self.assertAlmostEqual(ver["credit_usd"], mcp_server.FREE_CREDIT_USD)
        self.assertAlmostEqual(ver["credit_usd"], 0.0)
        self.assertEqual(ver["tier"], "free")
        # DB: api_keys 有记录; email_verifications.verified=1
        conn = sqlite3.connect(str(self._db))
        row = conn.execute("SELECT verified FROM email_verifications WHERE email=?", ("verify@example.com",)).fetchone()
        self.assertEqual(row[0], 1)
        row = conn.execute("SELECT status, tier, credit_usd FROM api_keys WHERE email=?", ("verify@example.com",)).fetchone()
        conn.close()
        self.assertEqual(row[0], "active")
        self.assertEqual(row[1], "free")
        self.assertAlmostEqual(row[2], 0.0)
        # 发放的 key 可直接查余额
        bal = mcp_server.vibe_balance(headers=auth_headers(ver["api_key"]))
        self.assertTrue(bal["ok"])
        self.assertAlmostEqual(bal["credit_usd"], 0.0)

    def test_verify_wrong_code_rejected(self):
        with patch("mcp_server.send_verification_code", return_value=True):
            mcp_server.vibe_register(email="wrong@example.com")
        code = self._code_for("wrong@example.com")
        wrong = "000000" if code != "000000" else "111111"
        ver = mcp_server.vibe_verify(email="wrong@example.com", code=wrong)
        self.assertFalse(ver["ok"])
        self.assertEqual(ver["error"], "invalid or expired code")
        self.assertEqual(ver["api_key"], "")

    def test_verify_expired_code_rejected(self):
        # 手动插入 11 分钟前的验证记录 → 过期拒绝
        old_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 11 * 60))
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "INSERT INTO email_verifications (email, code, created_at, verified) VALUES (?,?,?,0)",
            ("old@example.com", "111111", old_ts),
        )
        conn.commit()
        conn.close()
        ver = mcp_server.vibe_verify(email="old@example.com", code="111111")
        self.assertFalse(ver["ok"])
        self.assertEqual(ver["error"], "invalid or expired code")
        # 未建 api_keys (不送钱)
        conn = sqlite3.connect(str(self._db))
        row = conn.execute("SELECT 1 FROM api_keys WHERE email=?", ("old@example.com",)).fetchone()
        conn.close()
        self.assertIsNone(row)

    def test_verify_replay_rejected(self):
        # 验证码已用 (verified=1) → 防重放拒绝
        with patch("mcp_server.send_verification_code", return_value=True):
            mcp_server.vibe_register(email="replay@example.com")
        code = self._code_for("replay@example.com")
        ver1 = mcp_server.vibe_verify(email="replay@example.com", code=code)
        self.assertTrue(ver1["ok"])
        ver2 = mcp_server.vibe_verify(email="replay@example.com", code=code)
        self.assertFalse(ver2["ok"])

    def test_verify_no_record_rejected(self):
        ver = mcp_server.vibe_verify(email="ghost@example.com", code="123456")
        self.assertFalse(ver["ok"])
        self.assertEqual(ver["error"], "invalid or expired code")


class RedditClampTest(unittest.TestCase):
    """线索配额 clamp 防击穿: v1.6 free 档 0 配额 (纯付费), 单帖多评论也不可击穿 (0 配额拒绝 / 付费路径 ≤30 硬上限)。"""

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="mcp_clamp_test_")
        self._db = Path(tmp) / "test_clamp.db"
        self._old_db = mcp_server.DB_PATH
        mcp_server.DB_PATH = self._db
        mcp_server._init_db()
        # v1.4: 清空发送限速状态 (防用例间污染)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        # 两步注册一个 free 用户
        with patch("mcp_server.send_verification_code", return_value=True):
            mcp_server.vibe_register(email="clamp@example.com")
        conn = sqlite3.connect(str(self._db))
        code = conn.execute("SELECT code FROM email_verifications WHERE email=?", ("clamp@example.com",)).fetchone()[0]
        conn.close()
        ver = mcp_server.vibe_verify(email="clamp@example.com", code=code)
        self.assertTrue(ver["ok"])
        self.key = ver["api_key"]
        # mock 底层数据源: 返回 3 帖 × 每帖 5 评论 (最坏击穿场景)
        self._collect_patcher = patch("pipeline.modules.collect_reddit", side_effect=self._fake_collect)
        self._collect_patcher.start()
        self.addCleanup(self._collect_patcher.stop)

    def tearDown(self):
        mcp_server.DB_PATH = self._old_db

    def _fake_collect(self, keywords="", max_results=10, reddit_only=True):
        return [_make_post(f"post{i}", n_comments=5) for i in range(min(max(1, int(max_results)), 3))]

    def test_free_quota_cannot_be_pierced_by_comments(self):
        # v1.6 免费档归零: free 0 线索配额 + 0 余额 → 明确引导充值, 不返回任何线索
        # (0 配额不可能被单帖多评论击穿: 拿线索必须付费)
        res = mcp_server.vibe_reddit(
            keywords="indie hacker saas",
            max_results=10,
            headers=auth_headers(self.key),
        )
        self.assertFalse(res["ok"], f"free 0 配额 + 0 余额应拒绝: {res}")
        self.assertIn("Insufficient credit", res["error"])
        self.assertEqual(res["data"]["posts"], [])
        self.assertEqual(res["data"]["count"], 0)
        self.assertEqual(res["cost_usd"], 0.0)
        self.assertAlmostEqual(res["remaining_credit"], 0.0)

    def test_single_post_five_comments_paid_path_clamped_to_30(self):
        # v1.6 免费档归零 + 有余额 → 付费路径 (0 配额 → 超量扣费), 单次硬上限 ≤30 线索
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "UPDATE api_keys SET credit_usd=5.0 WHERE api_key=?", (self.key,)
        )
        conn.commit()
        conn.close()
        with patch("pipeline.modules.collect_reddit", return_value=[_make_post("solo", n_comments=5)]):
            res = mcp_server.vibe_reddit(
                keywords="indie hacker saas",
                max_results=10,
                headers=auth_headers(self.key),
            )
        self.assertTrue(res["ok"], f"paid path failed: {res}")
        posts = res["data"]["posts"]
        leads = len(posts) + sum(len(p["comments"]) for p in posts)
        # 付费路径不 clamp 到 3, 但硬上限 30 防套利 (1 帖 + 5 评论 = 6 线索 ≤ 30)
        self.assertLessEqual(leads, 30)
        self.assertGreaterEqual(len(posts), 1)
        self.assertLessEqual(len(posts[0]["comments"]), 5)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)

    def test_overquota_paid_path_not_clamped(self):
        # 注册不送钱 (credit_usd=0.0); 模拟用户已「付 $0.01 解锁 $1 测试额度」入账
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "UPDATE api_keys SET credit_usd=1.0 WHERE api_key=?", (self.key,)
        )
        conn.commit()
        conn.close()
        # 已用满 3 线索 → 超配额走 $0.05/次, 付费放行全量 (不 clamp)
        conn = sqlite3.connect(str(self._db))
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        conn.execute(
            "INSERT INTO usage_log (api_key, tool, cost_usd, leads_used, ts) VALUES (?,?,?,?,?)",
            (self.key, "vibe_reddit", 0.0, 3, ts),
        )
        conn.commit()
        conn.close()
        res = mcp_server.vibe_reddit(
            keywords="indie hacker saas",
            max_results=2,
            headers=auth_headers(self.key),
        )
        self.assertTrue(res["ok"], f"overquota should still work: {res}")
        leads = len(res["data"]["posts"]) + sum(
            len(p["comments"]) for p in res["data"]["posts"]
        )
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)
        self.assertAlmostEqual(res["remaining_credit"], 1.0 - expected_cost)
        self.assertEqual(res["quota"]["used"], 3 + leads)  # v1.5: 超量线索也计入 used
        posts = res["data"]["posts"]
        self.assertGreaterEqual(len(posts), 1)
        # 付费通道不 clamp 评论: 每帖最多 5 条
        self.assertEqual(len(posts[0]["comments"]), 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
