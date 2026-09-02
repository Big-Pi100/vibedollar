# 退信解析闭环设计（审计 2.3 — 邮箱可达性闭环）— 2026-09-02

> **用户定调**：退信解析闭环（fetch_inbound 识别 bounce → 标记 + 停止触达）。

## 一、现状与问题（链路 4 问前置）

```
输入: hello@vibedollar.net 转发邮箱 (QQ IMAP) 的退信 (bounce)
现状: fetch_inbound 拉取全部邮件入 inbound_mail (PG) — 退信也在其中 —
     但 followup_sender (subject 含 Re:) / objection_kb_builder (Re:) /
     ops_server inbound 队列 (噪声过滤) 都只看人工回复 — 退信无消费方:
     ① 不发地址不标记 → 后续草稿可能再发同一不可达地址 (配额浪费)
     ② sent 邮件收到退信 → 状态仍是 sent — 跟进链可能继续 (无效)
     ③ 无退信统计 — 域名信誉/地址质量不可见 (养号监控缺环)
输出/谁消费: 应 → emails 标 closed (停触达) + decisions 留痕 +
            mkt_check 17 号退信统计告警
```

## 二、方案

```
fetch_inbound (5min cron — 已有) 加退信识别:
  ① 识别: sender (mailer-daemon/postmaster/MAILER-DAEMON) 或 subject
     (Undeliverable/Delivery Status/Mail Delivery Failed/退信/Returned)
     或 body 含 Final-Recipient/Diagnostic-Code (RFC 3464 DSN 特征)
  ② 提取被退地址: body "Final-Recipient: rfc822; xxx@yyy" 优先 →
     X-Failed-Recipients 头 → To 头 (多地址拆分)
  ③ 落库: inbound_mail 加列 is_bounce + bounce_for (幂等迁移 — 仅新邮件
     标记 — 旧库不动)
  ④ 闭环: 新入库的退信 → marketing.db emails (to_addr=bounce_for AND
     status IN ('sent','approved')) → 标 closed + decision_log 记退信 →
     insert_decision ("退信", email, "fetch_inbound", "bounce", DSN)
     → stop_contact? 不 (退订合规 ≠ 地址失效 — 分开) — 只标 emails closed
  ⑤ 统计: mkt_check 17 号 — 24h is_bounce 数 → 告警 (🟡 ≥1 — 域名信誉)
```

## 三、表结构

```sql
-- PG inbound_mail (幂等加列)
ALTER TABLE inbound_mail ADD COLUMN IF NOT EXISTS is_bounce INTEGER DEFAULT 0;
ALTER TABLE inbound_mail ADD COLUMN IF NOT EXISTS bounce_for TEXT DEFAULT '';
-- marketing.db emails 不动 (复用 status=closed + decision_log)
```

## 四、幂等与容错

- inbound_mail.uid unique — 同封退信只入库一次 → 闭环动作只对新 uid 执行
- emails 标 closed 幂等 (UPDATE ... WHERE status IN sent/approved) — 重跑安全
- 提取失败 (无 Final-Recipient) → is_bounce=1 + bounce_for='' — 只统计不标
  emails (宁缺勿猜 — 不误标地址)

## 五、验收

- 退信入库 is_bounce=1 (sender/subject/DSN 任一路径命中)
- 被退地址对应 emails (sent/approved) → closed — 不再重发/跟进
- decisions 有 "退信" 记录 (含 DSN 诊断码)
- mkt_check 17 号显示 24h 退信数 (≥1 🟡 告警)
