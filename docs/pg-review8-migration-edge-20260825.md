# PG 生产期 Review 8 — 确认报告（2026-08-25 20:25）

> 范围: 迁移 SKIP_TABLES 语义 / V2 遗留线程 / 边界一致性
> 结论预览: 无新🔴 — T1 确认无影响 (recover 查 api_keys) — T2 标注接受

---

## 一、确认结果

### T1 🟡 verification_codes 跳过迁移 — 【无影响】（关键确认）
```
确认: vibe_recover_key 查询逻辑:
  SELECT 1 FROM api_keys WHERE email=? AND status='active'  ← 查 api_keys (已迁 PG ✅)
  通过后 INSERT verification_codes (发送时新建 — PG 代码建表 ✅)
→ 老用户找回 key: api_keys PG 有记录 → 通过 → 新验证码插入 PG →
  验证 (查 verification_codes — 刚插入的 PG 记录) → 找回成功 ✅
verification_codes 是"发送时新建"语义 (每次 register/recover 都
  INSERT/UPDATE — 10 分钟 TTL 一次性) — 历史数据无关 (旧的反正过期)
→ 跳过迁移完全合理 — 老用户找回不受影响 ✅
```

### T2 🟡 run_log 跳过迁移 — 接受（标注）
```
确认: run_log 结构 PG 代码建 (run_log.py L38 db_conn) ✅
  但历史事件未迁 — 迁移前 30 天心跳/错误在 SQLite
影响: 巡检回看历史 (排障依据) 缺迁移前段 — 可接受
  (事件日志非核心 + 保留策略 7/30 天本就清理 — 标注即可)
```

### V2 遗留线程 — O2 已防 ✅
```
sub_backend start_backend 仅 V3_SWITCH=0 显式触发 (O2 反转默认安全)
未设/1 不启动 — 风险低 (仅显式回滚才跑 V2 线程)
```

## 二、✅ 无问题确认
```
- verification_codes/run_log 表结构 PG 代码自动建 ✅
- mailer 无 DB 依赖 ✅ | 时区全 time.strftime 本地一致 ✅
- 迁移 SKIP_TABLES 语义明确 (不迁历史 + 结构代码建) ✅
- 前 7 轮修复全部保持 ✅
```

## 三、结论
```
第八轮无新🔴 无修复必要:
  T1 确认无影响 (recover 查 api_keys 已迁 — 验证码临时新建语义)
  T2 接受 (事件日志历史丢失 — 非核心) | V2 线程 O2 已防
```

*状态: 确认报告 (2026-08-25 20:25) | 无需修复 — 八轮 Review 全部闭环*
