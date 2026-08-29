> **相关文档**（相互引用）:
> 📎 [seo-plan-20260822](seo-plan-20260822.md)
> 📎 [content-system-investigation-20260828](content-system-investigation-20260828.md)
> 📎 [marketing-plan-20260823](marketing-plan-20260823.md)

---

# vibedollar SEO/GEO 冷启动加速计划（2026-08-26）
> **状态**: 当前（W1 执行中）

> 背景: SEO/GEO 基建全就绪（vibedollar.net 200/llms/sitemap/robots）
> 但零真实流量 + 零 AI 爬虫（GPTBot 1 次）——新域名信誉 0 冷启动
> 触发: 2026-08-26 SEO/GEO 指标调查（blog 访问 = 扫描器流量——非真实）
> 与 seo-plan-20260822 关系: 本计划 = 冷启动期执行加速层（收录/分发/
> 内容节奏）——seo-plan = 内容生产细节（数据线 A/B）

---

## 一、现状基线（调查实测）

| 项 | 基线 | 问题 |
|---|---|---|
| 站点可达 | ✅ vibedollar.net 全 200 | — |
| 真实访问 | **≈0**（213 行 blog 访问 = 扫描器 34.96.36.178 恶意探测）| 新站无访客 |
| AI 爬虫 | GPTBot 1 / CCBot 0 / Googlebot 0 / Perplexity 0 | GEO 未产生抓取 |
| 收录 | sitemap 15 urls（含 8 篇 blog）——未被爬 | Search Console/Bing 未提交 |
| 内容 | 9 篇 blog 已上线（需求文+竞品文）| sitemap 缺 hookle（手动维护漏）|

**核心判断**: 内容在产出但搜索引擎不知道（未提交收录 + sitemap 手动维护缺口 + 无外链无社区信号）——冷启动四件事: **收录→内容→分发→爬虫**。

---

## 二、目标（4 周验收）

```
W4 末:
  ① 真实访问 > 0（排除扫描器——UV/周 ≥ 20）
  ② AI 爬虫 > 0（GPTBot/CCBot 等——周抓取 ≥ 3 次——llms.txt 被消费）
  ③ 收录: Bing/Google sitemap 提交 + 首页索引
  ④ 内容: blog 累计 ≥ 15 篇（本周 +6）
  ⑤ 社区分发: PH/IH/r/SaaS 至少 1 次发布
```

---

## 三、四维行动（W1 即启动）

### A. 收录加速（本周——最快见效）
```
① sitemap 自动化: 扫描 site/blog/*/index.html 自动生成 sitemap.xml
   （发布流程跑——不再手动漏——hookle 漏网教训）
② Bing 提交: Bing Webmaster 已验证（BingSiteAuth）——补提交 sitemap
   （一次性——Bing 定期爬）
③ Google: Search Console 验证（DNS/TXT）→ 提交 sitemap
   ✅ 完成（2026-08-28）: 发现 GSC 支持微信登录（无需 Google 账号）——
   DNS TXT 验证成功（域名资源）——robots.txt 已有 `Sitemap:` 声明
   （域名资源自动发现 sitemap——无需手动提交页）——Google 开始主动抓取
   → 观测: 巡检已加爬虫抓取段（Googlebot/GPTBot 24h 计数——替换纯被动）
④ IndexNow（Bing/Yandex/Seznam——免费 key）: 新文章发布即推送——
   比等爬快——覆盖 Bing 侧
⑤ 巡检补: blog 访问计数排除扫描器路径（api/.env/.git/wp-）
   （否则指标虚高——基线失真）
```

### B. 内容驱动（唯一真实驱动力——持续）
```
节奏: 每周 1-2 篇（seo-plan 数据线 A/B——真实信号素材）
素材铁律: 六-f——真实需求信号（候选帖 + 专属词库）
首批补发（本周）:
  - SEO 范文《Reddit 上的 5 个真实获客痛点》（已写——待发布）
  - Instagram 增长工具需求文（tail 词素材充足）
  - Reddit 监控工具竞品文（BrandReply/Sprout——score 95 帖多）
发布流程: 六-b 抽验 → 红线扫描 → 发布 site/blog → sitemap 自动
  更新 → IndexNow 推送
```

### C. 社区分发（外链 + 首批用户——1-2 周）
```
① Indie Hackers: build-in-public 帖（真实需求数据故事——"我用
   自己的工具找到了 X 个正在等我的客户"）
② Product Hunt: 上线（冷启动关键——PH 流量 + 首批注册）
③ r/SideProject + r/SaaS: 价值数据分享（非自推——需求文引用）
红线: 方法论零泄露 / 无真实用户数据 / 分享=价值数据
```

### D. GEO/AI 爬虫吸引
```
① llms.txt 已就绪（产品描述+链接）——补: 每月更新（新内容进 llms）
② robots.txt 已允许 AI crawlers ✅
③ schema: 文章 Article schema（已建——确认 blog 页带）
④ 被动等待 + 内容信号: 爬虫靠链接发现——内容+社区分发带动
```

---

## 四、执行日历（W1-W4）

### W1（本周——基建+收录）
```
⏳ sitemap 自动化脚本（补 hookle + 生成器）——未实施（2026-08-26 复评修正标记）
⏳ 巡检扫描器过滤（blog 计数准确）——未实施（同上）
⏳ IndexNow key 注册 + 推送脚本——未实施（同上）
✅ Search Console 验证——完成（2026-08-28: GSC 微信登录 + DNS TXT 验证
   成功——域名资源——robots Sitemap 声明自动发现——见 §三-A-③）
⏳ SEO 范文发布（六-b 抽验）
⏳ 需求文 x2（instagram 增长 / Reddit 监控）
```

### W2（收录生效 + 分发启动）
```
- Bing/Google 收录确认（URL Inspection / 站点查询）
- IH build-in-public 帖（数据故事）
- r/SideProject 分享（需求文引用）
- 竞品文 x1（syften 系列续）
```

### W3（PH + 放大）
```
- Product Hunt 上线准备（素材: 真实需求数据 + 范文）
- 邮件回复跟进（敲门砖 5 封已发——回复者转化）
- 需求文 x2（新候选素材）
```

### W4（复盘 + 聚焦）
```
- 指标复盘: 访问/爬虫/收录/转化（巡检 + GSC 数据）
- 渠道效率排名 → 聚焦前 2（内容 or 社区 or PH）
- 次月计划调整（执行日志记录）
```

---

## 五、KPI（每周复盘——写入执行日志）

```
收录: sitemap 自动化运行 ✅ / Bing 提交 ✅ / GSC 验证（W2 前）
内容: blog ≥15 篇（W4）| 每周发布 ≥1 篇（发布即进 sitemap+IndexNow）
访问: 真实 UV/周 > 0 且递增（排除扫描器——巡检修正后口径）
爬虫: AI 爬虫周抓取 ≥3（llms/文章命中）
分发: IH/PH/r-SaaS 累计 ≥3 次 | PH 上线（W3）
成本: LLM 预算 ≤¥3/天（内容+管线）
```

---

## 六、依赖/待办

```
❌ GSC: 用户无 Google 账号（2026-08-26 记忆固化）——不可行——
   Google 被动等爬替代（robots/sitemap 已就绪）
✅ IndexNow key: 已配置（site 根 + 推送脚本——202 Accepted 实测）
✅ 已有: 站点/llms/sitemap/robots/schema/巡检 SEO 节/素材库
🔴 红线: 方法论零泄露（红线清单每次发布前）/ 无真实用户数据 /
   发布前六-b 抽验
```

---

## 七、记录

```
执行动作 → 追加 docs/marketing/marketing-execution-log-20260826.md
本文档为计划（要做什么）——执行日志为记录（做了什么）
```

*计划: 2026-08-26 | 执行人: 主 agent（用户审核发布）| 复盘: 每周*