"""QA Round 1 独立补测 — vibedollar 防薅羊毛修复绕过路径验证 (严过关, 独立于工程师测试)。

Run: python scripts/qa_round1_bypass_check.py   (或 pytest scripts/qa_round1_bypass_check.py)

覆盖 (独立视角, 不依赖 test_mcp_security.py / test_qa_independent_security.py 的断言):
1. _normalize_email 单元边界: 大写/混合域名/googlemail 统一/多连续点/+tag only/
   空 tag/多个 +/空 email/无 @/幂等/非 Gmail 不动
2. Gmail 绕过路径集成: USER.NAME+TAG@GMAIL.COM、u.ser.name@googlemail.com、
   us..er.name@gmail.com、a+@gmail.com → 归一化后与原形重复注册被拒
3. 非 Gmail 不误伤: a.b+c@163.com vs ab+c@163.com 可分别注册 (真实不同地址)
4. 锁定逻辑: 5 错→锁; 锁定期内正确码也被拒; 锁定期过可重试; 正确码重置计数
5. 限速: 60s 内第 11 次被限 (单元 + 集成, 集成用预填充区分锁定/限速)
6. 表迁移: 老库无 fail_count/locked_until 列 → _init_db 自动补列且幂等;
   迁移后老记录 (NULL fail_count) 正常走 COALESCE
7. 观察项 (不断言, 记录行为): register 会重置锁定; 未来时间戳放行

注意: 每个用例独立临时 DB + 清理全局 _VERIFY_RATE_LIMIT, 避免限速计数污染。
"""

import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import mcp_server


class BaseCase(unittest.TestCase):
    """隔离 DB + 清理全局限速计数。"""

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="qa_r1_bypass_")
        self._db = Path(tmp) / "qa_r1_bypass.db"
        self._old_db = mcp_server.DB_PATH
        mcp_server.DB_PATH = self._db
        mcp_server._VERIFY_RATE_LIMIT.clear()  # 限速为内存全局, 必须每用例清空
        mcp_server._init_db()

    def tearDown(self):
        mcp_server.DB_PATH = self._old_db
        mcp_server._VERIFY_RATE_LIMIT.clear()

    def _register(self, email: str) -> dict:
        with patch("mcp_server.send_verification_code", return_value=True):
            return mcp_server.vibe_register(email=email)

    def _register_and_verify(self, email: str) -> str:
        res = self._register(email)
        self.assertTrue(res["ok"], f"register failed for {email}: {res}")
        code = self._code_for(email)
        ver = mcp_server.vibe_verify(email=email, code=code)
        self.assertTrue(ver["ok"], f"verify failed for {email}: {ver}")
        return ver["api_key"]

    def _code_for(self, email: str) -> str:
        norm = mcp_server._normalize_email(email)
        conn = sqlite3.connect(str(self._db))
        row = conn.execute("SELECT code FROM email_verifications WHERE email=?", (norm,)).fetchone()
        conn.close()
        self.assertIsNotNone(row, f"no verification record for {norm}")
        return row[0]

    def _verify_wrong(self, email: str, seed: int) -> dict:
        code = self._code_for(email)
        wrong = f"{100000 + seed:06d}"
        if wrong == code:
            wrong = f"{900000 + seed:06d}"
        return mcp_server.vibe_verify(email=email, code=wrong)

    def _api_keys_count(self) -> int:
        conn = sqlite3.connect(str(self._db))
        n = conn.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0]
        conn.close()
        return int(n)

    def _row(self, email: str) -> tuple:
        norm = mcp_server._normalize_email(email)
        conn = sqlite3.connect(str(self._db))
        row = conn.execute(
            "SELECT code, verified, COALESCE(fail_count,0), locked_until FROM email_verifications WHERE email=?",
            (norm,),
        ).fetchone()
        conn.close()
        self.assertIsNotNone(row, f"no row for {norm}")
        return row


# ── 1. _normalize_email 单元边界 ─────────────────────────────


class TestNormalizeUnit(unittest.TestCase):
    def test_upper_plus_alias(self):
        self.assertEqual(mcp_server._normalize_email("USER.NAME+TAG@GMAIL.COM"), "username@gmail.com")

    def test_mixed_case_domain(self):
        self.assertEqual(mcp_server._normalize_email("User.Name@Gmail.Com"), "username@gmail.com")

    def test_googlemail_unified(self):
        self.assertEqual(mcp_server._normalize_email("u.ser.name@googlemail.com"), "username@gmail.com")
        self.assertEqual(mcp_server._normalize_email("USER@GOOGLEMAIL.COM"), "user@gmail.com")

    def test_googlemail_plus_dot(self):
        self.assertEqual(mcp_server._normalize_email("user.name+TAG@googlemail.com"), "username@gmail.com")

    def test_consecutive_dots(self):
        self.assertEqual(mcp_server._normalize_email("us..er.name@gmail.com"), "username@gmail.com")

    def test_multiple_plus(self):
        self.assertEqual(mcp_server._normalize_email("user+tag1+tag2@gmail.com"), "user@gmail.com")

    def test_plus_empty_tag(self):
        # a+@gmail.com: +tag 为空, 折叠为 a@gmail.com (与主邮箱同收件箱判定)
        self.assertEqual(mcp_server._normalize_email("a+@gmail.com"), "a@gmail.com")

    def test_plus_only_local_empty(self):
        # +tag@gmail.com: local 全为 tag, 折叠后 local 为空 → @gmail.com (无效邮箱)
        self.assertEqual(mcp_server._normalize_email("+tag@gmail.com"), "@gmail.com")

    def test_non_gmail_untouched(self):
        self.assertEqual(mcp_server._normalize_email("a.b+c@163.com"), "a.b+c@163.com")
        self.assertEqual(mcp_server._normalize_email("A.B+C@163.COM"), "a.b+c@163.com")  # 非 gmail 仅 lower

    def test_empty_email(self):
        self.assertEqual(mcp_server._normalize_email(""), "")
        self.assertEqual(mcp_server._normalize_email(None), "")
        self.assertEqual(mcp_server._normalize_email("   "), "")

    def test_no_at(self):
        self.assertEqual(mcp_server._normalize_email("not-an-email"), "not-an-email")

    def test_idempotent(self):
        once = mcp_server._normalize_email("User.Name+Tag@GMAIL.com")
        self.assertEqual(mcp_server._normalize_email(once), once)


# ── 2. Gmail 绕过路径集成 (重复注册被拒) ─────────────────────


class TestGmailBypassIntegrated(BaseCase):
    def test_upper_plus_alias_rejected_after_original(self):
        """username@gmail.com 已注册 → USER.NAME+TAG@GMAIL.COM (归一化 username@gmail.com) 必须被拒。"""
        self._register_and_verify("username@gmail.com")
        res = self._register("USER.NAME+TAG@GMAIL.COM")
        self.assertFalse(res["ok"], f"大写+tag 别名应被查重拒绝: {res}")
        self.assertEqual(res["error"], "email already registered")
        self.assertEqual(self._api_keys_count(), 1)

    def test_googlemail_variant_rejected(self):
        """username@gmail.com 已注册 → u.ser.name@googlemail.com 必须被拒。"""
        self._register_and_verify("username@gmail.com")
        res = self._register("u.ser.name@googlemail.com")
        self.assertFalse(res["ok"], f"googlemail 点号变体应被拒: {res}")
        self.assertEqual(self._api_keys_count(), 1)

    def test_consecutive_dots_rejected(self):
        """username@gmail.com 已注册 → us..er.name@gmail.com 必须被拒。"""
        self._register_and_verify("username@gmail.com")
        res = self._register("us..er.name@gmail.com")
        self.assertFalse(res["ok"], f"连续点号变体应被拒: {res}")
        self.assertEqual(self._api_keys_count(), 1)

    def test_plus_empty_tag_rejected(self):
        """a@gmail.com 已注册 → a+@gmail.com (空 tag) 必须被拒。"""
        self._register_and_verify("a@gmail.com")
        res = self._register("a+@gmail.com")
        self.assertFalse(res["ok"], f"空 tag 变体应被拒: {res}")
        self.assertEqual(self._api_keys_count(), 1)

    def test_plus_only_local_invalid(self):
        """+tag@gmail.com 归一化后 local 为空 → 无法过 EMAIL_RE, 注册拒绝。"""
        res = self._register("+tag@gmail.com")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "Invalid email")

    def test_alias_registered_first_then_original_rejected(self):
        """反向: 先注册别名 user.name@gmail.com (归一化 username@gmail.com) →
        username@gmail.com 再注册被拒。"""
        self._register_and_verify("user.name@gmail.com")
        res = self._register("username@gmail.com")
        self.assertFalse(res["ok"], f"原形应被拒 (别名已注册): {res}")
        self.assertEqual(res["error"], "email already registered")
        self.assertEqual(self._api_keys_count(), 1)

    def test_alias_verify_after_original_registered(self):
        """主邮箱已注册后, 别名直接 verify → 归一化后已注册, 拒绝 (防重放送钱)。"""
        self._register_and_verify("victim2@gmail.com")
        res = mcp_server.vibe_verify(email="VICTIM2+ALIAS@GMAIL.COM", code="000000")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "email already registered")
        self.assertEqual(self._api_keys_count(), 1)


# ── 3. 非 Gmail 不误伤 ──────────────────────────────────────


class TestNonGmailNotHarmed(BaseCase):
    def test_163_plus_and_dot_separate(self):
        """a.b+c@163.com 与 ab+c@163.com 是真实不同地址 → 可分别注册。"""
        k1 = self._register_and_verify("a.b+c@163.com")
        k2 = self._register_and_verify("ab+c@163.com")
        self.assertNotEqual(k1, k2)
        self.assertEqual(self._api_keys_count(), 2, "非 Gmail 域名 +tag/点号不应折叠")

    def test_163_case_variant_still_dedup(self):
        """非 Gmail 也做 strip+lower: A.B+C@163.COM 与 a.b+c@163.com 大小写变体仍查重。"""
        self._register_and_verify("a.b+c@163.com")
        res = self._register("A.B+C@163.COM")
        self.assertFalse(res["ok"], f"大小写变体仍应查重 (非 Gmail 仅 lower): {res}")
        self.assertEqual(self._api_keys_count(), 1)


# ── 4. 锁定逻辑 ─────────────────────────────────────────────


class TestLockout(BaseCase):
    def test_five_wrong_codes_lock(self):
        """5 次错误码 → 第 5 次触发锁定; DB locked_until 非空, fail_count 归零。"""
        self._register("lock1@example.com")
        for i in range(4):
            res = self._verify_wrong("lock1@example.com", i)
            self.assertEqual(res["error"], "invalid or expired code", f"第 {i+1} 次错误应 invalid")
        res = self._verify_wrong("lock1@example.com", 4)
        self.assertEqual(res["error"], "too many attempts, try again later", "第 5 次错误应触发锁定")
        _code, _v, fail_count, locked_until = self._row("lock1@example.com")
        self.assertIsNotNone(locked_until, "锁定后 locked_until 应非空")
        self.assertEqual(fail_count, 0, "锁定后 fail_count 应归零 (锁定期内不再累计)")
        self.assertEqual(self._api_keys_count(), 0)

    def test_correct_code_rejected_during_lockout(self):
        """锁定期内正确码也被拒 (不校验 code, 防爆破优先)。"""
        self._register("lock2@example.com")
        for i in range(5):
            self._verify_wrong("lock2@example.com", i)
        code = self._code_for("lock2@example.com")
        res = mcp_server.vibe_verify(email="lock2@example.com", code=code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "too many attempts, try again later")
        self.assertEqual(self._api_keys_count(), 0)

    def test_lockout_expiry_clears_and_retry(self):
        """锁定期过后: 错误码重新计数 (前 4 次不锁), 正确码成功, 计数归零。"""
        self._register("lock3@example.com")
        for i in range(5):
            self._verify_wrong("lock3@example.com", i)
        # 模拟锁定期结束: locked_until 改到过去
        conn = sqlite3.connect(str(self._db))
        past = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 60))
        conn.execute("UPDATE email_verifications SET locked_until=? WHERE email=?",
                     (past, "lock3@example.com"))
        conn.commit()
        conn.close()
        # 锁定期后: 4 次错误码不触发锁定 (计数从 0 重新计)
        for i in range(4):
            res = self._verify_wrong("lock3@example.com", 20 + i)
            self.assertEqual(res["error"], "invalid or expired code", f"锁定期后第 {i+1} 次错误应 invalid")
        code = self._code_for("lock3@example.com")
        res = mcp_server.vibe_verify(email="lock3@example.com", code=code)
        self.assertTrue(res["ok"], f"锁定期后正确码应可用: {res}")
        _code, verified, fail_count, locked_until = self._row("lock3@example.com")
        self.assertEqual(fail_count, 0)
        self.assertIsNone(locked_until)
        self.assertEqual(verified, 1)
        self.assertEqual(self._api_keys_count(), 1)

    def test_correct_code_resets_fail_count(self):
        """未达阈值时错误 3 次 → 正确码成功且 fail_count 归零。"""
        self._register("lock4@example.com")
        for i in range(3):
            self._verify_wrong("lock4@example.com", i)
        code = self._code_for("lock4@example.com")
        res = mcp_server.vibe_verify(email="lock4@example.com", code=code)
        self.assertTrue(res["ok"], f"正确码应成功: {res}")
        _code, _v, fail_count, locked_until = self._row("lock4@example.com")
        self.assertEqual(fail_count, 0)
        self.assertIsNone(locked_until)


# ── 5. 限速 (60s / 10 次) ───────────────────────────────────


class TestRateLimit(BaseCase):
    def test_unit_11th_rejected(self):
        """_verify_rate_allowed: 同一 email 前 10 次放行, 第 11 次拒绝。"""
        email = "rl_unit@example.com"
        for i in range(10):
            self.assertTrue(mcp_server._verify_rate_allowed(email), f"第 {i+1} 次应放行")
        self.assertFalse(mcp_server._verify_rate_allowed(email), "第 11 次应被限速")

    def test_integrated_11th_verify_rejected(self):
        """集成: 预填充 10 条限速计数 → 第 1 次 vibe_verify 即被限速拒绝,
        fail_count 仍 0 (证明是限速生效, 不是锁定)。"""
        self._register("rl_int@example.com")
        # 预填充限速窗口 (模拟 60s 内已 10 次尝试)
        mcp_server._VERIFY_RATE_LIMIT["rl_int@example.com"] = [time.time()] * 10
        res = mcp_server.vibe_verify(email="rl_int@example.com", code="000000")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "too many attempts, try again later")
        _code, _v, fail_count, locked_until = self._row("rl_int@example.com")
        self.assertEqual(fail_count, 0, "限速拒绝不应累计 fail_count")
        self.assertIsNone(locked_until, "限速拒绝不应触发锁定")
        self.assertEqual(self._api_keys_count(), 0)

    def test_window_slides_after_60s(self):
        """窗口滑动: 预填充 10 条 61 秒前的时间戳 → 下一次放行 (旧记录被剪掉)。"""
        email = "rl_slide@example.com"
        old = time.time() - 61
        mcp_server._VERIFY_RATE_LIMIT[email] = [old] * 10
        self.assertTrue(mcp_server._verify_rate_allowed(email), "窗口外记录应被剪掉并放行")


# ── 6. 表迁移 (老库自动补列) ────────────────────────────────


class TestMigration(BaseCase):
    def _make_old_db(self):
        """手工构造老库: email_verifications 无 fail_count/locked_until 列。

        BaseCase.setUp 已调 _init_db 建了新表, 这里先 DROP 再重建老结构。
        """
        conn = sqlite3.connect(str(self._db))
        conn.execute("DROP TABLE IF EXISTS email_verifications")
        conn.execute("CREATE TABLE email_verifications (email TEXT PRIMARY KEY, code TEXT, created_at TEXT, verified INTEGER DEFAULT 0)")
        conn.execute(
            "INSERT INTO email_verifications (email, code, created_at, verified) VALUES (?,?,?,0)",
            ("old@example.com", "111111", time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
        conn.commit()
        conn.close()

    def test_init_db_adds_columns_idempotently(self):
        """老库无新列 → _init_db 自动补 fail_count/locked_until; 再调幂等不报错。"""
        self._make_old_db()
        mcp_server._init_db()  # 第一次: 补列
        conn = sqlite3.connect(str(self._db))
        cols = [r[1] for r in conn.execute("PRAGMA table_info(email_verifications)").fetchall()]
        conn.close()
        self.assertIn("fail_count", cols, "迁移后应有 fail_count 列")
        self.assertIn("locked_until", cols, "迁移后应有 locked_until 列")
        mcp_server._init_db()  # 第二次: 幂等 (列已存在, 不应 ALTER 报错)
        conn = sqlite3.connect(str(self._db))
        cols2 = [r[1] for r in conn.execute("PRAGMA table_info(email_verifications)").fetchall()]
        conn.close()
        self.assertEqual(cols, cols2)

    def test_migrated_row_old_record_verify_works(self):
        """迁移后老记录 fail_count=NULL → COALESCE 兜底: 4 次错误不锁, 第 5 次锁。"""
        self._make_old_db()
        mcp_server._init_db()
        # 老记录直接 verify (无需 register): 4 次错误 → invalid; 第 5 次 → 锁定
        for i in range(4):
            res = mcp_server.vibe_verify(email="old@example.com", code=f"{100000 + i:06d}")
            self.assertEqual(res["error"], "invalid or expired code", f"第 {i+1} 次错误应 invalid")
        res = mcp_server.vibe_verify(email="old@example.com", code="999999")
        self.assertEqual(res["error"], "too many attempts, try again later", "第 5 次错误应触发锁定")
        _code, _v, fail_count, locked_until = self._row("old@example.com")
        self.assertIsNotNone(locked_until)


# ── 7. 观察项 (不断言, 记录行为) ────────────────────────────


class TestObservations(BaseCase):
    def test_register_resets_lockout(self):
        """观察: vibe_register 会重置 fail_count/locked_until (解除锁定但换新码)。
        攻击者重复 register 可绕过 DB 锁定, 但换新码 + 限速 60s/10 次仍兜底。"""
        self._register("obs@example.com")
        for i in range(5):
            self._verify_wrong("obs@example.com", i)
        _code, _v, _fc, locked_until = self._row("obs@example.com")
        self.assertIsNotNone(locked_until, "前置: 应已锁定")
        # 重新 register → 锁定被重置 (同时 code 被换新)
        self._register("obs@example.com")
        _code2, _v2, fail_count, locked_until2 = self._row("obs@example.com")
        print(f"\n[观察] register 重置锁定: fail_count={fail_count}, locked_until={locked_until2}")
        self.assertEqual(fail_count, 0)
        self.assertIsNone(locked_until2)

    def test_future_timestamp_allowed(self):
        """观察: created_at 在未来 → time.time()-future < 0, 不 > TTL → 当前实现放行。
        按威胁模型 (攻击者无法改 DB) 不判 bug, 仅记录。"""
        future_ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 3600))
        conn = sqlite3.connect(str(self._db))
        conn.execute(
            "INSERT INTO email_verifications (email, code, created_at, verified) VALUES (?,?,?,0)",
            ("future@example.com", "333333", future_ts),
        )
        conn.commit()
        conn.close()
        res = mcp_server.vibe_verify(email="future@example.com", code="333333")
        print(f"\n[观察] 未来时间戳验证结果: ok={res['ok']} (当前实现放行未来时间戳)")

    def test_trailing_dot_domain_bypass(self):
        """观察 (真实缺口): 尾点域名变体 user.name@gmail.com. 未被归一化折叠。
        domain='gmail.com.' 不在 GMAIL_DOMAINS → 与 username@gmail.com 视为不同邮箱。
        EMAIL_RE 放行尾点域名。本地层面 register+verify 全流程可行 (唯一障碍是
        Gmail 对尾点地址的真实投递, 本地无法验证) —— 若 Gmail 接受尾点投递,
        攻击者持 1 个 Gmail 可用 [username@gmail.com, user.name@gmail.com.,
        user.name@googlemail.com.] 各领 $1, 绕过本次 Gmail 别名修复。
        建议: _normalize_email 对 domain 先 rstrip('.') 再比对, 或 EMAIL_RE 拒绝尾点域名。
        """
        # 全流程: 尾点变体 register → verify → 领 $1 (mock 发码, 本地链路验证)
        res = self._register("user.name@gmail.com.")
        print(f"\n[观察] 尾点变体 register: ok={res['ok']}, email={res.get('email')!r}, error={res.get('error')!r}")
        code = self._code_for("user.name@gmail.com.")
        ver = mcp_server.vibe_verify(email="user.name@gmail.com.", code=code)
        print(f"[观察] 尾点变体 verify: ok={ver['ok']}, credit={ver.get('credit_usd')}, error={ver.get('error')!r}")
        # 原形还能再注册?
        res2 = self._register("username@gmail.com")
        print(f"[观察] 尾点领 $1 后, username@gmail.com 再注册: ok={res2['ok']}, error={res2.get('error')!r}")
        res3 = self._register("user.name@gmail.com")
        print(f"[观察] 尾点领 $1 后, user.name@gmail.com 再注册: ok={res3['ok']}, error={res3.get('error')!r}")
        self.assertEqual(self._api_keys_count(), 1, "本地链路: 尾点变体已成功领 $1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
