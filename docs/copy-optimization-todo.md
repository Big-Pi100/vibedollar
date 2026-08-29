# 文案优化待办清单（2026-08-30 重构——全状态总览）

> 用户要求: 记住需要优化文案的位置 + 清单自身也持续优化。
> 优化流程（固化——样板文/index 同标准）:
>   humanizer 双审查 → em dash 清零（英文硬约束；中文保留规范标点）
>   → AI tell 清理（uncomfortable truth/-ing/权威套话/三连/signposting）
>   → 关键词保留（find customers on Reddit 主词——SEO 不丢）
>   → 部署验证（curl 公网确认）

---

## 状态总览（08-30 01:25）

```
✅ P1 完成: pricing/about/account/upgrade（em dash 清零）+ 邮件模板（检查）
✅ P2 完成: blog 旧文 10 篇（115+→0）+ SKILL 全文（27→3 表格占位）
✅ P3 判定: README/mcp-guide/terms/privacy（中文规范标点——保留）
✅ ⑩ 完成: 根目录 SKILL 旧副本标注 + README 链接改指 publish
✅ ⑪ 完成: MCP 返回 message 扫描（9 处——2 处清零）
⏳ 下轮: ① playbook 文档（访谈/前100客户/SEO）② SKILL 数据使用策略节
⏳ 持续: 新增文案/新 MCP message 时跑流程（em dash/AI tell grep）
```

## ✅ 已优化（08-29/08-30——无需重复）

| 位置 | 优化内容 |
|---|---|
| SEO 样板文（blog） | humanizer v2（em dash 16→0 + 权威套话平实化）|
| site/index.html | em dash 20→0 + og/twitter title 同步 + 需求词 |
| site/llms.txt | 需求词（Reddit lead generation/prospecting/demand signals）|
| site/pricing/about/account/upgrade-success | em dash 清零 + title 竖线 |
| blog 旧文 10 篇 | em dash 全清（标点微调——收录无忧）|
| SKILL.md（publish/） | em dash 27→3（表格占位保留）|
| README.md | 描述需求词 + SKILL 链接改指 publish |
| docs/mcp-service-guide.md | 核心价值行需求词 |
| MCP 返回 message | 2 处 em dash 清零（运行时文本）|
| 注册/找回邮件模板 | 功能邮件——检查确认无需优化 |

## ⏳ 待办（下轮）

```
🔴 下轮优先（用户定调方向——公开文档扩展）:
  ① 目标客户访谈 playbook（公开——从订阅数据识别访谈对象→提问框架→
     需求验证——红线: 不泄方法论——只讲公开用法）
  ② 前 100 位客户 playbook（候选→需求信号分级→个性化外联→首批用户）
  ③ SEO/GEO 优化数据用法（需求词→网站/内容/FAQ 优化流程——自身实践公开化）
  ④ SKILL.md 数据使用策略节（用法指引——服务本身不变）

🟢 持续检查项:
  ⑤ 新增公开文案/新 MCP message → 跑 humanizer 流程（em dash/AI tell grep）
  ⑥ 新订阅 → 自订阅描述用词表语言（find customers on reddit 等——
     sub 278 已优化——新自订阅同标准）
```

## 关键边界（playbook 写作红线）

```
🔒 方法论零泄露: 只讲"从订阅数据出发的公开用法"——不碰关键词扩展/
   词表/阈值/内部机制——连"我们有内部方法"都不许提
🔒 服务承诺不改变: 文档明确"服务=提供数据——用法是建议 playbook"
   ——不承诺服务端分析
🔒 内容定位: 最佳实践指南（非产品功能）——避免用户误以为服务端
   提供访谈/SEO 自动化
```

---

*下次会话开头: 读本文件 → 执行待办（playbook ①②③④）→ 新文案跑流程*
