# 完整交付报告 + 待办清单（2026-08-29 深夜）

> 范围: 本轮会话全部工作（W2 邮件定稿 + Truebase 错配修复 + 数据底座加固）
> 状态: 代码/数据/文档全部已提交（工作树干净）; 剩余待办集中在"VPS 可达后执行"

---

## 一、本轮成果总览

### 1.1 W2 敲门砖邮件（v1 → v4.4 定稿）

```
✅ Netcore Cloud 邮件定稿（95 词——最终版）
   Subject: Ecommerce teams ask about email marketing
   结构: 证据开场(2 条可核验帖) → 身份交代 → 相关性 → 软 CTA + slogan
   证据: u/chetandabli + u/Lucky-Biscotti-2555（Arctic Shift 核验）
   披露: "public Reddit discussions" 融入身份句（合规定调）
   收件人: delight@netcorecloud.com（官网公开——过同名校验）
✅ 模板骨架 v4.4（W3/W4 可复用——4T 四句 + 可核验证据规则）
❌ Truebase 移除（用户定调——官网拿不到邮箱直接过滤, 不弥补）
✅ 冷邮件最佳实践研究（2 子代理 + cognlay/hunter/saleshandy——
   docs/cold-email-best-practices-20260829.md）
```

### 1.2 Truebase 错配根因修复（case-url-extraction-fix）

```
问题链: 源数据有官网(Visit truebase.io) → 插件丢失(六区块不提取 URL)
        → 案例库 url 90% 空 → 下游猜域名 → 同名错配(truebase.com)
修复(全部已实施):
  ① starterstory_provider 提取 Visit 链接 → case.url（幂等）
  ② VPS 全量回填 215 个（10b87e7——263/486 非空; 223 留空=页面404宁缺毋错）
  ③ email_screen_cases v2: 基于案例库官网探测（url 空 → SKIP）
  ④ outreach_mail.py 发前同名校验（--self-test 7/7）
  ⑤ Truebase 收件人调研 → 未找到邮箱 → 移除（用户定调）
🔒 规则固化（用户定调）: 信息源-官网拿不到邮箱 → 直接过滤,
   不猜域名/不找创始人/不用推断格式（legacy-guess 已从代码删除）
🛠 附带修复: index.yaml 结构 bug（{cases:[]} 迭代静默失败→校验绕过——
   已修——此前所有靠 index 匹配的案例都会绕过 ④）
```

### 1.3 数据来源合规（更早完成, 本轮确认）

```
✅ terms.html §5 / privacy.html §3 / mcp-service-guide FAQ / 邮件正文
   ——"被删帖≠无效: 历史采集记录有效, 帖主可私信/邮件联系(删除的是帖不是作者)"
```

## 二、数据现状

| 指标 | 数值 |
|---|---|
| 案例库总数 | 486 |
| 案例 url 非空 | 264（原 50 → 回填 214）|
| 案例 url 空 | 222（starterstory 页面已移除/无 Visit 链接——宁缺毋错）|
| W2 收件人 | Netcore (delight@netcorecloud.com)——Truebase 已移除 |
| 邮件周配额 | 本周 0/5 已发（Netcore 待发 = 1/5）|

## 三、关键文件索引

| 文件 | 内容 |
|---|---|
| docs/marketing/outreach-w2-draft-20260829.md | W2 邮件定稿 + Truebase 移除 + ⑤ 调研 |
| docs/cold-email-best-practices-20260829.md | 冷邮件研究笔记 |
| docs/truebase-mismatch-investigation-20260829.md | 错配调查报告 |
| docs/case-url-extraction-fix-20260829.md | 方案文档（①②③④已实施）|
| docs/marketing/w3-candidates-check-20260829.md | W3 候选检查 |
| docs/session-delivery-report-20260829.md | 本次交付报告 |
| scripts/outreach_mail.py | ④ 同名校验（--self-test 7/7; CLI 第4参 product 触发）|
| scripts/email_screen_cases.py | v2 官网探测（规则固化）|
| scripts/backfill_case_url.py | 存量回填（已跑完——保留供增量）|
| case_sources/starterstory_provider.py | Visit 链接 → case.url |

---

## 四、待办清单

### 🔴 P0: Netcore 邮件发送（W2 首封——唯一未完成的核心动作）

```
阻塞: VPS 不可达（SSH 握手超时——TCP 22 通但挂起; 疑似 fail2ban 封禁
      或网络异常——docs/vibedollar-pay-t05-runbook.md 有先例:
      "境外 SSH 被 fail2ban 封禁...解封后第一次连接前等 5 分钟; 单次会话少连"）
前提: VPS 恢复可达（用户处理——我不连 VPS）
步骤:
  ① 同步最新代码到 VPS: scripts/outreach_mail.py（含 ④ 校验）
     + knowledge/cases/netcore_cloud.yaml（url=netcorecloud.com）
  ② VPS 跑: python scripts/outreach_mail.py --self-test（应 7/7）
  ③ 发送: python scripts/outreach_mail.py \
     "delight@netcorecloud.com" "Ecommerce teams ask about email marketing" \
     "<95词正文——见 outreach-w2-draft Email 2 段>" "Netcore"
     （product="Netcore" 触发同名校验——域 netcorecloud.com 一致→放行）
  ④ 确认 outreach_log 落库（发送日志）
  ⑤ 更新执行日志: W2 首封已发（本周 1/5）
```

### 🟡 P1: W3 候选判定（回填完成后可做——数据已就绪）

```
① 跑: python scripts/email_screen_cases.py
   → 7 候选（Gymdesk/Jennifer Maker/Live Tourney/Parseur/Puff Count/
     Kommodo/Marketing Max）按新规则重判（官网拿不到→过滤）
② 官网有邮箱的 → 订阅 → 积累候选 → 敲门砖模板（v4.4 骨架复用,
   每封 2 条可核验帖证据——作者+标题+版块）
```

### 🟡 P2: 遗留（非本轮引入——执行日志既有待办）

```
① Andrei 回复跟进入库（SchedPilot——outreach_log 已捕获, 待跟进入库）
② B 线监控激活（vibe_b_line 补订阅——Starter Story/PH 热点）——未做
③ SEO 范文发布 site/blog（六-b 抽验 + 红线扫描——范文已产未发布）
⑤ 客户线索库并入（新线实施中）
⑥ 营销领用必评（dogfood 评分——规范已写待执行）
⑦ 19 失败域名人工补（描述回填——域名探测未命中的订阅）
⑨ 营销订阅评分落地（成本收敛: 评分≥3 走 _pool_raw 免系统打分——
   当前 0 评分 → 永续全量打分 → ¥85.98/日高位）
⑩ founder 字段查证（tegus=Markus Frind 等案例页错误 founder）
```

### 🟢 收尾（可选）

```
- VPS 回填脚本 backfill_case_url.py 保留（增量回填用——新案例 url 仍可能空）
- 发前同名校验接入自动化流程（W3 起若走自动化发送——确认 product 参数
  从订阅记录传入）
```

---

## 五、红线状态（全部保持）

```
✅ 订阅/素材操作只走公网 MCP（未变）
✅ 案例库 YAML 本地操作不受限（信息源插件属本地层）
✅ 邮件 ≤5/周 + 全个性化 + 非推销（Netcore 定稿符合）
✅ 宁缺毋错: 官网拿不到邮箱直接过滤（新规则——Truebase 教训固化）
✅ 数据来源披露: 公开帖记录 + 官网公开渠道（terms/privacy/邮件正文）
```

## 六、本会话教训（agent 协作）

```
❌ 安排 agent 做 VPS 部署/发送是错的——agent 无可靠 VPS 连通路径,
   且我误判其进度（实际它完成了回填并提交 10b87e7）
✅ 教训: agent 只做本地/研究/文档类任务; VPS 操作一律由用户执行;
   进度判断以 git 提交为准（agent 完成即提交——10b87e7 是唯一可靠信号）
```
