# 首页回退事故调查报告（2026-08-27）

> 状态：**已修复**（提交 8e0b828）——本报告记录根因/影响/遗留建议

## 1. 事故现象

- 用户报告 `https://vibedollar.net/` 出现严重回退。
- 生产首页显示为 **"Indie Hacker Revenue & Tech Stack Database"**（案例库首页，
  geo_generator 产物），而非产品 landing **"Find the customers who are already
  looking for you"**（git HEAD 正确版本）。

## 2. 时间线

| 时间 | 事件 |
|---|---|
| 17:50 | deploy.yml 部署链修复提交 `b8b7df4`（paths 加 `site/**`——首次使 site 变更触发 Actions） |
| 18:0x | Actions 部署触发，geo_generator 跑 → **覆盖 site/index.html**（首页 mtime 18:10） |
| 18:0x-22:20 | **首页保持案例库版本约 4 小时**（用户发现前） |
| 22:20 | 用户报告 → 立即恢复 git 版首页 |
| 22:22 | geo_generator 防复发修复（删除 index.html 覆盖）+ 生产验证（487 文件生成、首页不动） |

## 3. 根因分析（三层）

```
① 直接原因: pipeline/geo_site_generator.py:756 无条件
   (SITE_DIR/"index.html").write_text(generate_index_page(cases))
   — 每次部署把产品首页覆盖成案例库首页
② 触发条件: deploy.yml 修复前 paths 缺 site/** — 部署极少触发
   (blog 靠 knowledge 捎带) — 首页覆盖事故被低频部署掩盖
③ 放大因素: 今日部署链修复 (b8b7df4) 使 site 变更自动触发部署 —
   覆盖事故第一次真实暴露
```

**设计意图偏差**：geo_generator 定位"案例库内容生成器"，却把产品 landing 首页
（手写、SEO 优化、品牌定位）纳入覆盖范围——职责边界错误。

## 4. 影响范围

- **直接**：vibedollar.net 首页标题/H1/内容全变（品牌 landing → 案例库列表），
  影响所有访客（含潜在客户）约 4 小时。
- **SEO 窗口期**：覆盖期间若 Bing/Google 抓取，首页标题与内容与 sitemap 中的
  品牌描述不一致——标题变更可能被搜索引擎视为不稳定（已恢复，窗口短，风险低）。
- **无数据损失**：git 版本即正确首页；无代码/数据库影响。

## 5. 修复（已执行）

| 修复 | 验证 |
|---|---|
| 恢复生产首页（git HEAD 版产品 landing） | 标题 "Find customers looking for you" ✅ |
| geo_generator 删除 index.html 覆盖（防复发） | 生产 geo 跑完 487 文件，首页 mtime 不变 ✅ |
| 提交 8e0b828 + push | Actions 后续部署用新版本 ✅ |

## 6. 遗留风险与建议

| 项 | 建议 |
|---|---|
| `generate_index_page` 死代码 | 保留（无调用）或后续删除 |
| geo_generator 其他覆盖点审计 | 已核查：cases/tools/channels/sitemap/robots/llms 均为案例库内容（设计如此）；pricing/about/account/blog 不生成——仅 index.html 是误覆盖点，已修 |
| 首页覆盖类事故防复发机制 | **建议**：deploy.yml 生成步骤后加"首页完整性断言"（grep 首页标题关键词，失败则中止部署）——把此类覆盖在 CI 拦截 |
| 全站页面 git vs 生产一致性巡检 | 纳入每日巡检（ops_check）：对比生产 mtime/内容指纹与 git HEAD |

## 7. 结论

首页回退由 geo_generator 职责越界（覆盖手写产品首页）+ 部署链修复暴露
（site 变更首次自动触发）共同导致。已修复根因（停止覆盖）+ 恢复现场 +
防复发验证通过。建议采纳 §6 的 CI 断言与巡检项，防止同类覆盖事故复发。
