# 会话交付报告 + 待办方案（2026-08-29 晚）

> 性质: 收尾报告——本会话已完成/已提交内容盘点 + 剩余待办（需用户执行代码/部署）
> 角色: 我只出报告与方案; 代码/部署由用户执行

---

## 一、本会话已提交的内容（git 可查）

### 1. 邮箱-订阅关联修复（email-sub-linkage-fix，6 步）
- 3a6618e / eec3e78: product_subs 加 domain 列 + 订阅时回填 + backfill 6 条
  可靠域名 + gen_emails_by_sub JOIN + 清洗（早期已完成，本次盘点确认）

### 2. W2 邮件模板（v1 → v4.4，10 次迭代）
- 62a7252 → d5c1e19: 需求报告 → 补能力/痛点/dogfooding → 长版报告载体 →
  短版证据开场（<100 词）→ 可核验证据（作者+标题+版块）→ 身份交代 →
  Netcore 补第 2 条可核验证据（u/Lucky-Biscotti-2555）+ email marketing 措辞
- **定稿**: Netcore 邮件 95 词（2 证据 + 身份句 + 软 CTA + slogan），
  见 docs/marketing/outreach-w2-draft-20260829.md

### 3. 冷邮件最佳实践研究（2 子代理 + 直接抓取）
- 5f67a30 / f3b95ab / 13f0de8: 研究笔记合并
  （docs/cold-email-best-practices-20260829.md——框架/篇幅/CTA/Reddit 信号边界）

### 4. Truebase 错配修复（case-url-extraction-fix）
- de394bb: 方案文档（源数据有官网 → 插件丢失 → 下游猜域名 → 错配）
- 3adb455: **①③ 已实施**
  - starterstory_provider: Visit 链接 → case.url（幂等，实测 truebase→truebase.io）
  - email_screen_cases: 基于案例库官网探测（不再猜域名）
  - backfill_case_url.py: 存量回填脚本（幂等/限速/不猜）
- d8a6ee1: **④ 发前同名校验**（outreach_mail.py `_domain_ok` + --self-test 7/7）
- faddea3: ⑤ Truebase 收件人调研（未找到 Wissam 邮箱）
- ef6b6ff: 调查报告（truebase-mismatch-investigation-20260829.md）
- fef3efd: **Truebase 移除 + 规则固化**（用户定调——官网拿不到邮箱直接过滤；
  email_screen 删 legacy-guess 猜域名路径）
- afc48a8: **index.yaml 结构 bug 修复**（顶层 {cases:[]} 迭代静默失败→校验绕过）
  + Netcore url 回填（netcorecloud.com, manual_backfill）+ W3 候选检查文档

### 5. 数据来源合规定调（更早）
- 3db57ba: terms/privacy/mcp-service-guide/邮件正文披露
  （被删帖≠无效——历史采集+私信/邮件可联系）

---

## 二、未提交/待清理

```
❌ scripts/_merge_backfilled_urls.py   (agent 临时——应删除)
❌ scripts/_vps_check_cases.py         (agent 临时——应删除)
❌ scripts/_vps_probe.sh               (agent 临时——应删除)
❌ scripts/_vps_probe2.sh              (agent 临时——应删除)
❌ scripts/_vps_spotcheck.sh           (agent 临时——应删除)
❌ data/health_probe_out.json          (探针残留——应删除)
```

---

## 三、剩余待办（需你执行——代码/部署/发送）

### ⚠️ 前提: VPS 访问当前不可用（本会话实证）
```
SSH 密钥在: C:\Users\Lenovo\.ssh\vibedollar_ed25519 ✅
SSH config 别名 vibedollar ✅
但 ssh vibedollar → Connection timed out（TCP 22 通, 握手挂起）
VPS web 8769 端口也超时
→ 疑似 fail2ban 封禁本机 IP 或 VPS 网络异常
   （docs/vibedollar-pay-t05-runbook.md 记录过: "境外 SSH 被 fail2ban
     封禁...约 19:00 自动解封; 解封后第一次连接前等 5 分钟; 单次会话少连"）
```

### 待办 A: Netcore 邮件发送（W2 首封——最高优先）
```
① 确认 VPS 可达（fail2ban 是否解封/网络恢复）
② 同步最新代码到 VPS: scripts/outreach_mail.py（含 ④ 同名校验 + --self-test）
   + knowledge/cases/netcore_cloud.yaml（url 已回填 netcorecloud.com）
   + knowledge/cases/index.yaml（若本地有结构修复——VPS 版需同步）
③ VPS 跑自检: python scripts/outreach_mail.py --self-test（应 7/7）
④ 发送: python scripts/outreach_mail.py "delight@netcorecloud.com" \
   "Ecommerce teams ask about email marketing" "<正文>" "Netcore"
   （第 4 参 product="Netcore" 触发同名校验——域 netcorecloud.com 一致）
⑤ 正文（95 词定稿）: 见 docs/marketing/outreach-w2-draft-20260829.md
   Email 2 段——逐行原样
⑥ 确认 outreach_log 落库（发送日志）
```

### 待办 B: VPS 全量回填（case-url ②）
```
① 部署 scripts/backfill_case_url.py 到 VPS（/opt/vibedollar/scripts/）
② VPS 跑: PYTHONIOENCODING=utf-8 python scripts/backfill_case_url.py
   （434 个空 url——预计回填 >300; 限速 1s/条 ≈ 7-8 分钟）
③ 合并回本地: 用 _merge_backfilled_urls.py（临时脚本——可删后重建）
   或手动: 本地 url 空 + VPS url 非空 → 写回
④ 验收: 本地 knowledge/cases 中 url 非空数 >300
```

### 待办 C: W3 候选判定（回填完成后）
```
① 回填后跑: python scripts/email_screen_cases.py
   → 7 候选（Gymdesk/Jennifer Maker/Live Tourney/Parseur/Puff Count/
     Kommodo/Marketing Max）按新规则重新判定（官网拿不到 → 过滤）
② 官网有邮箱的候选 → 订阅 → 积累候选 → 敲门砖模板（v4.4 骨架复用）
   （每封 2 条可核验帖证据——作者+标题+版块）
```

### 待办 D: 发前同名校验接入发送流程（④ 的完整化）
```
✅ outreach_mail.py 已支持 product 参数触发校验（已实现）
⏳ 若 W3 起邮件走自动化流程, 确认 product 参数从订阅记录正确传入
   （product 名 → 案例库 url → 邮箱域校验）
```

---

## 四、关键文件索引

| 文件 | 内容 |
|---|---|
| docs/marketing/outreach-w2-draft-20260829.md | W2 邮件定稿（Netcore）+ Truebase 移除记录 |
| docs/cold-email-best-practices-20260829.md | 冷邮件研究笔记 |
| docs/truebase-mismatch-investigation-20260829.md | 错配调查报告 |
| docs/case-url-extraction-fix-20260829.md | 方案文档（①③④已实施, ②待VPS）|
| docs/marketing/w3-candidates-check-20260829.md | W3 候选检查 |
| scripts/outreach_mail.py | ④ 同名校验（--self-test 7/7）|
| scripts/email_screen_cases.py | v2 官网探测（规则固化, 无猜域名）|
| scripts/backfill_case_url.py | 存量回填（VPS 跑）|
| case_sources/starterstory_provider.py | Visit 链接 → case.url |
