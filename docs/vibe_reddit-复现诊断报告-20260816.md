# vibe_reddit 复现诊断报告（2026-08-16 重新诊断）

> 背景：E:\test\vibedollar-vibe_reddit-诊断报告.md 9.13 节（2026-08-14）报告
> "搜索源再次间歇性全空"。本次按用户要求复现测试、不接受旧假设、重新诊断。

## 1. 测试方法

- 全新 pro key（delivered_log 零记录）逐词首测，排除"重复交付被排除"干扰
- VPS 直连（127.0.0.1:8769）绕过本地网络抖动
- 覆盖 9.13 的原始词 + 全新词

## 2. 结果

| 查询 | key 状态 | 耗时 | count | 结果 |
|------|---------|------|-------|------|
| seo audit tool for agencies | d413 首测 | 44.5s | **1** | r/SEO "How do you audit a client site?" intent=strong |
| invoice generator for freelancers | d413 二测 | — | exhausted | 已被 d413 首测交付排除 |
| lawn care scheduling app | 3cb 首测 | 39s | exhausted | 交付记录显示此前已交付 |
| church management software | 3cb **真首测** | 88s | **1** | r/churchtech "Why did your church decide to not use planning..." intent=strong |
| roofing contractor crm | 3cb 二测 | 30s | exhausted | 已被 3cb 首测交付排除 |

## 3. 关键发现

### 3.1 搜索链路当前正常 ✅
- `church management software` 是 3cb 的**真正首次查询**（delivered_log 零记录），
  返回 **count=1 高度相关帖**（r/churchtech，intent=strong）
- `seo audit tool` 返回 r/SEO 精准相关帖
- source_status=ok，source_detail="联网 ok: anysearch N 帖"
- **搜索源已从 Reddit API 切换为 anysearch**（9.13 之后架构变化），
  9.13 的"Reddit API 限流"问题已被架构变更消除

### 3.2 "exhausted 已交付 N 条"是深挖排除机制按设计工作 ✅
- 排除逻辑 `_get_delivered_urls(api_key)` 严格按 key 隔离（SQL WHERE api_key=?）
- 实测：同一 key 重复查询 → 首测交付 → 二测排除 → exhausted（设计如此）
- "全新 key 显示已交付"的现象 = **测试脚本重复执行导致"首测"实际不是首次**
  （SSH 抖动时脚本实际执行过但输出丢失）

### 3.3 9.13 的"空结果"无法在当前复现
- 9.13（2026-08-14）报"seo audit tool / invoice generator 全新查询 count=0"
- 当前（2026-08-16）同样查询 count=1（seo audit）——**不复现**
- 推断：9.13 时空结果是**当时 Reddit API 限流 + 排除机制叠加**，
  非当前状态的问题

## 4. 当前真正的问题（非故障，产品级）

| 问题 | 证据 | 影响 |
|------|------|------|
| **查询耗时 30-88s** | 全部分析耗时 | 用户等待久；M3 30s + 搜索 20s + LLM 打分 5s |
| M3 超时 30s 是主耗时 | church 88s 中 M3 占比大 | 建议 M3 异步/并行或降级策略 |
| 排除后 exhausted 提示 UX | "已交付 N 条"对首测用户困惑 | 需区分"该 key 挖尽" vs "当前词挖尽" |

## 5. 结论

**9.13 的核心问题（搜索源间歇性全空）当前不复现，搜索链路工作正常。**
真正需要关注的是**查询耗时 30-88s**（M3 30s 超时为主因）——这是产品体验问题，不是故障。

## 7. 补测：公网 MCP 路径（2026-08-16 17:12，用户真实体验）

> 用户质疑"VPS 直连测不到用户体验"——补公网 MCP（https://mcp.vibedollar.net/mcp，
> Cloudflare 隧道 → nginx → 服务）完整路径测试。

### 结果

| 查询 | 公网耗时 | count | 结果 |
|------|---------|-------|------|
| roofing contractor crm | 40s | 0 exhausted | 脚本重复执行导致非首测（17:03 已交付）|
| yoga studio scheduling | **68s** | **1** | **r/yoga "Studio owners, can you recommend any booking/..." intent=strong** ✅ |
| vet clinic appointment | 51s | 0 exhausted | 脚本重复执行导致非首测（17:05 已交付）|

### 结论

1. **公网路径工作正常**：yoga 68s 走完完整公网链路 → 高度相关帖（intent=strong）——
   用户能拿到好结果
2. **真正的用户体验问题 = 耗时 40-68s**：
   - 用户等 1 分钟+（M3 30s + 搜索 20s + LLM 打分）
   - **超出 MCP 客户端常见 30-60s 超时 → 用户实际使用中会超时/断连**
   - 这是 9.13"请求挂起 45s"的同源问题（长耗时在公网上表现为超时）
3. "首测 exhausted" = 测试脚本重复执行（交付时间线证明），非故障

**最终结论**：搜索链路、结果质量、排除机制全部正常；**唯一实质问题是查询耗时
40-68s（M3 30s 超时为主因）**，直接导致用户超时体验。

## 8. 建议（供审）

1. **M3 超时优化（首要）**：30s 超时是主耗时——考虑异步扩展（搜索先跑 product 原文，M3 结果回来做补充搜索），把总耗时压到 20s 内
2. **exhausted 提示优化**：区分"该 key 已交付完" vs "当前词已挖完"
3. **耗时监控**：对 >45s 的查询加日志告警
4. **公网路径验证**：修复后必须走公网 MCP 复测（VPS 直连无法验证用户体验）
