# 初创公司搜索-联系自动化管线设计（2026-08-24）

> **目标**: 将"搜索初创 → 找邮箱 → 订阅 → 候选积累 → 敲门砖邮件"全流程自动化
> **驱动**: 用户定调（2026-08-24）——100 清单是中间步骤, 最终是自动化管线
> **现状**: 手动收集 112 清单（含域名/源链接）+ 6 邮箱已验证 → 管线种子数据

---

## 一、管线全景

```
[采集] 源抓取 (whatlaunched/PH/Sidehunt/IH)
  → 产品名/描述/域名/创始人/源URL        ← 每日, 增量
    ↓
[邮箱] 提取+验证 (多通道规则)
  → Terms/Privacy页 > GitHub > Chrome Store > 官网contact
  → 格式正则 + 域名MX 验证               ← 每产品 1-3 次抓取
    ↓
[过滤] 决策 (付费SaaS优先 / 去重)
  → 有pricing页 > 独立开发 > 工具站排除
  → 已订阅/已联系去重                     ← 规则化
    ↓
[订阅] MCP vibe_subscribe (多账号轮转)
  → 账号池 (Pro×10, 每账号10订阅上限)
  → 词表初始化 → 管线积累                 ← 自动
    ↓
[触达] 邮件 (LLM生成 + 养号配额)
  → 候选≥20 → 需求文 + 敲门砖 (LLM+模板)
  → Resend发送 (周配额15渐进)            ← 人审关口
    ↓
[跟进] 回复处理 (回复→试用引导)
  → 收件 hello@ 转发 → 回复登记 → 跟进    ← 半自动
    ↓
[监控] 巡检 (管线状态/优化/交付/邮件健康) ← 已有+扩展
```

---

## 二、数据模型（新表 startup_pipeline）

```
CREATE TABLE startup_pipeline (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, domain TEXT, source TEXT,        -- 产品/域名/来源(whatlaunched|ph|sidehunt|ih)
  source_url TEXT, founder TEXT DEFAULT '',
  email TEXT DEFAULT '',                       -- 已验证邮箱
  email_status TEXT DEFAULT 'pending',         -- pending/found/none
  email_source TEXT DEFAULT '',                -- terms|github|chrome_store|contact|search
  sub_id INTEGER DEFAULT 0,                    -- 订阅后回填
  sub_status TEXT DEFAULT 'pending',           -- pending/subscribed/failed
  candidates INTEGER DEFAULT 0,                -- 候选数
  email_sent_at TEXT DEFAULT '',               -- 邮件发送时间
  reply_status TEXT DEFAULT '',                -- replied/ignored
  created_at TEXT DEFAULT ''
)

状态机: collected → email_found → subscribed → candidate_ready(≥20) → emailed → replied
         （email_failed→retry; sub_failed→retry; 每状态可回退）
```

---

## 三、模块设计

### 3.1 采集器（每日增量）
```
源: whatlaunched.today (列表+archive) / PH 每日榜 / Sidehunt launches / IH
方法: 页面解析 (requests + 简单HTML解析) 或 源 API (如有)
产出: 写入 startup_pipeline (name/domain/source/source_url)
规则: 域名规范化 (去 www/协议) / 去重 (name+domain)
频率: 每日 1 次 (新发布捕获)
```

### 3.2 邮箱提取器（每产品 ≤3 次抓取）
```
通道优先级 (实测 2026-08-24 已验证渠道):
  ① Terms/Privacy/支持页 (support@ 必现 — SavvyCal/Plausible/Transistor 验证)
  ② GitHub README/commits (support@/hello@ — TypingMind 验证)
  ③ Chrome Web Store 开发者信息 (邮箱强制公开 — SchedPilot 验证)
  ④ 官网 contact 页 (mailto: — Fathom 验证)
  ⑤ 搜索引擎聚合 ("产品名 contact email")
提取: 正则 email 模式 + 排除常见假邮箱 (noreply@/support@example)
验证 (D1 决策): 简化 — 格式正则 + 域名存在性 (HEAD 检查官网已隐式验证域名);
  不做 MX 查询 (依赖+收益低); 真实有效性靠 Resend 退信反馈迭代
失败: email_status=none → 记录原因 (供人工/重试)
```

### 3.3 决策过滤器
```
保留: 有 pricing/付费计划 (页面含 $/月 特征) + 独立开发倾向
排除: 纯工具站/导航站 (无付费) / 本地披萨店类 (非软件) / 重复
输出: 候选订阅队列 (优先级: 有创始人 > 付费产品 > 独立)
```

### 3.4 订阅器（营销账号体系, v2 审查修正 H1/H2/H3）
```
营销账号: vibedollar_mkt_01..10 (Pro×10, 每账号10订阅上限)
标记: api_keys.is_marketing=1 (新列, 2026-08-24 审查 H1 修正)
  → 不进: 承诺检查/guard 优化触发/巡检订阅统计/北极星数据(delivered_log)
  → 营销订阅是"获客对象"不是"客户" — 候选素材用于需求文/敲门砖
tier: Pro (订阅上限10, 100产品=10账号轮转)

调用 (H3 修正): 【本地直连, 不走公网 MCP】
  本地调 mcp_server 函数 (同服务进程) 或 127.0.0.1:8769
  → 避免公网自打生产 API + 限速 1 订阅/秒 (防 _v3_immediate LLM 线程风暴)
  → 订阅后词表立即初始化 (LLM) — 限速控制瞬时并发

重试: 失败 → 队列尾部重试 (≤3次, 对齐 word_queue 退避模式)
并发测试: 多账号订阅本身验证系统稳定性 (观察管线/DB/资源)
```

### 3.5 触达器（邮件, 人审关口）
```
触发: sub 候选 ≥20 (巡检已检测)
生成: LLM 需求文 (blog) + 敲门砖邮件 (模板+产品数据, 过 AI 味检测)
审批: 邮件进"待发队列" → 人工抽查 (每日 1 次批量确认) → 发送
配额: 养号计划 15/周 渐进 (Resend + warm-up)
记录: outreach_log (已有) + startup_pipeline.email_sent_at
发布边界 (D2): 需求文只引用公开 Reddit 数据 — 不关联"我们订阅了X/已发邮件"
  状态 (发布前检查: 无 sub_id/无邮箱记录引用)
跟进: 回复 (hello@ 转发) → 登记 → 试用引导 (半自动)
```

### 3.6 监控扩展（巡检）
```
新增 startup_pipeline 统计: collected/email_found/subscribed/candidates/emailed
异常: 采集0新 / 邮箱提取停滞 / 订阅失败率 / 候选不涨
复用: 优化流程 / 订阅交付 / 邮件健康 (已有)
```

---

## 四、落地分期

| 阶段 | 内容 | 时间 |
|------|------|------|
| P1 采集+邮箱 | 采集器脚本 + 邮箱提取器 (规则化) + 批量跑现有112清单 | 2-3 天 |
| P2 订阅 | 账号池 + 批量 MCP 订阅 + 并发测试 | 1 天 |
| P3 触达 | 邮件自动生成 + 待发队列 + 人审关口 + 回复跟进 | 2-3 天 |
| P4 闭环 | 监控扩展 + 管线状态机 + 周报 | 持续 |

## 四-b、现有种子回填 (审查细节①)
```
已订阅 7 个 (Postiz/Hookle/SchedPilot/TryPost/Posthive/SocialCal + B线148-151)
  → 管线启动时回填: startup_pipeline.sub_id/sub_status='subscribed'
  → 邮箱已验证 6 个 (TypingMind/SavvyCal/Plausible/Transistor/Fathom/Buttondown)
    → email/email_status='found' 回填
重试退避: email_failed/sub_failed → ≤3 次 + 间隔递增 (对齐 word_queue)
```

## 五、依赖/风险

```
✅ 已有: 产品管线 (订阅→候选) / Resend+养号 / 巡检监控 / 112 清单种子
⏳ 需建: 采集器 / 邮箱提取器 / 营销账号池(is_marketing) / 待发队列
✅ 已修: H1/H2 (营销账号隔离) / H3 (本地直连+限速) / D1 (验证简化) / D2 (发布边界)
风险:
  ① 邮箱提取命中率 (~30%/产品) → 过滤后 112→~60 有效订阅 → 达标测试够用
  ② 养号限速 → 触达是渐进 (15→50/周), 管线产出可先积累
  ③ 采集源稳定性 (页面改版) → 源解析模块化, 失败告警
```

---

*状态: 设计定稿 (2026-08-24) | 待实施: P1 采集+邮箱提取器*
