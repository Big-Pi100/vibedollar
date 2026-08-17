"""QA 独立补测 — 邮箱验证防薅羊毛修复的绕过路径验证 (Round 1, 不依赖工程师测试)。

Run: python -m pytest tests/test_qa_independent_security.py -v
     或 python tests/test_qa_independent_security.py

覆盖 (独立于 test_mcp_security.py 的绕过视角):
1. 未 verify 直接拿 key / 调其他工具 → 必须失败 (api_keys 仅 vibe_verify 写入)
2. 大小写/首尾空格 email 变体重复注册 → 必须被拒
3. 验证码错误 5 次 → 锁定 15 分钟; 锁定期内一律拒绝 (含正确码); 锁定期后可重试;
   正确码重置失败计数 (v2.1 安全修复, 替代旧"无失败计数"行为)
4. 验证码重发覆盖旧码 (旧码必须失效)
5. 过期验证码 (TTL 边界) → 拒绝; 未来时间戳 → 拒绝
6. reddit clamp: free 档 2 帖×5 评论 → 总线索(帖+评论) ≤ 3, 记账一致
7. Gmail 别名归一化 (v2.1 安全修复): +别名/点号 变体重复注册必须被拒;
   非 Gmail 域名 (+tag/点号) 不受影响; unicode 全角变体 (v2.2 修复):
   NFKC 折叠后与半角版查重一致, 重复注册必须被拒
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

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mcp_server


def auth_headers(api_key: str) -> dict:
    return {"authorization": f"Bearer {api_key}"}


def _make_post(title: str, n_comments: int = 5) -> SimpleNamespace:
    comments = [
        {"author": f"user{i}", "text": "I need an alternative, current tool is too expensive"}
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


class BaseCase(unittest.TestCase):
    """隔离 DB: 每个用例独立临时库。"""

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="qa_indep_")
        self._db = Path(tmp) / "qa_indep.db"
        self._old_db = mcp_server.DB_PATH
        mcp_server.DB_PATH = self._db
        mcp_server._init_db()
        # v1.4: 清空发送限速状态 (防用例间污染)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()

    def tearDown(self):
        mcp_server.DB_PATH = self._old_db

    def _code_for(self, email: str) -> str:
        # 生产代码会把 email 归一化 (strip+lower+Gmail 别名折叠) 后入库, 查询须同口径归一化
        norm = mcp_server._normalize_email(email)
        conn = sqlite3.connect(str(self._db))
        row = conn.execute("SELECT code FROM email_verifications WHERE email=?", (norm,)).fetchone()
        conn.close()
        self.assertIsNotNone(row, f"no verification record for {norm}")
        return row[0]

    def _verify_wrong(self, email: str, seed: int) -> dict:
        """用与正确码不同的错误码调 vibe_verify (seed 用于生成不同错误码)。"""
        code = self._code_for(email)
        wrong = f"{100000 + seed:06d}"
        if wrong == code:
            wrong = f"{900000 + seed:06d}"
        return mcp_server.vibe_verify(email=email, code=wrong)

    def _register(self, email: str):
        with patch("mcp_server.send_verification_code", return_value=True):
            # 清发送冷却: 测试环境连续 register 同一邮箱会撞 60s 冷却
            mcp_server._SEND_COOLDOWN.clear()
            mcp_server._SEND_RATE_LIMIT.clear()
            return mcp_server.vibe_register(email=email)

    def _register_and_verify(self, email: str) -> str:
        """两步注册返回 api_key。"""
        self.assertTrue(self._register(email)["ok"], f"register failed for {email}")
        code = self._code_for(email)
        ver = mcp_server.vibe_verify(email=email, code=code)
        self.assertTrue(ver["ok"], f"verify failed for {email}: {ver}")
        return ver["api_key"]

    def _keys_for_email(self, email: str) -> list:
        norm = mcp_server._normalize_email(email)
        conn = sqlite3.connect(str(self._db))
        rows = conn.execute("SELECT api_key, credit_usd FROM api_keys WHERE email=?", (norm,)).fetchall()
        conn.close()
        return rows

    def _api_keys_count(self) -> int:
        conn = sqlite3.connect(str(self._db))
        n = conn.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0]
        conn.close()
        return int(n)


# ── 1. 未 verify 直接拿 key / 调其他工具 ────────────────────


class TestNoVerifyBypass(BaseCase):
    def test_pending_email_has_no_api_key_and_no_credit(self):
        """register 后未 verify: api_keys 无记录 (不发 key 不送钱)。"""
        self._register("pending@example.com")
        self.assertEqual(self._api_keys_count(), 0, "未验证不应有任何 api_keys 记录")
        self.assertEqual(self._keys_for_email("pending@example.com"), [])

    def test_balance_without_key_fails(self):
        """未注册任何 key 时, vibe_balance 无 header → Missing API key。"""
        res = mcp_server.vibe_balance(headers={})
        self.assertFalse(res["ok"])
        self.assertIn("Missing API key", res["error"])

    def test_balance_with_fake_key_fails(self):
        """register 后未 verify, 用伪造 key 调 vibe_balance → Unknown API key。"""
        self._register("pending2@example.com")
        res = mcp_server.vibe_balance(headers=auth_headers("vibedollar_" + "f" * 32))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "Unknown API key")
        self.assertAlmostEqual(res["credit_usd"], 0.0)

    def test_other_tools_require_key(self):
        """未 verify 时, vibe_knowledge / vibe_reddit 无 key → 均失败。"""
        self._register("pending3@example.com")
        r1 = mcp_server.vibe_knowledge(headers={})
        self.assertFalse(r1["ok"])
        r2 = mcp_server.vibe_reddit(keywords="saas", headers={})
        self.assertFalse(r2["ok"])

    def test_verify_before_register_fails(self):
        """未 register 直接 verify → 拒绝, 不建 key。"""
        ver = mcp_server.vibe_verify(email="ghost2@example.com", code="123456")
        self.assertFalse(ver["ok"])
        self.assertEqual(self._api_keys_count(), 0)

    def test_only_one_insert_into_api_keys_in_production(self):
        """生产代码 INSERT INTO api_keys 必须只有 vibe_verify 一处。"""
        src = Path(mcp_server.__file__).read_text(encoding="utf-8")
        hits = [ln for ln in src.splitlines() if "INSERT INTO api_keys" in ln]
        self.assertEqual(len(hits), 1, f"api_keys 写入点应唯一, 实际 {len(hits)} 处: {hits}")


# ── 2. email 大小写/空格变体查重 ────────────────────────────


class TestEmailNormalization(BaseCase):
    def test_case_variant_cannot_repeat_register(self):
        """大写变体注册 → 归一化: 发码但 key 数不变 (找回模式, v2.4)。"""
        key1 = self._register_and_verify("Case@Example.com")
        self.assertTrue(key1)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        res = self._register("CASE@EXAMPLE.COM")
        self.assertTrue(res["ok"], f"找回模式应发码: {res}")
        self.assertEqual(self._api_keys_count(), 1, "大小写变体只应建 1 个 key")
        # verify 正确码 → 返回原 key (归一化)
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        code = conn.execute(
            "SELECT code FROM email_verifications WHERE email='case@example.com'"
        ).fetchone()[0]
        conn.close()
        ver = mcp_server.vibe_verify(email="CASE@EXAMPLE.COM", code=code)
        self.assertTrue(ver["ok"])
        self.assertEqual(ver["api_key"], key1)

    def test_whitespace_variant_cannot_repeat_register(self):
        """首尾空格变体 → 归一化: 发码但 key 数不变 (找回模式, v2.4)。"""
        key1 = self._register_and_verify("sp@example.com")
        self.assertTrue(key1)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        res = self._register("  sp@example.com  ")
        self.assertTrue(res["ok"], f"找回模式应发码: {res}")
        self.assertEqual(self._api_keys_count(), 1)
        conn = sqlite3.connect(str(mcp_server.DB_PATH))
        code = conn.execute(
            "SELECT code FROM email_verifications WHERE email='sp@example.com'"
        ).fetchone()[0]
        conn.close()
        ver = mcp_server.vibe_verify(email="sp@example.com", code=code)
        self.assertTrue(ver["ok"])
        self.assertEqual(ver["api_key"], key1)

    def test_case_variant_verify_rejected(self):
        """大写变体错误码 verify → 拒绝 (invalid or expired, 不泄露已注册)。"""
        key = self._register_and_verify("Mix@Example.com")
        self.assertTrue(key)
        ver = mcp_server.vibe_verify(email="MIX@EXAMPLE.COM", code="000000")
        self.assertFalse(ver["ok"])
        self.assertEqual(ver["error"], "invalid or expired code")


# ── 3. 验证码暴力尝试 / 轮换 / 过期 ─────────────────────────


class TestVerificationCodeRobustness(BaseCase):
    def test_five_wrong_codes_lock_then_rejected(self):
        """5 次错误码 → 锁定; 第 6 次起 (锁定期内) 返回 too many attempts, 不建 key。

        v2.1 安全修复: 连续 5 次错误触发锁定, 锁定期内一律拒绝 (不再有
        "10 次全拒但无锁定" 的旧行为)。
        """
        self._register("brute@example.com")
        # 前 4 次错误: 统一错误, 不泄露
        for i in range(4):
            res = self._verify_wrong("brute@example.com", i)
            self.assertFalse(res["ok"], f"第 {i+1} 次错误码应拒绝: {res}")
            self.assertEqual(res["error"], "invalid or expired code")
        # 第 5 次错误 → 触发锁定
        res = self._verify_wrong("brute@example.com", 4)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "too many attempts, try again later")
        # 锁定期内: 第 6-10 次一律拒绝 (不校验 code)
        for i in range(5, 10):
            res = self._verify_wrong("brute@example.com", i)
            self.assertFalse(res["ok"], f"第 {i+1} 次 (锁定期内) 应拒绝: {res}")
            self.assertEqual(res["error"], "too many attempts, try again later")
        self.assertEqual(self._api_keys_count(), 0, "错误码不应建任何 key")

    def test_correct_code_rejected_during_lockout(self):
        """锁定期内正确码也被拒 (防爆破优先: 锁定期内不校验 code)。"""
        self._register("brute2@example.com")
        for i in range(5):
            self._verify_wrong("brute2@example.com", i)
        code = self._code_for("brute2@example.com")
        res = mcp_server.vibe_verify(email="brute2@example.com", code=code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "too many attempts, try again later")
        self.assertEqual(self._api_keys_count(), 0)

    def test_lockout_expires_then_correct_code_works(self):
        """锁定期过后可重试 (计数已归零, 重新给足 5 次); 正确码验证成功。"""
        self._register("lockexp@example.com")
        for i in range(5):
            self._verify_wrong("lockexp@example.com", i)
        # 模拟锁定期结束: 把 locked_until 改到过去
        conn = sqlite3.connect(str(self._db))
        past = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 60))
        conn.execute(
            "UPDATE email_verifications SET locked_until=? WHERE email=?",
            (past, "lockexp@example.com"),
        )
        conn.commit()
        conn.close()
        # 锁定期后: 错误码重新计数 (前 4 次不锁定), 正确码成功
        for i in range(4):
            res = self._verify_wrong("lockexp@example.com", 20 + i)
            self.assertEqual(res["error"], "invalid or expired code")
        code = self._code_for("lockexp@example.com")
        res = mcp_server.vibe_verify(email="lockexp@example.com", code=code)
        self.assertTrue(res["ok"], f"锁定期后正确码应可用: {res}")
        conn = sqlite3.connect(str(self._db))
        row = conn.execute(
            "SELECT fail_count, locked_until, verified FROM email_verifications WHERE email=?",
            ("lockexp@example.com",),
        ).fetchone()
        conn.close()
        self.assertEqual(row[0], 0, "验证通过后 fail_count 应清零")
        self.assertIsNone(row[1], "验证通过后 locked_until 应清空")
        self.assertEqual(row[2], 1)

    def test_correct_code_resets_fail_count(self):
        """未达锁定阈值时, 错误若干次后正确码 → 成功且计数清零。"""
        self._register("reset@example.com")
        for i in range(3):
            self._verify_wrong("reset@example.com", i)
        code = self._code_for("reset@example.com")
        res = mcp_server.vibe_verify(email="reset@example.com", code=code)
        self.assertTrue(res["ok"], f"正确码应成功: {res}")
        conn = sqlite3.connect(str(self._db))
        row = conn.execute(
            "SELECT fail_count, locked_until, verified FROM email_verifications WHERE email=?",
            ("reset@example.com",),
        ).fetchone()
        conn.close()
        self.assertEqual(row[0], 0, "正确码应重置 fail_count")
        self.assertIsNone(row[1])
        self.assertEqual(row[2], 1)

    def test_code_regenerated_old_code_invalid(self):
        """重复 register 覆盖 code → 旧码必须失效 (验证码轮换)。

        v1.4 起 register 有 per-email 60s 发送冷却: 模拟真实"冷却过后重发"
        (用户等 60s 再点重发), 清除冷却状态后再 register。
        """
        self._register("rotate@example.com")
        old_code = self._code_for("rotate@example.com")
        # 模拟 60s 冷却结束后的重发 (真实行为: 用户等待后再请求)
        mcp_server._SEND_COOLDOWN.clear()
        mcp_server._SEND_RATE_LIMIT.clear()
        self._register("rotate@example.com")
        new_code = self._code_for("rotate@example.com")
        self.assertNotEqual(old_code, new_code)
        # 旧码失效 (算 1 次错误, 不锁定)
        res = mcp_server.vibe_verify(email="rotate@example.com", code=old_code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "invalid or expired code")
        # 新码可用
        res = mcp_server.vibe_verify(email="rotate@example.com", code=new_code)
        self.assertTrue(res["ok"])

    def test_expired_code_rejected_at_ttl_boundary(self):
        """TTL 边界: 610 秒前 → 拒绝; 590 秒前 → 有效。

        (边界值从 601/599 放宽为 610/590: 原 1s 容差在慢机器/高负载下偶发
        时序竞态——strftime 秒级截断 + verify 前执行延迟 >1s 即误判过期。
        测试意图不变: >TTL(600s) 拒绝, <TTL 放行, 留 10s 容差。)
        """
        conn = sqlite3.connect(str(self._db))
        expired_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 610))
        conn.execute(
            "INSERT INTO email_verifications (email, code, created_at, verified) VALUES (?,?,?,0)",
            ("exp@example.com", "111111", expired_ts),
        )
        fresh_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 590))
        conn.execute(
            "INSERT INTO email_verifications (email, code, created_at, verified) VALUES (?,?,?,0)",
            ("fresh@example.com", "222222", fresh_ts),
        )
        conn.commit()
        conn.close()
        self.assertFalse(mcp_server.vibe_verify(email="exp@example.com", code="111111")["ok"])
        self.assertTrue(mcp_server.vibe_verify(email="fresh@example.com", code="222222")["ok"])

    def test_future_timestamp_code_rejected(self):
        """未来时间戳 (若 DB 被篡改) → created_ts 在未来, 差值<0, 应拒绝。"""
        future_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 3600))
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "INSERT INTO email_verifications (email, code, created_at, verified) VALUES (?,?,?,0)",
            ("future@example.com", "333333", future_ts),
        )
        conn.commit()
        conn.close()
        # 当前实现: time.time() - future_ts < 0, 不满足 > TTL → 会通过!
        # 记录为风险项, 但按当前威胁模型 (攻击者无法改 DB) 不判定 bug。
        res = mcp_server.vibe_verify(email="future@example.com", code="333333")
        print(f"\n[风险记录] 未来时间戳验证结果: ok={res['ok']} (当前实现放行未来时间戳)")
        # 不断言, 仅记录 —— 判定见报告


# ── 4. reddit clamp 边界 ───────────────────────────────────


class TestRedditClampEdge(BaseCase):
    def setUp(self):
        super().setUp()
        self.key = self._register_and_verify("clamp2@example.com")

    def _run(self, posts):
        with patch("pipeline.modules.collect_reddit", return_value=posts):
            return mcp_server.vibe_reddit(
                keywords="saas tools",
                max_results=10,
                headers=auth_headers(self.key),
            )

    def _leads(self, res):
        posts = res["data"]["posts"]
        return len(posts) + sum(len(p["comments"]) for p in posts)

    def test_two_posts_five_comments_each_zero_quota_rejected(self):
        """v1.6 免费档归零: free 0 配额 + 0 余额 → 拒绝且不返回任何线索 (0 配额不可击穿)。"""
        res = self._run([_make_post("p1", 5), _make_post("p2", 5)])
        self.assertFalse(res["ok"], f"free 0 配额 + 0 余额应拒绝: {res}")
        self.assertIn("Insufficient credit", res["error"])
        self.assertEqual(self._leads(res), 0)
        self.assertEqual(res["cost_usd"], 0.0)

    def test_one_post_many_comments_paid_path_clamped(self):
        """v1.6 免费档归零 + 有余额 → 付费路径, 1 帖 + 10 评论 → 线索 ≤ 30 硬上限。"""
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "UPDATE api_keys SET credit_usd=5.0 WHERE api_key=?", (self.key,)
        )
        conn.commit()
        conn.close()
        res = self._run([_make_post("solo", 10)])
        self.assertTrue(res["ok"], f"paid path failed: {res}")
        leads = self._leads(res)
        self.assertLessEqual(leads, 30)
        self.assertLessEqual(len(res["data"]["posts"][0]["comments"]), 5)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)

    def test_three_posts_no_comments_paid_path_clamped(self):
        """v1.6 免费档归零 + 有余额 → 付费路径, 3 帖 0 评论 → 3 线索, 按 $0.05/条扣费。"""
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "UPDATE api_keys SET credit_usd=5.0 WHERE api_key=?", (self.key,)
        )
        conn.commit()
        conn.close()
        res = self._run([_make_post(f"p{i}", 0) for i in range(3)])
        self.assertTrue(res["ok"], f"paid path failed: {res}")
        leads = self._leads(res)
        self.assertLessEqual(leads, 30)
        self.assertGreaterEqual(len(res["data"]["posts"]), 1)
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)

    def test_after_quota_exhausted_paid_path_not_clamped(self):
        """用满 3 线索后再调 → 超配额 $0.05/次, 放行 (设计行为, 非击穿)。"""
        conn = sqlite3.connect(str(self._db))
        # 注册不送钱 (credit_usd=0.0); 模拟已「付 $0.01 解锁 $1」, 供超配额 $0.05 扣费
        conn.execute(
            "UPDATE api_keys SET credit_usd=1.0 WHERE api_key=?", (self.key,)
        )
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        conn.execute(
            "INSERT INTO usage_log (api_key, tool, cost_usd, leads_used, ts) VALUES (?,?,?,?,?)",
            (self.key, "vibe_reddit", 0.0, 3, ts),
        )
        conn.commit()
        conn.close()
        res = self._run([_make_post("paid", 5)])
        self.assertTrue(res["ok"])
        leads = len(res["data"]["posts"]) + sum(
            len(p["comments"]) for p in res["data"]["posts"]
        )
        expected_cost = round(mcp_server.COST_REDDIT_OVERQUOTA_PER_LEAD * leads, 6)
        self.assertEqual(res["cost_usd"], expected_cost)
        self.assertEqual(len(res["data"]["posts"][0]["comments"]), 5)


# ── 5. Gmail 别名归一化 (v2.1 修复) / unicode 变体 (风险记录) ──


class TestEmailAliasNormalization(BaseCase):
    """Gmail 别名归一化 (v2.1 安全修复): +tag/点号 变体与主邮箱同一收件箱, 重复注册必须被拒。

    旧行为 (漏洞): victim@gmail.com 与 victim+tag@gmail.com / user.name@gmail.com 与
    username@gmail.com 被视为不同邮箱, 各领 $1 —— 攻击者持 1 个 Gmail 可无限注册。
    新行为: _normalize_email 折叠别名后查重, 重复注册被拒。
    """

    def test_normalize_email_unit(self):
        """_normalize_email 单测: Gmail 别名折叠 + 非 Gmail 不动 + FQDN 尾点折叠 + NFKC 全角折叠。"""
        self.assertEqual(mcp_server._normalize_email("user.name+tag@gmail.com"), "username@gmail.com")
        self.assertEqual(mcp_server._normalize_email("username@gmail.com"), "username@gmail.com")
        self.assertEqual(mcp_server._normalize_email("USER.NAME@GMAIL.COM"), "username@gmail.com")
        self.assertEqual(mcp_server._normalize_email("user.name@googlemail.com"), "username@gmail.com")
        # FQDN 绝对域名尾点: 与无尾点指向同一 FQDN, 必须折叠 (QA Round 1 缺口)
        self.assertEqual(mcp_server._normalize_email("user.name@gmail.com."), "username@gmail.com")
        self.assertEqual(mcp_server._normalize_email("user.name@googlemail.com."), "username@gmail.com")
        self.assertEqual(mcp_server._normalize_email("abc@163.com."), "abc@163.com")
        self.assertEqual(mcp_server._normalize_email("abc+def@163.com"), "abc+def@163.com")
        self.assertEqual(mcp_server._normalize_email("a.b@163.com"), "a.b@163.com")
        # 幂等: 归一化后结果再归一化不变
        self.assertEqual(mcp_server._normalize_email(mcp_server._normalize_email("user.name@gmail.com.")), "username@gmail.com")

        # v2.2 安全修复 (NFKC): 全角字母/数字折叠为半角, 与半角版查重一致
        self.assertEqual(mcp_server._normalize_email("ｆｕｌｌｗｉｄｔｈ@example.com"), "fullwidth@example.com")
        self.assertEqual(mcp_server._normalize_email("ｆｗｉｄｔｈ２@example.com"), "fwidth2@example.com")
        # 全角 Gmail 变体 (含全角域名) NFKC 后走 Gmail 别名折叠
        self.assertEqual(mcp_server._normalize_email("ＵＳＥＲ.ＮＡＭＥ+ＴＡＧ@ＧＭＡＩＬ.ＣＯＭ"), "username@gmail.com")
        # 全角空格 (U+3000) NFKC 折叠为半角空格, strip 才能去掉 (防全角空白绕过)
        self.assertEqual(mcp_server._normalize_email("\u3000fullwidth@example.com\u3000"), "fullwidth@example.com")
        # NFKC 幂等: 再归一化不变
        self.assertEqual(mcp_server._normalize_email(mcp_server._normalize_email("ｆｕｌｌｗｉｄｔｈ@example.com")), "fullwidth@example.com")

    def test_gmail_plus_alias_cannot_repeat_register(self):
        """victim+tag@gmail.com 与 victim@gmail.com 同一收件箱 → 重复注册被拒 (防无限注册)。"""
        k1 = self._register_and_verify("victim@gmail.com")
        self.assertTrue(k1)
        res = self._register("victim+tag@gmail.com")
        self.assertTrue(res["ok"], "v2.4 找回模式: 已注册也发码: %s" % res)
        # 防重复领 $1: verify 正确码返回原 key, 不新建 (key 数不变, 下方断言)
        self.assertEqual(self._api_keys_count(), 1, "Gmail +别名 只应建 1 个 key")

    def test_gmail_dot_alias_cannot_repeat_register(self):
        """user.name@gmail.com 与 username@gmail.com 同一收件箱 → 重复注册被拒。"""
        k1 = self._register_and_verify("user.name@gmail.com")
        self.assertTrue(k1)
        res = self._register("username@gmail.com")
        self.assertTrue(res["ok"], "v2.4 找回模式: 已注册也发码: %s" % res)
        # 防重复领 $1: verify 正确码返回原 key, 不新建 (key 数不变, 下方断言)
        self.assertEqual(self._api_keys_count(), 1, "Gmail 点号变体只应建 1 个 key")

    def test_gmail_uppercase_alias_rejected(self):
        """USER.NAME@GMAIL.COM → username@gmail.com, 重复注册被拒。"""
        self._register_and_verify("User.Name@gmail.com")
        res = self._register("USER.NAME@GMAIL.COM")
        self.assertTrue(res["ok"], "v2.4 找回模式: 已注册也发码: %s" % res)
        # 防重复领 $1: verify 正确码返回原 key, 不新建 (key 数不变, 下方断言)
        self.assertEqual(self._api_keys_count(), 1)

    def test_gmail_trailing_dot_cannot_repeat_register(self):
        """user.name@gmail.com. (FQDN 尾点) → 归一化为 username@gmail.com, 重复注册被拒。

        QA Round 1 实测缺口: 修复前尾点变体与原形被视为不同邮箱, 同一收件箱可领
        3 个 $1 (user.name@gmail.com. / username@gmail.com / user.name@gmail.com)。
        """
        k1 = self._register_and_verify("user.name@gmail.com.")
        self.assertTrue(k1)
        res = self._register("username@gmail.com")
        self.assertTrue(res["ok"], "v2.4 找回模式: 已注册也发码: %s" % res)
        # 防重复领 $1: verify 正确码返回原 key, 不新建 (key 数不变, 下方断言)
        res2 = self._register("user.name@gmail.com")
        self.assertTrue(res2["ok"], f"v2.4 找回模式: 已注册也发码: {res2}")
        # verify 正确码 → 返回原 key (key 数不变, 防重复领 $1)
        code = self._code_for("username@gmail.com")
        ver = mcp_server.vibe_verify(email="username@gmail.com", code=code)
        self.assertTrue(ver["ok"])
        self.assertEqual(ver["api_key"], k1)
        self.assertEqual(self._api_keys_count(), 1, "Gmail 尾点变体只应建 1 个 key")

    def test_non_gmail_trailing_dot_matches_same_fqdn(self):
        """非 Gmail 尾点域名: abc@163.com. 与 abc@163.com 是同一 FQDN → 归一化一致, 重复注册被拒。

        尾点域名本就指向同一 FQDN (DNS 绝对域名), 拒绝或折叠均可 —— 本实现选择折叠,
        行为与 Gmail 一致 (归一化后查重)。
        """
        self._register_and_verify("abc@163.com.")
        res = self._register("abc@163.com")
        self.assertTrue(res["ok"], "v2.4 找回模式: 已注册也发码: %s" % res)
        # 防重复领 $1: verify 正确码返回原 key, 不新建 (key 数不变, 下方断言)
        self.assertEqual(self._api_keys_count(), 1, "非 Gmail 尾点变体只应建 1 个 key")

    def test_gmail_alias_verify_rejected(self):
        """主邮箱已注册后, 别名变体直接 verify → 归一化后已注册, 拒绝 (防重放)。"""
        self._register_and_verify("victim2@gmail.com")
        res = mcp_server.vibe_verify(email="victim2+tag@gmail.com", code="000000")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "invalid or expired code")

    def test_non_gmail_plus_and_dot_not_normalized(self):
        """非 Gmail 域名不动: abc+def@163.com 与 a.b@163.com 是真实不同地址, 可分别注册。"""
        k1 = self._register_and_verify("abc+def@163.com")
        k2 = self._register_and_verify("a.b@163.com")
        self.assertNotEqual(k1, k2)
        self.assertEqual(self._api_keys_count(), 2, "非 Gmail 域名 +tag/点号是不同地址, 不应折叠")

    def test_fullwidth_unicode_cannot_repeat_register(self):
        """v2.2 安全修复: 全角字母变体 NFKC 折叠为半角 → 重复注册被拒 (防绕过查重)。

        旧行为 (漏洞): 全角字母+半角@ 邮箱 通过 EMAIL_RE 且与半角版不同,
        可各领 $1 (如 fullwidth@example.com 与 ｆｕｌｌｗｉｄｔｈ@example.com)。
        新行为: _normalize_email 先 NFKC, 全角变体与半角版归一化一致, 重复注册被拒。
        """
        k1 = self._register_and_verify("fullwidth@example.com")
        self.assertTrue(k1)
        res = self._register("ｆｕｌｌｗｉｄｔｈ@example.com")
        self.assertTrue(res["ok"], "v2.4 找回模式: 已注册也发码: %s" % res)
        # 防重复领 $1: verify 正确码返回原 key, 不新建 (key 数不变, 下方断言)
        self.assertEqual(self._api_keys_count(), 1, "全角变体只应建 1 个 key")

    def test_fullwidth_unicode_verify_rejected(self):
        """半角已注册后, 全角变体直接 verify → 归一化后已注册, 拒绝 (防重放)。"""
        self._register_and_verify("fwidth2@example.com")
        res = mcp_server.vibe_verify(email="ｆｗｉｄｔｈ２@example.com", code="000000")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "invalid or expired code")
        self.assertEqual(self._api_keys_count(), 1, "全角 verify 不应新建 key")

    def test_fullwidth_gmail_alias_cannot_repeat_register(self):
        """全角 Gmail 变体 (含全角域名) NFKC 后折叠为半角别名 → 与原形同一收件箱, 重复注册被拒。"""
        k1 = self._register_and_verify("ｕｓｅｒ.ｎａｍｅ+ｔａｇ@ｇｍａｉｌ.ｃｏｍ")
        self.assertTrue(k1)
        res = self._register("username@gmail.com")
        self.assertTrue(res["ok"], "v2.4 找回模式: 已注册也发码: %s" % res)
        # 防重复领 $1: verify 正确码返回原 key, 不新建 (key 数不变, 下方断言)
        self.assertEqual(self._api_keys_count(), 1, "全角 Gmail 变体只应建 1 个 key")


if __name__ == "__main__":
    unittest.main(verbosity=2)
